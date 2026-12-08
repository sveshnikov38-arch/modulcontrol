"""Pre-send Quote Checklist (P0-3) — единые ворота отправки КП клиенту.

Требование P0-3: КП уходит клиенту только после обязательной проверки данных,
независимо от API-пути. Все пути, выпускающие КП к клиенту, обязаны проходить
через enforce_send_checklist():

  - POST /quotes/{id}/send                (письмо/черновик + переход APPROVED→SENT);
  - POST /quotes/{id}/transition → SENT   (quote_transition_service);
  - PATCH  /quotes/{id} {"status":"SENT"} (lifecycle_service → quote_transition_service).

Принципы (преемственность P0-2):
  - чеклист детерминированный и считается backend'ом из данных КП — клиент не
    может «объявить» готовность словами;
  - блокеры (FAIL, blocker=true) запрещают отправку → 409 BUSINESS_RULE_BLOCKED
    с перечнем незакрытых пунктов и подсказкой правильного пути;
  - предупреждения (WARN) не блокируют, но остаются в снимке проверки;
  - КАЖДАЯ попытка отправки (успешная и заблокированная) сохраняется в
    quote_send_checks — доказуемая история: что проверялось, кто, когда;
  - единственная точка логики: сервис не создаёт второй статус-машины и не
    дублирует Margin Guard — переиспользует evaluate_quote_guard/active_override.
"""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import BusinessRuleBlocked
from app.models.commercial import RequirementExtractLink, Requirement
from app.models.quotes import Quote, QuoteItem, QuoteSendCheck, QuoteVersion
from app.services.margin_guard_service import active_override, evaluate_quote_guard
from app.services.quote_readiness_service import (
    POLICY_BLOCK,
    POLICY_CONTROLLED_OVERRIDE,
    active_readiness_override,
    get_readiness_policy,
)
from app.services.requirement_coverage_service import uncovered_mandatory_for_quote

PASS, WARN, FAIL = "PASS", "WARN", "FAIL"


async def _latest_version(session: AsyncSession, quote: Quote) -> QuoteVersion | None:
    return (await session.execute(select(QuoteVersion).where(QuoteVersion.quote_id == quote.id)
                                  .order_by(QuoteVersion.version_number.desc()).limit(1))).scalars().first()


async def _unresolved_links_for_rfq(session: AsyncSession, organization_id: str, rfq_id: str) -> list[RequirementExtractLink]:
    """Неподтверждённые связи извлечения RFQ (для pre-send предупреждения)."""
    req_ids = (await session.execute(select(Requirement.id).where(
        Requirement.rfq_id == rfq_id, Requirement.organization_id == organization_id))).scalars().all()
    if not req_ids:
        return []
    rows = (await session.execute(
        select(RequirementExtractLink).where(
            RequirementExtractLink.organization_id == organization_id,
            RequirementExtractLink.status == "NEEDS_REVIEW",
            RequirementExtractLink.old_requirement_id.in_(req_ids)
            | RequirementExtractLink.new_requirement_id.in_(req_ids),
        ).order_by(RequirementExtractLink.created_at))).scalars().all()
    return list(rows)


