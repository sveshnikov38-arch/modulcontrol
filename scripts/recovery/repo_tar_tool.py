#!/usr/bin/env python3
"""MODULCONTROL — recovery archive (/home/sync/repo.tar) validator & safe updater.

Формализует процедуру runbook §14.4/§15 (см. docs/PLATFORM_STARTUP_AND_BACKUP_RECOVERY.md).

Задачи (RECOVERY DURABILITY & SECRET HYGIENE HARDENING):
  1. validate      — обнаружить УСТАРЕВШИЙ (STALE) или НЕПОЛНЫЙ/БИТЫЙ (INVALID)
                     recovery archive ДО того, как он станет единственной точкой
                     восстановления. Проверяет состав (обязательные файлы всех
                     завершённых циклов + baseline + БД + boot-файлы + сам
                     валидатор), БД (integrity + содержательная проверка
                     + бизнес-канон PO-2025-0192/D-10) и актуальность исходников
                     против живого дерева.
  2. update        — безопасная пересборка активного архива: новая версия в /tmp,
                     полная валидация, сохранение прежнего архива (никогда не
                     удаляется последний валидный), staging на /home/sync, сверка
                     sha256, замена rename'ом (максимально атомарно на ossfs),
                     контрольное чтение, MANIFEST рядом с архивом.
  3. scan-secrets  — проверка архива/дерева на секреты БЕЗ вывода значений:
                     только пути, имена переменных окружения, тип находки и счётчики.

Гигиена секретов: инструмент НИКОГДА не печатает содержимое .env/конфигов —
только имена файлов, имена переменных, статусы и хэши.

Только stdlib. Рабочая БД никогда не открывается на запись; копии из архива
открываются строго read-only+immutable.

SELF-HOSTING (13.10, RECOVERY SELF-HOSTING & JWT KEY SAFETY AUDIT):
  - валидатор ОБЯЗАН входить в проверяемый архив (MANDATORY_MEMBERS) — иначе
    после бута первичная диагностика следующего состояния невозможна;
  - validate полностью автономен: никакой код из проверяемого дерева
    (в т.ч. backup_verifier.py) не загружается и не исполняется — проверка БД
    выполняется независимой stdlib-ре-имплементацией. Первичная диагностика
    повреждённого архива не требует доверять этому же повреждённому архиву
    (устранение циклической зависимости).
"""
from __future__ import annotations

import argparse
import datetime as dt
import fnmatch
import hashlib
import json
import os
import re
import shutil
import sqlite3
import sys
import tarfile
import tempfile
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parents[2]
BACKEND_DIR = PROJECT_DIR / "mini-services" / "modulcontrol-backend"
DEFAULT_ARCHIVE = Path("/home/sync/repo.tar")


def manifest_path_for(archive: Path) -> Path:
    """MANIFEST кладётся рядом с целевым архивом."""
    return archive.parent / f"{archive.name}.MANIFEST.json"

# ---------------------------------------------------------------------------
# Обязательный состав архива: boot-критичные файлы + файлы всех завершённых
# циклов (TRUTH-FINALIZATION, ATTENTION-CENTER, RFQ-TRACE-1, RFQ-TRACE-2 /
# HARDENING II) + baseline + БД. Отсутствие любого пункта -> INVALID.
# ---------------------------------------------------------------------------
MANDATORY_MEMBERS = {
    # boot-критичные (start.sh -> .zscripts/dev.sh -> bun -> bootstrap.sh)
    "package.json": "boot: bun install / db:push / next dev",
    "bun.lock": "boot: lockfile (registry rewrite в start.sh)",
    "prisma/schema.prisma": "boot: bun run db:push",
    ".zscripts/dev.sh": "boot: штатный custom dev flow (start.sh)",
    ".env": "boot: перезаписывается платформой (DATABASE_URL)",
    "src/instrumentation.ts": "boot: backend self-heal supervisor (ensureBackend)",
    "mini-services/modulcontrol-backend/package.json": "boot: mini-service dev",
    "mini-services/modulcontrol-backend/bootstrap.sh": "boot: восстановление venv/backend",
    # БД и baseline (уроки инцидента 12.10: baseline ОБЯЗАН быть в архиве)
    "mini-services/modulcontrol-backend/data/modulcontrol.db": "рабочая БД (консистентная копия)",
    "mini-services/modulcontrol-backend/data/backups/business-baseline.json": "бизнес-базлайн (инцидент §14.2)",
    # TRUTH-FINALIZATION
    "mini-services/modulcontrol-backend/app/services/truth_snapshot_service.py": "цикл TRUTH-FINALIZATION",
    # ATTENTION-CENTER
    "mini-services/modulcontrol-backend/app/services/attention_service.py": "цикл ATTENTION-CENTER",
    "src/components/mc/views/attention.tsx": "цикл ATTENTION-CENTER (UI)",
    # RFQ-TRACE-1
    "mini-services/modulcontrol-backend/app/services/requirement_coverage_service.py": "цикл RFQ-TRACE-1",
    # RFQ-TRACE-2 / HARDENING II
    "mini-services/modulcontrol-backend/app/services/quote_readiness_service.py": "цикл RFQ-TRACE-2/HARDENING II",
    "mini-services/modulcontrol-backend/app/services/document_extractor.py": "цикл RFQ-TRACE-2/HARDENING II",
    "mini-services/modulcontrol-backend/app/models/commercial.py": "циклы коммерции",
    "mini-services/modulcontrol-backend/tests/regression_rfq_hardening2.py": "регрессия HARDENING II",
    "src/components/mc/views/commercial.tsx": "UI коммерции",
    # ядро backend
    "mini-services/modulcontrol-backend/app/main.py": "backend core",
    "mini-services/modulcontrol-backend/app/core/config.py": "backend core",
    # документация восстановления
    "docs/PLATFORM_STARTUP_AND_BACKUP_RECOVERY.md": "recovery runbook",
    # recovery-валидатор (self-hosting): без него бут не сможет провести
    # первичную диагностику СЛЕДУЮЩЕГО состояния архива (SELF-HOSTING 13.10)
    "scripts/recovery/repo_tar_tool.py": "recovery validator (self-hosting)",
}

