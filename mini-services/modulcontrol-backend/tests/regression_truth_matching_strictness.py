#!/usr/bin/env python3
"""ACTIVATION §3A/§3B — изолированная регрессия строгости связывания позиций
и межпроцессной записи снимков Project Truth.

Сценарии:
  A. ДВЕ РАЗНЫЕ позиции с ОДИНАКОВЫМ описанием и ОДИНАКОВОЙ ценой (без
     equipment_id и артикула) + позиция закупки с тем же описанием:
     - строки спецификации НЕ склеиваются (совпадение описания/цены — не
       доказательство тождества, ACTIVATION §3A);
     - match_basis = UNMATCHED у всех безустойчивых строк;
     - DESCRIPTION_FALLBACK нигде не returned (основа удалена);
     - строка закупки НЕ приписывается к строкам спецификации (lineage этапов
       не смешивается; ordered не влияет на agreed-строки).
  B. Связка по артикулу (PART_NUMBER) сохраняется: одинаковый part_number —
     одна позиция (pn-ключ), разные артикулы — разные строки.
  C. МЕЖПРОЦЕСНАЯ запись снимков: два ОТДЕЛЬНЫХ python-процесса (независимые
     реестры per-project asyncio.Lock) одновременно фиксируют снимки разных
     состояний в одну БД:
     - UNIQUE-индекс (organization_id, project_id, snapshot_version) создан
       штатным startup-механизмом (проверка наличия в схеме);
     - дубль версии невозможен, каждое состояние зафиксировано ровно один раз
       (IntegrityError → rollback → ретрай).

ИЗОЛЯЦИЯ: isolated_backend (временная SQLite-БД во временном каталоге).
Рабочая БД, живой backend :3010 и постоянная SMOKE-организация не используются.

Запуск: /home/z/.venv/bin/python3 tests/run_isolated.py tests/regression_truth_matching_strictness.py
"""
from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import datetime as dt
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR / "tests" / "smoke"))
sys.path.insert(0, str(BACKEND_DIR))

MC_BASE = os.environ.get("MC_SMOKE_BASE", "")
MC_DB = os.environ.get("MC_DB_PATH", "")
STANDALONE = not (MC_BASE and MC_DB)

if STANDALONE:
    from isolated_backend import isolated_backend  # noqa: E402

Api = None  # type: ignore[assignment]

TAG = f"TS-{dt.datetime.now():%H%M%S%f}"
failures: list[str] = []


def check(name: str, passed: bool, detail: str = "") -> bool:
    mark = "PASS" if passed else "FAIL"
    print(f"    [{mark}] {name}" + (f" — {detail}" if detail and not passed else ""))
    if not passed:
        failures.append(f"{name} :: {detail}")
    return passed


def register(api, email: str, org: str) -> str:
    token = None
    st, body = api.try_req("POST", "/auth/register", {
        "email": email, "password": "strictness-pass-1", "first_name": "TS",
        "last_name": "Контур", "organization_name": org})
    if st == 200:
        token = body["data"]["access_token"]
    elif st == 409:
        st2, body2 = api.try_req("POST", "/auth/login",
                                 {"email": email, "password": "strictness-pass-1"})
        if st2 != 200:
            raise RuntimeError(f"register/login {email} не удался: {st}/{st2}")
        token = body2["data"]["access_token"]
    else:
        raise RuntimeError(f"register {email} не удался: {st} {str(body)[:200]}")
    api.http.headers["Authorization"] = f"Bearer {token}"
    return token


# ---------------------------------------------------------------------------
# A. Две разные позиции с одинаковым описанием и ценой
# ---------------------------------------------------------------------------

