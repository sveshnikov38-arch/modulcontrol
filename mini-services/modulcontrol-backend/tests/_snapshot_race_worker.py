#!/usr/bin/env python3
"""Воркер межпроцессного теста снимков Project Truth (ACTIVATION §3B).

Каждый воркер — ОТДЕЛЬНЫЙ python-процесс со СВОИМ реестром per-project
asyncio.Lock (модульное состояние не разделяется между процессами) и своим
подключением к общей SQLite-БД. Совместно с файловым рандеву это создаёт
НАСТОЯЩУЮ межпроцессную гонку записи снимков: защиту обеспечивает только
UNIQUE-индекс (organization_id, project_id, snapshot_version) + ретрай
save_truth_snapshot, а не intra-process lock.

Порядок: медленный импорт приложения → рандеву (оба процесса готовы) →
одновременная запись. Окно гонки — миллисекунды.

Использование:
    python3 _snapshot_race_worker.py <project_id> <org_id> <variant> <rdv_dir>

Вывод: строка "RACE_RESULT variant=... created=... version=... fingerprint=...".
"""
from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

# --- Импорт приложения ДО рандеву (движок создаётся на DATABASE_URL из env) ---
from app.core.db import SessionLocal, current_organization_id, current_user_id  # noqa: E402
from app.core.tenant_guard import register_tenant_guard  # noqa: E402
from app.domain.truth import ProjectTruth, TruthLine  # noqa: E402
from app.services.truth_snapshot_service import save_truth_snapshot  # noqa: E402


def main() -> int:
    project_id, org_id, variant, rdv_dir = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4]

    # В веб-контексте tenant guard регистрирует lifespan (app.main); воркер
    # работает вне приложения — регистрирует before_flush сам
    # (автозаполнение organization_id при вставке).
    register_tenant_guard()

    # --- Рандеву: оба процесса начинают запись ОДНОВРЕМЕННО ---
    rdv = Path(rdv_dir) / "ready.txt"
    with open(rdv, "a", encoding="utf-8") as fh:
        fh.write(f"{variant}\n")
    deadline = time.time() + 30
    while time.time() < deadline:
        try:
            if len(rdv.read_text(encoding="utf-8").split()) >= 2:
                break
        except OSError:
            pass
        time.sleep(0.02)
    else:
        print(f"RACE_ERROR variant={variant} message=rendezvous timeout", file=sys.stderr)
        return 3

    async def run() -> None:
        current_organization_id.set(org_id)
        current_user_id.set("race-worker")
        truth = ProjectTruth(project_id=project_id)
        truth.lines = [TruthLine(key=f"eq:variant-{variant}",
                                 name=f"Вариант {variant}",
                                 equipment_id=f"variant-{variant}")]
        truth.financial = {"revenue": 100.0 if variant == "A" else 200.0, "cost": 50.0}
        async with SessionLocal() as session:
            res = await save_truth_snapshot(session, project_id=project_id,
                                            truth=truth, source="RACE_TEST")
            await session.commit()
            snap = res["snapshot"]
            print(f"RACE_RESULT variant={variant} created={res['created']} "
                  f"version={snap['snapshot_version']} fingerprint={snap['fingerprint']}")

    asyncio.run(run())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
