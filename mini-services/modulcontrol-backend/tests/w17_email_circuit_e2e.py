#!/usr/bin/env python3
"""W17 block C (R-08-064) — рабочий контур почты IMAP/SMTP: e2e на реальных протоколах.

Стенд (полностью локальный, БЕЗ внешних mail-серверов — честная граница):
  OUTBOUND: локальный aiosmtpd-сервер (настоящий ESMTP по сети, порт 127.0.0.1) +
    mailer.send_with → connectors.smtp_send_sync: MIME multipart с PDF-вложением,
    захват доставки, ретрай 3 попытки с backoff (закрытый порт → честная ошибка),
    auth-ошибка без ретрая, IntegrationEvent(OUT, EMAIL_SEND) + audit БЕЗ секретов.
  INBOUND: 3 реальных .eml-фикстуры (plain / multipart+PDF / дубль Message-ID) через
    ingestion-путь (connectors._parse_email → email_pipeline.ingest_email →
    inbox_attachments.save_email_attachments): разбор, дедуп Message-ID+sha256,
    вложение → документ (+файл в storage, байты совпадают), tenant-привязка
    organization_id, audit EMAIL_INGEST; битая base64 → честный пропуск (не краш).
  IMAP: минимальный локальный IMAP4rev1-сервер (настоящий wire-протокол) +
    connectors.fetch_imap_emails: UID SEARCH/FETCH, UID-курсор last_uid
    (персистится в конфиге ящика), message-id дедуп, вложения, журналирование;
    плюс test_connection IMAP-проба (успех + честный отказ при неверном пароле).

Изоляция: собственная временная SQLite-БД + временный storage
(/tmp/my-project/w17-mail/runs/<stamp>); рабочая БД и data/storage не затрагиваются.
Фикстуры/артефакты: /tmp/my-project/w17-mail/{fixtures,out} (вне репозитория).

Запуск:
    /home/z/.venv/bin/python3 tests/w17_email_circuit_e2e.py
Требования: aiosmtpd (pip install aiosmtpd) — если отсутствует, OUTBOUND-секция
честно SKIP (остальные секции выполняются).
"""
from __future__ import annotations

import asyncio
import subprocess
import base64
import email.utils
import hashlib
import os
import socket
import sys
import time
import uuid
from email import policy
from email.message import EmailMessage as MimeBuilder
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

MAIL_ROOT = Path("/tmp/my-project/w17-mail")
FIXTURES_DIR = MAIL_ROOT / "fixtures"
OUT_DIR = MAIL_ROOT / "out"
RUN_STAMP = time.strftime("%Y%m%d-%H%M%S")
RUN_DIR = MAIL_ROOT / "runs" / f"w17-e2e-{RUN_STAMP}"

failures: list[str] = []
CHECKS: dict = {"n": 0, "skip": 0}


def check(name: str, passed: bool, detail: str = "") -> bool:
    CHECKS["n"] += 1
    print(f"[{'PASS' if passed else 'FAIL'}] {name}" + (f" — {detail}" if detail and not passed else ""))
    if not passed:
        failures.append(f"{name} :: {detail}")
    return passed


def skip(name: str, reason: str) -> None:
    CHECKS["skip"] += 1
    print(f"[SKIP] {name} — {reason}")


# --- isolation BEFORE app imports (W17: temp DB + temp storage, вне репо) ------
def _isolate_env() -> None:
    RUN_DIR.mkdir(parents=True, exist_ok=True)
    FIXTURES_DIR.mkdir(parents=True, exist_ok=True)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    os.environ["MC_DATABASE_URL"] = f"sqlite+aiosqlite:///{RUN_DIR}/isolated.db"
    os.environ["MC_STORAGE_DIR"] = str(RUN_DIR / "storage")
    os.environ["MC_SEED_DEMO_ON_START"] = "false"
    os.environ["MODULCONTROL_WRITE_LOCKDOWN"] = "0"
    os.environ["MODULCONTROL_TEST_STORAGE_ROOT"] = str(RUN_DIR)


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


MIN_PDF = (b"%PDF-1.4\n"
           b"1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n"
           b"2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n"
           b"3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 200 100]>>endobj\n"
           b"trailer<</Size 4/Root 1 0 R>>\n%%EOF")


# ----------------------------------------------------------------------------
# .eml фикстуры (реальные письма; артефакты — /tmp/my-project/w17-mail/fixtures)
# ----------------------------------------------------------------------------
def make_plain_eml(message_id: str) -> bytes:
    m = MimeBuilder()
    m["Message-ID"] = message_id
    m["From"] = email.utils.formataddr(("Иванов Пётр", "ivanov@supplier.test"))
    m["To"] = email.utils.formataddr(("ВЕРНО Инбокс", "inbox@verno.test"))
    m["Subject"] = "Коммерческое предложение на поставку станков"
    m["Date"] = email.utils.format_datetime(email.utils.localtime())
    m.set_content("Добрый день!\n\nНаправляем наше коммерческое предложение "
                  "на поставку 5 станков модели MC-200.\nСрок поставки — 6 недель.\n\n"
                  "С уважением,\nИванов Пётр")
    return m.as_bytes(policy=policy.SMTP)


