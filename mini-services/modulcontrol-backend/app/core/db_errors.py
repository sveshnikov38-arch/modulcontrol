"""Классификация ошибок уникальности БД (REBUILD W2-12D Этап A §4.2; RECREATED на базе W2-12B 4e5d738).

Требование постановки: устойчивая классификация ошибок уникальности с учётом кодов
драйвера и структурированных признаков нарушения ограничения. НЕ преобразовывать
любые IntegrityError в 409. НЕ использовать исключительно поиск имени индекса
в тексте исключения.

Метод классификации (по убыванию приоритета сигнала):
1. Код драйвера: sqlite3.IntegrityError.sqlite_errorname / sqlite_errorcode
   (Python ≥3.11; проверенный контур — SQLite/aiosqlite):
   - SQLITE_CONSTRAINT_UNIQUE (2067)  → нарушение UNIQUE-индекса;
   - SQLITE_CONSTRAINT_PRIMARYKEY     → нарушение PK;
   - SQLITE_CONSTRAINT_FOREIGNKEY / NOTNULL / CHECK / TRIGGER / ROWID —
     НЕ уникальность → None (не превращается в 409);
2. Структурированный разбор сообщения драйвера: формат
   "UNIQUE constraint failed: <table>.<col>, <table>.<col>" — стабильный
   контракт текста ошибки SQLite; парсится список пар (таблица, колонка),
   а не имя индекса. Применяется как резерв, когда код драйвера недоступен;
3. PostgreSQL (диалект НЕ проверен в этом срезе — см. отчёт): pgcode == 23505
   (unique_violation) распознаётся, но готовность PG не заявляется.

Совместимость: общий формат ошибок API не меняется — вызывающий код строит
доменные ошибки (envelope {error:{code,message,details,request_id}}) сам.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from sqlalchemy.exc import IntegrityError

# Коды/имена драйвера SQLite, означающие нарушение уникальности
_SQLITE_UNIQUE_NAMES = {"SQLITE_CONSTRAINT_UNIQUE", "SQLITE_CONSTRAINT_PRIMARYKEY"}
# PG unique_violation (распознаётся, но диалект не проверен — отчёт W2-12D)
_PG_UNIQUE_CODES = {"23505"}

# Структурированный формат сообщения драйвера SQLite (стабильный контракт,
# парсинг пар таблица.колонка — не поиск имени индекса)
_SQLITE_UNIQUE_MSG = re.compile(
    r"^UNIQUE constraint failed:\s*(?P<cols>[A-Za-z_][\w]*\.[A-Za-z_][\w]*)"
    r"(?:\s*,\s*[A-Za-z_][\w]*\.[A-Za-z_][\w]*)*\s*$"
)
_COL_PAIR = re.compile(r"([A-Za-z_][\w]*)\.([A-Za-z_][\w]*)")


@dataclass
class UniqueViolation:
    """Структурированное описание подтверждённого нарушения уникальности."""
    table: str | None = None
    columns: tuple[str, ...] = ()
    constraint_name: str | None = None  # если драйвер раскрыл имя (не обязателен)
    source: str = "driver_message"  # driver_code | driver_message | pgcode
    details: dict = field(default_factory=dict)


def _iter_driver_errors(exc: BaseException):
    """Само исключение + цепочка причин + .orig (SQLAlchemy оборачивает ошибку
    драйвера в DBAPIError.orig — её пропуск ломал бы классификацию)."""
    seen: set[int] = set()
    cur: BaseException | None = exc
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        yield cur
        orig = getattr(cur, "orig", None)
        if isinstance(orig, BaseException):
            yield from _iter_driver_errors(orig)
        cur = cur.__cause__ or cur.__context__


def classify_unique_violation(exc: BaseException) -> UniqueViolation | None:
    """Возвращает UniqueViolation, если исключение ДОСТОВЕРНО является нарушением
    уникальности (по коду драйвера или структурированному сообщению), иначе None.

    Любая другая ошибка (FK/NOT NULL/CHECK/таймаут/прочее) → None: вызывающий
    код обязан НЕ маппить её в 409.
    """
    for candidate in _iter_driver_errors(exc):
        # --- SQLite (проверенный контур) ---
        code = getattr(candidate, "sqlite_errorcode", None)
        name = getattr(candidate, "sqlite_errorname", None)
        if name is not None or code is not None:
            if name in _SQLITE_UNIQUE_NAMES or code in (2067, 1555):
                # 2067 = SQLITE_CONSTRAINT_UNIQUE, 1555 = SQLITE_CONSTRAINT_PRIMARYKEY
                return _from_sqlite_message(candidate, source="driver_code")
            # известный код драйвера НЕ уникальности → достоверно не 409
            if isinstance(name, str) and name.startswith("SQLITE_CONSTRAINT"):
                return None
        # --- PostgreSQL (код распознаётся; диалект НЕ проверен — не заявлять ready) ---
        pgcode = getattr(candidate, "pgcode", None)
        if pgcode in _PG_UNIQUE_CODES:
            return UniqueViolation(table=None, columns=(), source="pgcode",
                                   details={"pgcode": pgcode, "verified_dialect": False})
        # --- структурный разбор сообщения (резерв; не имя индекса) ---
        text = str(candidate)
        if _SQLITE_UNIQUE_MSG.match(text.strip()):
            parsed = _from_sqlite_message(candidate, source="driver_message")
            if parsed is not None:
                return parsed
    return None


def _from_sqlite_message(candidate: BaseException, *, source: str) -> UniqueViolation | None:
    text = str(candidate).strip()
    match = _SQLITE_UNIQUE_MSG.match(text)
    if not match:
        # код драйвера уже подтвердил уникальность — колонки могут быть неизвестны
        return UniqueViolation(table=None, columns=(), source=source, details={"message": text[:200]})
    # структурный разбор пар "таблица.колонка" из стабильного формата драйвера
    all_pairs = _COL_PAIR.findall(text)
    tables = {t for t, _ in all_pairs}
    table = tables.pop() if len(tables) == 1 else None
    columns = tuple(dict.fromkeys(c for _, c in all_pairs))
    return UniqueViolation(table=table, columns=columns, source=source, details={"message": text[:200]})


def is_unique_violation(exc: BaseException, *, table: str | None = None,
                        columns: tuple[str, ...] | None = None) -> bool:
    """Проверка нарушения уникальности КОНКРЕТНОГО ограничения (опционально
    таблица/колонки). Используется вместо поиска имени индекса в тексте.

    Если table/columns заданы, но драйвер не раскрыл пары (редко), решение
    консервативно: уникальность подтверждена, совпадение структуры неизвестно
    → True только когда вызывающий допускает любое уникальное нарушение
    (table is None and columns is None); иначе False (не превращаем чужой
    конфликт в свой 409).
    """
    info = classify_unique_violation(exc)
    if info is None:
        return False
    if table is None and columns is None:
        return True
    if table is not None and info.table is not None and info.table != table:
        return False
    if columns and info.columns:
        if tuple(sorted(info.columns)) != tuple(sorted(columns)):
            return False
    elif columns and not info.columns:
        return False  # структуру не подтвердили — не выдаём чужой конфликт за свой
    return True
