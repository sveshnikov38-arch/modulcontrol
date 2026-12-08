"""Projects API: карточка, truth, health, baseline, споры, handover, изменения, таймлайн (ТЗ 5.22-5.25, 25-26 ч.1)."""
from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import audit as audit_service, events, jobs
from app.core.context import AuthContext, get_auth
from app.core.db import get_session, utcnow
from app.core.envelope import accepted, ok
from app.core.errors import BusinessRuleBlocked, ConflictError, NotFound, ValidationFailed
from app.domain import workflows
from app.models.documents import Document
from app.models.finance import Cost, Issue, Revenue, ApprovalRequest
from app.models.projects import (
    ChangeRequest, ChangeRequestItem, ClosureOverrideRecord, Project, ProjectBaseline,
    ProjectBaselineItem, Specification,
)
from app.models.procurement import PurchaseOrder
from app.models.supply import Delivery, Shortage
from app.models.system import EntityActivity
from app.models.tenancy import Organization, User
from app.services import change_impact_service
from app.services.truth_snapshot_service import (
    build_truth_traceability,
    get_resolutions_map,
    list_resolutions,
    list_truth_snapshots,
    resolve_truth_conflict,
    save_truth_snapshot,
)
from app.services.closure_service import (
    active_override, closure_state, evaluate_closure_gate, record_closure_result,
)
from app.services.truth_service import build_project_truth, compute_project_health, run_handover_check

router = APIRouter()


async def _project_or_404(session: AsyncSession, auth: AuthContext, project_id: str) -> Project:
    project = (await session.execute(select(Project).where(
        Project.id == project_id, Project.organization_id == auth.organization_id))).scalars().first()
    if not project:
        raise NotFound("Проект не найден")
    return project


@router.get("/projects/{project_id}/dashboard")
async def project_dashboard(project_id: str, session: AsyncSession = Depends(get_session),
                            auth: AuthContext = Depends(get_auth)):
    """Единый экран проекта: показатели (ТЗ 25 ч.1)."""
    auth.require("project.read")
    project = await _project_or_404(session, auth, project_id)
    truth = await build_project_truth(session, project_id)
    t = truth.totals
    critical = (await session.execute(select(func.count(Issue.id)).where(
        Issue.project_id == project_id, Issue.severity.in_(["CRITICAL", "HIGH"]),
        Issue.status.notin_(["CLOSED", "REJECTED", "RESOLVED"])))).scalar() or 0
    return ok({
        "project": {"id": project.id, "number": project.number, "name": project.name,
                    "status": project.status, "client_id": project.client_id,
                    "planned_end_date": project.planned_end_date, "health": project.health_status,
                    "project_manager_id": project.project_manager_id,
                    # Привязка к сделке: КП и договор (ТЗ 4.20: проект наследует цепочку)
                    "quote_id": project.quote_id, "contract_id": project.contract_id,
                    "planned_revenue": project.planned_revenue,
                    "planned_cost": project.planned_cost, "planned_margin": project.planned_margin},
        "financial": truth.financial,
        "equipment": t,
        "critical_issues": int(critical),
        "documents_missing": truth.documents_missing,
        # P1-3: конфликты источников Project Truth (CONTRACT vs SPECIFICATION и др.)
        "conflicts_count": len(truth.conflicts),
        # P0-4: однозначная семантика закрытия (workflow/gate/override/effective)
        # — PROJECT TRUTH может показывать «закрыт с исключением» без пересчёта
        "closure": await _closure_public_state(session, auth, project),
    })


async def _closure_public_state(session: AsyncSession, auth: AuthContext, project: Project) -> dict:
    """Публичная сводка состояния закрытия (без записи handover-проверки в БД).

    Блокеры считаются по текущим данным; блокеры НЕ удаляются override'ом,
    поэтому BLOCKED сохраняется и после закрытия с исключением (P0-4).
    """
    gate = await evaluate_closure_gate(session, project, persist_check=False)
    override = await active_override(session, auth.organization_id, project.id)
    state = closure_state(project.status, gate["status"], bool(override))
    return {
        **state,
        "gate": {"status": gate["status"],
                 "readiness": gate["readiness"],
                 "blockers": gate["blockers"],
                 "warnings": gate["warnings"],
                 "open_shortages": gate["open_shortages"]},
        "override": {"id": override.id, "reason": override.reason,
                     "financial_impact": override.financial_impact,
                     "schedule_impact": override.schedule_impact,
                     "justification": override.justification,
                     "blocker_resolutions": override.blocker_resolutions,
                     "actor": override.actor, "actor_role": override.actor_role,
                     "result": override.result, "created_at": override.created_at}
        if override else None,
    }


@router.get("/projects/{project_id}/health")
async def project_health(project_id: str, session: AsyncSession = Depends(get_session),
                         auth: AuthContext = Depends(get_auth)):
    auth.require("project.read")
    await _project_or_404(session, auth, project_id)
    health = await compute_project_health(session, project_id)
    # Кэшируем компоненты (ТЗ 9.34)
    from app.models.projects import ProjectHealthComponent

    for dim, comp in health["components"].items():
        existing = (await session.execute(select(ProjectHealthComponent).where(
            ProjectHealthComponent.project_id == project_id, ProjectHealthComponent.dimension == dim))).scalars().first()
        if existing:
            existing.status, existing.explanation = comp["status"], comp["explanation"]
            existing.calculated_at = utcnow()
        else:
            session.add(ProjectHealthComponent(project_id=project_id, dimension=dim,
                                               status=comp["status"], explanation=comp["explanation"]))
    project = await _project_or_404(session, auth, project_id)
    project.health_status = health["overall"]
    # W15 Block D (R-09-033): причины health дублируются в персистентные findings
    # (аддитивно: ProjectHealthComponent не изменяется; resolved-находки закрываются)
    await _sync_health_findings(session, project_id, auth.organization_id, health["components"])
    closure = await _closure_public_state(session, auth, project)
    await session.commit()
    return ok({**health, "closure": closure})


async def _sync_health_findings(session: AsyncSession, project_id: str, organization_id: str,
                                components: dict) -> None:
    """R-09-033: каждая причина компонента → персистентная ProjectHealthFinding.

    Реконсиляция по ключу (category, reason_text): новые причины — insert;
    исчезнувшие — resolved_at=utcnow (история сохраняется, активный срез чист);
    повторные — обновление severity/evidence без дублей. Компонент без reasons
    даёт SYSTEM-находку с текстом explanation (как в governance-виде findings).
    """
    from app.models.projects import ProjectHealthFinding

    active = (await session.execute(select(ProjectHealthFinding).where(
        ProjectHealthFinding.project_id == project_id,
        ProjectHealthFinding.resolved_at.is_(None)))).scalars().all()
    by_key: dict[tuple[str, str], object] = {}
    for f in active:
        by_key.setdefault((f.category, f.reason or ""), f)
    now = utcnow()
    seen: set[tuple[str, str]] = set()
    for dim, comp in (components or {}).items():
        status = comp.get("status") or "UNKNOWN"
        calculated = comp.get("calculated_at")
        reasons = list(comp.get("reasons") or [])
        if not reasons:
            reasons = [{"source_type": "SYSTEM", "source_id": dim,
                        "text": comp.get("explanation") or ""}]
        for reason in reasons:
            if not isinstance(reason, dict):
                reason = {"text": str(reason)}
            text = str(reason.get("text") or "")
            key = (dim, text)
            seen.add(key)
            evidence = {
                "dimension": dim,
                "component_status": status,
                "component_explanation": comp.get("explanation"),
                "calculated_at": calculated.isoformat() if hasattr(calculated, "isoformat") else calculated,
            }
            existing = by_key.get(key)
            if existing is not None:
                existing.severity = status
                existing.evidence = evidence
                continue
            session.add(ProjectHealthFinding(
                organization_id=organization_id,
                project_id=project_id,
                category=dim,
                severity=status,
                reason=text,
                evidence=evidence,
                source_type=str(reason.get("source_type") or "SYSTEM"),
                source_id=str(reason.get("source_id") or dim) if reason.get("source_id") else dim,
                detected_at=now,
            ))
    for key, finding in by_key.items():
        if key not in seen:
            finding.resolved_at = now


