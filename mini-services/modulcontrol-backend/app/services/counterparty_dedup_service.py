"""Дедупликация контрагентов (roadmap C-2, GAP-007/GAP-040).

ЕДИНАЯ реализация обнаружения дублей клиентов/поставщиков/лидов. Границы
полномочий зафиксированы каноническими источниками и НЕ расширяются:

  - ТЗ 4.7/4.8/4.9 — модели clients/suppliers/leads; политики слияния карточек
    в ТЗ нет; «дубликаты» в ТЗ (§14 FILE HASH, §18 IDEMPOTENCY) — про файлы и
    повторные запросы, не про контрагентов.
  - Roadmap C-2 кр.2: «уникальные ограничения (ИНН/телефон/email по политике) +
    поиск похожих при создании (warning, не блок)». Часть «по политике» —
    открытое решение владельца (какие ключи жёстко уникальны): жёсткие
    ограничения, запрещающие филиалы/легальные повторения реквизитов, не
    вводятся. Поэтому здесь — ТОЛЬКО обнаружение кандидатов и прозрачные
    совпавшие поля; создание при предупреждении остаётся разрешённым.
  - GAP-007 (реконструкция, помечена в backlog): «ложные склейки клиентов —
    только suggest, не авто-merge»; связка лида с существующим клиентом при
    конверсии — «с проверкой существующего».

ЕДИНСТВЕННОЕ жёсткое (серверное, необходмое) правило среза — конверсия лида:
    WON-конверсия не создаёт второй карточки клиента для того же лида.
    Гарантия: (1) связка с существующим клиентом по точному нормализованному
    имени (basis NORMALIZED_NAME_MATCH, аудит BOUND_EXISTING_CLIENT);
    (2) идемпотентность по clients.converted_from_lead_id (повторная
    конверсия того же лида возвращает тот же клиент);
    (3) UNIQUE-индекс ux_clients_converted_from_lead — второй клиент на один
    лид невозможен на уровне БД даже при гонке (SQLite сериализует запись,
    проигравшая транзакция получает IntegrityError и связывается с созданной
    победившей карточкой).

Изоляция арендаторов: все кандидаты выбираются ТОЛЬКО из organization_id
контекста; совпадения с чужими организациями не ищутся и не раскрываются
(ТЗ 13.50). Нормализация — детерминированная, одна и та же для сравнения
любых пар (ТЗ: не подменять разные по смыслу поля одним текстовым
сравнением: ИНН сравнивается как цифры, телефон как канонический номер,
email как строка в нижнем регистре, имя — отдельно и помечается как
потенциальное сходство, а не доказанное совпадение).
"""
from __future__ import annotations

import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.commercial import Client, ClientContact, Lead, Supplier, SupplierContact

# Совпадение по уникальному идентификатору (ИНН) — доказанный уровень.
MATCH_EXACT_INN = "EXACT_INN"
# Совпадение по нормализованному имени — потенциальное сходство (требует
# рассмотрения: разные юрлица могут носить одинаковое короткое имя).
MATCH_NAME = "NAME_MATCH"
# Совпадение по нормализованному контакту (email/телефон) из контактов
# контрагента — потенциальное сходство.
MATCH_CONTACT = "CONTACT_MATCH"

# Нормализованное имя: ОПФ/юрисдикционные формы отсекаются с обеих сторон.
_LEGAL_FORMS = (
    "общество с ограниченной ответственностью",
    "публичное акционерное общество",
    "непубличное акционерное общество",
    "открытое акционерное общество",
    "закрытое акционерное общество",
    "акционерное общество",
    "индивидуальный предприниматель",
    "ooo", "oao", "zao", "pao", "npao", "ao", "ip",
    "llc", "ltd", "inc", "gmbh", "ag", "sa", "srl", "plc", "co",
)
_PUNCT = re.compile(r"[\s.,;:!?\"'`«»()\[\]{}/\\|+*=<>#@&$%^~_-]+")


def normalize_name(name: str | None) -> str:
    """Нижний регистр, ё→е, без пунктуации, без ОПФ, без лишних пробелов."""
    if not name:
        return ""
    s = name.lower().replace("ё", "е")
    s = _PUNCT.sub(" ", s)
    tokens = [t for t in s.split() if t and t not in _LEGAL_FORMS]
    return " ".join(tokens)


def normalize_inn(inn: str | None) -> str:
    """ИНН — только цифры (дефисы/пробелы не меняют идентичность)."""
    if not inn:
        return ""
    return re.sub(r"\D", "", str(inn))