# Файлы, свежесть которых сверяется с живым деревом (код + boot). БД и baseline
# сверяются ПО СОДЕРЖИМОМУ, не по sha (живая БД пишется воркером).
FRESHNESS_MEMBERS = [
    p for p, _ in MANDATORY_MEMBERS.items()
    if not p.startswith("mini-services/modulcontrol-backend/data/")
]

# Исключения при сборке нового архива (зеркало состава контрольной точки 095245).
BUILD_EXCLUDE_TOP = {
    ".git", ".next", "node_modules", "skills", "tool-results", "upload",
    "offsite-backups", "dev.log", "tsconfig.tsbuildinfo", "dev.pid",
}
BUILD_EXCLUDE_GLOB = [
    "*.log", "*.pid", "__pycache__", "*.pyc",
]
BUILD_EXCLUDE_SUB = [
    "mini-services/modulcontrol-backend/data/worker.lock",
    "mini-services/modulcontrol-backend/data/reports",
    # data/backups: включаем ТОЛЬКО business-baseline.json (урок инцидента §14.2)
    "mini-services/modulcontrol-backend/data/backups/full",
    "db/custom.db",
]

# Бизнес-канон (не менять здесь без решения владельца; источник — контрольная
# точка 20261013-095245 и финансовый канон D-10, finance_canon.py).
CANON_PO_NUMBER = "PO-2025-0192"
CANON_HEADER_TOTAL = 753340.0
CANON_ITEMS_COUNT = 6
CANON_ITEMS_SUM = 763340.0
CANON_DELTA = 10000.0

STATUS_VALID, STATUS_STALE, STATUS_INVALID = "VALID", "STALE", "INVALID"


def now_utc() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def norm(name: str) -> str:
    n = name
    # снимаем только точный префикс "./" (не трогаем dot-файлы вида ".env")
    while n.startswith("./"):
        n = n[2:]
    return n.rstrip("/")


# ---------------------------------------------------------------------------
# Секреты: шаблоны имён и сигналов содержимого. Никогда не выводим значения.
# ---------------------------------------------------------------------------
SECRET_NAME_PATTERNS = [
    ("env-file", fnmatch.translate("*.env")),
    ("env-file", fnmatch.translate(".env*")),
    ("private-key", fnmatch.translate("*.pem")),
    ("private-key", fnmatch.translate("*.key")),
    ("private-key", fnmatch.translate("id_rsa*")),
    ("private-key", fnmatch.translate("*.ppk")),
    ("keystore", fnmatch.translate("*.p12")),
    ("keystore", fnmatch.translate("*.jks")),
    ("credential-file", fnmatch.translate("*credential*")),
    ("secret-file", fnmatch.translate("*secret*")),
    ("htpasswd", fnmatch.translate(".htpasswd")),
    ("netrc", fnmatch.translate(".netrc")),
    ("npmrc", fnmatch.translate(".npmrc")),
    ("aws-creds", fnmatch.translate("*aws*credentials*")),
    ("kube-config", fnmatch.translate("kubeconfig*")),
]

