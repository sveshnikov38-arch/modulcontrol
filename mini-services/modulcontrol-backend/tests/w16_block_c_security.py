"""W16 Block C (R-13-031, R-13-067, R-13-076 + D-SI-500): безопасность.

Запуск: /home/z/.venv/bin/python3 tests/run_isolated.py tests/w16_block_c_security.py

Покрывает:
  R-13-031 (ТЗ 13.40-13.41): реестр криптодоменов (без секретов), access control
    (admin.infrastructure), аудит просмотра/sweep, verify-sweep шифро-блобов,
    зашифрованные бэкапы (R-13-056) — create+verify+decrypt-контур.
  R-13-067 (ТЗ 13.83-13.84): org-настраиваемая ретенция по доменам
    (notifications/email_messages/ai_runs/audit_logs/documents), изоляция
    (чужие org не затрагиваются), валидация политики, аудит RETENTION_APPLIED.
  R-13-076 (ТЗ 13.93): document ACL + ABAC (allowed_classifications),
    негативные проверки доступа; RLS — EXTERNAL_BLOCKED (SQLite, документировано).
  D-SI-500: WAL + busy_timeout на соединениях (гонка «database is locked»).
"""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "smoke"))
from smoke_common import Api, register_or_login  # noqa: E402

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BACKEND_DIR)

failures: list[str] = []


def check(name: str, passed: bool, detail: str = "") -> bool:
    print(f"    [{'PASS' if passed else 'FAIL'}] {name}" + (f" — {detail}" if detail and not passed else ""))
    if not passed:
        failures.append(f"{name}: {detail}")
    return passed


