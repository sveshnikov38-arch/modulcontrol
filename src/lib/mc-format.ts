/** Форматтеры и статусы MODULCONTROL (RU-локаль, единая система статусов). */

export function fmtMoney(value: unknown, currency = "RUB"): string {
  const n = Number(value ?? 0);
  return new Intl.NumberFormat("ru-RU", {
    style: "currency",
    currency,
    maximumFractionDigits: 0,
  }).format(n);
}

export function fmtNum(value: unknown): string {
  const n = Number(value ?? 0);
  return new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 2 }).format(n);
}

export function fmtPercent(value: unknown, digits = 1): string {
  return `${Number(value ?? 0).toFixed(digits)}%`;
}

export function fmtDate(value: unknown): string {
  if (!value) return "—";
  const d = new Date(String(value));
  if (isNaN(d.getTime())) return "—";
  return d.toLocaleDateString("ru-RU", { day: "2-digit", month: "2-digit", year: "numeric" });
}

export function fmtDateTime(value: unknown): string {
  if (!value) return "—";
  const d = new Date(String(value));
  if (isNaN(d.getTime())) return "—";
  return d.toLocaleString("ru-RU", {
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

/**
 * Пояснение источника показателя маржи по ТИПУ метрики (T-01 + ФИНАНСОВЫЙ КАНОН),
 * а не по её значению. kind приходит с backend; каждому показателю — своя формула
 * и своя подпись (одинаковая подпись у разных формул устранена).
 * Формулы не изменяются — только честная подпись методики.
 */
const MARGIN_KIND_TITLES: Record<string, string> = {
  PROJECT_PLANNED_MARGIN:
    "Плановая маржа проекта: плановая выручка − плановые затраты (сделка/бюджет). Это план, не факт; не подменяется авансами или договорной суммой.",
  PROJECT_ACTUAL_MARGIN:
    "Фактическая маржа: признанная выручка (акты APPROVED) − подтверждённые факт-затраты. Авансы (поступления по договору) не признаются выручкой и не входят в расчёт.",
  PROJECT_CURRENT_MARGIN:
    "Текущая оценка (CURRENT): признанная выручка (акты APPROVED) − (факт-затраты + незакрытая часть заказов, нетто по поставкам). Ручные фактические затраты учитываются полностью; неисполненная часть заказа — обязательство, а не факт. Расчёт системы, не сверенный с бухгалтерией.",
  PROJECT_FORECAST_MARGIN:
    "Прогноз до завершения (FORECAST ≠ FACT): базис плановой выручки − (факт + незакрытые обязательства + оценка незаказанных затрат). При неполных данных прогноз помечается неполным.",
  QUOTE_VERSION_MARGIN:
    "Плановая маржа версии КП: (сумма КП − себестоимость версии) / сумма КП × 100%. База Margin Guard; не смешивается с финансовыми показателями проекта.",
  ACTUAL_BASED:
    "Портфель: Σ по проектам канонической текущей оценки (признанная выручка − факт-затраты − незакрытая часть заказов, нетто по поставкам).",
  PLANNED:
    "Плановые значения проектов: факты (Cost/Revenue) ещё отсутствуют. Это план, не расчёт факта.",
  CURRENT:
    "Расчёт по канону (PROJECT_CURRENT_MARGIN): признанная выручка (акты) − (факт-затраты + незакрытая часть заказов нетто). Расчёт системы, не сверенный с бухгалтерией.",
};

export function marginKindTitle(kind?: string | null): string {
  const k = String(kind ?? "").toUpperCase();
  return MARGIN_KIND_TITLES[k] ?? MARGIN_KIND_TITLES.CURRENT;
}

type Tone = "success" | "warning" | "critical" | "info" | "unknown" | "neutral";

const TONE_CLASS: Record<Tone, string> = {
  success: "bg-emerald-50 text-emerald-700 border-emerald-200",
  warning: "bg-amber-50 text-amber-700 border-amber-200",
  critical: "bg-red-50 text-red-700 border-red-200",
  info: "bg-sky-50 text-sky-700 border-sky-200",
  unknown: "bg-zinc-100 text-zinc-500 border-zinc-200",
  neutral: "bg-zinc-100 text-zinc-700 border-zinc-200",
};

const STATUS_LABELS: Record<string, string> = {
  // общие
  NEW: "Новый", ACTIVE: "Активен", IN_PROGRESS: "В работе", COMPLETED: "Завершён",
  APPROVED: "Согласовано", PENDING: "Ожидает", SENT: "Отправлено", DRAFT: "Черновик",
  WON: "Выиграно", LOST: "Проиграно", CLOSED: "Закрыто", REJECTED: "Отклонено",
  CANCELLED: "Отменено", RESOLVED: "Решено", CONFIRMED: "Подтверждено",
  // сущности
  QUALIFICATION: "Квалификация", QUOTATION: "КП", NEGOTIATION: "Переговоры",
  CLARIFICATION: "Уточнение", PLANNING: "Планирование", PLANNED: "Запланировано",
  ON_HOLD: "Приостановлен", ARCHIVED: "Архив", CALCULATED: "Рассчитано",
  MARGIN_CHECK: "Проверка маржи", APPROVAL_REQUIRED: "Требует согласования",
  INTERNAL_REVIEW: "Внутреннее согласование", LEGAL_REVIEW: "Юридическая проверка",
  APPROVAL: "Согласование",
  SIGNED: "Подписан", PARTIALLY_RECEIVED: "Частично получен", RECEIVED: "Получено",
  IN_REVIEW: "На проверке", ORDERED: "Заказано", ACCEPTED: "Принято",
  PARTIALLY_ACCEPTED: "Принято частично", IN_TRANSIT: "В пути", EXPECTED: "Ожидается",
  INSPECTION: "Проверка", REVIEW: "Проверка", SUBMITTED: "Отправлено",
  ANALYSIS: "Анализ", IMPLEMENTED: "Внедрено", READY: "Готово",
  BLOCKED: "Заблокировано", DONE: "Выполнено", OVERDUE: "Просрочено",
  INSTALLED: "Установлено", VERIFIED: "Проверено", MATCHED: "Совпадает",
  CHANGED: "Изменено", MISSING: "Отсутствует", EXTRA: "Лишнее",
  READY_WITH_WARNINGS: "Готов с замечаниями", NOT_READY: "Не готов",
  DETECTED: "Обнаружено", REVIEW_REQUIRED: "Требует проверки", VALIDATED: "Валидировано",
  SUPERSEDED: "Заменена", LOCKED: "Заблокирована", CONNECTED: "Подключено",
  DISCONNECTED: "Не подключено", DEGRADED: "Деградация", ERROR: "Ошибка", UNDER_REVIEW: "На рассмотрении",
  IN_STOCK: "В наличии", LOW_STOCK: "Мало", OUT_OF_STOCK: "Нет", UNKNOWN: "Неизвестно",
  HEALTHY: "Здоров", WARNING: "Внимание", CRITICAL: "Критично",
  HIGH: "Высокий", MEDIUM: "Средний", LOW: "Низкий", OPEN: "Открыто",
  PARTIALLY_CLOSED: "Частично закрыто", RESOLVED_ADMIN: "Решено админ.",
  MITIGATION_PLANNED: "План митигации", MONITORED: "Мониторинг", ASSESSED: "Оценено",
  QUEUED: "В очереди", RUNNING: "Выполняется", FAILED: "Ошибка",
  COMPLETED_OK: "Завершено", DEVIATIONS: "Отклонения",
};

const STATUS_TONES: Record<string, Tone> = {
  WON: "success", APPROVED: "success", COMPLETED: "success", ACCEPTED: "success",
  VERIFIED: "success", MATCHED: "success", RESOLVED: "success", DONE: "success",
  HEALTHY: "success", READY: "success", SIGNED: "success", CONFIRMED: "success",
  CONNECTED: "success", IN_STOCK: "success", RECEIVED: "success",
  WARNING: "warning", MARGIN_CHECK: "warning", PARTIALLY_RECEIVED: "warning",
  PARTIALLY_CLOSED: "warning", RESOLVED_ADMIN: "info",
  DEGRADED: "warning",
  PARTIALLY_ACCEPTED: "warning", READY_WITH_WARNINGS: "warning", LOW_STOCK: "warning",
  MITIGATION_PLANNED: "warning", MONITORED: "warning", IN_REVIEW: "warning",
  UNDER_REVIEW: "warning", REVIEW: "warning", INSPECTION: "warning",
  APPROVAL: "warning",
  CRITICAL: "critical", LOST: "critical", REJECTED: "critical", FAILED: "critical",
  OVERDUE: "critical", BLOCKED: "critical", NOT_READY: "critical", ERROR: "critical",
  OUT_OF_STOCK: "critical", CANCELLED: "critical",
  UNKNOWN: "unknown", DISCONNECTED: "unknown", PLANNED: "unknown",
  SENT: "info",
};

export function statusTone(status: unknown): Tone {
  const s = String(status ?? "UNKNOWN").toUpperCase();
  return STATUS_TONES[s] ?? (s.includes("PROGRESS") || s.includes("ACTIVE") ? "info" : "neutral");
}

export function statusLabel(status: unknown): string {
  const s = String(status ?? "UNKNOWN").toUpperCase();
  return STATUS_LABELS[s] ?? s.replaceAll("_", " ");
}

export const SEVERITY_ORDER: Record<string, number> = {
  CRITICAL: 0, HIGH: 1, MEDIUM: 2, LOW: 3,
};

export const ISSUE_TYPE_LABELS: Record<string, string> = {
  MISSING_ITEM: "Отсутствует позиция", SHORTAGE: "Недопоставка", WRONG_ITEM: "Неверная позиция",
  UNAUTHORIZED_SUBSTITUTION: "Несогласованная замена", PRICE_DEVIATION: "Отклонение цены",
  QUANTITY_DEVIATION: "Отклонение количества", DOCUMENT_MISSING: "Отсутствует документ",
  OVERDELIVERY: "Излишняя поставка", LATE_DELIVERY: "Просрочка поставки",
  DOCUMENT_CONFLICT: "Конфликт документов", BUDGET_OVERRUN: "Превышение бюджета",
  DEADLINE_RISK: "Риск срока", CONTRACT_DEVIATION: "Отклонение от договора",
  TECHNICAL_CONFLICT: "Технический конфликт",
};

export const HEALTH_DIMENSION_LABELS: Record<string, string> = {
  FINANCIAL: "Финансы", DOCUMENTATION: "Документы", PROCUREMENT: "Закупки",
  SUPPLY: "Поставки", EXECUTION: "Исполнение", SCHEDULE: "Сроки",
  RISK: "Риски", HANDOVER: "Сдача",
};
