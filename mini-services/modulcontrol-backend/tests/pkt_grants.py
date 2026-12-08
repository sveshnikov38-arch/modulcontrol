#!/usr/bin/env python3
"""Общий хелпер выдачи прав ролям ИЗОЛИРОВАННОЙ тестовой БД (PKT-2/PKT-7, W5).

Z-1: права execution.submit/execution.approve добавляются в реестр ALL_PERMISSIONS
веткой PKT-7. Ветвь PKT-2 (и любые тесты, прогоняемые на дереве без PKT-7) выдаёт
ключи ролям собственного изолированного контура напрямую: набор прав пользователя
читается из БД на каждый запрос (_load_permissions), поэтому выдача действует
немедленно и не требует перезапуска/перевыпуска токена.

Использование (в изолированном тесте):
    from pkt_grants import grant
    grant(db_path, "OWNER", "execution.submit", "execution.approve")

НИКОГДА не использовать против рабочей БД — только tempdir-БД изолированного контура.
"""
from __future__ import annotations

import sqlite3
import uuid


def grant(db_path: str, role_name: str, *codes: str) -> None:
    con = sqlite3.connect(db_path)
    try:
        role = con.execute(
            "SELECT id FROM roles WHERE name=? ORDER BY (organization_id IS NULL) DESC LIMIT 1",
            (role_name,)).fetchone()
        if role is None:
            raise RuntimeError(f"роль {role_name} не найдена в изолированной БД")
        for code in codes:
            row = con.execute("SELECT id FROM permissions WHERE code=?", (code,)).fetchone()
            if row is None:
                pid = str(uuid.uuid4())
                con.execute("INSERT INTO permissions (id, code, name, description) VALUES (?,?,?,?)",
                            (pid, code, f"W5 test grant: {code}", "W5 test grant (isolated)"))
            else:
                pid = row[0]
            con.execute("INSERT OR IGNORE INTO role_permissions (role_id, permission_id) VALUES (?,?)",
                        (role[0], pid))
        con.commit()
    finally:
        con.close()
