"""Execution API: пакеты работ, монтаж, справочные данные (ТЗ 5.32, 36-40 ч.2)."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import audit as audit_service, events
from app.core.context import AuthContext, get_auth
from app.core.db import get_session, utcnow
from app.core.envelope import ok
from app.core.errors import ConflictError, Forbidden, NotFound, ValidationFailed
from app.models.execution import AsBuiltDocument, AsBuiltItem, InstalledEquipment, WorkPackage
from app.models.projects import Project

router = APIRouter()


@router.get("/as-built/{document_id}/items")
async def list_as_built_items(document_id: str, session: AsyncSession = Depends(get_session),
                              auth: AuthContext = Depends(get_auth)):
    """Снимок позиций последней сверки as-built (ТЗ 6.29/40) — READ-ONLY источник
    для UI (C-7): класс MISSING/CHANGED/EXTRA/MATCHED хранится сервером в
    as_built_items при POST /as-built/{id}/check. Запись снимка — только сверка
    (дедуп: пересверка заменяет снимок); отдельное создание/правка позиций API
    не предоставляет (машина AS_BUILT не обходится). Org-фильтр обязателен."""
    auth.require("execution.read")
    ab = (await session.execute(select(AsBuiltDocument).where(
        AsBuiltDocument.id == document_id,
        AsBuiltDocument.organization_id == auth.organization_id))).scalars().first()
    if not ab:
        raise NotFound("Исполнительная документация не найдена")
    rows = (await session.execute(select(AsBuiltItem).where(
        AsBuiltItem.as_built_document_id == document_id).order_by(AsBuiltItem.description))).scalars().all()
    return ok([{"id": i.id, "description": i.description, "quantity": float(i.quantity or 0),
                "status": i.status,
                "equipment_id": i.equipment_id,
                "installed_equipment_id": i.installed_equipment_id} for i in rows])


@router.post("/work-packages/{wp_id}/transition")
async def wp_transition(wp_id: str, payload: dict, session: AsyncSession = Depends(get_session),
                        auth: AuthContext = Depends(get_auth)):
    """Execution Readiness перед стартом (ТЗ 10.40-10.41).

    P0-8: единственный легальный путь смены статуса WP (generic PATCH статуса
    → 409 WORKFLOW_TRANSITION_REQUIRED). D-6/Z-1 (W5): право каждого перехода
    задаёт машина WORK_PACKAGE (transition_requirements, fail-closed):
    операционные переходы — execution.update, приёмка результата
    COMPLETED→ACCEPTED — execution.approve (вход ворот закрывающего акта D-1).
    """
    wp = (await session.execute(select(WorkPackage).where(
        WorkPackage.id == wp_id, WorkPackage.organization_id == auth.organization_id))).scalars().first()
    if not wp:
        raise NotFound("Пакет работ не найден")
    from app.domain import workflows

    to_status = payload.get("to_status", "")
    workflows.assert_transition("WORK_PACKAGE", wp.status, to_status)
    requirements = workflows.transition_requirements("WORK_PACKAGE", wp.status, to_status)
    permission = requirements.get("permission")
    if not permission:
        # fail-closed (Z-1): каждый легальный переход обязан нести явное право
        raise Forbidden("Переход пакета работ без явного права запрещён (fail-closed)")
    auth.require(permission)
    if to_status == "IN_PROGRESS":
        # W15-A1 (R-10-041, ТЗ 10.41): Execution Readiness — 5 чеков
        # (equipment / documents / wp approved / prerequisites / permits),
        # каждый чек → bool + текст блокера; READY=false → 422 со списком.
        # Прежняя семантика equipment-чека сохранена внутри гейта
        # (блокер: согласованная потребность есть, поставок нет).
        from app.services.execution_gate_service import GATE_BLOCKED, evaluate_wp_readiness_gate

        gate = await evaluate_wp_readiness_gate(session, wp)
        if gate["status"] == GATE_BLOCKED:
            raise ValidationFailed(
                "READY = false: " + "; ".join(gate["blockers"]) + " (ТЗ 10.41)",
                details={"blockers": gate["blockers"], "checks": gate["checks"]})
        # READY=true — результат фиксируется в readiness пакета (ТЗ 10.41)
        wp.readiness = {**(wp.readiness or {}), "readiness_gate": {
            "ready": gate["ready"], "checks": gate["checks"], "blockers": gate["blockers"]}}
    if to_status == "COMPLETED":
        # P1-6: материальные ворота закрытия — монтаж пакета должен быть верифицирован;
        # обход — только с явным override_reason (фиксируется в readiness + audit)
        from app.services.execution_gate_service import GATE_BLOCKED, evaluate_wp_completion_gate

        gate = await evaluate_wp_completion_gate(session, wp)
        if gate["status"] == GATE_BLOCKED and not (payload.get("override_reason") or "").strip():
            from app.core.errors import BusinessRuleBlocked

            raise BusinessRuleBlocked("; ".join(gate["reasons"]) +
                                      " | Закрытие возможно с явным override_reason (фиксируется в audit)")
        if gate["status"] == GATE_BLOCKED:
            override_reason = (payload.get("override_reason") or "").strip()[:500]
            gate_reasons = gate["reasons"]
            payload = dict(payload or {})
            payload["gate_override"] = {"reason": override_reason, "gate": gate_reasons}
    old = wp.status
    wp.status = to_status
    if to_status == "IN_PROGRESS" and not wp.actual_start:
        from datetime import date

        wp.actual_start = date.today()
    if to_status == "COMPLETED":
        from datetime import date

        wp.actual_end = date.today()
        wp.progress_percent = 100
    new_value = {"status": to_status}
    if isinstance(payload, dict) and payload.get("gate_override"):
        # P1-6: override материальных ворот закрытия — фиксируется в readiness + audit
        new_value["gate_override"] = payload["gate_override"]
        wp.readiness = {**(wp.readiness or {}), "completion_gate_override": payload["gate_override"]}
    await events.emit_event(session, event_type="WORK_PACKAGE_STATUS_CHANGED", entity_type="work_package",
                            entity_id=wp.id,
                            payload={"from": old, "to": to_status, "name": wp.name},
                            organization_id=auth.organization_id)
    await audit_service.audit(session, entity_type="work_package", entity_id=wp.id, action="TRANSITION",
                              old_value={"status": old}, new_value=new_value,
                              organization_id=auth.organization_id)
    await session.commit()
    return ok({"id": wp.id, "status": wp.status})


@router.post("/installed-equipment/{item_id}/verify")
async def verify_installed(item_id: str, payload: dict, session: AsyncSession = Depends(get_session),
                           auth: AuthContext = Depends(get_auth)):
    """Проверка соответствия смонтированного оборудования спецификации (ТЗ 10.42-10.43)."""
    auth.require("execution.update")
    inst = (await session.execute(select(InstalledEquipment).where(
        InstalledEquipment.id == item_id,
        InstalledEquipment.organization_id == auth.organization_id))).scalars().first()
    if not inst:
        raise NotFound("Запись монтажа не найдена")
    approved = payload.get("approved", True)
    if approved:
        inst.status = "VERIFIED"
        inst.verification_status = "VERIFIED"
    else:
        inst.status = "REJECTED"
        inst.verification_status = "CONFLICT"
        # Несоответствие спецификации без approved change → Unauthorized Substitution (ТЗ 10.43)
        from app.services.issue_service import create_issue

        await create_issue(session, organization_id=auth.organization_id,
                           project_id=inst.project_id,
                           title=f"Несоответствие монтажа: {inst.model or inst.serial_number}",
                           issue_type="UNAUTHORIZED_SUBSTITUTION",
                           description="Смонтировано оборудование, не соответствующее спецификации, без утверждённого изменения",
                           severity="HIGH", source_type="USER", entity_type="installed_equipment",
                           entity_id=inst.id)
    await audit_service.audit(session, entity_type="installed_equipment", entity_id=inst.id,
                              action="VERIFY", new_value={"status": inst.status},
                              organization_id=auth.organization_id)
    await session.commit()
    return ok({"id": inst.id, "status": inst.status})


@router.post("/as-built/{document_id}/check")
async def check_as_built(document_id: str, payload: dict, session: AsyncSession = Depends(get_session),
                         auth: AuthContext = Depends(get_auth)):
    """As-Built Control: SPEC vs INSTALLED vs AS-BUILT (ТЗ 40 ч.2, 6.29).

    P0 INTEGRITY HARDENING (дефект 5, 15.10.2026): сверка — единственный путь
    к CHECKED/CONFLICT (машина AS_BUILT; APPROVED здесь не ставится никогда);
    статус проходит assert_transition, checked_by/checked_at пишет ТОЛЬКО сервер,
    повторная сверка заменяет позиции (дедупликация вместо накопления дублей).
    """
    auth.require("execution.update")
    ab = (await session.execute(select(AsBuiltDocument).where(
        AsBuiltDocument.id == document_id,
        AsBuiltDocument.organization_id == auth.organization_id))).scalars().first()
    if not ab:
        raise NotFound("Исполнительная документация не найдена")
    from app.domain import workflows

    if ab.status == "APPROVED":
        raise ValidationFailed(
            "Документ утверждён (APPROVED): утверждённая исполнительная "
            "документация не пересверкивается")
    items = payload.get("items", [])  # [{equipment_id, installed_equipment_id, quantity, description}]
    from app.services.truth_service import build_project_truth

    truth = await build_project_truth(session, ab.project_id)
    spec_map = {l.key: l for l in truth.lines}
    conflicts = []
    prepared_items: list[dict] = []

    async def _find_spec_line(item: dict):
        """Связывание поданной позиции as-built со строкой Truth ТОЛЬКО по
        устойчивым идентификаторам (ACTIVATION §3A: совпадение описания/цены
        НЕ доказывает тождество позиции — связывание по описанию не применяется):
        ключ линии pn:{part_number} (спецификация без equipment_id) или
        eq:{equipment_id} (через equipment_id/installed_equipment_id позиции)."""
        pn = (item.get("part_number") or "").strip().lower()
        if pn and spec_map.get(f"pn:{pn}") is not None:
            return spec_map[f"pn:{pn}"]
        eq_id = item.get("equipment_id")
        if eq_id and spec_map.get(f"eq:{eq_id}") is not None:
            return spec_map[f"eq:{eq_id}"]
        return None

    for item in items:
        line = await _find_spec_line(item)
        key = (item.get("part_number") or item.get("description") or "unknown")
        if line is None:
            conflicts.append({"type": "EXTRA", "item": key, "message": "Позиции нет в спецификации"})
            status_cls = "EXTRA"
        else:
            ab_qty = float(item.get("quantity") or 0)
            if abs(ab_qty - float(line.installed or 0)) > 1e-9:
                # ТЗ 6.29: количество as-built ≠ смонтированному — классификация CHANGED
                conflicts.append({"type": "CHANGED", "item": key,
                                  "message": f"As-Built: {ab_qty:g}, смонтировано: {float(line.installed or 0):g}"})
                status_cls = "CHANGED"
            else:
                status_cls = "MATCHED"
        prepared_items.append({
            "equipment_id": item.get("equipment_id"),
            "installed_equipment_id": item.get("installed_equipment_id"),
            "description": item.get("description", ""),
            "quantity": float(item.get("quantity") or 0),
            "status": status_cls,
        })
    # ТЗ 6.29: MISSING — позиции, согласованные спецификацией (agreed>0), но не
    # отражённые в as-built документе. Связывание поданных позиций с линиями —
    # те же устойчивые идентификаторы (part_number/equipment_id), описание не
    # является доказательством тождества.
    for line in truth.lines:
        if float(line.agreed or 0) <= 0:
            continue
        line_covered = False
        for item in items:
            pn = (item.get("part_number") or "").strip().lower()
            if line.key == f"pn:{pn}":
                line_covered = True
                break
            if line.equipment_id and item.get("equipment_id") == line.equipment_id:
                line_covered = True
                break
        if not line_covered:
            conflicts.append({"type": "MISSING", "item": line.key,
                              "message": f"Позиция «{line.name}» (согласовано {float(line.agreed or 0):g}) "
                                         "не отражена в исполнительной документации"})
            prepared_items.append({
                "equipment_id": line.equipment_id,
                "installed_equipment_id": None,
                "description": line.name,
                "quantity": 0,
                "status": "MISSING",
            })
    # Машина AS_BUILT: сверка легальна из RECEIVED/CHECKED/CONFLICT в
    # CHECKED/CONFLICT (пересверка разрешена, утверждение — нет);
    # расхождение любого класса (EXTRA/CHANGED/MISSING) → CONFLICT документа
    target = "CONFLICT" if conflicts else "CHECKED"
    if ab.status != target:
        workflows.assert_transition("AS_BUILT", ab.status, target)
    # Дедупликация: повторная сверка заменяет снимок позиций, а не копит дубли
    from sqlalchemy import delete as _delete

    await session.execute(_delete(AsBuiltItem).where(
        AsBuiltItem.as_built_document_id == ab.id))
    for p in prepared_items:
        session.add(AsBuiltItem(
            as_built_document_id=ab.id, equipment_id=p["equipment_id"],
            installed_equipment_id=p["installed_equipment_id"],
            description=p["description"], quantity=p["quantity"],
            status=p["status"]))
    old_status = ab.status
    ab.status = target
    ab.conflict_summary = {
        "conflicts": conflicts,
        "summary": {s: sum(1 for p in prepared_items if p["status"] == s)
                    for s in ("MATCHED", "CHANGED", "MISSING", "EXTRA")},
    }
    # W1-6: атрибуция сверки — только реальный пользователь (FK users);
    # API-актор не подставляется в checked_by (иначе FK-отказ 500 — тот же
    # класс, что S2/K5; канон actor_db_id из core/context.py)
    ab.checked_by = auth.actor_db_id
    ab.checked_at = utcnow()
    await audit_service.audit(session, entity_type="as_built", entity_id=ab.id, action="CHECK",
                              new_value={"conflicts": len(conflicts)}, organization_id=auth.organization_id)
    if old_status != target:
        await events.emit_event(session, event_type="AS_BUILT_STATUS_CHANGED", entity_type="as_built",
                                entity_id=ab.id, payload={"from": old_status, "to": target, "via": "check"},
                                organization_id=auth.organization_id)
    await session.commit()
    return ok({"id": ab.id, "status": ab.status, "conflicts": conflicts})


@router.post("/as-built/{document_id}/transition")
async def as_built_transition(document_id: str, payload: dict, session: AsyncSession = Depends(get_session),
                              auth: AuthContext = Depends(get_auth)):
    """Управляемое утверждение исполнительной документации (ТЗ 10.44 APPROVAL).

    P0 INTEGRITY HARDENING (дефект 5, 15.10.2026): единственный путь к APPROVED —
    легальный переход CHECKED→APPROVED по машине AS_BUILT; D-6/Z-1 (W5):
    право перехода задаёт машина (утверждение CHECKED→APPROVED —
    execution.approve, сверка/пересверка — execution.update); generic PATCH
    статуса → 409 WORKFLOW_TRANSITION_REQUIRED (ENDPOINT_ONLY). Сверка/конфликт —
    POST /as-built/{id}/check.
    """
    ab = (await session.execute(select(AsBuiltDocument).where(
        AsBuiltDocument.id == document_id,
        AsBuiltDocument.organization_id == auth.organization_id))).scalars().first()
    if not ab:
        raise NotFound("Исполнительная документация не найдена")
    from app.domain import workflows

    to_status = str(payload.get("to_status") or "")
    workflows.assert_transition("AS_BUILT", ab.status, to_status)
    requirements = workflows.transition_requirements("AS_BUILT", ab.status, to_status)
    permission = requirements.get("permission")
    if not permission:
        # fail-closed (Z-1): каждый легальный переход обязан нести явное право
        raise Forbidden("Переход исполнительной документации без явного права запрещён (fail-closed)")
    auth.require(permission)
    # W1-6/GAP-047 (DEF-025): утверждение — только пользователем (не API-ключом):
    # approved_by — FK на users, «запись имени в текст» не считается авторизованным
    # утверждением (ТЗ 10.44). APPROVED получает атрибуцию СЕРВЕРОМ при переходе.
    if to_status == "APPROVED" and auth.actor_type != "USER":
        raise Forbidden(
            "Утверждение исполнительной документации выполняется пользователем "
            "(API-ключи утверждение не выполняют, REQ-065/Т029 аудируемая атрибуция)")
    old_status = ab.status
    ab.status = to_status
    if to_status == "APPROVED":
        ab.approved_by = auth.user_id  # сервер, не клиентский payload
        ab.approved_at = utcnow()
    note = str(payload.get("note") or payload.get("reason") or "").strip()[:500]
    new_value: dict = {"status": to_status}
    if note:
        new_value["note"] = note
    await events.emit_event(session, event_type="AS_BUILT_STATUS_CHANGED", entity_type="as_built",
                            entity_id=ab.id, payload={"from": old_status, "to": to_status,
                                                       "via": "transition"},
                            organization_id=auth.organization_id)
    await audit_service.audit(session, entity_type="as_built", entity_id=ab.id, action="TRANSITION",
                              old_value={"status": old_status}, new_value=new_value,
                              organization_id=auth.organization_id)
    await session.commit()
    return ok({"id": ab.id, "status": ab.status})


@router.post("/acts/{act_id}/transition")
async def act_transition(act_id: str, payload: dict, session: AsyncSession = Depends(get_session),
                         auth: AuthContext = Depends(get_auth)):
    """Управляемое утверждение закрывающего документа (ТЗ W7, roadmap §15).

    Единственный легальный путь смены статуса акта (generic PATCH статуса →
    409 WORKFLOW_TRANSITION_REQUIRED, ENDPOINT_ONLY):
      DRAFT→SUBMITTED (подача) → APPROVED (утверждение) / REJECTED;
      APPROVED→REJECTED — аннулирование (производная Revenue снимается —
      существующая семантика P1.5); REJECTED→DRAFT — доработка.

    D-6/Z-1 (W5): раздельные права подачи/утверждения — право каждого перехода
    задаёт машина ACT (transition_requirements, fail-closed):
      DRAFT→SUBMITTED — execution.submit (подача);
      SUBMITTED→APPROVED / SUBMITTED→REJECTED / APPROVED→REJECTED —
        execution.approve (решения утверждающей стороны);
      REJECTED→DRAFT — execution.update (доработка содержания).
    submit и approve независимы; OWNER/ADMIN владеют каталогом, остальные роли —
    default-deny (docs/decisions/W5_OWNER_DECISIONS_2026-10-25.md).

    D-1 (W5): переход SUBMITTED→APPROVED проходит ворота закрывающего акта —
    ОДНОВРЕМЕННО as-built проекта проверен (все as-built документы в
    CHECKED/APPROVED, хотя бы один есть) и пакет работ акта принят
    (WORK_PACKAGE ACCEPTED). Ворота строгие (override утверждённой
    формулировкой D-1 не предусмотрен) и оцениваются в момент перехода ДО
    любых изменений: отказ 409 BUSINESS_RULE_BLOCKED не меняет ни акт, ни
    производную Revenue. После APPROVED сумма замораживается НЕОБРАТИМО
    (generic PATCH суммы → 409 ACT_AMOUNT_FROZEN, маркер approved_by
    сохраняется при последующих переходах); коррекция суммы — ОТДЕЛЬНАЯ
    ЗАПИСЬ-ВЕРСИЯ через POST /acts/{id}/correct (новая версия N+1,
    связанная с исходной, повторное согласование по машине ACT).

    Сервер пишет approved_by на утверждении; SUBMITTED→APPROVED требует
    amount > 0 (защита канона признанной выручки). Синхронизация Revenue —
    тот же finance_service.sync_act_revenue, что и у generic-пути.

    D-1 версионирование (корректирующий коммит W5, 25.10.2026):
    1) исходная версия, замещённая коррекцией (superseded_by_act_id),
       терминальна — любые её переходы → 409 ACT_SUPERSEDED (изменения
       только в новой версии; исходная утверждённая запись сохраняется);
    2) approved_by — ИСТОРИЧЕСКИЙ факт последнего утверждения: на
       аннулировании/доработке НЕ очищается (иначе смена статуса стирала
       бы и доказательство утверждения, и необратимую заморозку суммы).
       Для никогда не утверждавшихся актов approved_by остаётся None —
       каноническая доработка DRAFT↔SUBMITTED/REJECTED не ограничена.
    """
    from app.models.execution import Act

    act = (await session.execute(select(Act).where(
        Act.id == act_id, Act.organization_id == auth.organization_id))).scalars().first()
    if not act:
        raise NotFound("Акт не найден")
    if act.superseded_by_act_id:
        # D-1: исходная версия замещена коррекцией — терминальна (доказательство
        # сохраняется; изменения только в замещающей версии)
        raise ConflictError(
            "Акт замещён новой версией (D-1): исходная утверждённая запись сохраняется "
            "неизменной как финансовое доказательство; изменения — только в замещающей "
            "версии (POST /acts/{id}/correct создаёт следующую версию)",
            code="ACT_SUPERSEDED",
            details={"act_id": act.id, "superseded_by_act_id": act.superseded_by_act_id,
                     "version_number": act.version_number})
    from app.domain import workflows

    to_status = payload.get("to_status", "")
    workflows.assert_transition("ACT", act.status, to_status)
    requirements = workflows.transition_requirements("ACT", act.status, to_status)
    permission = requirements.get("permission")
    if not permission:
        # fail-closed (Z-1): каждый легальный переход ACT обязан нести явное право
        raise Forbidden("Переход акта без явного права запрещён (fail-closed)")
    auth.require(permission)
    if to_status == "APPROVED":
        project = (await session.execute(select(Project).where(
            Project.id == act.project_id))).scalars().first()
        if not project or project.organization_id != auth.organization_id:
            raise NotFound("Проект акта недоступен")
        # D-1: ворота закрывающего акта — ДО любых изменений состояния/финансов
        from app.services.execution_gate_service import GATE_BLOCKED, evaluate_act_approval_gate

        gate = await evaluate_act_approval_gate(session, act)
        if gate["status"] == GATE_BLOCKED:
            from app.core.errors import BusinessRuleBlocked

            raise BusinessRuleBlocked("; ".join(gate["reasons"]),
                                      details={"gate": "ACT_APPROVAL_D1",
                                               "conditions": gate["conditions"]})
        # F-6 (MASTER SPEC PROMPT 2): акт на оборудование (EQUIPMENT/INSTALLATION)
        # дополнительно сверяется с реестром установки пакета работ
        if (act.type or "WORKS") in ("EQUIPMENT", "INSTALLATION"):
            from app.services.execution_gate_service import evaluate_equipment_act_gate

            equip_gate = await evaluate_equipment_act_gate(session, act)
            if equip_gate["status"] == GATE_BLOCKED:
                from app.core.errors import BusinessRuleBlocked

                raise BusinessRuleBlocked("; ".join(equip_gate["reasons"]),
                                          details={"gate": "ACT_EQUIPMENT_REGISTRY",
                                                   "conditions": equip_gate["conditions"]})
        amount = float(act.amount) if act.amount is not None else None
        if amount is None or amount <= 0:
            raise ValidationFailed(
                "Утверждение акта без положительной суммы невозможно: APPROVED-акт "
                "формирует признанную выручку (Revenue ACTUAL, source_type=ACT). "
                "Корректировки сумм — через CORRECTION-записи (D-3/D-7).")
    old = act.status
    act.status = to_status
    if to_status == "APPROVED":
        act.approved_by = auth.user_id
    # else (REJECTED/DRAFT): approved_by сохраняется как ИСТОРИЧЕСКИЙ факт
    # последнего утверждения (D-1: исходная утверждённая запись и маркер
    # необратимой заморозки суммы сохраняются; никогда не утверждавшиеся
    # акты имеют approved_by = None — их доработка не ограничена).
    from app.services import finance_service

    await finance_service.sync_act_revenue(session, act)
    note = str(payload.get("note") or payload.get("reason") or "").strip()[:500]
    new_value: dict = {"status": to_status}
    if note:
        new_value["note"] = note
    await events.emit_event(session, event_type="ACT_STATUS_CHANGED", entity_type="act",
                            entity_id=act.id, payload={"from": old, "to": to_status,
                                                       "number": act.number},
                            organization_id=auth.organization_id)
    await audit_service.audit(session, entity_type="act", entity_id=act.id, action="TRANSITION",
                              old_value={"status": old}, new_value=new_value,
                              organization_id=auth.organization_id)
    await session.commit()
    return ok({"id": act.id, "status": act.status, "approved_by": act.approved_by})


@router.post("/acts/{act_id}/correct")
async def act_correct(act_id: str, payload: dict, session: AsyncSession = Depends(get_session),
                      auth: AuthContext = Depends(get_auth)):
    """Коррекция утверждённого акта НОВОЙ ВЕРСИЕЙ (D-1, единственный легальный
    путь изменения утверждённой суммы).

    Требует execution.approve (аннулирующая часть коррекции — решение
    утверждающей стороны; машина ACT: APPROVED→REJECTED = execution.approve).
    Причина коррекции ОБЯЗАТЕЛЬНА (payload.reason) — сохраняется на новой
    версии (correction_reason) и в аудите; автор коррекции — аудиторский
    след (actor) + утверждающий повторного согласования (approved_by новой
    версии пишет сервер).

    Атомарно, в одной транзакции:
      1) ИСХОДНАЯ утверждённая запись аннулируется (APPROVED→REJECTED по
         машине ACT), НО сохраняется неизменной как финансовое
         доказательство: сумма, номер, дата и approved_by (исторический
         факт утверждения) не перезаписываются; производная Revenue
         исходной версии снимается (sync_act_revenue, существующая
         семантика P1.5); superseded_by_act_id → новая версия.
      2) Создаётся НОВАЯ запись-версия (version_number = N+1):
         номер «{исходный}-V{N+1}» (уникальность uq_act_number не нарушает,
         исходный номер не меняется), статус DRAFT, сумма-перенос от
         исходной (меняется штатным PATCH до повторной подачи), те же
         проект/пакет работ/тип/дата/документ, supersedes_act_id → исходная,
         correction_reason = причина.
      3) Аудит: TRANSITION исходной (аннулирование, note = причина) +
         CORRECT новой версии; события ACT_STATUS_CHANGED + ACT_CORRECTED.

    Новая версия НЕ становится APPROVED автоматически: повторное
    согласование — штатная машина ACT (DRAFT→SUBMITTED под execution.submit,
    SUBMITTED→APPROVED под execution.approve с воротами D-1: as-built
    CHECKED + пакет работ ACCEPTED). До повторного утверждения признанной
    выручки НЕТ (ни у исходной аннулированной, ни у новой версии) — двойного
    счёта нет. Замещённая исходная запись терминальна (переходы/удаление —
    409 ACT_SUPERSEDED); следующая коррекция — POST /acts/{correct_id}/correct
    от актуальной версии (цепочка N+2…).
    """
    from app.models.execution import Act

    act = (await session.execute(select(Act).where(
        Act.id == act_id, Act.organization_id == auth.organization_id))).scalars().first()
    if not act:
        raise NotFound("Акт не найден")
    auth.require("execution.approve")
    if act.superseded_by_act_id:
        raise ConflictError(
            "Акт уже замещён новой версией (D-1): коррекция выполняется от актуальной "
            "версии цепочки (POST /acts/{id}/correct для версии без преемника)",
            code="ACT_SUPERSEDED",
            details={"act_id": act.id, "superseded_by_act_id": act.superseded_by_act_id,
                     "version_number": act.version_number})
    if act.status != "APPROVED":
        raise ConflictError(
            "Версионная коррекция применима только к УТВЕРЖДЁННОМУ акту (D-1): "
            "DRAFT/SUBMITTED/REJECTED правятся штатно (PATCH содержания до подачи, "
            "доработка REJECTED→DRAFT); заморожена только сумма, прошедшая утверждение",
            code="ACT_CORRECTION_NOT_APPLICABLE",
            details={"act_id": act.id, "status": act.status,
                     "version_number": act.version_number})
    reason = str(payload.get("reason") or "").strip()
    if not reason:
        raise ValidationFailed(
            "Причина коррекции обязательна (D-1): новая версия акта создаётся только "
            "с явной причиной (payload.reason) — сохраняется на версии (correction_reason) "
            "и в аудите; без причины коррекция не выполняется")
    from app.domain import workflows

    # аннулирующая часть — по машине ACT (APPROVED→REJECTED)
    workflows.assert_transition("ACT", act.status, "REJECTED")
    next_version = int(act.version_number or 1) + 1
    new_number = f"{act.number}-V{next_version}"
    new_act = Act(
        organization_id=auth.organization_id,
        project_id=act.project_id,
        work_package_id=act.work_package_id,
        number=new_number,
        type=act.type,
        status="DRAFT",
        act_date=act.act_date,
        amount=act.amount,  # сумма-перенос; правится PATCH до повторной подачи
        document_id=act.document_id,
        version_number=next_version,
        supersedes_act_id=act.id,
        correction_reason=reason[:2000],
    )
    session.add(new_act)
    await session.flush()  # id новой версии до связывания исходной
    old_status = act.status
    act.status = "REJECTED"
    act.superseded_by_act_id = new_act.id
    # approved_by исходной СОХРАНЯЕТСЯ (исторический факт утверждения — D-1)
    from app.services import finance_service

    await finance_service.sync_act_revenue(session, act)  # Revenue исходной снята
    await events.emit_event(session, event_type="ACT_STATUS_CHANGED", entity_type="act",
                            entity_id=act.id, payload={"from": old_status, "to": "REJECTED",
                                                       "number": act.number,
                                                       "corrected_by": new_act.number},
                            organization_id=auth.organization_id)
    await events.emit_event(session, event_type="ACT_CORRECTED", entity_type="act",
                            entity_id=new_act.id,
                            payload={"original_id": act.id, "original_number": act.number,
                                     "original_amount": float(act.amount or 0),
                                     "version_number": next_version, "reason": reason[:500]},
                            organization_id=auth.organization_id)
    await audit_service.audit(session, entity_type="act", entity_id=act.id, action="TRANSITION",
                              old_value={"status": old_status},
                              new_value={"status": "REJECTED", "note": reason[:500],
                                         "corrected_by_version": new_act.number},
                              organization_id=auth.organization_id)
    await audit_service.audit(session, entity_type="act", entity_id=new_act.id, action="CORRECT",
                              old_value=None,
                              new_value={"version_number": next_version,
                                         "supersedes_act_id": act.id,
                                         "original_number": act.number,
                                         "original_amount": float(act.amount or 0),
                                         "reason": reason[:500]},
                              organization_id=auth.organization_id)
    await session.commit()
    return ok({
        "original": {"id": act.id, "number": act.number, "status": act.status,
                     "amount": float(act.amount or 0), "approved_by": act.approved_by,
                     "version_number": act.version_number,
                     "superseded_by_act_id": act.superseded_by_act_id},
        "new_version": {"id": new_act.id, "number": new_act.number, "status": new_act.status,
                        "amount": float(new_act.amount or 0), "approved_by": None,
                        "version_number": new_act.version_number,
                        "supersedes_act_id": new_act.supersedes_act_id,
                        "correction_reason": new_act.correction_reason},
    })
