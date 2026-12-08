#!/usr/bin/env python3
"""P1.6 PILOT BLOCKERS CLOSURE — консолидированная регрессия pilot readiness.

Части:
  1. FAIL-FAST production-конфигурации (uvicorn-старт с дефолтным/отсутствующим
     секретом, seed on, debug on, reload on) — реальный subprocess-старт.
  2. start_pilot.sh гейты (development env, без секретов, CORS '*') → REFUSED.
  3. FRESH PILOT ENV: чистая среда → start_pilot.sh start → DB/worker/scheduler/
     outbox/storage/auth/demo-seed-OFF.
  4. RESTART TEST: stop → start → данные/outbox сохранены, дублирования нет.
  5. WORKER CRASH: kill -9 worker → /health WORKER CRITICAL (observable signal)
     → restart worker → восстановление → backlog дренажится.
  6. BACKLOG + TENANT ISOLATION: 2 org события дренажатся, org сохранён.
  7. SINGLE-INSTANCE GUARD: второй воркер на той же БД → RuntimeError.
  8. PILOT ACCEPTANCE TRACE: полный пользовательский путь (p15_pilot_trace).
  9. DISK PRESSURE: контролируемое заполнение → CRITICAL сигнал → уведомление →
     backup не молчит → очистка → восстановление.
 10. FULL BACKUP (DB+FILES) + isolated RESTORE + boot восстановленной копии +
     доступность документов/файлов.
 11. SECURITY NEGATIVE: expired token, revoked refresh, wrong tenant,
     insufficient role, invalid file, oversized file.

Запуск:  /home/z/.venv/bin/python3 tests/p1_6_pilot_readiness.py
Статусы: PASSED / FAILED (без процентов).
"""
from __future__ import annotations

import json
import os
import signal
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import httpx

BACKEND_DIR = Path("/home/z/my-project/mini-services/modulcontrol-backend")
sys.path.insert(0, str(BACKEND_DIR))

PILOT_PORT = 3012
RESTORED_PORT = 3013
PILOT_BASE = f"http://127.0.0.1:{PILOT_PORT}"
PILOT_API = f"{PILOT_BASE}/api/v1"
RESTORED_BASE = f"http://127.0.0.1:{RESTORED_PORT}"

WORK = Path("/tmp/p16_pilot")
PILOT_DB_DIR = WORK / "db"
PILOT_STORAGE = WORK / "storage"
PILOT_DB = PILOT_DB_DIR / "pilot.db"
OFFSITE = WORK / "offsite"
RESTORED = WORK / "restored"

JWT_SECRET = "p16-pilot-jwt-secret-0192837465afbcde"
FERNET_KEY = "p16-pilot-fernet-key-fedcba9876543210"

PILOT_ENV = {
    **os.environ,
    "MODULCONTROL_ENVIRONMENT": "production",
    # ACC-T7 (финальная приёмка): пилотный стенд — изолированный контур со своей
    # БД/storage (/tmp/p16_pilot). Ранее окружение родителя не содержало
    # MODULCONTROL_WRITE_LOCKDOWN; после WRITE-LOCKDOWN R2 (a3d0a93) живая
    # сессия несёт =1, и стенд наследовал блокировку записей → регистрация
    # организации падала 403 WRITE_LOCKDOWN_ACTIVE. Изолированному процессу
    # конфигурация записи разрешена (ТЗ §3), как и isolated_backend.
    "MODULCONTROL_WRITE_LOCKDOWN": "0",
    "MODULCONTROL_CORS_ORIGINS": "http://localhost:3000",
    "MC_JWT_SECRET": JWT_SECRET,
    "MC_FERNET_KEY": FERNET_KEY,
    "MODULCONTROL_SEED_DEMO_ON_START": "false",
    "MC_DEBUG": "false",
    "MC_ALLOW_RELOAD": "false",
    "MC_PILOT_PORT": str(PILOT_PORT),
    "DATABASE_URL": f"sqlite+aiosqlite:///{PILOT_DB}",
    "MC_STORAGE_DIR": str(PILOT_STORAGE),
    "MC_BACKUP_OFFSITE_DIR": str(OFFSITE),
    # SIH-1 (15.10.2026): все maintenance/storage_monitor subprocess пилотного
    # стенда работают под маркером изоляции storage (корень = рабочий каталог
    # стенда); cleanup-subprocess передаёт явные temp_dir/log_archive_dir.
    "MODULCONTROL_TEST_STORAGE_ROOT": str(WORK),
    "MC_UPLOAD_MAX_BYTES": str(1024 * 1024),  # 1 МБ — для oversized-теста
    "MC_DISK_CRITICAL_PCT": "85",  # контролируемый порог для pressure-теста
    "MC_DISK_EMERGENCY_PCT": "96",
}

CHECKS: list[tuple[str, bool, str]] = []


