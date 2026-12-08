"""Применение ответа на уточнение к каноническому требованию (P1-C1, ТЗ §5.4, §3, §7).

Детерминированные правила (AI ничего не решает; человек подтверждает через
существующие права requirement.update / rfq.update):

Политика применения (status журнала requirement_answer_applications):
- RECORDED   — ответ сохранён без структурированных значений (нечего применять).
- APPLIED    — значения применены к требованию (аудит old→new + снимки до/после).
- PARTIAL    — применены, но по требованию остаются ОТКРЫТЫЕ уточнения
               (DRAFT/APPROVED/SENT) — частичный ответ не закрывает вопрос
               целиком; требование остаётся в CLARIFICATION.
- CONFLICT   — ответ противоречит ПОДТВЕРЖДЁННОМУ состоянию (требование
               APPROVED) и меняет значения; молчаливый выбор «нового значения
               истиной» запрещён — фиксируется конфликт, разрешает человек
               штатным PATCH требования (право requirement.update, аудит).
               Совпадающие значения при APPROVED — не конфликт (подтверждение).
- SUPERSEDED — запоздавший/устаревший ответ: после отправки вопроса
               (или создания, если не отправлялся) затрагиваемые им поля уже
               изменены более новой записью — другой ответ/ручная правка
               (audit UPDATE) или ручной подбор (MANUAL_MATCH). Не применяется
               без явного разрешения; предусмотренный путь — штатный PATCH.
               Повторный ответ ПО ТОМУ ЖЕ уточнению разрешён (исправление
               клиентом своего же ответа — естественный путь).

Пересчёт (C1-c) ограничен затронутыми сущностями: снимок ПОДБОРА (matching)
только для затронутого требования, снимок ПОКРЫТИЯ (coverage) — только строки
этого требования по версиям КП этого RFQ (покрытие считается на лету, поэтому
оно переотражается автоматически; сохраняется сравнение до/после как
доказательство). Зависимые результаты не остаются незаметно устаревшими:
affected_refs перечисляет версии КП, связанные с требованием.

Ошибки повторного анализа не маскируются: применение фиксирует только
СИНХРОННУЮ часть (данные + снимки); повторный AI-анализ — отдельная задача,
её фактический статус читается по Job (rfq_qualification subscriber ставит
job и записывает reanalysis_job_id). Успешное применение никогда не
публикуется как «повторный анализ выполнен».
"""
from __future__ import annotations

import json

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import audit as audit_service
from app.models.commercial import (
    ClarificationRequest,
    Requirement,
    RequirementAnswerApplication,
    Rfq,
)
from app.models.quotes import Quote, QuoteItem, QuoteVersion
from app.services import matching_service
from app.services import requirement_coverage_service as rcs

# Поля требования, которые может изменять ответ клиента (ТЗ 9.17; rest — источники/связи).
CONTENT_FIELDS = ("name", "description", "manufacturer", "model", "article",
                  "quantity", "unit", "deadline")
# Поля, влияющие на подбор оборудования (изменение инвалидирует основание подбора).
MATCH_FIELDS = ("name", "manufacturer", "model", "article")

_FLOAT_FIELDS = {"quantity"}
_DATE_FIELDS = {"deadline"}


def parse_field_value(field: str, value):
    """Приведение значения ответа к типу поля; ValidationFailed вне домена."""
    from app.core.errors import ValidationFailed

    if field not in CONTENT_FIELDS:
        raise ValidationFailed(
            f"Поле «{field}» не может быть изменено ответом; допустимо: {', '.join(CONTENT_FIELDS)}")
    if field in _FLOAT_FIELDS:
        try:
            num = float(value)
        except (TypeError, ValueError) as exc:
            raise ValidationFailed(f"Поле «{field}»: ожидается число") from exc
        if num < 0:
            raise ValidationFailed(f"Поле «{field}»: не может быть отрицательным")
        return num
    if field in _DATE_FIELDS:
        from datetime import date as _date

        try:
            return _date.fromisoformat(str(value))
        except ValueError as exc:
            raise ValidationFailed(f"Поле «{field}»: ожидается ISO-дата (ГГГГ-ММ-ДД)") from exc
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        raise ValidationFailed(f"Поле «{field}»: пустое значение не допускается")
    return text


def _requirement_snapshot(req: Requirement) -> dict:
    return {
        "name": req.name,
        "description": req.description,
        "manufacturer": req.manufacturer,
        "model": req.model,
        "article": req.article,
        "quantity": float(req.quantity) if req.quantity is not None else None,
        "unit": req.unit,
        "deadline": req.deadline.isoformat() if req.deadline else None,
        "status": req.status,
    }


