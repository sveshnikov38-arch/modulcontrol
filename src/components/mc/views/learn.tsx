"use client";

/**
 * Раздел «Обучение» — встроенная справка MODULCONTROL:
 *  1. Быстрый старт      — ключевые инструменты с кнопками перехода в разделы
 *  2. Ролевые сценарии   — пошаговые маршруты для 5 типовых ролей
 *  3. Глоссарий          — термины платформы с поиском
 *  4. FAQ                — частые вопросы
 * Контент статический (без API) — доступен всем авторизованным пользователям.
 */

import { useMemo, useState } from "react";
import {
  Accordion, AccordionContent, AccordionItem, AccordionTrigger,
} from "@/components/ui/accordion";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { can, type Me } from "@/lib/mc-api";
import { START_TOUR_EVENT } from "@/lib/mc-onboarding";
import type { ViewKey } from "@/components/mc/app-shell";
import {
  ArrowRight, BookOpen, Bot, Building2, ClipboardList, FileText,
  GraduationCap, HelpCircle, Play, Search, ShieldAlert,
} from "lucide-react";

/* ------------------------- Быстрый старт ------------------------- */

const QUICK_START: { title: string; text: string; view: ViewKey; viewLabel: string; icon: React.ElementType }[] = [
  {
    title: "1. Интерфейс и жизненный цикл",
    text: "Левое меню повторяет цикл сделки: Коммерческий блок (лиды, RFQ, КП) → Проекты → Закупки → Поставки → Исполнение → Финансы → Контроль → Аналитика. Разделы отображаются по вашим правам.",
    view: "dashboard", viewLabel: "К дашборду", icon: BookOpen,
  },
  {
    title: "2. Создание записей",
    text: "Кнопка «+ Создать» в шапке: лид, RFQ, проект, проблема. Формы валидируются, номера генерируются автоматически (RFQ-2026-0001).",
    view: "commercial", viewLabel: "Коммерческий раздел", icon: FileText,
  },
  {
    title: "3. Карточка проекта",
    text: "Единый экран проекта: Project Truth (обещано / согласовано / поставлено / смонтировано), здоровье, финансы и 12 вкладок — от спецификации до документов.",
    view: "projects", viewLabel: "Все проекты", icon: ClipboardList,
  },
  {
    title: "4. Центр контроля",
    text: "Все расхождения (issues), риски и согласования в одном месте. Каждое отклонение фиксируется автоматически и проходит через workflow.",
    view: "control", viewLabel: "Открыть контроль", icon: ShieldAlert,
  },
  {
    title: "5. AI-ассистент",
    text: "Задавайте вопросы по данным организации: статус проекта, расхождения, финансы. Ответы содержат evidence — ссылки на источники.",
    view: "assistant", viewLabel: "Открыть ассистента", icon: Bot,
  },
  {
    title: "6. Справочники и настройки",
    text: "Каталог: оборудование, клиенты, поставщики. Настройки: пользователи, роли, workflows, бизнес-правила, интеграции, аудит.",
    view: "catalog", viewLabel: "Каталог", icon: Building2,
  },
];

/* ------------------------- Ролевые сценарии ------------------------- */

interface RoleTrack {
  role: string;
  goal: string;
  steps: string[];
  views: { label: string; view: ViewKey }[];
}