def scenario_same_description(api, prj_id: str) -> dict:
    print("\n▶ A. Две позиции с одинаковым описанием и ценой — НЕ склеиваются (нет эвристики)")
    name = f"{TAG} Кабель ВВГнг 3х2,5"
    spec = api.data("POST", "/specifications", {
        "project_id": prj_id, "name": f"{TAG} Спецификация A"})
    ver = api.data("POST", f"/projects/{prj_id}/specifications", {
        "specification_id": spec["id"],
        "items": [
            {"name": name, "quantity": 3, "unit": "м", "unit_price": 500},   # позиция 1
            {"name": name, "quantity": 5, "unit": "м", "unit_price": 500},   # позиция 2 (та же опись/цена!)
        ]})
    api.data("POST", f"/specification-versions/{ver['version_id']}/approve")

    # Позиция закупки с equipment_id, имя которого СОВПАДАЕТ с описанием позиций
    # спецификации: без устойчивой связи со строками спеки (у спеки нет eq/pn)
    # приписка запрещена.
    eq = api.data("POST", "/equipment", {"name": name, "unit": "м"})
    sup = api.data("POST", "/suppliers", {"name": f"{TAG} Поставщик"})
    pr = api.data("POST", "/procurement-requests", {"project_id": prj_id})
    api.data("POST", f"/procurement-requests/{pr['id']}/items",
             {"equipment_id": eq["id"], "quantity": 7})
    api.data("PATCH", f"/procurement-requests/{pr['id']}", {"status": "IN_REVIEW"})
    api.data("PATCH", f"/procurement-requests/{pr['id']}", {"status": "APPROVED"})
    api.data("POST", f"/procurement-requests/{pr['id']}/place-order", {
        "supplier_id": sup["id"],
        "expected_delivery_date": (dt.date.today() + dt.timedelta(days=10)).isoformat()})

    truth = api.data("GET", f"/projects/{prj_id}/truth")
    lines = truth.get("lines") or []
    spec_lines = [l for l in lines
                  if any(s.get("stage") == "SPECIFICATION" for s in (l.get("lineage") or []))]
    po_lines = [l for l in lines
                if any(s.get("stage") == "PURCHASE_ORDER" for s in (l.get("lineage") or []))]

    check("две одинаковые (описание+цена) позиции спецификации НЕ склеены (2 строки)",
          len(spec_lines) == 2, f"spec_lines={len(spec_lines)}, all={len(lines)}")
    check("agreed по каждой позиции отдельный (3 и 5, не 8)",
          sorted(l["agreed"] for l in spec_lines) == [3.0, 5.0],
          f"agreed={sorted(l['agreed'] for l in spec_lines)}")
    check("ни одна строка не помечена DESCRIPTION_FALLBACK (основа удалена)",
          all(l.get("match_basis") != "DESCRIPTION_FALLBACK" for l in lines),
          f"bases={[l.get('match_basis') for l in lines]}")
    check("обе безустойчивые строки честно UNMATCHED",
          len(spec_lines) == 2 and all(l.get("match_basis") == "UNMATCHED" for l in spec_lines),
          f"bases={[l.get('match_basis') for l in spec_lines]}")
    check("строка закупки существует и не смешана со спецификацией (lineage только PO)",
          len(po_lines) == 1
          and {s.get("stage") for s in po_lines[0].get("lineage") or []} == {"PURCHASE_ORDER"},
          f"po_lines={len(po_lines)}, stages={[s.get('stage') for s in (po_lines[0].get('lineage') or [])] if po_lines else []}")
    check("закупка (7 шт) не приписана к строкам спецификации (ordered не попал в agreed)",
          len(po_lines) == 1 and po_lines[0].get("ordered") == 7.0
          and all(l["agreed"] in (3.0, 5.0) for l in spec_lines),
          f"ordered={po_lines[0].get('ordered') if po_lines else None}")
    return {"spec": spec, "ver": ver, "eq": eq, "truth": truth}


# ---------------------------------------------------------------------------
# B. Связка по артикулу сохраняется
# ---------------------------------------------------------------------------

def scenario_part_number(api, prj_id: str) -> dict:
    print("\n▶ B. PART_NUMBER — уникальный артикул связывает, разные артикулы раздельны")
    spec = api.data("POST", "/specifications", {
        "project_id": prj_id, "name": f"{TAG} Спецификация B"})
    ver = api.data("POST", f"/projects/{prj_id}/specifications", {
        "specification_id": spec["id"],
        "items": [
            {"name": f"{TAG} Реле K1 (партия 1)", "part_number": "PN-777",
             "quantity": 2, "unit": "шт", "unit_price": 300},
            {"name": f"{TAG} Реле K1 (партия 2)", "part_number": "PN-777",
             "quantity": 4, "unit": "шт", "unit_price": 300},
            {"name": f"{TAG} Реле K2", "part_number": "PN-888",
             "quantity": 1, "unit": "шт", "unit_price": 400},
        ]})
    api.data("POST", f"/specification-versions/{ver['version_id']}/approve")

    truth = api.data("GET", f"/projects/{prj_id}/truth")
    lines = truth.get("lines") or []
    pn777 = [l for l in lines if l.get("key") == "pn:pn-777"]
    pn888 = [l for l in lines if l.get("key") == "pn:pn-888"]
    check("позиции с одним артикулом PN-777 связаны в одну строку (agreed=6)",
          len(pn777) == 1 and pn777[0]["agreed"] == 6.0,
          f"pn777={[(l['agreed'], l.get('match_basis')) for l in pn777]}")
    check("связка по артикулу помечена PART_NUMBER",
          len(pn777) == 1 and pn777[0].get("match_basis") == "PART_NUMBER")
    check("другой артикул PN-888 — отдельная строка (agreed=1)",
          len(pn888) == 1 and pn888[0]["agreed"] == 1.0,
          f"pn888={[(l['agreed'], l.get('match_basis')) for l in pn888]}")
    return {"truth": truth}


# ---------------------------------------------------------------------------
# C. Межпроцессная запись снимков (два отдельных процесса, настоящая гонка)
# ---------------------------------------------------------------------------