async def evaluate_send_checklist(session: AsyncSession, organization_id: str, quote: Quote,
                                  recipient: str | None = None) -> dict:
    """Живая оценка чеклиста отправки (без записи). Возвращает {result, items, version_id}.

    Блокеры: нет версии; нет позиций; позиции заполнены не полностью
    (наименование/количество/цена продажи); получатель не определён;
    маржа последней версии ниже критического порога без действующего override.
    Предупреждения: не указан срок действия; КП ещё не утвердждено.
    """
    items: list[dict] = []

    def add(code: str, title: str, status: str, blocker: bool, detail: str = "") -> None:
        items.append({"code": code, "title": title, "status": status,
                      "blocker": blocker, "detail": detail})

    version = await _latest_version(session, quote)

    # 1. Версия предложения (блокер)
    if version:
        add("version_exists", "У КП есть версия предложения", PASS, True)
    else:
        add("version_exists", "У КП есть версия предложения", FAIL, True,
            "Сначала добавьте позиции — POST /quotes/{id}/versions")
        add("items_present", "В версии есть позиции", FAIL, True, "Версии нет")
        add("items_complete", "Все позиции заполнены", FAIL, True, "Версии нет")
        add("margin_state", "Margin Guard: маржа проверена", FAIL, True, "Версии нет")
        add("recipient_resolvable", "Получатель определён",
            PASS if (quote.client_id or (recipient or "").strip()) else FAIL, True)
        add("requirement_coverage", "Обязательные требования RFQ покрыты позициями КП",
            WARN, False, "Версии нет")
        add("valid_until_set", "Указан срок действия предложения", WARN, False,
            "Срок действия не указан")
        add("approval_state", "КП утвердждено до отправки", WARN, False,
            f"КП в статусе {quote.status}")
        return {"result": "BLOCKED", "items": items, "version_id": None}

    # 2. Позиции присутствуют (блокер)
    rows = (await session.execute(select(QuoteItem).where(
        QuoteItem.quote_version_id == version.id))).scalars().all()
    add("items_present", "В версии есть позиции", PASS if rows else FAIL, True,
        "" if rows else "Версия без позиций — отправлять нечего")

    # 3. Позиции заполнены (блокер): наименование, количество > 0, цена продажи > 0
    broken = []
    for i in rows:
        problems = []
        if not (i.description or "").strip():
            problems.append("нет наименования")
        if float(i.quantity or 0) <= 0:
            problems.append("количество ≤ 0")
        if float(i.unit_price or 0) <= 0:
            problems.append("цена продажи не рассчитана")
        if problems:
            broken.append(f"«{(i.description or 'без наименования')[:60]}»: {', '.join(problems)}")
    add("items_complete", "Все позиции заполнены (наименование, количество, цена)",
        FAIL if broken else PASS, True, "; ".join(broken[:3]) or "")

    # 4. Получатель определён (блокер): клиент КП или явный email в запросе
    add("recipient_resolvable", "Получатель определён (клиент КП или email в запросе)",
        PASS if (quote.client_id or (recipient or "").strip()) else FAIL, True,
        "" if (quote.client_id or (recipient or "").strip())
        else "У КП не указан клиент и в запросе нет email")

    # 5. Margin Guard по последней версии (блокер; преемственность P0-2).
    #    BLOCKED без override запрещает и отправку: иначе КП можно утвердить
    #    с хорошей маржой, подменить версию ниже порога и отправить её клиенту.
    guard = await evaluate_quote_guard(session, organization_id, quote)
    if guard["status"] != "BLOCKED":
        add("margin_state", "Margin Guard: маржа не ниже критического порога", PASS, True)
    elif await active_override(session, organization_id, quote.id):
        add("margin_state", "Margin Guard: маржа не ниже критического порога", PASS, True,
            f"Утверждено с исключением (override активен): маржа {guard['margin_percent']}% "
            f"ниже порога {guard['critical_margin']}% — нарушение сохранено в журнале")
    else:
        add("margin_state", "Margin Guard: маржа не ниже критического порога", FAIL, True,
            f"{guard['message']} Утвердите КП заново или оформите управляемый override "
            "(POST /quotes/{id}/margin-override, право margin.override)")

    # 6. Покрытие обязательных требований RFQ.
    #    Режим по умолчанию WARN — прежнее поведение без изменений (HARDENING II §5:
    #    подтверждённого правила блокировки в продуктовой модели нет; переход в
    #    BLOCK/CONTROLLED_OVERRIDE выполняет владелец настройкой организации
    #    quote_readiness_policy; блокировка использует СУЩЕСТВУЮЩИЕ ворота
    #    enforce_send_checklist → 409, без второй статус-машины).
    #    Только доказанные связи (QuoteItem.requirement_id), без текстовых эвристик.
    uncovered = await uncovered_mandatory_for_quote(session, organization_id, quote, version.id)
    if not quote.rfq_id:
        add("requirement_coverage", "Обязательные требования RFQ покрыты позициями КП",
            PASS, False, "КП без привязки к RFQ — требования не отслеживаются")
    elif uncovered:
        names = "; ".join(f"«{u['name']}» ({u['coverage']})" for u in uncovered[:5])
        policy = await get_readiness_policy(session, organization_id)
        base_detail = (f"Непокрытых обязательных требований: {len(uncovered)} — {names}")
        if policy["mode"] == POLICY_BLOCK:
            add("requirement_coverage", "Обязательные требования RFQ покрыты позициями КП",
                FAIL, True,
                f"{base_detail}. Режим политики готовности: BLOCK — отправка недопустима, "
                "пока обязательные требования не покрыты")
        elif policy["mode"] == POLICY_CONTROLLED_OVERRIDE:
            ov = await active_readiness_override(session, organization_id, quote.id, version.id)
            if ov:
                add("requirement_coverage", "Обязательные требования RFQ покрыты позициями КП",
                    WARN, False,
                    f"{base_detail}. Действует контролируемое исключение (override версии "
                    f"{ov.entity_version_number}): причина — {ov.reason}; нарушение сохранено "
                    "в журнале override_records")
            else:
                add("requirement_coverage", "Обязательные требования RFQ покрыты позициями КП",
                    FAIL, True,
                    f"{base_detail}. Режим политики: CONTROLLED_OVERRIDE — оформите управляемое "
                    "исключение: POST /quotes/{id}/readiness-override (право margin.override, "
                    "причина, влияние, подтверждение, аудит)")
        else:
            # WARN — прежнее поведение (предупреждение, не блокер)
            add("requirement_coverage", "Обязательные требования RFQ покрыты позициями КП",
                WARN, False, base_detail)
    else:
        add("requirement_coverage", "Обязательные требования RFQ покрыты позициями КП",
            PASS, False, "")

    # 6b. Неподтверждённые связи после повторного извлечения (HARDENING II §3-§4):
    #     предупреждение (не блокер) — видны до отправки, разрешаются проверкой
    #     связей в RFQ («История извлечений»). Только неисполненные NEEDS_REVIEW.
    if quote.rfq_id:
        unresolved = await _unresolved_links_for_rfq(session, organization_id, quote.rfq_id)
        if unresolved:
            add("requirement_extract_links",
                "Связи требований после повторного извлечения подтверждены",
                WARN, False,
                f"Связей, требующих ручной проверки: {len(unresolved)} — разрешите их "
                "в карточке RFQ (раздел «История извлечений»)")

    # 7. Срок действия (предупреждение): попадает в DOCX/письмо
    add("valid_until_set", "Указан срок действия предложения",
        PASS if quote.valid_until else WARN, False,
        "" if quote.valid_until else "Срок действия не указан — в документе не будет «Действительно до»")

    # 8. Утверждение (предупреждение): SENT достигается только из APPROVED, но
    #    send-эндпоинт умеет готовить черновик и для неутверждённого КП — не ломаем.
    add("approval_state", "КП утвердждено до отправки",
        PASS if quote.status in ("APPROVED", "SENT", "NEGOTIATION", "WON") else WARN, False,
        "" if quote.status in ("APPROVED", "SENT", "NEGOTIATION", "WON")
        else f"КП в статусе {quote.status}: письмо уйдёт черновиком, статус не изменится")

    blocked = any(i["status"] == FAIL and i["blocker"] for i in items)
    return {"result": "BLOCKED" if blocked else "PASSED", "items": items, "version_id": version.id}