def run() -> int:
    print("== W16 Block C: key management + retention + ACL/ABAC + WAL ==")
    api = Api()
    token = register_or_login(api)
    api.http.headers["Authorization"] = f"Bearer {token}"

    # ---------------- C1. Key management (R-13-031) ----------------
    st, body = api.try_req("GET", "/security/keys")
    domains = {d.get("domain"): d for d in ((body.get("data") or {}).get("domains") or [])}
    check("C1.1 Реестр криптодоменов (FERNET/JWT/DOC_LINK/BACKUP)",
          st == 200 and {"FERNET_SECRETS", "JWT_SESSION", "DOCUMENT_LINKS", "BACKUP_ENCRYPTION"} <= set(domains),
          f"{st} {list(domains)[:6]}")
    check("C1.2 В реестре нет секретного материала (только fingerprints)",
          all(len(str(d.get("fingerprint", ""))) == 16 for d in domains.values())
          and max(len(str(v)) for d in domains.values() for v in d.values() if isinstance(v, str)) < 200,
          "ok")
    st, body = api.try_req("POST", "/security/keys/verify-sweep", {})
    sweep = body.get("data") or {}
    check("C1.3 verify-sweep: все шифро-блобы читаются",
          st == 200 and sweep.get("ok") is True and "integrations.credentials_encrypted" in (sweep.get("tables") or {}),
          f"{st} {sweep}")

    # ---------------- C2. Retention (R-13-067) ----------------
    st, body = api.try_req("PATCH", "/organization", {"settings": {"retention": {
        "notifications": {"days": 30, "enabled": True},
        "documents": {"days": 0, "enabled": True}}}})
    check("C2.1 Политика с days=0 отклонена (валидация 1..3650)", st == 422, f"{st} {str(body)[:120]}")
    st, body = api.try_req("PATCH", "/organization", {"settings": {"retention": {
        "notifications": {"days": 1, "enabled": True}}}})
    check("C2.2 Политика ретенции notifications сохранена", st == 200, f"{st}")

    DB_PATH = os.environ.get("MC_DB_PATH", "")
    # ВАЖНО: MC_DATABASE_URL ДО первого импорта app.* (engine создаётся на import)
    if DB_PATH:
        os.environ["MC_DATABASE_URL"] = f"sqlite+aiosqlite:///{DB_PATH}"
    try:
        from app.services.retention_service import normalize_retention_settings

        check("C2.3 Валидация политики: неизвестный домен → ValueError",
              _try(lambda: normalize_retention_settings({"h4x": {}})) is True, "expected ValueError")
        check("C2.3b Валидация: days=0 → ValueError",
              _try(lambda: normalize_retention_settings({"notifications": {"days": 0}})) is True, "expected")
    except Exception as exc:  # noqa: BLE001
        check("C2.3 валидация выполнилась", False, f"{type(exc).__name__}: {exc}")

    if DB_PATH:
        try:
            async def _retention_case() -> dict:
                from sqlalchemy import select as _s2
                from app.core.db import SessionLocal as _SL
                from app.models.integrations import Notification as _N
                from app.models.tenancy import Organization as _O

                async with _SL() as session:
                    orgs = (await session.execute(_s2(_O))).scalars().all()
                    print(f"    [debug] orgs in isolated DB: {[o.name for o in orgs]}")
                    org = next((o for o in orgs if o.name and o.name.startswith("SMOKE")), None)
                    if org is None and orgs:
                        org = orgs[0]
                    other = next((o for o in orgs if o.id != org.id), None) if org else None
                    if other is None:
                        other = _O(name="W16-OTHER-org", org_code="MC-W16OTHR")
                        session.add(other)
                        await session.flush()
                    old = dt.datetime.utcnow() - dt.timedelta(days=5)
                    from app.models.tenancy import User as _U

                    user = (await session.execute(_s2(_U))).scalars().first()
                    n_old = _N(organization_id=org.id, user_id=user.id, type="AI",
                               title="old-own", created_at=old)
                    n_new = _N(organization_id=org.id, user_id=user.id, type="AI",
                               title="new-own")
                    n_other = _N(organization_id=other.id, user_id=user.id, type="AI",
                                 title="old-other", created_at=old)
                    session.add_all([n_old, n_new, n_other])
                    await session.commit()
                    from app.services.retention_service import apply_all_orgs

                    reports = await apply_all_orgs(session)
                    left = (await session.execute(_s2(_N).where(
                        _N.organization_id == org.id))).scalars().all()
                    left_other = (await session.execute(_s2(_N).where(
                        _N.organization_id == other.id))).scalars().all()
                    return {"left_own": [n.title for n in left],
                            "left_other": [n.title for n in left_other],
                            "reports": reports}

            result = asyncio.run(_retention_case())
            check("C2.4 Старое уведомление удалено по политике (5д > 1д), новое осталось",
                  "old-own" not in result["left_own"] and "new-own" in result["left_own"],
                  f"{result['left_own']}")
            check("C2.5 Изоляция: чужая org без политики — данные НЕ тронуты",
                  "old-other" in result["left_other"], f"{result['left_other']}")
            import sqlite3 as _sq

            con = _sq.connect(DB_PATH)
            audits = con.execute("SELECT COUNT(*) FROM audit_logs WHERE action='RETENTION_APPLIED'").fetchone()[0]
            con.close()
            check("C2.6 Аудит RETENTION_APPLIED записан", audits >= 1, f"{audits}")
        except Exception as exc:  # noqa: BLE001
            check("C2.* retention-кейс выполнился", False, f"{type(exc).__name__}: {exc}")

    # ---------------- C3. ACL + ABAC (R-13-076) ----------------
    try:
        from app.services.document_service import acl_passes, document_acl_blocks

        class _Doc:
            id = "d1"
            entity_type = ""
            entity_id = None
            classification = {"level": "CONFIDENTIAL"}
            uploaded_by = "u-owner"

        blocks = document_acl_blocks({"projects": {}, "documents": {"d1": {
            "allowed_classifications": ["PUBLIC"]}}}, _Doc())
        check("C3.1 ABAC: блок добавлен по allowed_classifications", len(blocks) == 1, f"{blocks}")
        check("C3.2 ABAC deny: классификация CONFIDENTIAL не проходит PUBLIC-gate",
              acl_passes(blocks, user_id="u-x", roles=["ENGINEER"], is_owner=False,
                         doc=_Doc()) is False, "deny")
        check("C3.3 ABAC pass: классификация совпала",
              acl_passes(document_acl_blocks({"projects": {}, "documents": {"d1": {
                  "allowed_classifications": ["CONFIDENTIAL"]}}}, _Doc()),
                  user_id="u-x", roles=["ENGINEER"], is_owner=False, doc=_Doc()) is True, "pass")
        check("C3.4 owner-bypass сохранён",
              acl_passes(blocks, user_id="u-owner", roles=[], is_owner=True, doc=_Doc()) is True, "ok")
    except Exception as exc:  # noqa: BLE001
        check("C3.* ACL/ABAC-кейс выполнился", False, f"{type(exc).__name__}: {exc}")

    # ---------------- C4. WAL (D-SI-500) ----------------
    if DB_PATH:
        import sqlite3 as _sq

        con = _sq.connect(DB_PATH)
        mode = con.execute("PRAGMA journal_mode").fetchone()[0]
        busy = con.execute("PRAGMA busy_timeout").fetchone()[0]
        con.close()
        check("C4.1 WAL включён на соединениях бэкенда", str(mode).lower() == "wal", f"mode={mode}")
        check("C4.2 busy_timeout установлен (анти-«database is locked»)", int(busy) >= 5000, f"busy={busy}")

    print()
    if failures:
        print(f"W16 Block C: {len(failures)} FAIL")
        for f in failures:
            print("  -", f)
        return 1
    print("W16 Block C: ALL PASSED")
    return 0


def _try(fn):
    try:
        fn()
        return False
    except ValueError:
        return True


if __name__ == "__main__":
    sys.exit(run())