def check(name: str, passed: bool, detail: str = "") -> bool:
    CHECKS.append((name, passed, detail))
    mark = "PASS" if passed else "FAIL"
    print(f"    [{mark}] {name}" + (f" — {detail}" if detail and not passed else ""))
    return passed


def section(title: str) -> None:
    print(f"\n{'=' * 74}\n▶ {title}\n{'=' * 74}")


def pilot(action: str, env_extra: dict | None = None) -> tuple[int, str]:
    env = {**PILOT_ENV, **(env_extra or {})}
    proc = subprocess.run(
        ["bash", "scripts/start_pilot.sh", action],
        cwd=str(BACKEND_DIR), env=env, capture_output=True, text=True, timeout=180)
    return proc.returncode, (proc.stdout + proc.stderr)


def http(method: str, url: str, **kw) -> httpx.Response:
    return httpx.request(method, url, timeout=15.0, **kw)


def wait_health(base: str, want: tuple[str, ...], timeout_s: int = 60) -> dict | None:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        try:
            r = http("GET", f"{base}/health")
            if r.status_code == 200:
                body = r.json()
                if body.get("status") in want:
                    return body
        except Exception:
            pass
        time.sleep(1.5)
    return None


def db_rows(sql: str, params: tuple = ()) -> list[tuple]:
    con = sqlite3.connect(f"file:{PILOT_DB}?mode=ro", uri=True, timeout=5)
    try:
        return con.execute(sql, params).fetchall()
    finally:
        con.close()


# ══════════════════════════════════════════════════════ 1. FAIL-FAST конфигурации

def part1_fail_fast() -> None:
    section("1. FAIL-FAST: production-старт с недопустимой конфигурацией")

    def boot_case(name: str, env_override: dict, expect_text: str) -> None:
        env = {**PILOT_ENV, **env_override}
        proc = subprocess.run(
            ["/home/z/.venv/bin/python3", "-m", "uvicorn", "app.main:app",
             "--host", "127.0.0.1", "--port", "3019"],
            cwd=str(BACKEND_DIR), env=env, capture_output=True, text=True, timeout=90)
        output = proc.stdout + proc.stderr
        check(name,
              proc.returncode != 0 and expect_text in output,
              f"rc={proc.returncode}, text_found={expect_text in output}")

    boot_case("production без MC_JWT_SECRET → startup FAIL FAST",
              {"MC_JWT_SECRET": ""}, "MC_JWT_SECRET")
    boot_case("production с дефолтным секретом → startup FAIL FAST",
              {"MC_JWT_SECRET": "change-me-in-production-modulcontrol"}, "дефолтный секрет")
    boot_case("production с seed_demo=true → startup FAIL FAST",
              {"MODULCONTROL_SEED_DEMO_ON_START": "true"}, "demo-данные")
    boot_case("production с MC_DEBUG=true → startup FAIL FAST",
              {"MC_DEBUG": "true"}, "MC_DEBUG")
    boot_case("production с MC_ALLOW_RELOAD=true → startup FAIL FAST",
              {"MC_ALLOW_RELOAD": "true"}, "--reload")
    boot_case("production с CORS '*' → startup FAIL FAST",
              {"MODULCONTROL_CORS_ORIGINS": "*"}, "allowlist")


# ══════════════════════════════════════════════════════ 2. start_pilot.sh гейты

def part2_entrypoint_gates() -> None:
    section("2. start_pilot.sh: production startup вне production запрещён")

    rc, out = pilot("start", {"MODULCONTROL_ENVIRONMENT": "development"})
    check("development environment → REFUSED (production startup запрещён)",
          rc != 0 and "REFUSED" in out, f"rc={rc}, out={out[:200]}")

    rc, out = pilot("start", {"MC_JWT_SECRET": ""})
    check("без MC_JWT_SECRET → REFUSED", rc != 0 and "MC_JWT_SECRET" in out)

    rc, out = pilot("start", {"MODULCONTROL_CORS_ORIGINS": "*"})
    check("CORS '*' → REFUSED", rc != 0 and "allowlist" in out)

    rc, out = pilot("start", {"MODULCONTROL_SEED_DEMO_ON_START": "true"})
    check("seed_demo=true → REFUSED", rc != 0 and "demo" in out.lower())


# ══════════════════════════════════════════════════════ 3. FRESH PILOT ENV

OWNER_EMAIL = "owner@pilot16.modulcontrol.ru"
OWNER_PASSWORD = "pilot-owner-2026"