@router.get("/projects/{project_id}/health-findings")
async def project_health_findings_persisted(project_id: str,
                                            only_active: bool = True,
                                            session: AsyncSession = Depends(get_session),
                                            auth: AuthContext = Depends(get_auth)):
    """Персистентные находки health (R-09-033, ТЗ 9.35).

    Lazy-бэкфилл (once): если персистентных находок нет, а кэшированные
    компоненты (ProjectHealthComponent.reasons) есть — создать находки из них;
    факт бэкфилла фиксируется флагом в settings организации (список project_id
    «health_findings_backfill»), повторное чтение идемпотентно (находки уже есть).
    """
    auth.require("project.read")
    project = await _project_or_404(session, auth, project_id)
    from app.models.projects import ProjectHealthComponent, ProjectHealthFinding

    rows = (await session.execute(select(ProjectHealthFinding).where(
        ProjectHealthFinding.project_id == project_id))).scalars().all()
    if not rows:
        # Lazy-бэкфилл из кэшированных компонентов (однократно — далее находки персистентны)
        components = (await session.execute(select(ProjectHealthComponent).where(
            ProjectHealthComponent.project_id == project_id))).scalars().all()
        comp_map: dict[str, dict] = {}
        for comp in components:
            reasons = list(comp.reasons or [])
            if not reasons:
                reasons = [{"source_type": "SYSTEM", "source_id": comp.dimension,
                            "text": comp.explanation or ""}]
            comp_map[comp.dimension] = {"status": comp.status, "explanation": comp.explanation,
                                        "reasons": reasons, "calculated_at": comp.calculated_at}
        if comp_map:
            await _sync_health_findings(session, project_id, auth.organization_id, comp_map)
            rows = (await session.execute(select(ProjectHealthFinding).where(
                ProjectHealthFinding.project_id == project_id))).scalars().all()
            # флаг once в settings организации (project.settings-колонки нет —
            # Organization.settings, ключ = список project_id)
            try:
                org = (await session.execute(select(Organization).where(
                    Organization.id == auth.organization_id))).scalars().first()
                if org is not None:
                    settings_map = {**(org.settings or {})}
                    done = list(settings_map.get("health_findings_backfill") or [])
                    if project_id not in done:
                        done.append(project_id)
                        settings_map["health_findings_backfill"] = done[-500:]
                        org.settings = settings_map
            except Exception:  # noqa: BLE001 — флаг best-effort, бэкфилл уже сделан
                pass
            await session.commit()
            rows = (await session.execute(select(ProjectHealthFinding).where(
                ProjectHealthFinding.project_id == project_id))).scalars().all()
    if only_active:
        rows = [r for r in rows if r.resolved_at is None]
    order = {"CRITICAL": 0, "WARNING": 1, "HEALTHY": 2, "UNKNOWN": 3}
    rows.sort(key=lambda r: (order.get(r.severity, 9), r.category, r.detected_at))
    return ok({
        "project_id": project_id,
        "overall": project.health_status,
        "total": len(rows),
        "findings": [{
            "id": f.id,
            "category": f.category,
            "severity": f.severity,
            "reason": f.reason,
            "source_type": f.source_type,
            "source_id": f.source_id,
            "evidence": f.evidence or {},
            "detected_at": f.detected_at,
            "resolved_at": f.resolved_at,
            "created_at": f.created_at,
            "created_by": f.created_by,
        } for f in rows],
    })


@router.get("/projects/{project_id}/truth")
async def project_truth(project_id: str, session: AsyncSession = Depends(get_session),
                        auth: AuthContext = Depends(get_auth)):
    """Project Truth: AGREED..AT_RISK по позициям + lineage (ТЗ 71 ч.2, 6.18).

    FINALIZATION §3 — чистое чтение: НЕ создаёт снимков, аудиторских записей и
    иных бизнес-данных; не меняет состояние проекта. Сохранение снимка — только
    POST /projects/{project_id}/truth/snapshots; разрешение конфликта — только
    POST /projects/{project_id}/truth/conflicts/{conflict_id}/resolve.
    Активные решения конфликтов (RESOLVED_BY_USER) только ПРИСОЕДИНЯЮТСЯ к ответу.
    """
    auth.require("project.read")
    await _project_or_404(session, auth, project_id)
    truth = await build_project_truth(session, project_id)
    summary = truth.summary()
    # P0-4: состояние закрытия в PROJECT TRUTH («закрыт с исключением» виден сразу)
    project = await _project_or_404(session, auth, project_id)
    summary["closure"] = await _closure_public_state(session, auth, project)
    # FINALIZATION §4: активные решения конфликтов (только чтение; решение создаётся
    # отдельным явным действием — чтение страницы решением НЕ считается).
    resolutions = await get_resolutions_map(session, project_id=project_id)
    for c in summary.get("conflicts") or []:
        r = resolutions.get(c.get("conflict_id") or "")
        if r is not None:
            c["resolution_status"] = "RESOLVED_BY_USER"
            c["resolution"] = r
    return ok(summary)


class ResolveConflictIn(BaseModel):
    chosen_source_type: str
    reason: str
    snapshot_id: str | None = None


@router.get("/projects/{project_id}/truth/snapshots")
async def project_truth_snapshots(project_id: str, session: AsyncSession = Depends(get_session),
                                  auth: AuthContext = Depends(get_auth)):
    """История снимков Project Truth (append-only; FINALIZATION §3)."""
    auth.require("project.read")
    await _project_or_404(session, auth, project_id)
    rows = await list_truth_snapshots(session, project_id=project_id)
    resolutions = await list_resolutions(session, project_id=project_id)
    return ok({"snapshots": rows, "resolutions": resolutions})


@router.post("/projects/{project_id}/truth/snapshots")
async def project_truth_snapshot_create(project_id: str,
                                        session: AsyncSession = Depends(get_session),
                                        auth: AuthContext = Depends(get_auth)):
    """ЯВНАЯ фиксация снимка Project Truth (FINALIZATION §3).

    Идемпотентна: повторная фиксация неизменившегося состояния не создаёт дубль.
    Право project.update; история append-only; аудит + событие в одной транзакции.
    """
    auth.require("project.update")
    await _project_or_404(session, auth, project_id)
    truth = await build_project_truth(session, project_id)
    result = await save_truth_snapshot(session, project_id=project_id, truth=truth,
                                       generated_by=auth.user_id)
    await session.commit()
    return ok(result)


@router.post("/projects/{project_id}/truth/conflicts/{conflict_id}/resolve")
async def project_truth_conflict_resolve(project_id: str, conflict_id: str,
                                         body: ResolveConflictIn,
                                         session: AsyncSession = Depends(get_session),
                                         auth: AuthContext = Depends(get_auth)):
    """ЯВНОЕ разрешение конфликта пользователем → RESOLVED_BY_USER (FINALIZATION §4).

    Требуются: сторона конфликта в chosen_source_type, основание (reason ≥ 5),
    право project.update. Решение НЕ переписывает исходные документы и не меняет
    финансовый канон (семантика override — решение владельца В8); исходный
    конфликт и история остаются доступны (audit + append-only таблица решений).
    W2-9 (roadmap D-4): решение фиксируется снапшотом резолюции в той же
    транзакции (состояние Truth с учётом решения, append-only).
    Повторное применение идемпотентно.
    """
    auth.require("project.update")
    project = await _project_or_404(session, auth, project_id)
    user = (await session.execute(select(User).where(User.id == auth.user_id))).scalars().first()
    label = " ".join(x for x in [user.first_name if user else None, user.last_name if user else None] if x) \
        or (user.email if user else None)
    result = await resolve_truth_conflict(
        session, project_id=project.id, conflict_id=conflict_id,
        chosen_source_type=body.chosen_source_type, reason=body.reason,
        user_id=auth.user_id, user_label=label)
    await session.commit()
    return ok(result)


@router.get("/projects/{project_id}/truth/traceability")
async def project_truth_traceability(project_id: str, session: AsyncSession = Depends(get_session),
                                     auth: AuthContext = Depends(get_auth)):
    """Сквозная трассировка по позициям: baseline → спецификация → закупка →
    поставка → монтаж + old→new (CR). Связи только по устойчивым идентификаторам;
    недоказанные связи — UNMATCHED (FINALIZATION §5)."""
    auth.require("project.read")
    await _project_or_404(session, auth, project_id)
    data = await build_truth_traceability(session, project_id)
    return ok(data)


@router.get("/projects/{project_id}/timeline")
async def project_timeline(project_id: str, session: AsyncSession = Depends(get_session),
                           auth: AuthContext = Depends(get_auth)):
    """Activity Timeline проекта (ТЗ 6.19, 6.58)."""
    auth.require("project.read")
    await _project_or_404(session, auth, project_id)
    rows = (await session.execute(select(EntityActivity).where(
        (EntityActivity.entity_id == project_id) | (
            EntityActivity.entity_id.in_(select(Issue.id).where(Issue.project_id == project_id)))
    ).order_by(EntityActivity.created_at.desc()).limit(50))).scalars().all()
    from app.models.system import AuditLog

    logs = (await session.execute(select(AuditLog).where(
        AuditLog.entity_type == "project", AuditLog.entity_id == project_id)
        .order_by(AuditLog.created_at.desc()).limit(50))).scalars().all()
    timeline = [{"at": a.created_at, "type": a.activity_type, "actor": a.actor_type, "payload": a.payload} for a in rows]
    timeline += [{"at": l.created_at, "type": l.action, "actor": l.actor_type, "payload": {"old": l.old_value, "new": l.new_value}} for l in logs]
    timeline.sort(key=lambda x: x["at"], reverse=True)
    return ok(timeline[:80])


@router.get("/projects/{project_id}/baselines")
async def list_baselines(project_id: str, session: AsyncSession = Depends(get_session),
                         auth: AuthContext = Depends(get_auth)):
    auth.require("project.read")
    await _project_or_404(session, auth, project_id)
    rows = (await session.execute(select(ProjectBaseline).where(
        ProjectBaseline.project_id == project_id).order_by(ProjectBaseline.version_number))).scalars().all()
    return ok([{"id": b.id, "version_number": b.version_number, "status": b.status,
                "approved_at": b.approved_at, "created_at": b.created_at} for b in rows])