def normalize_phone(phone: str | None) -> str:
    """Телефон — цифры; российские 11-значные c ведущими 7/8 → 10 цифр
    (без кода страны): +7 495 123-45-67, 84951234567, 7-495-123-45-67 — одно."""
    if not phone:
        return ""
    digits = re.sub(r"\D", "", str(phone))
    if len(digits) == 11 and digits[0] in "78":
        digits = digits[1:]
    return digits


def normalize_email(email: str | None) -> str:
    if not email:
        return ""
    return str(email).strip().lower()


def _candidate(row: Any, match_types: list[str], matched: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row.id,
        "name": row.name,
        "inn": row.inn,
        "status": row.status,
        "match_types": match_types,
        "matched": matched,
    }


def _merge_candidate(candidates: dict[str, dict], row: Any, match_type: str,
                     matched: dict[str, Any]) -> None:
    entry = candidates.get(row.id)
    if entry is None:
        candidates[row.id] = _candidate(row, [match_type], matched)
        return
    if match_type not in entry["match_types"]:
        entry["match_types"].append(match_type)
    for key, value in matched.items():
        if key == "contacts":
            known = {(c.get("field"), c.get("value")) for c in entry["matched"].get("contacts", [])}
            for c in value:
                if (c.get("field"), c.get("value")) not in known:
                    entry["matched"].setdefault("contacts", []).append(c)
        else:
            entry["matched"].setdefault(key, value)


async def find_client_duplicates(
    session: AsyncSession, organization_id: str, *,
    name: str | None = None, inn: str | None = None,
    email: str | None = None, phone: str | None = None,
    exclude_id: str | None = None,
) -> list[dict[str, Any]]:
    """Кандидаты-дубли клиента ВНУТРИ организации (read-only, tenant-safe).

    Порядок доказательности: EXACT_INN → CONTACT_MATCH → NAME_MATCH.
    Совпавшие поля возвращаются как есть — система НЕ решает, дубль это
    или филиал/однофамилец-юрлицо (решение за человеком; политика слияния
    — открытое решение владельца).
    """
    candidates: dict[str, dict[str, Any]] = {}

    norm_inn = normalize_inn(inn)
    if norm_inn:
        rows = (await session.execute(
            select(Client).where(
                Client.organization_id == organization_id,
                Client.deleted_at.is_(None),
                Client.inn.isnot(None),
                Client.id != (exclude_id or ""),
            ))).scalars().all()
        for row in rows:
            if normalize_inn(row.inn) == norm_inn:
                _merge_candidate(candidates, row, MATCH_EXACT_INN,
                                 {"inn": row.inn, "basis": MATCH_EXACT_INN})

    norm_name = normalize_name(name)
    if norm_name:
        rows = (await session.execute(
            select(Client).where(
                Client.organization_id == organization_id,
                Client.deleted_at.is_(None),
                Client.id != (exclude_id or ""),
            ))).scalars().all()
        for row in rows:
            if normalize_name(row.name) == norm_name:
                _merge_candidate(candidates, row, MATCH_NAME,
                                 {"name": row.name, "basis": MATCH_NAME})

    norm_email, norm_phone = normalize_email(email), normalize_phone(phone)
    if norm_email or norm_phone:
        rows = (await session.execute(
            select(ClientContact, Client)
            .join(Client, Client.id == ClientContact.client_id)
            .where(
                ClientContact.organization_id == organization_id,
                Client.deleted_at.is_(None),
                Client.id != (exclude_id or ""),
            ))).all()  # кортежи (контакт, клиент): .scalars() взял бы только первый entity
        for contact, row in rows:
            hits: list[dict[str, Any]] = []
            if norm_email and normalize_email(contact.email) == norm_email:
                hits.append({"field": "email", "value": contact.email,
                             "contact_name": contact.name})
            if norm_phone and normalize_phone(contact.phone) == norm_phone:
                hits.append({"field": "phone", "value": contact.phone,
                             "contact_name": contact.name})
            if hits:
                _merge_candidate(candidates, row, MATCH_CONTACT, {"contacts": hits})

    ordered = sorted(candidates.values(),
                     key=lambda c: (0 if MATCH_EXACT_INN in c["match_types"]
                                    else 1 if MATCH_CONTACT in c["match_types"] else 2,
                                    c["name"]))
    return ordered


