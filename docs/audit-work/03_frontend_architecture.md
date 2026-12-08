# MODULCONTROL — Фактическая архитектура frontend

**Task ID:** 1-c · **Дата:** 17.10.2026 · **Метод:** статический read-only анализ `/home/z/my-project/src/`, `next.config.ts`, `package.json`. Сборка/dev-сервер не запускались, компиляция не выполнялась. Все утверждения снабжены путями и строками; наблюдение vs вывод разведены.

---

## 1. Резюме: архитектурная модель

Frontend — **одномаршрутное SPA на Next.js 16 (App Router)**: единственная страница `src/app/page.tsx` (262 строки, `"use client"`), внутри которой состояние экрана переключается клиентски (лендинг → логин → приложение → 15 разделов). Навигация по разделам адресуется **hash-маршрутом** (`#/control`, `#/projects/<id>?tab=truth`), а не URL-путями Next.

| Слой | Факт | Источник |
|---|---|---|
| Страниц | **1** (`src/app/page.tsx`) + 3 API-route | `Glob src/app/**/page.tsx`; `src/app/api/` |
| Маршрутизация | Hash-router собственного производства (`mc-hash.ts`), 15 ViewKey | `src/lib/mc-hash.ts:1-95` |
| Прокси в backend | Next route handler `/api/mc/**` → `http://127.0.0.1:3010/api/v1/**` (+ self-heal backend) | `src/app/api/mc/[...path]/route.ts:1-129` |
| LLM-шлюз | `/api/ai/v1/chat/completions` (OpenAI-совместимый, вызывается **backend'ом**, не браузером) | `src/app/api/ai/v1/chat/completions/route.ts:1-124` |
| Suppressor backend'а | `instrumentation.ts` + `backend-supervisor.ts`: при старте Next поднимает FastAPI :3010 как detached-потомок; self-heal при 502 | `src/instrumentation.ts:7-19`, `src/lib/backend-supervisor.ts:113-134` |
| State | Только локальный `useState` + `localStorage`; **Zustand и TanStack Query установлены, но не используются** | `package.json:50,81`; grep импортов = 0 |
| Строк бизнес-кода | ~21,4 тыс. в `components/mc/` + ~2 тыс. в `components/landing/` + ~0,9 тыс. в `lib/` | `wc -l` |

**Вывод:** это не «Next.js-приложение со страницами», а классическое SPA, где Next используется как (а) dev/standalone-сервер и (б) серверный прокси-надстройка над FastAPI. Наличие одного `page.tsx` делает бессмысленным поиск «страниц по URL» — их роли выполняют hash-маршруты (раздел 3).

---

## 2. Маршрутизация

### 2.1. Файловые маршруты Next (полный список)

| Путь файла | URL | Назначение | Тип |
|---|---|---|---|
| `src/app/page.tsx` | `/` | Вся SPA: лендинг → auth → 15 разделов (переключение по hash) | **клиентский** (`"use client"`, строка 1) |
| `src/app/layout.tsx` | — | `<html lang="ru">`, шрифты, `<Toaster/>`, метадата (title/description/keywords про «операционный слой… Project Truth») | серверный | 
| `src/app/api/route.ts` | `GET /api` | `{ message: "Hello, world!" }` — **заглушка шаблона**, ничем не используется | серверный |
| `src/app/api/mc/[...path]/route.ts` | `/api/mc/**` | Прокси всех методов (GET/POST/PUT/PATCH/DELETE) на FastAPI :3010; SSE-passthrough для `/api/mc/realtime/**`; self-heal backend | серверный, `force-dynamic` |
| `src/app/api/ai/v1/chat/completions/route.ts` | `POST /api/ai/v1/chat/completions` | OpenAI-совместимый LLM-шлюз через `z-ai-web-dev-sdk`; **localOnly-гейт** (отклоняет не-loopback, строки 21-28); вызывается backend'ом (`AI_BASE_URL=http://127.0.0.1:3000/api/ai/v1`) | серверный |

Динамических `[id]`-страниц и вложенных `page.tsx` **нет**. `next.config.ts` (12 строк): `output: "standalone"`, `typescript.ignoreBuildErrors: true` (строка 7 — компилятор TS-ошибки молчит), `reactStrictMode: false`. **Rewrites к backend в конфиге нет** — проксирование целиком через route handler.

### 2.2. Hash-маршруты (реальная «навигация»)

Парсер/строитель: `src/lib/mc-hash.ts` — `parseHash` (строки 45-61), `buildHash` (64-71), `pushHash`/`replaceHash` (74-89). Форматы: `#/<view>`, `#/projects/<projectId>`, `#/projects/<projectId>?tab=<tab>`.

Экраны внутри `page.tsx`: `loading → landing → login|register → app` (строки 25, 165-190). Доступ к разделу проверяется по правам: `VIEW_PERMISSIONS` (`mc-hash.ts:12-28`) + fallback на дашборд без права (`page.tsx:38-51`).

### 2.3. Разделы (ViewKey) — путь, назначение, клиент/сервер, право

Все разделы — клиентские компоненты в `src/components/mc/views/`:

| Hash | Файл | Назначение (заголовок H1) | Право (`mc-hash.ts`) |
|---|---|---|---|
| `#/dashboard` | `views/dashboard.tsx` | «Требует внимания» — сводка счетчиков + проекты + issues | `project.read` |
| `#/attention` | `views/attention.tsx` | «Центр внимания» — серверная агрегация проблем, read-only | `project.read` |
| `#/commercial` | `views/commercial.tsx` | «Коммерческий контур»: Лиды / RFQ / КП / Согласования (4 таба, `commercial.tsx:636-647`) | `rfq.read` |
| `#/projects`, `#/projects/<id>?tab=` | `views/projects.tsx` | «Проекты» + карточка проекта с 14 табами (`projects.tsx:849-865`) | `project.read` |
| `#/procurement` | `views/operations.tsx:167` | «Закупки»: заявки PR, заказы PO, потребность проекта, сравнение поставщиков | `procurement.read` |
| `#/supply` | `views/operations.tsx:2972` | «Поставки»: реестр поставок, приёмка, осмотр, аудит, недопоставки | `supply.read` |
| `#/execution` | `views/operations.tsx:3382` | «Исполнение»: пакеты работ, задачи, смонтированное оборудование, as-built, акты | `execution.read` |
| `#/finance` | `views/operations.tsx:4075` | «Финансы»: канонический снимок портфеля + бюджеты (read-only) | `finance.read` |
| `#/control` | `views/control.tsx:171` | «Центр контроля»: Расхождения / Риски / AI-выводы (3 таба, `control.tsx:187-196`) | `issue.read` |
| `#/documents` | `views/documents.tsx:82` | «Документы»: единый реестр + загрузка/просмотр | `document.read` |
| `#/analytics` | `views/operations.tsx:4176` | «Аналитика»: KPI портфеля, коммерция/закупки | `analytics.read` |
| `#/assistant` | `views/assistant.tsx:37` | «AI-ассистент»: чат + реестр агентов + последние AI-выводы | `ai.run` |
| `#/catalog` | `views/catalog.tsx:103` | «Каталог и контрагенты»: Оборудование / Клиенты / Поставщики | `equipment.read` |
| `#/learn` | `views/learn.tsx:195` | «Обучение»: быстрый старт, ролевые сценарии, глоссарий, FAQ (статика) | `*` (все) |
| `#/admin` | `views/admin.tsx:123` | «Настройки и администрирование»: 12 табов (admin.tsx:131-164) | `admin.settings` (файл-факт: `admin.settings` используется в NAV/VIEW_PERMISSIONS) |

Табы карточки проекта (projects.tsx:851-864): Обзор, Project Truth, Health, Спецификации, Закупка, Поставки, Исполнение, Финансы, Изменения, Проблемы, Риски, Timeline, Документы, Обсуждение. Табы Настроек (admin.tsx:132-151): Тариф, Пользователи, Роли (трое — только при `admin.users`), Организация, Правила, Workflows, Интеграции, Почта, Флаги, AI Governance, Аудит, Безопасность.

---

## 3. Карта разделов UI (навигация)

Боковое меню определено в **`src/components/mc/app-shell.tsx`**, массив `NAV`, строки **38-54** (порядок и права):

1. Дашборд (`project.read`) — иконка LayoutDashboard
2. Центр внимания (`project.read`) — Siren
3. Коммерческий (`rfq.read`) — FileText
4. Проекты (`project.read`) — ClipboardList
5. Закупки (`procurement.read`) — PackageSearch
6. Поставки (`supply.read`) — Truck
7. Исполнение (`execution.read`) — Factory
8. Финансы (`finance.read`) — Wallet
9. Контроль (`issue.read`) — ShieldAlert
10. Документы (`document.read`) — FolderOpen
11. Аналитика (`analytics.read`) — BarChart3
12. AI-ассистент (`ai.run`) — Sparkles
13. Обучение (`*`) — GraduationCap
14. Каталог (`equipment.read`) — Boxes
15. Настройки (`admin.settings`) — Settings

Рендер меню с фильтром по правам — `app-shell.tsx:175` (`NAV.filter`), отрисовка `navList` (178-197); мобильная версия — Sheet (239-258). В шапке (237-379): глобальный поиск Ctrl+K (124-147, `GET /search`), меню «+ Создать» (`CreateMenu`), колокольчик уведомлений (273-321), меню пользователя (323-372: тариф, обучение, вводный тур, выход), бейдж демо/тарифа в сайдбаре (203-233), TrialBanner (375-377), DemoBanner (`app-shell.tsx:452-461`, текст «Демо-режим: данные „Северного завода“…»). Футер: «Backend: FastAPI · UI: Next.js · AI: <провайдер>» (387-392, подпись из `use-ai-provider.ts:44-48`).

Дополнительно поверх разделов: онбординг-тур (`onboarding/tour.tsx`), чеклист первых шагов (`onboarding/checklist.tsx`, рендерится на дашборде `dashboard.tsx:146`), диалог тарифов (`billing.tsx`), предпочтения уведомлений (`notification-prefs-dialog.tsx`).

---

## 4. Реестр бизнес-компонентов

`src/components/` = `landing/` (13 файлов) + `mc/` (23 файла) + `ui/` (46 shadcn-компонентов; бизнес-кодом используются ~25, остальные — мёртвые, см. §10).

### mc/ — каркас и сквозные

| Компонент | Строк | Роль | Где используется |
|---|---|---|---|
| `app-shell.tsx` | 463 | Сайдбар+шапка+поиск+уведомления+биллинг-диалоги; NAV, DemoBanner | `page.tsx:244-251` |
| `page.tsx` (route) | 262 | Роутер экранов, восстановление сессии, hash-навигация | корень SPA |
| `auth-view.tsx` | 220 | Вход владельца (email) и сотрудника (ID компании MC-XXXXXX + логин), регистрация организации | `page.tsx:180-188` |
| `create-menu.tsx` | 913 | «+ Создать»: лид, RFQ, проект, договор из КП, проблема — 5 диалогов с валидацией | `app-shell.tsx:272` |
| `billing.tsx` | 504 | BillingDialog (тарифы), PlanBadge, TrialBanner, TrialReminder | `app-shell.tsx:22,443-444` |
| `document-viewer.tsx` | 362 | Просмотр документа: версии, evidence, страницы, статусы обработки, скачивание | documents, commercial, projects |
| `comment-thread.tsx` | 215 | Обсуждения сущности (GET/POST/DELETE /comments, свои/чужие) | Таб «Обсуждение» карточки проекта (`projects.tsx:944`) |
| `saved-views-bar.tsx` | 238 | Сохранённые фильтры списков (GET/POST/PATCH/DELETE /saved-views) | Лиды и КП (`commercial.tsx:858,2674`) |
| `mfa-setup-dialog.tsx` | 285 | Подключение TOTP-2FA: enroll → QR → verify, backup-коды, disable | admin/MFA (`admin.tsx:2027`) |
| `notification-prefs-dialog.tsx` | 197 | Каналы/заглушённые типы/дайджест (GET/PATCH /notifications/preferences) | поповер колокольчика (`app-shell.tsx:447`) |
| `landing.tsx` | 104 | Сборка публичного лендинга из 12 секций | `page.tsx:177` |
| `onboarding/checklist.tsx` (156) + `onboarding/tour.tsx` (249) | | «Первые шаги» (localStorage, `mc-onboarding.ts`) и вводный тур | дашборд, app-shell |

### mc/views/ — разделы

| Файл | Строк | Внутренние компоненты (диалоги/карточки) |
|---|---|---|
| `operations.tsx` | 4257 | ProcurementView (CreateRequestDialog, PlaceOrderDialog, DemandDetailDrawer, PoDetailsDialog), SupplyView (RegisterDeliveryDialog, ReceiveDeliveryDialog, InspectionDialog, DeliveryDetailsDialog, LinkSpecDialog, ShortageResolveDialog, FindingsTable), ExecutionView (AsBuiltCheckDialog, CreateActDialog), FinanceView, AnalyticsView |
| `commercial.tsx` | 3444 | LeadsTab, RfqsTab (+RfqDetail, RfqDocumentsCard, RfqAnalysisCard, RequirementCard, RequirementTraceDialog, ExtractLinksDialog, ClarificationForm/AnswerDialog), QuotesTab (CreateQuoteDialog, NewVersionDialog, MarginOverrideDialog, SendQuoteDialog, QuoteDiffDialog, ReadinessPanel, CoveragePanel, QuoteFromRequirementsDialog), ApprovalsTab, StatusMenu (зеркало workflow-переходов, 159) |
| `projects.tsx` | 3328 | ProjectsView (список+договоры), ProjectCard (14 табов): TruthTab, HealthTab, SpecsTab, ProcurementTab, SupplyTab, ExecutionTab, FinanceTab (waterfall/forecast), ChangesTab (CreateCrDialog, CrImpactSection, базлайны), IssuesTab, RisksTab (матрица 3×3), TimelineTab, DocumentsTab, ClosureOverrideDialog, HandoverCheckButton, DealLinkCard |
| `admin.tsx` | 2162 | 12 табов: UsersTab (InviteDialog, ResetPassword), RolesTab (RoleEditorDialog с матрицей прав), RulesTab, WorkflowsTab, IntegrationsTab (ConnectIntegrationDialog), MailTab (InboundEmailDialog — ручная доставка письма), FlagsTab, AiTab, AuditTab, OrgTab (тарифы), MfaSection, SecurityTab |
| `catalog.tsx` | 1485 | EquipmentTab (CRUD + ImportEquipmentDialog Excel/CSV со staging+confirm + EquipmentAlternativesDialog), ClientsTab (ClientCardDialog: контакты/проекты/КП/проблемы/аналитика), SuppliersTab (SupplierCardDialog) |
| `control.tsx` | 1131 | IssuesSection (IssueDetailCard, EditIssueDialog), RisksSection (CreateRiskDialog, AssessRiskDialog, AiRiskAnalysis — POST /projects/{id}/risk-analysis с поллингом /jobs/{id}), FindingsSection (evidence + feedback) |
| `attention.tsx` | 398 | AttentionCard (read-only; «следующее допустимое действие» — текстом) |
| `documents.tsx` | 483 | Реестр с фильтрами, UploadDialog (multipart), DocumentViewer |
| `dashboard.tsx` | 284 | Attention-карточки (6), финснимок, проекты, issues; экспорт `toneBadge`/`severityBadge` |
| `assistant.tsx` | 216 | Чат (WHY→EVIDENCE→IMPACT→ACTION), AgentsCard, FindingsMiniCard |
| `learn.tsx` | 324 | Статический контент: 6 карточек старта, 5 ролевых треков, глоссарий (14 терминов), FAQ (8) |

### landing/ — публичный лендинг (12 секций + примитивы)

`hero.tsx` (197, CTA «Демо-стенд»/«Регистрация»), `pain.tsx`, `chain.tsx` (цепочка RFQ→…→закрытие), `gates.tsx` (ворота), `truth.tsx` (Project Truth), `impact.tsx`, `scenario.tsx`, `trust.tsx`, `audience.tsx`, `pilot.tsx` (честно: «AI-провайдер в пилоте — mock», строка 31), `pricing.tsx` (252, PLANS захардкожены), `faq-contact.tsx` (342, `LandingFooter`), `primitives.tsx` (`track()` — только console, телеметрии нет).

---

## 5. API-клиент и транспорт

### 5.1. Клиент `src/lib/mc-api.ts` (258 строк)

- База: конверт `{data, meta}` / `{error:{code,message,details,request_id}}`; `API_PREFIX="/api/mc"` (строка 8); `apiUrl()` срезает `/api/v1` (10-13).
- Методы: `api()` (85-116, JSON), `apiList()` (175-206, пагинация `{rows,total,page,pageSize}`), `apiEnvelope()` (64-83, доступ к meta — для Attention Center), `apiUpload()` (122-141, FormData), `apiDownload()` (147-173, blob→`<a download>`).
- Токены: `mc_access_token` / `mc_refresh_token` в **localStorage** (15-42); при 401 — `clearTokens()` (75, 106-108, 133, 161-162). Класс `ApiError` (44-52). `can()` — wildcard-проверка прав `resource.*` (253-257). **Refresh-токен сохраняется, но механизм refresh в клиенте не реализован** — по 401 просто разлогинивает.
- SSE: `mc-live.ts` — `POST /api/mc/realtime/ticket` (обмен JWT на одноразовый билет, защита P1-7) → `EventSource /api/mc/realtime/stream?ticket=...&types=A,B` (строки 24-84), reconnect 3с; прокси отдаёт стрим без буферизации (`[...path]/route.ts:45-85`).

### 5.2. Прокси `[...path]/route.ts`

- Транслирует заголовки `authorization, content-type, accept, accept-language, idempotency-key, x-request-id` (28-38); таймаут 90с (17); 502-конверт `BACKEND_UNAVAILABLE` (103-109); **self-heal**: при 502 `ensureBackend()` поднимает backend через `bootstrap.sh` и повторяет запрос (113-119); SSE-ветка для `path[0]==="realtime"` (45-85).
- `backend-supervisor.ts`: health-check `GET :3010/health` (59-69), спавн `bash mini-services/modulcontrol-backend/bootstrap.sh --host 127.0.0.1 --port 3010` (37-51), guard от дублей через `globalThis.__mcBackendEnsure` (123-134).

### 5.3. Реестр эндпоинтов, вызываемых из фронтенда

Формат: путь (методы) → файлы:строки. Всего **≈190 уникальных вызовов «метод+путь», ~150 уникальных путей** (статический grep `api|apiList|apiEnvelope|apiUpload|apiDownload` по `src/`; все идут через `/api/mc` → FastAPI).

**Аутентификация/профиль**
- `/auth/register`, `/auth/login` POST — auth-view.tsx:37-45
- `/auth/employee-login` POST — auth-view.tsx:60-70
- `/auth/demo` POST — page.tsx:150
- `/auth/me` GET — page.tsx:58,133; comment-thread.tsx:79; mfa-setup-dialog.tsx:49; admin.tsx:2032
- `/auth/mfa/enroll|verify|disable` POST — mfa-setup-dialog.tsx:79,98,121

**Дашборд/аналитика/центр внимания**
- `/dashboard` GET — dashboard.tsx:81
- `/analytics/dashboard` GET — dashboard.tsx:90; operations.tsx:4085,4182
- `/analytics/commercial|procurement` GET — operations.tsx:4183-4184
- `/attention/center` GET — attention.tsx:122
- `/search?q=` GET — app-shell.tsx:140

**Уведомления/realtime**
- `/notifications` GET — app-shell.tsx:100; `/notifications/{id}/read` POST — 163; `/notifications/read-all` POST — 170
- `/notifications/preferences` GET+PATCH — notification-prefs-dialog.tsx:59,86
- `/realtime/ticket` POST, `/realtime/stream` GET(SSE) — mc-live.ts:70,84

**Коммерческий контур**
- `/leads` GET(commercial.tsx:663)+POST(create-menu.tsx:215); `/leads/{id}` DELETE (669); `/leads/{id}/transition` POST (677)
- `/rfqs` GET (814)+POST (create-menu.tsx:311); `/rfqs/import-excel` POST (833); `/rfqs/{id}` DELETE (820)
- `/rfqs/{id}/requirements` GET (966); `/rfqs/{id}/requirements/extract` POST (1011); `/rfqs/{id}/requirements/traceability` GET (1750)
- `/rfqs/{id}/requirements/{reqId}` PATCH (1543); `.../match` POST (1496); `.../transition` POST (1563)
- `/rfqs/{id}/clarifications` GET (970)+POST (2254); `/rfqs/clarifications/{id}/action` POST (1034)
- `/rfqs/{id}/analyze` POST (983); `/rfqs/{id}/extract-links` GET (1934)
- `/quotes` GET (2597)+POST (2146,3181); `/quotes/{id}` GET (3005)+DELETE (2650)
- `/quotes/{id}/versions` GET (2606)+POST (3284); `/quote-versions/{id}/items` GET (2621); `/quote-versions/{id}/coverage` GET (1880); `/quote-versions/{id}/margin-check` POST (2159,2629)
- `/quotes/{id}/margin-override` GET (2613)+POST (3048); `/quotes/{id}/submit-approval` POST (184,2639)
- `/quotes/{id}/send-readiness` GET (2065); `/quotes/{id}/send-checklist` GET (2352); `/quotes/{id}/send` POST (2387); `/quotes/{id}/export` GET-docx (apiDownload 2392,2659)
- `/approval-requests` GET (3383); `/approval-requests/{id}/approve|reject` POST (3388)
- `/contracts` GET (projects.tsx:198; documents.tsx:128,387); `/contracts/{id}` GET (projects.tsx:979); `/contracts/next-number` GET + `/contracts/from-quote` POST (create-menu.tsx:557,575)

**Проекты и Project Truth**
- `/projects` GET (191,198; dashboard.tsx:82; operations.tsx:244,3407; control.tsx:144; create-menu.tsx:148)+POST (create-menu.tsx:435)
- `/projects/{id}` PATCH (989); `/projects/{id}/dashboard` GET (788)
- `/projects/{id}/truth` GET (1111); `.../truth/snapshots` GET (1115); `.../truth/traceability` GET (1117)
- `/projects/{id}/health` GET (1524); `/projects/{id}/run-audit` POST (1531); `/projects/{id}/risk-analysis` POST (control.tsx:924)
- `/projects/{id}/specifications` GET (1582; operations.tsx:2124); `/specifications/{id}/items` GET (1589; operations.tsx:2143,2466); `/specifications/compare?from_id&to_id` GET (1596); `/specification-versions/{id}/approve` POST (1604)
- `/projects/{id}/margin` GET (1926); `.../margin-waterfall` (1927); `.../forecast` (1928); `.../deal-link` (1931); `.../costs` (1929); `.../revenues` (1930); `.../baselines` GET (2165); `/baselines/{id}/approve` POST (2213)
- `/projects/{id}/timeline` GET (3191); `/projects/{id}/demand` GET (operations.tsx:268)
- `/projects/{id}/closure-override` GET (554,686)+POST (430); `/projects/{id}/handover-check` POST (2996)

**Изменения (CR)**
- `/change-requests` POST (2495); `/changes/{id}/items` GET (2763)+POST (2508); `/changes/{id}/impact` GET (2811); `/changes/{id}/analyze` POST (2817); `/changes/{id}/{approve|reject|...}` POST (2178)

**Закупки/поставки**
- `/procurement-requests` GET (232)+POST (1271); `/procurement-requests/{id}` GET (690)+PATCH-status (209); `/procurement-requests/{id}/items` GET (1430)+POST (1273); `.../place-order` POST (1443); `.../compare-suppliers` GET (249); `.../supplier-quotes` GET (288)
- `/purchase-orders` GET (200,231,3013); `/purchase-orders/{id}` GET (680); `.../items` GET (681,1548,1714); `.../total-check` GET (682); `.../transition` POST (717)
- `/deliveries` GET (1750,2998,3017)+POST (1571); `/deliveries/{id}/receive` POST (1581,1733,3036); `.../transition` POST (1905,3052); `.../audit` GET (1755; operations.tsx:3002,3021,3073); `.../items` GET (1863,2400); `/deliveries/{id}/items/{itemId}/link-spec` POST (2179)
- `/shortages` GET (3007,3030); `/shortages/{id}` GET (2773); `.../resolve` POST (2790)

**Исполнение**
- `/work-packages` GET (3402,3416; projects.tsx:1816); `/work-packages/{id}/transition` POST (3448)
- `/tasks` GET (3403) — **только чтение**; `/installed-equipment` GET (3404,3806; projects.tsx:1817); `/installed-equipment/{id}/verify` POST (3466)
- `/as-built-documents` GET (3405,3419); `/as-built/{id}/check` POST (3843)
- `/acts` GET (3406,3423); `/acts/{id}/transition` POST (3431)

**Контроль**
- `/issues` GET (213; dashboard.tsx:87; projects.tsx:3095)+POST (create-menu.tsx:718); `/issues/{id}` GET (368)+PATCH (441); `/issues/{id}/resolve` POST (219)
- `/risks` GET (527; projects.tsx:3132)+POST (672,947); `/risks/{id}/assess` POST (821)
- `/ai-findings` GET (1055; assistant.tsx:199); `/ai-findings/{id}/evidence` GET (1061); `/ai-findings/{id}/feedback` POST (1068)
- `/jobs/{id}` GET — поллинг фоновых задач (commercial.tsx:152; control.tsx:131)

**Документы**
- `/documents` GET (documents.tsx:111; commercial.tsx:1230,1234; projects.tsx:3248,3250); `/documents/upload` POST-multipart (documents.tsx:412; commercial.tsx:1250)
- `/documents/{id}/download` GET (documents.tsx:163; commercial.tsx:1278; document-viewer.tsx:177); `/documents/{id}` DELETE (documents.tsx:177); `.../versions|evidence|pages|processing-status` GET (document-viewer.tsx:136-158)

**Каталог/справочники**
- `/equipment` GET (395,732,1293,3013; operations.tsx:1243,3008,3807)+POST (459); `/equipment/{id}` PATCH (456)+DELETE (473); `/equipment/search?q=` GET (392,1512); `/equipment/match` POST (1480); `/equipment/{id}/alternatives` GET (723)+POST (768); `/equipment-alternatives/{id}/approve` POST (738)
- `/manufacturers` GET (405); `/equipment-categories` GET (406)
- `/clients` GET (930; create-menu.tsx:120); `/clients/{id}/contacts|projects|quotes|issues|analytics` GET (1002-1010)
- `/suppliers` GET (1220,233); `/suppliers/{id}/contacts|equipment|orders|analytics` GET (1298-1304)
- `/imports?import_type=EQUIPMENT` POST (176); `/imports/{id}/confirm` POST (201)
- `/budgets` GET (4084)

**Администрирование**
- `/users` GET (193; control.tsx:158)+POST (462); `/users/{id}` PATCH (200)+DELETE (210)
- `/roles` GET (194,676)+POST (588); `/roles/{id}` PATCH (587)+DELETE (683); `/permissions` GET (677)
- `/rules` GET (792); `/workflows` GET (829)
- `/integrations` GET (892,1234)+POST (1139); `/integrations/providers` GET (898,1241); `/{id}/test` POST (904,1144,1262); `/{id}/sync` POST (921); `/{id}` DELETE (937,1279)
- `/emails` GET (1235); `/emails/inbound` POST — ручная доставка письма (1459)
- `/feature-flags` GET (1529)+POST (1539); `/ai/runs` GET (1582); `/audit-logs` GET (1654; operations.tsx:2156); `/security-logs` GET (2073)
- `/organization` GET (1760)+PATCH (1808); `/tariffs` GET (1770)
- `/billing/status` GET (billing.tsx:178); `/billing/subscribe` POST (185)
- `/saved-views?resource=` GET (68)+POST (101); `/saved-views/{id}` PATCH (120)+DELETE (134)
- `/ai/provider` GET (use-ai-provider.ts:19); `/ai/agents` GET (assistant.tsx:159)
- `/comments?entity_type&entity_id` GET (comment-thread.tsx:58)+POST (87); `/comments/{id}` DELETE (115)

---

## 6. Реальные пользовательские действия по разделам и их подключение

Оценка связанности: **полная** — все ключевые действия идут в API; **частичная** — часть действий/сущностей только чтение; **мок** — данных из API нет.

| Раздел | Действия (UI) | API | Оценка |
|---|---|---|---|
| **Дашборд** | переходы по карточкам, «Спросить AI» | `/dashboard`, `/projects`, `/issues`, `/analytics/dashboard` | полная (read-only) |
| **Центр внимания** | фильтры категорий/северьности/проекта, «Открыть объект» (навигация), «Обновить» | `/attention/center` + SSE-reload (`attention.tsx:134-135`) | полная (read-only **по дизайну**: `next_action` показывается текстом, действия выполняются в исходных разделах — attention.tsx:4-12, 384-393) |
| **Коммерческий** | CRUD лидов (+переходы/удаление/архив), RFQ: импорт Excel, paste-text, AI-анализ, извлечение требований, уточнения, подбор оборудования (match/search), ручные переходы требований; КП: создание, версии, margin-check/Margin Guard, override, submit-approval, send (с checklist/readiness), экспорт DOCX; согласования approve/reject | ~60 эндпоинтов (см. §5.3) | **полная** |
| **Проекты** | список, договоры; карточка: closure-override, lifecycle-переходы проекта, run-audit, handover-check, CR (создание/analyze/impact/approve/reject), базлайны approve, approve спецификаций, привязка сделки, обсуждение | см. §5.3 «Проекты» | **полная** |
| **Закупки** | переходы PR (DRAFT→IN_REVIEW→APPROVED через PATCH, 209), сравнение поставщиков, создание заявки+позиции, place-order, потребность проекта с drill-down, регистрация поставки по заказу | `/procurement-requests*`, `/purchase-orders*`, `/projects/{id}/demand` | **полная** |
| **Поставки** | приёмка (простая/позиционная), осмотр (InspectionDialog), переходы машины DELIVERY, аудит Ordered vs Delivered, карточка поставки с трассировкой, link-spec к позиции спецификации, решения по недопоставкам (SHORTAGE) | `/deliveries*`, `/shortages*`, `/specifications/{id}/items` | **полная** |
| **Исполнение** | переходы WP и актов, создание акта, верификация монтажа (approved/CONFLICT → Unauthorized Substitution), as-built check (с предзаполнением из монтажа) | `/work-packages*`, `/acts*`, `/installed-equipment/{id}/verify`, `/as-built/{id}/check` | **полная**, но **задачи (/tasks) — только список, действий нет** (grep PATCH /tasks = 0; operations.tsx:3403,3545) |
| **Финансы** | просмотр канонического снимка и бюджетов | `/analytics/dashboard`, `/budgets` | **частичная**: read-only; в UI нет создания бюджетов/затрат/поступлений (grep `POST /budgets|/costs|/revenues` = 0); блок ошибок мёртвый (`const [err] = useState` без сеттера, operations.tsx:4081) |
| **Контроль** | resolve/patch проблем, detail с JSON-evidence; создание/оценка рисков, AI-анализ рисков с поллингом jobs; findings: evidence + feedback | `/issues*`, `/risks*`, `/ai-findings*`, `/projects/{id}/risk-analysis`, `/jobs/{id}` | **полная** |
| **Документы** | фильтры, upload (multipart), download (подписанный URL), delete, просмотрщик (версии/страницы/evidence/статус обработки с поллингом) | `/documents*` | **полная** |
| **Аналитика** | просмотр KPI + raw-карточки `/analytics/commercial`, `/analytics/procurement` | operations.tsx:4176-4232 | **частичная** (только чтение; при ошибке — молча `catch(() => {})`, 4182-4184; `overview===null` → вечный скелетон без сообщения, 4187) |
| **AI-ассистент** | чат (suggestions + ввод), реестр агентов, последние выводы | `POST /assistant/chat` (57-59), `/ai/agents`, `/ai-findings` | **полная для чтения**; предложенные «действия» из ответа только отображаются и не исполняются (assistant.tsx:98-108); source-подпись честная (mock/LLM) |
| **Обучение** | тур, переходы в разделы, поиск глоссария | нет API (статика, объявлено `learn.tsx:9`) | мок **по дизайну** |
| **Каталог** | оборудование CRUD + импорт Excel (staging→confirm) + альтернативы (approve); клиенты/поставщики — карточки с контактами/проектами/КП/заказами/аналитикой | `/equipment*`, `/imports*`, `/clients*`, `/suppliers*` | **частичная**: **создать/отредактировать клиента или поставщика в UI нельзя** (grep POST /clients|/suppliers = 0) |
| **Настройки** | 12 табов: users/roles CRUD, правила (read), workflows (read), интеграции (connect/test/sync/delete), почта (ящики+письма+ручная доставка), флаги, AI Governance, аудит, организация+тарифы, MFA, security-лог | см. §5.3 | **полная**; Rules/Workflows — только просмотр (правки правил через UI нет, admin.tsx:789-878) |
| **Лендинг** | Демо-стенд, Войти, Регистрация, CTA тарифов (скролл к #contact) | `POST /auth/demo`, навигация на auth | мок-контент + реальные auth-CTA; тарифы hardcoded |
| **Сквозные** | поиск (Ctrl+K), уведомления (прочитать/все), prefs, биллинг/подписка, MFA, saved-views, комментарии, онбординг | `/search`, `/notifications*`, `/billing*`, `/auth/mfa*`, `/saved-views*`, `/comments*` | полная |

**Моки/hardcode/заглушки** — grep `mock|заглушк|hardcode|fake|фейк` по `src/` (пегистро):
- `landing/pilot.tsx:31` и `landing/faq-contact.tsx:36` — **осознанное** честное предупреждение «AI-провайдер в пилоте — mock; LLM-интерпретация ограничена».
- `hooks/use-ai-provider.ts:24` — fallback подписи `{name:"mock", mode:"mock"}` при недоступности `/ai/provider`; footer показывает «Mock-провайдер (детерминированный)» (44-48). Это **информация о режиме backend'а**, не подмена данных.
- `ui/input-otp.tsx:47,60` — `hasFakeCaret` из shadcn (не используется бизнес-кодом).
- Иных моков данных **не обнаружено**: ни одного hardcoded-массива фейковых строк/сущностей в views; все списки из API с локальным `useState`. Статический контент: `learn.tsx` (9: «Контент статический (без API)»), `landing/*`, словари статусов `mc-format.ts` и зеркала workflow-машин (commercial.tsx:47-48, operations.tsx:46,2743,3341,3350; projects.tsx:348 — «зеркало workflows.py, сервер всё равно проверяет»).

**Действия без обработчика (кнопка-никчём)** — целенаправленных «мёртвых» кнопок не найдено: все `<Button onClick>` в разделах ведут на API или навигацию. Мёртвые фрагменты иного рода: `operations.tsx:4081` (err без сеттера), заглушка `app/api/route.ts:3-5`, неиспользуемые ui/* (§10).

---

## 7. Состояние и данные

- **Zustand** (`package.json:81`) и **TanStack Query** (`:50`) установлены, но **0 импортов** в `src/` — весь стейт локальный (`useState/useEffect`) + `localStorage` (токены `mc-api.ts:15-16`, онбординг `mc-onboarding.ts:18-20`). Следствия: нет кеша/инвалидаций — `/auth/me` дергается независимо в 4+ компонентах; `/projects` загружается в 6+ местах; поллинг вместо реактивности (уведомления 30с, processing-status, jobs).
- **Loading/empty/error — паттерн единый и добротный**: Skeleton при загрузке (dashboard.tsx:100-110, attention.tsx:246, projects.tsx:808-816), пустые состояния текстом (dashboard.tsx:211,248 «Нет данных (нет права или проблем)», app-shell.tsx:295-297, attention.tsx:248-261 — с честным перечислением источников), ошибка — Alert destructive (dashboard.tsx:112-120, attention.tsx:238-244, projects.tsx:800-807). Тосты через `use-toast` на действиях.
- **Тихие catch** — обратная сторона: во многих списках `.catch(() => setRows([]))` (например, operations.tsx:200-201,231-244; commercial.tsx:814,2597; catalog.tsx:405-406) — ошибка неотличима от пустого списка; AnalyticsView при ошибке грузит вечный Skeleton (operations.tsx:4182-4187); ошибочные статусы некоторые карточки глотают (`catch { /* ignore */ }`, app-shell.tsx:102-104,161-166).
- **Поллинг/realtime**: уведомления — 30с интервал (app-shell.tsx:108) **плюс** SSE-триггер (117-122) — двойной механизм; AttentionView перезагружается по домен-событиям (attention.tsx:134-135); статусы обработки документов и jobs — интервалы (document-viewer.tsx:158, commercial.tsx:152, control.tsx:131).

## 8. Аутентификация и роли во фронте

- **Хранение сессии**: JWT access+refresh в `localStorage` (`mc-api.ts:15-42`); Bearer во все запросы; 401 → локальное разлогинивание. Refresh-механизма нет (см. §5.1). Восстановление сессии при загрузке — `GET /auth/me` (`page.tsx:54-75`).
- **Входы**: владелец email/пароль, сотрудник «ID компании MC-XXXXXX + логин» (`auth-view.tsx:55-78`), демо-вход `POST /auth/demo` (`page.tsx:148-157`); регистрация организации = 5-дневный триал (auth-view.tsx:100). MFA TOTP опционально (`mfa-setup-dialog.tsx`).
- **Роли/права**: `me.permissions: string[]` + `me.roles` из `/auth/me` (`mc-api.ts:243-251`); проверка `can()` с wildcard `resource.*` (253-257). UI скрывает: пункты меню (app-shell.tsx:175), табы админки (admin.tsx:133-141), кнопки действий по `can(..., "lead.update")` и т.п. (commercial.tsx:659-660, operations.tsx:1991-1995,3396-3399). Hash-роутер не пустит в раздел без права (page.tsx:38-51) и покажет «Недостаточно прав» (page.tsx:255-258). Read-only-статус демо определяется отсутствием write-прав (page.tsx:193-196).
- **Переключения ролей/организаций нет** — одна организация на сессию, смена только перелогином; admin может приглашать пользователей и назначать роли (admin.tsx:441,462), сбрасывать пароли (411).
- **Вывод**: авторизация и скрытие недоступного во фронте реализованы полно и согласованно с правами backend (проверки завязаны на те же коды прав).

## 9. Центр внимания, уведомления, AI Assistant

- **Attention Center** (`attention.tsx`): read-only агрегатор поверх `GET /attention/center` (122) с meta (counts/totals/coverage/excluded_categories, 59-66); честно показывает скрытые правами категории (216-225) и обрезанные выборки (226-236); карточка содержит источник (`source.endpoint`), `last_confirmed_at`, `next_action` **текстом** с указанием права (384-393) — «фиктивных действий нет» (комментарий 4-12). Живая перезагрузка по SSE (134-135).
- **Уведомления**: поллинг 30с + SSE (`ISSUE_CREATED, JOB_FAILED, SYSTEM_ALERT, APPROVAL_REQUESTED, APPROVAL_DECIDED`, app-shell.tsx:117-122); «прочитать»/«прочитать все» → POST; настройки каналов/дайджеста (notification-prefs-dialog.tsx).
- **AI Assistant** (`assistant.tsx`): `POST /assistant/chat` {message, context:{}} → `{answer, actions, citations}` (57-59); actions/citations только отображаются (98-108) — исполнения действий из чата в UI нет (human-in-the-loop на уровне подписи). Реестр агентов `/ai/agents` с уровнем автономии (153-193). Реальный LLM-инференс — не в браузере: backend вызывает Next-шлюз `/api/ai/v1/chat/completions` (localOnly, z-ai-web-dev-sdk); UI показывает фактического провайдера из `/ai/provider` (`use-ai-provider.ts`) — «Mock-провайдер (детерминированный)» или «LLM-провайдер (…), fallback — mock».
- **AI Governance**: admin-таб показывает `/ai/runs` — прогоны, стоимость, распределение по агентам (admin.tsx:1577-1650).

## 10. Публичные/посадочные страницы

Лендинг — не отдельный маршрут, а первый экран `/` для анонима (`page.tsx:176-178`). Секции (`mc/landing.tsx:87-98`): Hero (CTA демо/регистрация), Pain, Chain (цепочка контроля), Gates (ворота), Truth (Project Truth), Impact, Scenario, Trust, Audience, Pilot (честно про mock-AI, `pilot.tsx:31`), Pricing (3 плана, PLANS hardcoded, CTA → скролл к контактам), FAQ+контакты, Footer. Навигация-анкор `#how/#gates/#scenario/#pilot/#pricing/#faq` (19-26). Утверждения лендинга сверялись с `docs/LANDING_CHANGE_SCOPE.md` (комментарий `landing.tsx:28-32`). Кнопки «Демо-стенд» → `POST /auth/demo` с авто-входом; при ошибке — тихий переход на форму логина **без сообщения** (page.tsx:148-157).

## 11. Техническое состояние

- **Версии** (`package.json`): next ^16.1.1, react ^19, tailwindcss ^4, @tanstack/react-query ^5.82, zustand ^5.0.6, next-auth ^4.24.11, prisma ^6.11.1, z-ai-web-dev-sdk ^0.0.18. Скрипты: dev на :3000 (`dev.log` показывает живые `GET / 200`), build → standalone+копирование static, start через bun.
- **Сборка**: `.next/` содержит **только `dev/`** — production-сборка в текущем окружении не выполнялась (наблюдение по каталогу; вывод о работоспособности build не делаем).
- **Очевидно сломанного/несуществующего в импортах не найдено**: все относительные и алиасные (`@/...`) импорты в просмотренных файлах указывают на существующие модули; «зеркала» workflow-статусов в UI согласованы с комментариями моделей backend (commercial.tsx:47-48, operations.tsx:46,3341-3350, projects.tsx:348). `ignoreBuildErrors: true` (next.config.ts:6-8) означает, что скрытые TS-ошибки возможны, но компиляцию не гоняли (по правилам).
- **Мёртвый груз шаблона**: `src/lib/db.ts` (PrismaClient с `log:['query']`, строка 10) — **не импортируется нигде**; `prisma/schema.prisma` и скрипты `db:*` не используются (фактическая БД — SQLite backend'а). Неиспользуемые зависимости: next-auth, next-intl, @mdxeditor, @dnd-kit/*, embla, react-syntax-highlighter, input-otp, uuid, sharp (частично), recharts (только из мёртвого ui/chart). Неиспользуемые ui/: sidebar (+ `hooks/use-mobile`), chart, carousel, form, input-otp, breadcrumb, menubar, navigation-menu, pagination, hover-card, aspect-ratio, drawer, calendar, toggle-group (grep по `@/components/ui/<имя>` = 0 совпадений). Функционального эффекта на продукт нет, но раздувает node_modules (~1.2G) и вводит в заблуждение (например, «аутентификация через NextAuth» — её нет).
- **Публичные артефакты**: `public/modulcontrol-katalog.xlsx` — шаблон каталога для импорта; `robots.txt`, `logo.svg`.

## 12. Топ-10 несостыковок / незавершённостей

1. **Табы deep-link неполные**: `PROJECT_TABS` в `mc-hash.ts:33-36` — 12 табов, а в ProjectCard их 14 (+ «Изменения», «Обсуждение», projects.tsx:859,864). Комментарий projects.tsx:764-766 признаёт: после перезагрузки `?tab=changes|discussion` тихо вернёт «Обзор». URL-адресуемость двух табов формально отсутствует.
2. **Zustand и TanStack Query установлены, не используются** (package.json:50,81; grep импортов 0): нет кеша/инвалидаций; `/auth/me` вызывается в 4+ компонентах независимо (page.tsx:58,133; comment-thread.tsx:79; mfa-setup-dialog.tsx:49; admin.tsx:2032), `/projects` — в 6+ местах; поллинг дублирует SSE.
3. **`src/lib/db.ts` — живой PrismaClient без единого потребителя** (grep `@/lib/db` = 0) + `prisma/schema.prisma` + скрипты `db:push/migrate/reset` в package.json:10-13 — рудимент шаблона; при случайном импорте поднимет подключение с логом каждого запроса. Риск путаницы источника данных.
4. **Мёртвые зависимости и мёртвые UI-компоненты** (§11): next-auth (создаёт ложное впечатление NextAuth-аутентификации), recharts/ui-chart (дашборды без графиков — только числа и таблицы), ui/sidebar (+use-mobile), form, carousel и др.
5. **Мёртвый error-контракт во «Финансах»**: `const [err] = useState<string|null>(null)` без сеттера (operations.tsx:4081) — Alert ошибок недостижим; ошибки загрузки бюджетов/аналитики глотаются молча (4084, 4182-4184); в AnalyticsView ошибка = вечный Skeleton (4187).
6. **Справка обещает несуществующий экспорт**: FAQ «Обучение» (learn.tsx:189) — «у ролей с правом export.run доступен экспорт»; в UI единственный экспорт — КП в DOCX (`/quotes/{id}/export`); общего экспорта списков/аналитики нет, право `export.run` в коде фронта нигде не проверяется.
7. **Клиенты и поставщики — read-only справочники**: нет POST/PATCH `/clients` и `/suppliers` в UI (grep = 0), карточки только просматривают связанные данные (catalog.tsx:980,1272). Создание контрагентов возможно только вне UI (seed/API) — пробел в замкнутости коммерческого цикла.
8. **Задачи (/tasks) без действий**: список задач рендерится (operations.tsx:3403,3545), но нет ни создания, ни смены статуса (grep PATCH/POST /tasks = 0), хотя статусная модель Task есть в backend — раздел «Исполнение» показывает задачи, управлять ими можно только через API.
9. **Hardcode порогов и тарифов**: порог маржи 18% дублируется константой в UI (dashboard.tsx:193; текстом в learn.tsx:116) вместо настроек организации; тарифы лендинга захардкожены в `landing/pricing.tsx` (PLANS), тогда как живые источники `/tariffs` (admin.tsx:1770) и `/billing/status` (billing.tsx:178) — расхождение цен возможно.
10. **Демо-вход без диагностики**: при недоступности backend кнопка «Демо-стенд» молча открывает форму входа (page.tsx:148-157, `catch → setScreen("login")`) — пользователь не узнаёт причину; аналогично при недоступности `/ai/provider` footer молча показывает «Mock-провайдер» (use-ai-provider.ts:24) — неразличимы «настоящий mock-режим» и «backend недоступен».

Дополнительно (вне топ-10): refresh-токен сохраняется, но refresh-логики нет (mc-api.ts:18-25); заглушка `GET /api` «Hello, world!» (app/api/route.ts:3-5); двойной механизм уведомлений поллинг+SSE (app-shell.tsx:108,117); Rules/Workflows в админке read-only (admin.tsx:789-878); договоры без карточки действий (только GET/создание, переходы договора — только через API).

## 13. Сводка: разделы UI × связанность с backend

- **Дашборд** — полная (read-only агрегаты).
- **Центр внимания** — полная (read-only по дизайну; действия адресуются к исходным разделам).
- **Коммерческий** — полная (самый насыщенный: лиды/RFQ/КП/согласования, AI-анализ, Margin Guard, отправка, DOCX-экспорт).
- **Проекты** — полная (карточка 14 табов; truth/health/спецификации/CR/базлайны/closure/handover).
- **Закупки** — полная (полная цепочка PR→PO→поставка из UI).
- **Поставки** — полная (приёмка/осмотр/аудит/link-spec/shortage-машина).
- **Исполнение** — полная, кроме задач (задачи — мок-уровень «только список»).
- **Финансы** — частичная (только чтение; нет ввода бюджетов/затрат/поступлений).
- **Контроль** — полная (issues/risks/AI-findings с evidence и feedback).
- **Документы** — полная (upload/download/versions/evidence/processing).
- **Аналитика** — частичная (read-only, без экспорта и drill-down за пределы raw-карточек).
- **AI-ассистент** — полная для чата/реестра (исполнение действий из ответов — не в UI, human-in-the-loop).
- **Обучение** — мок по дизайну (статика, API не предусмотрено).
- **Каталог** — частичная (оборудование полное CRUD+импорт; клиенты/поставщики — только чтение).
- **Настройки** — полная (12 табов на живых эндпоинтах; Rules/Workflows read-only).
- **Лендинг** — мок-контент + реальные auth-CTA (тарифы hardcoded).
