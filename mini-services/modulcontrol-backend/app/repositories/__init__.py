"""Repository Layer (ТЗ 5.68, 9.116; R-05-068 + R-09-108) — W15-G.

Репозиторий — ЕДИНСТВЕННОЕ место доступа к данным модели:
    database access / queries / transaction boundaries
Он НЕ принимает решений (можно ли согласовать quote, какой статус допустим и т.п.) —
это задача service/domain layer и API-эндпоинта (ТЗ 5.68: «Repository отвечает за
database access, queries, transactions... Он не должен принимать решения»).

Экспорт:
    BaseRepository      — базовый репозиторий (org-scope принудителен)
    InvoiceRepository   — reference-реализация для app/models/invoicing.py Invoice
    SavedViewRepository — reference-реализация для app/models/collaboration.py SavedView
"""
from app.repositories.base import BaseRepository
from app.repositories.invoices import InvoiceRepository
from app.repositories.saved_views import SavedViewRepository

__all__ = ["BaseRepository", "InvoiceRepository", "SavedViewRepository"]
