# Регистрация обработчиков jobs
from app.workers.handlers import documents, ai_analysis  # noqa: F401
import app.services.webhooks  # noqa: F401  # job "webhook.deliver" (ТЗ 8.40-8.41, 12.44-12.45)
from app.workers.handlers import demand  # noqa: F401  # job DEMAND_RECALC (GAP-016: событийный demand recalc)
from app.workers.handlers import notifications  # noqa: F401  # job notification.deliver (MASTER SPEC W2, H-5)
from app.workers.handlers import integrations  # noqa: F401  # job integration.sync (MASTER SPEC W8)
from app.workers.handlers import exports  # noqa: F401  # job EXPORT (W14 Block E, ТЗ 8.45)
