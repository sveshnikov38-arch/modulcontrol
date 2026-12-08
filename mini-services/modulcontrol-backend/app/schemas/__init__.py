"""Pydantic-схемы API (ТЗ 5.63: request schema / response schema / error schema).

W15-G: каталог схем открыт; сейчас содержит success-конверты (data-часть)
НОВЫХ W15 эндпоинтов (app/schemas/w15_responses.py). Схемы — документируемый
контракт ответа: поля перечислены, неизвестные поля допускаются (extra=allow),
строгая валидация ответов на рантайме не включается (не ломает существующих
клиентов), сверка живого контракта — scripts/w15_contract_check.py по OpenAPI.
"""
from app.schemas.w15_responses import (
    AiEvaluationCompareResult,
    AiEvaluationDatasetManifest,
    AiEvaluationGateStatus,
    AiEvaluationRunManifest,
    AiEvaluationRunsPage,
    AiHumanReview,
    ClientRisk,
    DlqSnapshot,
    HealthFindingsPage,
    Invoice,
    JobAccepted,
    RetentionPolicy,
    SavedView,
    TransportsMatrix,
    WorkflowVersion,
    WorkflowsActivateResult,
)

__all__ = [
    "Invoice", "SavedView", "HealthFindingsPage", "RetentionPolicy",
    "DlqSnapshot", "TransportsMatrix", "WorkflowVersion",
    "WorkflowsActivateResult", "ClientRisk", "AiEvaluationDatasetManifest",
    "AiEvaluationRunManifest", "AiEvaluationRunsPage",
    "AiEvaluationCompareResult", "AiEvaluationGateStatus", "AiHumanReview",
    "JobAccepted",
]