const ROLE_TRACKS: RoleTrack[] = [
  {
    role: "Менеджер продаж",
    goal: "Провести клиента от первого контакта до договора",
    steps: [
      "Создайте лид через «+ Создать → Лид» или найдите входящий RFQ в коммерческом разделе.",
      "Привяжите лид к клиенту из справочника или оставьте без привязки.",
      "Запустите AI-анализ требований RFQ — система извлечёт параметры и предложит вопросы клиенту.",
      "Сформируйте КП (коммерческое предложение) и отправьте на согласование.",
      "После победы: договор → проект. Сделка автоматически попадает в проектный контур.",
    ],
    views: [{ label: "Коммерческий раздел", view: "commercial" }],
  },
  {
    role: "Руководитель проекта",
    goal: "Держать проект в рамках договора: сроки, бюджет, объём",
    steps: [
      "Откройте карточку проекта — верхняя панель: клиент, договор, срок, финансовое состояние.",
      "Проверьте Project Truth: обещано → согласовано → поставлено → смонтировано. Числа должны сходиться.",
      "Ведите пакеты работ и задачи во вкладке «Исполнение», следите за прогрессом.",
      "Изменения объёма — только через Change Request с согласованием.",
      "Перед сдачей проверьте handover-вкладку: акты, исполнительная документация, смонтированное оборудование.",
    ],
    views: [{ label: "Проекты", view: "projects" }, { label: "Контроль", view: "control" }],
  },
  {
    role: "Снабжение и поставки",
    goal: "Закупить по спецификации и принять без расхождений",
    steps: [
      "Следите за запросами на закупку (PR-) в разделе «Закупки».",
      "Соберите котировки поставщиков и оформите заказ на закупку (PO-) по выигравшей котировке.",
      "Отслеживайте поставки (DLV-) и приёмку: количество и качество сверяется со спецификацией.",
      "Расхождения (недопоставка, замена) фиксируются автоматически и попадают в центр контроля.",
      "Принятое оборудование отражается на складе и далее — в монтаже.",
    ],
    views: [{ label: "Закупки", view: "procurement" }, { label: "Поставки", view: "supply" }],
  },
  {
    role: "Финансист",
    goal: "Контролировать маржу и фактические деньги",
    steps: [
      "Проверьте бюджеты проектов: плановая выручка, затраты и маржа.",
      "Сверяйте факт: затраты и поступления привязываются к проектам и источникам.",
      "Следите за маржинальностью — порог предупреждения настраивается (по умолчанию 18%).",
      "Финансовое влияние проблем (issues) попадает в сводку рисков проекта.",
      "Прогнозы помечены FORECAST ≠ FACT — не смешивайте их в отчётах.",
    ],
    views: [{ label: "Финансы", view: "finance" }, { label: "Аналитика", view: "analytics" }],
  },
  {
    role: "Администратор",
    goal: "Настроить платформу под процессы организации",
    steps: [
      "Пользователи и роли: системные роли ТЗ + права resource.action с wildcard.",
      "Workflows: статусные модели 13 типов сущностей — какие переходы разрешены.",
      "Бизнес-правила: декларативные «ЕСЛИ → ТО» с приоритетами; dry-run через API.",
      "Интеграции и feature flags: sandbox-режим, секреты по ссылке.",
      "AI Governance: каждый вызов модели логируется (ai_runs) — стоимость и latency по агентам.",
      "Аудит: неизменяемый журнал действий actor/entity/source.",
    ],
    views: [{ label: "Настройки", view: "admin" }],
  },
];

/* ------------------------- Глоссарий ------------------------- */

const GLOSSARY: { term: string; definition: string }[] = [
  { term: "RFQ (Request for Quotation)", definition: "Запрос коммерческого предложения от клиента — стартовая точка цикла. Содержит предмет, сроки и приоритет." },
  { term: "КП (Quote)", definition: "Коммерческое предложение — ответ на RFQ с ценой и составом. Может проходить согласование и выигрываться/проигрываться." },
  { term: "Project Truth", definition: "«Единая панель истины» проекта: сверка обещанного (КП), согласованного (спецификация), поставленного и смонтированного. Числа должны сходиться." },
  { term: "Handover", definition: "Сдача проекта заказчику: акты, исполнительная документация, смонтированное оборудование, финальные финансы." },
  { term: "Workflow", definition: "Статусная модель сущности (лид, RFQ, договор…): какие переходы между статусами разрешены. Backend отклоняет недопустимые переходы." },
  { term: "Контур", definition: "Функциональный раздел платформы: коммерческий, проектный, закупки, поставки, исполнение, финансы, контроль, аналитика, AI." },
  { term: "Issue (расхождение)", definition: "Зафиксированное отклонение: недопоставка, замена без согласования, отклонение цены, задержка. Имеет severity и финансовое влияние." },
  { term: "Change Request", definition: "Официальное изменение объёма/условий договора. Без согласованного CR изменения состава не допускаются (unauthorized substitution → issue)." },
  { term: "Evidence", definition: "Ссылка на источник факта в ответах AI: конкретный документ, запись или расчёт. Ответ без опоры на данные помечается низким confidence." },
  { term: "Permission-aware", definition: "Интерфейс и API проверяют права на каждое действие: разделы и кнопки видны, только если роль их разрешает (формат resource.action, есть wildcard)." },
  { term: "Feature flag", definition: "Переключатель функциональности без деплоя. Управляется администратором, применяется мгновенно." },
  { term: "Sandbox", definition: "Режим интеграции с тестовым контуром внешней системы — безопасно для продуктивных данных." },
  { term: "Идемпотентность", definition: "Повторная отправка одного запроса (при timeout) не создаёт дубликат — через ключ Idempotency-Key." },
  { term: "AI Governance", definition: "Контроль AI: лог каждого вызова модели (агент, провайдер, токены, стоимость, latency) в разделе «Настройки → AI Governance»." },
];

