"""Глобальный write-lockdown MODULCONTROL (WRITE-LOCKDOWN IMPLEMENTATION GATE).

Назначение: явный режим запрета записей в БД/storage через API и фон до отдельного
решения владельца. Отличается от G-1 (MODULCONTROL_LIVE_MODE, storage_guard.py):
G-1 разрешает/запрещает ТОЛЬКО maintenance-файлоперации и не влияет на бизнес-API;
write-lockdown — это режим всего контура записей (HTTP + startup + фон).

Семантика флага MODULCONTROL_WRITE_LOCKDOWN — FAIL-CLOSED:
  - режим запрета записей ВКЛЮЧЁН при ЛЮБОМ значении переменной, кроме строго "0"
    (после strip): отсутствие переменной, "1", "true", "yes", пустое, мусор —
    всё это ВКЛЮЧЁННЫЙ lockdown;
  - записи открывает ТОЛЬКО явное MODULCONTROL_WRITE_LOCKDOWN=0 — это отдельное
    решение владельца об открытии эксплуатации.

Правила режима (задание §4):
  1. Изменяющие HTTP-запросы отклоняются ДО бизнес-логики (middleware — самый
     внешний в цепочке, раньше Idempotency/RateLimit/Context/auth).
  2. Защита на стороне backend — действует независимо от пути доступа
     (frontend proxy, gateway-туннель, прямой локальный запрос).
  3. Ответ — 403 с машинно-читаемым кодом WRITE_LOCKDOWN_ACTIVE; не маскируется
     под 401/403 авторизации и под 422 валидации.
  4. Self-service регистрация/логин/demo/refresh — тоже POST: отклоняются наравне
     с прочими изменяющими запросами (доказательство их записи — в карте
     источников записи: register создаёт org+user+audit; login пишет
     last_login_at + security_event даже при неудаче; refresh пишет аудит при
     попытке отозванным токеном; demo доказанно read-only, но блокируется как
     POST — отдельных исключений не создаём).
  5. GET по умолчанию считается безопасным, КРОМЕ реестра известных GET с
     побочными эффектами (MUTATING_GET_PATHS — доказано картой записи:
     export/compare/файлы/health проекта/diff КП пишут аудит/компоненты/
     approval). Реестр ведётся явно; новые GET с записью требуют включения в
     реестр (residual risk задокументирован).
  6. Startup в режиме lockdown НЕ выполняет create_all/ALTER-миграции/
     sync_rbac/seed и НЕ запускает воркер (jobs/outbox/rule engine/уведомления/
     heartbeat/backup/kit). Вместо этого выполняется read-only проверка
     совместимости схемы (verify_schema_compatible); при несовместимости сервис
     ЗАВЕРШАЕТСЯ безопасно (исключение → ненулевой exit uvicorn), базу не чинит.

Модуль stdlib-only в import-время (кроме ленивых импортов внутри функций).
"""
from __future__ import annotations

import logging
import os
import re
import uuid

from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

logger = logging.getLogger("modulcontrol.lockdown")

WRITE_LOCKDOWN_ENV = "MODULCONTROL_WRITE_LOCKDOWN"

# Единственное значение, открывающее записи (решение владельца). Всё остальное,
# включая отсутствие переменной, — lockdown включён (fail-closed).
_OPEN_VALUE = "0"

# Изменяющие HTTP-методы (rfc7231 + PATCH). GET/HEAD/OPTIONS считаются
# безопасными, кроме реестра ниже.
MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})

