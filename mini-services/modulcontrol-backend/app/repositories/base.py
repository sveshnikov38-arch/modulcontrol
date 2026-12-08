"""BaseRepository — базовый слой Repository Layer (ТЗ 5.68, 9.116; R-05-068 + R-09-108).

ГРАНИЦА ТРАНЗАКЦИЙ (обязательство слоя, проверяется тестом w15_block_process.py):
    Репозиторий выполняет ТОЛЬКО flush() — данные видны в текущей транзакции
    и IntegrityError/конфликты уникальности всплывают к вызывающему.
    COMMIT/ROLLBACK делает ВЕРХНИЙ уровень (сервис/эндпоинт): репозиторий никогда
    не завершает и не откатывает транзакцию сам. Обоснование: граница транзакции
    определяется бизнес-операцией (запись + аудит + событие атомарно), репозиторий
    о бизнес-операции ничего не знает.

ORG-SCOPE (обязательство слоя, проверяется тестом w15_block_process.py):
    organization_id — обязательный аргумент конструктора; пустое/None → ValueError
    на этапе конструирования (fail-closed). Все чтения неявно фильтруются по
    organization_id, все записи создаются ТОЛЬКО с organization_id владельца:
    обращение к чужому id через репозиторий возвращает None/пустой список —
    существование чужих объектов не раскрывается (ТЗ 13.50).

ЧТО РЕШАЕТ репозиторий: как читать/писать (queries).
ЧТО НЕ РЕШАЕТ: валидации домена, права, допустимость переходов, коды ошибок API —
    это service/domain layer (ТЗ 5.68-5.69; R-09-108: «AI и API используют service layer»).
"""
from __future__ import annotations

from typing import Any, ClassVar, Generic, TypeVar

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

ModelT = TypeVar("ModelT")


class BaseRepository(Generic[ModelT]):
    """Базовый org-scoped репозиторий.

    Аргументы:
        session:         AsyncSession текущей транзакции (владелец границы — вызывающий);
        organization_id: идентификатор организации контекста (НЕ параметр запроса —
                         именно контекст из AuthContext; подстановка чужой организации
                         = нарушение изоляции и не входит в контракт метода).

    Классовые поля:
        model:     SQLAlchemy-модель, обязательно с колонкой organization_id;
        org_field: имя колонки org-фильтра (переопределяется редко).
    """

    model: ClassVar[type]
    org_field: ClassVar[str] = "organization_id"

    def __init__(self, session: AsyncSession, organization_id: str) -> None:
        if not organization_id:
            raise ValueError(
                "BaseRepository требует organization_id — org-scope принудителен "
                "(ТЗ 5.68/R-09-108); отказ создавать unscoped-репозиторий")
        model = getattr(type(self), "model", None)
        if model is None:
            raise ValueError(f"Репозиторий {type(self).__name__} обязан определить class model")
        if getattr(model, self.org_field, None) is None:
            # модель без org-колонки не может участвовать в org-scope контракте
            raise ValueError(f"Модель {getattr(model, '__name__', model)} "
                             f"не содержит колонку {self.org_field}")
        self.session = session
        self.organization_id = organization_id

    # ------------------------------------------------------------- queries

    def _org_scoped(self):
        """SELECT от модели с ОБЯЗАТЕЛЬНЫМ org-фильтром (единственный путь к таблице)."""
        return select(self.model).where(getattr(self.model, self.org_field) == self.organization_id)

    async def get(self, entity_id: str) -> ModelT | None:
        """Строка СВОЕЙ организации по pk; чужой/несуществующий id → None (не 404 —
        решение об ошибке принимает API)."""
        return (await self.session.execute(
            self._org_scoped().where(self.model.id == entity_id))).scalars().first()

    async def list(self, *, filters: dict[str, Any] | None = None,
                   order_by: list | None = None,
                   offset: int | None = None, limit: int | None = None) -> list[ModelT]:
        """Org-scoped список с простыми равенствами-фильтрами, сортировкой и пагинацией."""
        query = self._org_scoped()
        for field, value in (filters or {}).items():
            if value is not None:
                query = query.where(getattr(self.model, field) == value)
        if order_by:
            query = query.order_by(*order_by)
        if offset:
            query = query.offset(offset)
        if limit:
            query = query.limit(limit)
        return list((await self.session.execute(query)).scalars().all())

    async def count(self, *, filters: dict[str, Any] | None = None) -> int:
        """Org-scoped количество (для пагинации API-слоя)."""
        query = select(func.count()).select_from(self.model).where(
            getattr(self.model, self.org_field) == self.organization_id)
        for field, value in (filters or {}).items():
            if value is not None:
                query = query.where(getattr(self.model, field) == value)
        return int((await self.session.execute(query)).scalar() or 0)

    async def exists(self, *, filters: dict[str, Any]) -> bool:
        """Org-scoped проверка существования (дубликаты, уникальность в организации)."""
        query = select(self.model.id).where(
            getattr(self.model, self.org_field) == self.organization_id)
        for field, value in filters.items():
            query = query.where(getattr(self.model, field) == value)
        return (await self.session.execute(query.limit(1))).scalars().first() is not None

    # ------------------------------------------------------------- writes

    def add(self, entity: ModelT) -> ModelT:
        """Добавить готовый экземпляр модели (+flush). organization_id выставляет
        ВЫЗЫВАЮЩИЙ (из AuthContext) — репозиторий не подменяет владение."""
        setattr(entity, self.org_field, getattr(entity, self.org_field, None)
                or self.organization_id)
        self.session.add(entity)
        return entity

    async def create(self, **fields) -> ModelT:
        """Создать экземпляр модели из полей (+flush). Возвращает строку с pk."""
        fields.setdefault(self.org_field, self.organization_id)
        entity = self.model(**fields)
        self.session.add(entity)
        await self.session.flush()
        return entity

    async def update(self, entity: ModelT, **fields) -> ModelT:
        """Присвоить поля существующей строке (+flush). Строка обязана быть получена
        ЧЕРЕЗ ЭТОТ репозиторий (иначе org-гарантия не действует)."""
        if getattr(entity, self.org_field, None) != self.organization_id:
            raise ValueError("update: строка чужой организации — используйте get()/list() репозитория")
        for key, value in fields.items():
            setattr(entity, key, value)
        await self.session.flush()
        return entity

    async def delete(self, entity: ModelT) -> None:
        """Удалить строку (+flush). Строка обязана быть получена через этот репозиторий."""
        if getattr(entity, self.org_field, None) != self.organization_id:
            raise ValueError("delete: строка чужой организации — используйте get()/list() репозитория")
        await self.session.delete(entity)
        await self.session.flush()
