#!/usr/bin/env python3
"""W1-4 / GAP-028 (DEF-030) — enforce денежного AI-бюджета (unit gateway).

Проверяет на изолированной БД (прямой вызов gateway.generate — та же точка, что
у всех агентов/воркеров):
1. политика reject: превышение → BusinessRuleBlocked, ai_run НЕ создаётся,
   событие AI_BUDGET_EXCEEDED фиксируется, IN_APP-уведомление админам;
2. политика degrade_mock (В10-дефолт): платный вызов запрещён → mock с
   fallback_reason='budget_exceeded', ai_run создаётся;
3. бюджет per-org: организация без лимита не затрагивается;
4. WARN80: уведомление при 80% — раз в месяц (дедуп);
5. счётчикный FREE-лимит ai_runs_month продолжает работать (не регрессировал).

Запуск: /home/z/.venv/bin/python3 tests/run_isolated.py tests/ai_budget_w14.py
"""
from __future__ import annotations

import asyncio
import os
import sqlite3
import sys

BACKEND_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, BACKEND_DIR)

DB_PATH = os.environ.get("MC_DB_PATH", "")
BASE = os.environ.get("MC_SMOKE_BASE", "")
if not DB_PATH:
    raise SystemExit("запуск только через tests/run_isolated.py")

# Конфиг БД — на изолированную БД контура ДО импорта app.*
os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{DB_PATH}"
os.environ["MC_DATABASE_URL"] = os.environ["DATABASE_URL"]
os.environ.pop("MODULCONTROL_LIVE_MODE", None)

failures: list[str] = []


def check(name: str, passed: bool, detail: str = "") -> bool:
    mark = "PASS" if passed else "FAIL"
    print(f"  [{mark}] {name}" + (f" — {detail}" if detail and not passed else ""))
    if not passed:
        failures.append(f"{name} :: {detail}")
    return passed


def db_scalar(sql: str, params: tuple = ()):
    con = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    try:
        return con.execute(sql, params).fetchone()[0]
    finally:
        con.close()