def make_attach_eml(message_id: str) -> bytes:
    m = MimeBuilder()
    m["Message-ID"] = message_id
    m["From"] = email.utils.formataddr(("Отдел снабжения", "supply@supplier.test"))
    m["To"] = "inbox@verno.test"
    m["Subject"] = "Спецификация к поставке (PDF во вложении)"
    m["Date"] = email.utils.format_datetime(email.utils.localtime())
    m.set_content("Добрый день!\n\nВо вложении спецификация в PDF.\n")
    m.add_attachment(MIN_PDF, maintype="application", subtype="pdf",
                     filename="spec_w17.pdf")
    return m.as_bytes(policy=policy.SMTP)


def make_duplicate_eml(plain_message_id: str) -> bytes:
    """Дубль ПЕРВОГО письма по Message-ID, но с ИЗМЕНЁННЫМ телом — доказывает,
    что дедуп работает по Message-ID, а не только по sha256 контента."""
    m = MimeBuilder()
    m["Message-ID"] = plain_message_id
    m["From"] = email.utils.formataddr(("Иванов Пётр", "ivanov@supplier.test"))
    m["To"] = "inbox@verno.test"
    m["Subject"] = "Коммерческое предложение на поставку станков"
    m["Date"] = email.utils.format_datetime(email.utils.localtime())
    m.set_content("Повторная доставка того же Message-ID с изменённым телом.")
    return m.as_bytes(policy=policy.SMTP)


def make_corrupt_eml(message_id: str) -> bytes:
    """Обрезанная base64 вложения (InvalidBase64Length): разбор не должен крашиться."""
    boundary = "w17-corrupt-boundary"
    head = (f"Message-ID: {message_id}\r\n"
            "From: broken@supplier.test\r\nTo: inbox@verno.test\r\n"
            "Subject: Письмо с битым вложением\r\n"
            "Date: Thu, 1 Jan 2026 10:00:00 +0300\r\n"
            "MIME-Version: 1.0\r\n"
            f"Content-Type: multipart/mixed; boundary=\"{boundary}\"\r\n\r\n").encode()
    part1 = (f"--{boundary}\r\nContent-Type: text/plain; charset=utf-8\r\n\r\n"
             "Тело письма в порядке.\r\n").encode()
    part2 = (f"--{boundary}\r\nContent-Type: application/pdf; name=\"broken.pdf\"\r\n"
             "Content-Disposition: attachment; filename=\"broken.pdf\"\r\n"
             "Content-Transfer-Encoding: base64\r\n\r\n"
             "JVBERi0xL\r\n"  # обрезанная base64 (некратная 4)
             f"--{boundary}--\r\n").encode()
    return head + part1 + part2