def _changed_content_fields(before: dict, after: dict) -> list[str]:
    changed = []
    for f in CONTENT_FIELDS:
        if before.get(f) != after.get(f):
            changed.append(f)
    return changed


async def _matching_snapshot(session: AsyncSession, organization_id: str,
                             requirement: Requirement) -> list[dict]:
    """Детерминированные кандидаты каталога для требования (top-8, без записи в БД)."""
    try:
        candidates = await matching_service.match_requirement(session, organization_id, requirement)
    except Exception:  # noqa: BLE001 — снимок не должен ломать применение; честный пустой
        return []
    return [matching_service.candidate_to_dict(c) for c in candidates[:8]]


async def _coverage_rows_for_requirement(
    session: AsyncSession, organization_id: str, rfq_id: str, requirement: Requirement,
) -> list[dict]:
    """Покрытие ЭТОГО требования версиями КП данного RFQ (read-only, на лету).

    Возвращает по строке на версию: {version_id, quote_id, version_number,
    coverage, explanation, linked_items_qty}. Порядок детерминированный
    (номер КП, номер версии).
    """
    classifications = await rcs.load_classifications(session, organization_id, [requirement.id])
    open_clars = await rcs.load_open_clarifications(session, organization_id, [requirement.id])
    unresolved = await rcs.load_unresolved_extract_links(session, organization_id, [requirement.id])
    rows: list[dict] = []
    versions = (await session.execute(
        select(QuoteVersion, Quote)
        .join(Quote, Quote.id == QuoteVersion.quote_id)
        .where(Quote.organization_id == organization_id, Quote.rfq_id == rfq_id,
               Quote.deleted_at.is_(None) if getattr(Quote, "deleted_at", None) is not None else True)
        .order_by(Quote.number, QuoteVersion.version_number))).all()
    for version, quote in versions:
        items = (await session.execute(select(QuoteItem).where(
            QuoteItem.quote_version_id == version.id,
            QuoteItem.requirement_id == requirement.id))).scalars().all()
        status, explanation = rcs._coverage_status(
            requirement, classifications.get(requirement.id),
            open_clars.get(requirement.id, []), list(items), unresolved.get(requirement.id, []))
        rows.append({
            "version_id": version.id, "quote_id": quote.id, "quote_number": quote.number,
            "version_number": version.version_number, "coverage": status,
            "explanation": explanation,
            "linked_items_qty": round(sum(float(i.quantity or 0) for i in items), 3),
        })
    return rows


async def _affected_refs(session: AsyncSession, organization_id: str,
                         rfq_id: str, requirement_id: str) -> list[dict]:
    """Зависимые результаты, актуальность которых затронута изменением требования."""
    refs: list[dict] = []
    links = (await session.execute(
        select(QuoteVersion, Quote)
        .join(Quote, Quote.id == QuoteVersion.quote_id)
        .where(Quote.organization_id == organization_id, Quote.rfq_id == rfq_id)
        .order_by(Quote.number, QuoteVersion.version_number))).all()
    for version, quote in links:
        n_items = len((await session.execute(select(QuoteItem.id).where(
            QuoteItem.quote_version_id == version.id,
            QuoteItem.requirement_id == requirement_id))).scalars().all())
        if n_items:
            refs.append({"type": "quote_version", "quote_id": quote.id,
                         "quote_number": quote.number, "version_id": version.id,
                         "version_number": version.version_number, "linked_items": n_items,
                         "note": "позиции версии КП связаны с требованием — проверьте актуальность"})
    return refs