def scenario_race(api, prj_id: str, org_id: str, db_path: str) -> dict:
    print("\n▶ C. Межпроцессная запись снимков: UNIQUE-индекс + ретрай (2 процесса)")

    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    idx = con.execute(
        "SELECT name FROM sqlite_master WHERE type='index' AND name='ux_truth_snapshots_org_project_version'"
    ).fetchone()
    con.close()
    check("UNIQUE-индекс (org, project, version) создан штатным startup-механизмом",
          idx is not None, f"index={idx}")

    rdv_dir = str(Path(db_path).parent / "race-rdv")
    os.makedirs(rdv_dir, exist_ok=True)
    rdv_file = Path(rdv_dir) / "ready.txt"
    if rdv_file.exists():
        rdv_file.unlink()

    worker = BACKEND_DIR / "tests" / "_snapshot_race_worker.py"
    env = os.environ.copy()
    env["DATABASE_URL"] = f"sqlite+aiosqlite:///{db_path}"
    env.pop("MC_DATABASE_URL", None)
    procs = [
        subprocess.Popen(
            [sys.executable, str(worker), prj_id, org_id, variant, rdv_dir],
            cwd=str(BACKEND_DIR), env=env,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        for variant in ("A", "B")
    ]
    outs = [p.communicate(timeout=120) for p in procs]
    for i, p in enumerate(procs):
        if p.returncode != 0:
            print(f"    stderr[{i}]: {outs[i][1][-500:]}")
    check("оба воркера завершились успешно",
          all(p.returncode == 0 for p in procs),
          f"codes={[p.returncode for p in procs]}")

    results = []
    for out, _err in outs:
        for line in out.splitlines():
            if line.startswith("RACE_RESULT"):
                kv = dict(p.split("=", 1) for p in line.removeprefix("RACE_RESULT").split())
                results.append(kv)
    check("получены результаты обоих процессов", len(results) == 2,
          f"results={results}")

    con = sqlite3.connect(db_path)
    rows = con.execute(
        "SELECT snapshot_version, COUNT(*) c FROM project_truth_snapshots "
        "WHERE project_id=? GROUP BY snapshot_version HAVING c > 1", (prj_id,)).fetchall()
    versions = sorted(v[0] for v in con.execute(
        "SELECT snapshot_version FROM project_truth_snapshots WHERE project_id=?", (prj_id,)))
    fps = {r[0] for r in con.execute(
        "SELECT snapshot->'$.fingerprint' FROM project_truth_snapshots WHERE project_id=?", (prj_id,))}
    total = con.execute(
        "SELECT COUNT(*) FROM project_truth_snapshots WHERE project_id=?", (prj_id,)).fetchone()[0]
    con.close()

    check("дублей версий нет (UNIQUE-индекс: гонка разрешена БД)",
          not rows, f"dup_versions={rows}")
    check("версии уникальны и последовательны ({1, 2})",
          versions == [1, 2], f"versions={versions}")
    check("оба состояния зафиксированы (2 снимка, 2 разных отпечатка)",
          total == 2 and len(fps) == 2, f"total={total}, fingerprints={len(fps)}")
    return {"results": results, "versions": versions}


# ---------------------------------------------------------------------------

def run_suite(api, db_path: str) -> None:
    # A: одинаковые описание+цена — НЕ тождество (свой проект: truth выбирает
    # одну утверждённую спецификацию проекта — сценарии не должны делить проект)
    prj_a = api.data("POST", "/projects", {"name": f"{TAG} Проект строгой связки A"})
    prj_b = api.data("POST", "/projects", {"name": f"{TAG} Проект артикулов B"})
    prj_race = api.data("POST", "/projects", {"name": f"{TAG} Проект гонки снимков"})
    me = api.data("GET", "/auth/me")
    org_id = (me.get("organization") or {}).get("id")

    scenario_same_description(api, prj_a["id"])
    scenario_part_number(api, prj_b["id"])
    scenario_race(api, prj_race["id"], org_id, db_path)


def main() -> int:
    print(f"TRUTH MATCHING STRICTNESS regression · tag={TAG}")
    print(f"Изоляция: {'автономный isolated_backend' if STANDALONE else 'run_isolated.py контур'}")
    print("Рабочая БД и живой backend :3010 не используются (ACTIVATION §5).")
    if STANDALONE:
        with isolated_backend() as mc:
            os.environ["MC_SMOKE_BASE"] = mc.base
            os.environ["MC_DB_PATH"] = mc.db_path
            api = _bootstrap_api()
            register(api, f"{TAG}@ts.example.com", f"{TAG} Org")
            run_suite(api, mc.db_path)
    else:
        api = _bootstrap_api()
        register(api, f"{TAG}@ts.example.com", f"{TAG} Org")
        run_suite(api, MC_DB)
    print("\n" + "=" * 72)
    for f in failures:
        print(f"  FAILED: {f}")
    print("=" * 72)
    print(f"ИТОГО STRICTNESS: {'ВСЕ ПРОВЕРКИ PASSED' if not failures else f'FAILED={len(failures)}'}")
    return 1 if failures else 0


def _bootstrap_api():
    """Инициализация Api после установки MC_SMOKE_BASE (ленивый импорт smoke_common)."""
    global Api
    if Api is None:
        from smoke_common import Api as _Api  # noqa: PLC0415
        Api = _Api
    return Api()


if __name__ == "__main__":
    raise SystemExit(main())