@router.get("/projects/{project_id}/baseline-vs-current")
async def baseline_vs_current(project_id: str, session: AsyncSession = Depends(get_session),
                              auth: AuthContext = Depends(get_auth)):
    """Сравнение утверждённого baseline с текущим состоянием (MASTER SPEC S3,
    ТЗ 23-24 ч.2, новый промпт §8.2). Read-only расчёт из фактических источников:

    - строки (equipment_id — устойчивая связь): agreed baseline vs current
      (ADDED/REMOVED/INCREASED/DECREASED/UNCHANGED);
    - сделка: плановая выручка baseline vs текущая;
    - открытые Change Requests (несведённые изменения);
    - честные ограничения: сроки/маржа в baseline-снимке не фиксировались
      (snapshot содержит объёмы и стоимость договора) — не выдумываются.
    """
    auth.require("project.read")
    project = await _project_or_404(session, auth, project_id)
    baseline = (await session.execute(select(ProjectBaseline).where(
        ProjectBaseline.project_id == project_id,
        ProjectBaseline.status == "APPROVED").order_by(
        ProjectBaseline.version_number.desc()).limit(1))).scalars().first()
    if not baseline:
        raise ValidationFailed("Утверждённый baseline отсутствует — сравнивать не с чем",
                               details={"hint": "создайте и утвердите baseline проекта"})
    baseline_items = (await session.execute(select(ProjectBaselineItem).where(
        ProjectBaselineItem.baseline_id == baseline.id))).scalars().all()

    baseline_by_eq: dict[str, dict] = {}
    baseline_deal_value: float | None = None
    for item in baseline_items:
        if item.entity_type == "SPECIFICATION_ITEM" and item.entity_id:
            snap = item.snapshot or {}
            baseline_by_eq[item.entity_id] = {
                "name": item.name, "qty": float(snap.get("agreed") or 0),
                "part_number": snap.get("part_number"),
            }
        elif item.entity_type == "CONTRACT_VALUE":
            baseline_deal_value = float((item.snapshot or {}).get("value") or 0)

    from app.services.truth_service import build_project_truth

    truth = await build_project_truth(session, project_id)
    current_by_eq = {l.equipment_id: l for l in truth.lines if l.equipment_id}
    eq_ids: list[str | None] = list(dict.fromkeys(list(baseline_by_eq) + list(current_by_eq)))
    lines: list[dict] = []
    for eq_id in eq_ids:
        base = baseline_by_eq.get(eq_id)
        cur = current_by_eq.get(eq_id)
        base_qty = float(base["qty"]) if base else None
        cur_qty = float(cur.agreed) if cur else None
        if base is None and cur is not None:
            status = "ADDED"
        elif cur is None and base is not None:
            status = "REMOVED"
        elif base_qty is not None and cur_qty is not None and abs(cur_qty - base_qty) > 1e-9:
            status = "INCREASED" if cur_qty > base_qty else "DECREASED"
        else:
            status = "UNCHANGED"
        lines.append({
            "equipment_id": eq_id,
            "name": (cur.name if cur else (base or {}).get("name")),
            "baseline_qty": base_qty, "current_qty": cur_qty,
            "qty_delta": (round(cur_qty - base_qty, 6)
                          if base_qty is not None and cur_qty is not None else None),
            "status": status,
        })
    lines.sort(key=lambda x: (x["status"] == "UNCHANGED", x["name"] or ""))

    current_deal_value = float(project.planned_revenue or 0)
    open_crs = (await session.execute(select(ChangeRequest).where(
        ChangeRequest.project_id == project_id,
        ChangeRequest.status.notin_(["IMPLEMENTED", "REJECTED", "CANCELLED"])))).scalars().all()
    return ok({
        "baseline": {"id": baseline.id, "version_number": baseline.version_number,
                     "approved_at": baseline.approved_at, "notes": baseline.notes},
        "current": {"current_spec_version": (truth.baseline_meta or {}).get("current_spec_version")
                    if truth.baseline_meta else None},
        "lines": lines,
        "lines_summary": {
            "total": len(lines),
            "changed": sum(1 for l in lines if l["status"] not in ("UNCHANGED",)),
        },
        "deal": {"baseline_value": baseline_deal_value, "current_value": current_deal_value,
                 "delta": (round(current_deal_value - baseline_deal_value, 2)
                           if baseline_deal_value is not None else None)},
        "finance": {"planned": truth.financial.get("revenue_recognized"),
                    "committed": truth.financial.get("committed"),
                    "actual_cost": truth.financial.get("actual_cost"),
                    "current_margin": truth.financial.get("margin"),
                    "forecast_margin": truth.financial.get("forecast_margin"),
                    "kind": truth.financial.get("kind")},
        "open_changes": [{"id": cr.id, "number": cr.number, "title": cr.title,
                          "type": cr.type, "status": cr.status,
                          "financial_impact": cr.financial_impact,
                          "schedule_impact_days": cr.schedule_impact_days}
                         for cr in open_crs],
        "limitations": [
            "Сроки и маржа в baseline-снимке не фиксировались (снимок содержит объёмы "
            "строк и стоимость договора) — сравнение по ним недоступно без фактов.",
        ],
    })


class CreateBaselineIn(BaseModel):
    notes: str | None = None


@router.post("/projects/{project_id}/baselines")
async def create_baseline(project_id: str, body: CreateBaselineIn,
                          session: AsyncSession = Depends(get_session),
                          auth: AuthContext = Depends(get_auth)):
    """Baseline из текущего подтверждённого состояния (ТЗ 23 ч.1, 10.30)."""
    auth.require("project.update")
    project = await _project_or_404(session, auth, project_id)
    approved = (await session.execute(select(ProjectBaseline).where(
        ProjectBaseline.project_id == project_id, ProjectBaseline.status == "APPROVED"))).scalars().all()
    if approved:
        raise BusinessRuleBlocked("Утверждённый baseline существует. Изменения — только через Change Request (ТЗ 10.30-10.31)")
    last = (await session.execute(select(ProjectBaseline).where(
        ProjectBaseline.project_id == project_id).order_by(ProjectBaseline.version_number.desc()).limit(1))).scalars().first()
    baseline = ProjectBaseline(project_id=project_id,
                               version_number=(last.version_number + 1) if last else 1,
                               status="DRAFT", created_by=auth.user_id, notes=body.notes)
    session.add(baseline)
    await session.flush()
    truth = await build_project_truth(session, project_id)
    for line in truth.lines:
        session.add(ProjectBaselineItem(
            baseline_id=baseline.id, entity_type="SPECIFICATION_ITEM", entity_id=line.equipment_id,
            name=line.name,
            snapshot={"agreed": line.agreed, "planned": line.agreed,
                      "part_number": line.key, "manufacturer": line.manufacturer}))
    session.add(ProjectBaselineItem(
        baseline_id=baseline.id, entity_type="CONTRACT_VALUE", name="Стоимость договора",
        snapshot={"value": float(project.planned_revenue or 0)}))
    await audit_service.audit(session, entity_type="project_baseline", entity_id=baseline.id, action="CREATE",
                              organization_id=auth.organization_id)
    await session.commit()
    return ok({"id": baseline.id, "version_number": baseline.version_number, "status": baseline.status})


@router.post("/baselines/{baseline_id}/approve")
async def approve_baseline(baseline_id: str, session: AsyncSession = Depends(get_session),
                           auth: AuthContext = Depends(get_auth)):
    """После approval baseline становится immutable (ТЗ 5.23)."""
    auth.require("project.update")
    baseline = (await session.execute(select(ProjectBaseline).where(
        ProjectBaseline.id == baseline_id))).scalars().first()
    if not baseline or not (await session.execute(select(Project).where(
            Project.id == baseline.project_id, Project.organization_id == auth.organization_id))).scalars().first():
        raise NotFound("Baseline не найден")
    baseline.status = "APPROVED"
    baseline.approved_by = auth.user_id
    baseline.approved_at = utcnow()
    await events.emit_event(session, event_type="BASELINE_APPROVED", entity_type="project",
                            entity_id=baseline.project_id, payload={"baseline": baseline.id},
                            organization_id=auth.organization_id)
    await audit_service.audit(session, entity_type="project_baseline", entity_id=baseline.id,
                              action="APPROVE", organization_id=auth.organization_id)
    await session.commit()
    return ok({"id": baseline.id, "status": baseline.status})


@router.get("/projects/{project_id}/specifications")
async def project_specifications(project_id: str, session: AsyncSession = Depends(get_session),
                                 auth: AuthContext = Depends(get_auth)):
    auth.require("specification.read")
    await _project_or_404(session, auth, project_id)
    from app.models.projects import SpecificationVersion, SpecificationItem

    specs = (await session.execute(select(Specification).where(Specification.project_id == project_id))).scalars().all()
    result = []
    for spec in specs:
        versions = (await session.execute(select(SpecificationVersion).where(
            SpecificationVersion.specification_id == spec.id).order_by(SpecificationVersion.version_number))).scalars().all()
        result.append({"id": spec.id, "name": spec.name, "number": spec.number, "status": spec.status,
                       # P0-7: current-версия для редактора позиций CR (БЫЛО → СТАЛО)
                       "current_version_id": spec.current_version_id,
                       "versions": [{"id": v.id, "version_number": v.version_number, "status": v.status,
                                     "created_at": v.created_at, "change_note": v.change_note,
                                     "items_count": (await session.execute(select(func.count(SpecificationItem.id)).where(
                                         SpecificationItem.specification_version_id == v.id))).scalar() or 0}
                                    for v in versions]})
    return ok(result)


