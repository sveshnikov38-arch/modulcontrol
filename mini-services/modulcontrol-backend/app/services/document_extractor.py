"""Извлечение требований из табличных позиций документа + первичный матчинг (ТЗ 9 ч.2, 5.14).

HARDENING II §3 — безопасное повторное извлечение (re-extraction):

Прежнее поведение (удаляло историю связей) устранено: (повторное) извлечение
БОЛЬШЕ НЕ УДАЛЯЕТ требования. Удаление разрушало связи:
  clarification_requests.requirement_id  (SET NULL) — уточнения отвязывались;
  requirement_classifications            (CASCADE)  — классификация человека терялась;
  quote_items.requirement_id             (SET NULL) — покрытие КП обнулялось;
  specification_items.source_requirement_id (SET NULL) — lineage проекта рвался.

Сопоставление прежних и новых требований — по устойчивым признакам источника,
без «сходства текста/названия/цены/позиции» (ТЗ §3):

  1. ARTICLE_EXACT           — нормализованный артикул совпадает (устойчивый
                               идентификатор источника) → переиспользование
                               строки IN-PLACE (id сохраняется → все связи
                               уточнений/классификации/КП/спецификации целы).
  2. SOURCE_FRAGMENT_UNIQUE  — исходный фрагмент документа уникален среди
                               прежних требований → подтверждённое
                               восстановление lineage (ТЗ §7 тест 3).
  3. TUPLE_EXACT_MULTISET    — ПОЛНОЕ совпадение состава строк
                               (наименование+объём+ед. как мультимножество):
                               документ не изменился → идемпотентность без
                               создания дублей; попарное соответствие
                               не утверждается (строки неразличимы).
  4. без устойчивого признака → создаётся НОВОЕ требование; прежнее
                               ОСТАЁТСЯ доступным (SUPERSEDED, история не
                               удаляется); попытка связи по совпадению
                               наименования пишется в журнал
                               (requirement_extract_links) со статусом
                               NEEDS_REVIEW — ответы клиента и классификация
                               НЕ переносятся до подтверждения человеком.

ОБЛАСТЬ СОПОСТАВЛЕНИЯ: требования, изначально созданные ИЗ ДОКУМЕНТОВ этого
RFQ (source_document_id IS NOT NULL) — повторное извлечение (тот же документ
или новая версия документа клиента) считается обновлением документального
источника; каждое решение журнализируется. Требования других каналов
(импорт Excel/письмо — без source_document_id) не затрагиваются. MATCHED-
требования (подтверждённая работа менеджера) не трогаются и защищены от
дублей; APPROVED-требования не перезаписываются и не списываются автоматически.
"""
from __future__ import annotations

import json
import logging
from collections import Counter

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import audit as audit_service
from app.core.db import utcnow
from app.domain import workflows
from app.domain.matching import normalize_article
from app.models.commercial import Requirement, RequirementExtractLink, RequirementParameter
from app.services.matching_service import candidate_to_dict, match_requirement

logger = logging.getLogger(__name__)


def _tuple_key(name: str, quantity, unit) -> tuple[str, float | None, str]:
    return ((name or "").strip().lower(),
            float(quantity) if quantity is not None else None,
            (unit or "").strip().lower())


def _fragment_of(sheet, name: str) -> str:
    return f"{sheet or ''}: {name}"


