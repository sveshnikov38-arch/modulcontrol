"""AI-модель данных: агенты, промпты, задачи, прогоны, tool calls, findings, feedback (ТЗ 4.45-4.48, 9.73-9.78)."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import ForeignKey, Integer, Numeric, String, Text, UniqueConstraint, Float
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, OrgMixin, Timestamps, UUIDPk, utcnow
from app.models.types import Confidence, JsonType


class AiAgent(UUIDPk, Timestamps, Base):
    """Реестр агентов (ТЗ 7.7, 11.5): purpose, tools, permissions, model policy."""
    __tablename__ = "ai_agents"
    organization_id: Mapped[str | None] = mapped_column(index=True)
    code: Mapped[str] = mapped_column(String(64), unique=True)  # RFQ_ANALYZER, PROJECT_AUDITOR, ...
    name: Mapped[str] = mapped_column(String(128))
    description: Mapped[str] = mapped_column(Text, default="")
    agent_type: Mapped[str] = mapped_column(String(32), default="ANALYST")
    status: Mapped[str] = mapped_column(String(16), default="ACTIVE")
    configuration: Mapped[dict] = mapped_column(JsonType, default=dict)  # {tools, permissions, model_policy, context_budget}
    autonomy_level: Mapped[int] = mapped_column(Integer, default=1)  # 0..4 (ТЗ 7.76)


class AiPrompt(UUIDPk, Base):
    """Prompt Registry: нельзя заменять — только версии (ТЗ 7.43-7.44, 11.24-11.25, 4.45)."""
    __tablename__ = "ai_prompts"
    name: Mapped[str] = mapped_column(String(128), unique=True)  # rfq_extraction, equipment_matching...
    description: Mapped[str] = mapped_column(String(255), default="")
    status: Mapped[str] = mapped_column(String(16), default="ACTIVE")


class AiPromptVersion(UUIDPk, Base):
    __tablename__ = "ai_prompt_versions"
    __table_args__ = (UniqueConstraint("prompt_id", "version_number", name="uq_prompt_version"),)
    prompt_id: Mapped[str] = mapped_column(ForeignKey("ai_prompts.id", ondelete="CASCADE"), index=True)
    version_number: Mapped[int] = mapped_column(Integer)
    system_prompt: Mapped[str] = mapped_column(Text)
    user_prompt_template: Mapped[str | None] = mapped_column(Text)
    output_schema: Mapped[dict | None] = mapped_column(JsonType)
    model_policy: Mapped[str] = mapped_column(String(16), default="BALANCED")
    status: Mapped[str] = mapped_column(String(16), default="ACTIVE")  # DRAFT|TESTING|ACTIVE|ARCHIVED
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class AiTask(UUIDPk, OrgMixin, Base):
    """AI Task — каждая AI-операция как задача (ТЗ 7.41, 11.3)."""
    __tablename__ = "ai_tasks"
    project_id: Mapped[str | None] = mapped_column(String(64), index=True)
    agent_id: Mapped[str | None] = mapped_column(ForeignKey("ai_agents.id", ondelete="SET NULL"))
    agent_code: Mapped[str] = mapped_column(String(64), index=True)
    task_type: Mapped[str] = mapped_column(String(64), index=True)  # DOCUMENT_CLASSIFICATION, EQUIPMENT_MATCHING, ...
    entity_type: Mapped[str | None] = mapped_column(String(32))
    entity_id: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), default="QUEUED", index=True)  # QUEUED|RUNNING|VALIDATING|WAITING_APPROVAL|COMPLETED|FAILED|CANCELLED (14.53)
    priority: Mapped[int] = mapped_column(Integer, default=50)
    requested_by: Mapped[str | None] = mapped_column(String(64))
    input_context: Mapped[dict | None] = mapped_column(JsonType)  # фиксируется (11.62)
    output: Mapped[dict | None] = mapped_column(JsonType)
    error: Mapped[str | None] = mapped_column(Text)
    # W1-7/GAP-057: структурный класс отказа (MISSING_HANDLER|MISSING_RUNNER|
    # UNKNOWN_AGENT|INVALID_OUTPUT|PROVIDER_ERROR|TIMEOUT|INTERNAL_ERROR) —
    # машиночитаемая причина для телеметрии/аналитики (не свободный текст)
    failure_type: Mapped[str | None] = mapped_column(String(32))
    degradation_mode: Mapped[str | None] = mapped_column(String(16))  # FULL_AI|LIMITED_AI|RULES_ONLY|MANUAL (11.59)
    started_at: Mapped[datetime | None] = mapped_column(default=None)
    completed_at: Mapped[datetime | None] = mapped_column(default=None)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class AiRun(UUIDPk, OrgMixin, Base):
    """Каждый вызов модели: model/provider/prompt_version/tokens/cost/latency (ТЗ 7.42, 11.42, 4.46)."""
    __tablename__ = "ai_runs"
    ai_task_id: Mapped[str | None] = mapped_column(ForeignKey("ai_tasks.id", ondelete="SET NULL"), index=True)
    agent_code: Mapped[str | None] = mapped_column(String(64), index=True)
    entity_type: Mapped[str | None] = mapped_column(String(32))
    entity_id: Mapped[str | None] = mapped_column(String(64))
    provider: Mapped[str] = mapped_column(String(32))  # mock | openai | gemini
    model: Mapped[str] = mapped_column(String(128))
    prompt_name: Mapped[str | None] = mapped_column(String(128))
    prompt_version: Mapped[int | None] = mapped_column(Integer)
    model_policy: Mapped[str | None] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16), default="COMPLETED")  # COMPLETED|FAILED|RETRYING
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    cost: Mapped[float | None] = mapped_column(Numeric(12, 6))
    input_hash: Mapped[str | None] = mapped_column(String(64))
    output_hash: Mapped[str | None] = mapped_column(String(64))
    failure_type: Mapped[str | None] = mapped_column(String(32))  # MODEL_TIMEOUT|INVALID_OUTPUT|SCHEMA_ERROR|... (14.93)
    started_at: Mapped[datetime] = mapped_column(default=utcnow)
    completed_at: Mapped[datetime | None] = mapped_column(default=None)
    error: Mapped[str | None] = mapped_column(Text)


class AiToolCall(UUIDPk, Base):
    """Журнал tool calls: полное восстановление решений AI (ТЗ 4.47, 11.33)."""
    __tablename__ = "ai_tool_calls"
    ai_run_id: Mapped[str | None] = mapped_column(ForeignKey("ai_runs.id", ondelete="CASCADE"), index=True)
    ai_task_id: Mapped[str | None] = mapped_column(String(64))
    tool_name: Mapped[str] = mapped_column(String(64))
    arguments: Mapped[dict] = mapped_column(JsonType, default=dict)
    result: Mapped[dict | None] = mapped_column(JsonType)
    status: Mapped[str] = mapped_column(String(16), default="COMPLETED")
    risk_level: Mapped[str | None] = mapped_column(String(16))  # READ|LOW_WRITE|HIGH_WRITE|EXTERNAL_ACTION (7.55)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    completed_at: Mapped[datetime | None] = mapped_column(default=None)


class AiFinding(UUIDPk, OrgMixin, Timestamps, Base):
    """AI-вывод с lifecycle и evidence (ТЗ 4.29, 7.50, 9.75)."""
    __tablename__ = "ai_findings"
    entity_type: Mapped[str] = mapped_column(String(32), index=True)
    entity_id: Mapped[str] = mapped_column(String(64), index=True)
    project_id: Mapped[str | None] = mapped_column(String(64), index=True)
    ai_task_id: Mapped[str | None] = mapped_column(ForeignKey("ai_tasks.id", ondelete="SET NULL"))
    ai_run_id: Mapped[str | None] = mapped_column(String(64))
    agent_code: Mapped[str | None] = mapped_column(String(64))
    finding_type: Mapped[str] = mapped_column(String(48), index=True)  # SHORTAGE, UNAUTHORIZED_SUBSTITUTION, ...
    severity: Mapped[str] = mapped_column(String(16), default="MEDIUM")
    status: Mapped[str] = mapped_column(String(16), default="DETECTED", index=True)  # DETECTED|VALIDATED|REVIEW_REQUIRED|CONFIRMED|RESOLVED|REJECTED (7.50)
    title: Mapped[str] = mapped_column(String(255))
    description: Mapped[str | None] = mapped_column(Text)
    confidence: Mapped[float | None] = mapped_column(Confidence)
    confidence_level: Mapped[str | None] = mapped_column(String(16))  # HIGH|MEDIUM|LOW|UNKNOWN (7.47)
    evidence_count: Mapped[int] = mapped_column(Integer, default=0)
    evidence_level: Mapped[str | None] = mapped_column(String(16))  # DIRECT|DERIVED|INFERRED|HYPOTHESIS (7.49)
    payload: Mapped[dict | None] = mapped_column(JsonType)  # expected/actual/difference и т.п.
    issue_id: Mapped[str | None] = mapped_column(String(64))  # конвертация в Issue после подтверждения
    fingerprint: Mapped[str | None] = mapped_column(String(64), index=True)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class AiFindingEvidence(Base):
    __tablename__ = "ai_finding_evidence"
    finding_id: Mapped[str] = mapped_column(ForeignKey("ai_findings.id", ondelete="CASCADE"), primary_key=True)
    evidence_id: Mapped[str] = mapped_column(ForeignKey("evidence.id", ondelete="CASCADE"), primary_key=True)


class AiFeedback(UUIDPk, OrgMixin, Base):
    """Human feedback: CONFIRMED/REJECTED/CORRECTED (ТЗ 9.77, 11.22)."""
    __tablename__ = "ai_feedback"
    ai_finding_id: Mapped[str | None] = mapped_column(ForeignKey("ai_findings.id", ondelete="CASCADE"), index=True)
    ai_task_id: Mapped[str | None] = mapped_column(String(64))
    user_id: Mapped[str | None] = mapped_column(String(64))
    feedback_type: Mapped[str] = mapped_column(String(32))  # CONFIRMED|REJECTED|CORRECTED|PARTIALLY_CORRECT|NOT_RELEVANT
    original_value: Mapped[dict | None] = mapped_column(JsonType)
    correct_value: Mapped[dict | None] = mapped_column(JsonType)
    reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class KnowledgeEntry(UUIDPk, OrgMixin, Timestamps, Base):
    """База знаний с provenance (ТЗ 57 ч.2, 4.48, 9.79)."""
    __tablename__ = "knowledge_entries"
    type: Mapped[str] = mapped_column(String(32), index=True)  # RULE|TECHNICAL_KNOWLEDGE|SUPPLIER_KNOWLEDGE|CLIENT_KNOWLEDGE|PROJECT_KNOWLEDGE|COMPANY_POLICY|AI_LEARNING
    title: Mapped[str] = mapped_column(String(255))
    content: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(16), default="APPROVED")  # RAW|CANDIDATE|APPROVED|ARCHIVED (11.41)
    source_document_id: Mapped[str | None] = mapped_column(ForeignKey("documents.id", ondelete="SET NULL"))
    source_type: Mapped[str | None] = mapped_column(String(32))
    source_id: Mapped[str | None] = mapped_column(String(64))
    entity_type: Mapped[str | None] = mapped_column(String(32))  # привязка к проекту/клиенту/поставщику (Project/Supplier Memory, ТЗ 7.56)
    entity_id: Mapped[str | None] = mapped_column(String(64), index=True)
    confidence: Mapped[float | None] = mapped_column(Confidence)
    created_by: Mapped[str | None] = mapped_column(String(64))


class KnowledgeRevision(UUIDPk, OrgMixin, Timestamps, Base):
    """Версии записей знаний (MASTER SPEC W7; ТЗ 57 ч.1, 9.79).

    Управляется ТОЛЬКО сервером (app/api/v1/knowledge.py): каждая управляемая
    мутация (создание специализирования, правка, подтверждение, отклонение,
    отзыв) пишет ревизию со снимком состояния — история решений видна,
    append-only. Generic CRUD знаний (resources.py) не пишет ревизии
    (управляемые изменения идут через специализированный контур).
    """
    __tablename__ = "knowledge_revisions"
    entry_id: Mapped[str] = mapped_column(
        ForeignKey("knowledge_entries.id", ondelete="CASCADE"), index=True)
    version_number: Mapped[int] = mapped_column(Integer, default=1)
    action: Mapped[str] = mapped_column(String(24))  # CREATED|UPDATED|APPROVED|REJECTED|ARCHIVED
    title: Mapped[str] = mapped_column(String(255))
    content: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(16))
    reason: Mapped[str | None] = mapped_column(Text)
    changed_by: Mapped[str | None] = mapped_column(String(64))


class KnowledgeUsageLog(UUIDPk, OrgMixin, Timestamps, Base):
    """Аудит использования знаний (MASTER SPEC W7; ТЗ 57 ч.1, 11.33).

    Пишется при использовании записи: AI-агентом через инструмент
    search_knowledge (used_by_type=AGENT) и человеком при чтении карточки
    (used_by_type=USER, GET /knowledge/{id}). Даст отчёт «какие знания на что
    повлияли» (источник влияния — ссылка на сущность контекста).
    """
    __tablename__ = "knowledge_usage_log"
    entry_id: Mapped[str] = mapped_column(
        ForeignKey("knowledge_entries.id", ondelete="CASCADE"), index=True)
    used_by_type: Mapped[str] = mapped_column(String(16))  # USER|AGENT
    user_id: Mapped[str | None] = mapped_column(String(64))
    agent_code: Mapped[str | None] = mapped_column(String(64))
    context_entity_type: Mapped[str | None] = mapped_column(String(32))
    context_entity_id: Mapped[str | None] = mapped_column(String(64))
    query: Mapped[str | None] = mapped_column(String(512))


class AiEvaluationRun(UUIDPk, OrgMixin, Timestamps, Base):
    """История прогонов golden dataset (MASTER SPEC W6; ТЗ 48-50 ч.2).

    Каждый прогон персистится со счётом и деталями по кейсам — регрессионная
    защита сравнивает прогоны между собой (уровень passes/total по агенту,
    тренд качества). Артефакты вызовов остаются в ai_tasks/ai_runs (task_id
    по кейсам — в details).
    """
    __tablename__ = "ai_evaluation_runs"
    agent_code: Mapped[str] = mapped_column(String(64), index=True)
    cases_total: Mapped[int] = mapped_column(Integer, default=0)
    cases_passed: Mapped[int] = mapped_column(Integer, default=0)
    score_percent: Mapped[float] = mapped_column(Float, default=0.0)
    details: Mapped[dict] = mapped_column(JsonType, default=dict)  # per_case
    created_by: Mapped[str | None] = mapped_column(String(64))
    trigger: Mapped[str] = mapped_column(String(32), default="MANUAL")  # MANUAL|REGRESSION


class GoldenCase(UUIDPk, OrgMixin, Timestamps, Base):
    """Golden Dataset: эталонный кейс для evaluation агента (ТЗ Part 7 7.45, Part 11 11.48; Task 26-e).

    input_context — вход агента (обязательное поле entity_id — реальный id сущности org'а,
    опциональные доп. параметры вроде project_id); expected — набор проверок вывода:
    {"path": "questions", "op": "nonempty"} | {"path": "recommendation", "op": "eq", "value": "..."} |
    {"path": "deviations", "op": "len_gte", "value": 1}. Прогон — POST /ai/evaluation/run.
    """
    __tablename__ = "golden_cases"
    agent_code: Mapped[str] = mapped_column(String(64), index=True)  # RFQ_ANALYZER, CONTRACT_AUDITOR, ...
    task_type: Mapped[str] = mapped_column(String(64))               # RFQ_ANALYSIS, CONTRACT_ANALYSIS, ...
    input_context: Mapped[dict] = mapped_column(JsonType, default=dict)
    expected: Mapped[dict] = mapped_column(JsonType, default=list)   # список проверок
    notes: Mapped[str | None] = mapped_column(Text)
