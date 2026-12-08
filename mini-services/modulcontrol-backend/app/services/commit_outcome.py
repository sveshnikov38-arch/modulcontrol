"""Классификация исхода COMMIT (REBUILD W2-12D Этап B; RECREATED, вывод независимого аудита F1-1).

Требование постановки (§5): исключение из commit() НЕ означает автоматически rollback.
Три состояния:
- CONFIRMED_COMMIT — версия и необходимые записи достоверно существуют
  (commit() вернулся успешно ИЛИ проверка в новой сессии нашла записи:
  коммит применился, а подтверждение было потеряно);
- CONFIRMED_ROLLBACK — есть надёжное доказательство, что транзакция завершилась
  без фиксации: проверка в новой сессии достоверно показывает отсутствие строк
  И транзакция локально завершена rollback(). Доказательность ограничена
  ПРОВЕРЕННЫМ диалектом SQLite (единый файл БД, отсутствие реплик/WAL-лагa:
  если бы COMMIT применился, строка была бы видна новой сессии). Для прочих
  диалектов (PostgreSQL NOT_VERIFIED) отсутствие строки само по себе
  доказательством НЕ считается;
- INDETERMINATE — состояние достоверно установить не удалось.

При INDETERMINATE (F1-1): файл НЕ удаляется (потенциально действующий),
клиент получает 503 VERSION_OUTCOME_INDETERMINATE с машинно-читаемыми деталями
и путём безопасного разрешения (повтор того же запроса с тем же Idempotency-Key:
запись идемпотентности+версия коммитятся атомарно, поэтому повтор либо вернёт
ту же версию, либо безопасно создаст единственную — дубля не будет).
"""
from __future__ import annotations

import enum
import logging
from typing import Awaitable, Callable

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError

logger = logging.getLogger("modulcontrol.commit_outcome")

# Диалекты, для которых «строка отсутствует в новой сессии» является надёжным
# доказательством не-фиксации (единый файл/сервер без репликационного лага).
# PostgreSQL НЕ включён: готовность PG не подтверждена средой (см. отчёт).
_ABSENCE_PROOF_DIALECTS = frozenset({"sqlite"})


class CommitOutcome(str, enum.Enum):
    CONFIRMED_COMMIT = "CONFIRMED_COMMIT"
    CONFIRMED_ROLLBACK = "CONFIRMED_ROLLBACK"
    INDETERMINATE = "INDETERMINATE"


class VersionOutcomeIndeterminate(AppError):
    """Исход COMMIT не установлен: файл сохранён, успешная загрузка НЕ заявляется (503)."""
    status_code, code = 503, "VERSION_OUTCOME_INDETERMINATE"


async def commit_with_outcome(
    session: AsyncSession,
    *,
    verify_committed: Callable[[], Awaitable[bool | None]],
) -> CommitOutcome:
    """Коммит с классификацией исхода (F1-1).

    verify_committed — проверка в НОВОЙ сессии: True (строки существуют),
    False (строки отсутствуют), None (проверить не удалось, например БД
    недоступна). Проверка выполняется только при исключении из commit().

    Синтетическое исключение ДО отправки COMMIT не считается доказательством
    обработки потери подтверждения — тесты моделируют три случая раздельно
    (см. regression_document_version_commit_outcome_w12d.py).
    """
    try:
        await session.commit()
        return CommitOutcome.CONFIRMED_COMMIT
    except Exception as commit_exc:  # noqa: BLE001 — исход уточняется ниже
        logger.warning("commit_raised_outcome_verification_started",
                       extra={"props": {"error_type": type(commit_exc).__name__,
                                        "error": str(commit_exc)[:200]}})

    # 1) Проверка в новой сессии: коммит мог примениться до потери подтверждения
    verified: bool | None = None
    try:
        verified = await verify_committed()
    except Exception as verify_exc:  # noqa: BLE001 — доступ к БД не восстановлен
        logger.warning("commit_outcome_verification_failed",
                       extra={"props": {"error_type": type(verify_exc).__name__}})
        verified = None

    if verified is True:
        # коммит реально состоялся, подтверждение потерялось — достоверный успех
        logger.warning("commit_confirmation_recovered_by_verification")
        return CommitOutcome.CONFIRMED_COMMIT

    # 2) Гигиена: завершить возможно-открытую транзакцию сессии (best-effort)
    rollback_ok = True
    try:
        await session.rollback()
    except Exception as rollback_exc:  # noqa: BLE001
        rollback_ok = False
        logger.warning("rollback_after_commit_failure_failed",
                       extra={"props": {"error_type": type(rollback_exc).__name__}})

    # 3) CONFIRMED_ROLLBACK — только при надёжном доказательстве (F1-1):
    # проверка новой сессии показала отсутствие строк, транзакция завершена,
    # И диалект входит в проверенный список (SQLite: отсутствие строки после
    # применённого COMMIT невозможно — единый файл, нет реплик).
    # Для непроверенных диалектов отсутствие строки доказательством НЕ является.
    dialect = ""
    try:
        bind = session.get_bind()
        dialect = getattr(getattr(bind, "dialect", None), "name", "") or ""
    except Exception:  # noqa: BLE001
        dialect = ""
    if verified is False and rollback_ok and dialect in _ABSENCE_PROOF_DIALECTS:
        logger.warning("commit_outcome_confirmed_rollback",
                       extra={"props": {"dialect": dialect}})
        return CommitOutcome.CONFIRMED_ROLLBACK

    # 4) Всё прочее — неопределённый исход: файл сохраняется, удаление запрещено
    logger.error("commit_outcome_indeterminate",
                 extra={"props": {"dialect": dialect, "verified": verified,
                                  "rollback_ok": rollback_ok}})
    return CommitOutcome.INDETERMINATE