async def find_supplier_duplicates(
    session: AsyncSession, organization_id: str, *,
    name: str | None = None, inn: str | None = None,
    email: str | None = None, phone: str | None = None,
    exclude_id: str | None = None,
) -> list[dict[str, Any]]:
    """Кандидаты-дубли поставщика ВНУТРИ организации (read-only, tenant-safe)."""
    candidates: dict[str, dict[str, Any]] = {}

    norm_inn = normalize_inn(inn)
    if norm_inn:
        rows = (await session.execute(
            select(Supplier).where(
                Supplier.organization_id == organization_id,
                Supplier.deleted_at.is_(None),
                Supplier.inn.isnot(None),
                Supplier.id != (exclude_id or ""),
            ))).scalars().all()
        for row in rows:
            if normalize_inn(row.inn) == norm_inn:
                _merge_candidate(candidates, row, MATCH_EXACT_INN,
                                 {"inn": row.inn, "basis": MATCH_EXACT_INN})

    norm_name = normalize_name(name)
    if norm_name:
        rows = (await session.execute(
            select(Supplier).where(
                Supplier.organization_id == organization_id,
                Supplier.deleted_at.is_(None),
                Supplier.id != (exclude_id or ""),
            ))).scalars().all()
        for row in rows:
            if normalize_name(row.name) == norm_name:
                _merge_candidate(candidates, row, MATCH_NAME,
                                 {"name": row.name, "basis": MATCH_NAME})

    norm_email, norm_phone = normalize_email(email), normalize_phone(phone)
    if norm_email or norm_phone:
        rows = (await session.execute(
            select(SupplierContact, Supplier)
            .join(Supplier, Supplier.id == SupplierContact.supplier_id)
            .where(
                SupplierContact.organization_id == organization_id,
                Supplier.deleted_at.is_(None),
                Supplier.id != (exclude_id or ""),
            ))).all()  # кортежи (контакт, поставщик): .scalars() взял бы только первый entity
        for contact, row in rows:
            hits: list[dict[str, Any]] = []
            if norm_email and normalize_email(contact.email) == norm_email:
                hits.append({"field": "email", "value": contact.email,
                             "contact_name": contact.name})
            if norm_phone and normalize_phone(contact.phone) == norm_phone:
                hits.append({"field": "phone", "value": contact.phone,
                             "contact_name": contact.name})
            if hits:
                _merge_candidate(candidates, row, MATCH_CONTACT, {"contacts": hits})

    ordered = sorted(candidates.values(),
                     key=lambda c: (0 if MATCH_EXACT_INN in c["match_types"]
                                    else 1 if MATCH_CONTACT in c["match_types"] else 2,
                                    c["name"]))
    return ordered


async def find_lead_duplicates(
    session: AsyncSession, organization_id: str, *,
    name: str | None = None, exclude_id: str | None = None,
) -> list[dict[str, Any]]:
    """Дубли-кандидаты среди лидов организации (GAP-007 кр.1: повторный лид
    помечается кандидатом; email/телефон в модели лида отсутствуют — ТЗ 4.9,
    поэтому сравнение по нормализованному имени)."""
    norm_name = normalize_name(name)
    if not norm_name:
        return []
    rows = (await session.execute(
        select(Lead).where(
            Lead.organization_id == organization_id,
            Lead.deleted_at.is_(None),
            Lead.id != (exclude_id or ""),
        ))).scalars().all()
    candidates: dict[str, dict[str, Any]] = {}
    for row in rows:
        if normalize_name(row.name) == norm_name:
            candidates[row.id] = {
                "id": row.id,
                "name": row.name,
                "status": row.status,
                "client_id": row.client_id,
                "match_types": [MATCH_NAME],
                "matched": {"name": row.name, "basis": MATCH_NAME},
            }
    return sorted(candidates.values(), key=lambda c: c["name"])


async def find_client_by_lead_identity(
    session: AsyncSession, organization_id: str, lead: Lead,
) -> tuple[Client | None, str]:
    """Существующий клиент для связки с лидом при конверсии.

    Порядок (детерминированный):
      1. converted_from_lead_id == lead.id — идемпотентность повторной
         конверсии (и гонок: UNIQUE ux_clients_converted_from_lead);
      2. точное совпадение нормализованного имени с существующей карточкой;
         при нескольких — самая старая (стабильный выбор), все кандидаты
         фиксируются в причине аудита вызывающим кодом.
    Возвращает (клиент|None, basis).
    """
    client = (await session.execute(
        select(Client).where(
            Client.organization_id == organization_id,
            Client.deleted_at.is_(None),
            Client.converted_from_lead_id == lead.id,
        ))).scalars().first()
    if client:
        return client, "CONVERTED_FROM_LEAD_IDEMPOTENT"

    norm = normalize_name(lead.name)
    if not norm:
        return None, ""
    rows = (await session.execute(
        select(Client).where(
            Client.organization_id == organization_id,
            Client.deleted_at.is_(None),
        ).order_by(Client.created_at.asc(), Client.id.asc()))).scalars().all()
    matches = [row for row in rows if normalize_name(row.name) == norm]
    if matches:
        return matches[0], "NORMALIZED_NAME_MATCH"
    return None, ""
