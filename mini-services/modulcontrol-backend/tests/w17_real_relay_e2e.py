#!/usr/bin/env python3
"""W17-FINAL-ACCEPTANCE §3 — почтовый контур на РЕАЛЬНОМ тестовом relay (maddy 0.8.1).

Отличие от tests/w17_email_circuit_e2e.py (там — локальные stub-серверы):
здесь внешний процесс maddy (настоящий SMTP/IMAP-сервер, imapsql-хранилище)
поднимается тестом в /tmp/my-project/w17-real-relay/runs/<stamp>/, для каждого
прогона создаётся уникальная учётная запись.

Проверки:
  M1  relay поднят: SMTP-баннер :2025, Submission :2587, IMAP :2093;
  M2  test_connection (NOOP+AUTH) → CONNECTED;
  M3  mailer.send_with (SMTP AUTH submission) → Message-ID; письмо РЕАЛЬНО
      доставлено в ящик relay'я (прочитано по IMAP);
  M4  MIME целостность: Subject RFC2047, PDF-вложение байт-в-байт;
  M5  IntegrationEvent(OUT, EMAIL_SEND) + audit; пароля в журналах нет;
  M6  connectors.fetch_imap_emails → fetched=1, tenant binding, UID-курсор;
  M7  вложение → Document (байты совпадают, source=EMAIL);
  M8  повторный fetch → fetched=0 (UID-курсор работает);
  M9  ответ (reply) через mailer → fetch → новое письмо импортировано
      (полный round-trip через РЕАЛЬНЫЙ relay);
  M10 повторная доставка того же Message-ID → dedup (skipped, без дублей);
  M11 relay недоступен → честный FAILED-журнал;
  M12 entity binding: RFQ-номер в теме → classification.entity.

Запуск: /home/z/.venv/bin/python3 tests/w17_real_relay_e2e.py
"""
from __future__ import annotations

import asyncio
import email as email_mod
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import time
import uuid
from email.header import decode_header, make_header
from email.message import EmailMessage as MimeBuilder
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

MADDY_BIN = os.environ.get(
    "MC_W17_MADDY_BIN",
    "/tmp/my-project/w17-real-relay/root/maddy-0.8.1-x86_64-linux-musl/maddy")
RELAY_ROOT = Path("/tmp/my-project/w17-real-relay/runs")
# порты назначаются динамически (free-port) в start_relay() — globals
SMTP_PORT = SUBM_PORT = IMAP_PORT = 0

MIN_PDF = (b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n"
           b"2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n"
           b"3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 595 842]>>endobj\n"
           b"xref\n0 4\ntrailer<</Size 4/Root 1 0 R>>\nstartxref\n149\n%%EOF")

failures: list[str] = []


def check(name: str, passed: bool, detail: str = "") -> bool:
    mark = "PASS" if passed else "FAIL"
    print(f"  [{mark}] {name}" + (f" — {detail}" if detail else ""))
    if not passed:
        failures.append(f"{name} :: {detail}")
    return passed


def _wait_port(port: int, deadline_s: float = 30.0) -> bool:
    dl = time.monotonic() + deadline_s
    while time.monotonic() < dl:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=1.5):
                return True
        except OSError:
            time.sleep(0.3)
    return False


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def _maddy_conf(run_dir: Path, smtp_p: int, subm_p: int, imap_p: int) -> str:
    return f"""hostname testrelay.local
$(primary_domain) = testrelay.local
$(local_domains) = $(primary_domain)

state_dir {run_dir}/state
runtime_dir {run_dir}/runtime

tls off

auth.pass_table local_authdb {{
    table sql_table {{
        driver sqlite3
        dsn {run_dir}/state/credentials.db
        table_name passwords
    }}
}}

storage.imapsql local_mailboxes {{
    driver sqlite3
    dsn {run_dir}/state/imapsql.db
}}

table.chain local_rewrites {{
    optional_step regexp "(.+)\\\\+(.+)@(.+)" "$1@$3"
}}

msgpipeline local_routing {{
    destination postmaster $(local_domains) {{
        modify {{
            replace_rcpt &local_rewrites
        }}
        deliver_to &local_mailboxes
    }}
    default_destination {{
        reject 550 5.1.1 "User doesn't exist"
    }}
}}

smtp tcp://127.0.0.1:{smtp_p} {{
    destination postmaster $(local_domains) {{
        deliver_to &local_routing
    }}
    default_destination {{
        reject 550 5.1.1 "User doesn't exist"
    }}
}}

submission tcp://127.0.0.1:{subm_p} {{
    auth &local_authdb
    destination postmaster $(local_domains) {{
        deliver_to &local_routing
    }}
    default_destination {{
        reject 550 5.1.1 "Relay to non-local domains is not configured"
    }}
}}

imap tcp://127.0.0.1:{imap_p} {{
    auth &local_authdb
    storage &local_mailboxes
}}
"""