async def _superseding_changes(
    session: AsyncSession, organization_id: str, requirement_id: str,
    reference_time, fields: list[str], current_clarification_id: str,
) -> list[dict]:
    """Более новые изменения затрагиваемых полей ПОСЛЕ reference_time (audit_logs).

    Источники «новизны»: ручная правка (UPDATE без метки этого уточнения),
    ручной подбор (MANUAL_MATCH), применение ответа на ДРУГОЕ уточнение.
    Собственные применения текущего уточнения (new_value.clarification_id ==
    current_clarification_id) новизной не считаются — повторный ответ по тому
    же уточнению (исправление клиентом) разрешён.
    """
    from app.models.system import AuditLog

    if reference_time is None:
        return []
    rows = (await session.execute(select(AuditLog).where(
        AuditLog.organization_id == organization_id,
        AuditLog.entity_type == "requirement",
        AuditLog.entity_id == requirement_id,
        AuditLog.action.in_(["UPDATE", "MANUAL_MATCH"]),
        AuditLog.created_at > reference_time))).scalars().all()
    superseding: list[dict] = []
    for row in rows:
        nv = row.new_value if isinstance(row.new_value, dict) else {}
        try:
            nv = json.loads(row.new_value) if isinstance(row.new_value, str) else nv
        except (ValueError, TypeError):
            nv = nv or {}
        if nv.get("clarification_id") == current_clarification_id:
            continue  # собственное применение этого же уточнения — не конкурент
        if row.action == "MANUAL_MATCH":
            superseding.append({"audit_id": row.id, "action": row.action,
                                "at": row.created_at.isoformat() if row.created_at else None,
                                "detail": "выполнен ручной подбор оборудования после вопроса"})
            continue
        touched = set(nv.keys()) & set(fields)
        if touched:
            superseding.append({"audit_id": row.id, "action": row.action,
                                "at": row.created_at.isoformat() if row.created_at else None,
                                "fields": sorted(touched)})
    return superseding


async def _other_open_clarifications(session: AsyncSession, organization_id: str,
                                     requirement_id: str, exclude_clarification_id: str) -> list[str]:
    rows = (await session.execute(select(ClarificationRequest.id).where(
        ClarificationRequest.organization_id == organization_id,
        ClarificationRequest.requirement_id == requirement_id,
        ClarificationRequest.status.in_(rcs.OPEN_CLARIFICATION_STATUSES),
        ClarificationRequest.id != exclude_clarification_id))).scalars().all()
    return list(rows)


async def apply_answer_to_requirement(
    session: AsyncSession, *, organization_id: str, rfq_id: str,
    clarification: ClarificationRequest, answer_id: str, requirement: Requirement,
    fields: dict, applied_by: str | None, source_note: str | None = None,
) -> RequirementAnswerApplication:
    """Применить значения ответа к требованию по детерминированной политике.

    Пишет: строку журнала (append-only), аудит old→new при изменении.
    НЕ коммитит и НЕ эмитит события — это делает вызывающий endpoint
    (единая транзакция ANSWER).
    """
    before_snapshot = _requirement_snapshot(requirement)
    matching_before = await _matching_snapshot(session, organization_id, requirement)
    coverage_before = await _coverage_rows_for_requirement(
        session, organization_id, rfq_id, requirement)

    parsed: dict = {}
    for field, raw in (fields or {}).items():
        parsed[field] = parse_field_value(field, raw)

    status = "RECORDED"
    reason_bits: list[str] = []
    applied_fields: dict = {}
    changed_fields: list[str] = []

    if parsed:
        reference_time = clarification.sent_at or clarification.created_at
        superseding = await _superseding_changes(
            session, organization_id, requirement.id, reference_time,
            sorted(parsed.keys()), clarification.id)
        differs = {f: v for f, v in parsed.items()
                   if before_snapshot.get(f) != (v.isoformat() if hasattr(v, "isoformat") else v)}
        if requirement.status == "APPROVED" and differs:
            status = "CONFLICT"
            reason_bits.append(
                "ответ противоречит подтверждённому состоянию (требование APPROVED) — "
                "значения НЕ применены; разрешите конфликт штатной правкой требования "
                "(PATCH, право requirement.update) — предложенные значения сохранены здесь")
        elif superseding:
            status = "SUPERSEDED"
            detail = "; ".join(
                s.get("detail") or f"поля {','.join(s.get('fields') or [])} изменены ({s['action']})"
                for s in superseding)
            reason_bits.append(
                f"запоздавший ответ: после отправки вопроса уже изменено более новой записью "
                f"({detail}) — НЕ применено; явное применение возможно штатной правкой требования")
        else:
            for field, value in parsed.items():
                setattr(requirement, field, value)
            changed_fields = _changed_content_fields(before_snapshot, _requirement_snapshot(requirement))
            if changed_fields:
                applied_fields = {
                    f: {"from": before_snapshot.get(f),
                        "to": _requirement_snapshot(requirement).get(f)}
                    for f in changed_fields}
                status = "APPLIED"
                reason_bits.append("значения ответа применены к требованию")
                if any(f in MATCH_FIELDS for f in changed_fields) and requirement.matched_equipment_id:
                    reason_bits.append(
                        "изменены поля, влияющие на подбор, — существующая привязка оборудования "
                        "может потребовать перепроверки (см. сравнение подбора до/после)")
            else:
                status = "APPLIED"
                reason_bits.append("ответ подтверждает текущие значения — изменений нет")

    if status == "APPLIED":
        other_open = await _other_open_clarifications(
            session, organization_id, requirement.id, clarification.id)
        if other_open:
            status = "PARTIAL"
            reason_bits.append(
                f"по требованию остаются открытые уточнения ({len(other_open)}) — "
                "частичный ответ не закрывает вопрос целиком")

    after_snapshot = _requirement_snapshot(requirement)
    matching_after = await _matching_snapshot(session, organization_id, requirement)
    coverage_after = await _coverage_rows_for_requirement(
        session, organization_id, rfq_id, requirement)
    affected = await _affected_refs(session, organization_id, rfq_id, requirement.id)

    if changed_fields:
        await audit_service.audit(
            session, entity_type="requirement", entity_id=requirement.id, action="UPDATE",
            old_value={f: before_snapshot.get(f) for f in changed_fields},
            new_value={**{f: after_snapshot.get(f) for f in changed_fields},
                       "clarification_id": clarification.id, "answer_id": answer_id,
                       "basis": "применён ответ на уточнение (C1)"},
            organization_id=organization_id, user_id=applied_by)

    application = RequirementAnswerApplication(
        organization_id=organization_id,
        clarification_id=clarification.id,
        answer_id=answer_id,
        requirement_id=requirement.id,
        status=status,
        applied_fields=applied_fields,
        requirement_before=before_snapshot,
        requirement_after=after_snapshot,
        matching_before=matching_before,
        matching_after=matching_after,
        coverage_before=coverage_before,
        coverage_after=coverage_after,
        affected_refs=affected,
        reason="; ".join(reason_bits) or (source_note or None),
        applied_by=applied_by,
    )
    session.add(application)
    await session.flush()
    return application


