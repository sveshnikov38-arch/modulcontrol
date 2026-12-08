#!/usr/bin/env python3
"""MODULCONTROL — PERSISTENCE HARDENING R2 (Этапы 3-4): тесты auto-kit scheduler и retention.

Сценарии (ТЗ §5.2-5.3, Этап 4):
  S1  успешное создание полного kit через run_auto_kit_once (изолированная среда);
  S2  повторный запуск в тот же UTC-день НЕ создаёт дубль (state на durable);
  S3  два одновременных запуска — flock: второй SKIPPED, конфликтных комплектов нет;
  S4  ретрай-политика: провал → cooldown до повтора; исчерпание попыток за сутки;
  S5  durable недоступен → DURABLE_OFFSITE_UNAVAILABLE (никакой сборки);
  S6  disabled → KIT_DISABLED;
  S7  статус: до первого kit — KIT_STALE; после успеха — KIT_OK (STALE→OK переход);
  S8  провал новой сборки НЕ оставляет старый KIT_OK как текущий статус;
  S9  state переживает «рестарт» (новая загрузка модуля/перечитывание state-файла);
  R1  retention: без verified нового kit ничего не удаляется;
  R2  retention: старые авто-поколения сверх keep удаляются, ручные/чужие каталоги
      (в т.ч. checkpoints-стиль) внутри auto_dir не трогаются;
  R3  retention: единственное поколение защищено (защита единственного источника);
  R4  retention: поколение, чья принадлежность авто-ротации неочевидна, не удаляется.

Только изолированные фикстуры (временные git-репо/БД/storage/auto-dir);
живые пути и живой backend не используются. Запуск:
    /home/z/.venv/bin/python3 tests/run_isolated.py tests/kit_scheduler_test.py
"""
from __future__ import annotations

import os
import shutil
import sqlite3
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from storage_isolation import MARKER, require_isolated_storage  # noqa: E402

PROOF = require_isolated_storage(root=os.environ.get(MARKER) or None,
                                 purpose="kit_scheduler_test")
TEST_ROOT = Path(PROOF["root"])

from app.services import kit_scheduler  # noqa: E402 (после маркера изоляции)
from app.services.kit_scheduler import (  # noqa: E402
    STATUS_KIT_DISABLED,
    STATUS_KIT_FAILED,
    STATUS_KIT_OK,
    STATUS_KIT_STALE,
    STATUS_DURABLE_UNAVAILABLE,
    kit_status,
    retention_auto_generations,
    run_auto_kit_once,
    should_run_auto_kit,
)

RESULTS: list[tuple[str, str, str]] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    RESULTS.append((name, "PASS" if cond else "FAIL", detail))
    print(f"  [{'PASS' if cond else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))


GIT_ENV = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}


