"""AI Evaluation / Golden Dataset / Regression Gate (ТЗ Part 3 §48-50, Part 7 §7.45,
Part 11 §11.4, §11.47-11.49; Part 14 §14.23, §14.79-14.81; W15 Block C: R-03-048/049/050,
R-07-045, R-11-004/043/044/045, R-14-019/066).

Golden-кейсы: вход (input_context с entity_id реальной сущности org'а) + expected
(набор проверок structured output). Прогон выполняет агента через Orchestrator
(app.ai.agents.run_agent → AGENT_RUNNERS) и сверяет вывод с expected:

    {"path": "questions", "op": "nonempty"}
    {"path": "recommendation", "op": "eq", "value": "CLARIFICATION"}
    {"path": "deviations", "op": "len_gte", "value": 1}

Каждый прогон — реальная AiTask (COMPLETED/FAILED) с полным журналом ai_runs/ai_tool_calls.
Права: ai.run — как у остальных /ai/* маршрутов (ТЗ 5.56).

W15 Block C:
- ПОЛНЫЙ набор метрик прогона (ТЗ 11.47): extraction accuracy, matching
  precision/recall, FPR/FNR, confidence calibration (биннинг), schema validity,
  human acceptance rate, task completion rate — из результатов прогона +
  фактических записей обратной связи; сохраняются в run.details.metrics.
- Golden Dataset версии (ТЗ 11.48): create/version/list/seed детерминированных
  эталонов по 6 категориям (RFQ/Specification/Contract/Delivery/Equipment/Quote);
  тег версии в input_context.dataset (без миграций — дельта для W15-D).
- Привязка prompt/model/agent-версии к run (details.binding) — сравнимость прогонов.
- Regression Gate (ТЗ 11.49): пороги min_score/min_schema/max_critical_errors/
  max_fp_rate/min_accuracy/min_recall + blocking_policy; compare(runA, runB) →
  PASS/FAIL с причинами; cost/latency regression — отдельный не-блокирующий
  компонент (ТЗ 14.80-14.81).
"""
from __future__ import annotations

import hashlib
import json
import time

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.agents import AGENT_RUNNERS, AGENTS, run_agent
from app.ai.evaluation_datasets import dataset_content_hash, expand_seed
from app.ai.evaluation_metrics import (
    calibration_from_confidence,
    compute_run_metrics,
    evaluate_gate,
    human_feedback_metrics,
    resolve_thresholds,
)
from app.core import audit as audit_service
from app.core.context import AuthContext, get_auth
from app.core.db import get_session
from app.core.envelope import ok
from app.core.errors import NotFound, ValidationFailed
from app.models.ai import AiEvaluationRun, AiFeedback, AiFinding, AiRun, GoldenCase

router = APIRouter()

# entity_type для AiTask по агенту (на случай, когда раннер не фиксирует его сам)
_ENTITY_TYPES: dict[str, str] = {
    "RFQ_ANALYZER": "rfq",
    "REQUIREMENT_ANALYST": "rfq",
    "CONTRACT_AUDITOR": "contract",
    "DELIVERY_AUDITOR": "delivery",
    "SPECIFICATION_ANALYST": "specification",
    "PROJECT_AUDITOR": "project",
    "PROJECT_SUMMARIZER": "project",
    "QUOTE_ANALYST": "quote",
    "QUOTE_ASSISTANT": "quote",
    "LOSS_ANALYST": "quote",
    "WIN_ANALYST": "quote",
    "SUBSTITUTION_ANALYST": "equipment",
    "EQUIPMENT_MATCHER": "requirement",
}

# entity_kind сидирования → модель с organization_id (проверка принадлежности org)
_SEED_ENTITY_MODELS: dict[str, str] = {
    "rfq": "rfq", "specification": "specification", "contract": "contract",
    "delivery": "delivery", "equipment": "equipment", "quote": "quote",
    "requirement": "requirement",  # requirement не в entity_belongs_to_org_map — проверяется отдельно
}


class GoldenCaseIn(BaseModel):
    agent_code: str
    task_type: str | None = None
    input_context: dict = {}
    expected: list[dict] = []
    notes: str | None = None


class EvaluationGateIn(BaseModel):
    """Regression Gate (ТЗ 11.49): пороги качества, ниже которых деплой/активация
    новой версии AI блокируется. Пустой gate → пороги организации
    (org.settings.ai_regression_gate_*; см. GATE_SETTING_KEYS)."""
    min_score_percent: float | None = None
    min_schema_validity_percent: float | None = None
    max_critical_errors: int | None = None
    max_fp_rate: float | None = None
    min_accuracy: float | None = None
    min_recall: float | None = None
    block_on_critical_errors: bool = True
    # Политика блокировки (R-11-045): false → рекомендательный режим
    # (verdict FAIL фиксируется, blocked=False — выпуск не блокируется)
    blocking_policy: bool = True