class SpecVersionIn(BaseModel):
    specification_id: str
    items: list[dict]
    change_note: str | None = None


@router.post("/projects/{project_id}/specifications")
async def create_spec_version(project_id: str, body: SpecVersionIn,
                              session: AsyncSession = Depends(get_session),
                              auth: AuthContext = Depends(get_auth)):
    """Новая версия спецификации; diff сохраняется автоматически (ТЗ 26 ч.2)."""
    auth.require("specification.update")
    await _project_or_404(session, auth, project_id)
    spec = (await session.execute(select(Specification).where(
        Specification.id == body.specification_id, Specification.project_id == project_id))).scalars().first()
    if not spec:
        raise NotFound("Спецификация не найдена")
    from app.services.specification_service import compare_versions, create_version_with_items

    old_version_id = spec.current_version_id
    version = await create_version_with_items(session, organization_id=auth.organization_id,
                                              specification=spec, items=body.items,
                                              created_by=auth.user_id, change_note=body.change_note)
    diff = []
    if old_version_id:
        diff = await compare_versions(session, auth.organization_id, old_version_id, version.id)
    await events.emit_event(session, event_type="SPECIFICATION_CHANGED", entity_type="specification",
                            entity_id=spec.id, payload={"version": version.version_number,
                                                        "changes": len([d for d in diff if d["change_type"] != "UNCHANGED"])},
                            organization_id=auth.organization_id)
    await session.commit()
    return ok({"version_id": version.id, "version_number": version.version_number, "diff": diff})


@router.get("/specifications/compare")
async def compare_specifications(from_id: str, to_id: str, session: AsyncSession = Depends(get_session),
                                 auth: AuthContext = Depends(get_auth)):
    auth.require("specification.read")
    from app.services.specification_service import compare_versions

    diff = await compare_versions(session, auth.organization_id, from_id, to_id)
    return ok(diff)


@router.get("/specifications/{version_id}/items")
async def spec_version_items(version_id: str, session: AsyncSession = Depends(get_session),
                             auth: AuthContext = Depends(get_auth)):
    auth.require("specification.read")
    from app.models.projects import SpecificationItem

    items = (await session.execute(select(SpecificationItem).where(
        SpecificationItem.specification_version_id == version_id).order_by(SpecificationItem.line_number))).scalars().all()
    # source_requirement_id в ответе: UI показывает, из какого требования выросла
    # позиция (доказанная связь, ТЗ §7); отсутствие — честная неподтверждённость
    return ok([{"id": i.id, "line_number": i.line_number, "name": i.name, "manufacturer": i.manufacturer,
                "model": i.model, "part_number": i.part_number, "quantity": i.quantity, "unit": i.unit,
                "unit_price": i.unit_price, "equipment_id": i.equipment_id, "status": i.status,
                "source_requirement_id": i.source_requirement_id} for i in items])


@router.get("/specification-items/{item_id}/supply-trace")
async def specification_item_supply_trace(item_id: str, session: AsyncSession = Depends(get_session),
                                          auth: AuthContext = Depends(get_auth)):
    """Доказуемая трассировка позиции спецификации: заказано / поставлено / принято /
    отклонено / осталось к поставке (roadmap §16, read-only).

    Связи считаются ТОЛЬКО по явным FK (specification_item_id позиций заказов и
    позиций поставок) — совпадение названий/цен/порядка не используется.
    Нет связей → нули и link_basis=UNCONFIRMED: честное «не подтверждено»,
    объём не вычисляется эвристикой. Чужая организация → 404.
    """
    auth.require("specification.read")
    from app.models.procurement import PurchaseOrder, PurchaseOrderItem
    from app.models.projects import Specification, SpecificationItem, SpecificationVersion
    from app.models.supply import Delivery, DeliveryItem
    from app.domain.demand import DELIVERY_ACCEPTED_STATUSES

    spec_item = (await session.execute(select(SpecificationItem).where(
        SpecificationItem.id == item_id,
        SpecificationItem.organization_id == auth.organization_id))).scalars().first()
    if not spec_item:
        raise NotFound("Позиция спецификации не найдена")
    version = (await session.execute(select(SpecificationVersion).where(
        SpecificationVersion.id == spec_item.specification_version_id))).scalars().first()
    spec = (await session.execute(select(Specification).where(
        Specification.id == version.specification_id))).scalars().first() if version else None

    # Заказано: позиции заказов с явной связью (отменённые заказы не считаются —
    # та же семантика, что в Demand Engine ORDERED)
    po_rows = (await session.execute(
        select(PurchaseOrderItem, PurchaseOrder.number, PurchaseOrder.status)
        .join(PurchaseOrder, PurchaseOrder.id == PurchaseOrderItem.purchase_order_id)
        .where(PurchaseOrderItem.specification_item_id == spec_item.id,
               PurchaseOrder.organization_id == auth.organization_id,
               PurchaseOrder.status != "CANCELLED")
        .order_by(PurchaseOrder.created_at))).all()
    ordered_total = sum(float(poi.quantity or 0) for poi, _n, _s in po_rows)
    delivered_total = sum(float(poi.received_quantity or 0) for poi, _n, _s in po_rows)

    # Поставлено/принято/отклонено: позиции поставок с явной связью; факт приёмки —
    # только терминальные поставки (ACCEPTED / PARTIALLY_ACCEPTED / REJECTED),
    # тот же контракт, что в Demand Engine и финансовом каноне
    di_rows = (await session.execute(
        select(DeliveryItem, Delivery.number, Delivery.status, Delivery.delivery_date)
        .join(Delivery, Delivery.id == DeliveryItem.delivery_id)
        .where(DeliveryItem.specification_item_id == spec_item.id,
               Delivery.organization_id == auth.organization_id,
               Delivery.status.in_(("ACCEPTED", "PARTIALLY_ACCEPTED", "REJECTED")))
        .order_by(Delivery.created_at))).all()
    accepted_total = sum(float(di.accepted_quantity or 0)
                         for di, _n, s, _d in di_rows if s in DELIVERY_ACCEPTED_STATUSES)
    rejected_total = sum(float(di.rejected_quantity or 0) for di, _n, _s, _d in di_rows)
    remaining_to_deliver = max(ordered_total - delivered_total, 0.0)

    return ok({
        "specification_item": {
            "id": spec_item.id, "name": spec_item.name, "line_number": spec_item.line_number,
            "quantity": float(spec_item.quantity or 0), "unit": spec_item.unit,
            "status": spec_item.status, "equipment_id": spec_item.equipment_id,
            "version_id": version.id if version else None,
            "version_number": version.version_number if version else None,
            "version_status": version.status if version else None,
            "specification_id": spec.id if spec else None,
            "specification_name": spec.name if spec else None,
            "project_id": spec.project_id if spec else None,
        },
        "link_basis": "CONFIRMED" if (po_rows or di_rows) else "UNCONFIRMED",
        "ordered": {"total": ordered_total,
                    "orders": [{"purchase_order_item_id": poi.id, "po_number": n,
                                "po_status": s, "quantity": float(poi.quantity or 0),
                                "received_quantity": float(poi.received_quantity or 0)}
                               for poi, n, s in po_rows]},
        "delivered": {"total": delivered_total},
        "accepted": {"total": accepted_total},
        "rejected": {"total": rejected_total},
        "remaining_to_deliver": remaining_to_deliver,
        "deliveries": [{"delivery_item_id": di.id, "delivery_number": n, "delivery_status": s,
                        "delivery_date": d.isoformat() if d else None,
                        "delivered_quantity": float(di.delivered_quantity or 0),
                        "accepted_quantity": float(di.accepted_quantity or 0),
                        "rejected_quantity": float(di.rejected_quantity or 0)}
                       for di, n, s, d in di_rows],
    })


@router.post("/specification-versions/{version_id}/approve")
async def approve_specification_version(version_id: str, session: AsyncSession = Depends(get_session),
                                        auth: AuthContext = Depends(get_auth)):
    """Утверждение версии спецификации (ТЗ 9.42): только APPROVED-версия становится
    «согласованием» в Project Truth (agreed) и в gate готовности WP."""
    auth.require("specification.update")
    from app.models.projects import Specification, SpecificationItem, SpecificationVersion
    from app.core.db import utcnow as _utcnow

    version = (await session.execute(select(SpecificationVersion).where(
        SpecificationVersion.id == version_id))).scalars().first()
    if not version:
        raise NotFound("Версия спецификации не найдена")
    spec = (await session.execute(select(Specification).where(
        Specification.id == version.specification_id))).scalars().first()
    if not spec:
        raise NotFound("Спецификация не найдена")
    items_count = len((await session.execute(select(SpecificationItem.id).where(
        SpecificationItem.specification_version_id == version.id))).all())
    if items_count == 0:
        raise ValidationFailed("Нельзя утвердить пустую версию спецификации")
    if version.status == "APPROVED":
        raise ValidationFailed("Версия уже утверждена")
    version.status = "APPROVED"
    version.approved_by = auth.user_id
    version.approved_at = _utcnow()
    spec.status = "APPROVED"
    spec.current_version_id = version.id
    await audit_service.audit(session, entity_type="specification", entity_id=spec.id, action="APPROVE_VERSION",
                              new_value={"version": version.version_number}, organization_id=auth.organization_id)
    await events.emit_event(session, event_type="SPECIFICATION_APPROVED", entity_type="specification",
                            entity_id=spec.id, payload={"version": version.version_number, "items": items_count},
                            organization_id=auth.organization_id)
    await session.commit()
    return ok({"version_id": version.id, "status": version.status, "items": items_count})