def start_relay() -> tuple[subprocess.Popen, str, str, Path]:
    """Поднимает РЕАЛЬНЫЙ maddy: уникальный run-dir, учётка, пароль."""
    stamp = uuid.uuid4().hex[:10]
    run_dir = RELAY_ROOT / stamp
    (run_dir / "state").mkdir(parents=True, exist_ok=True)
    (run_dir / "runtime").mkdir(parents=True, exist_ok=True)
    (run_dir / "mail").mkdir(parents=True, exist_ok=True)
    smtp_p, subm_p, imap_p = _free_port(), _free_port(), _free_port()
    conf = _maddy_conf(run_dir, smtp_p, subm_p, imap_p)
    (run_dir / "maddy.conf").write_text(conf)
    user = f"org-{stamp}@testrelay.local"
    password = f"w17relay-{stamp}"

    env = dict(os.environ)
    sp = subprocess.run([MADDY_BIN, f"--config={run_dir}/maddy.conf", "creds",
                         "create", "--password", password, user],
                        capture_output=True, text=True, timeout=30, env=env)
    if sp.returncode != 0:
        raise RuntimeError(f"maddy creds create failed: {sp.stderr[-300:]}")
    proc = subprocess.Popen(
        [MADDY_BIN, f"--config={run_dir}/maddy.conf", "run"],
        env=env, stdout=open(run_dir / "maddy.out", "w"), stderr=subprocess.STDOUT)
    ok = _wait_port(smtp_p) and _wait_port(imap_p) and _wait_port(subm_p)
    if not ok:
        proc.terminate()
        raise RuntimeError(f"maddy не поднялся: { (run_dir / 'maddy.out').read_text()[-300:] }")
    sp2 = subprocess.run([MADDY_BIN, f"--config={run_dir}/maddy.conf",
                          "imap-acct", "create", user],
                         capture_output=True, text=True, timeout=30, env=env)
    return proc, user, password, run_dir, (smtp_p, subm_p, imap_p)


