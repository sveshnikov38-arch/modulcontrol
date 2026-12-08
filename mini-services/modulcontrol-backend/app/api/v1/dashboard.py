"""Search, Dashboard, Analytics, Assistant, Notifications, Jobs, Knowledge, Integrations, Admin API."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import audit as audit_service
from app.core.context import AuthContext, get_auth
from app.core.db import get_session
from app.core.envelope import accepted, ok, paginated
from app.core.config import settings
from app.core.errors import ConflictError, NotFound, ValidationFailed
from app.core.jobs import enqueue
from app.models.ai import AiAgent, AiFinding, AiFeedback, AiRun, AiTask
from app.models.finance import Issue
from app.models.integrations import Notification
from app.models.system import AuditLog, Job, SecurityLog

router = APIRouter()


# --- Поиск (ТЗ 5.44, 53 ч.2; C-14: 10 типов сущностей, фильтр типа — ТЗ 6.4) ---
@router.get("/search")
async def search(q: str = Query("", max_length=200),
                 entity_type: str | None = Query(None),
                 session: AsyncSession = Depends(get_session),
                 auth: AuthContext = Depends(get_auth)):
    auth.require("search.read")
    from app.services.search_service import global_search

    # Per-entity права: выдача формируется только из разделов, которые пользователь
    # вправе читать (server-side изоляция, §6 задания; UI-скрытие не является изоляцией).
    results = await global_search(session, auth.organization_id, q,
                                  entity_type=entity_type, auth=auth)
    return ok(results)


# --- Dashboard / Attention Center (ТЗ 26 ч.1, 3-5 ч.2) ---
@router.get("/dashboard")
async def dashboard(session: AsyncSession = Depends(get_session), auth: AuthContext = Depends(get_auth)):
    auth.require("project.read")
    from app.services.search_service import attention_center

    return ok(await attention_center(session, auth.organization_id))


# --- Аналитика (ТЗ 5.45, 65 ч.2, 46-49 ч.2) ---
@router.get("/analytics/dashboard")
async def analytics_dashboard(session: AsyncSession = Depends(get_session),
                              auth: AuthContext = Depends(get_auth)):
    auth.require("analytics.read")
    from app.services.analytics_service import analytics_overview

    return ok(await analytics_overview(session, auth.organization_id))


@router.get("/analytics/commercial")
async def analytics_commercial(session: AsyncSession = Depends(get_session),
                               auth: AuthContext = Depends(get_auth)):
    auth.require("analytics.read")
    from app.services.analytics_service import commercial_analytics

    return ok(await commercial_analytics(session, auth.organization_id))


@router.get("/analytics/procurement")
async def analytics_procurement(session: AsyncSession = Depends(get_session),
                                auth: AuthContext = Depends(get_auth)):
    auth.require("analytics.read")
    from app.services.analytics_service import procurement_analytics

    return ok(await procurement_analytics(session, auth.organization_id))


@router.get("/analytics/supply")
async def analytics_supply(session: AsyncSession = Depends(get_session),
                           auth: AuthContext = Depends(get_auth)):
    """Wave-3 D1: сводка поставок организации (поставки по статусам, своевременность)."""
    auth.require("analytics.read")
    from app.services.analytics_service import supply_analytics

    return ok(await supply_analytics(session, auth.organization_id))


@router.get("/analytics/suppliers")
async def analytics_suppliers(session: AsyncSession = Depends(get_session),
                              auth: AuthContext = Depends(get_auth)):
    """Wave-3 D2: поставщики с метриками надёжности (on_time_rate/shortage_rate)."""
    auth.require("analytics.read")
    from app.services.analytics_service import suppliers_analytics

    return ok(await suppliers_analytics(session, auth.organization_id))


@router.get("/analytics/clients")
async def analytics_clients(session: AsyncSession = Depends(get_session),
                            auth: AuthContext = Depends(get_auth)):
    """Wave-3 D2: клиенты с воронкой (win_rate по КП)."""
    auth.require("analytics.read")
    from app.services.analytics_service import clients_analytics

    return ok(await clients_analytics(session, auth.organization_id))


# --- C-14 (roadmap кр.3, ТЗ 65 ч.2 «Исполнение»): 4-й раздел дашборда руководителя ---
@router.get("/analytics/execution")
async def analytics_execution(session: AsyncSession = Depends(get_session),
                              auth: AuthContext = Depends(get_auth)):
    auth.require("analytics.read")
    from app.services.analytics_service import execution_analytics

    return ok(await execution_analytics(session, auth.organization_id))


@router.get("/analytics/finance")
async def analytics_finance(session: AsyncSession = Depends(get_session),
                            auth: AuthContext = Depends(get_auth)):
    """Финансовая аналитика организации (R-05-045, ТЗ 5.45): агрегат по проектам
    через ЕДИНЫЙ канонический слой finance_canon (план/базлайн/признанная выручка/
    подтверждённые затраты/маржа), затраты по категориям. Методика — в ответе;
    авансы выручкой не признаются (финансовый канон, F-04)."""
    auth.require("analytics.read")
    from app.models.finance import Cost
    from app.models.projects import Project
    from app.services.finance_canon import compute_project_financials

    projects = (await session.execute(select(Project).where(
        Project.organization_id == auth.organization_id,
        Project.deleted_at.is_(None)))).scalars().all()
    agg = {"projects_total": len(projects), "planned_revenue": 0.0, "planned_cost": 0.0,
           "recognized_revenue": 0.0, "actual_cost": 0.0, "actual_margin": 0.0,
           "projects_with_revenue": 0}
    by_category: dict[str, float] = {}
    for p in projects:
        canon = await compute_project_financials(session, p.id, project=p)
        if canon is None:
            continue
        agg["planned_revenue"] += float(canon.planned["revenue"])
        agg["planned_cost"] += float(canon.planned["cost"])
        agg["recognized_revenue"] += float(canon.revenue["recognized"])
        agg["actual_cost"] += float(canon.cost.get("actual_total") or 0)
        if canon.revenue["recognized"] > 0:
            agg["projects_with_revenue"] += 1
            agg["actual_margin"] += (canon.revenue["recognized"]
                                     - float(canon.cost.get("actual_total") or 0))
    costs = (await session.execute(
        select(Cost.category, func.sum(Cost.amount)).where(
            Cost.organization_id == auth.organization_id, Cost.status == "ACTUAL")
        .group_by(Cost.category))).all()
    by_category = {cat: float(total or 0) for cat, total in costs}
    agg["actual_margin"] = round(agg["actual_margin"], 2)
    return ok({
        **{k: (round(v, 2) if isinstance(v, float) else v) for k, v in agg.items()},
        "costs_by_category": by_category,
        "methodology": {
            "revenue": "признанная выручка — акты APPROVED (финансовый канон)",
            "costs": "подтверждённые затраты (Cost ACTUAL); авансы/план не в факте",
            "margin": "recognized_revenue - actual_cost по проектам с признанной выручкой",
            "source": "app/services/finance_canon.compute_project_financials",
        },
    })


# --- AI Assistant (ТЗ 5.37-5.38) ---
class AssistantChatIn(BaseModel):
    message: str
    context: dict = {}


@router.post("/assistant/chat")
async def assistant_chat(body: AssistantChatIn, session: AsyncSession = Depends(get_session),
                         auth: AuthContext = Depends(get_auth)):
    """Ответ с citations и actions; действия — с подтверждением (ТЗ 5.37-5.38, 6.37)."""
    auth.require("ai.run")
    from app.core.billing import enforce_limit_by_org_id

    await enforce_limit_by_org_id(session, auth.organization_id, "ai_runs_month")
    # MASTER SPEC W6: ассистент идёт через Orchestrator (AiTask + ai_runs —
    # полная телеметрия вызова, ТЗ 19-20 ч.2, 40 ч.2). Раннер ASSISTANT
    # детерминирован (данные системы с citations) — rule-based результат
    # НЕ маркируется как LLM-вывод; телеметрия фиксирует факт вызова.
    from app.ai.agents import run_agent

    task = await run_agent(session, organization_id=auth.organization_id,
                           agent_code="ASSISTANT", task_type="ASSISTANT_CHAT",
                           entity_type=None, entity_id=None, requested_by=auth.user_id,
                           context={"message": body.message, "ui_context": body.context or {}})
    answer = task.output or {}
    # ТЗ 7.4/11.26: каждый вызов модели логируется в ai_runs — без коммита
    # get_session закрыл бы сессию откатом и лог бы потерялся.
    await session.commit()
    return ok(answer)


@router.get("/assistant/history")
async def assistant_history(session: AsyncSession = Depends(get_session),
                            auth: AuthContext = Depends(get_auth),
                            project_id: str | None = Query(None),
                            mine: bool = Query(True),
                            limit: int = Query(50, ge=1, le=200)):
    """История разговоров с ассистентом (Wave-3 C2).

    Источник — ai_tasks ASSISTANT_CHAT (Conversation Memory по дизайну ai/context.py,
    БЕЗ новых миграций): каждая реплика = завершённая задача с input_context.message
    и output.answer/evidence. Порядок desc; scoping: org — всегда; mine=true
    (по умолчанию) — только свои реплики (requested_by); mine=false — общая история
    организации; фильтр project_id берётся из task.project_id либо ui_context.
    """
    base = select(AiTask).where(AiTask.organization_id == auth.organization_id,
                                AiTask.task_type == "ASSISTANT_CHAT")
    if mine:
        base = base.where(AiTask.requested_by == auth.user_id)
    rows = (await session.execute(
        base.order_by(AiTask.created_at.desc()).limit(limit))).scalars().all()
    items: list[dict] = []
    for t in rows:
        out = t.output or {}
        inp = t.input_context or {}
        ui = inp.get("ui_context") or {}
        pid = t.project_id or ui.get("project_id")
        if project_id and pid != project_id:
            continue
        evidence = out.get("evidence")
        actions = out.get("actions")
        items.append({
            "id": t.id,
            "message": inp.get("message"),
            "answer": out.get("answer"),
            "citations": evidence if isinstance(evidence, list) else [],
            "actions": actions if isinstance(actions, list) else [],
            "project_id": pid,
            "status": t.status,
            "created_at": t.created_at.isoformat() if t.created_at else None,
        })
    return ok({"items": items, "total": len(items), "mine": mine})


class AssistantActionIn(BaseModel):
    action_type: str
    payload: dict


@router.post("/assistant/action")
async def assistant_action(body: AssistantActionIn, session: AsyncSession = Depends(get_session),
                           auth: AuthContext = Depends(get_auth)):
    """Выполнение подтверждённого AI-действия: permission check → workflow (ТЗ 11.37)."""
    auth.require("ai.approve_action")
    if body.action_type == "CREATE_TASK":
        from app.models.execution import Task

        task = Task(organization_id=auth.organization_id, title=body.payload.get("title", "Задача"),
                    description=body.payload.get("description"),
                    project_id=body.payload.get("project_id"),
                    status="NEW", priority=body.payload.get("priority", "NORMAL"),
                    source_type="AI", created_by=auth.user_id)
        session.add(task)
        await session.flush()
        await audit_service.audit(session, entity_type="task", entity_id=task.id, action="CREATE",
                                  source="AI", organization_id=auth.organization_id)
        await session.commit()
        return ok({"created": "task", "id": task.id})
    return ok({"created": None, "note": f"Действие {body.action_type} требует отдельного workflow"})


# --- AI findings / runs / feedback (ТЗ 5.29, 5.39-5.42) ---
@router.get("/ai/provider")
async def ai_provider_info(auth: AuthContext = Depends(get_auth)):
    """Фактический AI-провайдер платформы — для корректных подписей в UI (ТЗ Part 11)."""
    auth.require("ai.run")
    from app.ai.gateway import get_provider

    provider = get_provider()
    return ok({
        "name": provider.name,
        "mode": "mock" if provider.name == "mock" else "llm",
    })


@router.get("/ai/provider/status")
async def ai_provider_status(auth: AuthContext = Depends(get_auth)):
    """Честный статус AI-провайдера (Wave-3 C5) — БЕЗ секретов в ответе.

    mode — ФАКТИЧЕСКИЙ активный провайдер (mock | zai | openai | gemini);
    honest_note документирует режим словами (MOCK — когда заглушка, иначе
    реальный шлюз/провайдер); флаги конфигурации — только булевы, значения
    ключей/URL никогда не возвращаются (ТЗ 11.26, 5.39).
    """
    auth.require("ai.run")
    from app.ai.gateway import get_provider

    provider = get_provider()
    name = (provider.name or "mock").lower()
    is_mock = name == "mock"
    key_set = bool(getattr(settings, "ai_api_key", "") or getattr(settings, "ai_zai_api_key", ""))
    base_set = bool(getattr(settings, "ai_zai_base_url", ""))
    honest_note = (
        "MOCK: детерминированная заглушка без внешних вызовов — выводы не являются "
        "LLM-выводами" if is_mock else
        f"REAL: фактический провайдер {name} — вызовы идут на настроенный endpoint; "
        "использование/стоимость учитываются в ai_runs")
    return ok({
        "mode": name,
        "honest_note": honest_note,
        "api_key_configured": key_set,
        "base_url_configured": base_set,
        "credentials_complete": (not is_mock) and key_set,
    })


@router.get("/ai/agents")
async def list_agents(session: AsyncSession = Depends(get_session), auth: AuthContext = Depends(get_auth),
                      page: int = Query(1, ge=1), page_size: int = Query(25, ge=1, le=200)):
    """Реестр AI-агентов (ТЗ 7.7): глобальные + агенты организации."""
    auth.require("ai.run")
    base = select(AiAgent).where((AiAgent.organization_id.is_(None)) |
                                 (AiAgent.organization_id == auth.organization_id))
    total = (await session.execute(select(func.count()).select_from(base.subquery()))).scalar() or 0
    rows = (await session.execute(
        base.order_by(AiAgent.code).offset((page - 1) * page_size).limit(page_size))).scalars().all()
    return paginated([{"id": a.id, "code": a.code, "name": a.name, "description": a.description,
                       "agent_type": a.agent_type, "status": a.status,
                       "autonomy_level": a.autonomy_level, "configuration": a.configuration}
                      for a in rows], page, page_size, total)


@router.get("/ai-findings")
async def list_findings(session: AsyncSession = Depends(get_session), auth: AuthContext = Depends(get_auth),
                        entity_type: str | None = None, entity_id: str | None = None,
                        status: str | None = None):
    auth.require("ai.run")
    query = select(AiFinding).where(AiFinding.organization_id == auth.organization_id)
    if entity_type:
        query = query.where(AiFinding.entity_type == entity_type)
    if entity_id:
        query = query.where(AiFinding.entity_id == entity_id)
    if status:
        query = query.where(AiFinding.status == status)
    rows = (await session.execute(query.order_by(AiFinding.created_at.desc()).limit(50))).scalars().all()
    return ok([{"id": f.id, "finding_type": f.finding_type, "severity": f.severity, "status": f.status,
                "title": f.title, "description": f.description, "confidence": f.confidence,
                "confidence_level": f.confidence_level, "evidence_count": f.evidence_count,
                "entity_type": f.entity_type, "entity_id": f.entity_id, "created_at": f.created_at}
               for f in rows])


class FindingFeedbackIn(BaseModel):
    feedback_type: str  # CONFIRMED | REJECTED | CORRECTED | PARTIALLY_CORRECT
    correct_value: dict | None = None
    reason: str | None = None


@router.get("/ai/human-review")
async def ai_human_review_summary(agent_code: str | None = None,
                                  session: AsyncSession = Depends(get_session),
                                  auth: AuthContext = Depends(get_auth)):
    """W15 Block C (R-14-019, ТЗ 14.23): human acceptance / correction /
    hallucination-агрегаты из ФАКТИЧЕСКИХ записей ai_feedback × ai_findings
    (feedback CONFIRMED/REJECTED/CORRECTED/…; hallucination flag — REJECTED/
    NOT_RELEVANT при confidence ≥ 0.6). Нет записей → insufficient=True,
    метрики не выдумываются. Агрегаты того же кода используются в метриках
    evaluation-прогона (app.ai.evaluation_metrics.human_feedback_metrics)."""
    auth.require("ai.run")
    from app.ai.evaluation_metrics import human_feedback_metrics

    stmt = (select(AiFeedback.feedback_type, AiFinding.confidence)
            .join(AiFinding, AiFeedback.ai_finding_id == AiFinding.id)
            .where(AiFinding.organization_id == auth.organization_id))
    if agent_code:
        stmt = stmt.where(AiFinding.agent_code == agent_code)
    rows = (await session.execute(stmt)).all()
    result = human_feedback_metrics([(ft, conf) for ft, conf in rows])
    result["agent_code"] = agent_code
    return ok(result)


@router.post("/ai-findings/{finding_id}/feedback")
async def finding_feedback(finding_id: str, body: FindingFeedbackIn,
                           session: AsyncSession = Depends(get_session),
                           auth: AuthContext = Depends(get_auth)):
    """AI Correction Loop: исправления проходят через контролируемый knowledge layer (ТЗ 56 ч.2, 9.77)."""
    auth.require("ai.run")
    finding = (await session.execute(select(AiFinding).where(
        AiFinding.id == finding_id, AiFinding.organization_id == auth.organization_id))).scalars().first()
    if not finding:
        raise NotFound("AI finding не найден")
    allowed = {"CONFIRMED", "REJECTED", "CORRECTED", "PARTIALLY_CORRECT", "NOT_RELEVANT"}
    if body.feedback_type not in allowed:
        from app.core.errors import ValidationFailed

        raise ValidationFailed(f"feedback_type должен быть одним из {sorted(allowed)}")
    session.add(AiFeedback(organization_id=auth.organization_id, ai_finding_id=finding.id,
                           user_id=auth.user_id, feedback_type=body.feedback_type,
                           original_value={"title": finding.title, "confidence": float(finding.confidence or 0)},
                           correct_value=body.correct_value, reason=body.reason))
    finding.status = "CONFIRMED" if body.feedback_type == "CONFIRMED" else (
        "RESOLVED" if body.feedback_type == "CORRECTED" else "REJECTED")
    if body.feedback_type == "CONFIRMED" and finding.finding_type in (
            "SHORTAGE", "UNAUTHORIZED_SUBSTITUTION", "QUANTITY_DEVIATION", "CONTRACT_DEVIATION"):
        # Подтверждённый finding → Issue (ТЗ 4.60: AI FINDING → APPROVAL → DATABASE CHANGE)
        from app.services.issue_service import create_issue

        await create_issue(session, organization_id=auth.organization_id, project_id=finding.project_id,
                           title=finding.title, issue_type=finding.finding_type,
                           description=finding.description, severity=finding.severity,
                           source_type="AI", source_id=finding.id,
                           entity_type=finding.entity_type, entity_id=finding.entity_id,
                           ai_run_id=finding.ai_run_id)
    # MASTER SPEC W6 (ТЗ 56 ч.1, correction loop): подтверждение/исправление
    # пользователя сохраняет источник и попадает в КОНТРОЛИРУЕМЫЙ knowledge
    # layer — KnowledgeEntry CANDIDATE (AI_LEARNING); знание становится
    # корпоративным только после подтверждения уполномоченным (не само-утверждение).
    # Дедуп по (source_type=AI_FEEDBACK, source_id=feedback) — повтор не плодит.
    if body.feedback_type in ("CONFIRMED", "CORRECTED", "PARTIALLY_CORRECT"):
        from app.models.ai import KnowledgeEntry

        dup = (await session.execute(select(KnowledgeEntry.id).where(
            KnowledgeEntry.organization_id == auth.organization_id,
            KnowledgeEntry.source_type == "AI_FEEDBACK",
            KnowledgeEntry.source_id == finding.id).limit(1))).scalars().first()
        if dup is None:
            corrected = body.correct_value or {}
            content = "; ".join(f"{k}: {v}" for k, v in corrected.items()) if corrected \
                else (body.reason or finding.description or finding.title)
            session.add(KnowledgeEntry(
                organization_id=auth.organization_id, type="AI_LEARNING",
                title=f"Подтверждение пользователя: {finding.title}"[:255],
                content=(content or "")[:4000], status="CANDIDATE",
                source_type="AI_FEEDBACK", source_id=finding.id,
                entity_type=finding.entity_type, entity_id=finding.entity_id,
                confidence=0.9, created_by=auth.user_id))
    await session.commit()
    return ok({"id": finding.id, "status": finding.status})


@router.get("/ai-findings/{finding_id}/evidence")
async def finding_evidence(finding_id: str, session: AsyncSession = Depends(get_session),
                           auth: AuthContext = Depends(get_auth)):
    """Drill-down: Finding → Evidence → Document → Page (ТЗ 5.29, 15 ч.1)."""
    auth.require("ai.run")
    finding = (await session.execute(select(AiFinding).where(
        AiFinding.id == finding_id, AiFinding.organization_id == auth.organization_id))).scalars().first()
    if not finding:
        raise NotFound("AI finding не найден")
    from app.models.ai import AiFindingEvidence

    rows = (await session.execute(select(AiFindingEvidence).where(
        AiFindingEvidence.finding_id == finding.id))).all()
    from app.models.documents import Evidence

    result = []
    for (_fe, ) in [(r[0],) for r in rows]:
        pass
    evidence_ids = [r[1] for r in rows] if rows and len(rows[0]) > 1 else [r[0].evidence_id for r in rows]
    for eid in evidence_ids:
        ev = (await session.execute(select(Evidence).where(Evidence.id == eid))).scalars().first()
        if ev:
            result.append({"id": ev.id, "document_id": ev.document_id, "page_number": ev.page_number,
                           "quoted_text": ev.quoted_text, "source_type": ev.source_type})
    return ok(result)


@router.get("/ai/analyze")
async def ai_analyze_info():
    from app.core.envelope import ok as _ok

    return _ok({"endpoint": "POST /api/v1/ai/analyze", "body": {"agent": "PROJECT_AUDITOR", "entity_type": "project", "entity_id": "uuid"}})


class AiAnalyzeIn(BaseModel):
    agent: str
    entity_type: str
    entity_id: str
    context: dict = {}



# --- Multi-agent chains (ТЗ 7.38-7.39; W13-5) ---
@router.get("/ai/chains")
async def list_chains(auth: AuthContext = Depends(get_auth)):
    """Декларативные цепочки агентов (оркестратор): шаги и целевая сущность."""
    auth.require("ai.run")
    from app.ai.agents import AGENT_CHAINS, AGENTS

    return ok([{
        "code": code, "name": c["name"], "description": c["description"],
        "entity_type": c["entity_type"],
        "steps": [{"agent": s["agent"], "name": AGENTS[s["agent"]].name} for s in c["steps"]],
    } for code, c in AGENT_CHAINS.items()])


class ChainRunIn(BaseModel):
    entity_id: str
    context: dict | None = None


@router.post("/ai/chains/{chain_code}/run")
async def run_chain_endpoint(chain_code: str, body: ChainRunIn,
                             session: AsyncSession = Depends(get_session),
                             auth: AuthContext = Depends(get_auth)):
    """Прогон цепочки агентов над одной сущностью (реальные вызовы Orchestrator).

    Каждый шаг — полноценная AiTask (журнал в «Прогонах AI»); FAILED-шаг
    останавливает цепочку честно (деградация не маскируется).
    """
    auth.require("ai.run")
    from app.core.billing import enforce_limit_by_org_id
    from app.ai.agents import AGENT_CHAINS, run_chain

    if chain_code not in AGENT_CHAINS:
        raise NotFound(f"Неизвестная цепочка: {chain_code}")
    await enforce_limit_by_org_id(session, auth.organization_id, "ai_runs_month")
    result = await run_chain(
        session, organization_id=auth.organization_id, chain_code=chain_code,
        entity_id=body.entity_id, requested_by=auth.user_id, context=body.context)
    await session.commit()
    return ok(result)


@router.post("/ai/analyze")
async def ai_analyze(body: AiAnalyzeIn, session: AsyncSession = Depends(get_session),
                     auth: AuthContext = Depends(get_auth)):
    """Общий AI endpoint → job (ТЗ 5.39)."""
    auth.require("ai.run")
    from app.core.billing import enforce_limit_by_org_id

    await enforce_limit_by_org_id(session, auth.organization_id, "ai_runs_month")
    job = await enqueue(session, job_type="AI_ANALYSIS", queue="ai",
                        payload={"agent_code": body.agent, "task_type": body.agent,
                                 "entity_type": body.entity_type, "entity_id": body.entity_id,
                                 "requested_by": auth.user_id, "context": body.context},
                        organization_id=auth.organization_id)
    await session.commit()
    return accepted(job.id)


# --- Prompt Registry (MASTER SPEC W6; ТЗ 19-20 ч.2) ---
@router.get("/ai/prompts")
async def ai_prompts_list(session: AsyncSession = Depends(get_session),
                          auth: AuthContext = Depends(get_auth)):
    """Реестр промптов с версиями и активной версией (admin.ai)."""
    auth.require("admin.ai")
    from app.models.ai import AiPrompt, AiPromptVersion

    prompts = (await session.execute(select(AiPrompt)
                .order_by(AiPrompt.name))).scalars().all()
    versions = (await session.execute(select(AiPromptVersion))).scalars().all()
    by_prompt: dict[str, list] = {}
    for v in versions:
        by_prompt.setdefault(v.prompt_id, []).append(v)
    return ok([{
        "id": p.id, "name": p.name, "description": p.description, "status": p.status,
        "versions": [{
            "version_number": v.version_number, "status": v.status,
            "model_policy": v.model_policy,
            "system_prompt_preview": (v.system_prompt or "")[:120],
            "is_active": v.status == "ACTIVE",
        } for v in sorted(by_prompt.get(p.id, []), key=lambda x: x.version_number)],
    } for p in prompts])


@router.post("/ai/prompts")
async def ai_prompts_create(body: dict, session: AsyncSession = Depends(get_session),
                            auth: AuthContext = Depends(get_auth)):
    """Создать промпт с версией 1 (DRAFT; активация отдельным вызовом)."""
    auth.require("admin.ai")
    from app.models.ai import AiPrompt, AiPromptVersion

    name = str(body.get("name") or "").strip()
    text = str(body.get("system_prompt") or "").strip()
    if not name or not text:
        raise ValidationFailed("name и system_prompt обязательны")
    dup = (await session.execute(select(AiPrompt.id).where(AiPrompt.name == name))).scalars().first()
    if dup:
        raise ConflictError(f"Промпт {name} уже существует", code="PROMPT_EXISTS")
    prompt = AiPrompt(name=name, description=str(body.get("description") or ""),
                      status="ACTIVE")
    session.add(prompt)
    await session.flush()
    session.add(AiPromptVersion(prompt_id=prompt.id, version_number=1, status="DRAFT",
                                model_policy=str(body.get("model_policy") or "BALANCED"),
                                system_prompt=text,
                                output_schema=body.get("output_schema") or {"type": "object"}))
    await audit_service.audit(session, entity_type="ai_prompt", entity_id=prompt.id,
                              action="CREATE", new_value={"name": name},
                              organization_id=auth.organization_id)
    await session.commit()
    return ok({"id": prompt.id, "name": name, "version": 1, "status": "DRAFT"})


@router.post("/ai/prompts/{prompt_id}/versions")
async def ai_prompt_add_version(prompt_id: str, body: dict,
                                session: AsyncSession = Depends(get_session),
                                auth: AuthContext = Depends(get_auth)):
    """Добавить версию промпта (DRAFT; номер MAX+1)."""
    auth.require("admin.ai")
    from app.models.ai import AiPrompt, AiPromptVersion

    prompt = (await session.execute(select(AiPrompt).where(
        AiPrompt.id == prompt_id))).scalars().first()
    if not prompt:
        raise NotFound("Промпт не найден")
    text = str(body.get("system_prompt") or "").strip()
    if not text:
        raise ValidationFailed("system_prompt обязателен")
    max_v = max((v.version_number for v in (await session.execute(
        select(AiPromptVersion).where(AiPromptVersion.prompt_id == prompt_id))).scalars().all()),
        default=0)
    version = AiPromptVersion(prompt_id=prompt_id, version_number=max_v + 1,
                              status="DRAFT",
                              model_policy=str(body.get("model_policy") or "BALANCED"),
                              system_prompt=text,
                              output_schema=body.get("output_schema") or {"type": "object"})
    session.add(version)
    await audit_service.audit(session, entity_type="ai_prompt", entity_id=prompt_id,
                              action="ADD_VERSION", new_value={"version": max_v + 1},
                              organization_id=auth.organization_id)
    await session.commit()
    return ok({"prompt_id": prompt_id, "version_number": max_v + 1, "status": "DRAFT"})


@router.post("/ai/prompts/{prompt_id}/versions/{version_number}/activate")
async def ai_prompt_activate(prompt_id: str, version_number: int,
                             session: AsyncSession = Depends(get_session),
                             auth: AuthContext = Depends(get_auth)):
    """Активировать версию промпта: она начинает влиять на выполнение
    (gateway подставляет её вместо hardcoded при prompt_vars)."""
    auth.require("admin.ai")
    from app.models.ai import AiPrompt, AiPromptVersion

    prompt = (await session.execute(select(AiPrompt).where(
        AiPrompt.id == prompt_id))).scalars().first()
    if not prompt:
        raise NotFound("Промпт не найден")
    versions = (await session.execute(select(AiPromptVersion).where(
        AiPromptVersion.prompt_id == prompt_id))).scalars().all()
    target = next((v for v in versions if v.version_number == version_number), None)
    if target is None:
        raise NotFound(f"Версия {version_number} не найдена")
    old = {v.version_number: v.status for v in versions}
    for v in versions:
        v.status = "ACTIVE" if v.version_number == version_number else "ARCHIVED"
    await audit_service.audit(session, entity_type="ai_prompt", entity_id=prompt_id,
                              action="ACTIVATE",
                              old_value={"versions": old},
                              new_value={"active_version": version_number},
                              organization_id=auth.organization_id)
    await session.commit()
    return ok({"prompt_id": prompt_id, "active_version": version_number})


@router.get("/ai/runs")
async def ai_runs(session: AsyncSession = Depends(get_session), auth: AuthContext = Depends(get_auth)):
    """AI Governance: runs, стоимость (ТЗ 11.57, 7.68)."""
    auth.require("admin.ai")
    rows = (await session.execute(select(AiRun).where(
        AiRun.organization_id == auth.organization_id).order_by(AiRun.started_at.desc()).limit(50))).scalars().all()
    total_cost = (await session.execute(select(func.coalesce(func.sum(AiRun.cost), 0)).where(
        AiRun.organization_id == auth.organization_id))).scalar() or 0
    by_agent: dict[str, float] = {}
    for r in rows:
        if r.agent_code:
            by_agent[r.agent_code] = by_agent.get(r.agent_code, 0) + float(r.cost or 0)
    return ok({"runs": [{"id": r.id, "agent": r.agent_code, "provider": r.provider, "model": r.model,
                         "status": r.status, "tokens": (r.input_tokens or 0) + (r.output_tokens or 0),
                         "cost": r.cost, "latency_ms": r.latency_ms,
                         "prompt_name": r.prompt_name, "prompt_version": r.prompt_version}
                        for r in rows],
               "total_cost": float(total_cost), "cost_by_agent": by_agent})


# --- Jobs (ТЗ 5.28) ---
@router.get("/jobs/{job_id}")
async def get_job(job_id: str, session: AsyncSession = Depends(get_session),
                  auth: AuthContext = Depends(get_auth)):
    auth.require("search.read")
    job = (await session.execute(select(Job).where(
        Job.id == job_id, Job.organization_id == auth.organization_id))).scalars().first()
    if not job:
        raise NotFound("Задача не найдена")
    return ok({"id": job.id, "type": job.job_type, "status": job.status, "progress": job.progress,
               "stage": job.progress_stage, "error": job.error, "result": job.result,
               "created_at": job.created_at, "completed_at": job.completed_at})


class JobCancelIn(BaseModel):
    reason: str


@router.post("/jobs/{job_id}/cancel")
async def cancel_job(job_id: str, body: JobCancelIn,
                     session: AsyncSession = Depends(get_session),
                     auth: AuthContext = Depends(get_auth)):
    """Отмена своей задачи (R-05-028, ТЗ 5.28/10.36): пользователь, запустивший
    job, или администратор (admin.monitoring). Семантика — та же, что у
    POST /admin/jobs/{id}/cancel: QUEUED/RETRYING/PENDING → CANCELLED (200);
    RUNNING → честный cooperative-cancel, 202 с маркером cancel_requested;
    терминальные → 409 JOB_NOT_DEAD. Причина обязательна, аудит (ТЗ 10.36).
    Детальные per-attempt логи не ведутся (см. GET /admin/jobs/{id}/logs) —
    только структурные логи сервиса.
    """
    from app.core.db import utcnow as _utcnow
    from fastapi.responses import JSONResponse

    from app.core.envelope import current_request_id
    from app.api.v1.admin import _cancel_queued_job

    reason = body.reason.strip()
    if not reason:
        raise ValidationFailed("Причина отмены обязательна (осознанная операция, ТЗ 10.36)")
    job = (await session.execute(select(Job).where(
        Job.id == job_id, Job.organization_id == auth.organization_id))).scalars().first()
    if not job:
        raise NotFound("Задача не найдена")
    if job.created_by != auth.user_id and not auth.can("admin.monitoring"):
        from app.core.errors import Forbidden

        raise Forbidden("Отменять можно только задачи, запущенные вами "
                        "(все задачи — admin.monitoring)")
    if job.status in {"COMPLETED", "FAILED", "CANCELLED"}:
        raise ConflictError(f"Задача в терминальном статусе {job.status} — отменить нельзя",
                            code="JOB_NOT_DEAD")
    if job.status == "RUNNING":
        payload = dict(job.payload or {})
        payload["cancel_requested"] = True
        payload["cancel_requested_at"] = _utcnow().isoformat()
        payload["cancel_reason"] = reason[:500]
        job.payload = payload
        await audit_service.audit(session, entity_type="job", entity_id=job.id,
                                  action="CANCEL_REQUESTED",
                                  old_value={"status": job.status},
                                  new_value={"cancel_requested": True, "reason": reason[:500]},
                                  organization_id=auth.organization_id, source="API")
        await session.commit()
        return JSONResponse(status_code=202, content={
            "data": {"id": job.id, "status": job.status, "cancel_requested": True,
                     "note": "Задача выполняется: мгновенное прерывание невозможно, "
                             "воркеру передан маркер cancel_requested"},
            "meta": {"request_id": current_request_id()}})
    result = await _cancel_queued_job(session, job, reason, auth.organization_id)
    await session.commit()
    return ok(result)


# --- Уведомления (ТЗ 5.36, 52 ч.2) ---
@router.get("/notifications")
async def list_notifications(session: AsyncSession = Depends(get_session),
                             auth: AuthContext = Depends(get_auth)):
    rows = (await session.execute(select(Notification).where(
        Notification.organization_id == auth.organization_id,
        Notification.user_id == auth.user_id).order_by(Notification.created_at.desc()).limit(50))).scalars().all()
    return ok([{"id": n.id, "type": n.type, "severity": n.severity, "title": n.title,
                "message": n.message, "entity_type": n.entity_type, "entity_id": n.entity_id,
                "read_at": n.read_at, "created_at": n.created_at} for n in rows])


@router.post("/notifications/{notification_id}/read")
async def read_notification(notification_id: str, session: AsyncSession = Depends(get_session),
                            auth: AuthContext = Depends(get_auth)):
    n = (await session.execute(select(Notification).where(
        Notification.id == notification_id, Notification.user_id == auth.user_id))).scalars().first()
    if not n:
        raise NotFound("Уведомление не найдено")
    from app.core.db import utcnow

    n.read_at = utcnow()
    # W1-3/GAP-035: чтение уведомления аудируется (ТЗ 10.64, REQ-153 в части следа)
    await audit_service.audit(session, entity_type="notification", entity_id=n.id, action="READ",
                              organization_id=auth.organization_id)
    await session.commit()
    return ok({"id": n.id})


@router.post("/notifications/read-all")
async def read_all_notifications(session: AsyncSession = Depends(get_session),
                                 auth: AuthContext = Depends(get_auth)):
    from sqlalchemy import update

    from app.core.db import utcnow

    result = await session.execute(update(Notification).where(
        Notification.user_id == auth.user_id, Notification.read_at.is_(None)).values(read_at=utcnow()))
    # W1-3/GAP-035: массовое чтение аудируется агрегированно (кол-во без контента)
    await audit_service.audit(session, entity_type="notification", entity_id="*",
                              action="READ_ALL", new_value={"count": result.rowcount or 0},
                              organization_id=auth.organization_id)
    await session.commit()
    return ok({"status": "OK"})


# --- Аудит (ТЗ 5.57, 59 ч.2) ---
@router.get("/audit-logs")
async def audit_logs(session: AsyncSession = Depends(get_session), auth: AuthContext = Depends(get_auth),
                     entity_type: str | None = None, entity_id: str | None = None,
                     page: int = 1, page_size: int = 50):
    auth.require("admin.audit")
    query = select(AuditLog).where(AuditLog.organization_id == auth.organization_id)
    if entity_type:
        query = query.where(AuditLog.entity_type == entity_type)
    if entity_id:
        query = query.where(AuditLog.entity_id == entity_id)
    total = (await session.execute(select(func.count()).select_from(query.subquery()))).scalar() or 0
    rows = (await session.execute(query.order_by(AuditLog.created_at.desc())
                                  .offset((page - 1) * page_size).limit(page_size))).scalars().all()
    return paginated([{"id": a.id, "actor_type": a.actor_type, "user_id": a.user_id,
                "entity_type": a.entity_type, "entity_id": a.entity_id, "action": a.action,
                "old_value": a.old_value, "new_value": a.new_value, "source": a.source,
                "request_id": a.request_id, "created_at": a.created_at} for a in rows],
              page, page_size, total)


@router.get("/security-logs")
async def security_logs(session: AsyncSession = Depends(get_session), auth: AuthContext = Depends(get_auth)):
    auth.require("admin.audit")
    rows = (await session.execute(select(SecurityLog).where(
        SecurityLog.organization_id == auth.organization_id).order_by(SecurityLog.created_at.desc()).limit(100))).scalars().all()
    return ok([{"id": s.id, "event_type": s.event_type, "user_id": s.user_id,
                "details": s.details, "ip": s.ip_address, "created_at": s.created_at} for s in rows])