SECRET_VALUE_SIGNALS = [
    ("private-key-block", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("aws-access-key", re.compile(r"AKIA[0-9A-Z]{16}")),
    ("slack-token", re.compile(r"xox[baprs]-[0-9A-Za-z-]{10,}")),
    ("github-token", re.compile(r"gh[pousr]_[0-9A-Za-z]{20,}")),
    ("openai-style-key", re.compile(r"sk-[A-Za-z0-9_-]{20,}")),
    ("password-assignment", re.compile(r"(?i)\b(password|passwd|pwd)\s*[:=]\s*['\"]?[^'\"\s]{4,}")),
    ("api-key-assignment", re.compile(r"(?i)\b(api[_-]?key|apikey|secret[_-]?key|access[_-]?token|auth[_-]?token)\b\s*[:=]\s*['\"]?[^'\"\s]{8,}")),
    ("connection-string-creds", re.compile(r"(?i)\b(postgres(ql)?|mysql|mongodb(\+srv)?|redis|amqp)://[^/\s:]+:[^@\s]+@")),
]

ENV_VAR_NAME_RE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=")
PLACEHOLDER_HINT = re.compile(r"(?i)change[-_]?me|example|placeholder|dummy|sample|xxx|test")

# Значения, которые заведомо не являются секретами платформы-песочницы.
KNOWN_PUBLIC_VALUES = {"z.ai"}


def classify_env_file(text: str) -> dict:
    """Имена переменных + факт наличия значения. ЗНАЧЕНИЯ НЕ ВОЗВРАЩАЮТСЯ."""
    vars_out = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        m = ENV_VAR_NAME_RE.match(line)
        if not m:
            continue
        raw = line.split("=", 1)[1].strip().strip("'\"") if "=" in line else ""
        if raw == "":
            state = "empty"
        elif raw.lower() in KNOWN_PUBLIC_VALUES:
            state = "public-known"
        elif raw.startswith(("file:", "/", "./")):
            # локальный путь (например, sqlite DATABASE_URL=file:...) — не секрет
            state = "local-path-no-creds"
        elif PLACEHOLDER_HINT.search(raw):
            state = "placeholder"
        else:
            state = "value-present-hidden"
        vars_out.append({"name": m.group(1), "state": state})
    return {"var_count": len(vars_out), "vars": vars_out}


def scan_text_for_secret_signals(text: str) -> list[dict]:
    found = []
    for label, rx in SECRET_VALUE_SIGNALS:
        n = len(rx.findall(text))
        if n:
            found.append({"signal": label, "count": n})
    return found


# ---------------------------------------------------------------------------
# validate
# ---------------------------------------------------------------------------
def load_live_hashes() -> dict[str, str | None]:
    out: dict[str, str | None] = {}
    for rel in FRESHNESS_MEMBERS:
        p = PROJECT_DIR / rel
        out[rel] = sha256_file(p) if p.is_file() else None
    return out


# Ядро бизнес-данных и параметры содержательной проверки БД — независимая
# ре-имплементация app/services/backup_verifier.py строго на stdlib.
# validate НЕ загружает и НЕ исполняет код проверяемого дерева: при диагностике
# повреждённого архива доверять файлам из этого же архива нельзя (SELF-HOSTING).
REQUIRED_TABLES = (
    "organizations", "users", "projects", "quotes", "contracts",
    "purchase_orders", "purchase_order_items", "costs", "revenues", "acts",
)
NONEMPTY_TABLES = ("organizations", "users", "projects", "purchase_orders")
MIN_REASONABLE_SIZE = 10 * 1024 * 1024  # schema-only пустая БД ≈ 2.7 МБ


def _stdlib_load_baseline(path: Path | None) -> dict | None:
    """Базлайн-JSON; отсутствующий/битый файл → None (без базлайна)."""
    if path is None or not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) and "tables" in data else None
    except (json.JSONDecodeError, OSError):
        return None


def _stdlib_verify_sqlite_copy(db_path: Path, baseline: dict | None) -> dict:
    """Содержательная проверка копии БД ТОЛЬКО средствами stdlib.

    Те же статусы/контракт, что у backup_verifier.verify_sqlite_copy:
    BACKUP_OK / BACKUP_INVALID; integrity_check; обязательные таблицы;
    непустое ядро; точное сравнение счётчиков с базлайном. Код проекта
    не загружается — см. SELF-HOSTING в шапке модуля.
    """
    p = Path(db_path)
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
    if p.stat().st_size < MIN_REASONABLE_SIZE:
        problems.append(
            f"подозрительно мал для копии с данными: {p.stat().st_size} байт "
            f"(< min_reasonable {MIN_REASONABLE_SIZE}; schema-only пустая БД ≈ 2.7 МБ)"
        )
    try:
        con = sqlite3.connect(f"file:{p}?mode=ro&immutable=1", uri=True)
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
        counts: dict[str, int | None] = {}
        for t in REQUIRED_TABLES:
            try:
                counts[t] = con.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
            except sqlite3.Error:
                counts[t] = None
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


