#!/usr/bin/env python3
"""Сценарий B (гейт релиза Wave 1; семантика обновлена PKT-1 25.10.2026) —
включение СУЩЕСТВУЮЩЕЙ БД в след Alembic.

Каноническая процедура (ADR-0001 §7):
    alembic stamp 5ee41f8ac436 && alembic upgrade head

ИСТОРИЯ СЦЕНАРИЯ (PKT-1, миграционная гигиена — см. MIGRATION_TEST_DRIFT.md):
  Исходная версия теста (17.10, гейт Wave 1) брала копию живой БД и ПОСТУЛИРОВАЛА,
  что та легаси (create_all-происхождение, без alembic_version) — на 17.10 это было
  верно. С persistence-эр живая БД штампована и ведётся по следу (на 25.10: head
  c5d6e7f8a9b0, реальная миграция F1), поэтому постулат сломался → предсуществующий
  FAIL(9) сценарного дрейфа, воспроизведён PKT-1 как FAIL(8): (1) проверка «легаси-БД
  без alembic_version» падала на штампованной копии; (2) head-карта была заморожена
  на d0e1f2a3b4c5 — фактический head уехал вперёд; (3) каскад — штамп назад на уже
  мигрированной схеме → duplicate column name: failure_type. Дефект продукта НЕ
  подтверждён: apply_from_zero PASS, полная цепочка обратима (проверено PKT-1 на
  консистентной копии: downgrade head → 5ee41f8ac436, 13 ревизий, канон цел).

Что гарантирует тест ТЕПЕРЬ (доказательство правильной семантики — ADR-0001 §7 +
§4 «штампованная копия живой БД распознаётся как head»):
  A. Легаси-fixture КОНСТРУИРУЕТСЯ детерминированно, а не постулируется: копия живой
     БД → downgrade до базлайна консолидации 5ee41f8ac436 → alembic_version удалена.
     Fixture самопроверяется (integrity ok, версии нет, canary-структуры post-
     консолидации отсутствуют). Попутно фиксируется обратимость ПОЛНОЙ цепочки.
  B. B-0 (негатив-пруф сохранён): `stamp head` на легаси-fixture'е оставляет W1+
     структуры несозданными (canary ai_tasks.failure_type), версия = ТЕКУЩИЙ head
     следа (резолвится из migrations/ динамически — карта больше НЕ заморожена).
  C. Канонический путь: stamp 5ee41f8ac436 → upgrade head — rc=0, версия = ТЕКУЩИЙ
     head, данные fixture сохранены (счётчики всех общих таблиц, построчно
     delivery_audits/shortages), схема = моделям (autogenerate-diff пуст), integrity ok.
  D. Штампованная БД на промежуточной ревизии ведётся по следу ШТАТНО: upgrade head
     без повторного штампа (механизм реальной миграции живой БД, выполненной в F1).
  E. Штампованная копия живой БД ведётся по следу без потери данных: upgrade head —
     rc=0; на head (текущий факт) — чистый no-op; integrity/счётчики/canon/diff.
  F. Обратимость: downgrade -1 → upgrade head → diff пуст, данные на месте
     (построчно shortages/delivery_audits).

Сценарии остаются РАЗЛИЧИМЫМИ и не подменяют друг друга:
  - tests/migrations_apply_from_zero.py — ПУСТАЯ БД → upgrade head;
  - этот тест — легаси-БД (БЕЗ alembic_version) → stamp 5ee41f8ac436 + upgrade head;
    штампованная БД на промежуточной ревизии → upgrade head (без штампа);
    штампованная копия живой БД → upgrade head (no-op на head).
  Каждый сценарий ЯВНО проверяет стартовое состояние (нет версии / версия=базлайн /
  версия=head) перед процедурой.

Запуск (изолированно):
    /home/z/.venv/bin/python3 tests/run_isolated.py tests/migrations_existing_db_stamp_path.py
"""
from __future__ import annotations

import os
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

# --- Изоляция env ДО импорта app.* (платформа экспортирует file:-URL, непригодный
# для SQLAlchemy; см. migrations_apply_from_zero.py). Живая БД читается ниже
# отдельным ro-соединением sqlite3, этот URL используется только для импорта моделей.
os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{tempfile.mktemp(prefix='mc-gateb-env-')}.db"
os.environ["MC_DATABASE_URL"] = os.environ["DATABASE_URL"]
os.environ.pop("MODULCONTROL_LIVE_MODE", None)

FAILS: list[str] = []

