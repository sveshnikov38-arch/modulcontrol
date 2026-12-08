"use client";

/**
 * Онбординг MODULCONTROL: прогресс «Первых шагов» и флаг вводного тура.
 * Хранение — localStorage (per-browser), синхронизация между компонентами
 * через CustomEvent «mc:onboarding-progress» (те же вкладки).
 *
 * Шаги чеклиста:
 *  - tour      — пройден вводный тур
 *  - create    — создана первая запись (лид/RFQ/проект/проблема)
 *  - project   — открыта карточка проекта
 *  - assistant — посещён AI-ассистент
 *  - learn     — посещён раздел «Обучение»
 */

export type OnboardingStep = "tour" | "create" | "project" | "assistant" | "learn";

const STEPS_KEY = "mc:onboarding-v1";
const DISMISSED_KEY = "mc:onboarding-dismissed-v1";
const TOUR_DONE_KEY = "mc:tour-done-v1";
export const ONBOARDING_EVENT = "mc:onboarding-progress";
export const START_TOUR_EVENT = "mc:start-tour";

const ALL_STEPS: OnboardingStep[] = ["tour", "create", "project", "assistant", "learn"];

function safeParse(raw: string | null): Partial<Record<OnboardingStep, boolean>> {
  if (!raw) return {};
  try {
    const parsed = JSON.parse(raw);
    return typeof parsed === "object" && parsed !== null ? parsed : {};
  } catch {
    return {};
  }
}

/** Прогресс чеклиста (только клиент). */
export function getOnboardingProgress(): Partial<Record<OnboardingStep, boolean>> {
  if (typeof window === "undefined") return {};
  return safeParse(window.localStorage.getItem(STEPS_KEY));
}

/** Отметить шаг выполненным и разослать событие подписчикам. */
export function markOnboardingStep(step: OnboardingStep): void {
  if (typeof window === "undefined") return;
  const progress = getOnboardingProgress();
  if (progress[step]) return;
  progress[step] = true;
  window.localStorage.setItem(STEPS_KEY, JSON.stringify(progress));
  window.dispatchEvent(new CustomEvent(ONBOARDING_EVENT));
}

/** Чеклист скрыт пользователем (крестик). */
export function isChecklistDismissed(): boolean {
  if (typeof window === "undefined") return false;
  return window.localStorage.getItem(DISMISSED_KEY) === "1";
}

export function dismissChecklist(): void {
  if (typeof window === "undefined") return;
  window.localStorage.setItem(DISMISSED_KEY, "1");
  window.dispatchEvent(new CustomEvent(ONBOARDING_EVENT));
}

/** Вводный тур уже показывали/проходили. */
export function isTourCompleted(): boolean {
  if (typeof window === "undefined") return true;
  return window.localStorage.getItem(TOUR_DONE_KEY) === "1";
}

/** Завершение тура (в т.ч. пропуск): авто-запуск больше не покажется. */
export function markTourCompleted(): void {
  if (typeof window === "undefined") return;
  window.localStorage.setItem(TOUR_DONE_KEY, "1");
  markOnboardingStep("tour");
}

/** Сброс всего онбординга (используется в тестах/демо). */
export function resetOnboarding(): void {
  if (typeof window === "undefined") return;
  window.localStorage.removeItem(STEPS_KEY);
  window.localStorage.removeItem(DISMISSED_KEY);
  window.localStorage.removeItem(TOUR_DONE_KEY);
  window.dispatchEvent(new CustomEvent(ONBOARDING_EVENT));
}

/** Подписка на изменения прогресса; возвращает функцию отписки. */
export function subscribeOnboarding(listener: () => void): () => void {
  if (typeof window === "undefined") return () => {};
  window.addEventListener(ONBOARDING_EVENT, listener);
  window.addEventListener("storage", listener);
  return () => {
    window.removeEventListener(ONBOARDING_EVENT, listener);
    window.removeEventListener("storage", listener);
  };
}

export { ALL_STEPS };
