#!/usr/bin/env python3
"""MODULCONTROL — инструмент миграции ключей шифрования (JWT/Fernet разделение).

СТАТУС: подготовлен циклом "JWT/FERNET MIGRATION READINESS" (см. runbook §17).
Запуск на РАБОЧЕЙ БД — только по явной команде владельца в рамках одобренной
миграции. Инструмент автономен: не импортирует app.* (нет побочных эффектов
конфигурации/БД), stdlib + cryptography.

Что делает
----------
  inventory   read-only классификация всех зашифрованных значений по пяти
              состояниям (значения и ключи никогда не печатаются)
  migrate     OLD source → NEW source: decrypt(old) → re-encrypt(new) →
              round-trip проверка → UPDATE в ОДНОЙ транзакции → manifest
  reverse     откат по manifest: decrypt(new) → re-encrypt(old) → UPDATE

Схемы шифрования (точно как app/services/connectors.py):
  json-dict : Fernet(json.dumps(dict, ensure_ascii=False))  — users.mfa_secret,
              integrations.credentials_encrypted
  raw       : Fernet(str)                                   — webhook_endpoints.secret_encrypted
  Вывод ключа: Fernet(base64(sha256(key_source))) — точная реплика _fernet().

Пять состояний классификации (Phase 2 требования):
  EMPTY_INTENTIONAL   NULL или пустая строка — не трогается никогда
  OLD_KEY_OK          расшифровывается СТАРЫМ источником — кандидат миграции
  NEW_KEY_OK          уже мигрировано (расшифровывается НОВЫМ) — skip (идемпотентность)
  UNREADABLE          структурно валидный Fernet-токен, не читается ни одним
                      известным ключом — НЕ трогается (по умолчанию блокирует --apply)
  NOT_TOKEN           не Fernet-токен вовсе (мусор/чужой формат) — НЕ трогается

Отказы и безопасность:
  - plaintext никогда не выводится; в manifest — только sha256-отпечатки
    (12 hex) блобов и key-source, row-id, счётчики;
  - ошибка расшифрования НИКОГДА не заменяет ciphertext пустой строкой;
  - --apply выполняется в одной транзакции: сбой процесса = откат, БД не менялась;
  - повторный запуск на мигрированной БД — no-op (файл БД байт-в-байт);
  - reverse требует manifest и возвращает исходные plaintext-ы под старый ключ.

Exit codes: 0 — успех; 2 — стоп-критерий (ничего не изменено); 3 — частичный
успех (были UNREADABLE/NOT_TOKEN, миграция остальных выполнена — только при
--skip-unreadable); 64 — ошибка использования.

Примеры (изолированная БД):
  python3 key_migration_tool.py inventory --db /tmp/test.db \
      --old-source "$OLD" --new-source "$NEW"
  python3 key_migration_tool.py migrate --db /tmp/test.db \
      --old-source "$OLD" --new-source "$NEW" --apply
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import sqlite3
import sys
import time
from dataclasses import dataclass, field

from cryptography.fernet import Fernet, InvalidToken

TOOL_VERSION = "1.0"

# (таблица, колонка, схема) — карта хранения зашифрованных данных
FIELD_MAP: list[tuple[str, str, str]] = [
    ("users", "mfa_secret", "json-dict"),
    ("integrations", "credentials_encrypted", "json-dict"),
    ("webhook_endpoints", "secret_encrypted", "raw"),
]

EMPTY_INTENTIONAL = "EMPTY_INTENTIONAL"
OLD_KEY_OK = "OLD_KEY_OK"
NEW_KEY_OK = "NEW_KEY_OK"
UNREADABLE = "UNREADABLE"
NOT_TOKEN = "NOT_TOKEN"


class MigrationStop(Exception):
    """Стоп-критерий внутри транзакции — гарантирует rollback перед выходом."""


def derive_key(key_source: str) -> bytes:
    """Точная реплика connectors._fernet(): sha256(source) → urlsafe-b64 → Fernet key."""
    return base64.urlsafe_b64encode(hashlib.sha256(key_source.encode()).digest())


def fingerprint(secret: str) -> str:
    """Отпечаток key-source для manifest/логов: первые 12 hex sha256 (значение не восстанавливается
    практически для высокоэнтропийных ключей; публичный дефолт и так известен)."""
    return hashlib.sha256(secret.encode()).hexdigest()[:12]


def encrypt_json_dict(obj: dict, key: bytes) -> str:
    return Fernet(key).encrypt(json.dumps(obj, ensure_ascii=False).encode()).decode()


def encrypt_raw(value: str, key: bytes) -> str:
    return Fernet(key).encrypt((value or "").encode()).decode()


@dataclass
class RowState:
    table: str
    column: str
    row_id: str
    status: str
    blob_len: int = 0
    blob_sha256: str = ""  # sha256 ciphertext (не plaintext)


@dataclass
class FieldReport:
    table: str
    column: str
    scheme: str
    total_rows: int = 0
    states: dict = field(default_factory=dict)

    def add(self, st: str) -> None:
        self.states[st] = self.states.get(st, 0) + 1


def open_db(db_path: str, readonly: bool) -> sqlite3.Connection:
    if not os.path.exists(db_path):
        raise FileNotFoundError(f"БД не найдена: {db_path}")
    uri = f"file:{db_path}?mode={'ro' if readonly else 'rw'}"
    con = sqlite3.connect(uri, uri=True)
    con.execute("PRAGMA foreign_keys = ON")
    return con


def classify(blob: str | None, old_key: bytes, new_key: bytes) -> str:
    """Классификация одного значения без вывода содержимого."""
    if blob is None or blob == "":
        return EMPTY_INTENTIONAL
    # Структурная валидность Fernet-токена: urlsafe-b64 + версия 0x80
    try:
        raw = base64.urlsafe_b64decode(blob + "=" * (-len(blob) % 4))
        if not raw or raw[0] != 0x80:
            return NOT_TOKEN
    except Exception:
        return NOT_TOKEN
    # Порядок проверки: NEW первым (идемпотентность повторных запусков),
    # затем OLD. Различение "неверный ключ" vs "повреждённый" на уровне
    # Fernet невозможно (оба = InvalidToken после структурной валидности) —
    # поэтому UNREADABLE честно означает "не читается известными ключами".
    for key, st in ((new_key, NEW_KEY_OK), (old_key, OLD_KEY_OK)):
        try:
            Fernet(key).decrypt(blob.encode())
            return st
        except InvalidToken:
            continue
        except Exception:
            continue
    return UNREADABLE


def inventory(db_path: str, old_source: str, new_source: str) -> list[FieldReport]:
    con = open_db(db_path, readonly=True)
    old_key, new_key = derive_key(old_source), derive_key(new_source)
    reports = []
    for table, column, scheme in FIELD_MAP:
        try:
            cur = con.execute(f"SELECT COUNT(*) FROM {table}")
            total = cur.fetchone()[0]
        except sqlite3.OperationalError as e:
            print(f"[STOP] Таблица {table} недоступна: {e}")
            con.close()
            raise SystemExit(2)
        rep = FieldReport(table, column, scheme, total)
        try:
            cur = con.execute(f"SELECT {column} FROM {table}")
        except sqlite3.OperationalError as e:
            print(f"[STOP] Колонка {table}.{column} недоступна: {e}")
            con.close()
            raise SystemExit(2)
        for (blob,) in cur.fetchall():
            rep.add(classify(blob, old_key, new_key))
        reports.append(rep)
    con.close()
    return reports


def print_reports(reports: list[FieldReport]) -> None:
    print(f"{'таблица.колонка':44} {'схема':10} {'всего':>5}  состояния")
    for r in reports:
        st = "  ".join(f"{k}×{v}" for k, v in sorted(r.states.items()))
        print(f"{r.table + '.' + r.column:44} {r.scheme:10} {r.total_rows:>5}  {st or '(пусто)'}")


def write_manifest(db_path: str, manifest: dict) -> str:
    mpath = db_path + ".key-migration-manifest.json"
    with open(mpath, "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
    os.chmod(mpath, 0o600)
    return mpath


def read_manifest(db_path: str) -> dict:
    mpath = db_path + ".key-migration-manifest.json"
    if not os.path.exists(mpath):
        print(f"[STOP] Manifest не найден: {mpath} (reverse без manifest невозможен)")
        raise SystemExit(2)
    with open(mpath, encoding="utf-8") as f:
        return json.load(f)


def migrate(db_path: str, old_source: str, new_source: str, apply: bool,
            skip_unreadable: bool) -> int:
    old_key, new_key = derive_key(old_source), derive_key(new_source)
    reports = inventory(db_path, old_source, new_source)
    print("=== Инвентаризация ДО миграции ===")
    print_reports(reports)

    blockers = sum(r.states.get(UNREADABLE, 0) + r.states.get(NOT_TOKEN, 0) for r in reports)
    pending = sum(r.states.get(OLD_KEY_OK, 0) for r in reports)
    already = sum(r.states.get(NEW_KEY_OK, 0) for r in reports)
    if pending == 0:
        print(f"[OK] Кандидатов миграции нет (OLD_KEY_OK=0, уже мигрировано NEW_KEY_OK={already}). "
              f"Изменения не требуются — идемпотентный no-op.")
        return 0
    if blockers and not skip_unreadable:
        print(f"[STOP] Найдено нечитаемых значений: {blockers}. Миграция заблокирована: "
              f"такие записи НЕ будут перезаписаны и требуют решения владельца "
              f"(повторный enroll для mfa_secret / пересоздание credentials). "
              f"Для миграции остальных с оставлением нечитаемых без изменений используйте --skip-unreadable.")
        return 2

    if not apply:
        print(f"[DRY-RUN] Было бы мигрировано {pending} значений (запуск с --apply). Изменений нет.")
        return 0

    db_sha_before = hashlib.sha256(open(db_path, "rb").read()).hexdigest()
    manifest = {
        "tool": "key_migration_tool.py", "version": TOOL_VERSION,
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "db_path": os.path.abspath(db_path),
        "db_sha256_before": db_sha_before,
        "old_key_source_fp": fingerprint(old_source),
        "new_key_source_fp": fingerprint(new_source),
        "direction": "old->new",
        "rows": [],
    }
    con = open_db(db_path, readonly=False)
    migrated, skipped_bad, mismatches = 0, 0, 0
    try:
        cur = con.cursor()
        cur.execute("BEGIN IMMEDIATE")
        for table, column, scheme in FIELD_MAP:
            rows = cur.execute(f"SELECT rowid, id, {column} FROM {table}").fetchall()
            for rowid, entity_id, blob in rows:
                st = classify(blob, old_key, new_key)
                if st != OLD_KEY_OK:
                    if st in (UNREADABLE, NOT_TOKEN):
                        skipped_bad += 1
                    continue
                plaintext = Fernet(old_key).decrypt(blob.encode())
                new_blob = (encrypt_json_dict(json.loads(plaintext), new_key)
                            if scheme == "json-dict" else encrypt_raw(plaintext.decode(), new_key))
                # Round-trip: содержимое обязано сохраниться.
                # json-dict — семантическое равенство (порядок/пробелы JSON не гарантируются);
                # raw — байт-в-байт.
                if scheme == "json-dict":
                    back = json.loads(Fernet(new_key).decrypt(new_blob.encode()))
                    preserved = back == json.loads(plaintext)
                else:
                    back = Fernet(new_key).decrypt(new_blob.encode()).decode()
                    preserved = back == plaintext.decode()
                if not preserved:
                    mismatches += 1
                    print(f"[STOP] Round-trip mismatch {table}.id={entity_id} — транзакция будет откатена")
                    raise MigrationStop(f"round-trip mismatch {table}.id={entity_id}")
                cur.execute(f"UPDATE {table} SET {column} = ? WHERE rowid = ?", (new_blob, rowid))
                migrated += 1
                manifest["rows"].append({
                    "table": table, "column": column, "rowid": rowid, "entity_id": entity_id,
                    "old_blob_sha256": hashlib.sha256(blob.encode()).hexdigest()[:16] + "…",
                    "new_blob_sha256": hashlib.sha256(new_blob.encode()).hexdigest()[:16] + "…",
                })
        if mismatches:
            con.rollback()
            raise MigrationStop("round-trip mismatches")
        con.commit()
    except MigrationStop as e:
        con.rollback()
        print(f"[STOP] {e}; транзакция ОТКАЧЕНА — БД не изменена")
        con.close()
        return 2
    except Exception as e:
        con.rollback()
        print(f"[FAIL] Ошибка в середине миграции: {type(e).__name__}: {e}; "
              f"транзакция ОТКАЧЕНА — БД не изменена (согласованное состояние сохранено)")
        con.close()
        return 2
    con.close()

    # Пост-проверка: все бывшие OLD_KEY_OK теперь NEW_KEY_OK
    post = inventory(db_path, old_source, new_source)
    post_pending = sum(r.states.get(OLD_KEY_OK, 0) for r in post)
    post_new = sum(r.states.get(NEW_KEY_OK, 0) for r in post)
    print(f"\n=== После миграции === migrated={migrated}, пропущено нечитаемых={skipped_bad}")
    print_reports(post)
    mpath = write_manifest(db_path, manifest)
    print(f"Manifest: {mpath}")
    if post_pending == 0 and post_new == already + migrated:
        print(f"[OK] Миграция завершена и подтверждена: {post_new} значений читаются НОВЫМ ключом, "
              f"СТАРЫМ — 0 кандидатов.")
        return 3 if skipped_bad else 0
    print("[FAIL] Пост-проверка не сошлась — смотрите состояния выше")
    return 2


def reverse(db_path: str, old_source: str, new_source: str, apply: bool) -> int:
    old_key, new_key = derive_key(old_source), derive_key(new_source)
    manifest = read_manifest(db_path)
    if manifest.get("direction") != "old->new":
        print("[STOP] Manifest не является old->new миграцией")
        return 2
    if manifest.get("old_key_source_fp") != fingerprint(old_source) or \
            manifest.get("new_key_source_fp") != fingerprint(new_source):
        print("[STOP] Отпечатки key-source в manifest не совпадают с переданными — отказ (неверные ключи?)")
        return 2
    rows = manifest["rows"]
    print(f"Reverse по manifest: {len(rows)} записей")
    if not apply:
        print("[DRY-RUN] Запуск с --apply выполнит откат. Изменений нет.")
        return 0
    con = open_db(db_path, readonly=False)
    reverted = 0
    try:
        cur = con.cursor()
        cur.execute("BEGIN IMMEDIATE")
        for r in rows:
            rowid, table, column = r["rowid"], r["table"], r["column"]
            scheme = next(s for t, c, s in FIELD_MAP if t == table and c == column)
            (blob,) = cur.execute(f"SELECT {column} FROM {table} WHERE rowid = ?", (rowid,)).fetchone()
            if blob is None:
                continue
            st = classify(blob, old_key, new_key)
            if st != NEW_KEY_OK:
                print(f"[WARN] {table} rowid={rowid}: текущее состояние {st} — не NEW_KEY_OK, пропущено")
                continue
            plaintext = Fernet(new_key).decrypt(blob.encode())
            old_blob = (encrypt_json_dict(json.loads(plaintext), old_key)
                        if scheme == "json-dict" else encrypt_raw(plaintext.decode(), old_key))
            cur.execute(f"UPDATE {table} SET {column} = ? WHERE rowid = ?", (old_blob, rowid))
            reverted += 1
        con.commit()
    except Exception as e:
        con.rollback()
        print(f"[FAIL] Ошибка reverse: {type(e).__name__}: {e}; транзакция ОТКАЧЕНА")
        con.close()
        return 2
    con.close()
    post = inventory(db_path, old_source, new_source)
    print(f"=== После reverse === reverted={reverted}")
    print_reports(post)
    return 0


def main() -> None:
    p = argparse.ArgumentParser(description="MODULCONTROL key migration tool (values/keys never printed)")
    p.add_argument("command", choices=["inventory", "migrate", "reverse"])
    p.add_argument("--db", required=True)
    p.add_argument("--old-source", default=os.environ.get("MC_OLD_KEY_SOURCE", ""),
                   help="старый key-source (по умолчанию env MC_OLD_KEY_SOURCE; для текущей системы это jwt_secret)")
    p.add_argument("--new-source", default=os.environ.get("MC_NEW_KEY_SOURCE", ""),
                   help="новый key-source (env MC_NEW_KEY_SOURCE)")
    p.add_argument("--apply", action="store_true", help="реально изменять БД (по умолчанию dry-run)")
    p.add_argument("--skip-unreadable", action="store_true",
                   help="мигрировать читаемые значения, оставив UNREADABLE/NOT_TOKEN нетронутыми")
    args = p.parse_args()

    if args.command == "inventory":
        if not args.old_source or not args.new_source:
            print("inventory требует --old-source и --new-source (значения не печатаются)", file=sys.stderr)
            raise SystemExit(64)
        reports = inventory(args.db, args.old_source, args.new_source)
        print("=== Инвентаризация (read-only) ===")
        print_reports(reports)
        raise SystemExit(0)

    if not args.old_source or not args.new_source:
        print("требуются --old-source и --new-source (значения не печатаются)", file=sys.stderr)
        raise SystemExit(64)

    if args.command == "migrate":
        raise SystemExit(migrate(args.db, args.old_source, args.new_source, args.apply, args.skip_unreadable))
    if args.command == "reverse":
        raise SystemExit(reverse(args.db, args.old_source, args.new_source, args.apply))


if __name__ == "__main__":
    main()