async def enforce_send_checklist(session: AsyncSession, auth, quote: Quote,
                                 recipient: str | None = None) -> dict:
    """Единые ворота отправки: 409 при блокерах + снимок проверки в quote_send_checks.

    Вызывается ДО изменений статуса/письма во всех путях отправки. Снимок
    заблокированной попытки коммитится отдельно (доказательство попытки), сам
    запрос возвращает 409 BUSINESS_RULE_BLOCKED с перечнем блокеров.
    """
    report = await evaluate_send_checklist(session, auth.organization_id, quote, recipient)
    session.add(QuoteSendCheck(
        organization_id=auth.organization_id, quote_id=quote.id,
        version_id=report.get("version_id"), result=report["result"],
        items=report["items"], actor=auth.user_id))
    if report["result"] == "BLOCKED":
        # Снимок заблокированной попытки — доказательство (транзакция чистая:
        # enforce вызывается до мутаций, поэтому частичного состояния не остаётся)
        await session.commit()
        failed = [i["title"] for i in report["items"] if i["status"] == FAIL and i["blocker"]]
        raise BusinessRuleBlocked(
            "Отправка КП заблокирована чеклистом (P0-3): " + "; ".join(failed) +
            ". Полный чеклист: GET /quotes/{id}/send-checklist")
    return report