def application_to_dict(a: RequirementAnswerApplication) -> dict:
    return {
        "id": a.id, "status": a.status, "applied_fields": a.applied_fields or {},
        "requirement_before": a.requirement_before or {}, "requirement_after": a.requirement_after or {},
        "matching_before": a.matching_before or [], "matching_after": a.matching_after or [],
        "coverage_before": a.coverage_before or [], "coverage_after": a.coverage_after or [],
        "affected_refs": a.affected_refs or [], "reason": a.reason,
        "reanalysis_job_id": a.reanalysis_job_id, "applied_by": a.applied_by,
        "created_at": a.created_at,
    }


async def application_for_answer(session: AsyncSession, organization_id: str,
                                 answer_id: str) -> RequirementAnswerApplication | None:
    return (await session.execute(select(RequirementAnswerApplication).where(
        RequirementAnswerApplication.organization_id == organization_id,
        RequirementAnswerApplication.answer_id == answer_id))).scalars().first()


async def applications_for_answers(session: AsyncSession, organization_id: str,
                                   answer_ids: list[str]) -> dict[str, RequirementAnswerApplication]:
    if not answer_ids:
        return {}
    rows = (await session.execute(select(RequirementAnswerApplication).where(
        RequirementAnswerApplication.organization_id == organization_id,
        RequirementAnswerApplication.answer_id.in_(answer_ids)))).scalars().all()
    return {a.answer_id: a for a in rows}


async def reanalysis_statuses(session: AsyncSession, organization_id: str,
                              job_ids: list[str]) -> dict[str, str]:
    """ФАКТИЧЕСКИЙ статус повторного анализа по Job (единственный источник истины).

    Применение никогда не публикует повторный анализ как выполненный: статус
    читается живьём. NOT_SCHEDULED (job ещё не поставлен подписчиком) — честное
    состояние, а не скрытая ошибка.
    """
    if not job_ids:
        return {}
    from app.models.system import Job

    rows = (await session.execute(select(Job.id, Job.status).where(
        Job.organization_id == organization_id, Job.id.in_(set(job_ids))))).all()
    return {jid: status for jid, status in rows}


async def rfq_of_requirement(session: AsyncSession, organization_id: str,
                             requirement_id: str) -> Rfq | None:
    req = (await session.execute(select(Requirement).where(
        Requirement.id == requirement_id,
        Requirement.organization_id == organization_id))).scalars().first()
    if not req:
        return None
    return (await session.execute(select(Rfq).where(
        Rfq.id == req.rfq_id, Rfq.organization_id == organization_id))).scalars().first()
