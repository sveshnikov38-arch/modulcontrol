"use client";

import { ArrowRight, CircleAlert, ListChecks, PackageCheck, TrendingUp, Users } from "lucide-react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { Section, SectionHead, track } from "./primitives";

const INCLUDED = [
  {
    icon: PackageCheck,
    title: "Один реальный кейс под ключ",
    text: "сценарий «Техническая поставка под ключ»: запрос → КП → договор → проект → спецификация → закупка → поставка → контроль → закрытие — с подпроцессом изменения",
  },
  {
    icon: Users,
    title: "Работа реальных ролей",
    text: "продажи, коммерция, проект, закупка, склад, финансы — каждый под своим профилем прав, как в жизни",
  },
  {
    icon: TrendingUp,
    title: "Метрики до и после",
    text: "время обработки запроса и КП, пойманные расхождения, отклонения поставок, плановая/текущая маржа и её отклонение — 17 показателей",
  },
  {
    icon: ListChecks,
    title: "Подготовленный старт",
    text: "пользователи и роли, пороги под вашу политику, каталог и поставщики, базлайн метрик — чеклист подготовки до запуска; после старта команда идёт по встроенному вводному туру, ролевым сценариям и глоссарию («Обучение и справка»)",
  },
];

const CONTOURS_INFO = [
  {
    label: "Демо-стенд",
    tone: "bg-zinc-100 text-zinc-700",
    points: [
      "демонстрационные данные «Северного завода»: фиксированный сценарий с недопоставкой, Margin Guard и конфликтом источников",
      "AI-провайдер — mock: детерминированные проверки и агенты активны, языковая интерпретация ограничена",
      "внешние интеграции отключены: почта (IMAP/SMTP), внешний AI-провайдер, антивирус — заявки вводятся вручную",
      "документы: текстовые TXT / PDF / DOCX / XLSX / CSV / EML; OCR-инструменты (Tesseract + pdftoppm) доступны, но зависят от установленных языковых моделей (traineddata): латиница и цифры распознаются, rus.traineddata в контуре не установлен — русский OCR пока не выполняется, такие сканы честно помечаются для ручной проверки",
      "загружать конфиденциальные документы не нужно — данные демонстрационные",
    ],
  },
  {
    label: "Пилот",
    tone: "bg-emerald-500/10 text-emerald-800",
    points: [
      "отдельный контур с разрешённой записью и production-гейтами запуска — не демо-стенд",
      "роли и организационная изоляция включены с первого дня",
      "фоновые задачи и планировщик работают: SLA-эскалации, напоминания, просрочки",
      "сквозная бизнес-цепочка запрос → закрытие проверена контрольными E2E-прогонами",
      "AI и интеграции — в пределах согласованной конфигурации пилота",
      "runtime — SQLite в один процесс, рассчитан на одну команду; PostgreSQL проверен на отдельном контуре — переключение отдельным согласованным решением",
    ],
  },
  {
    label: "Production",
    tone: "bg-amber-500/10 text-amber-800",
    points: [
      "подключение реальных внешних сервисов с credentials организации: почта (IMAP/SMTP), AI-провайдер, каталоги",
      "ротация секретов по согласованной процедуре (JWT, шифрование, ключи интеграций)",
      "инфраструктурная и edge-приёмка перед промышленным контуром",
      "выбранный и принятый профиль БД/runtime фиксируется в решении о запуске",
      "интеграции с CRM/ERP/1C — отдельное согласование; локальный стенд не является боевой интеграцией",
    ],
  },
];

export function Pilot() {
  return (
    <Section id="pilot" labelledBy="pilot-title" className="bg-white">
      <SectionHead
        id="pilot-title"
        eyebrow="Формат первого пилота"
        title="Один проект. Один измеримый результат вместо обещаний"
        lead="Мы начинаем с ограниченного контролируемого пилота: один заказчик, один реальный случай поставки, измеримый итог в показателях процесса."
      />
      <div className="mt-10 grid gap-4 sm:grid-cols-2">
        {INCLUDED.map((i) => (
          <div
            key={i.title}
            className="rounded-2xl border border-zinc-200 p-6 transition-colors hover:border-emerald-300"
          >
            <div className="flex items-center gap-2.5">
              <span className="flex h-9 w-9 items-center justify-center rounded-lg bg-zinc-950 text-emerald-400">
                <i.icon className="h-5 w-5" aria-hidden />
              </span>
              <h3 className="font-semibold text-zinc-950">{i.title}</h3>
            </div>
            <p className="mt-3 text-sm leading-relaxed text-zinc-600">{i.text}</p>
          </div>
        ))}
      </div>

      <div className="mt-6 rounded-2xl border border-amber-200 bg-amber-50 p-6">
        <p className="flex items-center gap-2 text-sm font-semibold text-amber-800">
          <CircleAlert className="h-4 w-4 shrink-0" aria-hidden />
          Честные ограничения — до старта, а не после. Три контура — три уровня ожиданий
        </p>
        <div className="mt-4 grid gap-4 lg:grid-cols-3">
          {CONTOURS_INFO.map((c) => (
            <div key={c.label} className="rounded-xl border border-amber-200/70 bg-white p-4">
              <p className={cn("inline-flex rounded-md px-2.5 py-1 text-xs font-bold uppercase tracking-wider", c.tone)}>
                {c.label}
              </p>
              <ul className="mt-3 space-y-2">
                {c.points.map((p) => (
                  <li key={p} className="flex items-start gap-2.5 text-sm leading-relaxed text-amber-900/90">
                    <span className="mt-2 h-1 w-1 shrink-0 rounded-full bg-amber-600" aria-hidden />
                    {p}
                  </li>
                ))}
              </ul>
            </div>
          ))}
        </div>
        <p className="mt-4 flex items-start gap-2 border-t border-amber-200/70 pt-4 text-sm leading-relaxed text-amber-900/90">
          <span className="mt-2 h-1 w-1 shrink-0 rounded-full bg-amber-600" aria-hidden />
          MODULCONTROL не заменяет CRM, ERP и бухгалтерию — это операционный контур поставки; данные о клиентах — ровно в объёме, который нужен контуру исполнения.
        </p>
        <p className="mt-4 text-xs leading-relaxed text-amber-800/80">
          Ограничения — часть контракта пилота и не превращаются в «фичи после
          запуска». Полный список ограничений предоставляется до принятия решения.
        </p>
      </div>

      <div className="mt-10 flex flex-wrap items-center gap-4">
        <Button
          size="lg"
          className="bg-emerald-500 text-zinc-950 hover:bg-emerald-400"
          onClick={() => {
            track("section_cta", { from: "pilot" });
            document.getElementById("contact")?.scrollIntoView({ behavior: "smooth" });
          }}
        >
          Обсудить пилот
          <ArrowRight className="ml-2 h-4 w-4" />
        </Button>
        <Button
          size="lg"
          variant="outline"
          onClick={() => track("section_cta", { from: "pilot_demo" })}
          asChild
        >
          <a href="#scenario">Вернуться к сценарию</a>
        </Button>
      </div>
    </Section>
  );
}