class ChangeActionIn(BaseModel):
    comment: str | None = None


@router.post("/changes/{change_id}/submit")
async def submit_change(change_id: str, session: AsyncSession = Depends(get_session),
                        auth: AuthContext = Depends(get_auth)):
    """Подача CR (ТЗ 9.46 DRAFT→SUBMITTED).

    W2-4 (roadmap C-4 кр.3): согласование CR идёт через Approval Engine
    (ТЗ 10.52-10.56; sequential/parallel согласно org-настройке
    approval_default_mode, дефолт SEQUENTIAL). Заявка создаётся атомарно с
    подачей: согласующие — роли org-настройки change_approval_roles
    (дефолт ADMIN/OWNER — как у прежнего прямого approve), дедлайн SLA —
    approval_sla_hours (дефолт 48 ч). Прямой /approve при активной заявке
    блокируется (409) — обход движка закрыт.
    """
    from datetime import timedelta

    from app.models.finance import ApprovalRequest, ApprovalStep
    from app.workers.scheduler import APPROVAL_SLA_HOURS

    auth.require("change.create")
    cr = (await session.execute(select(ChangeRequest).where(
        ChangeRequest.id == change_id, ChangeRequest.organization_id == auth.organization_id))).scalars().first()
    if not cr:
        raise NotFound("Change Request не найден")
    workflows.assert_transition("CHANGE_REQUEST", cr.status, "SUBMITTED")
    cr.status = "SUBMITTED"
    # W2-4: активная заявка CR уже есть — повторная подача не создаёт дубль
    # (идемпотентность, как у КП)
    pending = (await session.execute(select(ApprovalRequest).where(
        ApprovalRequest.organization_id == auth.organization_id,
        ApprovalRequest.entity_type == "change", ApprovalRequest.entity_id == cr.id,
        ApprovalRequest.status == "PENDING"))).scalars().first()
    approval_id = None
    if not pending:
        org = (await session.execute(select(Organization).where(
            Organization.id == auth.organization_id))).scalars().first()
        org_settings = (org.settings or {}) if org else {}
        mode = org_settings.get("approval_default_mode", "SEQUENTIAL")
        if mode not in ("SEQUENTIAL", "PARALLEL"):
            raise ValidationFailed(
                f"Настройка approval_default_mode должна быть SEQUENTIAL или PARALLEL "
                f"(получено {mode!r})")
        sla_hours = org_settings.get("approval_sla_hours", APPROVAL_SLA_HOURS)
        try:
            sla_hours_f = float(sla_hours)
            if sla_hours_f < 0:
                raise ValueError
        except (TypeError, ValueError):
            raise ValidationFailed(
                f"Настройка approval_sla_hours должна быть неотрицательным числом "
                f"(получено {sla_hours!r})")
        approval = ApprovalRequest(
            organization_id=auth.organization_id, entity_type="change", entity_id=cr.id,
            approval_type="CHANGE",
            title=f"Согласование CR {cr.number}: {cr.title}",
            mode=mode, requested_by=auth.user_id,
            payload={"change_number": cr.number, "change_type": cr.type,
                     "financial_impact": cr.financial_impact,
                     "schedule_impact_days": cr.schedule_impact_days,
                     "project_id": cr.project_id},
            due_at=utcnow() + timedelta(hours=sla_hours_f))
        session.add(approval)
        await session.flush()
        approval_id = approval.id
        # согласующие — роли настройки (дефолт ADMIN/OWNER); активные пользователи,
        # единая адресация движка
        from app.events.subscribers import _users_with_role

        roles = org_settings.get("change_approval_roles")
        role_codes = tuple(roles) if isinstance(roles, list) and roles and \
            all(isinstance(r, str) and r.strip() for r in roles) else ("ADMIN", "OWNER")
        approvers = await _users_with_role(session, auth.organization_id, *role_codes)
        if not approvers:
            approvers = [auth.user_id]  # прежний fallback: заявку не «теряем»
        if mode == "PARALLEL":
            # ТЗ 10.55: все шаги CURRENT — одобрение завершает заявку, когда
            # одобрены все; один REJECT отклоняет (decide())
            step_statuses = ["CURRENT"] * len(approvers[:3])
        else:
            step_statuses = ["CURRENT" if i == 0 else "WAITING" for i in range(len(approvers[:3]))]
        for i, (uid, status) in enumerate(zip(approvers[:3], step_statuses), start=1):
            session.add(ApprovalStep(approval_request_id=approval.id, step_order=i,
                                     approver_user_id=uid, status=status))
        await audit_service.audit(session, entity_type="change_request", entity_id=cr.id,
                                  action="SUBMIT_APPROVAL",
                                  new_value={"approval_id": approval.id, "mode": mode},
                                  organization_id=auth.organization_id)
        await events.emit_event(
            session, event_type="APPROVAL_REQUESTED", entity_type="change_request",
            entity_id=cr.id,
            payload={"approval_id": approval.id, "title": approval.title,
                     "reason": f"Согласование CR {cr.number}", "approver_ids": approvers,
                     "requested_by": auth.user_id, "mode": mode},
            organization_id=auth.organization_id)
    await session.commit()
    return ok({"id": cr.id, "status": cr.status, "approval_id": approval_id})


@router.post("/changes/{change_id}/approve")
async def approve_change(change_id: str, body: ChangeActionIn,
                         session: AsyncSession = Depends(get_session),
                         auth: AuthContext = Depends(get_auth)):
    """Утверждение CR (legacy-путь для CR без заявки движка).

    W2-4 (roadmap C-4 кр.3): если по CR есть активная заявка Approval Engine
    (все CR, поданные через /submit после W2-4), прямое утверждение блокируется
    (409) — решение принимается в движке (POST /approval-requests/{id}/approve);
    обход обязательного этапа через альтернативный API закрыт.
    """
    from app.models.finance import ApprovalRequest

    auth.require("change.approve")
    cr = (await session.execute(select(ChangeRequest).where(
        ChangeRequest.id == change_id, ChangeRequest.organization_id == auth.organization_id))).scalars().first()
    if not cr:
        raise NotFound("Change Request не найден")
    pending = (await session.execute(select(ApprovalRequest).where(
        ApprovalRequest.organization_id == auth.organization_id,
        ApprovalRequest.entity_type == "change", ApprovalRequest.entity_id == cr.id,
        ApprovalRequest.status == "PENDING"))).scalars().first()
    if pending:
        raise BusinessRuleBlocked(
            f"CR на согласовании (заявка {pending.id}): прямое утверждение запрещено — "
            "решение через Approval Engine: POST /approval-requests/{id}/approve")
    if cr.status not in ("SUBMITTED", "ANALYSIS", "APPROVAL_REQUIRED"):
        raise BusinessRuleBlocked(f"Изменение в статусе {cr.status} не может быть утверждено")
    cr.status = "APPROVED"
    cr.approved_by = auth.user_id
    await events.emit_event(session, event_type="CHANGE_APPROVED", entity_type="change_request",
                            entity_id=cr.id, payload={"comment": body.comment},
                            organization_id=auth.organization_id)
    await audit_service.audit(session, entity_type="change_request", entity_id=cr.id, action="APPROVE",
                              new_value={"comment": body.comment}, organization_id=auth.organization_id)
    await session.commit()
    return ok({"id": cr.id, "status": cr.status})


@router.post("/changes/{change_id}/reject")
async def reject_change(change_id: str, body: ChangeActionIn,
                        session: AsyncSession = Depends(get_session),
                        auth: AuthContext = Depends(get_auth)):
    """Отклонение CR (legacy-путь для CR без заявки движка; W2-4: при активной
    заявке движка — 409, решение через POST /approval-requests/{id}/reject)."""
    from app.models.finance import ApprovalRequest

    auth.require("change.approve")
    cr = (await session.execute(select(ChangeRequest).where(
        ChangeRequest.id == change_id, ChangeRequest.organization_id == auth.organization_id))).scalars().first()
    if not cr:
        raise NotFound("Change Request не найден")
    pending = (await session.execute(select(ApprovalRequest).where(
        ApprovalRequest.organization_id == auth.organization_id,
        ApprovalRequest.entity_type == "change", ApprovalRequest.entity_id == cr.id,
        ApprovalRequest.status == "PENDING"))).scalars().first()
    if pending:
        raise BusinessRuleBlocked(
            f"CR на согласовании (заявка {pending.id}): прямое отклонение запрещено — "
            "решение через Approval Engine: POST /approval-requests/{id}/reject")
    cr.status = "REJECTED"
    await audit_service.audit(session, entity_type="change_request", entity_id=cr.id, action="REJECT",
                              new_value={"comment": body.comment}, organization_id=auth.organization_id)
    await session.commit()
    return ok({"id": cr.id, "status": cr.status})


# ------------------------------------------------- P0-7: Change Impact Propagation

async def _change_or_404(session: AsyncSession, auth: AuthContext, change_id: str) -> ChangeRequest:
    cr = (await session.execute(select(ChangeRequest).where(
        ChangeRequest.id == change_id,
        ChangeRequest.organization_id == auth.organization_id))).scalars().first()
    if not cr:
        raise NotFound("Change Request не найден")
    return cr


