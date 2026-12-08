# W16.5 P1-7 RESOLUTION (§3)

Дата: 2026-11-17 (UTC). Направление 3 W16.5-OWNER-GATE: разбор единственного
PARTIAL из W16 (e2e_p1_7_security в isolated harness: 500 вместо ожидаемого 422
на link-local SSRF-пробе).
Коммит направления: `0a1bdc3` (ветка `w16-5-owner-gate` от recovery tip `a92f429`).

## 1. Воспроизведение и диагноз

| Шаг | Результат |
|---|---|
| Точный код (a92f429) + свежая среда, `tests/run_isolated.py tests/e2e_p1_7_security.py` | **26/26 PASS (exit=0, 55.0s)** — включая все 3 SSRF-пробы → 422 с «SSRF» в сообщении |
| Анализ кода `app/services/webhooks.py::validate_url` + `app/api/v1/integrations.py::create_webhook_endpoint` | путь 500 в коде ОТСУТСТВУЕТ: для link-local (169.254.169.254) при `MC_ALLOW_LOCAL_OUTBOUND` не заданном — `ip_address().is_link_local` → немедленный возврат SSRF-сообщения → ValidationFailed → 422; исключения из `getaddrinfo`/`ipaddress` перехватываются |
| Единственный известный механизм изменения поведения SSRF-валидации | флаг `MC_ALLOW_LOCAL_OUTBOUND` (W15-E test-bypass): при утечке в env боевого процесса защита create-пути отключается |
| Артефакты W16-прогона с 500 | утеряны при сбросе среды песочницы (сессия W16 выполнялась в /tmp-дереве, уничтоженном reset); сохранённый лог `test-e2e_p1_7_security.log` содержит только отказанный ПРЯМОЙ запуск (MC_SMOKE_BASE не задан) — точная трасса 500 недоступна → точная причина W16-500 классифицируется UNKNOWN (сессия-специфичное состояние harness) |

Вывод: продуктовая защита НЕ затронута (код не менялся с W15 25/25);
PARTIAL был harness/environment-специфичным и на восстановленной среде
не воспроизводится.

## 2. Хардинги, устраняющие класс проблемы (коммит 0a1bdc3)

1. **Продуктовый (app-слой)**: `_local_outbound_allowed()` теперь СТРУКТУРНО
   запрещает bypass в production — `MC_ALLOW_LOCAL_OUTBOUND=1` игнорируется при
   `settings.environment == "production"` с warning в лог
   (`ssrf_local_outbound_bypass_ignored_in_production`); при недоступности
   конфигурации — fail-closed (False). SSRF-семантика защиты НЕ ослаблена —
   наоборот, закрыт класс утечки env-флага в боевой контур.
2. **Harness**: `tests/run_isolated.py` больше не транслирует
   `MC_ALLOW_LOCAL_OUTBOUND` из родительской оболочки в env детей (pop, в одном
   ряду с MODULCONTROL_LIVE_MODE). Тест, которому bypass нужен, выставляет его
   явНО сам (w15_block_integrations.py — поведение сохранено).

Unit-проверка (единственный источник истины — выполнена):
`flag=1, dev → True`; `flag=1, production → False (+warning)`; `no flag → False`.

## 3. Тесты после изменения (затронутые наборы)

| Набор | Результат |
|---|---|
| tests/e2e_p1_7_security.py (run_isolated) | **PASSED (exit=0, 79.7s)** — 26/26, включая SSRF 3/3 → 422 |
| tests/w15_block_integrations.py (run_isolated) | **PASSED (exit=0, 158.6s)** — bypass по-прежнему работает там, где задан явно (non-production) |
| SSRF на восстановленном runtime (production-путь, bootstrap-конфигурация без bypass, disposable workspace-копия БД) | **3/3 → 422** (loopback / link-local / localhost-name), см. также W16_5_FINAL_REPORT.md §4 |

## 4. Ограничения

- Точная трассировка W16-500 (стек) недоступна (артефакты уничтожены сбросом
  среды) — зафиксировано честно как UNKNOWN для точной причины и как
  VERIFIED для нереproduucibility на текущем коде/среде.
- Цель «20/20 без изменения security semantics» достигнута с превышением:
  фактический счётчик набора — 26 проверок, все PASS; семантика защиты
  усилена production-запретом bypass.