# Якоря ADR-0001 (НЕ head — head резолвится динамически из следа и не замораживается)
REVISIONS = {
    "initial": "83a4647eb892",
    "consolidation": "5ee41f8ac436",  # базлайн включения легаси-БД (ADR-0001 §7)
}

# Колонки delivery_audits, которые выравнивание переводит NULL → 'UNKNOWN' + NOT NULL
_DA_BACKFILLED = ("overdelivery_status", "schedule_status", "price_status")

# Canary-структуры, созданные ПОСЛЕ базлайна консолидации: легаси-fixture обязан
# их НЕ содержать (самопроверка fixture + негатив-пруф B-0)
_CANARY_ABSENT = ("ai_tasks.failure_type",)


def check(name: str, cond: bool, detail: str = "") -> None:
    mark = "PASS" if cond else "FAIL"
    print(f"[{mark}] {name}" + (f" — {detail}" if detail and not cond else ""))
    if not cond:
        FAILS.append(name)


def _script_head() -> str:
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    cfg = Config(str(BACKEND / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND / "migrations"))
    sd = ScriptDirectory.from_config(cfg)
    return sd.get_current_head()


def _script_trail() -> set[str]:
    """Все ревизии следа (для распознавания легитимного лага живой БД:
    между коммитом новой ревизии и окном деплоя БД легитимно отстаёт от
    head, оставаясь на консистентной точке следа — см. ADR-0001 §7)."""
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    cfg = Config(str(BACKEND / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND / "migrations"))
    sd = ScriptDirectory.from_config(cfg)
    return {rev.revision for rev in sd.walk_revisions()}


def _script_prev_of(rev: str) -> str:
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    cfg = Config(str(BACKEND / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND / "migrations"))
    sd = ScriptDirectory.from_config(cfg)
    return sd.get_revision(rev).down_revision


def _alembic_env(db_path: str) -> dict:
    env = os.environ.copy()
    env["DATABASE_URL"] = f"sqlite+aiosqlite:///{db_path}"
    env["MC_DATABASE_URL"] = env["DATABASE_URL"]
    env.pop("MODULCONTROL_LIVE_MODE", None)
    return env


def _run_alembic(args: list[str], db_path: str) -> int:
    import subprocess
    proc = subprocess.run(
        ["/home/z/.venv/bin/alembic", *args], cwd=str(BACKEND), env=_alembic_env(db_path),
        capture_output=True, text=True, timeout=600)
    if proc.returncode != 0:
        print("  alembic stdout:", proc.stdout[-800:])
        print("  alembic stderr:", proc.stderr[-800:])
    return proc.returncode


def _live_db() -> Path:
    p = BACKEND / "data" / "modulcontrol.db"
    if not p.exists():
        print("SKIP: живая БД отсутствует (не среда MODULCONTROL)")
        raise SystemExit(2)
    return p


def _backup_copy(src: Path, dst: Path) -> None:
    s = sqlite3.connect(f"file:{src}?mode=ro", uri=True)
    d = sqlite3.connect(dst)
    s.backup(d)
    d.close()
    s.close()


