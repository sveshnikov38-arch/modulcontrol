"""API v1: сборка всех маршрутов (ТЗ 5.66 структура, Part 8 §8.4)."""
from fastapi import APIRouter

from app.api.v1 import (
    admin,
    apikeys,
    attention,
    auth,
    billing,
    bulk,
    clients,
    comments,
    contracts,
    dashboard,
    documents,
    equipment,
    evaluation,
    execution,
    finance_api,
    integrations,
    invoices,
    issues,
    leads,
    procurement,
    projects,
    quotes,
    realtime,
    resources,
    rfqs,
    suppliers,
    supply,
    approvals,
    saved_views,
    notification_prefs,
    notification_channels,
    knowledge,
    export,
    governance,
    industries,
    holding,
)

router = APIRouter()
router.include_router(auth.router, tags=["auth"])
router.include_router(attention.router, tags=["attention"])
router.include_router(billing.router, tags=["billing"])
# W15-D (R-03-072): счета организации (биллинг-контур) — до generic CRUD
router.include_router(invoices.router, tags=["invoices"])
router.include_router(dashboard.router, tags=["dashboard", "search", "ai", "notifications", "audit"])
router.include_router(export.router, tags=["export"])  # C-14: общий экспорт CSV/XLSX (export.run)
# W16 Module A: отраслевая конфигурация (R-01-043) + холдинговая иерархия (R-02-061)
router.include_router(industries.router, tags=["industries"])
router.include_router(holding.router, tags=["holding"])
router.include_router(clients.router, prefix="/clients", tags=["clients"])
router.include_router(suppliers.router, prefix="/suppliers", tags=["suppliers"])
router.include_router(leads.router, prefix="/leads", tags=["leads"])
router.include_router(rfqs.router, prefix="/rfqs", tags=["rfqs"])
router.include_router(equipment.router, tags=["equipment"])
router.include_router(quotes.router, tags=["quotes"])
router.include_router(contracts.router, tags=["contracts"])
router.include_router(approvals.router, tags=["approvals"])
router.include_router(projects.router, tags=["projects"])
router.include_router(procurement.router, tags=["procurement"])
router.include_router(supply.router, tags=["supply"])
router.include_router(execution.router, tags=["execution"])
router.include_router(finance_api.router, tags=["finance"])
router.include_router(issues.router, tags=["issues", "risks"])
router.include_router(documents.router, tags=["documents"])
router.include_router(integrations.router, tags=["integrations"])
router.include_router(evaluation.router, tags=["ai", "evaluation"])
router.include_router(admin.router, tags=["admin"])
router.include_router(comments.router, tags=["comments"])
router.include_router(saved_views.router, tags=["saved_views"])
router.include_router(notification_prefs.router, tags=["notification_prefs"])
router.include_router(notification_channels.router, tags=["notification_channels"])
# Knowledge Engine (W7) — ДО generic CRUD: спец-маршруты перекрывают /knowledge/{id}
router.include_router(knowledge.router, tags=["knowledge"])
router.include_router(apikeys.router, tags=["api-keys"])
router.include_router(realtime.router, tags=["realtime"])
# W14 Block F (R-09-084/085/095/104/106/033): теги, пользовательские поля,
# data-quality, source-priority, retention-политика, health-findings —
# ДО generic CRUD (спец-маршруты /tags, /custom-fields, /data-quality/...)
router.include_router(governance.router, tags=["governance"])
# W14-4 (R-05-052, ТЗ 5.52): bulk-операции по whitelist (issues/jobs) —
# ДО generic CRUD (последнего в списке), чтобы /{resource}/bulk-action
# не «съедался» generic-маршрутами
router.include_router(bulk.router, tags=["bulk"])
# Generic CRUD — последним, чтобы спец-маршруты (/specifications/compare и т.п.)
# имели приоритет над /{resource}/{item_id}
router.include_router(resources.router, tags=["resources"])