def part3_fresh_boot() -> dict:
    section("3. FRESH PILOT ENV: чистая среда → однозначный запуск")
    pilot("stop")  # на случай остатков прошлого прогона
    if WORK.exists():
        import shutil

        shutil.rmtree(WORK, ignore_errors=True)
    for d in (PILOT_DB_DIR, PILOT_STORAGE, OFFSITE, RESTORED):
        d.mkdir(parents=True, exist_ok=True)
    for f in (PILOT_DB_DIR / "worker.lock",):
        f.unlink(missing_ok=True)

    rc, out = pilot("start")
    check("start_pilot.sh start → exit 0 (гейты пройдены, health gate пройден)",
          rc == 0, out[-600:] if rc != 0 else "")
    body = wait_health(PILOT_BASE, ("HEALTHY", "DEGRADED"), 30)
    check("health gate: /health отвечает (HEALTHY/DEGRADED)", body is not None,
          str(body)[:200] if body else "no health")

    # demo seed OFF: в чистой БД ровно 0 организаций до регистрации
    orgs = db_rows("SELECT COUNT(*) FROM organizations")[0][0]
    check("demo seed OFF: организаций в чистой БД = 0", orgs == 0, f"orgs={orgs}")

    # auth работает
    r = http("POST", f"{PILOT_API}/auth/register", json={
        "email": OWNER_EMAIL, "password": OWNER_PASSWORD,
        "first_name": "Пилот", "last_name": "Оунер",
        "organization_name": "PILOT ООО Тестовая компания"})
    check("auth: регистрация PILOT ORGANIZATION → 200", r.status_code == 200,
          f"status={r.status_code} body={r.text[:200]}")
    token = r.json()["data"]["access_token"] if r.status_code == 200 else ""
    org_id = r.json()["data"]["organization"]["id"] if r.status_code == 200 else ""
    org_code = r.json()["data"]["organization"].get("org_code", "") if r.status_code == 200 else ""

    # worker/scheduler heartbeat
    time.sleep(3)
    beats = dict((k, v) for k, v in db_rows("SELECT key, updated_at FROM system_status"))
    check("worker жив: system_status['worker'] присутствует", "worker" in beats,
          str(list(beats)))
    check("scheduler жив: system_status['scheduler'] присутствует", "scheduler" in beats)

    # outbox processing: события дренажятся
    pending = db_rows("SELECT COUNT(*) FROM outbox_events WHERE status='PENDING'")[0][0]
    check("outbox: backlog = 0 после старта", pending == 0, f"pending={pending}")

    # storage available: загрузка файла
    r = http("POST", f"{PILOT_API}/documents/upload", headers={"Authorization": f"Bearer {token}"},
             files={"file": ("p16-storage-check.txt", b"pilot storage available check", "text/plain")})
    check("storage: upload файла → 200", r.status_code in (200, 201),
          f"status={r.status_code} body={r.text[:200]}")
    doc = r.json()["data"] if r.status_code in (200, 201) else {}
    return {"token": token, "org_id": org_id, "org_code": org_code, "storage_doc": doc}


# ══════════════════════════════════════════════════════ 4. RESTART TEST

def part4_restart() -> None:
    section("4. RESTART TEST: остановка → запуск → данные сохранены")
    # даём конвейеру осесть (каскады событий upload → PROCESSED), фиксируем стабильный срез
    deadline = time.time() + 60
    while time.time() < deadline:
        if db_rows("SELECT COUNT(*) FROM outbox_events WHERE status='PENDING'")[0][0] == 0:
            break
        time.sleep(1)
    before_orgs = db_rows("SELECT COUNT(*) FROM organizations")[0][0]
    before_outbox = db_rows("SELECT COUNT(*) FROM outbox_events")[0][0]
    before_processed = db_rows("SELECT COUNT(*) FROM outbox_events WHERE status='PROCESSED'")[0][0]
    time.sleep(3)  # убеждаемся в стабильности среза (конвейер не дорисовывает)
    check("срез стабилен (конвейер осел)",
          db_rows("SELECT COUNT(*) FROM outbox_events")[0][0] == before_outbox
          and db_rows("SELECT COUNT(*) FROM outbox_events WHERE status='PROCESSED'")[0][0] == before_processed)

    rc, out = pilot("stop")
    check("stop → exit 0", rc == 0, out[:200])
    try:
        http("GET", f"{PILOT_BASE}/live")
        stopped = False
    except Exception:
        stopped = True
    check("после stop backend недоступен", stopped)

    rc, out = pilot("start")
    check("start после остановки → exit 0", rc == 0, out[-400:] if rc != 0 else "")
    body = wait_health(PILOT_BASE, ("HEALTHY", "DEGRADED"), 40)
    check("health восстановился после restart", body is not None)

    after_orgs = db_rows("SELECT COUNT(*) FROM organizations")[0][0]
    after_outbox = db_rows("SELECT COUNT(*) FROM outbox_events")[0][0]
    check("данные сохранены (organizations)", after_orgs == before_orgs,
          f"{before_orgs} → {after_orgs}")
    check("outbox сохранён (records)", after_outbox == before_outbox,
          f"{before_outbox} → {after_outbox}")
    check("нет duplicate processing (PROCESSED не вырос от перезапуска)",
          db_rows("SELECT COUNT(*) FROM outbox_events WHERE status='PROCESSED'")[0][0]
          == before_processed)