def check_db_copy(db_path: Path, baseline_path: Path | None) -> dict:
    """Автономная содержательная проверка копии БД (stdlib) + бизнес-канон
    PO-2025-0192 (D-10). Код проверяемого дерева не используется."""
    baseline = _stdlib_load_baseline(baseline_path)
    res = _stdlib_verify_sqlite_copy(db_path, baseline)
    res["baseline_used"] = baseline.get("baseline_id") if baseline else None
    # Бизнес-канон: заголовок PO, Σ позиций, Δ (D-10). Позиции не правим,
    # заголовок не правим — только читаем.
    canon: dict = {}
    if res["integrity"] == "ok":
        try:
            con = sqlite3.connect(f"file:{db_path}?mode=ro&immutable=1", uri=True)
            cur = con.cursor()
            row = cur.execute(
                "SELECT id, total FROM purchase_orders WHERE number=?",
                (CANON_PO_NUMBER,),
            ).fetchone()
            if row:
                po_id, header_total = row
                items = cur.execute(
                    "SELECT count(*), COALESCE(SUM(quantity*unit_price),0) "
                    "FROM purchase_order_items WHERE purchase_order_id=?",
                    (po_id,),
                ).fetchone()
                canon = {
                    "po": CANON_PO_NUMBER,
                    "header_total": float(header_total or 0),
                    "items_count": int(items[0]),
                    "items_sum": float(items[1]),
                    "delta": round(float(header_total or 0) - float(items[1]), 2),
                    "expected": {
                        "header_total": CANON_HEADER_TOTAL,
                        "items_count": CANON_ITEMS_COUNT,
                        "items_sum": CANON_ITEMS_SUM,
                        "delta": -CANON_DELTA,
                    },
                    "match": (
                        abs(float(header_total or 0) - CANON_HEADER_TOTAL) < 0.01
                        and int(items[0]) == CANON_ITEMS_COUNT
                        and abs(float(items[1]) - CANON_ITEMS_SUM) < 0.01
                    ),
                }
            else:
                canon = {"po": CANON_PO_NUMBER, "match": False, "error": "PO не найден"}
            con.close()
        except sqlite3.Error as e:
            canon = {"po": CANON_PO_NUMBER, "match": False, "error": str(e)}
    res["canon"] = canon
    return res