def make_fixture(base: Path) -> tuple[Path, Path, Path]:
    """Изолированная фикстура: git-репо + БД с ключами документов + storage (идемпотентно)."""
    repo = base / "repo"
    db = base / "data.db"
    storage = base / "storage"
    if (repo / ".git").exists() and db.exists() and storage.exists():
        return repo, db, storage  # уже создана (повторные прогоны в той же сессии)
    repo.mkdir(parents=True, exist_ok=True)
    (repo / "app.py").write_text("print('mc-r2')\n")
    subprocess.run(["git", "-C", str(repo), "init", "--quiet"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "r2", "--quiet"],
                   check=True, capture_output=True, env=GIT_ENV)
    con = sqlite3.connect(db)
    con.executescript("""
        CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL);
        INSERT INTO alembic_version VALUES ('c9d0e1f2a3b4');
        CREATE TABLE documents (id TEXT PRIMARY KEY, title TEXT, storage_key TEXT);
        CREATE TABLE document_versions (id TEXT PRIMARY KEY, document_id TEXT, storage_key TEXT);
        CREATE TABLE organizations (id TEXT PRIMARY KEY, name TEXT);
        CREATE TABLE users (id TEXT PRIMARY KEY, email TEXT, organization_id TEXT);
        CREATE TABLE projects (id TEXT PRIMARY KEY, name TEXT, organization_id TEXT);
        CREATE TABLE quotes (id TEXT PRIMARY KEY, project_id TEXT, total REAL);
        CREATE TABLE contracts (id TEXT PRIMARY KEY, project_id TEXT, total REAL);
        CREATE TABLE purchase_orders (id TEXT PRIMARY KEY, number TEXT, status TEXT, total REAL, organization_id TEXT);
        CREATE TABLE purchase_order_items (id TEXT PRIMARY KEY, purchase_order_id TEXT, quantity REAL, unit_price REAL);
        CREATE TABLE costs (id TEXT PRIMARY KEY, category TEXT, amount REAL);
        CREATE TABLE revenues (id TEXT PRIMARY KEY, amount REAL);
        CREATE TABLE acts (id TEXT PRIMARY KEY, number TEXT, status TEXT);
        INSERT INTO organizations VALUES ('o1', 'Org');
        INSERT INTO users VALUES ('u1', 'a@b.c', 'o1');
        INSERT INTO projects VALUES ('p1', 'Proj', 'o1');
        INSERT INTO purchase_orders VALUES ('po1', 'PO-1', 'APPROVED', 1.0, 'o1');
        INSERT INTO document_versions VALUES ('v1', 'd1', 'org-1/doc-1/v1.txt');
        INSERT INTO document_versions VALUES ('v2', 'd2', 'org-1/doc-2/v1.txt');
    """)
    con.commit()
    con.close()
    storage = base / "storage"
    (storage / "org-1" / "doc-1").mkdir(parents=True, exist_ok=True)
    (storage / "org-1" / "doc-2").mkdir(parents=True, exist_ok=True)
    (storage / "org-1" / "doc-1" / "v1.txt").write_text("content-1")
    (storage / "org-1" / "doc-2" / "v1.txt").write_text("content-2")
    (storage / "org-1" / "orphan.bin").write_bytes(b"orphan")  # сирота — фиксируется
    return repo, db, storage


def run_kit(base: Path, auto_dir: Path, *, enabled: bool = True, now=None,
            durable_ok: bool = True, min_db_size: int | None = 1024) -> dict:
    repo, db, storage = make_fixture(base)
    return run_auto_kit_once(
        db_path=str(db), storage_dir=str(storage), repo_dir=str(repo),
        auto_dir=auto_dir, offsite_durable_ok=durable_ok, enabled=enabled,
        keep=7, min_db_size=min_db_size, now=now)


