"""InvoiceRepository — reference-реализация Repository Layer для Invoice
(R-05-068 + R-09-108, W15-G; ТЗ 5.68: только доступ к данным и запросы).

Бизнес-решения ОСТАЮТСЯ в API/service: машина статусов DRAFT→ISSUED→PAID|VOID,
валидации period/number, коды ошибок (INVOICE_NUMBER_EXISTS и пр.) —
репозиторий предоставляет только org-scoped доступ и запросы-предикаты.
"""
from __future__ import annotations

from sqlalchemy import func, select

from app.models.invoicing import Invoice
from app.repositories.base import BaseRepository


class InvoiceRepository(BaseRepository[Invoice]):
    """Org-scoped доступ к счетам организации (app/models/invoicing.py)."""

    model = Invoice

    async def get_by_number(self, number: str, *, exclude_id: str | None = None) -> Invoice | None:
        """Счёт организации с данным номером (для проверки уникальности в org)."""
        query = self._org_scoped().where(Invoice.number == number)
        if exclude_id:
            query = query.where(Invoice.id != exclude_id)
        return (await self.session.execute(query.limit(1))).scalars().first()

    async def number_taken(self, number: str, *, exclude_id: str | None = None) -> bool:
        """True — номер уже занят в организации (дубликат)."""
        query = select(Invoice.id).where(
            Invoice.organization_id == self.organization_id, Invoice.number == number)
        if exclude_id:
            query = query.where(Invoice.id != exclude_id)
        return (await self.session.execute(query.limit(1))).scalars().first() is not None

    async def list_page(self, *, status: str | None = None, client_id: str | None = None,
                        page: int = 1, page_size: int = 50) -> tuple[list[Invoice], int]:
        """Страница счетов (order_by created_at desc, number) + общее количество
        с ТЕМИ ЖЕ фильтрами (пагинация API-слоя, поведение прежнего запроса)."""
        query = self._org_scoped()
        count_query = select(func.count()).select_from(Invoice).where(
            Invoice.organization_id == self.organization_id)
        if status:
            query = query.where(Invoice.status == status)
            count_query = count_query.where(Invoice.status == status)
        if client_id:
            query = query.where(Invoice.client_id == client_id)
            count_query = count_query.where(Invoice.client_id == client_id)
        total = int((await self.session.execute(count_query)).scalar() or 0)
        rows = (await self.session.execute(
            query.order_by(Invoice.created_at.desc(), Invoice.number)
            .offset((page - 1) * page_size).limit(page_size))).scalars().all()
        return list(rows), total