@router.get("/changes/{change_id}/impact")
async def get_change_impact(change_id: str, session: AsyncSession = Depends(get_session),
                            auth: AuthContext = Depends(get_auth)):
    """Последний снимок анализа последствий CR (P0-7): БЫЛО → СТАЛО → ПОСЛЕДСТВИЯ.

    Анализ — отдельная операция (POST /analyze): здесь только чтение
    последнего прогона; анализ не выполнялся → run=None с подсказкой.
    """
    auth.require("change.read")
    cr = await _change_or_404(session, auth, change_id)
    payload = await change_impact_service.get_latest_impact(session, cr)
    if payload is None:
        return ok({"run": None, "findings": [], "totals": {},
                   "hint": "Анализ ещё не выполнялся — POST /changes/{id}/analyze"})
    return ok(payload)


class AnalyzeChangeIn(BaseModel):
    auto_issues: bool = False  # создавать Issues для HIGH/CRITICAL последствий (с дедупом)


@router.post("/changes/{change_id}/analyze")
async def analyze_change(change_id: str, body: AnalyzeChangeIn | None = None,
                         session: AsyncSession = Depends(get_session),
                         auth: AuthContext = Depends(get_auth)):
    """IMPACT ANALYSIS (P0-7): вычислить последствия изменения.

    Анализ НЕ меняет спецификацию/PO/стоимость/маржу/сроки — создаёт только
    снимок прогона (история прогонов сохраняется) и, по флагу auto_issues,
    Issues для HIGH/CRITICAL последствий (дедуп по fingerprint: повторный
    анализ того же CR не плодит дубли).
    """
    auth.require("change.read")
    cr = await _change_or_404(session, auth, change_id)
    payload = await change_impact_service.analyze_change_request(
        session, change_request=cr, organization_id=auth.organization_id,
        user_id=auth.user_id, auto_issues=bool(body.auto_issues) if body else False)
    await session.commit()
    return ok(payload)


@router.post("/changes/{change_id}/apply")
async def apply_change(change_id: str, session: AsyncSession = Depends(get_session),
                       auth: AuthContext = Depends(get_auth)):
    """APPLY CHANGE (P0-7): применить СОГЛАСОВАННОЕ изменение к спецификации.

    Только из статуса APPROVED (легальный переход APPROVED → IMPLEMENTED).
    Применение = новая версия спецификации через существующий механизм
    версионирования (прежние версии не переписываются); PO/стоимость/
    baseline не изменяются — отмена/перезаказ выполняются в закупочном
    контуре отдельными бизнес-решениями.
    """
    auth.require("change.approve")
    cr = await _change_or_404(session, auth, change_id)
    result = await change_impact_service.apply_change_request(
        session, change_request=cr, organization_id=auth.organization_id, user_id=auth.user_id)
    await session.commit()
    return ok(result)


class ChangeItemIn(BaseModel):
    """Позиция изменения: что меняется (entity) и как (old → new), P0-7."""
    entity_type: str = "specification_item"
    entity_id: str
    field_name: str | None = None
    old_value: dict | None = None
    new_value: dict | None = None
    reason: str | None = None


@router.get("/changes/{change_id}/items")
async def list_change_items(change_id: str, session: AsyncSession = Depends(get_session),
                            auth: AuthContext = Depends(get_auth)):
    """Позиции CR: структурированное БЫЛО → СТАЛО по каждой позиции (P0-7)."""
    auth.require("change.read")
    cr = await _change_or_404(session, auth, change_id)
    rows = (await session.execute(select(ChangeRequestItem).where(
        ChangeRequestItem.change_request_id == cr.id))).scalars().all()
    return ok([{"id": i.id, "entity_type": i.entity_type, "entity_id": i.entity_id,
                "field_name": i.field_name, "old_value": i.old_value,
                "new_value": i.new_value, "reason": i.reason} for i in rows])


@router.post("/changes/{change_id}/items")
async def add_change_item(change_id: str, body: ChangeItemIn,
                          session: AsyncSession = Depends(get_session),
                          auth: AuthContext = Depends(get_auth)):
    """Добавить позицию изменения. Только в DRAFT: после submit содержимое CR
    зафиксировано (анализ/согласование/применение работают с неизменным составом)."""
    auth.require("change.create")
    cr = await _change_or_404(session, auth, change_id)
    if cr.status != "DRAFT":
        raise BusinessRuleBlocked(
            f"Позиции изменения добавляются только в черновике (статус {cr.status})")
    item = ChangeRequestItem(change_request_id=cr.id, entity_type=body.entity_type,
                             entity_id=body.entity_id, field_name=body.field_name,
                             old_value=body.old_value, new_value=body.new_value,
                             reason=body.reason)
    session.add(item)
    await audit_service.audit(session, entity_type="change_request", entity_id=cr.id,
                              action="ADD_ITEM",
                              new_value={"entity_type": body.entity_type, "entity_id": body.entity_id,
                                         "field_name": body.field_name, "new_value": body.new_value},
                              organization_id=auth.organization_id)
    await session.commit()
    return ok({"id": item.id, "change_request_id": cr.id})


@router.delete("/changes/{change_id}/items/{item_id}")
async def delete_change_item(change_id: str, item_id: str,
                             session: AsyncSession = Depends(get_session),
                             auth: AuthContext = Depends(get_auth)):
    """Удалить позицию изменения (только DRAFT — состав зафиксирован после submit)."""
    auth.require("change.create")
    cr = await _change_or_404(session, auth, change_id)
    if cr.status != "DRAFT":
        raise BusinessRuleBlocked(
            f"Позиции изменения изменяются только в черновике (статус {cr.status})")
    item = (await session.execute(select(ChangeRequestItem).where(
        ChangeRequestItem.id == item_id,
        ChangeRequestItem.change_request_id == cr.id))).scalars().first()
    if not item:
        raise NotFound("Позиция изменения не найдена")
    await session.delete(item)
    await audit_service.audit(session, entity_type="change_request", entity_id=cr.id,
                              action="REMOVE_ITEM",
                              old_value={"entity_id": item.entity_id, "field_name": item.field_name},
                              organization_id=auth.organization_id)
    await session.commit()
    return ok({"id": item_id, "deleted": True})


class TransitionIn(BaseModel):
    to_status: str
    reason: str | None = None


class BlockerReasonIn(BaseModel):
    """Причина override по конкретному блокеру (P0-4: по КАЖДОМУ критическому)."""
    blocker_id: str
    blocker_type: str | None = None
    reason: str


class ClosureOverrideIn(BaseModel):
    """Тело override закрытия: ПРИЧИНА (общая + по каждому блокеру) + ВЛИЯНИЕ
    + ОБОСНОВАНИЕ + ПОДТВЕРЖДЕНИЕ.

    Блокеры система вычисляет сама (evaluate_closure_gate) — клиент не может
    «объявить» их отсутствие; в blocker_reasons он объясняет КАЖДЫЙ критический
    блокер по его id из живого чеклиста GET /projects/{id}/closure-override.
    """
    reason: str | None = None                          # общая причина (обязательная)
    blocker_reasons: list[BlockerReasonIn] = []        # причина по каждому блокеру
    financial_impact: str | None = None                # ВЛИЯНИЕ: финансовое (обязательное)
    schedule_impact: str | None = None                 # ВЛИЯНИЕ: сроковое (опционально)
    justification: str | None = None                   # ОБОСНОВАНИЕ / доказательства (обязательное)
    confirm: bool = False                              # ПОДТВЕРЖДЕНИЕ (обязательное true)


@router.get("/projects/{project_id}/closure-override")
async def get_closure_override(project_id: str, session: AsyncSession = Depends(get_session),
                               auth: AuthContext = Depends(get_auth)):
    """Состояние ворот закрытия проекта + журнал override (P0-4).

    Блокеры пересчитываются из данных проекта при каждом запросе — после
    override блокеры, проблемы, недопоставки и документы остаются в системе,
    и ворота продолжают показывать BLOCKED (override не «стирает» блокеры).

    Семантика состояний (однозначность, аналог P0-2):
      workflow_status / closure_gate_status / closure_override_status /
      effective_state (COMPLETED_WITH_EXCEPTION — осознанное завершение).
    """
    auth.require("project.read")
    project = await _project_or_404(session, auth, project_id)
    return ok(await _closure_public_state_with_history(session, auth, project))


async def _closure_public_state_with_history(session: AsyncSession, auth: AuthContext,
                                             project: Project) -> dict:
    from app.models.projects import ClosureOverrideRecord

    state = await _closure_public_state(session, auth, project)
    records = (await session.execute(select(ClosureOverrideRecord).where(
        ClosureOverrideRecord.organization_id == auth.organization_id,
        ClosureOverrideRecord.project_id == project.id,
    ).order_by(ClosureOverrideRecord.created_at.desc()))).scalars().all()
    from app.services.closure_service import _override_to_dict

    state["overrides"] = [_override_to_dict(r) for r in records]
    return state


