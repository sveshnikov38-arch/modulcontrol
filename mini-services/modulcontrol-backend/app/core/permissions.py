"""RBAC: роли, granular-правила `<resource>.<action>`, матрица роль→права (ТЗ 21 ч.1, 4.6, 13.13-13.15)."""
from __future__ import annotations

ALL_PERMISSIONS: list[tuple[str, str]] = [
    # (код, описание)
    ("project.read", "Просмотр проектов"),
    ("project.create", "Создание проектов"),
    ("project.update", "Изменение проектов"),
    ("project.delete", "Удаление проектов"),
    ("lead.read", "Просмотр лидов"),
    ("lead.create", "Создание лидов"),
    ("lead.update", "Изменение лидов"),
    ("lead.delete", "Удаление лидов"),
    ("rfq.read", "Просмотр RFQ"),
    ("rfq.create", "Создание RFQ"),
    ("rfq.update", "Изменение RFQ"),
    ("rfq.delete", "Удаление RFQ"),
    ("rfq.analyze", "Запуск AI-анализа RFQ"),
    ("requirement.read", "Просмотр требований"),
    ("requirement.update", "Изменение требований"),
    ("quote.read", "Просмотр КП"),
    ("quote.create", "Создание КП"),
    ("quote.update", "Изменение КП"),
    ("quote.delete", "Удаление КП"),
    ("quote.approve", "Утверждение КП"),
    ("margin.override", "Override Margin Guard: утверждение КП ниже порога (с причиной и аудитом)"),
    ("closure.override", "Override ворот закрытия: завершение проекта с блокерами (причина по каждому блокеру, аудит)"),
    ("contract.read", "Просмотр договоров"),
    ("contract.create", "Создание договоров"),
    ("contract.update", "Изменение договоров"),
    ("contract.delete", "Удаление договоров"),
    ("specification.read", "Просмотр спецификаций"),
    ("specification.create", "Создание спецификаций"),
    ("specification.update", "Изменение спецификаций"),
    ("specification.delete", "Удаление спецификаций"),
    ("change.read", "Просмотр изменений"),
    ("change.create", "Создание change request"),
    ("change.update", "Изменение change request"),
    ("change.delete", "Удаление change request"),
    ("change.approve", "Утверждение изменений"),
    ("procurement.read", "Просмотр закупок"),
    ("procurement.create", "Создание закупок"),
    ("procurement.update", "Изменение закупок"),
    ("procurement.delete", "Удаление закупок"),
    ("procurement.approve", "Утверждение закупок"),
    # GAP-016: отдельное право на мутирующий пересчёт потребности (demand recalc).
    # Раньше пересчёт выполнялся под procurement.read (read-only мог менять данные).
    ("procurement.recalc", "Пересчёт потребности проекта (demand recalc)"),
    ("supply.read", "Просмотр поставок"),
    ("supply.create", "Создание поставок"),
    ("supply.update", "Регистрация поставок"),
    ("supply.delete", "Удаление поставок"),
    ("warehouse.read", "Просмотр склада"),
    ("warehouse.create", "Создание складов"),
    ("warehouse.update", "Изменение склада"),
    ("warehouse.delete", "Удаление складов"),
    ("execution.read", "Просмотр исполнения"),
    ("execution.create", "Создание объектов исполнения"),
    ("execution.update", "Изменение исполнения"),
    ("execution.delete", "Удаление объектов исполнения"),
    # D-6 (W5, 25.10.2026): раздельные права подачи/утверждения исполнения и
    # закрывающих документов (GAP-046, A-6/DEF-024, docs/decisions/
    # W5_OWNER_DECISIONS_2026-10-25.md). Submit и approve НЕЗАВИСИМЫ: одно не
    # даёт другого (проверки раздельные на машинах ACT/AS_BUILT/WORK_PACKAGE),
    # wildcard execution.* не вводится и ни одной ролью не владеет.
    # OWNER/ADMIN владеют каталогом целиком (совместимость, критерий A-6);
    # остальные роли — default-deny до отдельного решения владельца.
    ("execution.submit", "Подача объектов исполнения и закрывающих документов на утверждение"),
    ("execution.approve", "Утверждение объектов исполнения и закрывающих документов"),
    ("finance.read", "Просмотр финансов"),
    ("finance.create", "Создание финансовых записей"),
    ("finance.update", "Изменение финансов"),
    ("finance.delete", "Удаление финансовых записей"),
    ("issue.read", "Просмотр проблем"),
    ("issue.create", "Создание проблем"),
    ("issue.update", "Изменение проблем"),
    ("issue.resolve", "Закрытие проблем"),
    ("issue.delete", "Удаление проблем"),
    ("risk.read", "Просмотр рисков"),
    ("risk.create", "Создание рисков"),
    ("risk.update", "Изменение рисков"),
    ("risk.delete", "Удаление рисков"),
    ("document.read", "Просмотр документов"),
    ("document.upload", "Загрузка документов"),
    ("document.delete", "Удаление документов"),
    # W9 W1 (G1, 2026-11-02): отдельное право on-demand верификации документов
    # (POST /documents/{id}/verify). По умолчанию — только администраторам
    # (OWNER/ADMIN наследуют весь каталог); другим ролям — только явным
    # назначением permissions (решение владельца, Addendum R2 §8 п.5).
    ("document.verify", "Запуск верификации документов (SHA-сверка, provenance)"),
    ("equipment.read", "Просмотр каталога оборудования"),
    ("equipment.create", "Создание оборудования"),
    ("equipment.update", "Изменение оборудования"),
    ("equipment.delete", "Удаление позиций каталога"),
    ("equipment.approve_alternative", "Утверждение аналогов"),
    ("client.read", "Просмотр клиентов"),
    ("client.create", "Создание клиентов"),
    ("client.update", "Изменение клиентов"),
    ("client.delete", "Удаление клиентов"),
    ("supplier.read", "Просмотр поставщиков"),
    ("supplier.create", "Создание поставщиков"),
    ("supplier.update", "Изменение поставщиков"),
    ("supplier.delete", "Удаление поставщиков"),
    ("ai.run", "Запуск AI-анализа"),
    ("ai.approve_action", "Подтверждение AI-действий"),
    ("analytics.read", "Просмотр аналитики"),
    ("search.read", "Глобальный поиск"),
    ("knowledge.read", "База знаний"),
    ("knowledge.create", "Пополнение базы знаний"),
    ("rules.read", "Просмотр правил"),
    ("rules.manage", "Управление правилами"),
    ("workflow.manage", "Управление workflow"),
    ("export.run", "Экспорт данных"),
    ("import.run", "Импорт данных"),
    ("integration.read", "Просмотр интеграций"),
    ("integration.create", "Создание интеграций"),
    ("integration.update", "Изменение интеграций"),
    ("integration.delete", "Удаление интеграций"),
    ("integration.manage", "Управление интеграциями"),
    ("webhook.manage", "Управление webhook"),
    ("webhook.read", "Просмотр webhook"),
    ("webhook.create", "Создание webhook"),
    ("webhook.update", "Изменение webhook"),
    ("webhook.delete", "Удаление webhook"),
    ("admin.users", "Управление пользователями"),
    ("admin.settings", "Настройки организации"),
    ("admin.audit", "Просмотр аудита"),
    ("admin.monitoring", "Мониторинг системы"),
    # W14 Block H (R-14-072, ТЗ 14.89): наблюдаемость (admin.monitoring) отделена
    # от инфраструктурных операций (self-heal, maintenance mode, credentials) —
    # не каждый админ организации должен иметь доступ к инфраструктуре.
    ("admin.infrastructure", "Инфраструктурные операции: maintenance/self-heal/credentials"),
    ("admin.ai", "AI-управление и стоимость"),
    ("admin.local_edition", "Доступ к локальной версии"),
    # W16 Module A (R-01-043, R-02-061)
    ("industries.read", "Просмотр отраслевых конфигураций"),
    ("industries.manage", "Управление отраслевыми конфигурациями"),
    ("holding.read", "Просмотр холдинговой структуры"),
    ("holding.manage", "Управление холдинговой структурой"),
]

