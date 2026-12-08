"use client";

/**
 * Вводный интерактивный тур по интерфейсу MODULCONTROL.
 * Подсветка элементов через «дырку» (большая box-shadow), всплывающая карточка
 * с описанием. Автозапуск при первом входе (localStorage), повтор — из меню
 * профиля или раздела «Обучение» через событие mc:start-tour.
 * Шаги, чьи цели скрыты (напр. мобильный лэйаут) или недоступны по правам,
 * пропускаются автоматически.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { can, type Me } from "@/lib/mc-api";
import { markTourCompleted, isTourCompleted, START_TOUR_EVENT } from "@/lib/mc-onboarding";
import { cn } from "@/lib/utils";
import { ArrowLeft, ArrowRight, Check, GraduationCap, X } from "lucide-react";

interface TourStep {
  id: string;
  /** CSS-селектор цели; без селектора — центрированный модальный шаг. */
  selector?: string;
  title: string;
  text: string;
}

interface Rect {
  top: number;
  left: number;
  width: number;
  height: number;
  bottom: number;
}

function buildSteps(me: Me): TourStep[] {
  const canCreate = ["lead", "rfq", "project", "issue"].some((r) => can(me.permissions, `${r}.create`));
  const steps: TourStep[] = [
    {
      id: "welcome",
      title: "Добро пожаловать в MODULCONTROL",
      text: "Платформа сквозного контроля цикла: RFQ → КП → договор → проект → закупка → поставка → монтаж → сдача. Этот короткий тур покажет основные инструменты — займёт около минуты.",
    },
    {
      id: "nav",
      selector: "[data-tour='nav']",
      title: "Разделы платформы",
      text: "Меню слева повторяет жизненный цикл сделки: коммерческий блок, проекты, закупки, поставки, исполнение, финансы, контроль и аналитика. Разделы показываются по вашим правам.",
    },
    ...(canCreate
      ? [{
          id: "create",
          selector: "[data-tour='create']",
          title: "Создание записей",
          text: "Кнопка с плюсом открывает меню: лид, RFQ, проект или проблема. Пункты видны, только если у вашей роли есть право создания.",
        }]
      : []),
    {
      id: "search",
      selector: "[data-tour='search']",
      title: "Глобальный поиск — Ctrl+K",
      text: "Ищите по номерам, названиям и артикулам: проекты, RFQ, проблемы, оборудование. Работает в любом разделе.",
    },
    {
      id: "assistant",
      selector: "[data-tour='assistant']",
      title: "AI-ассистент",
      text: "Отвечает на вопросы по данным организации с опорой на факты: статус проекта, расхождения, финансы. Каждый запрос логируется в AI Governance.",
    },
    {
      id: "user",
      selector: "[data-tour='user-menu']",
      title: "Профиль и обучение",
      text: "Здесь ваши имя, организация и роли. Из этого меню всегда можно вернуться к вводному туру и разделу «Обучение».",
    },
    {
      id: "finish",
      title: "Готово — можно работать",
      text: "Подробные сценарии по ролям, глоссарий терминов и частые вопросы — в разделе «Обучение» в левом меню. Чеклист первых шагов появится на дашборде.",
    },
  ];
  return steps;
}

/** Видима ли цель (существует и имеет размер). */
function targetVisible(selector: string): boolean {
  const el = document.querySelector(selector);
  if (!el) return false;
  const r = el.getBoundingClientRect();
  return r.width > 2 || r.height > 2;
}