def validate_archive(archive: Path, against_live: bool = True) -> dict:
    report: dict = {
        "tool": "repo_tar_tool.py",
        "mode": "validate",
        "archive": str(archive),
        "checked_utc": now_utc(),
        "exists": archive.exists(),
        "status": STATUS_INVALID,
        "problems": [],
        "notes": [],
        "mandatory_missing": [],
        "freshness": {"compared": 0, "match": 0, "mismatch": [], "unverifiable": []},
        "db": None,
        "env": None,
        "env_security": None,
        "secrets_summary": None,
        "composition": {},
    }
    probs = report["problems"]

    if not archive.exists():
        probs.append("архив отсутствует")
        return report

    try:
        tf = tarfile.open(archive, "r:*")
    except (tarfile.TarError, OSError) as e:
        probs.append(f"не читается как tar: {e}")
        return report

    members = []
    try:
        members = tf.getmembers()
    except (tarfile.TarError, OSError) as e:
        probs.append(f"список членов недоступен: {e}")
        return report

    names = {norm(m.name) for m in members if m.name.strip(".")}
    # map: нормализованное имя -> объект члена (имена в tar обычно с "./")
    by_norm = {norm(m.name): m for m in members if norm(m.name)}
    report["composition"] = {
        "members_total": len(members),
        "files": sum(1 for m in members if m.isfile()),
        "dirs": sum(1 for m in members if m.isdir()),
    }

    # --- обязательный состав
    missing = [rel for rel in MANDATORY_MEMBERS if rel not in names]
    report["mandatory_missing"] = missing
    if missing:
        for rel in missing:
            probs.append(f"нет обязательного файла: {rel} ({MANDATORY_MEMBERS[rel]})")

    # --- мусор/логи (информационно; prestop-срез может содержать .git)
    junk = sorted(
        n for n in names
        if n.endswith((".log", ".pid"))
        or n.startswith(("node_modules/", ".next/", "tool-results/"))
    )
    if ".git" in names or any(n.startswith(".git/") for n in names):
        report["notes"].append("содержит .git (характерно для prestop-среза; не ошибка)")
    if junk:
        report["notes"].append(f"runtime-мусор в архиве: {len(junk)} шт (логи/PID)")

    with tempfile.TemporaryDirectory(prefix="repo-tar-validate-") as td:
        tdp = Path(td)

        # --- БД: извлечь и проверить по содержимому
        db_member = "mini-services/modulcontrol-backend/data/modulcontrol.db"
        baseline_member = ("mini-services/modulcontrol-backend/data/backups/"
                           "business-baseline.json")
        db_ok = False
        if db_member in names:
            try:
                tf.extract(by_norm[db_member], path=tdp, filter="data")
                db_path = tdp / db_member
                bl_path = None
                if baseline_member in names:
                    tf.extract(by_norm[baseline_member], path=tdp, filter="data")
                    bl_path = tdp / baseline_member
                dbres = check_db_copy(db_path, bl_path)
                report["db"] = dbres
                if dbres["status"] != "BACKUP_OK":
                    probs.append(f"БД: {dbres['status']} — {dbres['problems']}")
                elif not dbres.get("canon", {}).get("match"):
                    probs.append(f"БД: бизнес-канон {CANON_PO_NUMBER} НЕ сошёлся: "
                                 f"{dbres.get('canon')}")
                else:
                    db_ok = True
            except (tarfile.TarError, OSError, KeyError) as e:
                probs.append(f"БД: не удалось извлечь/проверить: {e}")
        # --- baseline как файл (JSON-валидность отдельно от сравнения счётчиков)
        if baseline_member not in names:
            probs.append("нет business-baseline.json в data/backups (урок инцидента §14.2)")
        else:
            try:
                tf.extract(by_norm[baseline_member], path=tdp, filter="data")
                bl = json.loads((tdp / baseline_member).read_text(encoding="utf-8"))
                if not isinstance(bl, dict) or "tables" not in bl:
                    probs.append("business-baseline.json: неожиданный формат (нет 'tables')")
            except (json.JSONDecodeError, OSError, tarfile.TarError) as e:
                probs.append(f"business-baseline.json не читается: {e}")

        # --- .env: только имена переменных (гигиена секретов)
        if ".env" in names:
            try:
                tf.extract(by_norm[".env"], path=tdp, filter="data")
                env_text = (tdp / ".env").read_text(encoding="utf-8", errors="replace")
                env_info = classify_env_file(env_text)
                report["env"] = env_info
                secret_signals = scan_text_for_secret_signals(env_text)
                report["env_security"] = {
                    "signals": secret_signals,
                    "assessment": (
                        "no-real-secrets" if not secret_signals
                        and all(v["state"] in ("empty", "placeholder",
                                               "public-known", "local-path-no-creds")
                                for v in env_info["vars"])
                        else "review-needed"
                    ),
                }
            except (tarfile.TarError, OSError) as e:
                probs.append(f".env не удалось извлечь: {e}")

        # --- свежесть исходников против живого дерева
        if against_live:
            live = load_live_hashes()
            fh = report["freshness"]
            for rel, expected in live.items():
                if expected is None:
                    fh["unverifiable"].append({"file": rel, "reason": "нет в живом дереве"})
                    continue
                if rel not in by_norm:
                    # файл есть в живом дереве, но ОТСУТСТВУЕТ в архиве:
                    # отсутствие уже записано в mandatory_missing (→ INVALID),
                    # здесь фиксируем как несверенное, НЕ падая (SELF-HOSTING:
                    # диагностика обязана доходить до конца отчёта)
                    fh["unverifiable"].append({"file": rel, "reason": "нет в архиве"})
                    continue
                src = tf.extractfile(by_norm[rel])
                if src is None:
                    continue  # отсутствие уже записано в mandatory_missing
                actual = hashlib.sha256(src.read()).hexdigest()
                fh["compared"] += 1
                if actual == expected:
                    fh["match"] += 1
                else:
                    fh["mismatch"].append(rel)
            if fh["mismatch"]:
                probs.append(
                    f"исходники устарели относительно живого дерева: "
                    f"{len(fh['mismatch'])} из {fh['compared']} ({fh['mismatch'][:5]}...)"
                )
            if fh["unverifiable"]:
                report["notes"].append(
                    f"не сверено (нет в живом дереве): "
                    f"{[u['file'] for u in fh['unverifiable']]}"
                )

    # --- scan-secrets по именам членов (значения не читаем здесь, кроме .env выше)
    secret_named = []
    for n in sorted(names):
        for label, rx in SECRET_NAME_PATTERNS:
            if re.match(rx, os.path.basename(n)) or re.match(rx, n):
                secret_named.append({"path": n, "kind": label})
                break
    report["secrets_summary"] = {
        "candidates_by_name": secret_named,
        "note": "значения не выводятся; подробности: scan-secrets",
    }

    tf.close()

    # --- итоговый статус
    if probs:
        structural_or_db = [
            p for p in probs
            if not p.startswith("исходники устарели")
        ]
        if structural_or_db:
            report["status"] = STATUS_INVALID
        elif report["freshness"]["mismatch"]:
            report["status"] = STATUS_STALE
    else:
        report["status"] = STATUS_VALID
    return report


# ---------------------------------------------------------------------------
# update
# ---------------------------------------------------------------------------
def should_exclude(rel_dir: str, name: str) -> bool:
    top = rel_dir.split("/")[0] if rel_dir else name
    if top in BUILD_EXCLUDE_TOP or name in BUILD_EXCLUDE_TOP:
        return True
    if any(fnmatch.fnmatch(name, g) for g in BUILD_EXCLUDE_GLOB):
        return True
    candidate = f"{rel_dir}/{name}".lstrip("/")
    for sub in BUILD_EXCLUDE_SUB:
        if candidate == sub or candidate.startswith(sub + "/"):
            return True
    return False