# Реестр GET-путей с доказанными побочными эффектами (карта источников записи):
#  - /api/v1/export/{resource}      — аудит EXPORT + commit (export.py)
#  - /api/v1/documents/compare      — аудит COMPARE + commit (documents.py)
#  - /api/v1/documents/files/{key}  — security_event DOWNLOAD + commit (documents.py)
#  - /api/v1/projects/{id}/health   — ProjectHealthComponent + commit (projects.py)
#  - /api/v1/quotes/{id}/diff       — создаёт ApprovalRequest/ApprovalStep + аудит
#                                     SUBMIT_APPROVAL (quotes.py)
_MUTATING_GET_PATHS: tuple[re.Pattern[str], ...] = (
    re.compile(r"^/api/v1/export/"),
    re.compile(r"^/api/v1/documents/compare/?$"),
    re.compile(r"^/api/v1/documents/files/"),
    re.compile(r"^/api/v1/projects/[^/]+/health/?$"),
    re.compile(r"^/api/v1/quotes/[^/]+/diff/?$"),
)


def write_lockdown_enabled() -> bool:
    """FAIL-CLOSED чтение флага: lockdown включён при любом значении, кроме "0"."""
    return os.environ.get(WRITE_LOCKDOWN_ENV, "").strip() != _OPEN_VALUE


def lockdown_state() -> str:
    """Человекочитаемое состояние для health/логов."""
    return "ACTIVE" if write_lockdown_enabled() else "OFF"


def is_mutating_request(method: str, path: str) -> bool:
    """True, если запрос изменяет состояние по правилам lockdown."""
    if method.upper() in MUTATING_METHODS:
        return True
    if method.upper() == "GET":
        return any(p.match(path) for p in _MUTATING_GET_PATHS)
    return False


class WriteLockdownMiddleware(BaseHTTPMiddleware):
    """Самый внешний middleware: отклоняет изменяющие запросы ДО всей бизнес-логики.

    Регистрируется ПОСЛЕДНИМ (в Starlette последний add_middleware — первый при
    обработке), т.е. раньше SecurityHeaders/RateLimit/Idempotency/Context:
    отклонённый запрос не создаёт idempotency-записей, не логируется access-логом
    как бизнес-запрос и не доходит до auth/валидации.
    """

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        if write_lockdown_enabled() and is_mutating_request(request.method, request.url.path):
            request_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())
            logger.warning(
                "write_lockdown_rejected",
                extra={"props": {
                    "method": request.method,
                    "path": request.url.path,
                    "request_id": request_id,
                }},
            )
            return JSONResponse(
                status_code=403,
                headers={"X-Request-ID": request_id},
                content={"error": {
                    "code": "WRITE_LOCKDOWN_ACTIVE",
                    "message": "Записи запрещены: включён глобальный режим write-lockdown "
                               "(MODULCONTROL_WRITE_LOCKDOWN). Открытие записи требует явного "
                               "решения владельца.",
                    "details": {
                        "method": request.method,
                        "path": request.url.path,
                        "lockdown_env": WRITE_LOCKDOWN_ENV,
                    },
                    "request_id": request_id,
                }},
            )
        return await call_next(request)


class SchemaIncompatible(RuntimeError):
    """Схема БД несовместима с текущим кодом — безопасный отказ запуска (§4.7)."""


# W17-FINAL: PG-dialect-ONLY миграции (на SQLite — проверенные no-op, схему
# SQLite не меняют; см. body обеих миграций: guard по dialect.name). Их
# отсутствие в alembic_version governed-БД — НОРМАЛЬНОЕ состояние заморозки.
_PG_ONLY_REVISIONS = frozenset({"w5x6y7z8a9b0", "w17rls001a"})
# Канонический head governed SQLite-БД на момент заморозки W16.5 (owner-gate).
_GOVERNED_SQLITE_HEAD = "l4m5n6o7p8q0"