async def main() -> int:  # noqa: PLR0915
    from sqlalchemy import select

    from app.core.db import SessionLocal
    from app.core.billing import ai_budget_status, enforce_ai_budget, enforce_limit
    from app.core.errors import BusinessRuleBlocked
    from app.ai.gateway import generate
    from app.models.ai import AiRun
    from app.models.tenancy import Organization

    async with SessionLocal() as session:
        def mkorg(name: str, settings: dict) -> Organization:
            return Organization(name=name, settings=settings)

        org_reject = mkorg("W14 reject", {"ai_monthly_budget_limit": 0.000001, "ai_budget_policy": "reject"})
        org_degrade = mkorg("W14 degrade", {"ai_monthly_budget_limit": 0.000001, "ai_budget_policy": "degrade_mock"})
        org_free = mkorg("W14 no-limit", {})
        session.add_all([org_reject, org_degrade, org_free])
        await session.flush()

        # пользователь-владелец reject-org — адресат бюджетных уведомлений
        from app.models.tenancy import OrganizationMember, Role, User, UserRole
        u = User(email=f"w14-owner-{org_reject.id[:8]}@test.local", password_hash="x",
                 first_name="W14", last_name="Owner", status="ACTIVE")
        session.add(u)
        await session.flush()
        session.add(OrganizationMember(organization_id=org_reject.id, user_id=u.id))
        owner_role = (await session.execute(select(Role).where(
            Role.name == "OWNER", Role.organization_id.in_([None, org_reject.id])))).scalars().first()
        if owner_role is None:
            owner_role = Role(name="OWNER", description="W14 test owner")
            session.add(owner_role)
            await session.flush()
        session.add(UserRole(organization_id=org_reject.id, user_id=u.id, role_id=owner_role.id))
        u2 = User(email=f"w14-owner-{org_degrade.id[:8]}@test.local", password_hash="x",
                  first_name="W14", last_name="OwnerD", status="ACTIVE")
        session.add(u2)
        await session.flush()
        session.add(OrganizationMember(organization_id=org_degrade.id, user_id=u2.id))
        session.add(UserRole(organization_id=org_degrade.id, user_id=u2.id, role_id=owner_role.id))
        await session.flush()

        # ---------- 1. reject-политика: первый вызов проходит (0 < limit), второй заблокирован
        r1 = await generate(session, agent_code="W14_TEST", task_type="TEST", organization_id=org_reject.id,
                            system_prompt="s", user_prompt="u")
        await session.commit()
        check("первый вызов в пределах лимита проходит", bool(r1) and not r1.meta.get("fallback_reason"), str(r1.meta)[:100])
        spent = (await ai_budget_status(session, org_reject.id))["spent"]
        check("cost первого вызова зафиксирован (>0)", spent > 0, str(spent))

        blocked = False
        ai_runs_before = db_scalar("SELECT count(*) FROM ai_runs WHERE organization_id=?", (org_reject.id,))
        try:
            await generate(session, agent_code="W14_TEST", task_type="TEST", organization_id=org_reject.id,
                           system_prompt="s2", user_prompt="u2")
            await session.commit()
        except BusinessRuleBlocked as exc:
            blocked = getattr(exc, "code", None) == "BUDGET_EXCEEDED" or "бюджет" in str(exc)
        check("превышение при reject → BusinessRuleBlocked (BUDGET_EXCEEDED)", blocked)
        ai_runs_after = db_scalar("SELECT count(*) FROM ai_runs WHERE organization_id=?", (org_reject.id,))
        check("заблокированный вызов НЕ создаёт ai_run", ai_runs_after == ai_runs_before,
              f"{ai_runs_before} → {ai_runs_after}")
        ev = db_scalar("SELECT count(*) FROM events WHERE event_type='AI_BUDGET_EXCEEDED' AND entity_id=?",
                       (org_reject.id,))
        check("событие AI_BUDGET_EXCEEDED зафиксировано", ev >= 1, str(ev))
        notif = db_scalar("SELECT count(*) FROM notifications WHERE entity_type='ai_budget' "
                          "AND entity_id LIKE ? || ':EXCEEDED'", (org_reject.id,))
        check("IN_APP-уведомление админам о превышении создано", notif >= 1, str(notif))

        # ---------- 2. degrade_mock: платный вызов запрещён, mock с fallback_reason
        # первый вызов degrade-org в пределах лимита (0 < limit) — обычный путь
        await generate(session, agent_code="W14_TEST", task_type="TEST", organization_id=org_degrade.id,
                       system_prompt="s", user_prompt="u")
        await session.commit()
        # второй вызов — превышение → платный запрещён, mock с fallback_reason
        r2 = await generate(session, agent_code="W14_TEST", task_type="TEST", organization_id=org_degrade.id,
                            system_prompt="s", user_prompt="u")
        await session.commit()
        check("degrade: результат получен", bool(r2))
        check("degrade: fallback_reason='budget_exceeded'",
              r2.meta.get("fallback_reason") == "budget_exceeded" and r2.fallback_used, str(r2.meta)[:120])
        check("degrade: провайдер — mock (fail-closed для платного)",
              r2.provider == "mock", r2.provider)
        runs_degrade = db_scalar("SELECT count(*) FROM ai_runs WHERE organization_id=?", (org_degrade.id,))
        check("degrade: ai_run создаётся (телеметрия деградации)", runs_degrade >= 2, str(runs_degrade))

        # ---------- 3. per-org: организация без лимита не затронута
        r3 = await generate(session, agent_code="W14_TEST", task_type="TEST", organization_id=org_free.id,
                            system_prompt="s", user_prompt="u")
        await session.commit()
        check("org без лимита: вызов без деградации",
              bool(r3) and not r3.meta.get("fallback_reason"), str(r3.meta)[:100])

        # ---------- 4. WARN80 раз в месяц
        status_d = await ai_budget_status(session, org_degrade.id)
        limit80 = status_d["spent"] / 0.85  # ratio ≈ 0.85 ≥ 80%, но spent < limit
        org_degrade.settings = {**org_degrade.settings, "ai_monthly_budget_limit": limit80}
        session.add(org_degrade)
        await session.flush()
        before80 = db_scalar("SELECT count(*) FROM notifications WHERE entity_type='ai_budget' AND entity_id LIKE ? || ':WARN80'",
                             (org_degrade.id,))
        r4 = await generate(session, agent_code="W14_TEST", task_type="TEST", organization_id=org_degrade.id,
                            system_prompt="s", user_prompt="u")
        await session.commit()
        after80 = db_scalar("SELECT count(*) FROM notifications WHERE entity_type='ai_budget' AND entity_id LIKE ? || ':WARN80'",
                            (org_degrade.id,))
        check("WARN80 при ≥80% создаётся один раз", after80 == before80 + 1, f"{before80} → {after80}")
        await generate(session, agent_code="W14_TEST", task_type="TEST", organization_id=org_degrade.id,
                       system_prompt="s", user_prompt="u2")
        await session.commit()
        after80b = db_scalar("SELECT count(*) FROM notifications WHERE entity_type='ai_budget' AND entity_id LIKE ? || ':WARN80'",
                             (org_degrade.id,))
        check("WARN80 не дублируется на следующем вызове", after80b == after80, f"{after80} → {after80b}")

        # ---------- 5. счётчикный FREE-лимит не регрессировал (ai_runs_month=30 на FREE)
        org_free.plan = "FREE"
        org_free.subscription_status = "ACTIVE"
        session.add(org_free)
        await session.flush()
        from app.core.billing import _count
        from app.models.tenancy import Organization as Org
        org_free_row = (await session.execute(select(Org).where(Org.id == org_free.id))).scalars().first()
        # доводим счётчик до лимита: 30 ai_runs_month на FREE (PLAN_LIMITS)
        from app.core.billing import PLAN_LIMITS
        free_limit = (PLAN_LIMITS.get("FREE") or {}).get("ai_runs_month")
        if isinstance(free_limit, int):
            # счётчикный лимит считает ai_TASKS (enforce на входе задач), не ai_runs
            from app.models.ai import AiTask
            existing = await _count(session, AiTask, org_free.id)
            need = max(0, free_limit - existing)
            for i in range(need):
                session.add(AiTask(organization_id=org_free.id, agent_code="W14_TEST",
                                   task_type="TEST", status="COMPLETED"))
            await session.flush()
            blocked2 = False
            try:
                await enforce_limit(session, org_free_row, "ai_runs_month")
            except BusinessRuleBlocked as exc:
                blocked2 = getattr(exc, "code", None) == "LIMIT_REACHED"
            check(f"счётчикный FREE-лимит ai_runs_month={free_limit} работает",
                  blocked2, "не заблокировал при исчерпании")
        else:
            check("PLAN_LIMITS FREE содержит ai_runs_month", False, str(PLAN_LIMITS.get("FREE")))

    print()
    if failures:
        print(f"ИТОГО W1-4: FAIL ({len(failures)}): {failures}")
        return 1
    print("ИТОГО W1-4: PASS — денежный AI-бюджет enforced (GAP-028/DEF-030)")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