@router.post("/projects/{project_id}/closure-override")
async def closure_override(project_id: str, body: ClosureOverrideIn,
                           session: AsyncSession = Depends(get_session),
                           auth: AuthContext = Depends(get_auth)):
    """Управляемый override ворот закрытия — полная обязательная последовательность:

    НАРУШЕНИЕ → ПРИЧИНА (по каждому блокеру) → ВЛИЯНИЕ → ПРОВЕРКА ПРАВА
    → ПОДТВЕРЖДЕНИЕ → EXECUTION → AUDIT.

    Override:
    - относится к конкретному проекту / конкретному переходу в COMPLETED /
      конкретному снимку блокеров; глобальных настроек не касается и «отключить
      ворота» не может — ворота продолжают работать для всех проектов;
    - НЕ исправляет и НЕ удаляет блокеры: issues, недопоставки, документы,
      финансовые расхождения и evidence остаются в системе;
    - не создаёт вторую статус-машину: переход должен существовать в workflow
      PROJECT (из ACTIVE в COMPLETED).
    """
    auth.require("project.update")
    project = await _project_or_404(session, auth, project_id)

    # Идемпотентность / состояние проекта
    if project.status == "COMPLETED":
        existing = await active_override(session, auth.organization_id, project.id)
        if existing:
            from app.services.closure_service import _override_to_dict

            return ok({**_override_to_dict(existing), "idempotent": True,
                       "project_status": project.status})
        raise ConflictError("Проект уже завершён — override не требуется")
    if project.status != "ACTIVE":
        raise ConflictError(
            f"Из статуса {project.status} переход в COMPLETED невозможен — override "
            "не расширяет workflow, сначала переведите проект в ACTIVE")

    # 1. НАРУШЕНИЕ — блокеры вычисляет система по данным проекта (не по словам клиента)
    gate = await evaluate_closure_gate(session, project, persist_check=False)
    blockers = gate["blockers"]
    if gate["status"] != "BLOCKED" or not blockers:
        raise ValidationFailed(
            f"Активных блокеров закрытия не обнаружено (ворота: {gate['status']}): "
            "override не применим — завершите проект обычным способом")

    # 2. ПРИЧИНА — общая + по КАЖДОМУ критическому блокеру
    reason = (body.reason or "").strip()
    if len(reason) < 10:
        raise ValidationFailed("Причина override обязательна (минимум 10 символов)")
    provided: dict[str, str] = {}
    for br in body.blocker_reasons or []:
        provided[str(br.blocker_id)] = (br.reason or "").strip()
    unresolved = [b for b in blockers if len(provided.get(str(b["id"]), "")) < 5]
    if unresolved:
        raise ValidationFailed(
            "Причина обязательна по каждому критическому блокеру: " + "; ".join(
                f"{b['id']} ({b['type']})" for b in unresolved),
            details={"blockers_without_reason": [b["id"] for b in unresolved]})

    # 3. ВЛИЯНИЕ — финансовое влияние обязательно, сроковое опционально
    financial_impact = (body.financial_impact or "").strip()
    if not financial_impact:
        raise ValidationFailed("Финансовое влияние override обязательно для заполнения")
    schedule_impact = (body.schedule_impact or "").strip() or None

    # 4. ПРОВЕРКА ПРАВА — на backend (UI может скрывать кнопку, backend проверяет сам)
    auth.require("closure.override")

    # 5. ПОДТВЕРЖДЕНИЕ — явное осознанное согласие уполномоченного пользователя
    justification = (body.justification or "").strip()
    if body.confirm is not True:
        raise ValidationFailed("Требуется явное подтверждение override (confirm=true)")
    if len(justification) < 10:
        raise ValidationFailed("Обоснование/доказательства обязательны (минимум 10 символов)")

    # EXECUTION ограничен workflow: переход ACTIVE → COMPLETED должен существовать
    if not workflows.can_transition("PROJECT", project.status, "COMPLETED"):
        raise ValidationFailed(
            f"Override не расширяет workflow: из статуса {project.status} переход "
            "в COMPLETED невозможен")

    # EXECUTION — запись override создаётся в той же транзакции, что и переход:
    # любой сбой откатывает и запись, и смену статуса. Блокеры НЕ изменяются.
    blocker_resolutions = [{
        "blocker_id": b["id"], "blocker_type": b["type"],
        "blocker_description": b["description"], "impact": b.get("impact"),
        "override_reason": provided[str(b["id"])],
    } for b in blockers]
    record = ClosureOverrideRecord(
        organization_id=auth.organization_id,
        project_id=project.id, transition="COMPLETED",
        gate_status="BLOCKED",
        blockers_snapshot=blockers,
        blocker_resolutions=blocker_resolutions,
        before_state=project.status, after_state="COMPLETED",
        reason=reason, financial_impact=financial_impact, schedule_impact=schedule_impact,
        justification=justification,
        actor=auth.user_id, actor_role=",".join(auth.roles) if auth.roles else None,
        result="EXECUTED",
    )
    session.add(record)
    await session.flush()  # запись видна в этой же транзакции

    old = project.status
    project.status = "COMPLETED"
    if not project.actual_end_date:
        project.actual_end_date = utcnow().date()

    # W13-3: фиксация финансового результата закрытия с исключением (ТЗ 9.71).
    # Append-only срез канона: результат COMPLETED_WITH_EXCEPTION фиксируется
    # так же честно, как и обычное закрытие — без «улучшения» цифр.
    await record_closure_result(
        session, project, gate_status="BLOCKED", override_used=True,
        created_by=auth.user_id)

    # AUDIT — существующий механизм: события + audit_log (второй механизм не создаётся)
    await events.emit_event(session, event_type="PROJECT_STATUS_CHANGED", entity_type="project",
                            entity_id=project.id,
                            payload={"from": old, "to": "COMPLETED",
                                     "via": "closure-override",
                                     "override_id": record.id,
                                     "blockers": len(blockers)},
                            organization_id=auth.organization_id)
    await events.emit_event(session, event_type="CLOSURE_OVERRIDE_EXECUTED", entity_type="project",
                            entity_id=project.id,
                            payload={"override_id": record.id, "before": old,
                                     "after": "COMPLETED", "blockers": len(blockers)},
                            organization_id=auth.organization_id)
    await audit_service.audit(session, entity_type="project", entity_id=project.id,
                              action="CLOSURE_OVERRIDE",
                              old_value={"status": old, "closure_gate_status": "BLOCKED"},
                              new_value={"status": "COMPLETED", "via": "closure-override",
                                         "override_id": record.id,
                                         "blockers_snapshot": blockers,
                                         "blocker_resolutions": blocker_resolutions,
                                         "reason": reason,
                                         "financial_impact": financial_impact,
                                         "schedule_impact": schedule_impact,
                                         "justification": justification},
                              organization_id=auth.organization_id)
    await audit_service.audit(session, entity_type="project", entity_id=project.id,
                              action="TRANSITION",
                              old_value={"status": old},
                              new_value={"status": "COMPLETED", "via": "closure-override",
                                         "override_id": record.id},
                              organization_id=auth.organization_id)
    await session.commit()

    from app.services.closure_service import _override_to_dict

    state = closure_state(project.status, "BLOCKED", True)
    return ok({**_override_to_dict(record), "idempotent": False, **state})


@router.post("/projects/{project_id}/transition")
async def transition_project(project_id: str, body: TransitionIn,
                             session: AsyncSession = Depends(get_session),
                             auth: AuthContext = Depends(get_auth)):
    """Переход статуса проекта по workflow PROJECT (ТЗ 10.63) — раньше статус менялся
    только через PATCH без проверки. При переходе в COMPLETED автоматически выполняется
    проверка готовности к сдаче (handover): NOT_READY и открытые недопоставки блокируют
    закрытие (409) — ранее проект закрывался без блокировки (гэп E2E-прогона, Task 31).
    """
    auth.require("project.update")
    project = await _project_or_404(session, auth, project_id)
    if not workflows.can_transition("PROJECT", project.status, body.to_status):
        raise ValidationFailed(workflows.transition_denied_message(
            "PROJECT", project.status, body.to_status))
    requirements = workflows.transition_requirements("PROJECT", project.status, body.to_status)
    if requirements.get("permission"):
        auth.require(requirements["permission"])
    # Ворота завершения ДО смены статуса: run_handover_check коммитит свою запись,
    # поэтому мутации статуса делаем строго после (транзакция остаётся целостной)
    gate_summary = None
    if body.to_status == "COMPLETED":
        from app.services.lifecycle_service import project_completion_gate

        gate_summary = await project_completion_gate(session, project)
    old = project.status
    project.status = body.to_status
    if body.to_status == "COMPLETED" and not project.actual_end_date:
        from app.core.db import utcnow as _utcnow

        project.actual_end_date = _utcnow().date()
    # W13-3: фиксация финансового результата закрытия (ТЗ 9.71) — срез канона
    # на момент COMPLETED, append-only. Ошибка фиксации не откатывает закрытие:
    # срез пишется в той же транзакции, при исключении — честный 500 до commit.
    closure_result = None
    if body.to_status == "COMPLETED":
        from app.services.closure_service import record_closure_result

        closure_result = await record_closure_result(
            session, project, gate_status="READY", override_used=False,
            created_by=auth.user_id)
    await events.emit_event(session, event_type="PROJECT_STATUS_CHANGED", entity_type="project",
                            entity_id=project.id,
                            payload={"from": old, "to": body.to_status, "reason": body.reason,
                                     "gate": gate_summary},
                            organization_id=auth.organization_id)
    await audit_service.audit(session, entity_type="project", entity_id=project.id,
                              action="TRANSITION", old_value={"status": old},
                              new_value={"status": body.to_status, "reason": body.reason},
                              organization_id=auth.organization_id)
    await session.commit()
    return ok({"id": project.id, "status": project.status,
               "previous_status": old, "gate": gate_summary,
               "closure_result": closure_result})


