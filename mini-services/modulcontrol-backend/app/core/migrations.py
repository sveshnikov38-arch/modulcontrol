"""Лёгкие миграции SQLite для уже созданной БД.

create_all() создаёт только новые таблицы — новые колонки существующих таблиц
он не добавляет. Для локальной сборки (SQLite, без Alembic) колонки добавляются
идемпотентно через ALTER TABLE, затем заполняются backfill-значения (запрос 12).
"""
from __future__ import annotations

import datetime as dt
import logging
import secrets
import string

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import SessionLocal, engine, utcnow

logger = logging.getLogger("modulcontrol.migrations")

# (таблица, колонка, DDL-тип)
COLUMNS: list[tuple[str, str, str]] = [
    ("organizations", "org_code", "VARCHAR(32)"),
    ("organizations", "trial_ends_at", "DATETIME"),
    ("organizations", "plan_ends_at", "DATETIME"),
    ("organizations", "billing_cycle", "VARCHAR(16)"),
    ("users", "username", "VARCHAR(64)"),
    ("integrations", "credentials_encrypted", "TEXT"),
    ("leads", "external_ref", "VARCHAR(128)"),
    # Task 26: MFA (26-d), soft delete КП/RFQ и org-изоляция склада (26-e)
    ("users", "mfa_secret", "TEXT"),
    ("users", "mfa_enabled", "INTEGER"),
    ("users", "mfa_enrolled_at", "DATETIME"),
    ("users", "mfa_backup_codes", "TEXT"),
    ("webhook_endpoints", "secret_encrypted", "TEXT"),
    ("quotes", "deleted_at", "DATETIME"),
    ("rfqs", "deleted_at", "DATETIME"),
    ("stock_items", "organization_id", "VARCHAR(36)"),
    # P0-6 Delivery Audit Extension: фактическая цена позиции поставки (накладная)
    # и статусы новых типов отклонений в результате аудита
    ("delivery_items", "unit_price", "NUMERIC(18,2)"),
    ("delivery_audits", "overdelivery_status", "VARCHAR(16)"),
    ("delivery_audits", "schedule_status", "VARCHAR(16)"),
    ("delivery_audits", "price_status", "VARCHAR(16)"),
    ("shortages", "purchase_order_item_id", "VARCHAR(36)"),
    # P1-1 Outbox pipeline: per-event last_error + backoff retry (next_retry_at)
    ("outbox_events", "last_error", "TEXT"),
    ("outbox_events", "next_retry_at", "DATETIME"),
    # C1 (clarification-цикл): доказательный источник ответа (ТЗ §7) —
    # провенанс ClarificationAnswer (документ/версия/внешняя ссылка/дедуп-ключ)
    ("clarification_answers", "source_document_id", "VARCHAR(36)"),
    ("clarification_answers", "source_document_version_id", "VARCHAR(36)"),
    ("clarification_answers", "source_ref", "TEXT"),
    ("clarification_answers", "dedup_key", "VARCHAR(64)"),
    # C2 (дедупликация контрагентов): идемпотентность конверсии лида —
    # связь «лид → порождённый клиент» отдельной колонкой (единственный
    # писатель — lead_conversion_service); раньше только в metadata JSON
    ("clients", "converted_from_lead_id", "VARCHAR(64)"),
    # PKT-2/D-1 (W5, 25.10.2026): версионирование коррекции акта — отдельная
    # запись-версия, связанная с исходной (POST /acts/{id}/correct). Колонки
    # серверные (в write_fields generic API не входят). Существующим строкам
    # version_number=1 (исходные версии, цепочек нет). FK добавляет alembic-
    # ревизия d6e7f8a9b0c1; здесь — идемпотентные колонки для boot-пути.
    ("acts", "version_number", "INTEGER NOT NULL DEFAULT 1"),
    ("acts", "supersedes_act_id", "VARCHAR(36)"),
    ("acts", "superseded_by_act_id", "VARCHAR(36)"),
    ("acts", "correction_reason", "TEXT"),
    # MASTER SPEC S5 (26.10.2026, группа G): merge дублей проблем — ссылка
    # дубля на первичную проблему (писатель — только POST /issues/{id}/merge).
    # FK добавляет alembic-ревизия e6f7a8b9c0d1; здесь идемпотентная колонка
    # boot-пути. Существующим строкам NULL (не дубль).
    ("issues", "merged_into_id", "VARCHAR(36)"),
    # MASTER SPEC S7 (26.10.2026, группа C): матрица требований — приоритет
    # (1..5) и комментарий ответственного; заполняются ТОЛЬКО человеком через
    # PATCH /rfqs/{id}/requirements/{rid} (аудит old→new). AI не пишет.
    # FK не требуются; alembic-ревизия f7a8b9c0d1e2.
    ("requirements", "priority", "INTEGER"),
    ("requirements", "owner_comment", "TEXT"),
    # MASTER SPEC W2 (27.10.2026, группа H): журнал доставок уведомлений по
    # внешним каналам (email/Telegram/webhook) —SENT/FAILED/SKIPPED; таблицу
    # создаёт create_all, boot-путь страхует существующие БД. Alembic-ревизия
    # a8b9c0d1e2f3.
    ("notification_deliveries", "channel_id", "VARCHAR(36)"),
    ("notification_deliveries", "notification_type", "VARCHAR(48)"),
    ("notification_deliveries", "severity", "VARCHAR(16)"),
    ("notification_deliveries", "title", "VARCHAR(255)"),
    ("notification_deliveries", "entity_type", "VARCHAR(32)"),
    ("notification_deliveries", "entity_id", "VARCHAR(64)"),
    ("notification_deliveries", "status", "VARCHAR(16)"),
    ("notification_deliveries", "error", "TEXT"),
    # MASTER SPEC W6 (27.10.2026): история прогонов golden dataset — таблицу
    # создаёт create_all; boot-путь страхует существующие БД. Alembic b9c0d1e2f3a4.
    ("ai_evaluation_runs", "agent_code", "VARCHAR(64)"),
    ("ai_evaluation_runs", "cases_total", "INTEGER"),
    ("ai_evaluation_runs", "cases_passed", "INTEGER"),
    ("ai_evaluation_runs", "score_percent", "FLOAT"),
    ("ai_evaluation_runs", "details", "JSON"),
    ("ai_evaluation_runs", "created_by", "VARCHAR(64)"),
    ("ai_evaluation_runs", "trigger", "VARCHAR(32)"),
    # MASTER SPEC W7 (27.10.2026): версии знаний + аудит использования —
    # create_all на свежих БД; boot-путь страхует существующие. Alembic c0d1e2f3a4b5.
    ("knowledge_revisions", "entry_id", "VARCHAR(36)"),
    ("knowledge_revisions", "version_number", "INTEGER"),
    ("knowledge_revisions", "action", "VARCHAR(24)"),
    ("knowledge_revisions", "title", "VARCHAR(255)"),
    ("knowledge_revisions", "content", "TEXT"),
    ("knowledge_revisions", "status", "VARCHAR(16)"),
    ("knowledge_revisions", "reason", "TEXT"),
    ("knowledge_revisions", "changed_by", "VARCHAR(64)"),
    ("knowledge_usage_log", "entry_id", "VARCHAR(36)"),
    ("knowledge_usage_log", "used_by_type", "VARCHAR(16)"),
    ("knowledge_usage_log", "user_id", "VARCHAR(64)"),
    ("knowledge_usage_log", "agent_code", "VARCHAR(64)"),
    ("knowledge_usage_log", "context_entity_type", "VARCHAR(32)"),
    ("knowledge_usage_log", "context_entity_id", "VARCHAR(64)"),
    ("knowledge_usage_log", "query", "VARCHAR(512)"),
    # MASTER SPEC W8 (27.10.2026): инбокс (ошибка обработки) + авто-синхронизация
    # интеграций по расписанию. Alembic d1e2f3a4b5c6.
    ("inbox_events", "error", "TEXT"),
    ("integrations", "auto_sync_minutes", "INTEGER"),
    # C3 (договорной контур): снимок условий + источник версии договора (REQ-120).
    # Таблица contract_versions существовала и была пустой — колонки добавляются
    # идемпотентно; новые таблицы (contract_deviations, contract_intelligence_runs)
    # создаёт create_all уже со всей схемой.
    ("contract_versions", "snapshot", "JSON"),
    ("contract_versions", "change_note", "TEXT"),
    ("contract_versions", "source", "VARCHAR(32)"),
]

