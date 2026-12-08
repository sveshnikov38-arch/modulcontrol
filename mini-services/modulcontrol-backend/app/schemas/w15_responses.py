"""Response-схемы success-конвертов НОВЫХ W15 эндпоинтов (R-05-063, ТЗ 5.63).

Для каждого endpoint должны существовать request/response/error schema (ТЗ 5.63);
OpenAPI — основной контракт, дополнительно проверяемый
scripts/w15_contract_check.py (наличие пути/методов/401). Схемы ниже описывают
data-часть success-конверта {data, meta}; request-схемы живут в самих
эндпоинтах (pydantic Body-модели), error-конверт канонический — app/core/errors.py.

Правила схем W15-G:
  * описываются ЗАФИКСИРОВАННЫЕ поля (ключи, которые клиент может читать);
  * `extra="allow"` — сервер может добавлять поля без breaking change;
  * значения по умолчанию не «выдумываются»: Optional там, где контракт честно
    допускает None (например при отсутствии данных).
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class _W15Schema(BaseModel):
    """База: неизвестные поля разрешены (эволюция контракта без breaking change)."""

    model_config = ConfigDict(extra="allow")


# --- Billing: invoices (W15-D, R-03-072) ------------------------------------
class Invoice(_W15Schema):
    id: str
    number: str
    client_id: str | None = None
    plan: str | None = None
    subscription_id: str | None = None
    period_start: datetime | None = None
    period_end: datetime | None = None
    amount: float | None = None
    currency: str = "RUB"
    status: str = Field(description="DRAFT | ISSUED | PAID | VOID")
    issued_at: datetime | None = None
    paid_at: datetime | None = None
    due_date: datetime | None = None
    void_reason: str | None = None
    meta: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime | None = None
    updated_at: datetime | None = None
    created_by: str | None = None
    updated_by: str | None = None


# --- Saved views (W15-D, R-06-049) -------------------------------------------
class SavedView(_W15Schema):
    id: str
    resource: str
    name: str
    filters: dict[str, Any] = Field(default_factory=dict)
    sort: dict[str, Any] | None = None
    is_default: bool = False
    visibility: str = Field(default="MY", description="MY | TEAM | COMPANY")
    user_id: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None


# --- Health findings (W15-D, R-09-033) ---------------------------------------
class HealthFinding(_W15Schema):
    category: str | None = None
    severity: str | None = Field(default=None,
                                 description="HEALTHY | WARNING | CRITICAL | UNKNOWN")
    reason: str | None = None
    evidence: dict[str, Any] | None = None


class HealthFindingsPage(_W15Schema):
    """data-часть GET /projects/{project_id}/health-findings."""
    findings: list[HealthFinding] = Field(default_factory=list)
    total: int = 0


# --- Retention (W15-D, R-03-061 + R-13-067) ----------------------------------
class RetentionPolicy(_W15Schema):
    """data-часть GET/PUT /admin/retention-policy и POST /admin/retention/apply."""
    policy: dict[str, Any] = Field(default_factory=dict,
                                   description="домены documents/logs/emails/notifications/audit")
    domains: dict[str, Any] | None = Field(
        default=None, description="target/mode доменов (GET) или результат apply (POST)")
    settings_key: str | None = None
    total_candidates: int | None = None
    total_deleted: int | None = None


# --- Integrations: DLQ + transports (W15-E, R-08-036/R-12-004) ---------------
class DlqCounters(_W15Schema):
    webhook_dead: int = 0
    webhook_retrying: int = 0
    webhook_failed: int = 0
    messaging_failed: int = 0
    total: int = 0


class DlqSnapshot(_W15Schema):
    """data-часть GET /integrations/dlq."""
    counters: DlqCounters = Field(default_factory=DlqCounters)
    webhook: list[dict[str, Any]] = Field(default_factory=list)
    messaging: list[dict[str, Any]] = Field(default_factory=list)


class TransportsMatrix(_W15Schema):
    """data-часть GET /integrations/transports."""
    transports: list[dict[str, Any]] = Field(default_factory=list)
    formats: dict[str, Any] = Field(default_factory=dict)


# --- Workflows versioning (W15-A2, R-10-088) ---------------------------------
class WorkflowVersion(_W15Schema):
    """Элемент data-списка GET /workflows/versions."""
    id: str
    entity_type: str
    name: str
    version_number: int
    status: str | None = None
    is_active_version: bool = False
    was_previous_version: bool = False
    policy: dict[str, Any] | None = None


class WorkflowsActivateResult(_W15Schema):
    """data-часть POST /workflows/activate (mode=NEW_ONLY)."""
    entity_type: str
    active_workflow_id: str | None = None
    previous_workflow_id: str | None = None
    mode: str = "NEW_ONLY"
    policy: dict[str, Any] | None = None


# --- Client risk (W15-A2, R-10-073) -------------------------------------------
class ClientRisk(_W15Schema):
    """data-часть GET /clients/{client_id}/risk."""
    verdict: str = Field(description="low | medium | high")
    data_state: str = Field(default="OK", description="OK | INSUFFICIENT_DATA")
    metrics: dict[str, Any] = Field(default_factory=dict)
    levels: dict[str, Any] | None = None
    thresholds: dict[str, Any] | None = None
    methodology: dict[str, Any] | None = None


# --- AI evaluation (W15-C, R-11-043/044/045, R-03-048/049/050) ---------------
class AiEvaluationDatasetManifest(_W15Schema):
    """data-часть GET /ai/evaluation/datasets (список манифестов)."""
    datasets: list[dict[str, Any]] = Field(default_factory=list)
    unversioned_cases: int = 0


class AiEvaluationRunManifest(_W15Schema):
    """data-часть GET /ai/evaluation/runs/{run_id} (манифест прогона)."""
    id: str
    agent_code: str
    cases_total: int = 0
    cases_passed: int = 0
    score_percent: float | None = None
    trigger: str | None = None
    created_at: str | None = None
    created_by: str | None = None
    details: dict[str, Any] = Field(
        default_factory=dict,
        description="metrics / gate / binding (prompt/model/agent_hash/dataset) / per_case")


class AiEvaluationRunsPage(_W15Schema):
    """data-часть GET /ai/evaluation/runs (список кратких записей)."""
    runs: list[dict[str, Any]] = Field(default_factory=list)


class AiEvaluationCompareResult(_W15Schema):
    """data-часть POST /ai/evaluation/compare."""
    verdict: str | None = None
    baseline: dict[str, Any] | None = None
    candidate: dict[str, Any] | None = None
    deltas: dict[str, Any] | None = None
    note: str | None = None


class AiEvaluationGateStatus(_W15Schema):
    """data-часть GET /ai/evaluation/gate-status."""
    org_thresholds: dict[str, Any] = Field(default_factory=dict)
    agents: list[dict[str, Any]] = Field(default_factory=list)


class AiHumanReview(_W15Schema):
    """data-часть GET /ai/human-review (W15-C, R-14-019)."""
    acceptance: dict[str, Any] | None = None
    correction: dict[str, Any] | None = None
    hallucination: dict[str, Any] | None = None
    insufficient: dict[str, Any] | None = None


# --- 202 Accepted (ТЗ 5.5; R-05-005) -----------------------------------------
class JobAccepted(_W15Schema):
    """data-часть 202-ответов долгих операций (rfqs/analyze, run-audit,
    bulk-action, W15-G: /imports/{id}/confirm dry_run=false)."""
    job_id: str
    status: str = "QUEUED"