# ══════════════════════════════════════════════════════ 5. WORKER CRASH

def part5_worker_crash() -> None:
    section("5. WORKER CRASH: kill -9 → observable signal → восстановление")
    pid_file = BACKEND_DIR / "data" / f"pilot-worker-{PILOT_PORT}.pid"
    check("worker pid file существует", pid_file.exists())
    worker_pid = int(pid_file.read_text().strip())
    os.kill(worker_pid, signal.SIGKILL)
    check("worker убит (SIGKILL)", True)

    # observable signal: /health должен показать CRITICAL по WORKER (stale > 90s)
    body = wait_health(PILOT_BASE, ("CRITICAL",), 150)
    worker_comp = (body or {}).get("components", {}).get("WORKER")
    check("observable signal: /health = CRITICAL после смерти воркера",
          body is not None and worker_comp == "CRITICAL",
          f"components={((body or {}).get('components') or {})}")

    # восстановление: перезапуск worker (runbook-действие)
    env = {**PILOT_ENV}
    log = open(BACKEND_DIR / "data" / f"pilot-worker-{PILOT_PORT}.log", "ab")
    proc = subprocess.Popen(
        ["/home/z/.venv/bin/python3", "-m", "app.workers.runner"],
        cwd=str(BACKEND_DIR), env=env, stdout=log, stderr=log)
    log.close()
    # перезаписать pid file (runbook-совместимо)
    pid_file.write_text(str(proc.pid))

    body = wait_health(PILOT_BASE, ("HEALTHY", "DEGRADED"), 60)
    worker_comp = (body or {}).get("components", {}).get("WORKER")
    check("worker восстановлен: /health WORKER = OK", worker_comp == "OK",
          f"components={((body or {}).get('components') or {})}")


# ══════════════════════════════════════════════════════ 6. BACKLOG + TENANT ISOLATION

def part6_backlog_isolation() -> None:
    section("6. BACKLOG + TENANT ISOLATION: дренаж без зависания, org сохранён")
    orgs = db_rows("SELECT id FROM organizations")
    check("в pilot-BD есть организация", len(orgs) >= 1)
    org_a = orgs[0][0]
    org_b = f"p16-org-second-{int(time.time())}"

    con = sqlite3.connect(str(PILOT_DB), timeout=10)
    try:
        for i in range(20):
            for org in (org_a, org_b):
                con.execute(
                    "INSERT INTO outbox_events (id, organization_id, event_type,"
                    " aggregate_type, aggregate_id, payload, status, retry_count, created_at)"
                    " VALUES (?, ?, 'P16_BACKLOG', 'p16', ?, '{}', 'PENDING', 0, datetime('now'))",
                    (f"p16-bl-{org[:8]}-{i}", org, f"e-{i}"))
        con.commit()
    finally:
        con.close()

    drained = False
    deadline = time.time() + 90
    while time.time() < deadline:
        rows = db_rows("SELECT status, COUNT(*) FROM outbox_events WHERE"
                       " event_type='P16_BACKLOG' GROUP BY status")
        stat = {s: c for s, c in rows}
        if stat.get("PENDING", 0) == 0 and stat.get("PROCESSED", 0) == 40:
            drained = True
            break
        time.sleep(2)
    check("backlog: 40 событий PENDING → PROCESSED без зависания", drained,
          str(db_rows("SELECT status, COUNT(*) FROM outbox_events WHERE event_type='P16_BACKLOG' GROUP BY status")))

    orgs_of_events = {r[0] for r in db_rows(
        "SELECT DISTINCT organization_id FROM outbox_events WHERE event_type='P16_BACKLOG'")}
    check("tenant isolation: события обеих org обработаны под своими org",
          org_a in orgs_of_events and org_b in orgs_of_events and len(orgs_of_events) == 2,
          str(orgs_of_events))
    bad = db_rows("SELECT COUNT(*) FROM outbox_events WHERE event_type='P16_BACKLOG'"
                  " AND organization_id NOT IN (?, ?)", (org_a, org_b))[0][0]
    check("tenant isolation: нет cross-tenant записей", bad == 0, f"bad={bad}")


# ══════════════════════════════════════════════════════ 7. SINGLE-INSTANCE GUARD

def part7_single_instance() -> None:
    section("7. SINGLE-INSTANCE GUARD: второй воркер не стартует")
    proc = subprocess.run(
        ["/home/z/.venv/bin/python3", "-m", "app.workers.runner"],
        cwd=str(BACKEND_DIR), env={**PILOT_ENV}, capture_output=True, text=True, timeout=60)
    output = proc.stdout + proc.stderr
    check("второй воркер → RuntimeError WORKER_ALREADY_RUNNING (fail-fast)",
          proc.returncode != 0 and "WORKER_ALREADY_RUNNING" in output,
          f"rc={proc.returncode}, tail={output[-200:]}")


