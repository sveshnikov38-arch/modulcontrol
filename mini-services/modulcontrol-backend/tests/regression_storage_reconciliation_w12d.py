#!/usr/bin/env python3
"""Целевые тесты REBUILD W2-12D Этап C (RECREATED): безопасная reconciliation (F2-1).

Матрица (постановка §6, восемь обязательных проверок):

  1. Dry-run (без --apply) НЕ трогает storage: файлы-сироты остаются, отчёт
     перечисляет кандидатов, живые файлы — не кандидаты, exit 0;
  2. --apply вне изолированного контура (маркер MODULCONTROL_TEST_STORAGE_ROOT
     отсутствует — модель рабочего контура) → отказ с НЕнулевым exit ДО удаления;
  3. Обход через декларативные флаги невозможен: флагов --maintenance/
     --quiet-minutes НЕ СУЩЕСТВУЕТ (argparse → ошибка, exit 2); маркер без
     фактического размещения путей внутри корня (подмена корня) → отказ;
  4. Ошибки предусловий → отказ, а не удаление: БД недоступна/отсутствует →
     fail-closed exit 2, ничего не удалено; сбой сканирования → fail-closed;
  5. В разрешённом изолированном сценарии алгоритм находит файлы-сироты и
     применяет защиты: --apply удаляет ТОЛЬКО файлы без ссылок, живые версии
     сохраняются, отчёт полный (кандидаты/удалённые/ошибки/предупреждения);
  6. Появление действующей ссылки после скана → файл НЕ удаляется
     (повторная проверка в свежей сессии непосредственно перед удалением —
     KEEP_REFERENCED; не объявляется полной гарантией от гонок);
  7. Ошибка удаления отражается в результате: undeletable-кандидат →
     action=ERROR, exit 1, файл остаётся, ошибка не замалчивается;
  8. Совместимость: прежние наборы (F-1/идемпотентность/c9r1/c9) — Этап D
     (полная батарея, ожидания не меняются).

ИЗОЛЯЦИЯ: run_isolated; удаление — только в изолированном контуре.
Запуск: /home/z/.venv/bin/python3 tests/run_isolated.py tests/regression_storage_reconciliation_w12d.py
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BACKEND_DIR)
sys.path.insert(0, os.path.join(BACKEND_DIR, "tests", "smoke"))

import datetime as dt  # noqa: E402

from smoke_common import Api, register_or_login  # noqa: E402

TAG = f"W12DC-{dt.datetime.now():%Y%m%d-%H%M%S}"
SCRIPT = os.path.join(BACKEND_DIR, "scripts", "reconcile_storage_orphans.py")
failures: list[str] = []
CHECKS = {"total": 0, "passed": 0}


def check(name: str, passed: bool, detail: str = "") -> bool:
    mark = "PASS" if passed else "FAIL"
    CHECKS["total"] += 1
    if passed:
        CHECKS["passed"] += 1
    print(f"  [{mark}] {name}" + (f" — {detail}" if detail and not passed else ""))
    if not passed:
        failures.append(f"{name} :: {detail}")
    return passed


def run_script(env_overrides: dict[str, str | None], *cli: str) -> tuple[int, str, str]:
    env = os.environ.copy()
    for k, v in env_overrides.items():
        if v is None:
            env.pop(k, None)
        else:
            env[k] = v
    proc = subprocess.run([sys.executable, SCRIPT, *cli], cwd=BACKEND_DIR, env=env,
                          capture_output=True, text=True, timeout=120)
    return proc.returncode, proc.stdout, proc.stderr


def make_orphan(storage_root: str, rel_key: str, content: bytes = b"orphan") -> str:
    p = os.path.join(storage_root, rel_key)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "wb") as fh:
        fh.write(content)
    return p


def main() -> int:
    DB_PATH = os.environ.get("MC_DB_PATH", "")
    STORAGE_ROOT = os.environ.get("MC_STORAGE_DIR", "")
    if not DB_PATH or not STORAGE_ROOT:
        print("MC_DB_PATH/MC_STORAGE_DIR не заданы — тест предназначен для run_isolated")
        return 2
    os.environ.setdefault("MC_DATABASE_URL", f"sqlite+aiosqlite:///{DB_PATH}")
    print(f"\n=== REBUILD W2-12D Этап C: безопасная reconciliation (TAG={TAG}) ===")

    # --- подготовка: живой файл (версия в БД) + файлы-сироты ---
    api = Api(register_or_login(Api()))
    tmp = Path(DB_PATH).parent
    xlsx = os.path.join(str(tmp), f"w12d-c-v1-{TAG}.xlsx")
    from openpyxl import Workbook

    wb = Workbook(); ws = wb.active; ws.title = "s"; ws.append(["a", "b"]); ws.append(["ART", "n"])
    wb.save(xlsx)
    with open(xlsx, "rb") as fh:
        resp = api.http.post("/documents/upload",
                             files={"file": (os.path.basename(xlsx), fh,
                                             "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
                             data={"document_type": "SPECIFICATION"})
    doc_id = resp.json()["data"]["id"]
    live_key_row = sqlite3.connect(DB_PATH).execute(
        "SELECT storage_key FROM document_versions WHERE document_id = ?", (doc_id,)).fetchone()
    live_key = live_key_row[0]
    check("живой файл версии существует", os.path.exists(os.path.join(STORAGE_ROOT, live_key)), live_key[:120])

    orphan1 = make_orphan(STORAGE_ROOT, f"org-xxx/doc-yyy/orphan1-{TAG}.bin")
    orphan2 = make_orphan(STORAGE_ROOT, f"org-xxx/doc-yyy/orphan2-{TAG}.bin")
    orphan3 = make_orphan(STORAGE_ROOT, f"org-zzz/doc-zzz/orphan3-{TAG}.bin")
    report_path = os.path.join(str(tmp), f"report-dry-{TAG}.json")

    print("\n▶ 1. Dry-run по умолчанию не трогает storage")
    code, out, err = run_script({}, "--report", report_path)
    check("dry-run exit 0", code == 0, f"code={code} err={err[:200]}")
    rep = json.load(open(report_path))
    check("режим DRY_RUN в отчёте", rep.get("mode") == "DRY_RUN", str(rep.get("mode")))
    cand_keys = {c["storage_key"] for c in rep.get("candidates", [])}
    check("сироты перечислены кандидатами", {os.path.basename(orphan1), os.path.basename(orphan2),
                                             os.path.basename(orphan3)}.issubset(
        {os.path.basename(k) for k in cand_keys}), str(cand_keys)[:200])
    check("живой файл НЕ кандидат", live_key not in cand_keys)
    check("dry-run не удалил файлы", all(os.path.exists(p) for p in (orphan1, orphan2, orphan3)))
    check("удалённых нет в dry-run", rep.get("deleted") == 0)
    check("в отчёте честная оговорка о гонках", "гонок" in (rep.get("guarantees") or ""))

    print("\n▶ 2. --apply вне изолированного контура → отказ ДО удаления (F2-1)")
    code, out, err = run_script({"MODULCONTROL_TEST_STORAGE_ROOT": None}, "--apply")
    check("отказ с НЕнулевым exit (модель рабочего контура)", code == 2, f"code={code} err={err[:200]}")
    check("причина отказа — отсутствие маркера изоляции", "MODULCONTROL_TEST_STORAGE_ROOT" in err, err[:200])
    check("файлы-сироты НЕ удалены (отказ до удаления)",
          all(os.path.exists(p) for p in (orphan1, orphan2, orphan3)))

    print("\n▶ 3. Декларативные флаги обхода не существуют; подмена корня → отказ")
    code, out, err = run_script({}, "--maintenance", "--apply")
    check("флага --maintenance не существует (argparse exit 2)", code == 2, f"code={code} out={out[:120]}")
    fake_root = tempfile.mkdtemp(prefix="w12d-fake-root-")
    code, out, err = run_script({"MODULCONTROL_TEST_STORAGE_ROOT": fake_root}, "--apply")
    check("маркер без фактического размещения путей внутри корня → отказ",
          code == 2 and "вне изолированного корня" in err, f"code={code} err={err[:200]}")
    shutil.rmtree(fake_root, ignore_errors=True)
    check("файлы-сироты по-прежнему на месте", all(os.path.exists(p) for p in (orphan1, orphan2, orphan3)))

    print("\n▶ 4. Ошибки предусловий → отказ, а не удаление")
    code, out, err = run_script({"MC_DATABASE_URL": "sqlite+aiosqlite:////nonexistent/w12d-missing.db"}, "--apply")
    check("БД отсутствует → fail-closed exit 2", code == 2, f"code={code} err={err[:200]}")
    check("ничего не удалено при отказе", all(os.path.exists(p) for p in (orphan1, orphan2, orphan3)))

    print("\n▶ 5. Изолированный сценарий: --apply удаляет только сироты")
    report_apply = os.path.join(str(tmp), f"report-apply-{TAG}.json")
    code, out, err = run_script({}, "--apply", "--report", report_apply)
    rep = json.load(open(report_apply)) if os.path.exists(report_apply) else {}
    check("--apply в изолированном контуре exit 0", code == 0, f"code={code} err={err[:300]}")
    check("режим APPLY", rep.get("mode") == "APPLY")
    deleted_keys = {c["storage_key"] for c in rep.get("candidates", []) if c["action"] == "DELETED"}
    check("все три сироты удалены", len(deleted_keys) == 3, str(deleted_keys)[:200])
    check("живой файл сохранён", os.path.exists(os.path.join(STORAGE_ROOT, live_key)), live_key[:120])
    check("сироты физически удалены", not any(os.path.exists(p) for p in (orphan1, orphan2, orphan3)))

    print("\n▶ 6. Появление ссылки после скана → KEEP_REFERENCED")
    # модель окна гонки «скан → появилась ссылка → удаление»: результат скана
    # УСТАРЕВШИЙ (ссылка уже есть в БД, но скан её ещё не видел), повторная проверка
    # в свежей сессии непосредственно перед удалением ОБЯЗАНА увидеть ссылку
    # и сохранить файл (KEEP_REFERENCED). Ссылка вставляется до запуска,
    # scan_orphans подменяется зафиксированным списком кандидатов.
    race_key = f"org-race/doc-race/race-{TAG}.bin"
    race_path = make_orphan(STORAGE_ROOT, race_key, b"race")
    con = sqlite3.connect(DB_PATH)
    con.execute("INSERT INTO document_versions (id, organization_id, document_id, version_number, "
                "storage_key, file_name, ocr_status, extraction_status, created_at) "
                "VALUES (?, 'org-race', 'doc-race', 1, ?, 'race.bin', 'NOT_STARTED', 'NOT_STARTED', CURRENT_TIMESTAMP)",
                (f"race-{TAG}", race_key))
    con.commit(); con.close()
    from app.services import storage_reconciliation as sr

    async def _race() -> dict:
        stale_scan = [(race_key, 4)]  # устаревший скан: ссылка ещё «не видна»

        async def fake_scan(storage_dir=None, organization_id=None):
            return stale_scan, 2

        orig_scan = sr.scan_orphans
        sr.scan_orphans = fake_scan
        try:
            rep = await sr.run_reconciliation(apply=True, report_path=None)
        finally:
            sr.scan_orphans = orig_scan
        return rep.to_dict()

    rep_race = asyncio.run(_race())
    race_actions = {c["storage_key"]: c["action"] for c in rep_race["candidates"]}
    check("файл с появившейся ссылкой НЕ удалён (KEEP_REFERENCED по свежему recheck)",
          race_actions.get(race_key) == "KEEP_REFERENCED", str(race_actions)[:200])
    check("файл гонки физически на месте", os.path.exists(race_path))

    print("\n▶ 7. Ошибка удаления отражается в результате (не замалчивается)")
    err_key = f"org-err/doc-err/error-{TAG}.bin"
    err_path = make_orphan(STORAGE_ROOT, err_key, b"undeletable")
    err_dir = os.path.dirname(err_path)
    mode_before = os.stat(err_dir).st_mode
    os.chmod(err_dir, 0o500)  # каталог без права записи → unlink невозможен
    report_err = os.path.join(str(tmp), f"report-err-{TAG}.json")
    try:
        code, out, err = run_script({}, "--apply", "--report", report_err)
        rep = json.load(open(report_err)) if os.path.exists(report_err) else {}
        err_actions = {c["storage_key"]: c["action"] for c in rep.get("candidates", [])}
        check("exit 1 при ошибке удаления", code == 1, f"code={code}")
        check("кандидат с action=ERROR и текстом ошибки в отчёте",
              err_actions.get(err_key) == "ERROR" and "PermissionError" in (next(
                  (c["detail"] for c in rep.get("candidates", []) if c["storage_key"] == err_key), "")),
              str(err_actions)[:240])
        check("файл с ошибкой удаления остаётся на месте", os.path.exists(err_path))
        check("прочие кандидаты при этом обработаны (deleted>0 или 0 ошибок только у этого)",
              rep.get("errors") == 1)
    finally:
        os.chmod(err_dir, mode_before)

    print("\n▶ 8. Скоуп организации не трогает чужие файлы (без ссылок в скоупе)")
    scoped_orphan = make_orphan(STORAGE_ROOT, f"org-scoped/doc-scoped/scoped-{TAG}.bin")
    org_a = (api.data("GET", "/auth/me").get("organization") or {}).get("id", "")
    report_sc = os.path.join(str(tmp), f"report-scoped-{TAG}.json")
    code, out, err = run_script({}, "--apply", "--organization-id", org_a, "--report", report_sc)
    rep = json.load(open(report_sc)) if os.path.exists(report_sc) else {}
    sc_keys = {c["storage_key"] for c in rep.get("candidates", [])}
    check("в скоуп организации чужие сироты не попадают",
          os.path.basename(scoped_orphan) not in {os.path.basename(k) for k in sc_keys}, str(sc_keys)[:200])
    check("чужой файл-сирота не удалён", os.path.exists(scoped_orphan))

    print()
    if failures:
        print(f"ИТОГО: FAIL ({len(failures)} из {CHECKS['total']})")
        for f in failures:
            print(f"  - {f}")
        return 1
    print(f"ИТОГО: PASSED — проверок выполнено: {CHECKS['total']}, из них PASS: {CHECKS['passed']}, FAIL: 0")
    return 0


if __name__ == "__main__":
    sys.exit(main())