# ----------------------------------------------------------------------------
# Локальный SMTP-сервер — ОТДЕЛЬНЫЙ ПОДПРОЦЕСС (tests/smtp_stub_server.py).
# Причина: aiosmtpd Controller (поток+собственный loop) внутри asyncio.run() теста
# не обслуживает клиентов; отдельный процесс с async-аутентификатором на собственном
# loop работает стабильно (проверено: AUTH PLAIN + DATA + захват .eml).
# ----------------------------------------------------------------------------
class _SmtpStubProc:
    """Подпроцессный ESMTP-сервер: захват DATA в артефакты; опционально AUTH
    (PLAIN/LOGIN) с проверкой логина/пароля и список отвергаемых RCPT (550)."""

    def __init__(self, port: int, out_dir: Path | None,
                 reject_addrs: set[str] | None = None,
                 auth: tuple[str, str] | None = None) -> None:
        self.port = port
        self.out_dir = out_dir
        self.reject = sorted(reject_addrs or [])
        self.auth = ":".join(auth) if auth else ""
        self.proc: subprocess.Popen | None = None

    @property
    def _w17_captured(self) -> list[bytes]:  # noqa: SLF001 — совместимость с прежним API
        if self.out_dir is not None and Path(self.out_dir).exists():
            return [p.read_bytes() for p in sorted(Path(self.out_dir).glob("*.eml"))]
        return []

    def start(self) -> None:
        import sys

        stub = Path(__file__).resolve().parent / "smtp_stub_server.py"
        self.proc = subprocess.Popen(
            [sys.executable, str(stub), "--port", str(self.port), "--host", "127.0.0.1",
             "--auth", self.auth, "--reject", *self.reject,
             "--out-dir", str(self.out_dir or "")],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        deadline = time.time() + 15
        line = ""
        while time.time() < deadline:
            line = (self.proc.stdout.readline() or "").strip()
            if line.startswith("READY") or line.startswith("ERROR"):
                break
            if self.proc.poll() is not None:
                break
        if not line.startswith("READY"):
            raise RuntimeError(f"smtp stub не готов: {line!r}")

    def stop(self) -> None:
        if self.proc is None:
            return
        self.proc.terminate()
        try:
            self.proc.wait(timeout=5)
        except Exception:  # noqa: BLE001
            self.proc.kill()
        self.proc = None


def _smtp_controller(port: int, out_dir: Path | None, reject_addrs: set[str] | None = None,
                     auth: tuple[str, str] | None = None) -> _SmtpStubProc:
    return _SmtpStubProc(port, out_dir, reject_addrs=reject_addrs, auth=auth)


# ----------------------------------------------------------------------------
# Минимальный локальный IMAP4rev1-сервер (настоящий wire-протокол для imaplib)
# ----------------------------------------------------------------------------
class MiniImapServer:
    """Достаточный для imaplib поднабор: CAPABILITY/LOGIN/SELECT/NOOP/LOGOUT,
    UID SEARCH (UNSEEN | UID n:*), UID FETCH (RFC822, literal), UID STORE (+\\Seen)."""

    def __init__(self, user: str, password: str) -> None:
        self.user, self.password = user, password
        self.messages: dict[int, bytes] = {}   # uid → RFC822
        self.flags: dict[int, set[str]] = {}
        self.port = 0
        self._server = None
        self.logins: list[tuple[str, bool]] = []

    def add_message(self, uid: int, raw: bytes) -> None:
        self.messages[uid] = raw
        self.flags[uid] = set()

    async def start(self) -> None:
        self._server = await asyncio.start_server(self._client, "127.0.0.1", 0)
        self.port = self._server.sockets[0].getsockname()[1]

    async def stop(self) -> None:
        if self._server:
            self._server.close()
            await self._server.wait_closed()

    def _max_uid(self) -> int:
        return max(self.messages, default=0)

    async def _client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            writer.write(b"* OK [CAPABILITY IMAP4rev1 UIDPLUS] W17 mini IMAP ready\r\n")
            await writer.drain()
            while True:
                line = await reader.readline()
                if not line:
                    return
                text = line.decode("utf-8", "replace").rstrip("\r\n")
                parts = text.split(" ")
                if len(parts) < 2:
                    continue
                tag, command = parts[0], parts[1].upper()
                args = parts[2:]
                reply: list[str] = []
                if command == "CAPABILITY":
                    reply = ["* CAPABILITY IMAP4rev1 UIDPLUS"]
                elif command == "NOOP":
                    pass
                elif command == "LOGIN":
                    u = args[0].strip('"') if args else ""
                    p = args[1].strip('"') if len(args) > 1 else ""
                    ok = (u == self.user and p == self.password)
                    self.logins.append((u, ok))
                    if not ok:
                        writer.write(f"{tag} NO [AUTHENTICATIONFAILED] invalid credentials\r\n".encode())
                        await writer.drain()
                        continue
                elif command == "SELECT":
                    reply = [
                        f"* {len(self.messages)} EXISTS",
                        "* 0 RECENT",
                        "* FLAGS (\\Answered \\Flagged \\Deleted \\Seen \\Draft)",
                        "* OK [PERMANENTFLAGS (\\Answered \\Flagged \\Deleted \\Seen \\Draft)] Flags permitted",
                        "* OK [UIDVALIDITY 1] UIDs valid",
                        f"* OK [UIDNEXT {self._max_uid() + 1}] Predicted next UID",
                    ]
                elif command == "UID" and args and args[0].upper() == "SEARCH":
                    criteria = args[1:]
                    found: list[int] = []
                    if criteria and criteria[0].upper() == "UNSEEN":
                        found = sorted(u for u, fl in self.flags.items() if "\\Seen" not in fl)
                    elif criteria and criteria[0].upper() == "UID" and len(criteria) > 1:
                        try:
                            lo = int(criteria[1].split(":")[0])
                        except ValueError:
                            lo = 1
                        hi = self._max_uid()
                        # семантика «*»: max UID матчится даже ниже границы диапазона
                        found = sorted(u for u in self.messages if u >= lo) if hi >= lo else [hi]
                    reply = ["* SEARCH " + " ".join(str(u) for u in found) if found else "* SEARCH"]
                elif command == "UID" and args and args[0].upper() == "FETCH" and len(args) > 2:
                    try:
                        uid = int(args[1])
                    except ValueError:
                        uid = -1
                    raw = self.messages.get(uid)
                    if raw is None:
                        writer.write(f"{tag} NO no such message\r\n".encode())
                        await writer.drain()
                        continue
                    writer.write(f"* {uid} FETCH (RFC822 {{{len(raw)}}}\r\n".encode())
                    writer.write(raw)
                    writer.write(b")\r\n")
                    await writer.drain()
                    writer.write(f"{tag} OK FETCH completed\r\n".encode())
                    await writer.drain()
                    continue
                elif command == "UID" and args and args[0].upper() == "STORE" and len(args) > 2:
                    try:
                        uid = int(args[1])
                    except ValueError:
                        uid = -1
                    if uid in self.flags and "\\Seen" in args[2].upper():
                        self.flags[uid].add("\\Seen")
                    reply = [f"* {uid} FETCH (FLAGS (\\Seen))"] if uid in self.flags else []
                elif command == "LOGOUT":
                    writer.write(b"* BYE W17 mini IMAP closing\r\n")
                    writer.write(f"{tag} OK LOGOUT completed\r\n".encode())
                    await writer.drain()
                    return
                for ln in reply:
                    writer.write((ln + "\r\n").encode())
                writer.write(f"{tag} OK {command} completed\r\n".encode())
                await writer.drain()
        except (ConnectionError, asyncio.IncompleteReadError):
            pass
        finally:
            try:
                writer.close()
                await writer.wait_closed()
            except Exception:  # noqa: BLE001 — тестовый сервер
                pass


# ----------------------------------------------------------------------------
# Секции проверок
# ----------------------------------------------------------------------------
async def section_outbound(session, org_id: str) -> None:
    """OUTBOUND SMTP: реальный aiosmtpd-loop + ретраи + журналы/аудит без секретов."""
    from sqlalchemy import select

    from app.core.config import settings
    from app.models.integrations import Integration, IntegrationEvent
    from app.models.system import AuditLog
    from app.services import connectors, mailer

    try:
        import aiosmtpd  # noqa: F401
    except ImportError:
        skip("OUTBOUND (весь блок)", "aiosmtpd не установлен (pip install aiosmtpd)")
        return

    out_dir = OUT_DIR / f"run-{RUN_STAMP}"
    port = _free_port()
    controller = _smtp_controller(port, out_dir, auth=("kp@w17.test", "w17-smtp-secret"))
    controller.start()
    try:
        creds = {"username": "kp@w17.test", "password": "w17-smtp-secret"}
        integration = Integration(
            organization_id=org_id, provider="mailbox", integration_type="EMAIL",
            name="W17 SMTP test box", status="DISCONNECTED",
            configuration={"smtp_host": "127.0.0.1", "smtp_port": str(port),
                           "smtp_security": "none", "from_email": "kp@w17.test",
                           "from_name": "МодульСтрой W17"},
            credentials_encrypted=connectors.encrypt_credentials(creds))
        session.add(integration)
        await session.commit()

        # B1. SMTP-проба ящика (_test_mailbox: NOOP на живом сервере)
        result = await connectors.test_connection(
            "mailbox", integration.configuration or {},
            connectors.decrypt_credentials(integration.credentials_encrypted))
        check("B1 test_connection mailbox → CONNECTED (реальный NOOP)",
              result.ok and result.status == "CONNECTED", f"{result.status}: {result.message}")

        # B2. Реальная отправка MIME multipart + PDF-вложение
        sent = await mailer.send_with(
            integration, to_addrs=["client@acme.test"], subject="КП W17 — станки MC-200",
            body_text="Добрый день!\n\nНаправляем коммерческое предложение (см. вложение).\n",
            attachments=[("spec_w17.pdf", MIN_PDF)], session=session)
        await session.commit()
        check("B2 send_with вернул Message-ID", bool(sent.get("message_id")),
              str(sent)[:200])
        captured = controller._w17_captured
        check("B3 сервер получил ровно одно сообщение", len(captured) == 1, f"получено {len(captured)}")
        if captured:
            import email as email_mod
            from email.header import decode_header, make_header

            def _dec(v: str) -> str:
                # RFC2047: SMTP передаёт не-ASCII заголовки в encoded-word виде
                return str(make_header(decode_header(v)))

            msg = email_mod.message_from_bytes(captured[0])
            frm = _dec(msg.get("From") or "")
            check("B4 From = kp@w17.test (с именем, RFC2047-decoded)",
                  "kp@w17.test" in frm and "МодульСтрой" in frm, frm)
            check("B5 To = client@acme.test", (msg.get("To") or "") == "client@acme.test",
                  str(msg.get("To")))
            check("B6 Subject доставлен (RFC2047-decoded)",
                  _dec(msg.get("Subject") or "") == "КП W17 — станки MC-200",
                  str(msg.get("Subject")))
            check("B7 Message-ID совпадает", (msg.get("Message-ID") or "") == sent["message_id"],
                  f"{msg.get('Message-ID')} vs {sent['message_id']}")
            check("B8 multipart/mixed (текст+вложение)", msg.is_multipart(), msg.get_content_type())
            text_ok = pdf_ok = None
            for part in msg.walk():
                if part.is_multipart():
                    continue
                if part.get_content_type() == "text/plain":
                    text_ok = (part.get_payload(decode=True) or b"").decode("utf-8", "replace")
                if part.get_content_type() == "application/pdf":
                    fname = part.get_filename()
                    data = part.get_payload(decode=True) or b""
                    pdf_ok = (fname == "spec_w17.pdf" and data == MIN_PDF and
                              data.startswith(b"%PDF-1.4"))
            check("B9 text/plain тело доставлено", bool(text_ok and "коммерческое предложение" in text_ok),
                  repr(text_ok)[:100])
            check("B10 PDF-вложение: имя+байты совпадают", bool(pdf_ok), repr(pdf_ok))

        # B11. Журнал + аудит БЕЗ секретов
        ev = (await session.execute(select(IntegrationEvent).where(
            IntegrationEvent.integration_id == integration.id,
            IntegrationEvent.direction == "OUT",
            IntegrationEvent.event_type == "EMAIL_SEND",
            IntegrationEvent.status == "PROCESSED"))).scalars().all()
        check("B11 IntegrationEvent(OUT, EMAIL_SEND, PROCESSED) записан", len(ev) == 1,
              f"строк {len(ev)}")
        audits = (await session.execute(select(AuditLog).where(
            AuditLog.entity_type == "integration",
            AuditLog.action == "EMAIL_SEND"))).scalars().all()
        check("B12 audit EMAIL_SEND записан", len(audits) == 1, f"строк {len(audits)}")
        blob = ""
        for row in ev:
            blob += str(row.request_metadata) + str(row.error or "")
        for row in audits:
            blob += str(row.new_value)
        check("B13 в журналах/аудите нет секретов (пароль отсутствует)",
              "w17-smtp-secret" not in blob, "найден секрет в журнале!")
    finally:
        controller.stop()

    # B14–B15. Ретрай transient: закрытый порт → ровно 3 попытки → MailDeliveryError
    closed_port = _free_port()  # порт свободен = никто не слушает
    settings.smtp_retry_backoff_seconds = 0.05
    settings.smtp_send_retries = 3
    integration.configuration = {**(integration.configuration or {}),
                                 "smtp_port": str(closed_port)}
    attempts = {"n": 0}
    orig_connect = connectors._smtp_connect_sync

    def _counting(config, creds_):
        attempts["n"] += 1
        return orig_connect(config, creds_)

    connectors._smtp_connect_sync = _counting
    try:
        try:
            await mailer.send_with(integration, to_addrs=["client@acme.test"],
                                   subject="не должно дойти", body_text="x", session=session)
            check("B14 закрытый порт → MailDeliveryError", False, "ошибки не было")
        except mailer.MailDeliveryError as e:
            check("B14 закрытый порт → MailDeliveryError", True, str(e)[:120])
        check("B15 ровно 3 попытки (backoff)", attempts["n"] == settings.smtp_send_retries,
              f"попыток {attempts['n']}")
    finally:
        connectors._smtp_connect_sync = orig_connect
        settings.smtp_retry_backoff_seconds = 2.0
        settings.smtp_send_retries = 3

    # B16. Постоянная ошибка (auth 5xx) — БЕЗ ретрая, человекочитаемая причина
    import smtplib as _smtplib

    attempts2 = {"n": 0}

    def _auth_fail(config, creds_):
        attempts2["n"] += 1
        raise _smtplib.SMTPAuthenticationError(535, b"5.7.8 authentication failed")

    connectors._smtp_connect_sync = _auth_fail
    try:
        try:
            await mailer.send_with(integration, to_addrs=["client@acme.test"],
                                   subject="auth fail", body_text="x", session=session)
            check("B16 auth-ошибка → MailDeliveryError", False, "ошибки не было")
        except mailer.MailDeliveryError as e:
            check("B16 auth-ошибка → MailDeliveryError (без ретрая)", attempts2["n"] == 1
                  and "логин/пароль" in str(e), f"попыток {attempts2['n']}: {str(e)[:160]}")
    finally:
        connectors._smtp_connect_sync = orig_connect

    # B17. Журнал FAILED для сбоя + аудит EMAIL_SEND_FAILED (без секретов)
    ev_fail = (await session.execute(select(IntegrationEvent).where(
        IntegrationEvent.integration_id == integration.id,
        IntegrationEvent.direction == "OUT",
        IntegrationEvent.status == "FAILED"))).scalars().all()
    check("B17 IntegrationEvent(OUT, FAILED) зафиксирован", len(ev_fail) >= 1,
          f"строк {len(ev_fail)}")
    audit_fail = (await session.execute(select(AuditLog).where(
        AuditLog.action == "EMAIL_SEND_FAILED"))).scalars().all()
    check("B18 audit EMAIL_SEND_FAILED записан", len(audit_fail) >= 1, f"строк {len(audit_fail)}")

    # B19. Захват отказа доставки: сервер отвергает получателя → честная ошибка
    port2 = _free_port()
    controller2 = _smtp_controller(port2, None, reject_addrs={"rejected@acme.test"})
    controller2.start()
    try:
        integration.configuration = {**(integration.configuration or {}),
                                     "smtp_port": str(port2)}
        try:
            await mailer.send_with(integration, to_addrs=["rejected@acme.test"],
                                   subject="доставка отвергнута", body_text="x")
            check("B19 отказ получателя (550) → ошибка", False, "ошибки не было")
        except mailer.MailDeliveryError as e:
            check("B19 отказ получателя (550) → честная ошибка", "rejected@acme.test" in str(e),
                  str(e)[:160])
    finally:
        controller2.stop()


async def section_inbound(session, org_id: str) -> dict:
    """INBOUND: 3 .eml фикстуры → parse → dedup → вложения → tenant → audit."""
    from sqlalchemy import select

    from app.core.config import STORAGE_DIR
    from app.models.documents import Document, DocumentVersion
    from app.models.integrations import EmailMessage
    from app.models.system import AuditLog
    from app.services import connectors as _connectors
    from app.services.email_pipeline import ingest_email

    plain_mid = f"<w17-plain-{RUN_STAMP}@supplier.test>"
    attach_mid = f"<w17-attach-{RUN_STAMP}@supplier.test>"
    corrupt_mid = f"<w17-corrupt-{RUN_STAMP}@supplier.test>"

    fixtures = {
        "w17-plain.eml": make_plain_eml(plain_mid),
        "w17-attach.eml": make_attach_eml(attach_mid),
        "w17-plain-duplicate.eml": make_duplicate_eml(plain_mid),
        "w17-corrupt-base64.eml": make_corrupt_eml(corrupt_mid),
    }
    for name, data in fixtures.items():
        (FIXTURES_DIR / name).write_bytes(data)
    check("C0 .eml фикстуры созданы на диске",
          all((FIXTURES_DIR / n).exists() for n in fixtures), str(FIXTURES_DIR))

    def parse(raw: bytes) -> dict:
        return _connectors._parse_email(raw)

    def storage_files() -> set:
        return {p for p in STORAGE_DIR.rglob("*") if p.is_file()}

    before = storage_files()

    # C1. Разбор plain-письма (уровень парсера)
    parsed = parse(fixtures["w17-plain.eml"])
    check("C1 _parse_email: sender/subject/recipients/message_id",
          parsed["sender"] == "ivanov@supplier.test"
          and "коммерческое предложение" in (parsed["subject"] or "").lower()
          and parsed["recipients"] == ["inbox@verno.test"]
          and parsed["message_id"] == plain_mid,
          str({k: parsed[k] for k in ("sender", "subject", "recipients", "message_id")})[:220])

    # C2. Полный pipeline plain-письма
    atts_plain = [{"filename": a["filename"],
                   "content_base64": base64.b64encode(a["data"]).decode()} for a in parsed["attachments"]]
    res1 = await ingest_email(session, org_id, sender=parsed["sender"], subject=parsed["subject"],
                              body_text=parsed["body_text"], sender_name=parsed["sender_name"],
                              recipients=parsed["recipients"], message_id=parsed["message_id"],
                              date=parsed["date"], raw_bytes=fixtures["w17-plain.eml"],
                              attachments=atts_plain, source="IMAP_FIXTURE")
    await session.commit()
    check("C2 ingest plain → RECEIVED", res1["status"] == "RECEIVED", str(res1)[:200])
    row1 = (await session.execute(select(EmailMessage).where(
        EmailMessage.id == res1["id"]))).scalars().first()
    check("C3 tenant-привязка: organization_id совпадает",
          row1 is not None and row1.organization_id == org_id,
          f"{row1.organization_id if row1 else None} != {org_id}")
    check("C4 сохранены sender/subject/recipients/thread/message-id",
          row1.sender == "ivanov@supplier.test" and row1.subject == parsed["subject"]
          and row1.recipients == ["inbox@verno.test"] and row1.external_id == plain_mid
          and bool(row1.thread_id), str(row1.recipients)[:120])

    # C3. Pipeline multipart+PDF: вложение → документ, байты совпадают
    parsed_a = parse(fixtures["w17-attach.eml"])
    check("C5 multipart-письмо распознано, вложение 1 шт (PDF)",
          parsed_a["message_id"] == attach_mid and len(parsed_a["attachments"]) == 1
          and parsed_a["attachments"][0]["filename"] == "spec_w17.pdf"
          and parsed_a["attachments"][0]["data"] == MIN_PDF,
          str(parsed_a.get("attachments"))[:160])
    atts_a = [{"filename": a["filename"],
               "content_base64": base64.b64encode(a["data"]).decode()} for a in parsed_a["attachments"]]
    res2 = await ingest_email(session, org_id, sender=parsed_a["sender"], subject=parsed_a["subject"],
                              body_text=parsed_a["body_text"], sender_name=parsed_a["sender_name"],
                              recipients=parsed_a["recipients"], message_id=parsed_a["message_id"],
                              date=parsed_a["date"], raw_bytes=fixtures["w17-attach.eml"],
                              attachments=atts_a, source="IMAP_FIXTURE")
    await session.commit()
    check("C6 ingest attach → RECEIVED (ATTACHMENTS step done)",
          res2["status"] == "RECEIVED"
          and any(s["step"] == "ATTACHMENTS" and s["done"] for s in res2["steps"]),
          str(res2.get("steps"))[:200])
    doc = (await session.execute(select(Document).where(
        Document.entity_type == "email_message", Document.entity_id == res2["id"]))).scalars().first()
    check("C7 вложение сохранено документом (source=EMAIL)",
          doc is not None and doc.organization_id == org_id,
          "документ не найден" if doc is None else str(doc.id))
    if doc:
        ver = (await session.execute(select(DocumentVersion).where(
            DocumentVersion.id == doc.current_version_id))).scalars().first()
        check("C8 документ привязан к письму, sha256 версии == PDF",
              ver is not None and ver.sha256 == hashlib.sha256(MIN_PDF).hexdigest(),
              "версия не найдена" if ver is None else "sha mismatch")
        if ver:
            f = STORAGE_DIR / ver.storage_key
            stored = f.read_bytes() if f.exists() else b""
            check("C9 файл вложения в storage, байты == PDF-фикстуре",
                  stored == MIN_PDF and stored.startswith(b"%PDF-1.4"),
                  f"size={len(stored)}")

    # C10. Дедуп Message-ID: дубль с изменённым телом не создаёт вторую запись
    parsed_d = parse(fixtures["w17-plain-duplicate.eml"])
    res3 = await ingest_email(session, org_id, sender=parsed_d["sender"], subject=parsed_d["subject"],
                              body_text=parsed_d["body_text"], message_id=parsed_d["message_id"],
                              attachments=[], source="IMAP_FIXTURE")
    await session.commit()
    count_mid = len((await session.execute(select(EmailMessage).where(
        EmailMessage.organization_id == org_id,
        EmailMessage.external_id == plain_mid))).scalars().all())
    check("C10 дедуп Message-ID → DUPLICATE, запись одна",
          res3["status"] == "DUPLICATE" and res3["id"] == res1["id"] and count_mid == 1,
          f"{res3['status']} rows={count_mid}")

    # C11. Дедуп sha256 (ТЗ 12.14): точный повтор контента без message_id → DUPLICATE
    sha_args = dict(sender="dup@x.test", subject="Проверка дедупа sha256",
                    body_text="Идентичное тело для второго приёма")
    r_a = await ingest_email(session, org_id, message_id=None, attachments=[], source="API", **sha_args)
    await session.commit()
    r_b = await ingest_email(session, org_id, message_id=None, attachments=[], source="API", **sha_args)
    await session.commit()
    check("C11 дедуп sha256 → DUPLICATE", r_b["status"] == "DUPLICATE" and r_b["id"] == r_a["id"],
          f"{r_b['status']} ids {r_a['id']} vs {r_b['id']}")

    # C12. Аудит входа: EMAIL_INGEST на каждое принятое письмо (plain+attach+sha-тест)
    audits = (await session.execute(select(AuditLog).where(
        AuditLog.action == "EMAIL_INGEST", AuditLog.entity_type == "email_message",
        AuditLog.organization_id == org_id))).scalars().all()
    check("C12 audit EMAIL_INGEST: 3 записи, organization_id=tenant",
          len(audits) == 3 and {a.entity_id for a in audits} == {res1["id"], res2["id"], r_a["id"]},
          f"строк {len(audits)}")

    # C13. Битая base64: не краш, вложение честно пропущено
    parsed_c = parse(fixtures["w17-corrupt-base64.eml"])
    res5 = await ingest_email(session, org_id, sender=parsed_c["sender"],
                              subject=parsed_c["subject"], body_text=parsed_c["body_text"],
                              message_id=parsed_c["message_id"],
                              attachments=[{"filename": a["filename"],
                                            "content_base64": base64.b64encode(a["data"]).decode()}
                                           for a in parsed_c["attachments"]],
                              source="IMAP_FIXTURE")
    await session.commit()
    corrupt_docs = len((await session.execute(select(Document).where(
        Document.entity_type == "email_message", Document.entity_id == res5["id"]))).scalars().all())
    check("C13 битая base64 → письмо сохранено, вложение пропущено (не краш)",
          res5["status"] == "RECEIVED" and corrupt_docs == 0
          and bool(parsed_c.get("warnings")),
          f"status={res5['status']} docs={corrupt_docs} warnings={parsed_c.get('warnings')}")

    # C14. Storage: raw plain + raw attach + документ-вложение = 3 новых файла
    after = storage_files()
    check("C14 storage +3 файла (2 raw .eml + вложение-документ)",
          len(after) - len(before) == 3, f"было {len(before)}, стало {len(after)}")
    raw_key = res2.get("raw_key")
    raw_stored = (STORAGE_DIR / raw_key).read_bytes() if raw_key and (STORAGE_DIR / raw_key).exists() else b""
    check("C15 raw .eml сохранён байт-в-байт (доказательная копия)",
          raw_stored == fixtures["w17-attach.eml"], f"size={len(raw_stored)}")

    # C16. Кривой .eml через MIME-вход (ingest_mime_email → normalize_mime):
    # пустое/бестелесное письмо → ValueError с причиной (не молчаливый успех, не 500)
    from app.services.import_parsers import ingest_mime_email

    for label, bad_raw in (("пустое письмо", b""),
                           ("только Subject без тела/Message-ID", "Subject: тело пустое\n".encode())):
        try:
            await ingest_mime_email(session, org_id, bad_raw, source="API")
            check(f"C16 {label} → ValueError с причиной", False, "ошибки не было")
        except ValueError as e:
            check(f"C16 {label} → ValueError с причиной", len(str(e)) > 5, str(e)[:140])
            await session.rollback()

    return {"res1": res1["id"], "res2": res2["id"], "plain_mid": plain_mid}


async def section_imap(session, org_id: str, plain_mid: str) -> None:
    """IMAP: fetch_imap_emails против минимального локального IMAP4rev1-сервера."""
    from sqlalchemy import select

    from app.models.documents import Document
    from app.models.integrations import EmailMessage, Integration, IntegrationEvent
    from app.services import connectors

    server = MiniImapServer("imapuser", "w17-imap-secret")
    await server.start()
    try:
        integration = Integration(
            organization_id=org_id, provider="email_imap", integration_type="EMAIL",
            name="W17 IMAP test box", status="DISCONNECTED",
            configuration={"host": "127.0.0.1", "port": str(server.port),
                           "user": "imapuser", "mailbox": "INBOX",
                           "imap_security": "none", "limit": 10},
            credentials_encrypted=connectors.encrypt_credentials(
                {"password": "w17-imap-secret"}))
        session.add(integration)
        await session.commit()

        # I1. Проба соединения: успех + честный отказ при неверном пароле
        probe = await connectors.test_connection(
            "email_imap", {"host": "127.0.0.1", "port": str(server.port),
                           "user": "imapuser", "imap_security": "none"},
            {"password": "w17-imap-secret"})
        check("I1 test_connection email_imAP → CONNECTED (реальный LOGIN+SELECT)".replace("email_imAP", "email_imap"),
              probe.ok and probe.status == "CONNECTED", f"{probe.status}: {probe.message}")
        probe_bad = await connectors.test_connection(
            "email_imap", {"host": "127.0.0.1", "port": str(server.port),
                           "user": "imapuser", "imap_security": "none"},
            {"password": "wrong-password"})
        check("I2 неверный пароль → честный ERROR (не CONNECTED)",
              not probe_bad.ok and probe_bad.status == "ERROR", f"{probe_bad.message}"[:160])

        # I3. Первый забор: 2 письма (plain UID5 — дубль inbound-письма + attach UID6)
        server.add_message(5, make_plain_eml(plain_mid))
        server.add_message(6, make_attach_eml(f"<w17-imap-attach-{RUN_STAMP}@supplier.test>"))
        stats1 = await connectors.fetch_imap_emails(session, integration)
        check("I3 первый fetch: fetched=1 (UID5 дедуп по message-id), errors=[]",
              stats1["fetched"] == 1 and stats1["skipped"] == 1 and not stats1["errors"],
              str(stats1)[:220])

        rows = (await session.execute(select(EmailMessage).where(
            EmailMessage.organization_id == org_id, EmailMessage.status == "RECEIVED"))).scalars().all()
        imap_rows = [r for r in rows if (r.classification or {}).get("source") == "IMAP"]
        check("I4 письма в БД с organization_id ящика (tenant binding)",
              len(imap_rows) == 1 and all(r.organization_id == org_id for r in imap_rows),
              f"строк {len(imap_rows)}")
        check("I5 UID-курсор персистится в конфиге ящика (last_uid=6)",
              (integration.configuration or {}).get("last_uid") == 6,
              str((integration.configuration or {}).get("last_uid")))

        docs = (await session.execute(select(Document).where(
            Document.organization_id == org_id,
            Document.source == "EMAIL"))).scalars().all()
        check("I6 вложение из IMAP сохранено документом",
              len(docs) >= 1 and any(d.entity_id in {r.id for r in imap_rows} for d in docs),
              f"документов {len(docs)}")

        evs = (await session.execute(select(IntegrationEvent).where(
            IntegrationEvent.integration_id == integration.id,
            IntegrationEvent.event_type == "IMAP_FETCH",
            IntegrationEvent.status == "PROCESSED"))).scalars().all()
        summary = [e for e in evs if (e.request_metadata or {}).get("fetched") is not None]
        per_msg = [e for e in evs if (e.request_metadata or {}).get("fetched") is None]
        check("I7 журналирование: события на письма + сводка прогона",
              len(per_msg) == 1 and len(summary) == 1,
              f"per-msg {len(per_msg)}, summary {len(summary)}")

        # I8. Второй забор: UID-курсор 6 → новых писем нет
        stats2 = await connectors.fetch_imap_emails(session, integration)
        check("I8 второй fetch: fetched=0 (UID-курсор работает)",
              stats2["fetched"] == 0 and not stats2["errors"], str(stats2)[:200])

        # I9. Третье письмо с Message-ID первого письма (пересечение источников)
        server.add_message(7, make_duplicate_eml(plain_mid))
        stats3 = await connectors.fetch_imap_emails(session, integration)
        check("I9 message-id дедуп на fetch: тот же Message-ID → skipped=1",
              stats3["fetched"] == 0 and stats3["skipped"] == 1, str(stats3)[:200])

        # I10. Новое письмо UID8 → забирается, курсор двигается на 8
        server.add_message(8, make_attach_eml(f"<w17-imap-new-{RUN_STAMP}@supplier.test>"))
        stats4 = await connectors.fetch_imap_emails(session, integration)
        check("I10 новое письмо забрано, last_uid=8",
              stats4["fetched"] == 1 and (integration.configuration or {}).get("last_uid") == 8,
              str(stats4)[:200])

        # I11. Битая base64 через IMAP: письмо сохранено, вложение пропущено
        server.add_message(9, make_corrupt_eml(f"<w17-imap-corrupt-{RUN_STAMP}@supplier.test>"))
        stats5 = await connectors.fetch_imap_emails(session, integration)
        check("I11 битая base64 через IMAP → письмо есть, вложений нет, заметка в статистике",
              stats5["fetched"] == 1 and any("битая/обрезанная base64" in n for n in stats5.get("notes", [])),
              str(stats5)[:240])

        # I12. Недоступный сервер → честный FAILED-журнал и ERROR-статус
        integration.configuration = {**(integration.configuration or {}), "port": str(_free_port())}
        stats6 = await connectors.fetch_imap_emails(session, integration)
        ev_fail = (await session.execute(select(IntegrationEvent).where(
            IntegrationEvent.integration_id == integration.id,
            IntegrationEvent.status == "FAILED"))).scalars().all()
        check("I12 недоступный IMAP → FAILED-журнал + честный ERROR",
              bool(stats6["errors"]) and integration.status == "ERROR" and len(ev_fail) >= 1,
              f"errors={str(stats6['errors'])[:120]} status={integration.status}")
    finally:
        await server.stop()


async def main() -> int:
    _isolate_env()
    print(f"W17 email circuit e2e — изолированный контур: {RUN_DIR}")
    print(f"Фикстуры: {FIXTURES_DIR}; артефакты SMTP: {OUT_DIR / f'run-{RUN_STAMP}'}")

    from app.core.config import settings
    from app.core.db import SessionLocal, dispose_db, init_db

    # A. Конфигурационная поверхность почтового контура
    cfg_fields = ("smtp_host", "smtp_port", "smtp_user", "smtp_use_tls", "smtp_from_email",
                  "smtp_timeout_seconds", "smtp_send_retries", "smtp_retry_backoff_seconds",
                  "imap_host", "imap_port", "imap_user", "imap_security", "imap_fetch_limit")
    missing = [f for f in cfg_fields if not hasattr(settings, f)]
    check("A1 config: поля mail-контура присутствуют", not missing, f"нет: {missing}")

    await init_db()
    from app.models.tenancy import Organization

    async with SessionLocal() as session:
        org = Organization(name=f"W17 Mail Org {RUN_STAMP}")
        session.add(org)
        await session.commit()
        org_id = org.id
        print(f"Организация (tenant): {org_id}")

        try:
            inbound = await section_inbound(session, org_id)
            await section_outbound(session, org_id)
            await section_imap(session, org_id, inbound["plain_mid"])
        finally:
            await session.commit()

    await dispose_db()
    print("\n" + "=" * 72)
    total, passed = CHECKS["n"], CHECKS["n"] - len(failures)
    print(f"ИТОГО: {passed}/{total} PASS" + (f", skip={CHECKS['skip']}" if CHECKS["skip"] else "")
          + (f", FAILED={len(failures)}" if failures else ""))
    for f in failures:
        print(f"  FAIL: {f}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
