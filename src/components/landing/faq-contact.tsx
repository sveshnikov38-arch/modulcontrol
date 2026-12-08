"use client";

import { useState } from "react";
import { ArrowRight, Check, Copy, MessagesSquare, PackageSearch } from "lucide-react";
import {
  Accordion,
  AccordionContent,
  AccordionItem,
  AccordionTrigger,
} from "@/components/ui/accordion";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { Section, SectionHead, track } from "./primitives";

const FAQ = [
  {
    q: "Что именно контролирует MODULCONTROL?",
    a: "Цепочку поставки целиком: от технического запроса до закрытия проекта. На критических переходах стоят ворота — маржа КП, отправка предложений, заказы поставщикам, приёмка поставок, готовность материалов, закрытие проекта. Каждое расхождение фиксируется с источником и последствиями.",
  },
  {
    q: "Чем MODULCONTROL отличается от CRM и ERP?",
    a: "CRM ведёт клиентов и сделки, ERP — учёт и ресурсы. MODULCONTROL ведёт исполнение поставки: операционный финансовый контур — Cost и Revenue по проектам, плановая и текущая маржа — без главной книги, складской бухгалтерии и расчёта зарплат. Подробное сравнение — в разделе «Доверие» выше.",
  },
  {
    q: "Можно ли начать с одного проекта?",
    a: "Да — именно так устроен пилот: одна организация, один контролируемый кейс по сценарию «Техническая поставка под ключ». Кейс выбирается реальный, малой или средней сложности.",
  },
  {
    q: "Какие данные нужны на старте?",
    a: "Каталог оборудования с ценами и аналогами, условия поставщиков, пользователи под роли, пороги правил (маржа, бюджет, сроки) — всё загружается до старта. Технические запросы принимаются в текстовых форматах: TXT, PDF с текстовым слоем, DOCX, XLSX, CSV и EML — это надёжный путь. Сканы и фотографии обрабатываются OCR-инструментами, если они есть в контуре; распознавание зависит от качества документа и наличия языковых моделей (traineddata): в текущем контуре установлена модель для латиницы и цифр, rus.traineddata не установлен — русский OCR пока не выполняется. Документ с невыполненным OCR честно помечается для ручной проверки, а не «молча проходит».",
  },
  {
    q: "Что делает AI?",
    a: "Анализирует документы, извлекает требования, сверяет источники, подсвечивает расхождения, выявляет недостающие данные и помогает анализировать влияние изменений — всегда с доказательствами, источниками и объяснением. В демонстрационном стенде AI-провайдер работает в детерминированном mock-режиме: проверки и агенты активны, языковая интерпретация ограничена. В пилоте состав AI-возможностей определяется конфигурацией контура — вплоть до подключения внешнего LLM-провайдера по согласованию. Мы не обещаем автономного AI: AI анализирует и рекомендует — критические решения утверждает человек с полномочиями.",
  },
  {
    q: "Где требуется подтверждение человека?",
    a: "Во всех критических бизнес-решениях: согласование КП и его отправка, утверждение закупок и изменений, решения по марже и закрытию, приёмка поставок, акты. Система готовит решение — принимает его человек с полномочиями и причиной. Автоматические проверки, уведомления и предусмотренные workflow выполняются системой самостоятельно.",
  },
  {
    q: "Как устроена безопасность?",
    a: "Разграничение прав: 117 разрешений и 13 операционных ролей; изоляция организаций на уровне каждого объекта; аудит действий — единая точка записи, без редактирования; двухфакторная аутентификация (TOTP); ссылки на документы подписаны и привязаны к организации — чужой тенант файл не получит; бэкапы базы и документов с проверкой целостности; контроль состояния системы. Изоляция и защита проверены отдельными прогонами.",
  },
  {
    q: "Что происходит с конфликтующими данными?",
    a: "Конфликт не прячется. Например, если договор и спецификация расходятся в сумме — система показывает оба значения с источниками, помечает состояние как «конфликт» и блокирует закрытие проекта, пока расхождение не разрешено человеком.",
  },
  {
    q: "Что система НЕ делает?",
    a: "Не заменяет CRM/ERP/бухгалтерию, не даёт AI принимать финансовые и коммерческие решения самостоятельно, не рассчитана на высоконагруженные многопользовательские сценарии. Приём писем из IMAP поддержан живыми адаптерами и включается в рабочем контуре; OCR-инструменты доступны, но распознавание зависит от качества документа и установленных языковых моделей: латиница есть, rus.traineddata в текущем контуре не установлен — русский OCR пока не выполняется, а результат всегда проходит ручную проверку; в изолированном демо-стенде внешние интеграции отключены. Всё это — объявленные границы, а не скрытые недоработки.",
  },
];