_CODE_ALPHABET = string.ascii_uppercase + string.digits


async def run_migrations() -> None:
    # W17-FINAL (S2): PostgreSQL — схему ведёт alembic (голова w17rls001a).
    # Весь PRAGMA-путь ниже — SQLite boot-механизм для существующих БД
    # (PRAGMA table_info / ADD COLUMN / json_extract): на PostgreSQL он
    # недопустим (syntax error). Остаются только dialect-neutral ORM-шаги
    # (_backfill: заполнение новых полей существующих записей).
    if engine.dialect.name != "sqlite":
        logger.info("migration: PostgreSQL detected — schema owned by alembic, "
                    "PRAGMA boot-path skipped, data backfill only")
        await _backfill()
        return
    async with engine.begin() as conn:
        for table, column, ddl in COLUMNS:
            probe = await conn.execute(text(f"PRAGMA table_info({table})"))
            cols = {row[1] for row in probe.fetchall()}
            if not cols:
                continue  # таблицы ещё нет — её создаст create_all уже с колонкой
            if column not in cols:
                logger.info("migration: ADD COLUMN %s.%s", table, column)
                await conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}"))
        # W15 Block D (R-09-006 + R-06-049): created_by/updated_by всем
        # наследникам Timestamps-миксина + saved_views.visibility — тот же
        # состав, что у alembic-ревизии k3l4m5n6o7p8 (boot-путь существующих БД).
        await _block_d_columns(conn)
        # P1-1: индекс выборки retry-очереди outbox (для свежих БД его создаст
        # create_all по index=True; для существующих — досоздаём идемпотентно)
        probe = await conn.execute(text("PRAGMA table_info(outbox_events)"))
        if probe.fetchall():
            await conn.execute(text(
                "CREATE INDEX IF NOT EXISTS ix_outbox_events_next_retry_at ON outbox_events (next_retry_at)"
            ))
        # P1-3 финализация (ACTIVATION §3B): межпроцессная уникальность снимков
        # Project Truth. per-project asyncio.Lock сериализует запись только ВНУТРИ
        # одного процесса; UNIQUE-индекс (organization_id, project_id,
        # snapshot_version) делает дубли версий невозможными на уровне БД при
        # любом числе процессов/воркеров. Аддитивно и идемпотентно
        # (CREATE UNIQUE INDEX IF NOT EXISTS): и для свежих, и для существующих БД.
        # Индекс создаётся только при чистых данных (дубли версий отсутствуют —
        # проверено перед активацией: таблица пуста).
        probe = await conn.execute(text("PRAGMA table_info(project_truth_snapshots)"))
        if probe.fetchall():
            await conn.execute(text(
                "CREATE UNIQUE INDEX IF NOT EXISTS ux_truth_snapshots_org_project_version "
                "ON project_truth_snapshots (organization_id, project_id, snapshot_version)"
            ))
        # C-9-R1 (W2-12): корректная последовательность версий документа —
        # UNIQUE (document_id, version_number). Загрузка новой версии
        # (POST /documents/{id}/versions) вычисляет MAX+1; гонка параллельных
        # загрузок отклоняется на уровне БД. Идемпотентно (IF NOT EXISTS);
        # в существующих БД каждый документ имеет одну версию — дубликатов нет.
        probe = await conn.execute(text("PRAGMA table_info(document_versions)"))
        if probe.fetchall():
            await conn.execute(text(
                "CREATE UNIQUE INDEX IF NOT EXISTS ux_document_versions_number "
                "ON document_versions (document_id, version_number)"
            ))
        # C1: идемпотентность повторной обработки ответа — dedup_key уникален
        # в организации (двойной эффект повторного ответа исключён на уровне БД).
        # Идемпотентно (IF NOT EXISTS); в существующих БД колонка пуста —
        # дубликатов нет, для NULL уникальность в SQLite не срабатывает.
        probe = await conn.execute(text("PRAGMA table_info(clarification_answers)"))
        if probe.fetchall():
            await conn.execute(text(
                "CREATE UNIQUE INDEX IF NOT EXISTS ux_clarification_answers_org_dedup "
                "ON clarification_answers (organization_id, dedup_key)"
            ))
        # C2 (roadmap кр.3, GAP-007): конверсия лида порождает РОВНО ОДНОГО
        # клиента — UNIQUE на clients.converted_from_lead_id; гонка двух
        # WON-переходов не создаёт дубль (проигравшая транзакция связывается
        # с созданной карточкой). NULL различимы — обычные карточки не
        # ограничены, филиалы/легальные повторения реквизитов не запрещаются.
        # Бэкфилл исторических конверсий из metadata JSON (в живой БД
        # конфликтов нет: 49 конверсий, 0 дублей — проверено перед активацией);
        # при конфликте CREATE UNIQUE INDEX падает громко (fail-loud).
        probe = await conn.execute(text("PRAGMA table_info(clients)"))
        if probe.fetchall():
            await conn.execute(text(
                "UPDATE clients SET converted_from_lead_id = "
                "json_extract(metadata, '$.converted_from_lead') "
                "WHERE converted_from_lead_id IS NULL AND "
                "json_extract(metadata, '$.converted_from_lead') IS NOT NULL"
            ))
            await conn.execute(text(
                "CREATE UNIQUE INDEX IF NOT EXISTS ux_clients_converted_from_lead "
                "ON clients (converted_from_lead_id)"
            ))
    await _backfill()