# ══════════════════════════════════════════════════════ 8. PILOT ACCEPTANCE TRACE

def part8_acceptance_trace() -> bool:
    section("8. PILOT ACCEPTANCE TRACE: полный путь CLIENT → CLOSURE + CHANGE")
    proc = subprocess.run(
        ["/home/z/.venv/bin/python3", "tests/p15_pilot_trace.py"],
        cwd=str(BACKEND_DIR),
        env={**PILOT_ENV, "MC_SMOKE_BASE": PILOT_API},
        capture_output=True, text=True, timeout=900)
    output = proc.stdout + proc.stderr
    ok = proc.returncode == 0 and "FULL CHAIN PASSED" in output
    check("полный пользовательский путь пройден (FULL CHAIN PASSED)", ok,
          output[-1500:] if not ok else "")
    if "RBAC-эскалации" in output or "escalation" in output.lower():
        escalations = [ln for ln in output.splitlines() if "эскалац" in ln.lower()]
        print(f"    [i] RBAC-эскалации в trace: {escalations[:3]}")
    return ok


# ══════════════════════════════════════════════════════ 9. DISK PRESSURE

PRESSURE_FILE = WORK / "pressure.bin"


def part9_disk_pressure() -> None:
    section("9. DISK PRESSURE: контролируемое заполнение → сигнал → восстановление")
    # снимок состояния до
    r = http("GET", f"{PILOT_BASE}/health")
    before_pct = (r.json().get("details", {}).get("STORAGE", {}) or {}).get("disk_pct", 0)
    print(f"    [i] диск до: {before_pct}% (порог CRITICAL пилот-инстанса = 85%)")

    # ACC-T7b (финальная приёмка): фиксированный порог 85% предполагал базовую
    # заполненность ~80% (эпоха W5). На опустевшем диске (50%) заполнение
    # 420 МБ порог не пересекало — сценарий не срабатывал без реального
    # давления. Порог пилот-инстанса задаётся ОТНОСИТЕЛЬНО фактической
    # заполненности среды: перезапуск с MC_DISK_CRITICAL_PCT = текущее + 2%.
    import shutil as _shutil
    total_bytes = _shutil.disk_usage(str(WORK)).total
    crit_pct = min(97, int(before_pct) + 2)
    fill_bytes = int(total_bytes * 0.03)  # ~3% диска — заведомо выше порога
    print(f"    [i] порог CRITICAL = {crit_pct}% (относительный), заполнение ~{fill_bytes // (1024*1024)} МБ")
    pilot("stop")
    rc, out = pilot("start", {"MC_DISK_CRITICAL_PCT": str(crit_pct)})
    check("pressure: пилот перезапущен с относительным порогом", rc == 0, out[-200:])

    # создаём контролируемое давление
    with open(PRESSURE_FILE, "wb") as f:
        chunk = b"\0" * (1024 * 1024)
        written = 0
        while written < fill_bytes:
            f.write(chunk)
            written += len(chunk)
    after_r = http("GET", f"{PILOT_BASE}/health")
    after_pct = (after_r.json().get("details", {}).get("STORAGE", {}) or {}).get("disk_pct", 0)
    print(f"    [i] диск после заполнения: {after_pct}%")

    # ждём тик планировщика (~60с) → health CRITICAL
    body = wait_health(PILOT_BASE, ("CRITICAL",), 150)
    check("pressure: /health → CRITICAL (заранее, не 100%→crash)",
          body is not None and (body.get("components", {}).get("STORAGE") == "CRITICAL"),
          str((body or {}).get("components")))

    # worker жив, DB usable
    r = http("GET", f"{PILOT_BASE}/live")
    check("pressure: backend/worker живы (live 200)", r.status_code == 200)

    # backup не молчит: полный бэкап создаётся и верифицируется
    script = (
        "from app.services import maintenance_service;"
        "r = maintenance_service.create_full_backup('pressure-test');"
        "print(r['dir'])")
    proc = subprocess.run(
        ["/home/z/.venv/bin/python3", "-c", script],
        cwd=str(BACKEND_DIR), env={**PILOT_ENV}, capture_output=True, text=True, timeout=300)
    check("pressure: backup не молчит (полный бэкап создан)", proc.returncode == 0,
          proc.stderr[-300:])
    backup_dir = proc.stdout.strip().splitlines()[-1] if proc.returncode == 0 else ""

    # уведомление пользователю (DISK) — observable
    # ACC-T7c (финальная приёмка): DISK-уведомление создаёт ПЕРИОДИЧЕСКИЙ тик
    # воркера (обновление SystemStatus disk + notify, шаг ≤60с), а /health
    # считает уровень живьём. Правильная проверка — дождаться тика, а не
    # требовать мгновенность сразу после появления CRITICAL в /health.
    notifications = 0
    deadline_notif = time.time() + 120
    while time.time() < deadline_notif:
        notifications = db_rows(
            "SELECT COUNT(*) FROM notifications WHERE type='DISK'")[0][0]
        if notifications >= 1:
            break
        time.sleep(5)
    check("pressure: ADMIN получает DISK-уведомление", notifications >= 1,
          f"disk_notifications={notifications}")

    # очистка давления
    PRESSURE_FILE.unlink(missing_ok=True)
    body = wait_health(PILOT_BASE, ("HEALTHY", "DEGRADED"), 150)
    check("pressure: после освобождения диска health восстановился (не CRITICAL)",
          body is not None, "still CRITICAL")

    # безопасная очистка: safe-list не трогает бизнес-документы
    tmp_old = PILOT_STORAGE.parent / "tmp_old_check"
    tmp_old.mkdir(exist_ok=True)
    victim = tmp_old / "old.tmp"
    victim.write_bytes(b"x" * 1024)
    old_ts = time.time() - 8 * 24 * 3600
    os.utime(victim, (old_ts, old_ts))
    doc_bytes_before = sum(
        f.stat().st_size for f in PILOT_STORAGE.rglob("*") if f.is_file())
    script2 = (
        "from app.services import storage_monitor;"
        f"print(storage_monitor.emergency_cleanup(temp_dir=r'{PILOT_STORAGE.parent / "tmp"}', "
        f"log_archive_dir=r'{Path("/tmp/p16_pilot") / "log-archive"}')['removed_total'])")
    proc2 = subprocess.run(
        ["/home/z/.venv/bin/python3", "-c", script2],
        cwd=str(BACKEND_DIR), env={**PILOT_ENV}, capture_output=True, text=True, timeout=60)
    doc_bytes_after = sum(
        f.stat().st_size for f in PILOT_STORAGE.rglob("*") if f.is_file())
    check("cleanup: emergency_cleanup выполняется", proc2.returncode == 0, proc2.stderr[-200:])
    check("cleanup: бизнес-документы НЕ тронуты (байты storage неизменны)",
          doc_bytes_before == doc_bytes_after,
          f"{doc_bytes_before} → {doc_bytes_after}")

    return backup_dir