def build_archive(target: Path, db_source: Path | None = None) -> dict:
    """Собрать архив в target (уже на целевой ФС или /tmp). Возвращает инфо."""
    tmp_db = None
    if db_source is None:
        # Консистентная копия живой БД через SQLite Backup API (источник mode=ro).
        live_db = BACKEND_DIR / "data" / "modulcontrol.db"
        con = sqlite3.connect(f"file:{live_db}?mode=ro", uri=True)
        tmp_db = target.parent / f".db-stage-{os.getpid()}.db"
        dst = sqlite3.connect(tmp_db)
        con.backup(dst)
        dst.close()
        con.close()
        db_source = tmp_db

    members_written = 0
    with tarfile.open(target, "w") as tf:
        for root, dirs, files in os.walk(PROJECT_DIR):
            rel_dir = os.path.relpath(root, PROJECT_DIR)
            # фильтрация dirs in-place
            dirs[:] = [
                d for d in dirs
                if not should_exclude("" if rel_dir == "." else rel_dir, d)
            ]
            for f in files:
                if should_exclude("" if rel_dir == "." else rel_dir, f):
                    continue
                full = Path(root) / f
                rel = str(full.relative_to(PROJECT_DIR))
                if rel == "mini-services/modulcontrol-backend/data/modulcontrol.db":
                    tf.add(db_source, arcname="./" + rel)
                else:
                    tf.add(full, arcname="./" + rel)
                members_written += 1
    info = {"path": str(target), "members": members_written,
            "bytes": target.stat().st_size, "sha256": sha256_file(target)}
    if tmp_db and tmp_db.exists():
        tmp_db.unlink()
    return info


def cmd_update(args) -> int:
    archive = Path(args.archive)
    report: dict = {
        "tool": "repo_tar_tool.py",
        "mode": "update",
        "started_utc": now_utc(),
        "archive": str(archive),
        "steps": [],
        "status": "FAILED",
        "problems": [],
    }
    steps = report["steps"]

    def step(name: str, ok: bool, detail: str) -> bool:
        steps.append({"step": name, "ok": ok, "detail": detail})
        print(f"[{'OK' if ok else 'FAIL'}] {name}: {detail}")
        return ok

    work = Path(tempfile.mkdtemp(prefix="repo-tar-update-"))
    try:
        # 1. Сборка во временном расположении
        new_tar = work / "repo.tar.new"
        info = build_archive(new_tar)
        step("build-in-tmp", True, f"{info['members']} members, {info['bytes']} B")

        # 2. Полная валидация нового архива (против живого дерева)
        val = validate_archive(new_tar, against_live=True)
        if not step("validate-new", val["status"] == STATUS_VALID,
                    f"status={val['status']} problems={val['problems'][:3]}"):
            report["problems"].append("новый архив не прошёл валидацию — активный НЕ тронут")
            report["validation"] = val
            return finish(report, 2, keep=work)

        # 3. Сохранить прежний активный архив (никогда не удаляем последний валидный)
        backup_path = None
        if archive.exists():
            stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%d-%H%M%S")
            backup_path = archive.parent / f"repo.tar.backup-{stamp}.tar"
            shutil.copy2(archive, backup_path)
            if sha256_file(backup_path) != sha256_file(archive):
                report["problems"].append("backup-копия не совпала — замена отменена")
                return finish(report, 2, keep=work)
            step("backup-old", True, f"{backup_path} (sha совпадает)")
        else:
            step("backup-old", True, "активный архив отсутствовал — сохранять нечего")

        # 4. Staging на целевой ФС + сверка sha256
        staging = archive.parent / f".repo.tar.new-{os.getpid()}"
        shutil.copy2(new_tar, staging)
        if sha256_file(staging) != info["sha256"]:
            report["problems"].append("staging-копия не совпала по sha256 — замена отменена")
            staging.unlink(missing_ok=True)
            return finish(report, 2, keep=work)
        step("staging-verify", True, f"sha256 совпадает: {info['sha256'][:16]}…")

        # 5. Атомарная (rename в пределах тома) замена
        os.replace(staging, archive)
        step("atomic-replace", True, f"{archive}")

        # 6. Контрольное чтение
        post_sha = sha256_file(archive)
        post = validate_archive(archive, against_live=True)
        ok = post_sha == info["sha256"] and post["status"] == STATUS_VALID
        if not step("post-replace-verify", ok,
                    f"sha={'OK' if post_sha == info['sha256'] else 'MISMATCH'}, "
                    f"status={post['status']}"):
            report["problems"].append(
                "ВНИМАНИЕ: заменённый архив не прошёл контрольное чтение; "
                f"прежний сохранён: {backup_path}"
            )
            return finish(report, 2, keep=work)

        # 7. MANIFEST рядом с архивом (без секретов)
        manifest = {
            "artifact": str(archive),
            "created_utc": now_utc(),
            "sha256": info["sha256"],
            "bytes": info["bytes"],
            "members": info["members"],
            "git_head": git_head(),
            "db": {
                "member": "mini-services/modulcontrol-backend/data/modulcontrol.db",
                "integrity": val["db"]["integrity"],
                "status": val["db"]["status"],
                "baseline_id": val["db"].get("baseline_used"),
                "canon": val["db"].get("canon"),
            },
            "baseline_member": ("mini-services/modulcontrol-backend/data/backups/"
                                "business-baseline.json"),
            "validation_status": val["status"],
            "freshness": val["freshness"],
            "previous_archive_backup": str(backup_path) if backup_path else None,
            "exclusions": {"top": sorted(BUILD_EXCLUDE_TOP),
                           "glob": BUILD_EXCLUDE_GLOB,
                           "sub": sorted(BUILD_EXCLUDE_SUB)},
        }
        MANIFEST_PATH = manifest_path_for(archive)
        MANIFEST_PATH.write_text(json.dumps(manifest, ensure_ascii=False, indent=2),
                                 encoding="utf-8")
        step("write-manifest", True, str(MANIFEST_PATH))
        report["manifest"] = manifest
        return finish(report, 0, keep=work)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def finish(report: dict, code: int, keep: Path | None = None) -> int:
    report["finished_utc"] = now_utc()
    report["status"] = ("OK" if code == 0 else "FAILED")
    print(json.dumps({k: v for k, v in report.items() if k != "validation"},
                     ensure_ascii=False, indent=2, default=str))
    return code