PERMISSION_CODES = [code for code, _ in ALL_PERMISSIONS]

# Базовые роли из ТЗ (21 ч.1 / 4.6 / 13.13) — системные, нельзя удалить
SYSTEM_ROLES: dict[str, list[str]] = {
    "OWNER": PERMISSION_CODES,  # владелец — всё
    "ADMIN": PERMISSION_CODES,  # администратор организации
    "COMMERCIAL_MANAGER": [
        "lead.read", "lead.create", "lead.update", "lead.delete", "rfq.read", "rfq.create", "rfq.update", "rfq.delete", "rfq.analyze",
        "requirement.read", "requirement.update", "quote.read", "quote.create", "quote.update", "quote.approve",
        "client.read", "client.create", "client.update", "document.read", "document.upload",
        "equipment.read", "analytics.read", "search.read", "issue.read", "ai.run", "export.run",
    ],
    "SALES_MANAGER": [
        "lead.read", "lead.create", "lead.update", "lead.delete", "rfq.read", "rfq.create", "rfq.update", "rfq.delete", "rfq.analyze",
        "quote.read", "quote.create", "quote.update", "client.read", "client.create", "client.update",
        "document.read", "document.upload", "equipment.read", "analytics.read", "search.read", "ai.run",
    ],
    "TECHNICAL_SPECIALIST": [
        "rfq.read", "requirement.read", "requirement.update", "equipment.read", "equipment.create", "equipment.update",
        "specification.read", "specification.create", "specification.update", "document.read", "document.upload",
        "search.read", "ai.run", "knowledge.read", "knowledge.create", "issue.read",
    ],
    "PROJECT_MANAGER": [
        "project.read", "project.create", "project.update", "closure.override", "specification.read", "specification.create", "specification.update",
        "change.read", "change.create", "change.update", "procurement.read", "procurement.create", "procurement.recalc", "supply.read", "supply.create",
        "execution.read", "execution.create", "execution.update",
        "issue.read", "issue.create", "issue.update", "risk.read", "risk.create", "risk.update",
        "document.read", "document.upload", "contract.read", "rfq.read", "quote.read", "equipment.read",
        "analytics.read", "search.read", "ai.run", "export.run", "finance.read", "task.*",
    ],
    "PROCUREMENT_MANAGER": [
        "procurement.read", "procurement.create", "procurement.update", "procurement.delete", "procurement.approve", "procurement.recalc", "supplier.read", "supplier.create",
        "supplier.update", "supply.read", "supply.create", "warehouse.read", "document.read", "document.upload", "equipment.read",
        "project.read", "issue.read", "analytics.read", "search.read", "ai.run", "export.run", "import.run",
    ],
    "WAREHOUSE_MANAGER": [
        "supply.read", "supply.create", "supply.update", "warehouse.read", "warehouse.create", "warehouse.update", "document.read", "document.upload",
        "equipment.read", "project.read", "search.read", "issue.read",
    ],
    "FINANCIAL_MANAGER": [
        "finance.read", "finance.create", "finance.update", "project.read", "quote.read", "procurement.read", "contract.read",
        "margin.override",
        "analytics.read", "search.read", "document.read", "export.run", "issue.read",
    ],
    "ENGINEER": [
        "project.read", "specification.read", "execution.read", "execution.create", "execution.update", "document.read",
        "document.upload", "equipment.read", "issue.read", "search.read", "knowledge.read", "risk.read",
    ],
    "INSTALLATION_MANAGER": [
        "project.read", "execution.read", "execution.create", "execution.update", "supply.read", "document.read", "document.upload",
        "issue.read", "issue.create", "search.read", "equipment.read",
    ],
    "VIEWER": [
        "project.read", "rfq.read", "quote.read", "contract.read", "specification.read", "procurement.read",
        "supply.read", "execution.read", "issue.read", "risk.read", "document.read", "equipment.read",
        "client.read", "supplier.read", "analytics.read", "search.read",
        # read-only доступ ко всем остальным контурам (демо-режим, ТЗ: демо прямо на сайте)
        "lead.read", "requirement.read", "change.read", "finance.read", "warehouse.read",
        "ai.run", "knowledge.read", "integration.read", "rules.read", "admin.audit",
    ],
    "AUDITOR": [
        "project.read", "contract.read", "specification.read", "procurement.read", "supply.read", "execution.read",
        "finance.read", "issue.read", "risk.read", "document.read", "admin.audit", "analytics.read",
        "search.read", "equipment.read",
    ],
}


def has_permission(user_permissions: set[str], required: str) -> bool:
    """Проверка права с поддержкой wildcard (`task.*`, `project.*`)."""
    if required in user_permissions:
        return True
    resource = required.split(".", 1)[0]
    return f"{resource}.*" in user_permissions