# ══════════════════════════════════════════════════════ 10. FULL BACKUP + RESTORE

def part10_full_backup_restore(backup_dir: str) -> None:
    section("10. FULL BACKUP (DB+FILES) + ISOLATED RESTORE + boot копии")
    if not backup_dir:
        proc = subprocess.run(
            ["/home/z/.venv/bin/python3", "-c",
             "from app.services import maintenance_service;"
             "print(maintenance_service.create_full_backup('p16')['dir'])"],
            cwd=str(BACKEND_DIR), env={**PILOT_ENV}, capture_output=True, text=True, timeout=300)
        if proc.returncode != 0 or not proc.stdout.strip():
            # одна повторная попытка (гонка с живым воркером недопустима после timeout=30)
            time.sleep(5)
            proc = subprocess.run(
                ["/home/z/.venv/bin/python3", "-c",
                 "from app.services import maintenance_service;"
                 "print(maintenance_service.create_full_backup('p16')['dir'])"],
                cwd=str(BACKEND_DIR), env={**PILOT_ENV}, capture_output=True, text=True, timeout=300)
        backup_dir = proc.stdout.strip().splitlines()[-1] if proc.stdout.strip() else ""
        if proc.returncode != 0:
            print(f"    [i] backup subprocess stderr: {proc.stderr[-400:]}")
    check("полный бэкап существует", bool(backup_dir) and Path(backup_dir).exists(),
          backup_dir or proc.stderr[-200:])

    # verify: checksums + integrity + orphans
    proc = subprocess.run(
        ["/home/z/.venv/bin/python3", "-c",
         "import sys, json; from app.services import maintenance_service;"
         f"v = maintenance_service.verify_full_backup('{backup_dir}');"
         "print(json.dumps({k: v[k] for k in ('db_sha256_ok', 'tar_sha256_ok',"
         " 'integrity', 'file_count', 'orphan_files_count', 'orphan_db_records_count',"
         " 'problems')}))"],
        cwd=str(BACKEND_DIR), env={**PILOT_ENV}, capture_output=True, text=True, timeout=120)
    v = json.loads(proc.stdout.strip().splitlines()[-1]) if proc.returncode == 0 else {}
    check("verify: sha256 DB и FILES совпадают с манифестом",
          v.get("db_sha256_ok") is True and v.get("tar_sha256_ok") is True, str(v))
    check("verify: integrity ok", v.get("integrity") == "ok", str(v))
    check("verify: orphan DB records = 0", v.get("orphan_db_records_count") == 0,
          str((v.get("orphan_db_records") or [])[:5]))

    # restore в изолированную среду
    proc = subprocess.run(
        ["bash", "scripts/restore_full.sh", backup_dir, str(RESTORED)],
        cwd=str(BACKEND_DIR), env={**PILOT_ENV}, capture_output=True, text=True, timeout=300)
    check("restore_full.sh: изолированное восстановление DB+FILES → VERIFY OK",
          proc.returncode == 0 and "RESTORE VERIFY: OK" in proc.stdout,
          (proc.stdout + proc.stderr)[-400:])
    check("живые пути не тронуты (pilot DB на месте)",
          PILOT_DB.exists() and PILOT_STORAGE.exists())

    # boot восстановленной копии как самостоятельного инстанса
    restored_env = {
        **PILOT_ENV,
        "MC_PILOT_PORT": str(RESTORED_PORT),
        "DATABASE_URL": f"sqlite+aiosqlite:///{RESTORED / 'database.db'}",
        "MC_STORAGE_DIR": str(RESTORED / "storage"),
    }
    proc = subprocess.run(
        ["bash", "scripts/start_pilot.sh", "start"],
        cwd=str(BACKEND_DIR), env=restored_env, capture_output=True, text=True, timeout=180)
    check("boot восстановленной копии → exit 0", proc.returncode == 0,
          (proc.stdout + proc.stderr)[-500:] if proc.returncode != 0 else "")
    body = wait_health(RESTORED_BASE, ("HEALTHY", "DEGRADED"), 40)
    check("восстановленная копия: /health отвечает", body is not None)

    # бизнес-данные доступны: login → документы → файл
    r = http("POST", f"{RESTORED_BASE}/api/v1/auth/login",
             json={"email": OWNER_EMAIL, "password": OWNER_PASSWORD})
    token = r.json().get("data", {}).get("access_token", "") if r.status_code == 200 else ""
    check("восстановленная копия: auth работает (login)", bool(token),
          f"status={r.status_code}")
    if token:
        hdr = {"Authorization": f"Bearer {token}"}
        r = http("GET", f"{RESTORED_BASE}/api/v1/documents?page_size=50", headers=hdr)
        items = r.json().get("data", []) if r.status_code == 200 else []
        check("восстановленная копия: документы доступны (list)", len(items) >= 1,
              f"count={len(items)}")
        doc_id = items[0]["id"] if items else None
        if doc_id:
            r = http("GET", f"{RESTORED_BASE}/api/v1/documents/{doc_id}/download", headers=hdr)
            signed = (r.json().get("data", {}) or {}).get("url", "") if r.status_code == 200 else ""
            check("восстановленная копия: signed URL выдаётся (lineage жив)", bool(signed),
                  f"status={r.status_code}")
            if signed:
                r = http("GET", f"{RESTORED_BASE}{signed}")
                check("восстановленная копия: файл скачивается по signed URL (UI может открыть)",
                      r.status_code == 200 and len(r.content) > 0,
                      f"status={r.status_code}")
        else:
            check("восстановленная копия: signed URL выдаётся (lineage жив)", False,
                  "нет документа в списке")
        r = http("GET", f"{RESTORED_BASE}/api/v1/projects?page_size=5", headers=hdr)
        check("восстановленная копия: проекты доступны (Truth источники на месте)",
              r.status_code == 200)

    subprocess.run(["bash", "scripts/start_pilot.sh", "stop"],
                   cwd=str(BACKEND_DIR), env=restored_env, capture_output=True, timeout=120)