/* ------------------------- FAQ ------------------------- */

const FAQ: { q: string; a: string }[] = [
  {
    q: "Как изменить статус записи (лида, RFQ, проекта)?",
    a: "Через workflow-переходы: в карточке записи или через API (POST /{тип}/{id}/transition). Backend проверяет допустимость перехода — недопустимый вернёт ошибку валидации.",
  },
  {
    q: "Как удалять лиды, RFQ и КП?",
    a: "У лидов, RFQ и КП есть кнопка удаления (иконка корзины) — при наличии права lead.delete / rfq.delete / quote.delete. RFQ удаляется вместе с требованиями и уточнениями (блокируется, если по нему есть КП или проекты), КП — вместе со всеми версиями (блокируется, если по нему есть договор или проект). Если запись ещё может пригодиться — используйте архив: заархивированный лид виден через чип-фильтр «Архив» в разделе «Лиды» и восстанавливается кнопкой «Восстановить».",
  },
  {
    q: "Кто может создавать записи?",
    a: "Тот, у чьей роли есть право вида resource.create (например lead.create, rfq.create). Меню «+ Создать» показывается только при наличии хотя бы одного такого права. Настроить роли — администратору в «Настройках».",
  },
  {
    q: "Что такое демо-режим?",
    a: "Демо — организация «Северный завод» с наполненными данными: проект, RFQ, поставки, проблемы. Демо-аккаунт доступен только для чтения; изменения не влияют на продуктивную среду.",
  },
  {
    q: "Почему раздел не отображается в меню?",
    a: "Меню permission-aware: видны только разделы, разрешённые вашей ролью. Если раздел нужен — запросите право у администратора организации.",
  },
  {
    q: "AI-ассистент отвечает ошибкой — что делать?",
    a: "Проверьте статус провайдера в «Настройках → AI Governance» (источник ответов настраивается переменными окружения). Повторите запрос позже; каждый вызов логируется, поэтому администратор увидит причину в журнале ai_runs.",
  },
  {
    q: "Как найти конкретный проект или документ?",
    a: "Ctrl+K (или «/», или поле поиска в шапке): палитра команд — поиск по номерам, названиям, артикулам + переходы и создание. Из результата — прямой переход в карточку. Клавиша «n» создаёт сущность текущего раздела (лид, проект, проблему).",
  },
  {
    q: "Данные можно выгрузить?",
    a: "Да, у ролей с правом export.run доступен экспорт. Также API возвращает JSON по всем сущностям (пагинация, фильтры, сортировка).",
  },
];

/* ------------------------- Вью ------------------------- */