async def _backfill() -> None:
    """Заполнение новых полей для существующих записей (идемпотентно)."""
    from app.models.tenancy import Organization, User

    async with SessionLocal() as session:
        changed = False

        orgs = (await session.execute(
            select(Organization).where(Organization.org_code.is_(None)))).scalars().all()
        taken: set[str] = set(
            (await session.execute(select(Organization.org_code).where(Organization.org_code.is_not(None)))).scalars())
        for org in orgs:
            code = _new_org_code(taken)
            org.org_code = code
            taken.add(code)
            changed = True

        # Организации без биллинг-полей: демо — бессрочный PRO; остальным — окно пробного периода
        for org in (await session.execute(select(Organization))).scalars():
            if org.is_demo:
                if org.trial_ends_at is None:
                    org.trial_ends_at = utcnow()
                    changed = True
                continue
            legacy = org.plan not in ("TRIAL", "FREE", "PRO_MONTHLY", "PRO_YEARLY")
            if org.trial_ends_at is None:
                # Раскатка функции на существующие организации: полный пробный период заново
                org.trial_ends_at = utcnow() + dt.timedelta(days=5)
                if legacy:
                    org.plan = "TRIAL"
                changed = True

        for user in (await session.execute(select(User).where(User.username.is_(None)))).scalars():
            local = user.email.split("@")[0].lower()
            user.username = "".join(c for c in local if c.isalnum() or c in "._-")[:64] or user.id[:8]
            changed = True

        # Task 26-e: org-изоляция склада — stock_items.organization_id из склада-владельца.
        # Путь связи: StockItem.warehouse_id → Warehouse.organization_id (склады tenant-овые,
        # OrgMixin). Если склад не найден/без org — fallback: organization_id первой организации
        # (в песочнице она одна); если и организаций нет — оставляем NULL до появления org.
        from app.models.supply import StockItem, Warehouse

        stock_rows = (await session.execute(
            select(StockItem).where(StockItem.organization_id.is_(None)))).scalars().all()
        if stock_rows:
            warehouse_org: dict[str, str | None] = {
                w.id: w.organization_id for w in (await session.execute(select(Warehouse))).scalars()}
            fallback_org: str | None = None
            if any(not warehouse_org.get(s.warehouse_id) for s in stock_rows):
                fallback_org = (await session.execute(
                    select(Organization.id).order_by(Organization.created_at))).scalars().first()
            for s in stock_rows:
                org = warehouse_org.get(s.warehouse_id) or fallback_org
                if org:
                    s.organization_id = org
                    changed = True

        if changed:
            await session.commit()
            logger.info("migration: backfill завершён")


