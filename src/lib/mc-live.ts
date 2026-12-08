/**
 * Realtime-подписка на доменные события через SSE (ТЗ 5.47, 8.13 «WebSocket / SSE»).
 *
 * P1-7: JWT не передаётся в query (утечка в access-логи/прокси). Клиент обменивает
 * JWT (в заголовке) на ОДНОРАЗОВЫЙ короткоживущий ticket (POST /api/mc/realtime/ticket)
 * и открывает EventSource на /api/mc/realtime/stream?ticket=...[&types=A,B]
 * (прокси src/app/api/mc/[...path]/route.ts отдаёт стрим без буферизации;
 *  префикс api/v1 добавляется прокси — в клиентском URL его НЕТ).
 *
 * Кадры backend:
 *   event: domain
 *   data: {"event_type":"QUOTE_UPDATED","entity_type":"quote","entity_id":"...","payload":{...}}
 *
 * Жизненный цикл соединения: backend держит поток максимум 300с и закрывает его
 * (кадр ": reconnect") — EventSource сообщает onerror, мы детерминированно
 * переподключаемся через 3с (с новым билетом — они одноразовые). Cleanup в useEffect return.
 */
"use client";

import { useEffect, useRef } from "react";

// Тот же ключ токена, что в src/lib/mc-api.ts (TOKEN_KEY не экспортируется наружу)
const TOKEN_KEY = "mc_access_token";
const STREAM_URL = "/api/mc/realtime/stream";
const TICKET_URL = "/api/mc/realtime/ticket";
const RECONNECT_DELAY_MS = 3000;

export interface DomainEvent {
  event_type: string;
  entity_type: string;
  entity_id: string;
  payload?: unknown;
}

export function useDomainEvents(
  onEvent: (e: DomainEvent) => void,
  types?: string[]
): void {
  // Держим свежий колбэк в ref: подписка не пересоздаётся при ре-рендере родителя.
  // Обновление — в effect, не во время рендера (react-hooks/refs).
  const handlerRef = useRef(onEvent);
  useEffect(() => {
    handlerRef.current = onEvent;
  }, [onEvent]);

  // Стабильный ключ фильтра типов: ["A","B"] → "A,B"
  const typesKey = types && types.length > 0 ? types.join(",") : "";

  useEffect(() => {
    let source: EventSource | null = null;
    let disposed = false;
    let reconnectTimer: ReturnType<typeof setTimeout> | null = null;

    const connect = async () => {
      if (disposed) return;
      let token = "";
      try {
        token = window.localStorage.getItem(TOKEN_KEY) ?? "";
      } catch {
        /* localStorage недоступен (приватный режим) — уйдём в reconnect */
      }
      if (!token) {
        // Токена ещё нет (логин в процессе / другая вкладка) — попробуем позже
        reconnectTimer = setTimeout(connect, RECONNECT_DELAY_MS);
        return;
      }
      // P1-7: JWT в query запрещён — обмен на одноразовый ticket (EventSource не умеет заголовки)
      let ticket = "";
      try {
        const resp = await fetch(TICKET_URL, { method: "POST", headers: { Authorization: `Bearer ${token}` } });
        const body = await resp.json();
        ticket = body?.data?.ticket ?? "";
      } catch {
        /* билет не выдан — уйдём в reconnect */
      }
      if (disposed) return;
      if (!ticket) {
        reconnectTimer = setTimeout(connect, RECONNECT_DELAY_MS);
        return;
      }
      const params = new URLSearchParams({ ticket });
      if (typesKey) params.set("types", typesKey);

      source = new EventSource(`${STREAM_URL}?${params.toString()}`);

      source.onmessage = (message: MessageEvent<string>) => {
        try {
          const parsed = JSON.parse(message.data) as DomainEvent;
          handlerRef.current(parsed);
        } catch {
          /* некорректный кадр — игнорируем, поток продолжает жить */
        }
      };

      source.onerror = () => {
        if (disposed) return;
        // EventSource сам ретраит, но при штатном закрытии потока backend'ом
        // (лимит 300с) и при ошибках сети переподключаемся детерминированно
        source?.close();
        source = null;
        reconnectTimer = setTimeout(connect, RECONNECT_DELAY_MS);
      };
    };

    connect();

    return () => {
      disposed = true;
      if (reconnectTimer) clearTimeout(reconnectTimer);
      reconnectTimer = null;
      source?.close();
      source = null;
    };
  }, [typesKey]);
}