class DatasetRefIn(BaseModel):
    name: str
    version: str


class EvaluationRunIn(BaseModel):
    agent_code: str
    trigger: str = "MANUAL"  # MANUAL | REGRESSION | PRE_DEPLOY (ТЗ 11.48)
    gate: EvaluationGateIn | None = None
    dataset: DatasetRefIn | None = None  # прогон только кейсов версии датасета


class DatasetCaseIn(BaseModel):
    category: str | None = None
    agent_code: str
    task_type: str | None = None
    input_context: dict = {}
    expected: list[dict] = []
    notes: str | None = None


class DatasetCreateIn(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    version: str = Field(min_length=1, max_length=32)
    description: str | None = None
    cases: list[DatasetCaseIn]


class DatasetSeedIn(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    version: str = Field(min_length=1, max_length=32)
    description: str | None = None
    entities: dict[str, list[str]] = {}
    categories: list[str] | None = None


class CompareIn(BaseModel):
    run_a: str
    run_b: str
    thresholds: dict | None = None


def _get_path(obj: object, path: str) -> tuple[object, bool]:
    """Достаёт значение по пути 'a.b.0.c' (dict-ключи и цифровые индексы списков)."""
    cur = obj
    for part in (path or "").split("."):
        if part == "":
            continue
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        elif isinstance(cur, list) and part.isdigit() and int(part) < len(cur):
            cur = cur[int(part)]
        else:
            return None, False
    return cur, True


def _check(output: dict, chk: dict) -> dict:
    """Одна проверка expected-набора: {path, op, value?} → {path, op, passed, actual}."""
    path, op = str(chk.get("path", "")), str(chk.get("op", ""))
    value, found = _get_path(output, path)
    passed = False
    if op == "nonempty":
        passed = found and value is not None and (len(value) > 0 if hasattr(value, "__len__") else bool(value))
    elif op == "eq":
        passed = found and value == chk.get("value")
    elif op == "ne":
        passed = found and value != chk.get("value")
    elif op in ("len_gte", "len_lte", "len_eq"):
        n = len(value) if found and hasattr(value, "__len__") else None
        target = chk.get("value", 0)
        passed = (n is not None and n >= int(target)) if op == "len_gte" else \
                 (n is not None and n <= int(target)) if op == "len_lte" else \
                 (n is not None and n == int(target))
    elif op in ("gt", "gte", "lt", "lte"):
        try:
            passed = found and value is not None and {
                "gt": value > chk.get("value"), "gte": value >= chk.get("value"),
                "lt": value < chk.get("value"), "lte": value <= chk.get("value")}[op]
        except TypeError:
            passed = False
    elif op == "contains":
        try:
            passed = found and value is not None and chk.get("value") in value
        except TypeError:
            passed = False
    elif op == "exists":
        passed = found and value is not None
    result = {"path": path, "op": op, "passed": bool(passed),
              "actual": value if isinstance(value, (str, int, float, bool, type(None))) else
                        (f"<{len(value)} items>" if hasattr(value, "__len__") else str(type(value).__name__))}
    if chk.get("kind") is not None:
        result["kind"] = chk.get("kind")  # negative-эталон → FP/TN в метриках (ТЗ 11.47)
    return result


def _serialize_case(case: GoldenCase) -> dict:
    return {"id": case.id, "agent_code": case.agent_code, "task_type": case.task_type,
            "input_context": case.input_context or {}, "expected": case.expected or [],
            "notes": case.notes, "created_at": case.created_at, "updated_at": case.updated_at}


def _case_dataset_tag(case: GoldenCase) -> dict:
    tag = (case.input_context or {}).get("dataset")
    return dict(tag) if isinstance(tag, dict) else {}


def _agent_bundle_hash(agent_code: str) -> str:
    """Отпечаток версии агента (spec): task_types/output_schema/model_policy/self_check —
    привязка прогона к «версии агента» без миграций (сравнимость прогонов)."""
    spec = AGENTS[agent_code]
    payload = json.dumps({"code": spec.code, "task_types": spec.task_types,
                          "output_schema": spec.output_schema,
                          "model_policy": spec.model_policy,
                          "self_check": spec.self_check}, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


async def _human_and_calibration(session: AsyncSession, organization_id: str,
                                 agent_code: str | None) -> tuple[dict, dict]:
    """R-14-019: human acceptance/correction/hallucination + калибровка (ТЗ 11.47)
    из ФАКТИЧЕСКИХ записей ai_feedback × ai_findings организации (по агенту)."""
    stmt = (select(AiFeedback.feedback_type, AiFinding.confidence)
            .join(AiFinding, AiFeedback.ai_finding_id == AiFinding.id)
            .where(AiFinding.organization_id == organization_id))
    if agent_code:
        stmt = stmt.where(AiFinding.agent_code == agent_code)
    rows = (await session.execute(stmt)).all()
    samples = [(float(conf), ft) for ft, conf in rows if conf is not None]
    human = human_feedback_metrics([(ft, conf) for ft, conf in rows])
    calibration = calibration_from_confidence(samples)
    human["note"] = "агрегаты из фактических записей ai_findings/ai_feedback организации" + \
        (f", agent_code={agent_code}" if agent_code else "")
    return human, calibration


async def _cost_aggregate(session: AsyncSession, task_ids: list[str]) -> dict:
    """R-14-066: cost per task из фактических ai_runs прогона.
    Детерминированный/mock провайдер → стоимость оценочная (маркер cost_is_mock);
    раннер без вызова модели → 0 с честной пометкой."""
    if not task_ids:
        return {"total": 0.0, "per_task": 0.0, "providers": [], "cost_is_mock": True,
                "note": "раннер не вызывал модель (детерминированный) — стоимость 0"}
    rows = (await session.execute(select(AiRun.provider, AiRun.model, AiRun.cost).where(
        AiRun.ai_task_id.in_(task_ids)))).all()
    if not rows:
        return {"total": 0.0, "per_task": 0.0, "providers": [], "cost_is_mock": True,
                "note": "раннер не вызывал модель (детерминированный) — стоимость 0"}
    total = sum(float(r.cost or 0) for r in rows)
    providers = sorted({r.provider for r in rows})
    return {"total": round(total, 6),
            "per_task": round(total / len(rows), 6),
            "providers": providers,
            "cost_is_mock": providers == ["mock"],
            "note": "оценочная стоимость mock-провайдера" if providers == ["mock"] else
                    "стоимость по фактическим ai_runs"}


async def _validated_seed_entities(session: AsyncSession, organization_id: str,
                                   entities: dict[str, list[str]]) -> None:
    """Честная проверка сидирования: каждый entity_id принадлежит организации."""
    from app.models.commercial import Requirement, Rfq
    from app.models.equipment import Equipment
    from app.models.projects import Contract, Specification
    from app.models.quotes import Quote
    from app.models.supply import Delivery

    models = {"rfq": Rfq, "specification": Specification, "contract": Contract,
              "delivery": Delivery, "equipment": Equipment, "quote": Quote,
              "requirement": Requirement}
    for kind, ids in (entities or {}).items():
        model = models.get(kind)
        if model is None:
            raise ValidationFailed(f"Неизвестный entity_kind: {kind} (допустимо: {sorted(models)})")
        for eid in ids or []:
            row = (await session.execute(select(model.id).where(
                model.id == str(eid), model.organization_id == organization_id))).first()
            if not row:
                raise ValidationFailed(
                    f"Сущность {kind}/{eid} не найдена в вашей организации — "
                    "эталон на чужих данных создать нельзя (tenant isolation)")


async def _create_dataset(session: AsyncSession, organization_id: str, user_id: str | None,
                          name: str, version: str, description: str | None,
                          cases: list[dict]) -> dict:
    """Создание версии датасета: тег в input_context.dataset, манифест + аудит."""
    created: list[GoldenCase] = []
    for c in cases:
        agent_code = c["agent_code"]
        task_type = c.get("task_type") or (AGENTS[agent_code].task_types or ["EVALUATION"])[0]
        ctx = dict(c.get("input_context") or {})
        ctx["entity_id"] = c.get("entity_id") or ctx.get("entity_id")
        ctx["dataset"] = {"name": name, "version": version, "category": c.get("category") or "-"}
        case = GoldenCase(organization_id=organization_id, agent_code=agent_code,
                          task_type=task_type, input_context=ctx,
                          expected=c.get("expected") or [], notes=c.get("notes"))
        session.add(case)
        created.append(case)
    await session.flush()
    manifest = _dataset_manifest(name, version, description, created)
    await audit_service.audit(session, entity_type="golden_dataset",
                              entity_id=f"{name}@{version}", action="CREATE",
                              new_value=manifest, organization_id=organization_id)
    return manifest


def _dataset_manifest(name: str, version: str, description: str | None,
                      cases: list[GoldenCase]) -> dict:
    """Манифест версии датасета из фактических кейсов (список/list/сравнимость)."""
    agents = sorted({c.agent_code for c in cases})
    categories = sorted({(_case_dataset_tag(c).get("category") or "-") for c in cases})
    hash_payload = [{"agent_code": c.agent_code, "task_type": c.task_type,
                     "entity_id": (c.input_context or {}).get("entity_id"),
                     "expected": c.expected or []} for c in cases]
    return {"name": name, "version": version, "description": description,
            "cases_total": len(cases), "agents": agents, "categories": categories,
            "case_ids": [c.id for c in cases],
            "content_hash": dataset_content_hash(hash_payload),
            "created_at": min((c.created_at for c in cases), default=None)}


@router.get("/ai/evaluation/cases")
async def list_cases(agent_code: str | None = Query(None),
                     session: AsyncSession = Depends(get_session),
                     auth: AuthContext = Depends(get_auth)):
    """Список golden-кейсов организации (опционально ?agent_code=)."""
    auth.require("ai.run")
    q = select(GoldenCase).where(GoldenCase.organization_id == auth.organization_id)
    if agent_code:
        q = q.where(GoldenCase.agent_code == agent_code)
    rows = (await session.execute(q.order_by(GoldenCase.created_at.desc()))).scalars().all()
    return ok([_serialize_case(c) for c in rows])


@router.post("/ai/evaluation/cases")
async def create_case(body: GoldenCaseIn,
                      session: AsyncSession = Depends(get_session),
                      auth: AuthContext = Depends(get_auth)):
    """Создать golden-кейс. agent_code — известный агент; entity_id в input_context обязателен
    (раннеры читают task.entity_id); expected — непустой список проверок."""
    auth.require("ai.run")
    if body.agent_code not in AGENTS:
        raise ValidationFailed(f"Неизвестный агент: {body.agent_code}")
    if not body.expected or not all(isinstance(c, dict) and c.get("path") and c.get("op") for c in body.expected):
        raise ValidationFailed('expected — список проверок вида {"path": "...", "op": "nonempty|eq|len_gte|...", "value": ...}')
    if not (body.input_context or {}).get("entity_id"):
        raise ValidationFailed("input_context.entity_id обязателен — реальный id сущности организации")
    task_type = body.task_type or (AGENTS[body.agent_code].task_types or ["EVALUATION"])[0]
    case = GoldenCase(organization_id=auth.organization_id, agent_code=body.agent_code,
                      task_type=task_type, input_context=body.input_context,
                      expected=body.expected, notes=body.notes)
    session.add(case)
    await session.flush()
    await audit_service.audit(session, entity_type="golden_case", entity_id=case.id,
                              action="CREATE", new_value=_serialize_case(case),
                              organization_id=auth.organization_id)
    await session.commit()
    return ok(_serialize_case(case))


@router.delete("/ai/evaluation/cases/{case_id}")
async def delete_case(case_id: str,
                      session: AsyncSession = Depends(get_session),
                      auth: AuthContext = Depends(get_auth)):
    """Удалить golden-кейс (тестовые данные — физическое удаление в пределах org)."""
    auth.require("ai.run")
    case = (await session.execute(select(GoldenCase).where(
        GoldenCase.id == case_id, GoldenCase.organization_id == auth.organization_id))).scalars().first()
    if not case:
        raise NotFound("Golden-кейс не найден")
    await audit_service.audit(session, entity_type="golden_case", entity_id=case.id,
                              action="DELETE", old_value=_serialize_case(case),
                              organization_id=auth.organization_id)
    await session.delete(case)
    await session.commit()
    return ok({"status": "DELETED"})


# ===========================================================================
# Golden Dataset: версионированные датасеты (ТЗ 11.48; R-03-049, R-11-044)
# ===========================================================================

@router.post("/ai/evaluation/datasets")
async def create_dataset(body: DatasetCreateIn,
                         session: AsyncSession = Depends(get_session),
                         auth: AuthContext = Depends(get_auth)):
    """Создать ВЕРСИЮ golden dataset из явных кейсов (контентные эталоны).

    Каждый кейс: agent_code (известный агент) + input_context.entity_id (сущность
    организации) + expected (непустой список проверок). Версия = тег
    input_context.dataset = {name, version}; манифест (агенты/категории/
    content_hash) — ответ и аудит."""
    auth.require("ai.run")
    if not body.cases:
        raise ValidationFailed("Версия датасета без кейсов запрещена — эталон не может быть пустым "
                               "(используйте POST /ai/evaluation/datasets/seed для сидирования)")
    for c in body.cases:
        if c.agent_code not in AGENTS:
            raise ValidationFailed(f"Неизвестный агент: {c.agent_code}")
        if c.agent_code not in AGENT_RUNNERS:
            raise ValidationFailed(f"Для агента {c.agent_code} не зарегистрирован обработчик")
        if not c.expected or not all(isinstance(x, dict) and x.get("path") and x.get("op") for x in c.expected):
            raise ValidationFailed("каждый кейс датасета требует непустой expected-список проверок")
        if not (c.input_context or {}).get("entity_id"):
            raise ValidationFailed("каждый кейс датасета требует input_context.entity_id")
    cases = [{"category": c.category, "agent_code": c.agent_code, "task_type": c.task_type,
              "entity_id": c.input_context.get("entity_id"),
              "input_context": c.input_context, "expected": c.expected, "notes": c.notes}
             for c in body.cases]
    manifest = await _create_dataset(session, auth.organization_id, auth.user_id,
                                     body.name.strip(), body.version.strip(),
                                     body.description, cases)
    await session.commit()
    return ok(manifest)


@router.post("/ai/evaluation/datasets/seed")
async def seed_dataset(body: DatasetSeedIn,
                       session: AsyncSession = Depends(get_session),
                       auth: AuthContext = Depends(get_auth)):
    """Сид детерминированных эталонов по категориям (ТЗ 11.48): шаблоны
    app/ai/evaluation_datasets.py привязываются к entity_id организации.
    Сущности проверяются на принадлежность org (эталон на чужих данных невозможен)."""
    auth.require("ai.run")
    await _validated_seed_entities(session, auth.organization_id, body.entities)
    cases, skipped = expand_seed(body.entities, body.categories)
    if not cases:
        raise ValidationFailed("Нечего сидировать: нет entity_id ни для одной категории "
                               f"(категории ТЗ 11.48: RFQ/Specification/Contract/Delivery/Equipment/Quote)")
    manifest = await _create_dataset(session, auth.organization_id, auth.user_id,
                                     body.name.strip(), body.version.strip(),
                                     body.description, cases)
    await session.commit()
    return ok({**manifest, "skipped": skipped})


@router.get("/ai/evaluation/datasets")
async def list_datasets(name: str | None = None,
                        session: AsyncSession = Depends(get_session),
                        auth: AuthContext = Depends(get_auth)):
    """Список версий golden dataset организации: манифесты из фактических кейсов."""
    auth.require("ai.run")
    stmt = select(GoldenCase).where(GoldenCase.organization_id == auth.organization_id)
    rows = (await session.execute(stmt.order_by(GoldenCase.created_at))).scalars().all()
    grouped: dict[tuple[str, str], list[GoldenCase]] = {}
    for c in rows:
        tag = _case_dataset_tag(c)
        key = (str(tag.get("name") or "-"), str(tag.get("version") or "-"))
        grouped.setdefault(key, []).append(c)
    out = []
    for (n, v), cases in sorted(grouped.items()):
        if name and n != name:
            continue
        out.append(_dataset_manifest(n, v, None, cases))
    unversioned = sum(1 for c in rows if not _case_dataset_tag(c))
    return ok({"datasets": out, "unversioned_cases": unversioned})


@router.get("/ai/evaluation/datasets/{name}/{version}")
async def dataset_detail(name: str, version: str,
                         session: AsyncSession = Depends(get_session),
                         auth: AuthContext = Depends(get_auth)):
    """Детали версии датасета: манифест + кейсы (expected/привязки entity_id)."""
    auth.require("ai.run")
    rows = (await session.execute(select(GoldenCase).where(
        GoldenCase.organization_id == auth.organization_id))).scalars().all()
    cases = [c for c in rows if _case_dataset_tag(c).get("name") == name
             and _case_dataset_tag(c).get("version") == version]
    if not cases:
        raise NotFound(f"Golden dataset {name}@{version} не найден")
    return ok({**_dataset_manifest(name, version, None, cases),
               "cases": [_serialize_case(c) for c in cases]})


@router.delete("/ai/evaluation/datasets/{name}/{version}")
async def delete_dataset(name: str, version: str,
                         session: AsyncSession = Depends(get_session),
                         auth: AuthContext = Depends(get_auth)):
    """Удалить версию датасета (её кейсы) — тестовые данные организации."""
    auth.require("ai.run")
    rows = (await session.execute(select(GoldenCase).where(
        GoldenCase.organization_id == auth.organization_id))).scalars().all()
    cases = [c for c in rows if _case_dataset_tag(c).get("name") == name
             and _case_dataset_tag(c).get("version") == version]
    if not cases:
        raise NotFound(f"Golden dataset {name}@{version} не найден")
    manifest = _dataset_manifest(name, version, None, cases)
    await audit_service.audit(session, entity_type="golden_dataset",
                              entity_id=f"{name}@{version}", action="DELETE",
                              old_value=manifest, organization_id=auth.organization_id)
    for c in cases:
        await session.delete(c)
    await session.commit()
    return ok({"status": "DELETED", "cases_deleted": len(cases)})


# ===========================================================================
# Прогон (ТЗ 7.45 golden → run → compare; 11.47 метрики; 11.48 регрессия при
# изменении prompt/model/retrieval/agent; 11.49 gate)
# ===========================================================================

@router.post("/ai/evaluation/run")
async def evaluation_run(body: EvaluationRunIn,
                         session: AsyncSession = Depends(get_session),
                         auth: AuthContext = Depends(get_auth)):
    """Прогон golden-кейсов агента: runner напрямую через Orchestrator, сравнение с expected.

    Результат: {score: {passed, total}, metrics: {...}, gate: {...}, per_case: [...]}
    (ТЗ 7.45: run → compare; деградация до FAIL при ошибке агента не маскируется.
    W15 Block C: полный metrics-набор 11.47 (accuracy/precision/recall/FPR/FNR/
    калибровка/schema validity/human acceptance/completion) + cost/latency
    (14.80-14.81) + binding (prompt/model/agent hash/dataset) — всё персистится
    в run.details для compare и release-gate.)
    """
    auth.require("ai.run")
    if body.trigger not in ("MANUAL", "REGRESSION", "PRE_DEPLOY"):
        raise ValidationFailed("trigger — MANUAL | REGRESSION | PRE_DEPLOY")
    if body.agent_code not in AGENTS:
        raise ValidationFailed(f"Неизвестный агент: {body.agent_code}")
    if body.agent_code not in AGENT_RUNNERS:
        raise ValidationFailed(f"Для агента {body.agent_code} не зарегистрирован обработчик")
    from app.ai.schema_validation import validate_against_schema
    from app.models.tenancy import Organization

    org_row = (await session.execute(select(Organization.settings).where(
        Organization.id == auth.organization_id))).scalar_one_or_none()
    settings_map = dict(org_row or {})
    spec = AGENTS[body.agent_code]
    cases = (await session.execute(select(GoldenCase).where(
        GoldenCase.organization_id == auth.organization_id,
        GoldenCase.agent_code == body.agent_code).order_by(GoldenCase.created_at))).scalars().all()
    if body.dataset:
        cases = [c for c in cases
                 if _case_dataset_tag(c).get("name") == body.dataset.name
                 and _case_dataset_tag(c).get("version") == body.dataset.version]
        if not cases:
            raise ValidationFailed(
                f"Для агента {body.agent_code} нет кейсов в датасете "
                f"{body.dataset.name}@{body.dataset.version}")

    per_case: list[dict] = []
    passed_cases = 0
    task_ids: list[str] = []
    for case in cases:
        entity_id = (case.input_context or {}).get("entity_id")
        entry: dict = {"case_id": case.id, "task_id": None, "entity_id": entity_id,
                       "category": _case_dataset_tag(case).get("category"),
                       "status": "FAILED", "passed": False, "checks": [], "error": None,
                       "schema_valid": False, "duration_ms": None}
        t0 = time.perf_counter()
        try:
            if not entity_id:
                raise ValidationFailed("В input_context кейса нет entity_id")
            task = await run_agent(
                session, organization_id=auth.organization_id, agent_code=body.agent_code,
                task_type=case.task_type, entity_type=_ENTITY_TYPES.get(body.agent_code),
                entity_id=str(entity_id), requested_by=auth.user_id,
                context=dict(case.input_context or {}))
            entry["task_id"] = task.id
            if task.id:
                task_ids.append(task.id)
            output = task.output or {}
            checks = [_check(output, chk) for chk in (case.expected or [])]
            entry["status"] = task.status  # COMPLETED | FAILED (ошибка агента — не маскируем)
            entry["checks"] = checks
            entry["error"] = task.error
            entry["schema_valid"] = bool(isinstance(output, dict)
                                          and not validate_against_schema(output, spec.output_schema))
            if task.status == "COMPLETED" and checks and all(c["passed"] for c in checks):
                entry["passed"] = True
        except Exception as exc:  # noqa: BLE001 — кейс с битым входом не рушит весь прогон
            entry["error"] = str(exc)
        entry["duration_ms"] = round((time.perf_counter() - t0) * 1000, 1)  # 14.81 per-task latency
        passed_cases += 1 if entry["passed"] else 0
        per_case.append(entry)

    # --- Метрики (ТЗ 11.47) + human-агрегаты (14.23) + cost (14.80) ---
    metrics = compute_run_metrics(per_case)
    metrics["cost"] = await _cost_aggregate(session, task_ids)
    human, calibration = await _human_and_calibration(session, auth.organization_id, body.agent_code)
    metrics["human"] = human
    metrics["human_acceptance_rate"] = human["acceptance_rate"]  # прямая метрика ТЗ 11.47
    metrics["correction_rate"] = human["correction_rate"]
    metrics["hallucination_flags"] = human["hallucination_flags"]
    metrics["calibration"] = calibration

    # --- Привязка prompt/model/agent-версии (сравнимость прогонов, ТЗ 11.48) ---
    run_rows = (await session.execute(select(AiRun.provider, AiRun.model,
                                             AiRun.prompt_name, AiRun.prompt_version).where(
        AiRun.ai_task_id.in_(task_ids)))).all() if task_ids else []
    binding = {
        "agent_code": body.agent_code,
        "agent_bundle_hash": _agent_bundle_hash(body.agent_code),
        "dataset": dict(body.dataset) if body.dataset else None,
        "providers": sorted({r.provider for r in run_rows}),
        "models": sorted({r.model for r in run_rows}),
        "prompt_versions": sorted({f"{r.prompt_name}@{r.prompt_version}" if r.prompt_version is not None
                                   else str(r.prompt_name) for r in run_rows if r.prompt_name}),
    }

    # MASTER SPEC W6 (ТЗ 48-50 ч.2): прогон персистится — регрессионная
    # защита сравнивает историю прогонов между собой (GET /ai/evaluation/runs,
    # POST /ai/evaluation/compare).
    score_percent = round(passed_cases / len(per_case) * 100, 2) if per_case else 0.0
    thresholds = resolve_thresholds(body.gate.model_dump(exclude_none=True) if body.gate else {},
                                    settings_map)
    gate = evaluate_gate(metrics, score_percent, per_case, thresholds)
    run_row = AiEvaluationRun(
        organization_id=auth.organization_id, agent_code=body.agent_code,
        cases_total=len(per_case), cases_passed=passed_cases,
        score_percent=score_percent,
        details={"per_case": per_case, "metrics": metrics, "gate": gate, "binding": binding},
        created_by=auth.user_id, trigger=body.trigger)
    session.add(run_row)
    await session.flush()  # id до аудита (audit_logs.entity_id NOT NULL)
    await audit_service.audit(session, entity_type="ai_evaluation_run",
                              entity_id=run_row.id, action="CREATE",
                              new_value={"agent": body.agent_code, "score": score_percent,
                                         "gate": gate["verdict"], "blocked": gate["blocked"],
                                         "trigger": body.trigger,
                                         "binding": binding},
                              organization_id=auth.organization_id)
    await session.commit()

    return ok({
        "agent_code": body.agent_code,
        "run_id": run_row.id,
        "trigger": body.trigger,
        "cases_total": len(per_case),
        "score": {"passed": passed_cases, "total": len(per_case),
                  "percent": score_percent},
        "metrics": metrics,
        "gate": gate,
        "binding": binding,
        "per_case": per_case,
    })


@router.get("/ai/evaluation/runs")
async def evaluation_runs(agent_code: str | None = None, limit: int = 20,
                          session: AsyncSession = Depends(get_session),
                          auth: AuthContext = Depends(get_auth)):
    """История прогонов golden dataset (MASTER SPEC W6): тренд и регрессии."""
    auth.require("ai.run")
    stmt = select(AiEvaluationRun).where(
        AiEvaluationRun.organization_id == auth.organization_id)
    if agent_code:
        stmt = stmt.where(AiEvaluationRun.agent_code == agent_code)
    rows = (await session.execute(stmt.order_by(AiEvaluationRun.created_at.desc())
                                  .limit(min(limit, 100)))).scalars().all()
    return ok([{
        "id": r.id, "agent_code": r.agent_code,
        "cases_total": r.cases_total, "cases_passed": r.cases_passed,
        "score_percent": r.score_percent, "trigger": r.trigger,
        "created_at": str(r.created_at or ""),
        "created_by": r.created_by,
    } for r in rows])


@router.get("/ai/evaluation/runs/{run_id}")
async def evaluation_run_detail(run_id: str,
                                session: AsyncSession = Depends(get_session),
                                auth: AuthContext = Depends(get_auth)):
    """Детали прогона: метрики/гейт/binding/per_case — источник для compare и аудита."""
    auth.require("ai.run")
    r = (await session.execute(select(AiEvaluationRun).where(
        AiEvaluationRun.id == run_id,
        AiEvaluationRun.organization_id == auth.organization_id))).scalars().first()
    if not r:
        raise NotFound("Прогон не найден")
    return ok({"id": r.id, "agent_code": r.agent_code, "cases_total": r.cases_total,
               "cases_passed": r.cases_passed, "score_percent": r.score_percent,
               "trigger": r.trigger, "created_at": str(r.created_at or ""),
               "created_by": r.created_by, "details": r.details or {}})


# ===========================================================================
# Compare (ТЗ 7.45: Run old → Run new → Compare; 14.79-14.81) + Release Gate
# ===========================================================================

def _run_for_compare(r: AiEvaluationRun) -> dict:
    details = r.details or {}
    per_case = details.get("per_case") or []
    return {"id": r.id, "agent_code": r.agent_code, "score_percent": r.score_percent,
            "trigger": r.trigger, "created_at": str(r.created_at or ""),
            "critical_errors": sum(1 for c in per_case if c.get("status") == "FAILED"),
            "metrics": details.get("metrics") or {},
            "details": details}


@router.post("/ai/evaluation/compare")
async def evaluation_compare(body: CompareIn,
                             session: AsyncSession = Depends(get_session),
                             auth: AuthContext = Depends(get_auth)):
    """Сравнение двух прогонов golden dataset (ТЗ 7.45): verdict PASS/FAIL с причинами.

    Деградация качества сверх допусков (accuracy/precision/recall/FPR/score/
    критические ошибки) → FAIL — блокер выпуска (ТЗ 11.49, 14.79). Рост
    cost/latency сверх порога — предупреждение в regressions (НЕ блокер,
    14.80-14.81). Прогоны — только своей организации, один агент."""
    auth.require("ai.run")
    if body.run_a == body.run_b:
        raise ValidationFailed("run_a и run_b должны быть разными прогонами")
    rows = (await session.execute(select(AiEvaluationRun).where(
        AiEvaluationRun.id.in_([body.run_a, body.run_b]),
        AiEvaluationRun.organization_id == auth.organization_id))).scalars().all()
    found = {r.id: r for r in rows}
    for rid in (body.run_a, body.run_b):
        if rid not in found:
            raise NotFound(f"Прогон {rid} не найден")
    ra, rb = found[body.run_a], found[body.run_b]
    if ra.agent_code != rb.agent_code:
        raise ValidationFailed(
            f"Сравнение прогонов разных агентов запрещено: {ra.agent_code} vs {rb.agent_code}")
    from app.ai.evaluation_metrics import compare_runs

    result = compare_runs(_run_for_compare(ra), _run_for_compare(rb), body.thresholds)
    # Старый прогон — база (run_a), новый — кандидат (run_b): порядок сравнения значим.
    if ra.created_at and rb.created_at and rb.created_at < ra.created_at:
        result["note"] = "run_b старше run_a — проверьте порядок (run_a = база, run_b = кандидат)"
    return ok(result)


@router.get("/ai/evaluation/gate-status")
async def gate_status(agent_code: str | None = None,
                      session: AsyncSession = Depends(get_session),
                      auth: AuthContext = Depends(get_auth)):
    """Состояние Regression Gate (ТЗ 11.49): последний прогон по каждому агенту,
    пороги организации и вердикт — блокировать ли выпуск новой версии AI.

    W15 Block C: учитывается blocking_policy прогона (recommendative-режим →
    blocked=False при FAIL); ответ содержит binding последнего прогона
    (prompt/model/agent hash/dataset) — источник для release-gate скрипта."""
    auth.require("ai.run")
    from app.models.tenancy import Organization

    org_row = (await session.execute(select(Organization.settings).where(
        Organization.id == auth.organization_id))).scalar_one_or_none()
    settings_map = dict(org_row or {})
    stmt = select(AiEvaluationRun).where(AiEvaluationRun.organization_id == auth.organization_id)
    if agent_code:
        stmt = stmt.where(AiEvaluationRun.agent_code == agent_code)
    rows = (await session.execute(stmt.order_by(AiEvaluationRun.created_at.desc()).limit(100))).scalars().all()
    latest: dict[str, AiEvaluationRun] = {}
    for r in rows:
        latest.setdefault(r.agent_code, r)
    thresholds = resolve_thresholds({}, settings_map)
    min_score = float(thresholds["min_score_percent"])
    agents_out = []
    for code, r in sorted(latest.items()):
        gate = (r.details or {}).get("gate") or {}
        blocking = bool(gate.get("blocking_policy", True))
        verdict = gate.get("verdict") or "NOT_EVALUATED"
        # recommendative-режим (blocking_policy=false) — качество фиксируется,
        # выпуск не блокируется ни по verdict, ни по org-порогу score
        agents_out.append({
            "agent_code": code, "run_id": r.id, "score_percent": r.score_percent,
            "cases_total": r.cases_total, "cases_passed": r.cases_passed,
            "gate": gate or {"verdict": "NOT_EVALUATED"},
            "blocking_policy": blocking,
            "blocked": blocking and ((verdict == "FAIL") or (r.score_percent < min_score)),
            "binding": (r.details or {}).get("binding"),
            "last_run": str(r.created_at or ""),
        })
    return ok({"org_thresholds": {
                   "min_score_percent": min_score,
                   "min_schema_validity_percent": thresholds["min_schema_validity_percent"],
                   "max_critical_errors": thresholds["max_critical_errors"],
                   "max_fp_rate": thresholds["max_fp_rate"],
                   "min_accuracy": thresholds["min_accuracy"],
                   "min_recall": thresholds["min_recall"],
                   "blocking_policy": thresholds["blocking_policy"]},
               "agents": agents_out})