@router.get("/projects/{project_id}/closure-result")
async def get_closure_result(project_id: str,
                             session: AsyncSession = Depends(get_session),
                             auth: AuthContext = Depends(get_auth)):
    """Зафиксированный финансовый результат закрытия (ТЗ 9.71; W13-3).

    Возвращает последнюю фиксацию (append-only) и её актуальность: текущий
    расчёт канона сравнивается со срезом — расхождение НЕ исправляется задним
    числом, а честно помечается stale=true с причиной.
    """
    auth.require("finance.read")
    project = await _project_or_404(session, auth, project_id)
    from app.models.finance import ProjectClosureResult
    from app.services.closure_service import closure_state, active_override
    from app.services.finance_canon import compute_project_financials

    latest = (await session.execute(select(ProjectClosureResult).where(
        ProjectClosureResult.project_id == project.id,
        ProjectClosureResult.organization_id == auth.organization_id)
        .order_by(ProjectClosureResult.created_at.desc()).limit(1))).scalars().first()

    canon = await compute_project_financials(session, project.id, project=project)
    current = None
    if canon is not None:
        percent = canon.margins.get("current", {}).get("percent")
        current = {
            "revenue_recognized": float(canon.revenue.get("recognized") or 0),
            "cost_current": float(canon.cost.get("current_cost") or 0),
            "margin_current": float(canon.margins.get("current", {}).get("amount") or 0),
            "margin_percent": float(percent) if percent is not None else None,
        }

    recorded = None
    stale = False
    stale_reason: str | None = None
    if latest is not None:
        recorded = {
            "id": latest.id, "effective_state": latest.effective_state,
            "gate_status": latest.gate_status, "override_used": latest.override_used,
            "revenue_recognized": float(latest.revenue_recognized or 0),
            "cost_current": float(latest.cost_current or 0),
            "margin_current": float(latest.margin_current or 0),
            "margin_percent": float(latest.margin_percent or 0),
            "currency": latest.currency, "created_at": str(latest.created_at or ""),
        }
        if current is not None:
            drift = (abs(recorded["revenue_recognized"] - current["revenue_recognized"])
                     + abs(recorded["cost_current"] - current["cost_current"]))
            if drift > 0.005:
                stale = True
                stale_reason = ("Финансовые данные изменились после фиксации "
                                f"(Δ={round(drift, 2)} {recorded['currency']}) — срез не "
                                "переписывается задним числом; см. актуальный расчёт ниже.")
    else:
        stale = project.status == "COMPLETED"
        if stale:
            stale_reason = ("Проект закрыт, но финансовый результат не зафиксирован: закрытие "
                            "выполнено до включения фиксации. Срез можно создать повторным "
                            "фиксированием при следующем легальном закрытии.")

    override_active = await active_override(session, auth.organization_id, project.id) is not None
    return ok({
        "project_id": project.id,
        "state": closure_state(project.status,
                               "BLOCKED" if override_active and project.status == "COMPLETED" else "READY",
                               override_active),
        "recorded": recorded,
        "current": current,
        "stale": stale, "stale_reason": stale_reason,
    })


@router.post("/projects/{project_id}/run-audit",
             responses={202: {"description": "Принято в обработку (ТЗ 5.5): {job_id, status}"}})
async def run_project_audit(project_id: str, session: AsyncSession = Depends(get_session),
                            auth: AuthContext = Depends(get_auth)):
    """AI-аудит проекта: 202 + job (ТЗ 5.39, 6.65)."""
    auth.require("ai.run")
    await _project_or_404(session, auth, project_id)
    job = await jobs.enqueue(session, job_type="AI_ANALYSIS", queue="ai",
                             payload={"agent_code": "PROJECT_AUDITOR", "task_type": "PROJECT_ANALYSIS",
                                      "entity_type": "project", "entity_id": project_id,
                                      "requested_by": auth.user_id},
                             organization_id=auth.organization_id)
    await session.commit()
    return accepted(job.id)


@router.post("/projects/{project_id}/as-built-analysis",
             responses={202: {"description": "Принято в обработку (ТЗ 5.5): {job_id, status}"}})
async def as_built_analysis(project_id: str, session: AsyncSession = Depends(get_session),
                            auth: AuthContext = Depends(get_auth)):
    """AI-сверка исполнительной документации (as-built) со спецификацией → job (ТЗ 40 ч.2, 10.45).
    Тот же паттерн, что risk-analysis: job AI_ANALYSIS → AS_BUILT_AUDITOR → поллинг GET /jobs/{id}."""
    auth.require("ai.run")
    await _project_or_404(session, auth, project_id)
    job = await jobs.enqueue(session, job_type="AI_ANALYSIS", queue="ai",
                             payload={"agent_code": "AS_BUILT_AUDITOR", "task_type": "AS_BUILT_ANALYSIS",
                                      "entity_type": "project", "entity_id": project_id,
                                      "requested_by": auth.user_id},
                             organization_id=auth.organization_id)
    await session.commit()
    return accepted(job.id)


@router.post("/projects/{project_id}/handover-check")
async def handover_check(project_id: str, session: AsyncSession = Depends(get_session),
                         auth: AuthContext = Depends(get_auth)):
    """Комплексная проверка готовности к сдаче (ТЗ 41-42 ч.2)."""
    auth.require("project.update")
    await _project_or_404(session, auth, project_id)
    await events.emit_event(session, event_type="HANDOVER_CHECK_STARTED", entity_type="project",
                            entity_id=project_id, organization_id=auth.organization_id)
    check = await run_handover_check(session, project_id, started_by=auth.user_id)
    return ok({"id": check.id, "readiness": check.readiness_status, "scores": check.scores,
               "overall": check.overall_score, "reasons": check.reasons, "blockers": check.blockers})


@router.get("/projects/{project_id}/forecast")
async def project_forecast(project_id: str, session: AsyncSession = Depends(get_session),
                           auth: AuthContext = Depends(get_auth)):
    """Прогноз всегда FORECAST ≠ FACT (ТЗ 5.46, 10.70, 66 ч.2).

    W14-Block B (R-05-046): полная 4-меточная таксономия — каждый блок помечен
    kind (FACT/CALCULATED/FORECAST/AI_ESTIMATE), прогноз никогда не смешивается
    с фактом. forecast_confidence — только при наличии AI-оценки (иначе None:
    не выдумываем уверенность там, где нет модели).
    """
    auth.require("finance.read")
    await _project_or_404(session, auth, project_id)
    truth = await build_project_truth(session, project_id)
    revenue = truth.financial.get("revenue", 0)
    cost = truth.financial.get("cost", 0)
    margin_pct = (revenue - cost) / revenue * 100 if revenue else None
    # факторы риска: недопоставка → доп. закупка/логистика
    factors = []
    if truth.totals["shortage"] > 0:
        factors.append({"label": "Доп. закупка из-за недопоставки", "delta_percent": -1.2})
    open_issues = truth.open_issues
    if open_issues > 2:
        factors.append({"label": "Доп. работы по открытым проблемам", "delta_percent": -0.8})
    from app.domain.finance import forecast_margin

    forecast = forecast_margin(margin_pct or 0, factors)

    # AI_ESTIMATE: последний завершённый прогноз FORECAST_AGENT по проекту
    # (kind=AI_ESTIMATE, не смешивается с детерминированным FORECAST выше)
    from app.models.ai import AiTask

    ai_task = (await session.execute(select(AiTask).where(
        AiTask.agent_code == "FORECAST_AGENT", AiTask.entity_id == project_id,
        AiTask.status == "COMPLETED").order_by(AiTask.created_at.desc()).limit(1))).scalars().first()
    ai_estimate = None
    if ai_task and isinstance(ai_task.output, dict):
        ai_forecast = ai_task.output.get("forecast")
        if isinstance(ai_forecast, dict):
            ai_estimate = {"kind": "AI_ESTIMATE", "is_forecast": True,
                           "value": ai_forecast.get("forecast_margin_percent",
                                                    ai_forecast.get("eac_margin_percent")),
                           "as_of": ai_forecast.get("as_of"),
                           "ai_task_id": ai_task.id,
                           "disclaimer": "Оценка AI-модели; не является фактом (ТЗ 5.46)"}

    return ok({
        # FACT — фактическая база из Project Truth (не прогноз)
        "fact": {"revenue": revenue, "cost": cost,
                 "margin_percent": margin_pct, "kind": "FACT"},
        # CALCULATED — расчёт от плановой базы
        "calculated": {"planned_margin_percent": forecast["planned_margin_percent"],
                       "kind": "CALCULATED"},
        # FORECAST — детерминированный прогноз (план + факторы риска)
        **forecast,
        # AI_ESTIMATE — последний прогноз модели (или None)
        "ai_estimate": ai_estimate,
        "forecast_confidence": (ai_task.output or {}).get("confidence") if ai_task else None,
        "taxonomy": ["FACT", "CALCULATED", "FORECAST", "AI_ESTIMATE"],
    })