export function FaqContact({ onDemo }: { onDemo: () => void }) {
  const [company, setCompany] = useState("");
  const [name, setName] = useState("");
  const [contact, setContact] = useState("");
  const [task, setTask] = useState("");
  const [checks, setChecks] = useState({ textDocs: false, catalog: false, supply: false });
  const [submitted, setSubmitted] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);

  const buildBrief = () =>
    [
      "Бриф пилота MODULCONTROL",
      "——————————————",
      `Компания: ${company || "—"}`,
      `Имя и контакт: ${[name, contact].filter(Boolean).join(", ") || "—"}`,
      `Задача: ${task || "—"}`,
      "——————————————",
      `Запросы в текстовых форматах (PDF/DOCX/XLSX): ${checks.textDocs ? "да" : "нет / частично"}`,
      `Каталог оборудования и цены: ${checks.catalog ? "да" : "нет / частично"}`,
      `Закупки и поставки в контуре: ${checks.supply ? "да" : "нет / частично"}`,
      "——————————————",
      "Готовы к обсуждению: формат пилота, роли, пороги, базлайн метрик.",
    ].join("\n");

  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    track("qualifier_submit", {
      has_catalog: checks.catalog ? 1 : 0,
      has_supply: checks.supply ? 1 : 0,
      text_docs: checks.textDocs ? 1 : 0,
    });
    const brief = buildBrief();
    try {
      navigator.clipboard?.writeText(brief).catch(() => {
        setCopied(false);
      });
      setCopied(true);
    } catch {
      setCopied(false);
    }
    setSubmitted(brief);
  };

  return (
    <>
      {/* FAQ */}
      <Section id="faq" labelledBy="faq-title" className="border-t bg-zinc-50">
        <div className="mx-auto max-w-3xl">
          <SectionHead
            id="faq-title"
            eyebrow="Вопросы, которые задают перед пилотом"
            title="Частые вопросы"
          />
          <div className="mt-8">
            <Accordion
              type="single"
              collapsible
              onValueChange={(v) => v && track("faq_open", { q: v })}
            >
              {FAQ.map((f, i) => (
                <AccordionItem key={i} value={`q-${i}`}>
                  <AccordionTrigger className="text-left text-[15px]">
                    {f.q}
                  </AccordionTrigger>
                  <AccordionContent className="text-[15px] leading-relaxed text-zinc-600">
                    {f.a}
                  </AccordionContent>
                </AccordionItem>
              ))}
            </Accordion>
          </div>
        </div>
      </Section>

      {/* Final CTA + бриф */}
      <Section id="contact" labelledBy="contact-title" className="bg-zinc-950 text-white">
        <div className="grid gap-12 lg:grid-cols-[1fr_1.05fr] lg:items-start">
          <div>
            <SectionHead
              id="contact-title"
              eyebrow="Следующий шаг"
              title="Посмотреть MODULCONTROL на вашем проекте"
              lead="Расскажите в двух словах о поставке — вернёмся с оценкой того, что система возьмёт на себя в вашем процессе. Или сразу посмотрите систему на демо-данных."
              dark
            />
            <ul className="mt-8 space-y-4">
              {[
                "Разберём ваш текущий процесс: где теряется информация",
                "Покажем систему на сценарии, близком к вашему кейсу",
                "Обсудим формат пилота и измеримые результаты",
              ].map((t) => (
                <li key={t} className="flex items-start gap-3 text-[15px] text-zinc-300">
                  <ArrowRight className="mt-1 h-4 w-4 shrink-0 text-emerald-500" aria-hidden />
                  {t}
                </li>
              ))}
            </ul>
            <div className="mt-8">
              <Button
                size="lg"
                variant="outline"
                className="border-zinc-700 bg-transparent text-white hover:bg-zinc-800 hover:text-white"
                onClick={() => {
                  track("section_cta", { from: "contact_demo" });
                  onDemo();
                }}
              >
                <PackageSearch className="mr-2 h-4 w-4" aria-hidden />
                Открыть живое демо
              </Button>
            </div>
          </div>

          <div className="rounded-2xl border border-zinc-800 bg-zinc-900/70 p-6 sm:p-8">
            {submitted ? (
              <div aria-live="polite">
                <p className="flex items-center gap-2 text-lg font-semibold">
                  <span className="flex h-9 w-9 items-center justify-center rounded-full bg-emerald-500/15 text-emerald-400">
                    <Check className="h-5 w-5" aria-hidden />
                  </span>
                  Бриф сформирован{copied ? " и скопирован в буфер обмена" : ""}
                </p>
                <p className="mt-3 text-sm leading-relaxed text-zinc-400">
                  Передайте его нам по согласованному каналу связи — или
                  откройте демо и оцените систему прямо сейчас.
                </p>
                <pre className="mt-5 max-h-72 overflow-y-auto whitespace-pre-wrap rounded-xl border border-zinc-800 bg-zinc-950 p-4 font-mono text-xs leading-relaxed text-zinc-300">
                  {submitted}
                </pre>
                <div className="mt-5 flex flex-wrap gap-3">
                  <Button
                    variant="outline"
                    size="sm"
                    className="border-zinc-700 bg-transparent text-white hover:bg-zinc-800 hover:text-white"
                    onClick={() => {
                      navigator.clipboard?.writeText(submitted).catch(() => setCopied(false));
                      setCopied(true);
                      track("brief_copy");
                    }}
                  >
                    <Copy className="mr-1.5 h-3.5 w-3.5" aria-hidden />
                    {copied ? "Скопировано" : "Скопировать бриф"}
                  </Button>
                  <Button
                    size="sm"
                    className="bg-emerald-500 text-zinc-950 hover:bg-emerald-400"
                    onClick={onDemo}
                  >
                    <PackageSearch className="mr-1.5 h-3.5 w-3.5" aria-hidden />
                    Открыть демо
                  </Button>
                  <Button
                    size="sm"
                    variant="ghost"
                    className="text-zinc-400 hover:bg-zinc-800 hover:text-white"
                    onClick={() => {
                      setSubmitted(null);
                      setCopied(false);
                    }}
                  >
                    Заполнить заново
                  </Button>
                </div>
              </div>
            ) : (
              <form onSubmit={submit} className="space-y-5">
                <p className="flex items-center gap-2 text-sm font-semibold text-zinc-300">
                  <MessagesSquare className="h-4 w-4 text-emerald-400" aria-hidden />
                  Короткий бриф — 4 поля, одна минута
                </p>
                <div className="grid gap-4 sm:grid-cols-2">
                  <div className="space-y-1.5">
                    <Label htmlFor="lf-company" className="text-zinc-400">
                      Компания
                    </Label>
                    <Input
                      id="lf-company"
                      required
                      value={company}
                      onChange={(e) => setCompany(e.target.value)}
                      placeholder="ООО «ТехникаПоставка»"
                      className="border-zinc-700 bg-zinc-950 text-white placeholder:text-zinc-600"
                    />
                  </div>
                  <div className="space-y-1.5">
                    <Label htmlFor="lf-name" className="text-zinc-400">
                      Имя
                    </Label>
                    <Input
                      id="lf-name"
                      required
                      value={name}
                      onChange={(e) => setName(e.target.value)}
                      placeholder="Как к вам обращаться"
                      className="border-zinc-700 bg-zinc-950 text-white placeholder:text-zinc-600"
                    />
                  </div>
                </div>
                <div className="space-y-1.5">
                  <Label htmlFor="lf-contact" className="text-zinc-400">
                    Рабочий контакт (email или телефон)
                  </Label>
                  <Input
                    id="lf-contact"
                    required
                    type="text"
                    value={contact}
                    onChange={(e) => setContact(e.target.value)}
                    placeholder="you@company.ru"
                    className="border-zinc-700 bg-zinc-950 text-white placeholder:text-zinc-600"
                  />
                </div>
                <div className="space-y-1.5">
                  <Label htmlFor="lf-task" className="text-zinc-400">
                    Что за поставка / какая задача
                  </Label>
                  <Textarea
                    id="lf-task"
                    rows={3}
                    value={task}
                    onChange={(e) => setTask(e.target.value)}
                    placeholder="Например: поставка вентиляционного оборудования с монтажом, 3–5 позиций, есть закупка у 2–3 поставщиков"
                    className="resize-none border-zinc-700 bg-zinc-950 text-white placeholder:text-zinc-600"
                  />
                </div>
                <fieldset className="space-y-2.5 rounded-xl border border-zinc-800 p-4">
                  <legend className="px-1.5 text-xs font-semibold uppercase tracking-wider text-zinc-500">
                    Быстрая проверка готовности
                  </legend>
                  {(
                    [
                      ["textDocs", "Запросы приходят в текстовых форматах (PDF/DOCX/XLSX)"],
                      ["catalog", "Есть каталог оборудования и цены"],
                      ["supply", "В контуре есть закупки и поставки"],
                    ] as const
                  ).map(([key, label]) => (
                    <label key={key} className="flex cursor-pointer items-center gap-2.5 text-sm text-zinc-300">
                      <input
                        type="checkbox"
                        checked={checks[key]}
                        onChange={(e) => setChecks((c) => ({ ...c, [key]: e.target.checked }))}
                        className="h-4 w-4 rounded border-zinc-600 bg-zinc-950 accent-emerald-500"
                      />
                      {label}
                    </label>
                  ))}
                </fieldset>
                <Button
                  type="submit"
                  size="lg"
                  className="w-full bg-emerald-500 text-zinc-950 hover:bg-emerald-400"
                >
                  Сформировать бриф пилота
                  <ArrowRight className="ml-2 h-4 w-4" aria-hidden />
                </Button>
                <p className="text-center text-xs leading-relaxed text-zinc-500">
                  Бриф откроется здесь же и скопируется в буфер обмена —
                  передайте его нам по согласованному каналу связи. Мы не
                  рассылаем спам и не передаём данные третьим лицам.
                </p>
              </form>
            )}
          </div>
        </div>
      </Section>
    </>
  );
}

export function LandingFooter() {
  return (
    <footer className="mt-auto border-t bg-white pb-[env(safe-area-inset-bottom)]">
      <div className="mx-auto flex max-w-7xl flex-col items-center justify-between gap-4 px-4 py-8 text-sm text-zinc-500 sm:flex-row sm:px-6">
        <div className="flex items-center gap-2">
          <span className="flex h-6 w-6 items-center justify-center rounded-md bg-zinc-900 text-[10px] font-bold text-emerald-400">
            MC
          </span>
          <span>© 2026 MODULCONTROL. Все права защищены.</span>
        </div>
        <nav aria-label="Footer" className="flex gap-6">
          <a href="#how" className="hover:text-zinc-900">Как это работает</a>
          <a href="#scenario" className="hover:text-zinc-900">Сценарий</a>
          <a href="#pilot" className="hover:text-zinc-900">Пилот</a>
          <a href="#faq" className="hover:text-zinc-900">FAQ</a>
        </nav>
      </div>
    </footer>
  );
}
