"""Спецификации: версии, позиции, сравнение (ТЗ 26 ч.2, 5.24)."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import audit
from app.core.db import utcnow
from app.models.projects import Specification, SpecificationDiff, SpecificationItem, SpecificationVersion


def _key(item: SpecificationItem) -> tuple[str, str]:
    """Ключ сопоставления позиций: part_number или имя."""
    return (item.part_number or "").lower() or item.name.lower()


async def create_version_with_items(
    session: AsyncSession, *, organization_id: str, specification: Specification,
    items: list[dict], created_by: str | None, change_note: str | None = None,
    status: str = "DRAFT",
) -> SpecificationVersion:
    """Новая версия спецификации — прежние версии не переписываются (ТЗ 9.40-9.41)."""
    last = (await session.execute(
        select(SpecificationVersion).where(SpecificationVersion.specification_id == specification.id)
        .order_by(SpecificationVersion.version_number.desc()).limit(1))).scalars().first()
    version = SpecificationVersion(
        specification_id=specification.id,
        version_number=(last.version_number + 1) if last else 1,
        status=status, created_by=created_by, change_note=change_note,
    )
    session.add(version)
    await session.flush()
    for i, item in enumerate(items, start=1):
        session.add(SpecificationItem(
            organization_id=organization_id, specification_version_id=version.id,
            line_number=item.get("line_number", i), equipment_id=item.get("equipment_id"),
            name=item["name"], manufacturer=item.get("manufacturer"), model=item.get("model"),
            part_number=item.get("part_number"), quantity=item.get("quantity", 1),
            unit=item.get("unit", "шт"), unit_price=item.get("unit_price"),
            technical_attributes=item.get("technical_attributes") or {},
            required=item.get("required", True), status="ACTIVE",
            source_requirement_id=item.get("source_requirement_id"),
        ))
    specification.current_version_id = version.id
    return version


async def compare_versions(session: AsyncSession, organization_id: str, old_version_id: str, new_version_id: str) -> list[dict]:
    """v3 → v4: +3 позиции, −1 позиция, 2 изменили количество (ТЗ 26 ч.2, 9.44)."""
    old_items = (await session.execute(select(SpecificationItem).where(SpecificationItem.specification_version_id == old_version_id))).scalars().all()
    new_items = (await session.execute(select(SpecificationItem).where(SpecificationItem.specification_version_id == new_version_id))).scalars().all()
    old_map = {_key(i): i for i in old_items}
    new_map = {_key(i): i for i in new_items}

    diff: list[dict] = []
    for key, new_item in new_map.items():
        old_item = old_map.get(key)
        if old_item is None:
            diff.append({"change_type": "ADDED", "name": new_item.name, "new_value": {"quantity": float(new_item.quantity)},
                         "financial_impact": float(new_item.quantity or 0) * float(new_item.unit_price or 0)})
        elif float(old_item.quantity) != float(new_item.quantity):
            delta = float(new_item.quantity) - float(old_item.quantity)
            diff.append({"change_type": "QUANTITY_CHANGED", "name": new_item.name,
                         "old_value": {"quantity": float(old_item.quantity)}, "new_value": {"quantity": float(new_item.quantity)},
                         "financial_impact": delta * float(new_item.unit_price or 0)})
        elif (old_item.part_number or "") != (new_item.part_number or ""):
            diff.append({"change_type": "TECHNICAL_PARAMETER_CHANGED", "name": new_item.name,
                         "old_value": {"part_number": old_item.part_number}, "new_value": {"part_number": new_item.part_number}})
        else:
            diff.append({"change_type": "UNCHANGED", "name": new_item.name})
    for key, old_item in old_map.items():
        if key not in new_map:
            diff.append({"change_type": "REMOVED", "name": old_item.name,
                         "old_value": {"quantity": float(old_item.quantity)},
                         "financial_impact": -float(old_item.quantity or 0) * float(old_item.unit_price or 0)})

    session.add_all([
        SpecificationDiff(old_version_id=old_version_id, new_version_id=new_version_id,
                          change_type=d["change_type"], field_name="quantity" if d["change_type"] == "QUANTITY_CHANGED" else None,
                          old_value=d.get("old_value"), new_value=d.get("new_value"),
                          financial_impact=d.get("financial_impact"))
        for d in diff if d["change_type"] != "UNCHANGED"
    ])
    await audit.audit(session, entity_type="specification_version", entity_id=new_version_id, action="COMPARE",
                      new_value={"old": old_version_id, "changes": len([d for d in diff if d["change_type"] != "UNCHANGED"])},
                      organization_id=organization_id)
    return diff