def git_head() -> str | None:
    git = PROJECT_DIR / ".git"
    head = git / "HEAD"
    if not head.exists():
        return None
    try:
        ref = head.read_text(encoding="utf-8").strip()
        if ref.startswith("ref:"):
            return (git / ref[5:]).read_text(encoding="utf-8").strip()
        return ref
    except OSError:
        return None


# ---------------------------------------------------------------------------
# scan-secrets
# ---------------------------------------------------------------------------
def scan_secret_names(names: list[str]) -> list[dict]:
    out = []
    for n in sorted(names):
        base = os.path.basename(n)
        for label, rx in SECRET_NAME_PATTERNS:
            if re.match(rx, base) or re.match(rx, n):
                out.append({"path": n, "kind": label})
                break
    return out


def cmd_scan_secrets(args) -> int:
    """Скан на секреты БЕЗ вывода значений: пути, типы, счётчики, имена переменных."""
    findings: list[dict] = []
    summary: dict = {
        "tool": "repo_tar_tool.py",
        "mode": "scan-secrets",
        "target": None,
        "checked_utc": now_utc(),
        "files_scanned": 0,
        "findings": [],
        "env_files": [],
        "note": "значения секретов не выводятся принципиально",
    }

    def scan_text_source(opener, name: str, size_limit=2 * 1024 * 1024):
        nonlocal findings
        summary["files_scanned"] += 1
        base = os.path.basename(name)
        is_env = base == ".env" or base.endswith(".env") or base.startswith(".env.")
        try:
            with opener() as f:
                if is_env:
                    text = f.read(size_limit).decode("utf-8", errors="replace")
                    info = classify_env_file(text)
                    signals = scan_text_for_secret_signals(text)
                    summary["env_files"].append({
                        "path": name, "var_count": info["var_count"],
                        "vars": [v["name"] for v in info["vars"]],
                        "states": [v["state"] for v in info["vars"]],
                        "signals": signals,
                    })
                    if signals or any(v["state"] == "value-present-hidden"
                                      for v in info["vars"]):
                        findings.append({"path": name, "kind": "env-with-values",
                                         "signals": [s["signal"] for s in signals],
                                         "states": [v["state"] for v in info["vars"]
                                                    if v["state"] == "value-present-hidden"]})
                else:
                    text = f.read(size_limit).decode("utf-8", errors="replace")
                    signals = scan_text_for_secret_signals(text)
                    if signals:
                        findings.append({
                            "path": name,
                            "kind": "content-signals",
                            "signals": [s["signal"] for s in signals],
                            "counts": [s["count"] for s in signals],
                        })
        except (OSError, tarfile.TarError):
            pass

    with tempfile.TemporaryDirectory(prefix="secret-scan-") as td:
        if args.archive:
            summary["target"] = args.archive
            tf = tarfile.open(args.archive, "r:*")
            all_file_members = [m for m in tf.getmembers() if m.isfile()]
            # текстовые кандидаты — только небольшие файлы; БД обрабатывается отдельно
            text_members = [m for m in all_file_members if m.size < 8 * 1024 * 1024]
            names = [norm(m.name) for m in text_members]
            by_norm = {norm(m.name): m for m in text_members}
            all_norm = {norm(m.name): m for m in all_file_members}
            named = scan_secret_names(names)
            # Имена кандидатов — всегда; содержимое — только текстовые кандидаты
            for c in named:
                findings.append({"path": c["path"], "kind": f"name-match:{c['kind']}"})
            for n in names:
                base = os.path.basename(n)
                is_candidate = any(re.match(rx, base) or re.match(rx, n)
                                   for _, rx in SECRET_NAME_PATTERNS)
                looks_text = base.endswith((".json", ".txt", ".md", ".cfg", ".ini",
                                            ".conf", ".yaml", ".yml", ".sh",
                                            ".py", ".ts", ".tsx", ".js", ".toml"))
                if is_candidate or looks_text or base == ".env":
                    def opener(m=by_norm[n], tf=tf):
                        return tf.extractfile(m)
                    scan_text_source(opener, n)
            # БД внутри архива: наличие credential-подобных таблиц (имена/счётчики)
            db_member = "mini-services/modulcontrol-backend/data/modulcontrol.db"
            if db_member in all_norm:
                dbp = Path(td) / "db.sqlite"
                with tf.extractfile(all_norm[db_member]) as src, open(dbp, "wb") as out:
                    shutil.copyfileobj(src, out)
                summary["db_credential_inventory"] = db_credential_inventory(dbp)
            tf.close()
        else:
            summary["target"] = str(PROJECT_DIR)
            for root, dirs, files in os.walk(PROJECT_DIR):
                dirs[:] = [d for d in dirs if d not in (
                    "node_modules", ".next", ".git", "skills", "tool-results",
                    "offsite-backups", "__pycache__")]
                for f in files:
                    full = Path(root) / f
                    rel = str(full.relative_to(PROJECT_DIR))
                    base = os.path.basename(f)
                    is_candidate = any(re.match(rx, base) or re.match(rx, rel)
                                       for _, rx in SECRET_NAME_PATTERNS)
                    looks_text = base.endswith((".json", ".txt", ".md", ".cfg",
                                                ".ini", ".conf", ".yaml", ".yml",
                                                ".sh", ".py", ".ts", ".tsx",
                                                ".js", ".toml"))
                    if is_candidate or base == ".env":
                        findings.append({"path": rel, "kind": "name-match"})
                    if (is_candidate or looks_text or base == ".env") and \
                            full.stat().st_size < 8 * 1024 * 1024:
                        def opener(p=full):
                            return open(p, "rb")
                        scan_text_source(opener, rel)
            live_db = BACKEND_DIR / "data" / "modulcontrol.db"
            if live_db.exists():
                summary["db_credential_inventory"] = db_credential_inventory(live_db)

    summary["findings"] = findings
    verdict = "no-real-secrets-found" if not any(
        f["kind"] in ("env-with-values", "content-signals") for f in findings
    ) else "findings-present-review-needed"
    summary["verdict"] = verdict
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if verdict == "no-real-secrets-found" else 1