def _expected_migration_heads(dialect: str = "postgresql") -> set[str]:
    """HEAD-ревизии из каталога миграций (alembic versions) без выполнения миграций.

    head = ревизия, на которую НИ ОДНА другая не ссылается как down_revision.

    W17-FINAL (dialect-aware): на PostgreSQL ожидается фактический head цепочки;
    на SQLite дополнительно допустим governed-замороженный head l4m5n6o7p8q0 —
    PG-only миграции (w5x6y7z8a9b0, w17rls001a) на SQLite схему не меняют,
    поэтому их отсутствие в alembic_version governed-БД совместимо с кодом.
    """
    from pathlib import Path

    versions_dir = Path(__file__).resolve().parents[2] / "migrations" / "versions"
    revisions: dict[str, str | None] = {}
    for f in versions_dir.glob("*.py"):
        src = f.read_text(encoding="utf-8", errors="replace")
        rev = re.search(r'^revision(?::\s*str)?\s*=\s*["\']([^"\']+)["\']', src, re.M)
        if not rev:
            continue
        down = re.search(r"^down_revision(?::\s*[^=]+)?\s*=\s*(.+)$", src, re.M)
        down_val = down.group(1).strip() if down else "None"
        down_val = None if down_val.startswith("None") else down_val.strip("\"' ")
        revisions[rev.group(1)] = down_val
    referenced = {d for d in revisions.values() if d}
    heads = {rev for rev in revisions if rev not in referenced}
    if dialect == "sqlite":
        # governed-заморозка допустима, ТОЛЬКО если PG-only цепочка реально
        # вырастает из неё (проверка по графу, не по константе)
        def _descends_from(rev: str, target: str, seen: set[str] | None = None) -> bool:
            seen = seen or set()
            if rev in seen:
                return False
            seen.add(rev)
            down = revisions.get(rev)
            if down == target:
                return True
            return bool(down) and _descends_from(down, target, seen)

        if any(r in _PG_ONLY_REVISIONS and _descends_from(r, _GOVERNED_SQLITE_HEAD)
               for r in revisions):
            heads = heads | {_GOVERNED_SQLITE_HEAD}
    return heads


# Минимальный набор таблиц, без которых текущий код неработоспособен.
_CORE_TABLES = ("alembic_version", "users", "organizations", "projects", "system_status")


async def verify_schema_compatible() -> dict:
    """READ-ONLY проверка совместимости схемы (вместо init_db в lockdown).

    Не выполняет DDL/backfill/RBAC/seed. Проверяет:
      1) наличие alembic_version и совпадение версии с HEAD миграций кода;
      2) наличие минимального набора core-таблиц.
    Любое несоответствие → SchemaIncompatible → сервис завершает запуск
    безопасно (uvicorn exit != 0), база не модифицируется.
    """
    import datetime as dt

    from sqlalchemy import text

    from app.core.db import engine

    try:
        async with engine.connect() as conn:
            rows = (await conn.execute(text("SELECT version_num FROM alembic_version"))).scalars().all()
            tables = {
                r[0] for r in (
                    await conn.execute(text("SELECT name FROM sqlite_master WHERE type='table'"))
                ).all()
            }
    except Exception as exc:  # noqa: BLE001
        raise SchemaIncompatible(
            f"[write-lockdown] БД недоступна для read-only проверки схемы: {exc}") from exc

    missing = [t for t in _CORE_TABLES if t not in tables]
    if missing:
        raise SchemaIncompatible(
            f"[write-lockdown] Схема БД несовместима: отсутствуют таблицы {missing}. "
            "Автоматическое исправление в режиме lockdown запрещено — требуется "
            "вмешательство владельца (миграции вне lockdown).")

    heads = _expected_migration_heads(conn.dialect.name)
    db_versions = set(rows)
    # W17-FINAL: на SQLite допустимы НЕСКОЛЬКО терминальных состояний
    # (governed-заморозка l4m5n6o7p8q0 и stamped-no-op w17rls001a) — проверяем
    # вхождение фактического head в множество допустимых (subset), а не равенство.
    if not heads or not db_versions or not db_versions.issubset(heads):
        raise SchemaIncompatible(
            f"[write-lockdown] Схема БД несовместима: alembic_version={sorted(db_versions)}, "
            f"допустимые heads для dialect={conn.dialect.name}: {sorted(heads)}. "
            f"Автоматическая миграция/stamp в режиме lockdown запрещены — требуется "
            f"решение владельца.")
    return {
        "checked_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "alembic_version": sorted(db_versions),
        "mode": "read-only",
    }