# ══════════════════════════════════════════════════════ 11. SECURITY NEGATIVE

def part11_security(ctx: dict) -> None:
    section("11. SECURITY NEGATIVE TEST (pilot instance)")
    token = ctx["token"]
    org_id = ctx["org_id"]
    hdr = {"Authorization": f"Bearer {token}"}

    # expired token
    import jwt as pyjwt

    expired = pyjwt.encode(
        {"sub": ctx["org_id"], "org": org_id, "typ": "access",
         "exp": int(time.time()) - 3600},
        JWT_SECRET, algorithm="HS256")
    r = http("GET", f"{PILOT_API}/projects", headers={"Authorization": f"Bearer {expired}"})
    check("expired token → 401", r.status_code == 401, f"status={r.status_code}")

    # wrong tenant: вторая организация не видит сущности первой
    r = http("POST", f"{PILOT_API}/auth/register", json={
        "email": f"other-{int(time.time())}@pilot16.ru", "password": "other-pass-2026",
        "first_name": "Чужая", "last_name": "Организация",
        "organization_name": "P16 Чужая ООО"})
    other_token = r.json()["data"]["access_token"] if r.status_code == 200 else ""
    if other_token:
        r = http("GET", f"{PILOT_API}/clients", headers={"Authorization": f"Bearer {other_token}"})
        other_clients = r.json().get("data", []) if r.status_code == 200 else []
        check("wrong tenant: чужая организация не видит клиентов пилота",
              all(c.get("organization_id") != org_id for c in other_clients),
              f"leaked={sum(1 for c in other_clients if c.get('organization_id') == org_id)}")
    else:
        check("wrong tenant: чужая организация не видит клиентов пилота", False,
              "register failed")

    # insufficient role: SALES не может управлять пользователями (admin.users)
    r = http("GET", f"{PILOT_API}/roles", headers=hdr)
    roles_raw = r.json()
    if isinstance(roles_raw, list):
        roles = roles_raw
    else:
        data = roles_raw.get("data", [])
        roles = data if isinstance(data, list) else (data.get("items") or [])
    sales_role = next((x["id"] for x in roles if "SALES" in (x.get("code") or x.get("name", "")).upper()), None)
    if sales_role:
        r = http("POST", f"{PILOT_API}/users", headers=hdr, json={
            "username": f"sales.neg{int(time.time()) % 100000}", "password": "sales-pass-2026",
            "first_name": "Сейлз", "last_name": "Негатив", "role_id": sales_role})
        if r.status_code in (200, 201):
            body_u = r.json()["data"]
            r2 = http("POST", f"{PILOT_API}/auth/employee-login", json={
                "company_code": ctx.get("org_code", ""),
                "login": body_u["username"], "password": "sales-pass-2026"})
            stoken = r2.json().get("data", {}).get("access_token", "")
        else:
            stoken = ""
    else:
        stoken = ""
    if stoken:
        r = http("POST", f"{PILOT_API}/users", headers={"Authorization": f"Bearer {stoken}"},
                 json={"username": "escalation-attempt", "password": "x-pass-2026",
                       "first_name": "Э", "last_name": "Н"})
        check("insufficient role: SALES создание пользователя (admin.users) → 403",
              r.status_code == 403, f"status={r.status_code}")
    else:
        check("insufficient role: SALES создание пользователя (admin.users) → 403", False,
              "sales employee token не получен")

    # invalid file: исполняемый контент
    r = http("POST", f"{PILOT_API}/documents/upload", headers=hdr,
             files={"file": ("evil.exe", b"MZ" + b"\x90" * 64, "application/octet-stream")})
    check("invalid file: исполняемый (MZ) → 422", r.status_code == 422,
          f"status={r.status_code}")

    # oversized file (> MC_UPLOAD_MAX_BYTES = 1 МБ)
    big = b"A" * (1024 * 1024 + 4096)
    r = http("POST", f"{PILOT_API}/documents/upload", headers=hdr,
             files={"file": ("big.bin", big, "application/octet-stream")})
    check("oversized file → 422 (лимит конфигурируем, enforced)",
          r.status_code == 422, f"status={r.status_code}")

    # revoked refresh: login → logout → refresh 401
    r = http("POST", f"{PILOT_API}/auth/login",
             json={"email": OWNER_EMAIL, "password": OWNER_PASSWORD})
    refresh = r.json().get("data", {}).get("refresh_token", "")
    if refresh:
        http("POST", f"{PILOT_API}/auth/logout", json={"refresh_token": refresh}, headers=hdr)
        r = http("POST", f"{PILOT_API}/auth/refresh", json={"refresh_token": refresh})
        check("revoked token: refresh после logout → 401", r.status_code == 401,
              f"status={r.status_code}")
    else:
        check("revoked token: refresh после logout → 401", False, "no refresh_token in login response")


