"""AI Assistant — единая точка входа в данные (ТЗ 27 ч.1, Part 11 §11.52-11.56, Part 6 §6.35-6.37).

Ответ строится из данных системы (не выдумывается): ANSWER / WHY / EVIDENCE / IMPACT / ACTION.
Действия возвращаются с requires_confirmation (Human-in-the-loop, ТЗ 5.38, 6.37).
"""
from __future__ import annotations

import json

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.finance import Issue, Risk
from app.models.projects import ChangeRequest, Project
from app.models.execution import Task
from app.models.supply import Shortage
from app.models.documents import Document
from app.services.truth_service import build_project_truth


async def build_assistant_answer(session: AsyncSession, *, organization_id: str, user_id: str | None,
                                 message: str, ui_context: dict) -> dict:
    q = (message or "").lower()
    citations: list[dict] = []
    actions: list[dict] = []

    # Контекст проекта из текущего экрана (ТЗ 6.36)
    project_id = ui_context.get("project_id")

    def cite(entity_type: str, entity_id: str, label: str, url: str | None = None) -> dict:
        return {"entity_type": entity_type, "entity_id": entity_id, "label": label, "url": url}

    # 1) «Что требует моего внимания?» — сводка (ТЗ 50 ч.2; roadmap §C-10 кр.5:
    # 6 источников — Issues/задачи/финриски/недопоставки/документы/изменения)
    if any(k in q for k in ("внимания", "требует", "что сейчас", "сводка", "summary")) or not q:
        issues = (await session.execute(select(Issue).where(
            Issue.organization_id == organization_id, Issue.status.notin_(["CLOSED", "REJECTED", "RESOLVED"])
        ).order_by(Issue.severity.desc()).limit(5))).scalars().all()
        shortages = (await session.execute(select(func.count(Shortage.id)).where(
            Shortage.organization_id == organization_id, Shortage.status == "OPEN"))).scalar() or 0
        tasks = (await session.execute(select(func.count(Task.id)).where(
            Task.organization_id == organization_id, Task.status.notin_(["DONE", "CANCELLED"])))).scalar() or 0
        docs = (await session.execute(select(func.count(Document.id)).where(
            Document.organization_id == organization_id, Document.status == "REVIEW_REQUIRED"))).scalar() or 0
        # финриски: открытые проблемы с ненулевым финансовым влиянием (ТЗ 50 ч.2)
        fin_risk = (await session.execute(
            select(func.coalesce(func.sum(Issue.financial_impact), 0)).where(
                Issue.organization_id == organization_id,
                Issue.status.notin_(["CLOSED", "REJECTED", "RESOLVED"]),
                Issue.financial_impact.isnot(None), Issue.financial_impact != 0))).scalar() or 0
        fin_risk_count = (await session.execute(select(func.count(Issue.id)).where(
            Issue.organization_id == organization_id,
            Issue.status.notin_(["CLOSED", "REJECTED", "RESOLVED"]),
            Issue.financial_impact.isnot(None), Issue.financial_impact != 0))).scalar() or 0
        # изменения: открытые change requests (ТЗ 26 ч.2; статусная конвенция
        # согласована с truth_service/closure_service)
        changes = (await session.execute(select(func.count(ChangeRequest.id)).where(
            ChangeRequest.organization_id == organization_id,
            ChangeRequest.status.notin_(["APPROVED", "REJECTED", "CANCELLED", "IMPLEMENTED"])))).scalar() or 0
        lines = []
        if issues:
            lines.append("Открытые проблемы:")
            for i in issues:
                lines.append(f"• [{i.severity}] {i.number} — {i.title}")
            citations.extend(cite("issue", i.id, i.number) for i in issues[:3])
        if fin_risk_count:
            lines.append(f"Финриски: {fin_risk_count} проблем с финансовым влиянием, суммарно {fin_risk:,.0f}.")
        if shortages:
            lines.append(f"Открытых недопоставок: {shortages}.")
        if tasks:
            lines.append(f"Активных задач: {tasks}.")
        if docs:
            lines.append(f"Документов на проверку: {docs}.")
        if changes:
            lines.append(f"Открытых изменений (change requests): {changes}.")
        if not lines:
            lines.append("Критичных проблем не найдено.")
        return {"answer": "\n".join(lines), "why": None, "impact": None,
                "evidence": citations, "recommended_action": None, "confidence_level": "HIGH",
                "actions": []}

    # 1b) Вопросы к базе знаний (MASTER SPEC W7; ТЗ 27 ч.1, 57 ч.1): ответ из
    # ПОДТВЕРЖДЁННЫХ знаний с источниками (кандидаты помечаются — они не
    # подтверждены и не выдаются за корпоративное знание).
    if any(k in q for k in ("знани", "политик", "правил", "аналог", "как принят", "типовые ошиб")):
        from app.models.ai import KnowledgeEntry

        kn = select(KnowledgeEntry).where(
            KnowledgeEntry.organization_id == organization_id,
            KnowledgeEntry.status.in_(["APPROVED", "CANDIDATE"]))
        if project_id:
            kn = kn.where(or_(KnowledgeEntry.entity_id == project_id,
                              KnowledgeEntry.entity_id.is_(None)))
        # поисковые слова (без стоп-слов): совпадение по ЛЮБОМУ слову —
        # иначе полная фраза LIKE не находит релевантные знания
        stopwords = {"какая", "какой", "какие", "как", "что", "где", "почему", "это",
                     "для", "по", "и", "в", "на", "с", "о", "есть", "ли"}
        words = [w.strip(".,?!:;") for w in q.split() if len(w.strip(".,?!:;")) > 2
                 and w.strip(".,?!:;") not in stopwords][:6]
        if words:
            from sqlalchemy import or_ as _or

            conds = []
            for w in words:
                pattern = f"%{w.lower()}%"
                conds.append(func.lower(KnowledgeEntry.title).like(pattern))
                conds.append(func.lower(KnowledgeEntry.content).like(pattern))
            kn = kn.where(_or(*conds))
        rows = (await session.execute(kn.limit(5))).scalars().all()
        if rows:
            lines = ["Найдено в базе знаний:"]
            for k in rows:
                prefix = "" if k.status == "APPROVED" else " (НЕ подтверждено — кандидат)"
                lines.append(f"• [{k.type}] {k.title}{prefix}: {(k.content or '')[:200]}")
                citations.append(cite("knowledge", k.id, k.title))
            # аудит использования знаний ассистентом (used_by_type=AGENT)
            from app.models.ai import KnowledgeUsageLog

            for k in rows:
                session.add(KnowledgeUsageLog(
                    organization_id=organization_id, entry_id=k.id,
                    used_by_type="AGENT", agent_code="ASSISTANT",
                    context_entity_type="project" if project_id else None,
                    context_entity_id=project_id, query=q[:512]))
            return {"answer": "\n".join(lines), "why": None, "impact": None,
                    "evidence": citations, "recommended_action": None,
                    "confidence_level": "HIGH" if all(k.status == "APPROVED" for k in rows) else "MEDIUM",
                    "actions": []}
    # 2) Действия: создание задачи/письма — только через подтверждение
    # (ТЗ 51 ч.2, 11.37). W17-FINAL S5: ВЕТКА ПРИОРИТЕТНЕЕ проектной сводки —
    # явное намерение действия ("создай задачу …") при наличии project-контекста
    # не должно глотаться сводкой проекта (navi-действие без подтверждения).
    if "создай задачу" in q or "создать задачу" in q:
        actions.append({
            "type": "CREATE_TASK", "requires_confirmation": True,
            "payload": {"title": message.split("задачу", 1)[-1].strip(" .") or "Задача от AI Assistant",
                        "source": "AI", "project_id": project_id},
        })
        return {"answer": "Могу создать задачу. Подтвердите действие.", "why": None, "impact": None,
                "evidence": [], "recommended_action": "Подтвердите создание задачи", "confidence_level": "HIGH",
                "actions": actions}

    # 2a) Вопрос о конкретном проекте
    if project_id or ("проект" in q and ("почему" in q or "риск" in q or "не так" in q or "тормозит" in q)):
        pid = project_id
        if not pid:
            # поиск проекта по номеру/названию в вопросе
            projects = (await session.execute(select(Project).where(Project.organization_id == organization_id))).scalars().all()
            for p in projects:
                if p.number.lower() in q or p.name.lower() in q:
                    pid = p.id
                    break
            if not pid and projects:
                pid = projects[0].id
        if pid:
            truth = await build_project_truth(session, pid)
            t = truth.totals
            project = (await session.execute(select(Project).where(Project.id == pid))).scalar_one()
            issues = (await session.execute(select(Issue).where(
                Issue.project_id == pid, Issue.status.notin_(["CLOSED", "REJECTED"])))).scalars().all()
            why_parts = []
            impact = None
            for i in issues:
                why_parts.append(f"{i.title}" + (f" (влияние {i.financial_impact:,.0f})" if i.financial_impact else ""))
                citations.append(cite("issue", i.id, i.number, f"/issues/{i.id}"))
            if t["shortage"]:
                why_parts.append(f"Недопоставка {t['shortage']:g} из {t['agreed']:g}")
            if truth.documents_missing:
                why_parts.append("Отсутствуют документы: " + ", ".join(truth.documents_missing))
            if truth.financial.get("revenue"):
                margin = truth.financial["margin"]
                margin_pct = margin / truth.financial["revenue"] * 100 if truth.financial["revenue"] else 0
                impact = f"Маржа: {margin:,.0f} ({margin_pct:.1f}%)"
            answer = f"Проект «{project.name}»: согласовано {t['agreed']:g}, заказано {t['ordered']:g}, " \
                     f"поставлено {t['delivered']:g}, установлено {t['installed']:g}, принято {t['approved']:g}."
            if why_parts:
                answer += "\n\nОсновные причины внимания:\n" + "\n".join(f"• {w}" for w in why_parts)
            actions.append({
                "type": "NAVIGATE", "requires_confirmation": False,
                "payload": {"url": f"/projects/{pid}", "label": "Открыть Project Truth"},
            })
            return {"answer": answer, "why": "; ".join(why_parts) or "Отклонений не обнаружено",
                    "impact": impact, "evidence": citations, "recommended_action": None,
                    "confidence_level": "HIGH", "actions": actions}


    if "письмо" in q and ("подготовь" in q or "сформируй" in q):
        return {"answer": "Готов подготовить черновик письма. Уточните адресата и тему — отправка возможна "
                          "только после вашего утверждения (Human-in-the-loop).", "why": None, "impact": None,
                "evidence": [], "recommended_action": None, "confidence_level": "MEDIUM", "actions": []}

    # 4) Свободный вопрос — LLM поверх компактного контекста системы (ТЗ 27 ч.1, 11.52-11.56).
    #    Ответ строго на основе данных (grounding), fallback — поиск по системе.
    context_lines: list[str] = []
    try:
        projects = (await session.execute(select(Project).where(
            Project.organization_id == organization_id).limit(6))).scalars().all()
        for p in projects:
            try:
                truth = await build_project_truth(session, p.id)
                t = truth.totals
                context_lines.append(
                    f"Проект {p.name} ({p.number}): статус {p.status}, здоровье {p.health_status}; "
                    f"согласовано {t['agreed']:g}, заказано {t['ordered']:g}, поставлено {t['delivered']:g}, "
                    f"недопоставка {t['shortage']:g}")
            except Exception:  # noqa: BLE001 — truth может не построиться, проект всё равно показываем
                context_lines.append(f"Проект {p.name} ({p.number}): статус {p.status}")
        open_issues = (await session.execute(select(Issue).where(
            Issue.organization_id == organization_id,
            Issue.status.notin_(["CLOSED", "REJECTED", "RESOLVED"])).limit(5))).scalars().all()
        for i in open_issues:
            context_lines.append(f"Проблема [{i.severity}] {i.number}: {i.title}"
                                 + (f", финансовое влияние {i.financial_impact:,.0f}" if i.financial_impact else ""))
        shortages_n = (await session.execute(select(func.count(Shortage.id)).where(
            Shortage.organization_id == organization_id, Shortage.status == "OPEN"))).scalar() or 0
        tasks_n = (await session.execute(select(func.count(Task.id)).where(
            Task.organization_id == organization_id, Task.status.notin_(["DONE", "CANCELLED"])))).scalar() or 0
        docs_n = (await session.execute(select(func.count(Document.id)).where(
            Document.organization_id == organization_id, Document.status == "REVIEW_REQUIRED"))).scalar() or 0
        context_lines.append(f"Открытых недопоставок: {shortages_n}; активных задач: {tasks_n}; "
                             f"документов на проверке: {docs_n}.")
    except Exception:  # noqa: BLE001 — контекст не собрался, LLM всё равно отвечает по общим правилам
        context_lines = ["Контекст системы временно недоступен."]

    assistant_schema = {
        "type": "object",
        "properties": {
            "answer": {"type": "string"},
            "why": {"type": ["string", "null"]},
            "impact": {"type": ["string", "null"]},
            "recommended_action": {"type": ["string", "null"]},
            "confidence_level": {"type": "string", "enum": ["HIGH", "MEDIUM", "LOW"]},
        },
        "required": ["answer"],
    }
    try:
        from app.ai.gateway import generate as ai_generate

        result = await ai_generate(
            session, agent_code="assistant.chat", task_type="FREEFORM_ANSWER",
            organization_id=organization_id, entity_type=None, entity_id=None,
            system_prompt=(
                "Ты — AI-ассистент SaaS-платформы MODULCONTROL (сквозной контроль коммерческого цикла: "
                "RFQ → КП → договор → проект → закупка → поставка → монтаж → handover). "
                "Отвечай ТОЛЬКО на основе приведённого контекста системы; не выдумывай цифры и факты. "
                "Отвечай по-русски, кратко и по делу (до ~120 слов). "
                "Строго JSON-объект: {answer, why, impact, recommended_action, confidence_level}, "
                "где answer — готовый ответ пользователю."),
            user_prompt=f"Вопрос пользователя: {message}\n\nКонтекст системы:\n" + "\n".join(context_lines),
            json_schema=assistant_schema, policy="BALANCED",
            prompt_name="assistant.freeform", prompt_version=1,
        )
        value = result.value if isinstance(result.value, dict) else {"answer": str(result.value)}
        if value.get("status") == "MOCK_NO_RESPONSE":
            # LLM-провайдер недоступен, шлюз вернул заглушку → детерминированный поиск.
            raise RuntimeError("llm_unavailable")
        answer_text = str(value.get("answer") or "").strip() or "Не удалось сформировать ответ."
        confidence = str(value.get("confidence_level") or "MEDIUM").upper()
        if confidence not in ("HIGH", "MEDIUM", "LOW"):
            confidence = "MEDIUM"
        return {"answer": answer_text,
                "why": value.get("why"), "impact": value.get("impact"),
                "evidence": citations, "recommended_action": value.get("recommended_action"),
                "confidence_level": confidence, "actions": actions}
    except Exception:  # noqa: BLE001 — LLM недоступен: прежний детерминированный ответ поиском
        from app.services.search_service import global_search

        found = await global_search(session, organization_id, message[:64], limit=5)
        answer = "Вот что найдено в системе по запросу:\n" + "\n".join(
            f"• {r['entity_type']}: {r['title']}" for r in found) if found else \
            "Не нашёл данных по запросу. Попробуйте уточнить номер проекта, проблемы или спросите: «что требует моего внимания?»"
        citations.extend(cite(r["entity_type"], r["entity_id"], r.get("number") or r["title"]) for r in found)
        return {"answer": answer, "why": None, "impact": None, "evidence": citations,
                "recommended_action": None, "confidence_level": "MEDIUM", "actions": []}