async def extract_requirements_from_items(
    session: AsyncSession, *, organization_id: str, rfq_id: str, items: list[dict],
    document_id: str | None = None, document_version_id: str | None = None,
) -> list[dict]:
    """Создаёт/переиспользует requirements из строк таблицы с source lineage до документа.

    Идемпотентно (HARDENING II §3): повторное извлечение НЕизменённого документа
    сохраняет id требований и все их связи (уточнения, классификация, позиции
    КП, спецификация) и не создаёт дублей. Изменённый документ создаёт новые
    требования, прежние остаются доступными со статусом SUPERSEDED (история не
    удаляется). MATCHED-требования не трогаем — подтверждённая работа человека.
    """
    reused = 0
    skipped_duplicates = 0
    superseded = 0
    links: list[RequirementExtractLink] = []

    def _link(**kw) -> RequirementExtractLink:
        row = RequirementExtractLink(
            organization_id=organization_id, rfq_id=rfq_id,
            source_document_id=document_id, source_document_version_id=document_version_id, **kw)
        session.add(row)
        links.append(row)
        return row

    # Прежние документальные требования RFQ: переиспользуются/списываются, не
    # удаляются (HARDENING II §3). source_document_id IS NOT NULL — сопоставление
    # внутри документального канала (новая версия документа клиента — то же
    # источник); импортные требования (Excel/письмо) не затрагиваются.
    # SUPERSEDED исключены — уже списаны прошлым запуском (не плодим записи).
    stale: list[Requirement] = []
    if document_id:
        stale = (await session.execute(
            select(Requirement).where(
                Requirement.rfq_id == rfq_id,
                Requirement.source_document_id.is_not(None),
                Requirement.matched_equipment_id.is_(None),
                Requirement.status != "SUPERSEDED",
            ).order_by(Requirement.line_number, Requirement.created_at))).scalars().all()

    # MATCHED-требования RFQ (подтверждённая работа менеджера, любой документ) —
    # не создаём дублей (прежнее поведение сохранено и расширено на канал).
    bound_rows = (await session.execute(
        select(Requirement).where(
            Requirement.rfq_id == rfq_id,
            Requirement.matched_equipment_id.is_not(None),
        ))).scalars().all()
    bound_keys = {_tuple_key(r.name, r.quantity, r.unit) for r in bound_rows}

    used_stale: set[str] = set()

    def _take_tuple_candidate(key: tuple) -> Requirement | None:
        for r in stale:
            if r.id in used_stale:
                continue
            if _tuple_key(r.name, r.quantity, r.unit) == key:
                return r
        return None

    def _count_free_fragment(fragment: str) -> int:
        return sum(1 for r in stale
                   if r.id not in used_stale and (r.source_fragment or "").strip() == fragment)

    created = []
    seq = (await session.execute(
        select(Requirement).where(Requirement.rfq_id == rfq_id))).scalars().all()
    line_no = len(seq) + 1

    for item in items:
        article = item.get("article")
        name = item.get("name") or "Позиция"
        quantity = item.get("quantity")
        unit = item.get("unit") or "шт"
        fragment = _fragment_of(item.get("sheet", ""), name)
        key = _tuple_key(name, quantity, unit)
        compared = {"incoming": {"name": name, "quantity": quantity, "unit": unit,
                                 "article": article, "fragment": fragment}}

        # 0) прежняя защита работы человека: позиция совпадает с MATCHED-требованием
        if key in bound_keys:
            skipped_duplicates += 1
            matched_req = next((r for r in bound_rows
                                if _tuple_key(r.name, r.quantity, r.unit) == key), None)
            _link(old_requirement_id=matched_req.id if matched_req else None,
                  new_requirement_id=None, basis="EQUIPMENT_TUPLE_MATCH",
                  decision="SKIPPED_EQUIPMENT_MATCHED", status="AUTO_CONFIRMED",
                  detail=json.dumps({"reason": "строка совпадает с MATCHED-требованием "
                                               "(подтверждённая работа менеджера) — дубль не создаётся",
                                     **compared}, ensure_ascii=False))
            continue

        target: Requirement | None = None
        basis: str | None = None

        # 1) устойчивый идентификатор источника — артикул (нормализованное равенство)
        norm_article = normalize_article(article) if article else None
        if norm_article:
            cand = next((r for r in stale if r.id not in used_stale and r.article
                         and normalize_article(r.article) == norm_article), None)
            if cand:
                target, basis = cand, "ARTICLE_EXACT"

        # 2) уникальный исходный фрагмент документа (якорь источника)
        if target is None and fragment.strip() and _count_free_fragment(fragment.strip()) == 1:
            cand = next((r for r in stale if r.id not in used_stale
                         and (r.source_fragment or "").strip() == fragment.strip()), None)
            if cand:
                target, basis = cand, "SOURCE_FRAGMENT_UNIQUE"

        # 3) полное совпадение состава строк (мультимножество) — документ не изменился
        if target is None:
            cand = _take_tuple_candidate(key)
            if cand:
                target, basis = cand, "TUPLE_EXACT_MULTISET"

        if target is not None:
            if target.status == "APPROVED":
                # человек утвердил требование — содержимое не перезаписывается
                # (история подтверждений не переписывается), дубль не создаётся
                used_stale.add(target.id)
                _link(old_requirement_id=target.id, new_requirement_id=target.id,
                      basis=basis, decision="KEPT_APPROVED", status="AUTO_CONFIRMED",
                      detail=json.dumps({"reason": "требование утверждено человеком — "
                                                   "содержимое не изменяется повторным извлечением",
                                         **compared}, ensure_ascii=False))
                created.append({"requirement_id": target.id, "name": target.name,
                                "status": target.status, "reused": True, "kept_approved": True})
                reused += 1
                continue

            # переиспользование IN-PLACE: id сохраняется → связи (уточнения,
            # классификация, позиции КП, спецификация) не разрываются
            changes: dict = {}
            if (target.name or "") != name:
                changes["name"] = {"from": target.name, "to": name}
            old_q = float(target.quantity) if target.quantity is not None else None
            if old_q != (float(quantity) if quantity is not None else None):
                changes["quantity"] = {"from": old_q, "to": quantity}
            if (target.unit or "") != (unit or ""):
                changes["unit"] = {"from": target.unit, "to": unit}
            if article and (target.article or "") != article:
                changes["article"] = {"from": target.article, "to": article}
            if (target.source_fragment or "") != fragment:
                changes["source_fragment"] = {"from": target.source_fragment, "to": fragment}

            target.name = name
            target.quantity = quantity
            target.unit = unit
            if article:
                target.article = article
            target.source_fragment = fragment
            if document_version_id:
                target.source_document_version_id = document_version_id
            # статус не понижаем: CLARIFICATION (открытый вопрос) и APPROVED
            # переживают повторное извлечение (ТЗ §7 тест 7); UNKNOWN/EXTRACTED
            # участвуют в штатном автоподборе, как и при первом извлечении
            candidates = []
            if target.status in ("UNKNOWN", "EXTRACTED"):
                candidates = await match_requirement(session, organization_id, target)
                if candidates and candidates[0].result == "MATCHED":
                    target.matched_equipment_id = candidates[0].equipment_id
                    target.status = "MATCHED"
                    target.confidence = candidates[0].score
            # артикульный параметр — upsert без удаления истории параметров
            if article:
                existing_param = (await session.execute(
                    select(RequirementParameter).where(
                        RequirementParameter.requirement_id == target.id,
                        RequirementParameter.parameter_name == "article"))).scalars().first()
                if existing_param:
                    existing_param.value_text = article
                    existing_param.normalized_value = normalize_article(article)
                else:
                    session.add(RequirementParameter(
                        requirement_id=target.id, parameter_name="article", value_text=article,
                        normalized_value=normalize_article(article), source="DOCUMENT", confidence=0.9))
            used_stale.add(target.id)
            reused += 1
            _link(old_requirement_id=target.id, new_requirement_id=target.id,
                  basis=basis, decision="AUTO_REUSED", status="AUTO_CONFIRMED",
                  detail=json.dumps({"changes": changes, **compared}, ensure_ascii=False))
            created.append({"requirement_id": target.id, "name": target.name,
                            "status": target.status, "reused": True,
                            "match": candidate_to_dict(candidates[0]) if target.status == "MATCHED" and candidates else None})
            continue

        # 4) без устойчивого признака: кандидаты по совпадению наименования —
        #    НЕ подтверждённая связь (ТЗ §3: не сопоставлять по сходству названия);
        #    записываем попытку в журнал со статусом NEEDS_REVIEW, создаём новое
        #    требование; ответы/классификация НЕ переносятся.
        name_key = name.strip().lower()
        candidates_old = [r for r in stale if r.id not in used_stale
                          and (r.name or "").strip().lower() == name_key]
        req = Requirement(
            organization_id=organization_id, rfq_id=rfq_id, line_number=line_no,
            name=name,
            article=article, quantity=quantity, unit=unit,
            status="EXTRACTED", confidence=0.85 if article else 0.7,
            source_document_id=document_id, source_document_version_id=document_version_id,
            source_fragment=fragment,
        )
        session.add(req)
        await session.flush()
        line_no += 1
        if article:
            session.add(RequirementParameter(
                requirement_id=req.id, parameter_name="article", value_text=article,
                normalized_value=normalize_article(article), source="DOCUMENT", confidence=0.9,
            ))
        # Матчинг с каталогом (детерминированный, ТЗ 7.13)
        candidates = await match_requirement(session, organization_id, req)
        if candidates:
            best = candidates[0]
            if best.result == "MATCHED":
                req.matched_equipment_id = best.equipment_id
                req.status = "MATCHED"
                req.confidence = best.score
        if candidates_old:
            _link(old_requirement_id=candidates_old[0].id, new_requirement_id=req.id,
                  basis="NAME_SIMILARITY_CANDIDATE", decision="CREATED_NEW",
                  status="NEEDS_REVIEW",
                  detail=json.dumps({"reason": "совпадает наименование, устойчивый "
                                               "идентификатор (артикул/фрагмент) отсутствует — связь "
                                               "требует ручной проверки; ответы и классификация "
                                               "не перенесены", **compared}, ensure_ascii=False))
        else:
            _link(old_requirement_id=None, new_requirement_id=req.id,
                  basis="NO_STABLE_MATCH", decision="CREATED_NEW", status="AUTO_CONFIRMED",
                  detail=json.dumps({"reason": "устойчивого совпадения с прежними "
                                               "требованиями документа нет", **compared}, ensure_ascii=False))
        created.append({"requirement_id": req.id, "name": req.name, "status": req.status,
                        "match": candidate_to_dict(candidates[0]) if candidates else None})

    # 5) прежние требования без пары в повторном извлечении: остаются доступными
    #    (история не удаляется), списываются со статусом SUPERSEDED
    linked_old_ids = {lk.old_requirement_id for lk in links if lk.old_requirement_id}
    for r in stale:
        if r.id in used_stale:
            continue
        if r.id in linked_old_ids:
            # попытка связи уже записана (CREATED_NEW + NEEDS_REVIEW) — прежнее
            # требование получает преемника, помечаем списанным
            if r.status != "APPROVED" and workflows.can_transition("REQUIREMENT", r.status, "SUPERSEDED"):
                r.status = "SUPERSEDED"
                superseded += 1
            continue
        if r.status == "APPROVED":
            _link(old_requirement_id=r.id, new_requirement_id=None, basis="NO_STABLE_MATCH",
                  decision="KEPT_APPROVED", status="NEEDS_REVIEW",
                  detail=json.dumps({"reason": "утверждённое требование отсутствует в "
                                               "повторном извлечении — оставлено как есть, требуется проверка"},
                                    ensure_ascii=False))
            continue
        old_status = r.status
        if workflows.can_transition("REQUIREMENT", old_status, "SUPERSEDED"):
            r.status = "SUPERSEDED"
        superseded += 1
        _link(old_requirement_id=r.id, new_requirement_id=None, basis="NO_STABLE_MATCH",
              decision="SUPERSEDED_NO_COUNTERPART", status="NEEDS_REVIEW",
              detail=json.dumps({"reason": "строка отсутствует в повторном извлечении "
                                           "и не имеет устойчивого совпадения; требование осталось "
                                           "доступным (SUPERSEDED)", "previous_status": old_status},
                                ensure_ascii=False))

    if links or reused or skipped_duplicates or superseded:
        await audit_service.audit(
            session, entity_type="rfq", entity_id=rfq_id, action="REQUIREMENT_REEXTRACT",
            old_value=None,
            new_value={"document_id": document_id, "document_version_id": document_version_id,
                       "items": len(items), "reused": reused, "created": len(created) - reused,
                       "skipped_duplicates": skipped_duplicates, "superseded": superseded,
                       "links_total": len(links),
                       "needs_review": sum(1 for lk in links if lk.status == "NEEDS_REVIEW")},
            organization_id=organization_id, user_id=None, actor_type="WORKER",
            source="EXTRACTION")
    logger.info("requirements extract: rfq=%s doc=%s reused=%s created=%s skipped=%s superseded=%s links=%s",
                rfq_id, document_id, reused, len(created) - reused, skipped_duplicates, superseded, len(links))
    await session.commit()
    return created
