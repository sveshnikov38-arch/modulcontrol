#!/usr/bin/env python3
"""W9 W1+W2 acceptance suite (G1, 2026-11-02) — Addendum R2 T1–T20 (применимые).

Два уровня:
  A. Сервисный (этот процесс, изолированная fixture-копия БД W1/W2 контура):
     переходы, fail-closed, идемпотентность, append-only, read_verified,
     serve-логика, RBAC-матрица, миграция up/down, инварианты.
  B. HTTP (изолированный backend :3020, WRITE_LOCKDOWN=1 — живой контур):
     auth, tenant isolation, 409 на seed-заглушку, блокировка POST/GET файлов
     кодом WRITE_LOCKDOWN_ACTIVE, provenance-summary/history, enrichment списка.

Изоляция: fixture-копия isolated БД (data-w12/...w12-fixture.db) во временном
каталоге; каноническая БД/storage не участвуют. MODULCONTROL_LIVE_MODE удаляется
из окружения процесса (правило SIH storage_isolation).
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.request
import urllib.error
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))
sys.path.insert(0, str(BACKEND_DIR / "tests"))

W12_DB = BACKEND_DIR / "data-w12" / "modulcontrol-w12.db"
W12_STORAGE = BACKEND_DIR / "data-w12" / "storage"
# W17-FINAL S5: каноническая (governed) БД перенесена на PolarFS governed-live;
# порядок резолюции: env MC_LIVE_DB_PATH → governed-live (тот же паттерн, что в
# regression_truth_persistence). Канонический репозиторий data/ БД не содержит.
CANONICAL_DB = Path(os.environ.get("MC_LIVE_DB_PATH")
                    or "/tmp/my-project/governed-live/modulcontrol.db")

RESULTS: list[dict] = []


def check(tid: str, name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append({"id": tid, "name": name, "result": "PASS" if ok else "FAIL", "detail": detail})
    print(f"[{'PASS' if ok else 'FAIL'}] {tid} {name} {detail}")


def setup_fixture() -> tuple[Path, Path]:
    """Fixture-копия изолированной БД + отдельный tmp storage для write-тестов.

    W17-FINAL S5: снапшот data-w12 — W12-эры (alembic e7f8a9b0c1d2, ноя 2).
    Копия ДОГОНЯЕТСЯ до текущего head дерева миграций (alembic upgrade head
    на копии; исходник не изменяется) — схема фиксстуры синхронна коду
    (с ноября колонки created_by/updated_by обязательны в моделях)."""
    tmp = Path(tempfile.mkdtemp(prefix="mc-w12-fixture-"))
    db_path = tmp / "fixture.db"
    shutil.copy2(W12_DB, db_path)
    storage = tmp / "storage"
    shutil.copytree(W12_STORAGE, storage)
    env = dict(os.environ)
    env["DATABASE_URL"] = f"sqlite+aiosqlite:///{db_path}"
    r = subprocess.run(
        [sys.executable, "-m", "alembic", "-c", str(BACKEND_DIR / "alembic.ini"),
         "upgrade", "head"],
        cwd=str(BACKEND_DIR), env=env, capture_output=True, text=True, timeout=180)
    if r.returncode != 0:
        raise RuntimeError(f"fixture alembic upgrade head failed: {r.stderr[-400:]}")
    return db_path, storage


def set_app_env(db_path: Path, storage: Path) -> None:
    os.environ.pop("MODULCONTROL_LIVE_MODE", None)
    os.environ.pop("MODULCONTROL_WRITE_LOCKDOWN", None)  # сервисные тесты: middleware off, lockdown контура не трогаем
    os.environ["MODULCONTROL_DATABASE_URL"] = f"sqlite+aiosqlite:///{db_path}"
    os.environ["MODULCONTROL_STORAGE_DIR"] = str(storage)
    os.environ["MC_BACKUP_OFFSITE_DIR"] = str(db_path.parent / "offsite")
    os.environ["MC_KIT_AUTO_ENABLED"] = "0"


tmp_root = [None]


def main() -> int:
    tmp_root[0] = Path(tempfile.mkdtemp(prefix="mc-w12-suite-"))
    db_path, storage = setup_fixture()
    set_app_env(db_path, storage)

    import jwt

    from app.core.permissions import PERMISSION_CODES, SYSTEM_ROLES, has_permission
    from app.services import provenance as prov
    from app.services.storage import (
        StorageFileNotFound, StorageIntegrityError, read_verified_sync,
    )

    JWT_SECRET = "w12-isolated-jwt-secret-20261102"
    OWNER_USER, OWNER_ORG = "f856019c-f837-4b22-a930-99609819e6b3", "6bc26831-e505-4cd7-b0da-6cc7cabfd2a1"
    # org-владелец seed-документов (для HTTP-тестов 409 на заглушку); ADMIN org 259c4ce0
    SEED_ORG = "259c4ce0-51b9-4fa1-96df-b96fb116e330"
    SEED_USER = "61871dfe-9d8a-4146-90aa-abf5572a618a"  # admin@modulcontrol.ru (ADMIN)

    def make_token(user_id: str = OWNER_USER, org: str = OWNER_ORG) -> str:
        return jwt.encode({"sub": user_id, "org": org, "typ": "access",
                           "exp": int(time.time()) + 3600}, JWT_SECRET, algorithm="HS256")

    # ============ Сервисный уровень ============
    from app.core.db import SessionLocal
    from sqlalchemy import select
    from app.models.documents import Document, DocumentVersion

    async def svc_tests() -> None:
        # --- T6/T7: классификация 221+6 на fixture (унаследована от --apply) ---
        async with SessionLocal() as session:
            versions = (await session.execute(select(DocumentVersion))).scalars().all()
            n_orig = sum(1 for v in versions if v.provenance == "ORIGINAL" and v.file_state == "VERIFIED")
            n_seed = sum(1 for v in versions if v.provenance == "SYNTHETIC_DEMO")
            n_seed_corrupt = sum(1 for v in versions if v.provenance == "SYNTHETIC_DEMO" and v.file_state == "FILE_CORRUPTED")
            check("T6", "221 regular: ORIGINAL + VERIFIED", n_orig == 221, f"got {n_orig}")
            check("T7", "6 stubs: SYNTHETIC_DEMO + FILE_CORRUPTED", n_seed == 6 and n_seed_corrupt == 6,
                  f"seeds={n_seed} corrupted={n_seed_corrupt}")
            seed = next(v for v in versions if (v.storage_key or "").startswith("seed/"))
            basis = seed.provenance_basis or {}
            check("T7b", "stub SHA в basis, НЕ в verified_sha256",
                  bool(basis.get("physical_stub_sha256")) and seed.verified_sha256 is None,
                  f"basis_stub={str(basis.get('physical_stub_sha256'))[:12]} verified={seed.verified_sha256}")

            # --- T2: разрешённые переходы ---
            v = next(v for v in versions if v.file_state == "VERIFIED" and v.provenance == "ORIGINAL")
            r = await prov.record_transition(
                session, version=v, new_provenance=v.provenance,
                new_file_state=prov.FILE_STATE_FILE_MISSING,
                basis_kind="VERIFIED_LOST", basis_summary="T2: VERIFIED→FILE_MISSING",
                evidence_refs=[], actor_type="SYSTEM", source="SCRIPT")
            check("T2a", "VERIFIED → FILE_MISSING разрешён", r["transitioned"] is True)
            r = await prov.record_transition(
                session, version=v, new_provenance=v.provenance,
                new_file_state=prov.FILE_STATE_FILE_CORRUPTED,
                basis_kind="SHA_MISMATCH", basis_summary="T2: FILE_MISSING→FILE_CORRUPTED (повторная потеря)",
                evidence_refs=[], actor_type="SYSTEM", source="SCRIPT")
            check("T2b", "FILE_MISSING → FILE_CORRUPTED разрешён", r["transitioned"] is True)
            r = await prov.record_transition(
                session, version=v, new_provenance=v.provenance,
                new_file_state=prov.FILE_STATE_VERIFIED,
                basis_kind="RECOVERY_VERIFIED", basis_summary="T2: FILE_CORRUPTED→VERIFIED (восстановление)",
                evidence_refs=[], actor_type="SYSTEM", verified_sha256=v.sha256,
                verified_source=prov.VERIFIED_SOURCE_RECONCILIATION, source="SCRIPT")
            check("T2c", "FILE_CORRUPTED → VERIFIED разрешён", r["transitioned"] is True)

            # --- T4: идемпотентность (no-op skip) ---
            r = await prov.record_transition(
                session, version=v, new_provenance=v.provenance,
                new_file_state=prov.FILE_STATE_VERIFIED,
                basis_kind="SHA_VERIFICATION", basis_summary="T4: повтор",
                evidence_refs=[], actor_type="SYSTEM", source="SCRIPT")
            check("T4", "Повтор того же исхода — no-op (без нового события)",
                  r["transitioned"] is False)

            # --- T3: запрещённые переходы (fail-closed) ---
            async def expect_forbidden(tid, label, **kw):
                try:
                    await prov.record_transition(session, **kw)
                    check(tid, label, False, "переход НЕ был заблокирован")
                except prov.ProvenanceTransitionForbidden as exc:
                    check(tid, label, True, exc.code)
                # БЕЗ rollback: валидация fail-closed происходит ДО любых записей —
                # откатывать нечего, а rollback истекает объекты сессии
                # (sync-доступ к expired-атрибутам в async-контексте запрещён).

            await expect_forbidden(
                "T3a", "ORIGINAL → UNKNOWN запрещён", version=v,
                new_provenance=None, new_file_state=prov.FILE_STATE_VERIFIED,
                basis_kind="SHA_VERIFICATION", basis_summary="T3")
            await expect_forbidden(
                "T3b", "ORIGINAL → SYNTHETIC_DEMO без owner-решения запрещён", version=v,
                new_provenance="SYNTHETIC_DEMO", new_file_state=prov.FILE_STATE_VERIFIED,
                basis_kind="RECONCILIATION", basis_summary="T3")
            seed_v = next(x for x in versions if x.provenance == "SYNTHETIC_DEMO")
            await expect_forbidden(
                "T3c", "SYNTHETIC_DEMO → ORIGINAL без owner-решения запрещён", version=seed_v,
                new_provenance="ORIGINAL", new_file_state=prov.FILE_STATE_FILE_CORRUPTED,
                basis_kind="RECONCILIATION", basis_summary="T3")
            # NOT_PROVIDED fixture: версия без файла
            v_np = next(x for x in versions if x.provenance == "ORIGINAL" and x.file_state == "VERIFIED")
            await prov.record_transition(
                session, version=v_np, new_provenance=v_np.provenance,
                new_file_state=prov.FILE_STATE_NOT_PROVIDED if False else prov.FILE_STATE_FILE_MISSING,
                basis_kind="VERIFIED_LOST", basis_summary="fixture: имитация отсутствия",
                evidence_refs=[], actor_type="SYSTEM", source="SCRIPT")
            await session.commit()
            await session.refresh(v_np)
            # вручную ставим NOT_PROVIDED через прямой SQL нельзя (единственная точка — record_transition),
            # поэтому NOT_PROVIDED→FILE_MISSING проверяем на уровне валидатора графа:
            try:
                prov._assert_transition_allowed(
                    "ORIGINAL", "ORIGINAL", prov.FILE_STATE_NOT_PROVIDED, prov.FILE_STATE_FILE_MISSING,
                    owner_decision=False)
                check("T3d", "NOT_PROVIDED → FILE_MISSING запрещён", False, "не заблокирован")
            except prov.ProvenanceTransitionForbidden as exc:
                check("T3d", "NOT_PROVIDED → FILE_MISSING запрещён", True, exc.code)
            try:
                prov._assert_transition_allowed(
                    "ORIGINAL", "ORIGINAL", prov.FILE_STATE_VERIFIED, prov.FILE_STATE_NOT_PROVIDED,
                    owner_decision=False)
                check("T3e", "* → NOT_PROVIDED запрещён", False, "не заблокирован")
            except prov.ProvenanceTransitionForbidden:
                check("T3e", "* → NOT_PROVIDED запрещён", True)
            # owner_decision разрешает смену конкретного provenance (единственное исключение)
            try:
                prov._assert_transition_allowed(
                    "ORIGINAL", "SYNTHETIC_DEMO", prov.FILE_STATE_VERIFIED, prov.FILE_STATE_FILE_CORRUPTED,
                    owner_decision=True)
                check("T3f", "Смена provenance с owner_decision разрешена (граф)", True)
            except prov.ProvenanceTransitionForbidden as exc:
                check("T3f", "Смена provenance с owner_decision разрешена (граф)", False, exc.code)
            await session.rollback()

            # --- T5: append-only (триггеры + отсутствие UPDATE/DELETE в коде) ---
            con = sqlite3.connect(db_path)
            any_id = con.execute("SELECT id FROM audit_logs LIMIT 1").fetchone()[0]
            for op, sql in (("UPDATE", "UPDATE audit_logs SET action='HACK' WHERE id=?"),
                            ("DELETE", "DELETE FROM audit_logs WHERE id=?")):
                try:
                    con.execute(sql, (any_id,))
                    con.commit()
                    check(f"T5{op[0]}", f"{op} audit_logs заблокирован триггером", False, "прошёл!")
                except sqlite3.IntegrityError as exc:
                    check(f"T5{op[0]}", f"{op} audit_logs заблокирован триггером",
                          "append-only" in str(exc), str(exc)[:60])
            con.close()
            # grep: в app/ нет UPDATE/DELETE по audit_logs вне provenance-инварианта
            import re as _re
            pattern = _re.compile(r"(update|delete)\(\s*AuditLog|update\(AuditLog", _re.IGNORECASE)
            violations = []
            for py in (BACKEND_DIR / "app").rglob("*.py"):
                text = py.read_text(errors="ignore")
                if pattern.search(text):
                    violations.append(str(py))
            check("T5g", "Нет UPDATE/DELETE AuditLog в app-коде", not violations, str(violations))

            # --- T5b: атомарность — сбой аудита откатывает состояние (§3.7) ---
            from unittest.mock import patch
            # T5b: перечитываем объект (после commit/rollback атрибуты expired —
            # sync-доступ запрещён; правило этого сьюта: свежий SELECT перед чтением)
            v2 = (await session.execute(select(DocumentVersion).where(
                DocumentVersion.provenance == "ORIGINAL",
                DocumentVersion.file_state == "VERIFIED"))).scalars().first()
            await session.refresh(v2)
            before = (v2.file_state, v2.verified_sha256)
            with patch("app.services.provenance.AuditLog", side_effect=RuntimeError("audit boom")):
                try:
                    await prov.record_transition(
                        session, version=v2, new_provenance=v2.provenance,
                        new_file_state=prov.FILE_STATE_FILE_MISSING,
                        basis_kind="VERIFIED_LOST", basis_summary="T5b",
                        evidence_refs=[], actor_type="SYSTEM", source="SCRIPT")
                    await session.commit()
                    check("T5b", "Сбой аудита → rollback состояния", False, "исключения не было")
                except RuntimeError:
                    await session.rollback()
                    await session.refresh(v2)
                    after = (v2.file_state, v2.verified_sha256)
                    check("T5b", "Сбой аудита → rollback состояния", before == after,
                          f"before={before[0]} after={after[0]}")

            # --- T16: аудит успеха — событие с полным контрактом ---
            r = await prov.record_transition(
                session, version=v2, new_provenance=v2.provenance,
                new_file_state=prov.FILE_STATE_FILE_MISSING,
                basis_kind="VERIFIED_LOST", basis_summary="T16: потеря",
                evidence_refs=[{"kind": "STORAGE_KEY", "value": v2.storage_key}],
                actor_type="SYSTEM", actor_user_id="tester", source="SCRIPT")
            await session.commit()
            # перечитываем после commit (expired): свежий SELECT
            v2 = (await session.execute(select(DocumentVersion).where(
                DocumentVersion.id == r["version_id"]))).scalars().first()
            con = sqlite3.connect(db_path)
            row = con.execute(
                "SELECT old_value, new_value, entity_type, action, organization_id FROM audit_logs "
                "WHERE action='PROVENANCE_TRANSITION' AND entity_id=? ORDER BY created_at DESC LIMIT 1",
                (v2.id,)).fetchone()
            con.close()
            ok16 = row is not None
            if ok16:
                new_block = json.loads(row[1])
                ok16 = (row[3] == "PROVENANCE_TRANSITION" and row[2] == "DOCUMENT_VERSION"
                        and set(new_block.keys()) >= {"provenance", "file_state", "verified_source",
                                                      "verified_sha256", "basis", "actor"}
                        and set(new_block["basis"].keys()) >= {"kind", "summary", "evidence_refs"}
                        and set(new_block["actor"].keys()) >= {"type", "user_id"}
                        and row[4] == v2.organization_id)
            check("T16", "Аудит PROVENANCE_TRANSITION: строгий JSON-контракт (R2 §3.1)", ok16)
            # --- T16 restore: перечитали v2 выше; restores VERIFIED ---
            r = await prov.record_transition(
                session, version=v2, new_provenance=v2.provenance,
                new_file_state=prov.FILE_STATE_VERIFIED,
                basis_kind="RECOVERY_VERIFIED", basis_summary="T16 restore",
                evidence_refs=[], actor_type="SYSTEM", verified_sha256=v2.sha256,
                verified_source=prov.VERIFIED_SOURCE_RECONCILIATION, source="SCRIPT")
            await session.commit()

        # --- T8–T11: read_verified ---
        good_key = "seed/CONTRACT/c3f6c384-a32e-4457-b20d-e23b477367c0.pdf"
        data = open(storage / good_key, "rb").read()
        good_sha = hashlib.sha256(data).hexdigest()
        out = read_verified_sync(good_key, good_sha, len(data))
        check("T8", "read_verified success", out == data)
        try:
            read_verified_sync("org-6bc26831-e505-4cd7-b0da-6cc7cabfd2a1/no-such/дир/v1-x.txt", None, None)
            check("T9", "read_verified missing → StorageFileNotFound", False)
        except StorageFileNotFound:
            check("T9", "read_verified missing → StorageFileNotFound", True)
        try:
            read_verified_sync(good_key, "0" * 64, len(data))
            check("T10", "read_verified SHA mismatch → StorageIntegrityError", False)
        except StorageIntegrityError as exc:
            check("T10", "read_verified SHA mismatch → StorageIntegrityError",
                  exc.actual_sha256 == good_sha)
        try:
            read_verified_sync(good_key, good_sha, len(data) + 1)
            check("T11", "read_verified size mismatch → StorageIntegrityError", False)
        except StorageIntegrityError as exc:
            check("T11", "read_verified size mismatch → StorageIntegrityError",
                  exc.actual_size == len(data))

        # --- T13/T14: serve_file — синтетика не отдаётся; нет side effects FS ---
        async with SessionLocal() as session:
            from app.api.v1.documents import serve_file
            from fastapi import HTTPException
            from app.services.storage import get_storage
            from app.models.documents import Document as _D

            seed_v = (await session.execute(select(DocumentVersion).where(
                DocumentVersion.storage_key == good_key))).scalars().first()
            seed_doc = (await session.execute(select(_D).where(
                _D.id == seed_v.document_id))).scalars().first()
            url = await get_storage().signed_url(
                good_key, org_id=seed_doc.organization_id, user_id="tester")
            from urllib.parse import urlparse, parse_qs
            qs = parse_qs(urlparse(url).query)
            snap_before = sorted(str(p.relative_to(storage)) for p in storage.rglob("*"))
            try:
                await serve_file(key=good_key, expires=int(qs["expires"][0]),
                                 signature=qs["signature"][0], org=seed_doc.organization_id,
                                 uid="tester", session=session, request=None)
                check("T13", "serve_file синтетики → 409", False, "файл отдался!")
            except HTTPException as exc:
                check("T13", "serve_file синтетики → 409", exc.status_code == 409,
                      f"status={exc.status_code}")
            snap_after = sorted(str(p.relative_to(storage)) for p in storage.rglob("*"))
            check("T14", "GET-download не создаёт каталоги/файлы", snap_before == snap_after,
                  f"delta={len(snap_after) - len(snap_before)}")

            # --- T12: signed URL 403/404/410 (логика serve_file) ---
            try:
                await serve_file(key=good_key, expires=0, signature="", org="", uid="",
                                 session=session, request=None)
                check("T12a", "Без подписи → 403", False)
            except HTTPException as exc:
                check("T12a", "Без подписи → 403", exc.status_code == 403)
            try:
                # перечитываем seed_doc (serve_file в T13 закоммитил сессию — атрибуты expired)
                seed_doc = (await session.execute(select(_D).where(
                    _D.id == seed_doc.id))).scalars().first()
                await serve_file(key=good_key, expires=int(time.time()) - 10,
                                 signature="bad", org=seed_doc.organization_id, uid="tester",
                                 session=session, request=None)
                check("T12b", "Просроченная ссылка → 410", False)
            except HTTPException as exc:
                check("T12b", "Просроченная ссылка → 410", exc.status_code == 410)
            ok_v = next(x for x in (await session.execute(select(DocumentVersion))).scalars().all()
                        if x.provenance == "ORIGINAL" and x.file_state == "VERIFIED")
            ok_doc = (await session.execute(select(_D).where(_D.id == ok_v.document_id))).scalars().first()
            url = await get_storage().signed_url(ok_v.storage_key, org_id=ok_doc.organization_id, user_id="tester")
            qs = parse_qs(urlparse(url).query)
            try:
                await serve_file(key=ok_v.storage_key, expires=int(qs["expires"][0]),
                                 signature="0" * 32, org=ok_doc.organization_id, uid="tester",
                                 session=session, request=None)
                check("T12c", "Плохая подпись → 403", False)
            except HTTPException as exc:
                check("T12c", "Плохая подпись → 403", exc.status_code == 403)
            # чужая org: валидная подпись для ЧУЖОЙ org, файл другой организации → 404
            con_t12 = sqlite3.connect(db_path)
            foreign_row = con_t12.execute(
                "SELECT v.storage_key, d.organization_id FROM document_versions v "
                "JOIN documents d ON d.id = v.document_id "
                "WHERE d.organization_id != ? AND v.storage_key NOT LIKE 'seed/%' LIMIT 1",
                (OWNER_ORG,)).fetchone()
            con_t12.close()
            if foreign_row:
                f_key, f_org = foreign_row
                url2 = await get_storage().signed_url(f_key, org_id=OWNER_ORG, user_id=OWNER_USER)
                qs2 = parse_qs(urlparse(url2).query)
                try:
                    await serve_file(key=f_key, expires=int(qs2["expires"][0]),
                                     signature=qs2["signature"][0], org=OWNER_ORG, uid=OWNER_USER,
                                     session=session, request=None)
                    check("T12d", "Чужая org (валидная подпись) → 404", False)
                except HTTPException as exc:
                    check("T12d", "Чужая org (валидная подпись) → 404", exc.status_code == 404)
            else:
                check("T12d", "Чужая org (валидная подпись) → 404", False, "нет чужих строк в fixture")

            # --- T15: RBAC documents.verify ---
            owner_all = set(SYSTEM_ROLES["OWNER"])
            admin_all = set(SYSTEM_ROLES["ADMIN"])
            check("T15a", "OWNER владеет document.verify", has_permission(owner_all, "document.verify"))
            check("T15b", "ADMIN владеет document.verify", has_permission(admin_all, "document.verify"))
            for role in ("SALES_MANAGER", "ENGINEER", "VIEWER", "AUDITOR", "FINANCIAL_MANAGER"):
                if has_permission(set(SYSTEM_ROLES[role]), "document.verify"):
                    check("T15c", f"{role} НЕ владеет document.verify (default-deny)", False)
                    break
            else:
                check("T15c", "Не-административные роли НЕ владеют document.verify (default-deny)", True)
            check("T15d", "document.verify есть в каталоге прав",
                  "document.verify" in PERMISSION_CODES)

        # --- T18: финансовый SUM INVARIANT на fixture ---
        con = sqlite3.connect(db_path)
        po = con.execute("SELECT id, total FROM purchase_orders WHERE number='PO-2025-0192'").fetchone()
        pos_sum = con.execute("SELECT COALESCE(SUM(quantity*unit_price),0) FROM purchase_order_items WHERE purchase_order_id=?", (po[0],)).fetchone()[0]
        committed = con.execute("SELECT COALESCE(SUM(amount),0) FROM costs WHERE source_type='PURCHASE_ORDER' AND source_id=? AND status='COMMITTED'", (po[0],)).fetchone()[0]
        act = con.execute("SELECT amount FROM acts WHERE number='АКТ-2025-0044'").fetchone()[0]
        rev_act = con.execute("SELECT amount FROM revenues WHERE source_type='ACT' AND source_id=(SELECT id FROM acts WHERE number='АКТ-2025-0044')").fetchone()[0]
        check("T18", "SUM INVARIANT: PO header=753340, positions=763340, committed=753340, АКТ=502250, revenue=502250",
              po[1] == 753340 and pos_sum == 763340 and committed == 753340 and act == 502250 and rev_act == 502250)
        # --- T19: исторические SHA не изменены (vs каноническая БД) ---
        canon = sqlite3.connect(f"file:{CANONICAL_DB}?mode=ro", uri=True)
        canon_shas = dict(canon.execute("SELECT id, sha256 FROM document_versions").fetchall())
        canon.close()
        fixture_shas = dict(con.execute("SELECT id, sha256 FROM document_versions").fetchall())
        con.close()
        check("T19", "document_versions.sha256 исторически сохранены (227/227)",
              canon_shas == fixture_shas and len(fixture_shas) == 227)

    asyncio.run(svc_tests())

    # --- T17: миграция downgrade/upgrade на scratch-копии ---
    scratch = tmp_root[0] / "migration-scratch.db"
    shutil.copy2(db_path, scratch)
    env = dict(os.environ)
    env["DATABASE_URL"] = f"sqlite+aiosqlite:///{scratch}"
    env.pop("MODULCONTROL_DATABASE_URL", None)
    r1 = subprocess.run(["/home/z/.venv/bin/python3", "-m", "alembic", "-c", str(BACKEND_DIR / "alembic.ini"), "downgrade", "-1"],
                        cwd=BACKEND_DIR, env=env, capture_output=True, text=True, timeout=300)
    con = sqlite3.connect(scratch)
    rev_after_down = con.execute("SELECT version_num FROM alembic_version").fetchone()[0]
    cols_down = {c[1] for c in con.execute("PRAGMA table_info(document_versions)")}
    trg_down = {t[0] for t in con.execute("SELECT name FROM sqlite_master WHERE type='trigger'")}
    con.close()
    # W17-FINAL S5: жёсткие e7f8a9b0c1d2/d1e2f3a4b5c6-ожидания устарели —
    # дерево миграций выросло (w17rls001a, w17schema001). T17 перецелен на
    # ФАКТИЧЕСКИЙ хвост цепочки: downgrade -1 снимает ровно то, что ввела
    # последняя ревизия (w17schema001: audit-колонки document_types +
    # FK organizations.parent_org_id), upgrade head восстанавливает; аудит-
    # триггеры e7f8a9b0c1d2 живут на всём цикле (их downgrade -1 не трогает).
    from alembic.config import Config as _ACfg
    from alembic.script import ScriptDirectory as _AScript
    _sd = _AScript.from_config(_ACfg(str(BACKEND_DIR / "alembic.ini")))
    _heads = _sd.walk_revisions("base", "heads")
    _chain = [rev.revision for rev in _heads][::-1]  # base -> head
    _head_rev = _chain[-1]
    _penult = _chain[-2] if len(_chain) >= 2 else None
    con2 = sqlite3.connect(scratch)
    _dt_cols_down = {c[1] for c in con2.execute("PRAGMA table_info(document_types)")}
    con2.close()
    down_ok = (rev_after_down == _penult
               and "created_by" not in _dt_cols_down
               and "audit_logs_no_update" in trg_down  # старые триггеры не снимаются хвостом цепочки
               and r1.returncode == 0)
    check("T17a", "Миграция downgrade: audit-колонки последней ревизии сняты, старые триггеры живы", down_ok,
          f"rev={rev_after_down} expected={_penult} rc={r1.returncode}")
    r2 = subprocess.run(["/home/z/.venv/bin/python3", "-m", "alembic", "-c", str(BACKEND_DIR / "alembic.ini"), "upgrade", "head"],
                        cwd=BACKEND_DIR, env=env, capture_output=True, text=True, timeout=300)
    con = sqlite3.connect(scratch)
    rev_after_up = con.execute("SELECT version_num FROM alembic_version").fetchone()[0]
    cols_up = {c[1] for c in con.execute("PRAGMA table_info(document_versions)")}
    trg_up = {t[0] for t in con.execute("SELECT name FROM sqlite_master WHERE type='trigger'")}
    con.close()
    con2 = sqlite3.connect(scratch)
    _dt_cols_up = {c[1] for c in con2.execute("PRAGMA table_info(document_types)")}
    con2.close()
    up_ok = (rev_after_up == _head_rev
             and {"provenance", "file_state", "verified_at",
                  "verified_sha256", "verified_source", "provenance_basis"} <= cols_up
             and {"audit_logs_no_update", "audit_logs_no_delete"} <= trg_up
             and "created_by" in _dt_cols_up
             and r2.returncode == 0)
    check("T17b", "Миграция upgrade: колонки и триггеры восстановлены, head восстановлен", up_ok,
          f"rev={rev_after_up} expected={_head_rev} rc={r2.returncode}")

    # --- T20 (статическая часть): фронтенд обрабатывает 409/403/404/410 ---
    fe_registry = Path("/home/z/my-project/src/components/mc/views/documents.tsx")
    fe_badge = Path("/home/z/my-project/src/components/mc/provenance-badge.tsx")
    fe_viewer = Path("/home/z/my-project/src/components/mc/document-viewer.tsx")
    t20_ok = (fe_badge.exists() and "DOCUMENT_FILE_CORRUPTED" in fe_registry.read_text(errors="ignore")
              and "provenance" in fe_registry.read_text(errors="ignore").lower()
              and "provenance" in fe_viewer.read_text(errors="ignore").lower())
    check("T20", "Фронтенд: ProvenanceBadge + обработка 409/403/404 (статическая проверка; E2E — браузером)", t20_ok)

    # ============ HTTP уровень (живой изолированный контур) ============
    # W17-FINAL S5: контур самодостаточен — если W12_BASE_URL не задан, набор
    # САМ поднимает uvicorn на fixture-копии (WRITE_LOCKDOWN=1 — «живой контур»,
    # JWT-секрет набора, MAINTENANCE_SCHEDULER_DISABLED — детерминизм) и гасит
    # его после H-сценария. Внешний контур (:3020 W12-эры) больше не требуется.
    _http_child: subprocess.Popen | None = None
    _base_env = os.environ.get("W12_BASE_URL", "")
    if _base_env:
        BASE = _base_env
    else:
        import socket as _socket
        _s = _socket.socket()
        _s.bind(("127.0.0.1", 0))
        _port = _s.getsockname()[1]
        _s.close()
        _env = dict(os.environ)
        _env.update({
            "MODULCONTROL_DATABASE_URL": f"sqlite+aiosqlite:///{db_path}",
            "MODULCONTROL_STORAGE_DIR": str(storage),
            "MC_BACKUP_OFFSITE_DIR": str(db_path.parent / "offsite"),
            "MODULCONTROL_WRITE_LOCKDOWN": "1",
            "MC_JWT_SECRET": JWT_SECRET,
            "MC_SEED_DEMO_ON_START": "false",
            "MC_MAINTENANCE_SCHEDULER_DISABLED": "true",
            "MODULCONTROL_TEST_STORAGE_ROOT": str(db_path.parent),
        })
        _env.pop("DATABASE_URL", None)
        _log_fh = open(db_path.parent / "http-uvicorn.log", "w", encoding="utf-8")
        _http_child = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1",
             "--port", str(_port), "--log-level", "warning", "--no-proxy-headers"],
            cwd=str(BACKEND_DIR), env=_env, stdout=_log_fh, stderr=subprocess.STDOUT)
        _log_fh.close()
        import urllib.request as _ureq
        _deadline = time.time() + 120
        while True:
            if _http_child.poll() is not None:
                raise RuntimeError("HTTP-контур упал при старте (см. http-uvicorn.log)")
            try:
                with _ureq.urlopen(f"http://127.0.0.1:{_port}/health", timeout=3) as _r:
                    if _r.status == 200:
                        break
            except Exception:
                pass
            if time.time() > _deadline:
                raise RuntimeError("HTTP-контур не ответил за 120s")
            time.sleep(0.4)
        BASE = f"http://127.0.0.1:{_port}"

    def http(method: str, path: str, token: str | None = None, expect_body: bool = True):
        req = urllib.request.Request(BASE + path, method=method)
        if token:
            req.add_header("Authorization", f"Bearer {token}")
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, resp.read()
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read()

    def jhttp(method: str, path: str, token: str | None = None):
        status, body = http(method, path, token)
        try:
            return status, json.loads(body)
        except Exception:
            return status, {}

    try:
        token = make_token()
        s, payload = jhttp("GET", "/api/v1/documents/provenance-summary", token)
        # tenant isolation: OWNER видит только СВОЮ org (6bc26831 = 216 версий)
        ok_h = s == 200 and payload.get("data", {}).get("total_versions") == 216
        check("H1", "GET provenance-summary: 200, 216 версий своей org (tenant isolation)", ok_h,
              f"status={s} total={payload.get('data', {}).get('total_versions')}")
        eff = payload.get("data", {}).get("by_effective_classification", {})
        check("H1b", "summary OWNER-org: ORIGINAL=216 (все VERIFIED, без чужих org)",
              eff.get("ORIGINAL") == 216 and sum(eff.values()) == 216, str(eff))
        s, _ = jhttp("GET", "/api/v1/documents/provenance-summary")
        check("H2", "Без токена → 401", s == 401, f"status={s}")
        # seed-документ org 259c4ce0: 409 на выдачу ссылки (токен пользователя ЭТОЙ org)
        seed_token = make_token(user_id=SEED_USER, org=SEED_ORG)
        con = sqlite3.connect(db_path)
        seed_doc_id = con.execute(
            "SELECT d.id FROM documents d JOIN document_versions v ON v.document_id=d.id "
            "WHERE v.storage_key LIKE 'seed/%' AND d.organization_id=? LIMIT 1",
            (SEED_ORG,)).fetchone()[0]
        con.close()
        s, payload = jhttp("GET", f"/api/v1/documents/{seed_doc_id}/download", seed_token)
        err_code = payload.get("error", {}).get("code")
        check("H3", "GET download seed-заглушки → 409 DOCUMENT_FILE_CORRUPTED",
              s == 409 and err_code == "DOCUMENT_FILE_CORRUPTED", f"status={s} code={err_code}")
        # кросс-org download: OWNER другой org → 404 (не раскрывает существование)
        s, payload = jhttp("GET", f"/api/v1/documents/{seed_doc_id}/download", token)
        check("H3b", "GET download чужого seed-документа → 404", s == 404, f"status={s}")
        # POST verify → WRITE_LOCKDOWN_ACTIVE (живой контур lockdown)
        s, payload = jhttp("POST", f"/api/v1/documents/{seed_doc_id}/verify", token)
        err_code = payload.get("error", {}).get("code")
        check("H4", "POST verify под WRITE_LOCKDOWN=1 → 403 WRITE_LOCKDOWN_ACTIVE",
              s == 403 and err_code == "WRITE_LOCKDOWN_ACTIVE", f"status={s} code={err_code}")
        # GET files → WRITE_LOCKDOWN_ACTIVE (в реестре mutating GET)
        s, payload = jhttp("GET", "/api/v1/documents/files/seed/CONTRACT/x.pdf?expires=1&signature=x&org=o&uid=u", token)
        err_code = payload.get("error", {}).get("code")
        check("H5", "GET files под WRITE_LOCKDOWN=1 → 403 WRITE_LOCKDOWN_ACTIVE",
              s == 403 and err_code == "WRITE_LOCKDOWN_ACTIVE", f"status={s} code={err_code}")
        # provenance-history seed-документа (токен org-владельца): события есть
        s, payload = jhttp("GET", f"/api/v1/documents/{seed_doc_id}/provenance-history", seed_token)
        events = payload.get("data", {}).get("events", [])
        ok_h6 = s == 200 and len(events) >= 1 and all(
            e.get("action") == "PROVENANCE_TRANSITION" for e in events)
        check("H6", "GET provenance-history: события append-only видны", ok_h6, f"status={s} events={len(events)}")
        # tenant isolation: документ чужой org → 404
        con = sqlite3.connect(db_path)
        foreign_doc = con.execute(
            "SELECT d.id FROM documents d WHERE d.organization_id != ? LIMIT 1",
            (OWNER_ORG,)).fetchone()[0]
        con.close()
        s, _ = jhttp("GET", f"/api/v1/documents/{foreign_doc}/provenance-history", token)
        check("T1", "Кросс-org provenance-history → 404 (tenant isolation)", s == 404, f"status={s}")
        # enrichment списка (envelope: data — список); org 6bc26831 — все soft-deleted,
        # живые документы — в org 259c4ce0 (7 шт., включая seed)
        s, payload = jhttp("GET", "/api/v1/documents?page=1&page_size=5", seed_token)
        data = payload.get("data")
        items = data if isinstance(data, list) else (data or {}).get("items", [])
        with_prov = [i for i in items if isinstance(i.get("provenance"), dict)]
        ok_h7 = s == 200 and items and with_prov and all(
            set(p.keys()) >= {"provenance", "file_state", "effective_classification"}
            for p in [i["provenance"] for i in with_prov])
        check("H7", "GET /documents: provenance-enrichment в реестре", ok_h7,
              f"status={s} items={len(items)} with_prov={len(with_prov)}")
    except Exception as exc:  # noqa: BLE001
        check("H*", "HTTP-уровень (живой контур)", False, f"backend недоступен: {type(exc).__name__}: {exc}")
    finally:
        if _http_child is not None:
            _http_child.terminate()
            try:
                _http_child.wait(timeout=15)
            except subprocess.TimeoutExpired:
                _http_child.kill()
                _http_child.wait(timeout=10)

    # ============ Итог ============
    fails = [r for r in RESULTS if r["result"] == "FAIL"]
    print("=" * 70)
    print(f"TOTAL: {len(RESULTS)} | PASS: {len(RESULTS) - len(fails)} | FAIL: {len(fails)}")
    for f in fails:
        print(f"FAILED: {f['id']} {f['name']} {f['detail']}")
    out = Path(os.environ.get("W12_RESULTS", "/tmp/w9-w1w2-test-results.json"))
    out.write_text(json.dumps(RESULTS, ensure_ascii=False, indent=1))
    print(f"results: {out}")
    return 0 if not fails else 1


if __name__ == "__main__":
    raise SystemExit(main())
