"""Сквозная коммерческая цепочка (roadmap D-1; ТЗ 10.20, 10.24, 10.29, 10.92).

Связывание УЖЕ СУЩЕСТВУЮЩИХ машин состояний там, где ТЗ требует продолжения
процесса, а существующие подсистемы его не продолжали (пробелы D-1, подтверждённые
адресной проверкой кода W2-5):

1. RFQ → QUOTATION при подготовке КП. ТЗ 10.20: «…→ QUOTATION → NEGOTIATION →
   WON/LOST»; §16: «Коммерческое предложение создаётся на основе RFQ».
   До W2-5 создание КП (generic POST /quotes, rfq_id) оставляло RFQ в
   IN_PROGRESS — воронка и последующие ворота не видели, что КП готовится.
2. QUOTE WON → RFQ WON. ТЗ 10.20: RFQ завершается WON/LOST; 10.92 «Full Project
   Example»: «После победы: RFQ WON → PROJECT CREATED → CONTRACT IMPORTED»;
   10.29: «Проект может появиться: RFQ WON». До W2-5 результат КП (WON) не
   доезжал до RFQ — терминальное состояние обращения не фиксировалось, а
   следующий шаг эталонной цепочки ТЗ не имел фактического триггера в данных.

Правила безопасности (граница среза, без выдуманных правил):
- движение ТОЛЬКО по существующей статус-машине RFQ (workflows.can_transition):
  прямого QUOTATION→WON машина не разрешает — используется путь по машине
  QUOTATION → NEGOTIATION → WON (два легальных перехода, честный след);
- гейт квалификации (W2-2, ТЗ 10.22) вызывается для КАЖДОГО продвижения через
  ту же rfq_qualification_service.gate_transition — блокировка BLOCK-режимом
  НЕ обходится: синхронизация skip (без ошибки), КП-переход не страдает;
- LOST-синхронизация НЕ реализуется: по одному RFQ может быть несколько КП,
  проигрыш одного КП не означает проигрыш обращения — такого правила в ТЗ нет
  (RFQ LOST остаётся ручным решением);
- WON — терминальный выход обращения (10.20): повторная синхронизация
  идемпотентна (RFQ уже WON — без повторных переходов/событий/аудита);
- изоляция организаций: RFQ загружается строго по (id, organization_id = org КП);
  несуществующий/чужой rfq_id → синхронизация не выполняется;
- события/аудит пишутся здесь (паттерн lead_conversion_service): RFQ_STATUS_CHANGED
  с via-меткой и аудит TRANSITION с via — след цепочки различим в истории.
"""
from __future__ import annotations

import logging

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import audit as audit_service, events
from app.domain import workflows
from app.models.commercial import Rfq
from app.models.quotes import Quote

logger = logging.getLogger("modulcontrol.commercial_chain")

# via-метки в payload события/аудита (след сквозной цепочки различим)
VIA_QUOTE_CREATED = "quote_created_sync"
VIA_QUOTE_WON = "quote_won_sync"

# Статусы RFQ, из которых подготовка КП продвигает обращение к QUOTATION
# (прямые переходы по машине ТЗ 10.20; NEW/QUALIFICATION не трогаются — там
# свой процесс квалификации/обработки, честная граница среза).
_RFQ_PRE_QUOTATION = ("IN_PROGRESS", "CLARIFICATION")


async def _load_rfq_of_quote(session: AsyncSession, quote: Quote) -> Rfq | None:
    """RFQ данного КП в ЕГО организации (изоляция: чужой/несуществующий id → None)."""
    if not quote.rfq_id:
        return None
    return (await session.execute(select(Rfq).where(
        Rfq.id == quote.rfq_id, Rfq.organization_id == quote.organization_id))).scalars().first()