# ══════════════════════════════════════════════════════ MAIN

def main() -> int:
    t0 = time.time()
    trace_ok = False
    print("P1.6 PILOT READINESS — консолидированная регрессия (без процентов)")
    try:
        part1_fail_fast()
        part2_entrypoint_gates()
        ctx = part3_fresh_boot()
        part4_restart()
        part5_worker_crash()
        part6_backlog_isolation()
        part7_single_instance()
        trace_ok = part8_acceptance_trace()
        part9_disk_pressure()
        part10_full_backup_restore("")
        part11_security(ctx)
    except Exception as exc:  # noqa: BLE001
        import traceback

        traceback.print_exc()
        CHECKS.append(("сценарий завершился без исключения", False, str(exc)[:300]))
    finally:
        # прибираем pilot-инстансы (не demo!)
        pilot("stop")
        subprocess.run(["bash", "scripts/start_pilot.sh", "stop"],
                       cwd=str(BACKEND_DIR),
                       env={**PILOT_ENV, "MC_PILOT_PORT": str(RESTORED_PORT)},
                       capture_output=True, timeout=120)

    failed = [c for c in CHECKS if not c[1]]
    print("\n" + "=" * 74)
    for name, ok, detail in CHECKS:
        if not ok:
            print(f"  FAILED: {name}" + (f" — {detail}" if detail else ""))
    print("=" * 74)
    print(f"ИТОГО P1.6: {len(CHECKS) - len(failed)}/{len(CHECKS)} проверок PASSED,"
          f" failed={len(failed)}, время={time.time() - t0:.0f}s,"
          f" acceptance_trace={'PASSED' if trace_ok else 'FAILED'}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
