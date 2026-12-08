"""Проверка резервных копий MODULCONTROL по СОДЕРЖИМОМУ (не только размер/хэш).

Инцидент 11.10.2026: root .db-бэкап 07:56 (2.7 МБ) содержал 124 таблицы и
0 строк бизнес-данных (schema-only БД, целостная и консистентная!), прошёл
integrity_check=ok и был закопирован copy_offsite как «свежая резервная копия».
Урок: SHA-256/manifest подтверждают ИДЕНТИЧНОСТЬ, но не ПОЛНОТУ и не
возможность восстановления; integrity_check=ok проходит и для пустой БД.

Модуль чисто утилитарный (только stdlib, никаких обращений к живой БД,
никаких записей): принимает явные пути, открывает копии строго в
read-only+immutable режиме.

Статусы (контракт задачи STARTUP RESILIENCE & BACKUP RECOVERY):
  BACKUP_OK        — файл открывается, integrity ok, обязательные таблицы
                     присутствуют и непусты (где ожидается), базлайн сходится;
  BACKUP_STALE     — содержимое пригодно, но копия старше max_age_hours;
  BACKUP_INVALID   — не открывается / integrity != ok / отсутствуют
                     обязательные таблицы / пустое ядро / базлайн не сходится.

Базлайн (необязательный JSON):
  {"baseline_id": "...", "generated_at": "...", "tables": {"organizations": 8, ...}}
Сравнение — ТОЧНОЕ по перечисленным таблицам. Если бизнес-данные изменились
легитимно, базлайн перегенерируется оператором (см. runbook).
"""
from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path

# Ядро бизнес-данных: эти таблицы обязаны существовать в пригодной копии.
REQUIRED_TABLES = (
    "organizations",
    "users",
    "projects",
    "quotes",
    "contracts",
    "purchase_orders",
    "purchase_order_items",
    "costs",
    "revenues",
    "acts",
)
# Таблицы, обязанные быть НЕПУСТЫМИ в копии рабочего стенда (данные пилота).
NONEMPTY_TABLES = ("organizations", "users", "projects", "purchase_orders")

# Schema-only пустая БД этого приложения ≈ 2.7 МБ; с бизнес-данными и
# технологическими журналами — на порядки больше. Размер — быстрый первый фильтр.
MIN_REASONABLE_SIZE = 10 * 1024 * 1024  # 10 МБ


def open_readonly(path: str | Path) -> sqlite3.Connection:
    """Строго read-only + immutable: никаких записей и journal-файлов рядом."""
    return sqlite3.connect(f"file:{Path(path)}?mode=ro&immutable=1", uri=True)


def business_counts(con: sqlite3.Connection) -> dict[str, int | None]:
    counts: dict[str, int | None] = {}
    for t in REQUIRED_TABLES:
        try:
            counts[t] = con.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
        except sqlite3.Error:
            counts[t] = None  # таблицы нет
    return counts


def verify_sqlite_copy(
    path: str | Path,
    baseline: dict | None = None,
    min_size: int = MIN_REASONABLE_SIZE,
) -> dict:
    """Проверка одной sqlite-копии по содержимому. Никогда не пишет."""
    p = Path(path)
    problems: list[str] = []
    result: dict = {
        "file": str(p),
        "status": "BACKUP_INVALID",
        "size_bytes": p.stat().st_size if p.exists() else 0,
        "integrity": None,
        "tables_total": None,
        "counts": {},
        "problems": problems,
    }

    if not p.exists():
        problems.append("файл отсутствует")
        return result
    if p.stat().st_size == 0:
        problems.append("файл пустой (0 байт)")
        return result
    if p.stat().st_size < min_size:
        problems.append(
            f"подозрительно мал для копии с данными: {p.stat().st_size} байт "
            f"(< min_reasonable {min_size}; schema-only пустая БД ≈ 2.7 МБ)"
        )

    try:
        con = open_readonly(p)
    except sqlite3.Error as e:
        problems.append(f"не открывается как sqlite: {e}")
        return result
    try:
        try:
            integrity = con.execute("PRAGMA integrity_check").fetchone()[0]
        except sqlite3.DatabaseError as e:
            problems.append(f"integrity_check недоступен/упал: {e}")
            return result
        result["integrity"] = integrity
        if integrity != "ok":
            problems.append(f"integrity_check: {integrity}")
        try:
            result["tables_total"] = con.execute(
                "SELECT count(*) FROM sqlite_master WHERE type='table'"
            ).fetchone()[0]
        except sqlite3.DatabaseError as e:
            problems.append(f"список таблиц недоступен: {e}")
            return result
        counts = business_counts(con)
        result["counts"] = counts
        missing = [t for t, c in counts.items() if c is None]
        if missing:
            problems.append(f"отсутствуют обязательные таблицы: {', '.join(missing)}")
        empty_core = [t for t in NONEMPTY_TABLES if counts.get(t) == 0]
        if empty_core:
            problems.append(
                f"пустое ядро бизнес-данных (schema-only копия?): {', '.join(empty_core)}"
            )
        if baseline:
            bl_tables = baseline.get("tables") or {}
            mismatch = {
                t: {"baseline": bl, "copy": counts.get(t)}
                for t, bl in bl_tables.items()
                if counts.get(t) != bl
            }
            if mismatch:
                problems.append(
                    "базлайн не сошёлся (если бизнес-данные изменились легитимно — "
                    f"перегенерируйте базлайн): {json.dumps(mismatch, ensure_ascii=False)}"
                )
            result["baseline_id"] = baseline.get("baseline_id")
    finally:
        con.close()

    if not problems:
        result["status"] = "BACKUP_OK"
    return result


def verify_backup_file(
    path: str | Path,
    baseline: dict | None = None,
    max_age_hours: float | None = None,
    min_size: int = MIN_REASONABLE_SIZE,
) -> dict:
    """verify_sqlite_copy + возраст копии: свежая OK, старая содержимо-годная
    — BACKUP_STALE (защита от «offsite заморожен на старом файле»)."""
    result = verify_sqlite_copy(path, baseline=baseline, min_size=min_size)
    p = Path(path)
    if p.exists() and result["status"] in ("BACKUP_OK", "BACKUP_INVALID"):
        age_h = max(0.0, (time.time() - p.stat().st_mtime) / 3600.0)
        result["age_hours"] = round(age_h, 2)
        if max_age_hours is not None and age_h > max_age_hours and result["status"] == "BACKUP_OK":
            result["status"] = "BACKUP_STALE"
            result["problems"].append(
                f"копия старше {max_age_hours}ч (age={result['age_hours']}ч) — содержимое пригодно, требуется свежая"
            )
    return result


def load_baseline(path: str | Path) -> dict | None:
    """Загрузить базлайн-JSON; отсутствующий/битый файл → None (без базлайна)."""
    p = Path(path)
    if not p.exists():
        return None
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) and "tables" in data else None
    except (json.JSONDecodeError, OSError):
        return None
