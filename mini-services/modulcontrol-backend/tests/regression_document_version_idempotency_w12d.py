#!/usr/bin/env python3
"""Целевые тесты REBUILD W2-12D Этап A (RECREATED): идемпотентность загрузки версий.

Матрица (постановка REBUILD W2-12D §4.1-§4.4, §7):

Идемпотентность с ключом:
  1. первый запрос с Idempotency-Key → 200, версия MAX+1; повтор с тем же
     ключом и тем же содержимым → 200, ТОТ ЖЕ version_id, нового файла нет,
     meta.idempotent_replay=true;
  2. тот же ключ + ДРУГОЕ содержимое → 409 IDEMPOTENCY_KEY_CONFLICT
     (машинно-читаемый код), новых версий/файлов нет; это же доказывает,
     что generic IdempotencyMiddleware не переигрывает путь (иначе был бы 200);
  3. новый ключ + идентичные байты → НОВАЯ намеренная версия (тот же sha256);
  4. конкурентные запросы с тем же ключом → ровно одна версия; ответы —
     200 с одним version_id либо retryable 409 IDEMPOTENCY_REQUEST_IN_PROGRESS;
  5. область уникальности: org B тем же ключом на своём документе создаёт
     СВОЮ версию; org B на документе org A → 404; переигрывание не может
     вернуть объект/контент другого документа или организации;
  6. пустой Idempotency-Key → 422 IDEMPOTENCY_KEY_INVALID;
  7. legacy без ключа: прежний контракт — каждый POST = новая версия.

Классификация 409 (§4.2):
  8. UNIQUE-нарушение распознаётся по коду драйвера/структуре пар
     таблица.колонка (не по имени индекса); NOT NULL — НЕ уникальность.

Компенсация storage (§4.3):
  9. сбой storage (read-only каталог) → 500 VERSION_UPLOAD_FAILED, версий нет,
     документ доступен; после восстановления прав загрузка с новым ключом
     успешна;
 10. компенсация идемпотентна: файл-сирота удаляется, файл с живой ссылкой
     сохраняется, ошибки удаления возвращаются (не замалчиваются).

Безопасность:
 11. RBAC: VIEWER (document.read без document.upload) → 403 и с ключом, и без;
 12. миграция применена: таблица document_version_idempotency + уникальный
     индекс области.

Финансовый канон: не затронут (Cost 753 340 COMMITTED на месте).

ИЗОЛЯЦИЯ: run_isolated (временная SQLite-БД, свой uvicorn, свой storage).
Рабочая БД, живой backend :3010 и постоянная SMOKE не используются.
Новые логи; старые логи W2-12D/R1 не имитируются (утрачены — см. отчёт).

Запуск: /home/z/.venv/bin/python3 tests/run_isolated.py tests/regression_document_version_idempotency_w12d.py
"""
from __future__ import annotations

import os
import sqlite3
import sys
from concurrent.futures import ThreadPoolExecutor

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BACKEND_DIR)
sys.path.insert(0, os.path.join(BACKEND_DIR, "tests", "smoke"))

import datetime as dt  # noqa: E402
import time  # noqa: E402

from smoke_common import Api, register_or_login  # noqa: E402

TAG = f"W12DA-{dt.datetime.now():%Y%m%d-%H%M%S}"
failures: list[str] = []
INFO: list[str] = []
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


def info(msg: str) -> None:
    print(f"  [INFO] {msg}")
    INFO.append(msg)


def db_rows(db_path: str, sql: str, params: tuple = ()) -> list:
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        return con.execute(sql, params).fetchall()
    finally:
        con.close()


def db_count(db_path: str, sql: str, params: tuple = ()) -> int:
    rows = db_rows(db_path, sql, params)
    return int(rows[0][0]) if rows else 0


def build_xlsx(path: str, marker: str, rows: list[tuple[str, str, float, str, float]]) -> str:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "Спецификация"
    ws.append(["Артикул", "Наименование", "Кол-во", "Ед.", "Цена"])
    ws.append([f"marker={marker}", "метаданные идемпотентности", 1, "шт", 0])
    for art, name, qty, unit, price in rows:
        ws.append([art, name, qty, unit, price])
    wb.save(path)
    return path


