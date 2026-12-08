"""Версионирование договоров: append-only история условий (ТЗ 19 ч.2, REQ-120; срез C-3).

Семантика:
- Версия = снимок VERSIONED-полей договора на момент фиксации (snapshot JSON).
- v1 создаётся при создании договора (любой путь: from-quote, generic POST, seed).
- vN+1 создаётся, когда текущее состояние договора отличается от последнего
  снимка хотя бы в одном VERSIONED-поле (изменение условий — «контрольный
  сценарий изменения условий», критерий приёмки C-3 №2).
- Снимки никогда не редактируются и не удаляются (запрет переписывания REQ-120);
  статус договора в снимок входит справочно, но сам по себе версию не создаёт —
  смена статуса фиксируется workflow-аудитом (CONTRACT_STATUS_CHANGED).
- Параллельные изменения: защита на уровне БД — UNIQUE (contract_id,
  version_number); конфликт нумерации при гонке отклоняется IntegrityError,
  вызываемая сторона решает (retry/rollback) — данные остаются согласованными.

Лёгкая миграция: колонки snapshot/change_note/source существующей таблицы
добавляются в app/core/migrations.py (COLUMNS) — идемпотентный путь SQLite;
Alembic-ревизия — production-путь (ADR-0001).
"""
from __future__ import annotations

import datetime as dt
import logging

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import current_user_id
from app.models.projects import Contract, ContractVersion

logger = logging.getLogger("modulcontrol.contract_versions")

# Поля условий договора, изменение которых создаёт новую версию (REQ-120).
# Статус/аудит-поля намеренно не входят: за статусом следит workflow.
VERSIONED_FIELDS: tuple[str, ...] = (
    "name", "contract_type", "contract_date",
    "start_date", "end_date", "contract_value", "currency", "document_id",
)

# Дополнительные поля снимка (справочно, изменение НЕ создаёт версию)
_CONTEXT_FIELDS: tuple[str, ...] = ("status", "client_id", "quote_id", "project_id", "number")


def _snapshot(contract: Contract) -> dict:
    """Снимок состояния договора (JSON-сериализуемый)."""
    out: dict = {}
    for field in VERSIONED_FIELDS + _CONTEXT_FIELDS:
        value = getattr(contract, field, None)
        if isinstance(value, dt.date):
            value = value.isoformat()
        out[field] = value
    return out


def _changed_fields(prev: dict, current: dict) -> list[str]:
    return [f for f in VERSIONED_FIELDS if prev.get(f) != current.get(f)]


async def latest_version(session: AsyncSession, contract_id: str) -> ContractVersion | None:
    return (await session.execute(
        select(ContractVersion)
        .where(ContractVersion.contract_id == contract_id)
        .order_by(ContractVersion.version_number.desc())
        .limit(1)
    )).scalars().first()


async def sync_versions(session: AsyncSession, contract: Contract, *,
                        note: str | None = None,
                        source: str | None = None) -> ContractVersion | None:
    """Синхронизация версий с текущим состоянием договора (идемпотентно).

    Вызывается из after_write (generic create/PATCH) и спец-путей (from-quote).
    Возвращает созданную версию или None (изменений VERSIONED-полей нет).
    """
    current = _snapshot(contract)
    last = await latest_version(session, contract.id)
    if last is None:
        created = ContractVersion(
            organization_id=contract.organization_id,
            contract_id=contract.id,
            version_number=1,
            document_id=contract.document_id,
            is_current=True,
            snapshot=current,
            change_note=note or "Первичная фиксация условий договора",
            source=source or "CREATE",
            created_by=current_user_id.get(),
        )
        session.add(created)
        await session.flush()
        return created
    changed = _changed_fields(last.snapshot or {}, current)
    if not changed:
        return None
    created = ContractVersion(
        organization_id=contract.organization_id,
        contract_id=contract.id,
        version_number=last.version_number + 1,
        document_id=contract.document_id,
        is_current=True,
        snapshot=current,
        change_note=note or ("Изменение условий: " + ", ".join(changed)),
        source=source or "PATCH",
        created_by=current_user_id.get(),
    )
    # is_current: единственная текущая версия — последняя (снимок состояний,
    # а не «рабочих копий»: прошлые версии остаются историческими)
    last.is_current = False
    session.add(created)
    await session.flush()
    logger.info("contract_version_created contract=%s v%s changed=%s",
                contract.number, created.version_number, changed)
    return created