export function LearnView({ me, onNavigate }: {
  me: Me;
  onNavigate: (v: ViewKey) => void;
}) {
  const [q, setQ] = useState("");

  const glossary = useMemo(() => {
    const term = q.trim().toLowerCase();
    if (!term) return GLOSSARY;
    return GLOSSARY.filter((g) =>
      g.term.toLowerCase().includes(term) || g.definition.toLowerCase().includes(term));
  }, [q]);

  const canAdmin = can(me.permissions, "admin.settings");
  const quickStart = QUICK_START.filter((s) => s.view !== "admin" || canAdmin);

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold tracking-tight">Обучение и справка</h1>
          <p className="text-sm text-zinc-500">
            Как освоить MODULCONTROL: тур, сценарии по ролям, глоссарий и частые вопросы
          </p>
        </div>
        <Button onClick={() => window.dispatchEvent(new CustomEvent(START_TOUR_EVENT))}>
          <Play className="mr-1 h-4 w-4" /> Запустить вводный тур
        </Button>
      </div>

      <Tabs defaultValue="quick" className="space-y-4">
        <TabsList className="flex h-auto flex-wrap justify-start gap-1">
          <TabsTrigger value="quick"><GraduationCap className="mr-1 h-3.5 w-3.5" /> Быстрый старт</TabsTrigger>
          <TabsTrigger value="roles"><ClipboardList className="mr-1 h-3.5 w-3.5" /> Ролевые сценарии</TabsTrigger>
          <TabsTrigger value="glossary"><BookOpen className="mr-1 h-3.5 w-3.5" /> Глоссарий</TabsTrigger>
          <TabsTrigger value="faq"><HelpCircle className="mr-1 h-3.5 w-3.5" /> FAQ</TabsTrigger>
        </TabsList>

        {/* Быстрый старт */}
        <TabsContent value="quick">
          <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
            {quickStart.map((s) => (
              <Card key={s.title} className="flex flex-col">
                <CardHeader className="pb-2">
                  <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-emerald-100 text-emerald-700">
                    <s.icon className="h-4.5 w-4.5" />
                  </div>
                  <CardTitle className="mt-3 text-base">{s.title}</CardTitle>
                  <CardDescription className="leading-relaxed">{s.text}</CardDescription>
                </CardHeader>
                <CardContent className="mt-auto pt-2">
                  <Button variant="outline" size="sm" onClick={() => onNavigate(s.view)}>
                    {s.viewLabel} <ArrowRight className="ml-1 h-3.5 w-3.5" />
                  </Button>
                </CardContent>
              </Card>
            ))}
          </div>
        </TabsContent>

        {/* Ролевые сценарии */}
        <TabsContent value="roles">
          <Accordion type="single" collapsible className="space-y-3">
            {ROLE_TRACKS.map((t, i) => (
              <AccordionItem key={t.role} value={`role-${i}`} className="rounded-xl border bg-white px-4 last:border-b">
                <AccordionTrigger className="hover:no-underline">
                  <div className="text-left">
                    <div className="text-sm font-semibold">{t.role}</div>
                    <div className="text-xs font-normal text-zinc-500">{t.goal}</div>
                  </div>
                </AccordionTrigger>
                <AccordionContent>
                  <ol className="list-decimal space-y-2 pl-5 text-sm leading-relaxed text-zinc-700">
                    {t.steps.map((s) => <li key={s}>{s}</li>)}
                  </ol>
                  <div className="mt-3 flex flex-wrap gap-2">
                    {t.views.map((v) => (
                      <Button key={v.view} variant="outline" size="sm" className="h-7 text-xs" onClick={() => onNavigate(v.view)}>
                        {v.label} <ArrowRight className="ml-1 h-3 w-3" />
                      </Button>
                    ))}
                  </div>
                </AccordionContent>
              </AccordionItem>
            ))}
          </Accordion>
        </TabsContent>

        {/* Глоссарий */}
        <TabsContent value="glossary" className="space-y-4">
          <div className="relative max-w-md">
            <Search className="absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-zinc-400" />
            <Input
              className="pl-9" placeholder="Поиск по терминам…"
              value={q} onChange={(e) => setQ(e.target.value)} aria-label="Поиск по глоссарию"
            />
          </div>
          <div className="grid gap-3 md:grid-cols-2">
            {glossary.map((g) => (
              <div key={g.term} className="rounded-lg border bg-white p-4">
                <div className="flex items-center gap-2">
                  <Badge variant="secondary" className="shrink-0 text-[10px]">термин</Badge>
                  <div className="text-sm font-semibold">{g.term}</div>
                </div>
                <p className="mt-2 text-xs leading-relaxed text-zinc-600">{g.definition}</p>
              </div>
            ))}
            {glossary.length === 0 && (
              <div className="col-span-full rounded-lg border border-dashed p-8 text-center text-sm text-zinc-400">
                Ничего не найдено — попробуйте другой запрос
              </div>
            )}
          </div>
        </TabsContent>

        {/* FAQ */}
        <TabsContent value="faq">
          <Accordion type="single" collapsible className="space-y-2">
            {FAQ.map((f, i) => (
              <AccordionItem key={f.q} value={`faq-${i}`} className="rounded-xl border bg-white px-4 last:border-b">
                <AccordionTrigger className="text-left text-sm font-medium hover:no-underline">{f.q}</AccordionTrigger>
                <AccordionContent className="text-sm leading-relaxed text-zinc-600">{f.a}</AccordionContent>
              </AccordionItem>
            ))}
          </Accordion>
        </TabsContent>
      </Tabs>
    </div>
  );
}