def main() -> int:
    base = TEST_ROOT / "fixture"
    base.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc)

    # --- S1+S7: успешное создание + STALE→OK переход
    auto_dir = base / "auto-s1"
    st_before = kit_status(auto_dir, enabled=True, now=now)
    check("S7 до первого kit — KIT_STALE", st_before["status"] == STATUS_KIT_STALE,
          f"{st_before['status']}: {st_before['reason']}")
    out = run_kit(base, auto_dir, now=now)
    check("S1 успешная сборка через auto-kит", out.get("status") == STATUS_KIT_OK,
          f"{out.get('status')}: {out.get('reason')}")
    check("S1 kit_dir существует", bool(out.get("kit_dir")) and Path(out["kit_dir"]).exists(),
          str(out.get("kit_dir")))
    st_after = kit_status(auto_dir, enabled=True, now=now)
    check("S7 после успеха — KIT_OK (STALE→OK)", st_after["status"] == STATUS_KIT_OK,
          f"{st_after['status']}")
    manifest = Path(out["kit_dir"]) / "MANIFEST.json"
    import json as _json
    man = _json.loads(manifest.read_text())
    check("S1 манифест содержит release.head", bool(man.get("release", {}).get("head")),
          str(man.get("release", {}).get("head")))
    check("S1 реконсиляция по document_versions (checked=True, keys=2)",
          man.get("storage_reconciliation", {}).get("checked") is True
          and man.get("storage_reconciliation", {}).get("keys") == 2,
          str(man.get("storage_reconciliation")))
    check("S1 сироты зафиксированы (1), не удалены",
          man.get("storage_reconciliation", {}).get("orphans") == 1,
          str(man.get("storage_reconciliation", {}).get("orphan_samples")))
    check("S1 инструкции в комплекте",
          (Path(out["kit_dir"]) / "RECOVERY-INSTRUCTIONS.md").exists())

    # --- S2: повторный запуск в тот же UTC-день — дубля нет
    out2 = run_kit(base, auto_dir, now=now)
    check("S2 повтор в сутки → SKIPPED", out2.get("status") == "SKIPPED",
          f"{out2.get('status')}: {out2.get('reason')}")
    kits_now = list(auto_dir.glob("modulcontrol-kit-*"))
    check("S2 дубль не создан (1 kit)", len(kits_now) == 1, str(len(kits_now)))

    # --- S3: два одновременных запуска — flock, конфликтующих комплектов нет
    # (эмулируем: заняли flock сами → run_auto_kit_once должен SKIPPED)
    import fcntl
    lock_path = auto_dir / kit_scheduler.LOCK_FILE
    with open(lock_path, "w") as lf:
        fcntl.flock(lf, fcntl.LOCK_EX)
        out3 = run_kit(base, auto_dir, now=now)
    check("S3 параллельный запуск → SKIPPED (flock)", out3.get("status") == "SKIPPED",
          f"{out3.get('status')}: {out3.get('reason')}")
    check("S3 конфликтующих комплектов нет", len(list(auto_dir.glob("modulcontrol-kit-*"))) == 1)

    # --- S4: ретрай-политика провалов
    fail_dir = base / "auto-s4"
    now2 = datetime.now(timezone.utc)
    # провал: отсутствующая БД
    bad = run_auto_kit_once(db_path=str(base / "no-such.db"), storage_dir=str(base),
                            repo_dir=str(base / "repo"), auto_dir=fail_dir,
                            offsite_durable_ok=True, enabled=True, now=now2)
    check("S4 провал → KIT_FAILED", bad.get("status") == STATUS_KIT_FAILED,
          f"{bad.get('status')}: {bad.get('reason')}")
    out_retry = run_auto_kit_once(db_path=str(base / "no-such.db"), storage_dir=str(base),
                                  repo_dir=str(base / "repo"), auto_dir=fail_dir,
                                  offsite_durable_ok=True, enabled=True, now=now2)
    check("S4 cooldown: немедленный повтор → SKIPPED", out_retry.get("status") == "SKIPPED",
          f"{out_retry.get('status')}: {out_retry.get('reason')}")
    later = now2 + timedelta(minutes=kit_scheduler.KIT_RETRY_COOLDOWN_MIN + 5)
    out_retry2 = run_auto_kit_once(db_path=str(base / "no-such.db"), storage_dir=str(base),
                                   repo_dir=str(base / "repo"), auto_dir=fail_dir,
                                   offsite_durable_ok=True, enabled=True, now=later)
    check("S4 после cooldown — повторная попытка разрешена",
          out_retry2.get("status") == STATUS_KIT_FAILED, str(out_retry2.get("status")))
    st = kit_status(fail_dir, enabled=True, now=later)
    check("S4/S8 провал НЕ маскируется KIT_OK", st["status"] == STATUS_KIT_FAILED,
          f"{st['status']}: {st['reason']}")
    # исчерпание попыток (cooldown нейтрализуем подменой константы — иначе
    # цикл с шагом 65 мин может перейти полночь UTC и квота корректно обновится)
    old_cooldown = kit_scheduler.KIT_RETRY_COOLDOWN_MIN
    kit_scheduler.KIT_RETRY_COOLDOWN_MIN = 0
    try:
        last = None
        for i in range(kit_scheduler.KIT_MAX_ATTEMPTS_PER_DAY + 1):
            last = run_auto_kit_once(db_path=str(base / "no-such.db"), storage_dir=str(base),
                                     repo_dir=str(base / "repo"), auto_dir=fail_dir,
                                     offsite_durable_ok=True, enabled=True, now=now2)
    finally:
        kit_scheduler.KIT_RETRY_COOLDOWN_MIN = old_cooldown
    check("S4 исчерпание попыток → SKIPPED", last.get("status") == "SKIPPED"
          and "исчерпаны" in str(last.get("reason")),
          f"{last.get('status')}: {last.get('reason')}")

    # --- S5: durable недоступен
    out5 = run_kit(base, base / "auto-s5", durable_ok=False, now=now)
    check("S5 durable недоступен → DURABLE_OFFSITE_UNAVAILABLE",
          out5.get("status") == STATUS_DURABLE_UNAVAILABLE, str(out5.get("status")))
    check("S5 сборка не начата (auto_dir пуст)",
          not (base / "auto-s5").exists() or not list((base / "auto-s5").glob("modulcontrol-kit-*")))

    # --- S6: disabled
    out6 = run_kit(base, base / "auto-s6", enabled=False, now=now)
    check("S6 disabled → KIT_DISABLED", out6.get("status") == STATUS_KIT_DISABLED,
          str(out6.get("status")))
    st6 = kit_status(base / "auto-s6", enabled=False, now=now)
    check("S6 health-статус DISABLED → не деградация", st6["status"] == STATUS_KIT_DISABLED)

    # --- S9: state переживает «рестарт» (fresh-процесс читает state заново)
    st9 = kit_status(auto_dir, enabled=True, now=now)
    check("S9 state durable: успех виден после перечитывания",
          st9["status"] == STATUS_KIT_OK and st9.get("last_success_kit_dir"),
          f"{st9['status']}")

    # --- R1: retention без verified нового kit — ничего не удаляется
    rdir = base / "auto-ret"
    rdir.mkdir(parents=True, exist_ok=True)
    for i in range(3):
        (rdir / f"modulcontrol-kit-2026102200{i}00{i}").mkdir()
    rep = retention_auto_generations(rdir, keep=2, verified_kit_dir=None)
    check("R1 без verified — ничего не удалено", not rep["removed"]
          and rep["skipped_reason"], str(rep.get("skipped_reason")))
    check("R1 все 3 поколения на месте", len(list(rdir.glob("modulcontrol-kit-*"))) == 3)

    # --- R2: retention сверх keep; чужие каталоги не трогаются
    (rdir / "modulcontrol-kit-202610220099999").mkdir()  # новый (verified)
    (rdir / "MANUAL-CHECKPOINT-20261022").mkdir()        # ручной — не трогается
    (rdir / "system-snapshot-x").mkdir()                 # чужой — не трогается
    rep2 = retention_auto_generations(rdir, keep=2,
                                      verified_kit_dir=str(rdir / "modulcontrol-kit-202610220099999"))
    check("R2 сверх keep удалены старые авто-поколения", len(rep2["removed"]) == 2,
          f"removed={rep2['removed']}")
    # keep считается ВМЕСТЕ с новым kit (ТЗ: «не менее 7 последних успешных»)
    check("R2 осталось keep поколений (новый входит в keep)",
          len(list(rdir.glob("modulcontrol-kit-*"))) == 2,
          str(sorted(p.name for p in rdir.glob("modulcontrol-kit-*"))))
    check("R2 ручной checkpoint не тронут", (rdir / "MANUAL-CHECKPOINT-20261022").exists())
    check("R2 чужой каталог не тронут", (rdir / "system-snapshot-x").exists())

    # --- R3: единственное поколение защищено
    single = base / "auto-single"
    single.mkdir(parents=True, exist_ok=True)
    only = single / "modulcontrol-kit-202610220000001"
    only.mkdir()
    rep3 = retention_auto_generations(single, keep=7, verified_kit_dir=str(only))
    check("R3 единственное поколение не удаляется", only.exists()
          and not rep3["removed"], str(rep3))

    # --- R4: неочевидная принадлежность — вне auto_dir не рассматривается
    rep4 = retention_auto_generations(base, keep=7, verified_kit_dir=str(base))
    check("R4 вне auto_dir (ручные источники) не удаляются",
          not rep4["removed"] or rep4["skipped_reason"], str(rep4.get("skipped_reason")))

    # --- S10: согласованность по expected-release (сценарий деплоя в дерево с другим HEAD)
    repo, db, storage = make_fixture(base)
    head_sha = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"],
                              capture_output=True, text=True).stdout.strip()
    # S10a: чистое дерево, expected = HEAD → сборка OK
    a10 = base / "auto-s10a"
    out10a = run_auto_kit_once(db_path=str(db), storage_dir=str(storage), repo_dir=str(repo),
                               auto_dir=a10, offsite_durable_ok=True, enabled=True,
                               min_db_size=1024, expected_release=head_sha, now=later)
    check("S10a expected=HEAD, чистое дерево → KIT_OK", out10a.get("status") == STATUS_KIT_OK,
          f"{out10a.get('status')}: {out10a.get('reason')}")
    # S10b: реальное расхождение live↔release (изменён tracked-файл) → KIT_CONSISTENCY
    (repo / "app.py").write_text("print('MODIFIED-DEPLOY-DRIFT')\n")
    b10 = base / "auto-s10b"
    out10b = run_auto_kit_once(db_path=str(db), storage_dir=str(storage), repo_dir=str(repo),
                               auto_dir=b10, offsite_durable_ok=True, enabled=True,
                               min_db_size=1024, expected_release=head_sha, now=later)
    check("S10b drift vs expected → KIT_FAILED (consistency)",
          out10b.get("status") == STATUS_KIT_FAILED and "KIT_CONSISTENCY" in str(out10b.get("reason")),
          f"{out10b.get('status')}: {str(out10b.get('reason'))[:90]}")
    # S10c: деплой-сценарий — рабочее дерево равно ДРУГОМУ коммиту (expected),
    # HEAD — исходная ветка: согласован по expected → KIT_OK
    (repo / "deploy-file.txt").write_text("deployed release state\n")
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "rel-next", "--quiet"],
                   check=True, capture_output=True, env=GIT_ENV)
    rel_sha = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"],
                             capture_output=True, text=True).stdout.strip()
    # «откат» HEAD на исходную ветку, но рабочее дерево оставляем как в rel-next
    subprocess.run(["git", "-C", str(repo), "checkout", "--quiet", head_sha, "--", "."],
                   capture_output=True)
    # востанавливаем app.py исходный и УДАЛЯЕМ deploy-файл из индекса не будем:
    # рабочее дерево сейчас = head_sha содержимое; вернём деплой-состояние файлами rel-next
    subprocess.run(["git", "-C", str(repo), "checkout", "--quiet", rel_sha, "--", "."],
                   capture_output=True)
    c10 = base / "auto-s10c"
    out10c = run_auto_kit_once(db_path=str(db), storage_dir=str(storage), repo_dir=str(repo),
                               auto_dir=c10, offsite_durable_ok=True, enabled=True,
                               min_db_size=1024, expected_release=rel_sha, now=later)
    check("S10c деплой-дерево == expected (HEAD другой) → KIT_OK",
          out10c.get("status") == STATUS_KIT_OK,
          f"{out10c.get('status')}: {str(out10c.get('reason'))[:90]}")
    # S10d: деплой НОВОГО файла без коммита (untracked в живом дереве, есть в release)
    # — ровно сценарий добавления app/core/offsite.py в живое дерево: согласовано.
    subprocess.run(["git", "-C", str(repo), "rm", "--cached", "--quiet", "deploy-file.txt"],
                   capture_output=True)
    d10 = base / "auto-s10d"
    out10d = run_auto_kit_once(db_path=str(db), storage_dir=str(storage), repo_dir=str(repo),
                               auto_dir=d10, offsite_durable_ok=True, enabled=True,
                               min_db_size=1024, expected_release=rel_sha, now=later)
    check("S10d untracked deploy-файл совпадает с release → KIT_OK",
          out10d.get("status") == STATUS_KIT_OK,
          f"{out10d.get('status')}: {str(out10d.get('reason'))[:90]}")
    # S10e: untracked deploy-файл с ИЗМЕНЁННЫМ содержимым (дрифт деплоя) → KIT_CONSISTENCY
    (repo / "deploy-file.txt").write_text("DRIFTED CONTENT\n")
    e10 = base / "auto-s10e"
    out10e = run_auto_kit_once(db_path=str(db), storage_dir=str(storage), repo_dir=str(repo),
                               auto_dir=e10, offsite_durable_ok=True, enabled=True,
                               min_db_size=1024, expected_release=rel_sha, now=later)
    check("S10e дрифт untracked deploy-файла → KIT_FAILED (consistency)",
          out10e.get("status") == STATUS_KIT_FAILED
          and "KIT_CONSISTENCY" in str(out10e.get("reason")),
          f"{out10e.get('status')}: {str(out10e.get('reason'))[:80]}")

    # ------------------------------------------------------------------ итог
    failed = [r for r in RESULTS if r[1] == "FAIL"]
    print("=" * 72)
    print(f"ИТОГО kit_scheduler_test: {len(RESULTS) - len(failed)}/{len(RESULTS)} PASS, failed={len(failed)}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