export function OnboardingTour({ me }: { me: Me }) {
  const steps = useMemo(() => buildSteps(me), [me]);
  const [open, setOpen] = useState(false);
  const [index, setIndex] = useState(0);
  const [rect, setRect] = useState<Rect | null>(null);
  const rafRef = useRef<number>(0);

  const close = useCallback(() => {
    setOpen(false);
    markTourCompleted();
  }, []);

  // Автозапуск при первом входе + перезапуск по событию mc:start-tour
  useEffect(() => {
    const t = setTimeout(() => {
      if (!isTourCompleted()) setOpen(true);
    }, 700);
    const onStart = () => { setIndex(0); setOpen(true); };
    window.addEventListener(START_TOUR_EVENT, onStart);
    return () => {
      clearTimeout(t);
      window.removeEventListener(START_TOUR_EVENT, onStart);
    };
  }, []);

  // Плавный скролл к цели при смене шага
  useEffect(() => {
    if (!open) return;
    const s = steps[index];
    if (s?.selector && targetVisible(s.selector)) {
      document.querySelector(s.selector)?.scrollIntoView({ block: "center", behavior: "smooth" });
    }
  }, [open, index, steps]);

  // Замер цели: непрерывный rAF-цикл (покрывает скролл, ресайз, анимации)
  useEffect(() => {
    if (!open) return;
    const s = steps[index];
    const measure = () => {
      if (!s?.selector) { setRect(null); return; }
      const el = document.querySelector(s.selector);
      if (!el) { setRect(null); return; }
      const r = el.getBoundingClientRect();
      setRect({ top: r.top, left: r.left, width: r.width, height: r.height, bottom: r.bottom });
    };
    const loop = () => { measure(); rafRef.current = requestAnimationFrame(loop); };
    rafRef.current = requestAnimationFrame(loop);
    return () => cancelAnimationFrame(rafRef.current);
  }, [open, index, steps]);

  const step = steps[index];
  const total = steps.length;

  /** Переход к соседнему видимому шагу; выход за границы закрывает тур. */
  const go = useCallback((dir: 1 | -1) => {
    let i = index + dir;
    while (i >= 0 && i < total) {
      const s = steps[i];
      if (!s.selector || targetVisible(s.selector)) break;
      i += dir;
    }
    if (i < 0 || i >= total) { close(); return; }
    setIndex(i);
  }, [index, steps, total, close]);

  if (!open || !step) return null;

  const centered = !step.selector;
  const below = rect ? rect.bottom + 330 < window.innerHeight || rect.top < 330 : true;
  const tipLeft = rect
    ? Math.min(Math.max(rect.left + rect.width / 2 - 170, 12), Math.max(window.innerWidth - 352, 12))
    : 0;
  const tipTop = rect ? (below ? rect.bottom + 12 : rect.top - 12) : 0;

  return (
    <div role="dialog" aria-modal="true" aria-label={`Вводный тур: ${step.title}`}>
      {/* Перехват кликов по странице (под подсветкой) */}
      <div className="fixed inset-0 z-[95]" />

      {/* «Дырка» подсветки: сам элемент прозрачен, тень затемняет всё вокруг */}
      {rect && (
        <div
          className="pointer-events-none fixed z-[96] rounded-xl transition-all duration-200"
          style={{
            top: rect.top - 6,
            left: rect.left - 6,
            width: rect.width + 12,
            height: rect.height + 12,
            boxShadow: "0 0 0 9999px rgba(9, 9, 11, 0.72)",
          }}
        />
      )}

      {/* Карточка тура */}
      {centered ? (
        <div className="fixed inset-0 z-[97] flex items-center justify-center px-4">
          <div className="w-full max-w-md rounded-2xl border bg-white p-6 shadow-2xl">
            <div className="flex h-11 w-11 items-center justify-center rounded-xl bg-emerald-500 text-zinc-950">
              <GraduationCap className="h-6 w-6" />
            </div>
            <h2 className="mt-4 text-lg font-bold tracking-tight">{step.title}</h2>
            <p className="mt-2 text-sm leading-relaxed text-zinc-600">{step.text}</p>
            <div className="mt-5 flex items-center justify-between gap-2">
              <div className="text-xs text-zinc-400">{index + 1} / {total}</div>
              <div className="flex gap-2">
                <Button variant="ghost" size="sm" onClick={close}>Пропустить</Button>
                <Button size="sm" onClick={() => (index + 1 >= total ? close() : go(1))}>
                  {index + 1 >= total ? "Начать работу" : "Начать тур"}
                  {index + 1 < total && <ArrowRight className="ml-1 h-4 w-4" />}
                </Button>
              </div>
            </div>
          </div>
        </div>
      ) : rect ? (
        <div
          className="fixed z-[97] w-[340px] rounded-xl border bg-white p-4 shadow-2xl"
          style={{ left: tipLeft, top: tipTop, transform: below ? undefined : "translateY(-100%)" }}
        >
          <div className="flex items-start justify-between gap-2">
            <h3 className="text-sm font-bold tracking-tight">{step.title}</h3>
            <button
              onClick={close}
              className="rounded p-0.5 text-zinc-400 transition-colors hover:bg-zinc-100 hover:text-zinc-600"
              aria-label="Завершить тур"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
          <p className="mt-1.5 text-xs leading-relaxed text-zinc-600">{step.text}</p>
          <div className="mt-3 flex items-center justify-between gap-2">
            <div className="flex items-center gap-1">
              {steps.map((s, i) => (
                <span
                  key={s.id}
                  className={cn(
                    "h-1.5 w-1.5 rounded-full transition-colors",
                    i === index ? "bg-zinc-900" : i < index ? "bg-emerald-500" : "bg-zinc-200"
                  )}
                />
              ))}
              <span className="ml-2 text-[10px] text-zinc-400">{index + 1} / {total}</span>
            </div>
            <div className="flex gap-1.5">
              <Button variant="outline" size="sm" className="h-7 px-2" disabled={index === 0} onClick={() => go(-1)} aria-label="Назад">
                <ArrowLeft className="h-3.5 w-3.5" />
              </Button>
              <Button size="sm" className="h-7" onClick={() => (index + 1 >= total ? close() : go(1))}
                      aria-label={index + 1 >= total ? "Завершить тур" : "Далее"}>
                {index + 1 >= total ? <Check className="h-3.5 w-3.5" /> : <ArrowRight className="h-3.5 w-3.5" />}
              </Button>
            </div>
          </div>
        </div>
      ) : null}
    </div>
  );
}