def upload_doc(api: Api, path: str) -> dict:
    with open(path, "rb") as fh:
        resp = api.http.post("/documents/upload",
                             files={"file": (os.path.basename(path), fh,
                                             "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
                             data={"document_type": "SPECIFICATION"})
    body = resp.json().get("data") or {}
    assert body.get("id"), f"upload failed: {resp.status_code} {str(body)[:300]}"
    return body


def upload_version(api: Api, doc_id: str, path: str, key: str | None = None) -> tuple[int, dict, dict]:
    """→ (status, data, full_body)"""
    headers = {"Idempotency-Key": key} if key is not None else {}
    with open(path, "rb") as fh:
        resp = api.http.post(f"/documents/{doc_id}/versions",
                             files={"file": (os.path.basename(path), fh,
                                             "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
                             headers=headers)
    try:
        body = resp.json()
    except Exception:
        body = {}
    return resp.status_code, body.get("data") or {}, body


def storage_file_count(storage_root: str) -> int:
    n = 0
    for _root, _dirs, files in os.walk(storage_root):
        n += len(files)
    return n


def main() -> int:
    DB_PATH = os.environ.get("MC_DB_PATH", "")
    STORAGE_ROOT = os.environ.get("MC_STORAGE_DIR", "")
    if not DB_PATH or not STORAGE_ROOT:
        print("MC_DB_PATH/MC_STORAGE_DIR не заданы — тест предназначен для run_isolated")
        return 2
    live_probe = "/home/z/wave2-wc/mini-services/modulcontrol-backend/data"
    if os.path.abspath(DB_PATH).startswith(os.path.abspath(live_probe)):
        print("ОШИБКА: MC_DB_PATH указывает на данные рабочего контура — изоляция не доказана")
        return 2
    # MC_DATABASE_URL для in-process проверки компенсации (та же изолированная БД,
    # env выставляется ДО импорта app-модулей)
    os.environ.setdefault("MC_DATABASE_URL", f"sqlite+aiosqlite:///{DB_PATH}")

    print(f"\n=== REBUILD W2-12D Этап A: идемпотентность загрузки версий (TAG={TAG}) ===")
    info(f"изоляция: MC_DB_PATH={DB_PATH}, MC_STORAGE_DIR={STORAGE_ROOT}")

    api = Api(register_or_login(Api()))
    me_a = api.data("GET", "/auth/me")
    org_a_id = (me_a.get("organization") or {}).get("id", "")
    assert org_a_id, "org A не определена"

    tmp = os.path.dirname(DB_PATH)
    f1 = build_xlsx(os.path.join(tmp, f"w12d-a-v1-{TAG}.xlsx"), TAG, [("ART-1", "Позиция 1", 2, "шт", 100)])
    f2 = build_xlsx(os.path.join(tmp, f"w12d-a-v2-{TAG}.xlsx"), TAG + "-B", [("ART-2", "Позиция 2", 5, "м", 50)])

    print("\n▶ 0. Миграция и схема")
    tables = {r[0] for r in db_rows(DB_PATH, "SELECT name FROM sqlite_master WHERE type='table'")}
    check("таблица document_version_idempotency создана миграцией", "document_version_idempotency" in tables)
    # защита области на уровне БД: прямая вставка дубликата (org, doc, key_hash) отклоняется.
    # В create_all-пути ограничение встроено в DDL (autoindex, sql=NULL), поэтому
    # проверяется ПОВЕДЕНИЕ, а не имя индекса; имя проверяется в migration-пути (Этап D).
    con0 = sqlite3.connect(DB_PATH)
    con0.execute("INSERT INTO document_version_idempotency (id, organization_id, document_id, key_hash, "
                 "content_sha256, file_name, created_at) VALUES ('w12d-dup-x', 'orgX', 'docX', 'khX', 'cX', 'f.xlsx', CURRENT_TIMESTAMP)")
    dup_rejected = False
    try:
        con0.execute("INSERT INTO document_version_idempotency (id, organization_id, document_id, key_hash, "
                     "content_sha256, file_name, created_at) VALUES ('w12d-dup-y', 'orgX', 'docX', 'khX', 'cY', 'f.xlsx', CURRENT_TIMESTAMP)")
    except sqlite3.IntegrityError:
        dup_rejected = True
    con0.rollback()
    con0.close()
    check("UNIQUE (organization_id, document_id, key_hash) отклоняет дубликат", dup_rejected)

    print("\n▶ 1. Первый запрос с ключом и повтор с тем же ключом/содержимым")
    doc = upload_doc(api, f1)
    doc_id = doc["id"]
    versions_before = db_count(DB_PATH, "SELECT COUNT(*) FROM document_versions WHERE document_id = ?", (doc_id,))
    files_before = storage_file_count(STORAGE_ROOT)
    key1 = f"w12d-key-{TAG}-1"
    st, data1, body1 = upload_version(api, doc_id, f1, key=key1)
    check("первый запрос с ключом → 200", st == 200, f"st={st} body={str(body1)[:200]}")
    v1_id = (data1.get("version") or {}).get("id")
    v1_number = (data1.get("version") or {}).get("version_number")
    check("версия создана MAX+1", v1_number == versions_before + 1, f"v={v1_number}, before={versions_before}")
    st, data2, body2 = upload_version(api, doc_id, f1, key=key1)
    check("повтор с тем же ключом+содержимым → 200", st == 200, f"st={st} {str(body2)[:200]}")
    v2_id = (data2.get("version") or {}).get("id")
    check("повтор возвращает ТОТ ЖЕ version_id", v2_id == v1_id, f"{v2_id} vs {v1_id}")
    check("meta.idempotent_replay=true при переигрывании",
          (body2.get("meta") or {}).get("idempotent_replay") is True, str(body2.get("meta"))[:120])
    check("новых версий не создано",
          db_count(DB_PATH, "SELECT COUNT(*) FROM document_versions WHERE document_id = ?", (doc_id,)) == versions_before + 1)
    check("новых файлов в storage нет", storage_file_count(STORAGE_ROOT) == files_before + 1,
          f"{files_before} → {storage_file_count(STORAGE_ROOT)}")
    rec = db_rows(DB_PATH, "SELECT version_id, content_sha256 FROM document_version_idempotency WHERE document_id = ?", (doc_id,))
    check("запись идемпотентности связана с версией", len(rec) == 1 and rec[0][0] == v1_id, str(rec)[:200])

    print("\n▶ 2. Тот же ключ + другое содержимое → 409 IDEMPOTENCY_KEY_CONFLICT")
    files_after_v1 = storage_file_count(STORAGE_ROOT)
    st, _data, body = upload_version(api, doc_id, f2, key=key1)
    err = body.get("error") or {}
    check("повтор с другим содержимым → 409", st == 409, f"st={st} {str(body)[:200]}")
    check("машинно-читаемый код IDEMPOTENCY_KEY_CONFLICT", err.get("code") == "IDEMPOTENCY_KEY_CONFLICT", str(err)[:200])
    check("дублирующихся версий нет",
          db_count(DB_PATH, "SELECT COUNT(*) FROM document_versions WHERE document_id = ?", (doc_id,)) == versions_before + 1)
    check("файлов в storage не прибавилось", storage_file_count(STORAGE_ROOT) == files_after_v1)

    print("\n▶ 3. Новый ключ + идентичное содержимое → новая намеренная версия")
    st, data3, body3 = upload_version(api, doc_id, f1, key=f"w12d-key-{TAG}-2")
    check("новый ключ с теми же байтами → 200", st == 200, f"st={st} {str(body3)[:200]}")
    v3_id = (data3.get("version") or {}).get("id")
    v3_number = (data3.get("version") or {}).get("version_number")
    check("создана СЛЕДУЮЩАЯ версия (N+2)", v3_number == versions_before + 2 and v3_id != v1_id,
          f"v={v3_number} id={v3_id} vs {v1_id}")
    sha1 = db_rows(DB_PATH, "SELECT sha256 FROM document_versions WHERE id = ?", (v1_id,))
    sha3 = db_rows(DB_PATH, "SELECT sha256 FROM document_versions WHERE id = ?", (v3_id,))
    check("sha256 версий совпадает (одинаковые байты, разные операции)", bool(sha1) and sha1[0][0] == sha3[0][0])

    print("\n▶ 4. Конкурентные запросы с тем же ключом → одна версия")
    key_c = f"w12d-key-{TAG}-conc"
    versions_pre_conc = db_count(DB_PATH, "SELECT COUNT(*) FROM document_versions WHERE document_id = ?", (doc_id,))
    results: list[tuple[int, str, str]] = []

    def _conc_upload(_i: int) -> None:
        s, d, b = upload_version(api, doc_id, f1, key=key_c)
        results.append((s, (d.get("version") or {}).get("id") or "", (b.get("error") or {}).get("code") or ""))

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(_conc_upload, range(4)))
    created = [r for r in results if r[0] == 200]
    conflicts = [r for r in results if r[0] == 409]
    check("есть минимум один успешный ответ", len(created) >= 1, str(results)[:300])
    check("успешные ответы вернули ОДИН и тот же version_id",
          len({r[1] for r in created}) == 1, str(created)[:300])
    check("все 409 — retryable IDEMPOTENCY_REQUEST_IN_PROGRESS",
          all(r[2] == "IDEMPOTENCY_REQUEST_IN_PROGRESS" for r in conflicts), str(conflicts)[:300])
    versions_post_conc = db_count(DB_PATH, "SELECT COUNT(*) FROM document_versions WHERE document_id = ?", (doc_id,))
    check("создана ровно ОДНА версия на операцию",
          versions_post_conc == versions_pre_conc + 1, f"{versions_pre_conc} → {versions_post_conc}")
    dup = db_rows(DB_PATH, "SELECT version_id, COUNT(*) FROM document_version_idempotency "
                           "WHERE document_id = ? GROUP BY version_id HAVING COUNT(*) > 1", (doc_id,))
    check("записи идемпотентности не дублируют version_id", not dup, str(dup)[:200])

    print("\n▶ 5. Область уникальности: организация и документ")
    reg2 = Api().req("POST", "/auth/register", {
        "email": f"{TAG.lower()}@orgb-w12d.modulcontrol.ru", "password": "w12d-orgb-2026",
        "first_name": "Вторая", "last_name": "Организация",
        "organization_name": f"{TAG} Org B"})[1]["data"]
    api_b = Api(reg2["access_token"])
    me_b = api_b.data("GET", "/auth/me")
    org_b_id = (me_b.get("organization") or {}).get("id", "")
    check("org B зарегистрирована и изолирована", bool(org_b_id) and org_b_id != org_a_id, f"{org_b_id} vs {org_a_id}")
    doc_b = upload_doc(api_b, f1)
    st, data_b, _ = upload_version(api_b, doc_b["id"], f1, key=key1)
    check("тот же ключ в другой организации на своём документе → своя версия (скоп не глобальный)",
          st == 200 and (data_b.get("version") or {}).get("id") not in ("", v1_id), f"st={st}")
    st_b_foreign, _d, body_b_foreign = upload_version(api_b, doc_id, f1, key=f"w12d-key-{TAG}-foreign")
    check("org B на документе org A → 404 (существование не раскрывается)", st_b_foreign == 404, f"st={st_b_foreign}")
    check("чужой документ не вернул версий org A", not ((_d.get("version") or {}).get("id")), str(_d)[:120])
    # повтор того же ключа org B с другим содержимым → 409 по СОБСТВЕННОЙ записи org B
    st_b2, _d2, body_b2 = upload_version(api_b, doc_b["id"], f2, key=key1)
    err_b2 = body_b2.get("error") or {}
    import hashlib as _hl
    f1_sha = _hl.sha256(open(f1, 'rb').read()).hexdigest()
    check("повтор ключа org B с другим содержимым → 409 по собственной записи",
          st_b2 == 409 and err_b2.get("code") == "IDEMPOTENCY_KEY_CONFLICT"
          and (err_b2.get("details") or {}).get("expected_content_sha256") == f1_sha,
          f"st={st_b2} {str(body_b2)[:200]}")
    # ключ, использованный ТОЛЬКО org A (key_c + f1), org B пробует с ДРУГИМ содержимым (f2):
    # корректный скоп → 200 (своя версия); протечка скопа → 409/replay версии org A
    st_b3, data_b3, body_b3 = upload_version(api_b, doc_b["id"], f2, key=key_c)
    check("записи org A не протекают в скоп org B (чужой ключ с новым контентом → своя версия)",
          st_b3 == 200 and (data_b3.get("version") or {}).get("id") not in ("", v1_id),
          f"st={st_b3} {str(body_b3)[:200]}")

    print("\n▶ 6. Пустой/некорректный ключ → 422 IDEMPOTENCY_KEY_INVALID")
    st, _d, body = upload_version(api, doc_id, f1, key="")
    check("пустой ключ → 422", st == 422, f"st={st} {str(body)[:160]}")
    check("код IDEMPOTENCY_KEY_INVALID", (body.get("error") or {}).get("code") == "IDEMPOTENCY_KEY_INVALID",
          str(body.get("error"))[:160])
    st, _d, body = upload_version(api, doc_id, f1, key="x" * 200)
    check("слишком длинный ключ → 422", st == 422, f"st={st}")

    print("\n▶ 7. Legacy без ключа — прежний контракт")
    legacy_before = db_count(DB_PATH, "SELECT COUNT(*) FROM document_versions WHERE document_id = ?", (doc_id,))
    st1, d1, _ = upload_version(api, doc_id, f1)
    st2, d2, _ = upload_version(api, doc_id, f1)
    legacy_after = db_count(DB_PATH, "SELECT COUNT(*) FROM document_versions WHERE document_id = ?", (doc_id,))
    check("два POST без ключа → две НОВЫЕ версии", st1 == 200 and st2 == 200 and legacy_after == legacy_before + 2,
          f"{legacy_before} → {legacy_after}")
    check("идемпотентность без ключа НЕ заявляется (разные version_id)",
          (d1.get("version") or {}).get("id") != (d2.get("version") or {}).get("id"))

    print("\n▶ 8. Классификация конфликтов: драйвер-коды, не имя индекса")
    from app.core.db_errors import classify_unique_violation, is_unique_violation  # noqa: E402

    con = sqlite3.connect(DB_PATH)
    con.execute("CREATE TABLE w12d_probe (a TEXT NOT NULL, b TEXT UNIQUE)")
    nn_info = None
    try:
        con.execute("INSERT INTO w12d_probe VALUES (NULL, 'x')")
    except sqlite3.IntegrityError as e:
        nn_info = classify_unique_violation(e)
    con.execute("INSERT INTO w12d_probe VALUES ('y', 'x')")
    uq_info = None
    try:
        con.execute("INSERT INTO w12d_probe VALUES ('z', 'x')")
    except sqlite3.IntegrityError as e:
        uq_info = classify_unique_violation(e)
    con.execute("CREATE TABLE w12d_dv (id TEXT, document_id TEXT, version_number INT)")
    con.execute("CREATE UNIQUE INDEX ux_w12d ON w12d_dv(document_id, version_number)")
    con.execute("INSERT INTO w12d_dv VALUES ('i1','d1',1)")
    pair_ok = False
    try:
        con.execute("INSERT INTO w12d_dv VALUES ('i2','d1',1)")
    except sqlite3.IntegrityError as e:
        pair_ok = is_unique_violation(e, table="w12d_dv", columns=("document_id", "version_number"))
        other_table_ok = not is_unique_violation(e, table="documents")
    con.close()
    check("NOT NULL не классифицируется как уникальность", nn_info is None, str(nn_info)[:120])
    check("UNIQUE классифицируется (код драйвера/структура)", uq_info is not None, str(uq_info)[:120])
    check("пары таблица.колонка связываются с ограничением", bool(pair_ok), str(pair_ok)[:120])
    check("чужая таблица не выдаётся за свою (защита от ложного 409)", bool(other_table_ok))

    print("\n▶ 9. Сбой storage → 500, состояние согласовано")
    doc2 = upload_doc(api, f1)
    doc2_id = doc2["id"]
    versions_2 = db_count(DB_PATH, "SELECT COUNT(*) FROM document_versions WHERE document_id = ?", (doc2_id,))
    # NEW: chmod каталога ИМЕННО этого документа (файлы версий создаются в
    # org-*/doc-*/; права корня storage на запись нового файла не влияют)
    doc_storage_dir = os.path.join(STORAGE_ROOT, f"org-{org_a_id}", f"doc-{doc2_id}")
    assert os.path.isdir(doc_storage_dir), f"каталог документа отсутствует: {doc_storage_dir}"
    mode_before = os.stat(doc_storage_dir).st_mode
    os.chmod(doc_storage_dir, 0o500)
    try:
        st, _d, body = upload_version(api, doc2_id, f2, key=f"w12d-key-{TAG}-ro")
        err = body.get("error") or {}
        check("сбой storage → 500 VERSION_UPLOAD_FAILED", st == 500 and err.get("code") == "VERSION_UPLOAD_FAILED",
              f"st={st} {str(body)[:200]}")
        check("версий не прибавилось (rollback)",
              db_count(DB_PATH, "SELECT COUNT(*) FROM document_versions WHERE document_id = ?", (doc2_id,)) == versions_2)
        check("записей идемпотентности не осталось (атомарность записи+версии)",
              db_count(DB_PATH, "SELECT COUNT(*) FROM document_version_idempotency WHERE document_id = ?", (doc2_id,)) == 0)
        st_doc = api.data("GET", f"/documents/{doc2_id}/processing-status") or {}
        check("документ остался доступен", bool(st_doc.get("id")), str(st_doc)[:120])
    finally:
        os.chmod(doc_storage_dir, mode_before)
    st, data_ro, _ = upload_version(api, doc2_id, f2, key=f"w12d-key-{TAG}-ro2")
    check("после восстановления прав загрузка с новым ключом успешна", st == 200, f"st={st}")

    print("\n▶ 10. Компенсация идемпотентна; живые ссылки не удаляются")
    import asyncio  # noqa: E402

    from app.services.document_version_idempotency import compensate_orphan_storage  # noqa: E402

    async def _comp() -> list:
        out: list = []
        orphan = f"org-x/doc-x/orphan-{TAG}.bin"
        p = os.path.join(STORAGE_ROOT, orphan)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as fh:
            fh.write(b"orphan")
        out.append(await compensate_orphan_storage(orphan))
        out.append(not os.path.exists(p))
        live_key = db_rows(DB_PATH, "SELECT storage_key FROM document_versions ORDER BY created_at DESC LIMIT 1")[0][0]
        live_path = os.path.join(STORAGE_ROOT, live_key)
        out.append(await compensate_orphan_storage(live_key))
        out.append(os.path.exists(live_path))
        out.append(await compensate_orphan_storage(f"missing-{TAG}.bin"))
        return out

    comp = asyncio.run(_comp())
    check("файл-сирота удалён (compensation_error=None)", comp[0] is None and comp[1] is True, str(comp[:2])[:160])
    check("файл с живой ссылкой сохранён (skipped)", comp[2] is None and comp[3] is True, str(comp[2:4])[:160])
    check("отсутствующий ключ — без ошибки", comp[4] is None, str(comp[4])[:160])

    print("\n▶ 11. RBAC: VIEWER без document.upload → 403")
    roles = api.data("GET", "/roles") or []
    viewer_role = next((r for r in roles if (r.get("name") or "") == "VIEWER"), None)
    check("роль VIEWER доступна в справочнике org A", bool(viewer_role))
    viewer_username = f"{TAG.lower().replace('@', '').replace('-', '')}viewer"[:60]
    api.req("POST", "/users", {"username": viewer_username, "password": "w12d-viewer-2026",
                               "first_name": "Вера", "last_name": "Наблюдатель",
                               "role_id": viewer_role["id"]})
    org_code = me_a.get("organization", {}).get("org_code", "")
    vlogin = api.req("POST", "/auth/employee-login",
                     {"company_code": org_code, "login": viewer_username,
                      "password": "w12d-viewer-2026"})[1]["data"]
    viewer_api = Api(vlogin["access_token"])
    st, _d, body = upload_version(viewer_api, doc_id, f1, key=f"w12d-key-{TAG}-viewer")
    check("VIEWER с ключом → 403", st == 403, f"st={st} {str(body)[:160]}")
    st, _d, body = upload_version(viewer_api, doc_id, f1)
    check("VIEWER без ключа → 403", st == 403, f"st={st}")

    print("\n▶ 12. Финансовый контур не затронут (изолированная БД пуста — без seed)")
    costs_now = db_count(DB_PATH, "SELECT COUNT(*) FROM costs")
    revenues_now = db_count(DB_PATH, "SELECT COUNT(*) FROM revenues")
    check("документный контур не создал costs/revenues (канон не затронут)",
          costs_now == 0 and revenues_now == 0, f"costs={costs_now}, revenues={revenues_now}")
    info("полная сверка финансового канона (753 340/763 340/82 000/502 250) — Этап D, "
         "regression_financial_canon на изолированной канонической копии БД")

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