def db_credential_inventory(db_path: Path) -> dict:
    """Инвентаризация credential-подобных столбцов в БД: только имена и счётчики."""
    out: dict = {"tables": [], "note": "значения не выводятся"}
    try:
        con = sqlite3.connect(f"file:{db_path}?mode=ro&immutable=1", uri=True)
        cur = con.cursor()
        tables = [r[0] for r in cur.execute(
            "SELECT name FROM sqlite_master WHERE type='table'").fetchall()]
        col_rx = re.compile(r"(?i)(password|passwd|secret|token|api_key|apikey|"
                            r"private_key|client_secret|mfa_secret|webhook_secret)")
        for t in tables:
            cols = [r[1] for r in cur.execute(f'PRAGMA table_info("{t}")').fetchall()]
            hits = [c for c in cols if col_rx.search(c)]
            if not hits:
                continue
            entry = {"table": t, "columns": {}}
            for c in hits:
                try:
                    total = cur.execute(f'SELECT count(*) FROM "{t}"').fetchone()[0]
                    filled = cur.execute(
                        f'SELECT count(*) FROM "{t}" WHERE "{c}" IS NOT NULL '
                        f'AND "{c}" != \'\'').fetchone()[0]
                    entry["columns"][c] = {"rows_total": total, "rows_filled": filled}
                except sqlite3.Error:
                    entry["columns"][c] = {"error": True}
            out["tables"].append(entry)
        con.close()
    except sqlite3.Error as e:
        out["error"] = str(e)
    return out


# ---------------------------------------------------------------------------
def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)

    v = sub.add_parser("validate", help="валидация recovery archive")
    v.add_argument("--archive", default=str(DEFAULT_ARCHIVE))
    v.add_argument("--no-live", action="store_true",
                   help="не сверять свежесть с живым деревом")
    v.add_argument("--json", help="путь для JSON-отчёта (вывод всегда в stdout)")

    u = sub.add_parser("update", help="безопасная пересборка активного архива")
    u.add_argument("--archive", default=str(DEFAULT_ARCHIVE))

    s = sub.add_parser("scan-secrets", help="скан секретов без вывода значений")
    s.add_argument("--archive", help="сканировать tar-архив")
    s.add_argument("--tree", action="store_true", help="сканировать живое дерево")

    args = ap.parse_args()
    if args.cmd == "validate":
        rep = validate_archive(Path(args.archive), against_live=not args.no_live)
        out = json.dumps(rep, ensure_ascii=False, indent=2, default=str)
        print(out)
        if args.json:
            Path(args.json).write_text(out, encoding="utf-8")
        return {STATUS_VALID: 0, STATUS_STALE: 1, STATUS_INVALID: 2}[rep["status"]]
    if args.cmd == "update":
        return cmd_update(args)
    if args.cmd == "scan-secrets":
        if not args.archive and not args.tree:
            ap.error("укажите --archive PATH или --tree")
        return cmd_scan_secrets(args)
    return 2


if __name__ == "__main__":
    sys.exit(main())
