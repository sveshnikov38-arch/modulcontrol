#!/usr/bin/env python3
"""Целевые тесты REBUILD W2-12D Этап B (RECREATED): неопределённый исход COMMIT (F1-1).

Требование постановки (§5): исключение из commit() НЕ означает автоматически rollback.
Три состояния: CONFIRMED_COMMIT / CONFIRMED_ROLLBACK / INDETERMINATE.
Синтетическое исключение ДО вызова COMMIT не считается доказательством корректности
обработки потери подтверждения ПОСЛЕ его отправки — поэтому сценарии моделируются
на РЕАЛЬНОМ поведении транзакции:

  1. КОММИТ РЕАЛЬНО ПРИМЕНИЛСЯ, подтверждение потеряно: session.commit() применяет
     транзакцию, ЗАТЕМ бросает исключение (моделирование потери ответа). Классификатор
     обязан вернуть CONFIRMED_COMMIT (проверка в новой сессии находит записи),
     файл сохранён, повтор с тем же ключом через HTTP возвращает ТА ЖЕ версию без
     нового файла/дубля (безопасное разрешение состояния);
  2. ПОДТВЕРЖДЁННЫЙ ROLLBACK: commit() падает ДО применения (моделирование отказа
     COMMIT, например SQLITE_BUSY), проверка новой сессии показывает отсутствие
     строк, rollback завершается — CONFIRMED_ROLLBACK; файл-сирота компенсируется
     (удаляется), состояние согласовано;
  3. НЕОПРЕДЕЛЁННЫЙ ИСХОД: commit() падает, проверка недоступна (БД не отвечает) —
     INDETERMINATE: файл СОХРАНЯЕТСЯ (удаление запрещено — F1-1), контракт 503
     VERSION_OUTCOME_INDETERMINATE; последующий повтор того же ключа безопасно
     разрешает состояние;
  4. absence-доказательство только для проверенного диалекта: для непроверенного
     диалекта отсутствие строки НЕ даёт CONFIRMED_ROLLBACK (→ INDETERMINATE);
  5. legacy без ключа: при неопределённом исходе файл сохраняется; повтор БЕЗ
     ключа создаёт новую версию — гарантии безопасного повтора не заявляются
     (документированное ограничение).

HTTP-контракт: повтор идемпотентного ключа после «потерянного подтверждения» →
200 той же версии (проверка через живой изолированный backend).

ИЗОЛЯЦИЯ: run_isolated (временная SQLite-БД, свой uvicorn, свой storage).
Запуск: /home/z/.venv/bin/python3 tests/run_isolated.py tests/regression_document_version_commit_outcome_w12d.py
"""
from __future__ import annotations

import asyncio
import os
import sqlite3
import sys
from pathlib import Path

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BACKEND_DIR)
sys.path.insert(0, os.path.join(BACKEND_DIR, "tests", "smoke"))

import datetime as dt  # noqa: E402

from smoke_common import Api, register_or_login  # noqa: E402

TAG = f"W12DB-{dt.datetime.now():%Y%m%d-%H%M%S}"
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


def build_xlsx(path: str, marker: str) -> str:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "Спецификация"
    ws.append(["Артикул", "Наименование", "Кол-во", "Ед.", "Цена"])
    ws.append([f"marker={marker}", "commit outcome", 1, "шт", 0])
    wb.save(path)
    return path


def db_count(db_path: str, sql: str, params: tuple = ()) -> int:
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        rows = con.execute(sql, params).fetchall()
        return int(rows[0][0]) if rows else 0
    finally:
        con.close()


def storage_file_count(storage_root: str) -> int:
    n = 0
    for _r, _d, files in os.walk(storage_root):
        n += len(files)
    return n