async def _rfq_transition(session: AsyncSession, rfq: Rfq, to_status: str,
                          via: str, reason: str) -> dict | None:
    """Легальный переход RFQ с гейтом квалификации (единая семантика с /transition и PATCH).

    Возвращает описание перехода или None, если переход не разрешён машиной/
    заблокирован гейтом (BLOCK-режим квалификации НЕ обходится — skip).
    Событие RFQ_STATUS_CHANGED и аудит TRANSITION пишутся здесь (via-метка).
    """
    if not workflows.can_transition("RFQ", rfq.status, to_status):
        return None
    from app.services import rfq_qualification_service as rfq_qual

    gate = await rfq_qual.gate_transition(session, rfq.organization_id, rfq, to_status)
    if gate.get("blocked"):
        return {"skipped": True, "blocked_by": gate.get("codes") or [],
                "from": rfq.status, "to": to_status}
    old = rfq.status
    rfq.status = to_status
    await events.emit_event(session, event_type="RFQ_STATUS_CHANGED", entity_type="rfq",
                            entity_id=rfq.id,
                            payload={"from": old, "to": to_status, "number": rfq.number,
                                     "via": via, "reason": reason},
                            organization_id=rfq.organization_id)
    await audit_service.audit(session, entity_type="rfq", entity_id=rfq.id,
                              action="TRANSITION",
                              old_value={"status": old},
                              new_value={"status": to_status, "reason": reason, "via": via},
                              organization_id=rfq.organization_id)
    return {"from": old, "to": to_status}


async def advance_rfq_on_quote_change(session: AsyncSession, quote: Quote) -> dict | None:
    """RFQ → QUOTATION при подготовке КП (after_write spec quotes: POST и PATCH).

    Продвижение только из IN_PROGRESS/CLARIFICATION (прямые переходы машины);
    RFQ в NEW/QUALIFICATION/QUOTATION/NEGOTIATION/WON/LOST/ARCHIVED не трогается.
    Блокировка квалификацией (BLOCK-режим, INCOMPLETE_RFQ) — skip без ошибки:
    создание КП — легальное действие, ворота QUOTATION-цели не обходятся.
    """
    rfq = await _load_rfq_of_quote(session, quote)
    if not rfq or rfq.status not in _RFQ_PRE_QUOTATION:
        return None
    moved = await _rfq_transition(session, rfq, "QUOTATION", VIA_QUOTE_CREATED,
                                  "Подготовка КП по обращению (ТЗ 10.20/§16)")
    if moved:
        logger.info("commercial_chain_rfq_advanced", extra={"props": {
            "rfq_id": rfq.id, "quote_id": quote.id, **moved}})
    return moved


async def sync_rfq_on_quote_won(session: AsyncSession, quote: Quote) -> dict:
    """QUOTE WON → RFQ WON (минимальный путь по машине ТЗ 10.20).

    - RFQ уже WON → идемпотентный skip (повторное решение/повторная обработка
      не создают повторных переходов);
    - RFQ в NEGOTIATION → один переход NEGOTIATION → WON;
    - RFQ в QUOTATION → путь по машине QUOTATION → NEGOTIATION → WON (машина
      не разрешает QUOTATION→WON напрямую; промежуточный переход оставляет
      честный след, а не «телепорт» статуса);
    - иные статусы (NEW/IN_PROGRESS/CLARIFICATION/LOST/ARCHIVED) — skip: полная
      воронка обращения не завершена либо обращение закрыто вручную;
    - блокировка гейтом квалификации на промежуточном шаге — skip всей
      синхронизации (BLOCK-режим не обходится; КП-переход не страдает).
    """
    rfq = await _load_rfq_of_quote(session, quote)
    if not rfq:
        return {"skipped": True, "reason": "rfq_not_found_in_quote_org"}
    if rfq.status == "WON":
        return {"skipped": True, "reason": "rfq_already_won"}
    steps: list[dict] = []
    if rfq.status == "QUOTATION":
        moved = await _rfq_transition(session, rfq, "NEGOTIATION", VIA_QUOTE_WON,
                                      "Сделка по КП выиграна (ТЗ 10.20: QUOTATION → NEGOTIATION)")
        if moved is None:
            return {"skipped": True, "reason": "machine_denied", "steps": steps}
        if moved.get("skipped"):
            return {"skipped": True, "reason": "qualification_gate",
                    "blocked_by": moved.get("blocked_by"), "steps": steps}
        steps.append(moved)
    moved = await _rfq_transition(session, rfq, "WON", VIA_QUOTE_WON,
                                  "Сделка по КП выиграна (ТЗ 10.20/10.92)")
    if moved is None:
        return {"skipped": True, "reason": "machine_denied", "steps": steps}
    if moved.get("skipped"):
        return {"skipped": True, "reason": "qualification_gate",
                "blocked_by": moved.get("blocked_by"), "steps": steps}
    steps.append(moved)
    logger.info("commercial_chain_rfq_won", extra={"props": {
        "rfq_id": rfq.id, "quote_id": quote.id, "steps": steps}})
    return {"rfq_id": rfq.id, "steps": steps}