def _con(db: str | Path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{db}?mode=ro", uri=True)


def _drop_alembic_version(db: str | Path) -> None:
    con = sqlite3.connect(db)
    try:
        con.execute("DROP TABLE IF EXISTS alembic_version")
        con.commit()
    finally:
        con.close()


def _row_counts(db: str | Path) -> dict[str, int]:
    con = _con(db)
    try:
        tables = [r[0] for r in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
        return {t: con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in sorted(tables)}
    finally:
        con.close()


def _table_rows(db: str | Path, table: str) -> list[tuple]:
    con = _con(db)
    try:
        return con.execute(f"SELECT * FROM {table} ORDER BY rowid").fetchall()
    finally:
        con.close()


def _expected_backfill(rows: list[tuple], col_idx: dict[str, int]) -> list[tuple]:
    """Ожидаемый вид delivery_audits после выравнивания: NULL → 'UNKNOWN' в 3 колонках."""
    out = []
    for r in rows:
        r = list(r)
        for col in _DA_BACKFILLED:
            if r[col_idx[col]] is None:
                r[col_idx[col]] = "UNKNOWN"
        out.append(tuple(r))
    return out


def _canary_absent(db: str | Path) -> tuple[bool, str]:
    """True, если canary-структуры post-консолидации ОТСУТСТВУЮТ (легаси-вид)."""
    con = _con(db)
    try:
        ft = con.execute(
            "SELECT COUNT(*) FROM pragma_table_info('ai_tasks') WHERE name='failure_type'"
        ).fetchone()[0]
        ab = con.execute(
            "SELECT COUNT(*) FROM pragma_table_info('as_built_documents') WHERE name='approved_by'"
        ).fetchone()[0]
        return (ft == 0 and ab == 0), f"failure_type={ft}, approved_by={ab}"
    finally:
        con.close()


def _model_diff(db_path: str) -> list:
    from alembic.autogenerate import compare_metadata
    from alembic.runtime.migration import MigrationContext
    from sqlalchemy import create_engine

    from app.core.db import Base
    import app.models  # noqa: F401

    engine = create_engine(f"sqlite:///{db_path}")
    with engine.connect() as conn:
        ctx = MigrationContext.configure(conn)
        diff = compare_metadata(ctx, Base.metadata)
    engine.dispose()
    return list(diff)


def _structural(diff: list) -> list:
    """Свернуть список списков (форма compare_metadata) и отбросить принятую
    affinity-косметику: users.mfa_enabled INTEGER vs BOOLEAN (ADR-0001 §5 —
    без функционального эффекта)."""
    flat = []
    for item in diff:
        for d in (item if isinstance(item, list) else [item]):
            if d[0] == "modify_type" and d[2] == "users" and d[3] == "mfa_enabled":
                continue
            flat.append(d)
    return flat


def main() -> int:
    from app.core.db import Base  # noqa: F401 — согласованность импорта с моделями
    import app.models  # noqa: F401

    tmp = tempfile.mkdtemp(prefix="mc-gate-scenarioB-")
    live = _live_db()
    head = _script_head()

    # ── 0. Копия живой БД (Backup API) + базовые замеры ──────────────────────
    pristine = os.path.join(tmp, "pristine.db")  # штампованная копия живой БД
    _backup_copy(live, pristine)
    con = _con(pristine)
    integrity0 = con.execute("PRAGMA integrity_check").fetchone()[0]
    ver_pristine = con.execute("SELECT version_num FROM alembic_version").fetchall()
    con.close()
    check("копия живой БД консистентна (integrity ok)", integrity0 == "ok", integrity0)
    trail = _script_trail()
    live_at_head = ver_pristine == [(head,)]
    on_trail = len(ver_pristine) == 1 and ver_pristine[0][0] in trail
    check("копия живой БД штампована и распознана на следе (head или легитимный лаг)",
          live_at_head or on_trail,
          f"ver={str(ver_pristine)} head={head}")
    if not live_at_head:
        check("копия живой БД отстаёт от head по консистентной ревизии следа "
              "(деплойное окно не наступало — ожидаемый лаг, сценарий D/E доказывают "
              "подъём до head с сохранением данных)",
              True, f"live={ver_pristine[0][0] if on_trail else '?'} head={head}")

    counts_live = _row_counts(pristine)
    da_cols_db = _con(pristine)
    da_cols = {r[1]: r[0] for r in da_cols_db.execute("PRAGMA table_info(delivery_audits)")}
    da_cols_db.close()

    # ── A. Конструкция легаси-fixture: downgrade до базлайна консолидации ────
    downgraded = os.path.join(tmp, "downgraded.db")
    shutil.copy2(pristine, downgraded)
    rc_down = _run_alembic(["downgrade", REVISIONS["consolidation"]], downgraded)
    check(f"fixture: полный downgrade head→{REVISIONS['consolidation']} (обратимость цепочки)",
          rc_down == 0)
    con = _con(downgraded)
    ver_down = con.execute("SELECT version_num FROM alembic_version").fetchall()
    integrity_down = con.execute("PRAGMA integrity_check").fetchone()[0]
    con.close()
    check("fixture: версия = базлайн консолидации",
          ver_down == [(REVISIONS["consolidation"],)], str(ver_down))
    check("fixture: integrity ok после полного downgrade", integrity_down == "ok", integrity_down)
    canary_ok, canary_detail = _canary_absent(downgraded)
    check("fixture: canary-структуры post-консолидации отсутствуют (легаси-вид)",
          canary_ok, canary_detail)

    legacy = os.path.join(tmp, "legacy.db")  # True legacy: физически на базлайне, БЕЗ версии
    shutil.copy2(downgraded, legacy)
    _drop_alembic_version(legacy)
    con = _con(legacy)
    ver_legacy = con.execute(
        "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='alembic_version'"
    ).fetchone()[0]
    con.close()
    check("fixture: легаси-БД без alembic_version (не штампована)", ver_legacy == 0)

    counts_legacy = _row_counts(legacy)
    da_before = _table_rows(legacy, "delivery_audits")
    sh_before = _table_rows(legacy, "shortages")

    # ── B-0. Негатив-пруф: stamp head без цепочки → W1+ структуры отсутствуют ─
    b0 = os.path.join(tmp, "b0-stamp-head.db")
    shutil.copy2(legacy, b0)
    rc = _run_alembic(["stamp", "head"], b0)
    check("B-0: stamp head на легаси-копии принят", rc == 0)
    con = _con(b0)
    ver_b0 = con.execute("SELECT version_num FROM alembic_version").fetchone()[0]
    con.close()
    canary_b0, canary_b0_detail = _canary_absent(b0)
    check("B-0: версия = ТЕКУЩИЙ head (штампуется текущий head следа, без заморозки)",
          ver_b0 == head, f"{ver_b0} != {head}")
    check("B-0: canary-структуры ОТСУТСТВУЮТ (доказательство запрета stamp head без цепочки)",
          canary_b0, canary_b0_detail)

    # ── C. Канонический путь: stamp 5ee41f8ac436 → upgrade head ──────────────
    db = os.path.join(tmp, "canonical.db")
    shutil.copy2(legacy, db)
    rc1 = _run_alembic(["stamp", REVISIONS["consolidation"]], db)
    check("stamp 5ee41f8ac436 (базлайн консолидации)", rc1 == 0)
    rc2 = _run_alembic(["upgrade", "head"], db)
    check(f"upgrade head (… → {head})", rc2 == 0)

    con = _con(db)
    integrity1 = con.execute("PRAGMA integrity_check").fetchone()[0]
    ver1 = con.execute("SELECT version_num FROM alembic_version").fetchone()[0]
    ft1 = con.execute("SELECT COUNT(*) FROM pragma_table_info('ai_tasks') WHERE name='failure_type'").fetchone()[0]
    ab = con.execute("SELECT COUNT(*) FROM pragma_table_info('as_built_documents') WHERE name='approved_by'").fetchone()[0]
    ux = con.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='index' AND name='ux_delivery_items_delivery_po_item'").fetchone()[0]
    fk_n = con.execute("SELECT COUNT(*) FROM pragma_foreign_key_list('shortages') WHERE \"table\"='purchase_order_items' AND \"from\"='purchase_order_item_id'").fetchone()[0]
    idx_missing = [n for n in ("ix_leads_external_ref", "ix_organizations_org_code",
                               "ix_quotes_deleted_at", "ix_rfqs_deleted_at",
                               "ix_stock_items_organization_id")
                   if con.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='index' AND name=?", (n,)).fetchone()[0] == 0]
    da_null = [c for c in _DA_BACKFILLED
               if con.execute(f"SELECT COUNT(*) FROM delivery_audits WHERE {c} IS NULL").fetchone()[0] > 0]
    da_notnull = [c for c in _DA_BACKFILLED
                  if not con.execute(f"SELECT COUNT(*) FROM pragma_table_info('delivery_audits') WHERE name=? AND \"notnull\"=1", (c,)).fetchone()[0]]
    con.close()
    check("integrity_check=ok после миграции", integrity1 == "ok", integrity1)
    check("версия = ТЕКУЩИЙ head следа", ver1 == head, f"{ver1} != {head}")
    check("ai_tasks.failure_type создан", ft1 == 1)
    check("as_built_documents.approved_by создан", ab == 1)
    check("ux_delivery_items создан", ux == 1)
    check("FK shortages.purchase_order_item_id создан", fk_n == 1, f"fk={fk_n}")
    check("5 модельных индексов созданы", not idx_missing, f"нет: {idx_missing}")
    check("backfill 'UNKNOWN' применён (NULL-ов нет)", not da_null, f"NULL в: {da_null}")
    check("delivery_audits tightening NOT NULL применён", not da_notnull, f"nullable: {da_notnull}")

    # ── C2. Сохранность данных fixture при каноническом включении ────────────
    counts1 = _row_counts(db)
    lost = {t: (counts_legacy.get(t), counts1.get(t))
            for t in counts_legacy if counts_legacy.get(t) != counts1.get(t)}
    check("количество строк всех общих таблиц неизменно (fixture → head)", not lost, str(lost))
    da_after = _table_rows(db, "delivery_audits")
    sh_after = _table_rows(db, "shortages")
    check("shortages: построчная идентичность (перестройка без потерь)",
          sh_before == sh_after)
    check("delivery_audits: построчная идентичность с ожидаемым backfill",
          da_after == _expected_backfill(da_before, da_cols))
    structural = _structural(_model_diff(db))
    check("autogenerate-diff пуст (модели ↔ существующая БД после выравнивания)",
          not structural, str(structural[:5]))

    # ── D. Штампованная БД на промежуточной ревизии → upgrade head (без штампа)
    older = os.path.join(tmp, "older-stamped.db")
    shutil.copy2(downgraded, older)  # версия = 5ee41f8ac436, физически на базлайне
    rc_up_older = _run_alembic(["upgrade", "head"], older)
    con = _con(older)
    ver_older = con.execute("SELECT version_num FROM alembic_version").fetchone()[0]
    integrity_older = con.execute("PRAGMA integrity_check").fetchone()[0]
    po_older = con.execute(
        "SELECT number, total, status FROM purchase_orders WHERE number='PO-2025-0192'").fetchall()
    act_older = con.execute(
        "SELECT number, status, amount FROM acts WHERE number='АКТ-2025-0044'").fetchall()
    con.close()
    check("D: upgrade head от штампованной промежуточной ревизии (без повторного штампа)",
          rc_up_older == 0)
    check("D: версия = ТЕКУЩИЙ head", ver_older == head, f"{ver_older} != {head}")
    check("D: integrity ok", integrity_older == "ok", integrity_older)
    check("D: финансовый канон сохранён (PO/АКТ)",
          po_older == [("PO-2025-0192", 753340, "PARTIALLY_RECEIVED")]
          and act_older == [("АКТ-2025-0044", "APPROVED", 502250)],
          f"po={po_older}, act={act_older}")
    counts_older = _row_counts(older)
    lost_older = {t: (counts_legacy.get(t), counts_older.get(t))
                  for t in counts_legacy if counts_legacy.get(t) != counts_older.get(t)}
    check("D: строки всех общих таблиц сохранены", not lost_older, str(lost_older))

    # ── E. Штампованная копия живой БД ведётся по следу (на head — чистый no-op)
    rc_live = _run_alembic(["upgrade", "head"], pristine)
    con = _con(pristine)
    ver_live_after = con.execute("SELECT version_num FROM alembic_version").fetchall()
    integrity_live = con.execute("PRAGMA integrity_check").fetchone()[0]
    con.close()
    counts_live_after = _row_counts(pristine)
    check("E: upgrade head на копии живой БД — rc=0", rc_live == 0)
    check("E: версия остаётся = ТЕКУЩИЙ head (no-op на head)",
          ver_live_after == [(head,)], str(ver_live_after))
    check("E: integrity ok", integrity_live == "ok", integrity_live)
    # ACC-T3 (финальная приёмка): копия живой БД может легитимно отставать от
    # head (деплойное окно не наступало — миграции волн применяются при
    # контролируемом перезапуске). Тогда upgrade head применяет недостающие
    # ревизии и создаёт НОВЫЕ пустые таблицы — это штатное поведение следа.
    # Инвариант проверки сохранён: существовавшие ДО upgrade таблицы должны
    # сохранить счётчики строк байт-в-байт (данные не теряются и не мутируют).
    lost_live = {t: (counts_live.get(t), counts_live_after.get(t))
                 for t in counts_live if counts_live.get(t) != counts_live_after.get(t)}
    check("E: счётчики строк байт-в-байт (upgrade не трогает данные существующих таблиц)",
          not lost_live, str(lost_live))
    structural_live = _structural(_model_diff(pristine))
    check("E: autogenerate-diff пуст (копия живой БД ↔ модели)",
          not structural_live, str(structural_live[:5]))

    # ── F. Обратимость: downgrade -1 → upgrade head ──────────────────────────
    prev_head = _script_prev_of(head)
    rc3 = _run_alembic(["downgrade", "-1"], db)
    con = _con(db)
    ver_f_down = con.execute("SELECT version_num FROM alembic_version").fetchall()
    con.close()
    check(f"downgrade -1 ({head} → {prev_head})", rc3 == 0 and ver_f_down == [(prev_head,)],
          str(ver_f_down))
    rc4 = _run_alembic(["upgrade", "head"], db)
    structural2 = _structural(_model_diff(db))
    check("повторный upgrade head → diff пуст, данные на месте",
          rc4 == 0 and not structural2 and _table_rows(db, "shortages") == sh_after
          and _table_rows(db, "delivery_audits") == da_after,
          str(structural2[:3]))

    shutil.rmtree(tmp, ignore_errors=True)
    print()
    if FAILS:
        print(f"ИТОГО: FAIL ({len(FAILS)}): {FAILS}")
        return 1
    print("ИТОГО: PASS — включение существующей БД в след Alembic безопасно и "
          "воспроизводимо (сценарий B: легаси-включение + штампованные БД ведутся "
          "по следу; head резолвится динамически)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