def main() -> int:
    DB_PATH = os.environ.get("MC_DB_PATH", "")
    STORAGE_ROOT = os.environ.get("MC_STORAGE_DIR", "")
    BASE = os.environ.get("MC_SMOKE_BASE", "")
    if not DB_PATH or not STORAGE_ROOT or not BASE:
        print("MC_DB_PATH/MC_STORAGE_DIR/MC_SMOKE_BASE не заданы — тест предназначен для run_isolated")
        return 2
    # in-process доступ к той же изолированной БД — env ДО импорта app-модулей
    os.environ.setdefault("MC_DATABASE_URL", f"sqlite+aiosqlite:///{DB_PATH}")

    print(f"\n=== REBUILD W2-12D Этап B: неопределённый исход COMMIT (TAG={TAG}) ===")

    # --- e2e подготовка: org A + документ v1 ---
    api = Api(register_or_login(Api()))
    me_a = api.data("GET", "/auth/me")
    org_a_id = (me_a.get("organization") or {}).get("id", "")
    tmp = Path(DB_PATH).parent
    f1 = build_xlsx(str(tmp / f"w12d-b-v1-{TAG}.xlsx"), TAG)
    with open(f1, "rb") as fh:
        resp = api.http.post("/documents/upload",
                             files={"file": (os.path.basename(f1), fh,
                                             "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
                             data={"document_type": "SPECIFICATION"})
    doc_id = resp.json()["data"]["id"]
    check("документ v1 создан (e2e)", bool(doc_id))

    from sqlalchemy import select
    from sqlalchemy.exc import OperationalError
    from sqlalchemy.ext.asyncio import AsyncSession

    from app.core.db import SessionLocal
    from app.models.documents import Document, DocumentVersion
    from app.services.commit_outcome import (CommitOutcome, VersionOutcomeIndeterminate,
                                             commit_with_outcome)
    from app.services.document_version_idempotency import (compensate_orphan_storage,
                                                           upload_version_idempotent,
                                                           verify_version_committed)
    from app.services.storage import get_storage

    DATA1 = open(f1, "rb").read()

    async def load_doc(session: AsyncSession) -> Document:
        return (await session.execute(
            select(Document).where(Document.id == doc_id,
                                   Document.organization_id == org_a_id))).scalars().one()

    async def scenarios() -> None:
        # ---------- 1. КОММИТ ПРИМЕНИЛСЯ, ПОДТВЕРЖДЕНИЕ ПОТЕРЯНО ----------
        print("\n▶ 1. Commit применился, подтверждение потеряно → CONFIRMED_COMMIT")
        files_before = storage_file_count(STORAGE_ROOT)
        key_lost = f"w12d-key-{TAG}-lost"
        async with SessionLocal() as session:
            doc = await load_doc(session)
            result = await upload_version_idempotent(
                session, document=doc, uploaded_by=None,
                file_name="lost.xlsx", data=DATA1, idempotency_key=key_lost)
            version_id = result.version.id
            storage_key = result.storage_key
            orig_commit = session.commit

            async def commit_then_raise() -> None:
                await orig_commit()  # транзакция РЕАЛЬНО применяется
                raise RuntimeError("COMMIT confirmation lost (после применения COMMIT)")

            session.commit = commit_then_raise  # type: ignore[method-assign]
            outcome = await commit_with_outcome(
                session, verify_committed=lambda: verify_version_committed(
                    org_a_id, doc_id, version_id))
            check("исход классифицирован как CONFIRMED_COMMIT", outcome is CommitOutcome.CONFIRMED_COMMIT,
                  str(outcome))
        check("версия существует в новой сессии (коммит применён)",
              db_count(DB_PATH, "SELECT COUNT(*) FROM document_versions WHERE id = ?", (version_id,)) == 1)
        check("файл версии сохранён", get_storage().__class__ is not None and os.path.exists(
            os.path.join(STORAGE_ROOT, storage_key)), storage_key[:120])
        # безопасное разрешение: HTTP-повтор с тем же ключом → та же версия
        headers = {"Idempotency-Key": key_lost}
        with open(f1, "rb") as fh:
            r = api.http.post(f"/documents/{doc_id}/versions",
                              files={"file": ("lost.xlsx", fh,
                                              "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
                              headers=headers)
        body = r.json()
        check("повтор с тем же ключом → 200 той же версии (не дубликат)",
              r.status_code == 200 and (body.get("data", {}).get("version") or {}).get("id") == version_id,
              f"st={r.status_code} {str(body)[:200]}")
        check("meta.idempotent_replay=true при разрешении",
              (body.get("meta") or {}).get("idempotent_replay") is True)
        check("новых файлов не создано при повторе", storage_file_count(STORAGE_ROOT) == files_before + 1,
              f"{files_before} → {storage_file_count(STORAGE_ROOT)}")

        # ---------- 2. ПОДТВЕРЖДЁННЫЙ ROLLBACK ----------
        print("\n▶ 2. Commit не применился, проверка видит отсутствие, rollback завершён → CONFIRMED_ROLLBACK")
        key_rb = f"w12d-key-{TAG}-rb"
        async with SessionLocal() as session:
            doc = await load_doc(session)
            result = await upload_version_idempotent(
                session, document=doc, uploaded_by=None,
                file_name="rollback.xlsx", data=DATA1, idempotency_key=key_rb)
            version_id_rb = result.version.id
            storage_key_rb = result.storage_key
            check("файл записан ДО коммита (постановка §4.3)",
                  os.path.exists(os.path.join(STORAGE_ROOT, storage_key_rb)), storage_key_rb[:120])

            async def commit_fails_before_apply() -> None:
                raise OperationalError("COMMIT", {}, Exception("database is locked (моделирование отказа COMMIT)"))

            session.commit = commit_fails_before_apply  # type: ignore[method-assign]
            outcome = await commit_with_outcome(
                session, verify_committed=lambda: verify_version_committed(
                    org_a_id, doc_id, version_id_rb))
            check("исход классифицирован как CONFIRMED_ROLLBACK",
                  outcome is CommitOutcome.CONFIRMED_ROLLBACK, str(outcome))
        check("версии нет в БД (транзакция завершилась без фиксации)",
              db_count(DB_PATH, "SELECT COUNT(*) FROM document_versions WHERE id = ?", (version_id_rb,)) == 0)
        comp = await compensate_orphan_storage(storage_key_rb)
        check("файл-сирота компенсирован после достоверного rollback", comp is None and not os.path.exists(
            os.path.join(STORAGE_ROOT, storage_key_rb)), f"comp={comp}")
        check("записи идемпотентности нет (атомарный rollback)",
              db_count(DB_PATH, "SELECT COUNT(*) FROM document_version_idempotency WHERE key_hash = "
                                "(SELECT key_hash FROM document_version_idempotency WHERE version_id = ?)",
                       (version_id_rb,)) == 0)

        # ---------- 3. НЕОПРЕДЕЛЁННЫЙ ИСХОД (проверка недоступна) ----------
        print("\n▶ 3. Проверка недоступна → INDETERMINATE: файл сохраняется, 503")
        key_ind = f"w12d-key-{TAG}-ind"
        async with SessionLocal() as session:
            doc = await load_doc(session)
            result = await upload_version_idempotent(
                session, document=doc, uploaded_by=None,
                file_name="indeterminate.xlsx", data=DATA1, idempotency_key=key_ind)
            version_id_ind = result.version.id
            storage_key_ind = result.storage_key

            async def commit_fails() -> None:
                raise OperationalError("COMMIT", {}, Exception("connection reset (моделирование)"))

            async def verify_unavailable() -> bool | None:
                return None  # БД недоступна — установить исход нельзя

            session.commit = commit_fails  # type: ignore[method-assign]
            outcome = await commit_with_outcome(session, verify_committed=verify_unavailable)
            check("исход классифицирован как INDETERMINATE", outcome is CommitOutcome.INDETERMINATE,
                  str(outcome))
        check("ФАЙЛ СОХРАНЁН при неопределённом исходе (F1-1: удаление запрещено)",
              os.path.exists(os.path.join(STORAGE_ROOT, storage_key_ind)), storage_key_ind[:120])
        exc = VersionOutcomeIndeterminate(
            "Исход фиксации версии не установлен",
            details={"document_id": doc_id, "storage_key": storage_key_ind})
        check("контракт 503 VERSION_OUTCOME_INDETERMINATE",
              exc.status_code == 503 and exc.code == "VERSION_OUTCOME_INDETERMINATE",
              f"{exc.status_code}/{exc.code}")
        # повтор с тем же ключом разрешает состояние (транзакция 3 не применилась —
        # создаётся единственная версия; дубля нет)
        headers = {"Idempotency-Key": key_ind}
        with open(f1, "rb") as fh:
            r = api.http.post(f"/documents/{doc_id}/versions",
                              files={"file": ("indeterminate.xlsx", fh,
                                              "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
                              headers=headers)
        body = r.json()
        created_ind = (body.get("data", {}).get("version") or {}).get("id") or ""
        check("повтор того же ключа после INDETERMINATE → 200 без дублей",
              r.status_code == 200 and created_ind not in ("", version_id_ind),
              f"st={r.status_code} {str(body)[:200]}")
        n_rows = db_count(DB_PATH, "SELECT COUNT(*) FROM document_version_idempotency WHERE document_id = ?", (doc_id,))
        n_versions = db_count(DB_PATH, "SELECT COUNT(*) FROM document_versions WHERE document_id = ?", (doc_id,))
        check("одна запись идемпотентности на ключ (без дублей)",
              n_rows == n_versions - 1, f"records={n_rows}, versions={n_versions}")

        # ---------- 4. absence-доказательство только для проверенного диалекта ----------
        print("\n▶ 4. Для непроверенного диалекта отсутствие строки → INDETERMINATE")
        async with SessionLocal() as session:
            doc = await load_doc(session)
            result = await upload_version_idempotent(
                session, document=doc, uploaded_by=None,
                file_name="pg-sim.xlsx", data=DATA1, idempotency_key=f"w12d-key-{TAG}-pg")

            async def commit_fails2() -> None:
                raise OperationalError("COMMIT", {}, Exception("server closed the connection (моделирование PG)"))

            async def verify_absent() -> bool | None:
                return False  # строка не найдена

            class _FakeDialect:
                name = "postgresql"  # НЕ проверенный диалект

            class _FakeBind:
                dialect = _FakeDialect()

            session.get_bind = lambda: _FakeBind()  # type: ignore[method-assign]
            session.commit = commit_fails2  # type: ignore[method-assign]
            outcome = await commit_with_outcome(session, verify_committed=verify_absent)
            check("PostgreSQL (NOT_VERIFIED): absence + rollback НЕ дают CONFIRMED_ROLLBACK",
                  outcome is CommitOutcome.INDETERMINATE, str(outcome))

        # ---------- 5. legacy без ключа ----------
        print("\n▶ 5. Legacy без ключа: файл сохраняется при INDETERMINATE; повтор = новая версия")
        async with SessionLocal() as session:
            doc = await load_doc(session)
            result = await upload_version_idempotent(
                session, document=doc, uploaded_by=None,
                file_name="legacy.xlsx", data=DATA1, idempotency_key=None)
            storage_key_leg = result.storage_key

            async def commit_fails3() -> None:
                raise OperationalError("COMMIT", {}, Exception("моделирование"))

            async def verify_unavailable2() -> bool | None:
                return None

            session.commit = commit_fails3  # type: ignore[method-assign]
            outcome = await commit_with_outcome(session, verify_committed=verify_unavailable2)
            check("legacy: исход INDETERMINATE", outcome is CommitOutcome.INDETERMINATE, str(outcome))
            check("legacy: файл сохранён (не удаляется)",
                  os.path.exists(os.path.join(STORAGE_ROOT, storage_key_leg)), storage_key_leg[:120])
        with open(f1, "rb") as fh:
            r = api.http.post(f"/documents/{doc_id}/versions",
                              files={"file": ("legacy.xlsx", fh,
                                              "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")})
        check("legacy-повтор без ключа = НОВАЯ версия (гарантии не заявляются)",
              r.status_code == 200, f"st={r.status_code}")

    asyncio.run(scenarios())

    print("\n▶ 6. Финансовый контур не затронут")
    check("costs/revenues пусты в изолированной БД (канон не затронут)",
          db_count(DB_PATH, "SELECT COUNT(*) FROM costs") == 0 and db_count(DB_PATH, "SELECT COUNT(*) FROM revenues") == 0)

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