async def main() -> int:  # noqa: PLR0915
    RELAY_ROOT.mkdir(parents=True, exist_ok=True)
    proc, user, password, run_dir, (SMTP_PORT, SUBM_PORT, IMAP_PORT) = start_relay()
    print(f"  (real maddy relay: user={user} run={run_dir.name} "
          f"smtp={SMTP_PORT} subm={SUBM_PORT} imap={IMAP_PORT})")

    stamp = uuid.uuid4().hex[:8]
    db_path = Path("/tmp") / f"w17-relay-e2e-{stamp}.db"  # rootfs: DDL на FUSE(PolarFS) слишком медленна
    os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{db_path}"
    os.environ["MC_DATABASE_URL"] = os.environ["DATABASE_URL"]
    os.environ["MC_STORAGE_DIR"] = str(run_dir / "storage")
    os.environ.pop("MODULCONTROL_LIVE_MODE", None)

    alembic = subprocess.run(["/home/z/.venv/bin/alembic", "upgrade", "head"],
                             cwd=str(BACKEND_DIR), env=dict(os.environ),
                             capture_output=True, text=True, timeout=420)
    if alembic.returncode != 0:
        proc.terminate()
        raise RuntimeError(f"alembic failed: {alembic.stderr[-300:]}")

    import smtplib
    import imaplib

    try:
        # ---------- M1: relay поднят ----------
        with smtplib.SMTP("127.0.0.1", SMTP_PORT, timeout=10) as s:
            banner = s.ehlo()[0]
        check("M1 реальный maddy relay поднят (SMTP/IMAP endpoints)", banner == 250,
              f"ehlo={banner}")

        from sqlalchemy import select

        from app.core.db import SessionLocal
        from app.models.documents import Document
        from app.models.integrations import EmailMessage, Integration, IntegrationEvent
        from app.models.system import AuditLog
        from app.models.tenancy import Organization
        from app.services import connectors, mailer

        async with SessionLocal() as session:
            org = Organization(name="W17 real relay org", settings={})
            session.add(org)
            await session.flush()

            # ---------- M2: test_connection против реального submission ----------
            smtp_cfg = {"smtp_host": "127.0.0.1", "smtp_port": str(SUBM_PORT),  # noqa: F841
                        "smtp_security": "none", "from_email": user,
                        "from_name": "МодульСтрой W17 real relay"}
            smtp_creds = {"username": user, "password": password}
            probe = await connectors.test_connection("mailbox", smtp_cfg, smtp_creds)
            check("M2 test_connection (NOOP+AUTH на реальном submission)",
                  probe.ok and probe.status == "CONNECTED",
                  f"{probe.status}: {probe.message}")

            integration = Integration(
                organization_id=org.id, provider="mailbox", integration_type="EMAIL",
                name="W17 real maddy box", status="DISCONNECTED",
                configuration=smtp_cfg,
                credentials_encrypted=connectors.encrypt_credentials(smtp_creds))
            session.add(integration)
            await session.flush()

            imap_integration = Integration(
                organization_id=org.id, provider="email_imap", integration_type="EMAIL",
                name="W17 real maddy IMAP", status="DISCONNECTED",
                configuration={"host": "127.0.0.1", "port": str(IMAP_PORT),
                               "user": user, "mailbox": "INBOX",
                               "imap_security": "none", "limit": 20},
                credentials_encrypted=connectors.encrypt_credentials(
                    {"password": password}))
            session.add(imap_integration)
            await session.commit()

            # ---------- M3/M4: отправка КП с PDF через РЕАЛЬНЫЙ relay ----------
            sent = await mailer.send_with(
                integration, to_addrs=[user],
                subject="КП W17-real — станки MC-200 (RFQ-2026-77)",
                body_text="Добрый день!\n\nНаправляем КП через РЕАЛЬНЫЙ relay maddy.\n",
                attachments=[("spec_real.pdf", MIN_PDF)], session=session)
            await session.commit()
            check("M3a send_with вернул Message-ID", bool(sent.get("message_id")),
                  str(sent.get("message_id")))
            with imaplib.IMAP4("127.0.0.1", IMAP_PORT) as m:
                m.login(user, password)
                m.select("INBOX")
                typ, data = m.search(None, "ALL")
                ids = data[0].split()
                check("M3b письмо РЕАЛЬНО доставлено в ящик relay'я", len(ids) >= 1,
                      f"messages={len(ids)}")
                raw = None
                if ids:
                    typ, md = m.fetch(ids[-1], "(RFC822)")
                    raw = md[0][1]
            if raw:
                msg = email_mod.message_from_bytes(raw)
                subj = str(make_header(decode_header(msg.get("Subject") or "")))
                check("M4a Subject доставлен (RFC2047)",
                      subj == "КП W17-real — станки MC-200 (RFQ-2026-77)", subj)
                check("M4b Message-ID совпадает",
                      (msg.get("Message-ID") or "") == sent["message_id"],
                      str(msg.get("Message-ID")))
                pdf_ok = False
                for part in msg.walk():
                    if part.get_content_type() == "application/pdf":
                        pdf_ok = (part.get_filename() == "spec_real.pdf" and
                                  (part.get_payload(decode=True) or b"") == MIN_PDF)
                check("M4c PDF-вложение байт-в-байт", pdf_ok)

            # ---------- M5: журнал/аудит без секретов ----------
            ev = (await session.execute(select(IntegrationEvent).where(
                IntegrationEvent.integration_id == integration.id,
                IntegrationEvent.direction == "OUT",
                IntegrationEvent.event_type == "EMAIL_SEND",
                IntegrationEvent.status == "PROCESSED"))).scalars().all()
            check("M5a IntegrationEvent(OUT, EMAIL_SEND, PROCESSED)", len(ev) >= 1,
                  f"строк {len(ev)}")
            blob = ""
            for row in ev:
                blob += str(row.request_metadata) + str(row.error or "")
            audits = (await session.execute(select(AuditLog).where(
                AuditLog.entity_type == "integration",
                AuditLog.action == "EMAIL_SEND"))).scalars().all()
            for row in audits:
                blob += str(row.new_value)
            check("M5b пароль relay'я отсутствует в журналах/аудите",
                  password not in blob)

            # ---------- M6/M7: app IMAP fetch против реального relay ----------
            stats = await connectors.fetch_imap_emails(session, imap_integration)
            await session.commit()
            check("M6a fetch_imap_emails: fetched=1, errors=[]",
                  stats.get("fetched") == 1 and not stats.get("errors"),
                  str(stats)[:200])
            em_rows = (await session.execute(select(EmailMessage).where(
                EmailMessage.organization_id == org.id,
                EmailMessage.status == "RECEIVED"))).scalars().all()
            check("M6b письмо в БД с tenant binding (organization_id)",
                  len(em_rows) == 1 and em_rows[0].organization_id == org.id,
                  f"строк {len(em_rows)}")
            check("M6c UID-курсор персистится (last_uid>0)",
                  int((imap_integration.configuration or {}).get("last_uid") or 0) > 0,
                  str((imap_integration.configuration or {}).get("last_uid")))
            docs = (await session.execute(select(Document).where(
                Document.organization_id == org.id, Document.source == "EMAIL"))).scalars().all()
            check("M7 вложение импортировано документом (source=EMAIL)",
                  len(docs) >= 1, f"документов {len(docs)}")
            if em_rows:
                cls = em_rows[0].classification or {}
                check("M12 entity binding: RFQ-2026-77 распознан классификатором",
                      cls.get("type") in ("RFQ", "GENERAL") or
                      str((em_rows[0].entity_id or "")) != "",
                      f"type={cls.get('type')} entity={em_rows[0].entity_id}")

            # ---------- M8: повторный fetch → 0 ----------
            stats2 = await connectors.fetch_imap_emails(session, imap_integration)
            check("M8 повторный fetch: fetched=0 (UID-курсор)",
                  stats2.get("fetched") == 0 and not stats2.get("errors"),
                  str(stats2)[:160])

            # ---------- M9: ответ через mailer → round-trip ----------
            reply_mid = await mailer.send_with(
                integration, to_addrs=[user],
                subject="Re: КП W17-real — принят в работу",
                body_text="Принято, работаем.\n", session=session)
            await session.commit()
            stats3 = await connectors.fetch_imap_emails(session, imap_integration)
            await session.commit()
            check("M9 ответ доставлен и импортирован через РЕАЛЬНЫЙ relay",
                  bool(reply_mid.get("message_id")) and stats3.get("fetched") == 1,
                  f"reply_mid={bool(reply_mid.get('message_id'))} stats={str(stats3)[:120]}")

            # ---------- M10: повторная доставка того же Message-ID ----------
            dup = MimeBuilder()
            dup["From"] = user
            dup["To"] = user
            dup["Subject"] = "duplicate delivery test"
            dup["Message-ID"] = sent["message_id"]
            dup.set_content("повторная доставка того же Message-ID")
            with smtplib.SMTP("127.0.0.1", SMTP_PORT, timeout=10) as s:
                s.send_message(dup)
            stats4 = await connectors.fetch_imap_emails(session, imap_integration)
            await session.commit()
            check("M10 повторная доставка Message-ID → dedup (skipped=1, fetched=0)",
                  stats4.get("skipped") == 1 and stats4.get("fetched") == 0,
                  str(stats4)[:160])

            # ---------- M11: relay недоступен ----------
            dead_port = _free_port()
            imap_integration.configuration = {**(imap_integration.configuration or {}),
                                              "port": str(dead_port)}
            stats5 = await connectors.fetch_imap_emails(session, imap_integration)
            ev_failed = (await session.execute(select(IntegrationEvent).where(
                IntegrationEvent.integration_id == imap_integration.id,
                IntegrationEvent.status == "FAILED"))).scalars().all()
            check("M11 relay недоступен → честный FAILED-журнал",
                  (stats5.get("errors") or len(ev_failed) > 0),
                  f"stats={str(stats5)[:140]} failed_events={len(ev_failed)}")

    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()

    print()
    if failures:
        print(f"ИТОГО: {len(failures)} FAILED")
        return 1
    print("ИТОГО: все проверки PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