def _new_org_code(taken: set[str]) -> str:
    for _ in range(50):
        code = "MC-" + "".join(secrets.choice(_CODE_ALPHABET) for _ in range(6))
        if code not in taken:
            return code
    return "MC-" + secrets.token_hex(4).upper()


async def _block_d_columns(conn) -> None:
    """W15 Block D: created_by/updated_by (R-09-006) + saved_views.visibility
    (R-06-049) — идемпотентные ADD COLUMN для boot-пути существующих БД.
    Состав = alembic-ревизии k3l4m5n6o7p8; новые таблицы (project_health_findings,
    invoices) создаёт create_all уже со всей схемой."""
    from app.core.db import Base
    import app.models  # noqa: F401 — регистрация всех моделей

    for name, table in Base.metadata.tables.items():
        probe = await conn.execute(text(f"PRAGMA table_info({name})"))
        cols = {row[1] for row in probe.fetchall()}
        if not cols:
            continue  # физической таблицы нет — создаст create_all
        for column in ("created_by", "updated_by"):
            if column in {c.name for c in table.columns} and column not in cols:
                logger.info("migration: ADD COLUMN %s.%s", name, column)
                await conn.execute(text(f"ALTER TABLE {name} ADD COLUMN {column} VARCHAR(64)"))
    probe = await conn.execute(text("PRAGMA table_info(saved_views)"))
    cols = {row[1] for row in probe.fetchall()}
    if cols and "visibility" not in cols:
        logger.info("migration: ADD COLUMN saved_views.visibility")
        await conn.execute(text(
            "ALTER TABLE saved_views ADD COLUMN visibility VARCHAR(16) "
            "NOT NULL DEFAULT 'MY'"))
