#!/usr/bin/env python3
"""P1-8: санация orphan-записей до включения FK enforcement.

Протокол (никаких молчаливых удалений):
  BEFORE     — скан всех FK-связей (PRAGMA foreign_key_list), существование
               строк-родителей; отчёт JSON;
  BACKUP     — копия файла БД перед изменениями;
  MIGRATION  — (a) nullable-колонки с несуществующим родителем → SET NULL
               (ссылка потеряна, данные сохранены, разрыв сделан явным);
               (b) NOT NULL-колонки с несуществующим родителем → строка
               удаляется (функционально мертва без родителя); итеративно
               (удаление родителей освобождает их детей);
  AFTER      — повторный скан → 0;
  VALIDATION — PRAGMA foreign_key_check пустой.

Каждое действие фиксируется в отчёте data/reports/orphan_sanitization_<ts>.json:
таблица, колонка, сколько строк, что сделано (SET NULL/DELETE), семейство.
"""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
# По умолчанию — постоянная БД (как раньше). Изолированные прогоны (e2e_p1_8,
# FINAL HARDENING §5) задают MC_SANITIZE_DB / MC_SANITIZE_REPORTS_DIR /
# MC_SANITIZE_BACKUP_DIR на временный контур — постоянная БД не затрагивается.
DB = Path(os.environ.get("MC_SANITIZE_DB") or (BACKEND / "data" / "modulcontrol.db"))
REPORTS = Path(os.environ.get("MC_SANITIZE_REPORTS_DIR") or (BACKEND / "data" / "reports"))
BACKUP_DIR = Path(os.environ.get("MC_SANITIZE_BACKUP_DIR") or (BACKEND / "data" / "backups"))


def scan(conn: sqlite3.Connection) -> list[dict]:
    tables = [r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' AND name NOT LIKE 'alembic_%'")]
    out = []
    for t in tables:
        cols = {r[1]: (not r[3]) for r in conn.execute(f"PRAGMA table_info({t})").fetchall()}
        for fk in conn.execute(f"PRAGMA foreign_key_list({t})").fetchall():
            child_col, parent_t, parent_col = fk[3], fk[2], fk[4]
            if not parent_col:
                continue
            try:
                n = conn.execute(
                    f"SELECT COUNT(*) FROM {t} WHERE {child_col} IS NOT NULL AND {child_col} != '' "
                    f"AND NOT EXISTS (SELECT 1 FROM {parent_t} WHERE {parent_t}.{parent_col} = {t}.{child_col})"
                ).fetchone()[0]
            except sqlite3.OperationalError:
                continue
            if n:
                out.append({"child": t, "col": child_col, "parent": parent_t,
                            "orphans": n, "nullable": cols.get(child_col, False)})
    return sorted(out, key=lambda r: -r["orphans"])


def main() -> int:
    REPORTS.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    report: dict = {"timestamp": ts, "db": str(DB), "phases": {}}
    conn = sqlite3.connect(DB)

    # ---------- BEFORE ----------
    before = scan(conn)
    report["phases"]["BEFORE"] = before
    total_before = sum(r["orphans"] for r in before)
    print(f"BEFORE: {len(before)} FK-связей с orphan'ами, всего {total_before} записей")
    for r in before:
        print(f"  {r['child']}.{r['col']} -> {r['parent']}: {r['orphans']} "
              f"({'SET NULL' if r['nullable'] else 'DELETE'})")

    # ---------- BACKUP ----------
    backup = BACKUP_DIR / f"pre-sanitize-{ts}.db"
    backup.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(DB, backup)
    report["phases"]["BACKUP"] = {"file": str(backup), "size_bytes": backup.stat().st_size}
    print(f"BACKUP: {backup} ({backup.stat().st_size} bytes)")

    # ---------- MIGRATION ----------
    actions = []
    for iteration in range(6):
        orphans = scan(conn)
        if not orphans:
            break
        for rel in orphans:
            t, c, p, pc = rel["child"], rel["col"], rel["parent"], "id"
            parent_col = [fk[4] for fk in conn.execute(f"PRAGMA foreign_key_list({t})").fetchall()
                          if fk[2] == p][0] or "id"
            if rel["nullable"]:
                cur = conn.execute(
                    f"UPDATE {t} SET {c} = NULL WHERE {c} IS NOT NULL AND {c} != '' "
                    f"AND NOT EXISTS (SELECT 1 FROM {p} WHERE {p}.{parent_col} = {t}.{c})")
                actions.append({"action": "SET NULL", "table": t, "col": c,
                                "parent": p, "rows": cur.rowcount, "iteration": iteration})
            else:
                cur = conn.execute(
                    f"DELETE FROM {t} WHERE {c} IS NOT NULL AND {c} != '' "
                    f"AND NOT EXISTS (SELECT 1 FROM {p} WHERE {p}.{parent_col} = {t}.{c})")
                actions.append({"action": "DELETE", "table": t, "col": c,
                                "parent": p, "rows": cur.rowcount, "iteration": iteration})
        conn.commit()
    conn.commit()
    report["phases"]["MIGRATION"] = actions
    print(f"MIGRATION: {len(actions)} действий; "
          f"SET NULL {sum(a['rows'] for a in actions if a['action'] == 'SET NULL')} строк, "
          f"DELETE {sum(a['rows'] for a in actions if a['action'] == 'DELETE')} строк")

    # ---------- AFTER ----------
    after = scan(conn)
    report["phases"]["AFTER"] = {"relations_with_orphans": len(after),
                                 "total_orphans": sum(r["orphans"] for r in after)}
    print(f"AFTER: orphan'ов осталось {report['phases']['AFTER']['total_orphans']}")

    # ---------- VALIDATION ----------
    fk_violations = conn.execute("PRAGMA foreign_key_check").fetchall()
    report["phases"]["VALIDATION"] = {"foreign_key_check_violations": len(fk_violations)}
    print(f"VALIDATION: PRAGMA foreign_key_check → {len(fk_violations)} нарушений")
    conn.close()

    path = REPORTS / f"orphan_sanitization_{ts}.json"
    path.write_text(json.dumps(report, indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"REPORT: {path}")
    if after or fk_violations:
        print("САНАЦИЯ НЕ ЗАВЕРШЕНА — см. отчёт")
        return 1
    print("САНАЦИЯ ЗАВЕРШЕНА: BEFORE → MIGRATION → AFTER → VALIDATION чисто")
    return 0


if __name__ == "__main__":
    sys.exit(main())
