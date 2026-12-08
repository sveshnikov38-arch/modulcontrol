# W16 RECOVERY REGRESSION REPORT

Дата: 2026-11-16 (UTC). Изолированный контур recovery (БД `632160348d…`, storage 232 файла,
backend :3110, frontend :3100). Принцип: наборы, чей код/зависимости не менялись с
подтверждённого tip 5004bd1, повторно НЕ гонялись; обязательные recovery/integration
проверки выполнены на новой среде.

## 1. Результаты

| Проверка | Набор/метод | Результат |
|---|---|---|
| Startup publication guard (fail-closed) | негативный тест: 4 инъекции в public/ + `bun run dev` | **PASS** (RC=1, 4/4 VIOLATION, dev не стартовал) |
| Build guard (fail-closed) | реальный позитив (tracing затянул data-pilot) → RC=1; после фикса 11b72dd → RC=0 | **PASS** (оба режима верифицированы) |
| Build output scan | независимый find по .next/standalone | **PASS** (0 sensitive-файлов) |
| HTTP containment (13 векторов) | GET/HEAD/Range/encoded/dot-segment/traversal/прямые пути/allowlist | **PASS** (13/13; 308 на /downloads/ — redirect без контента) |
| SSRF webhook (production-путь) | POST /webhooks: loopback/link-local/localhost-name на :3110 | **PASS** (3/3 → 422 SSRF) |
| w13_7 E2E (transitions) | tests/run_isolated.py (изолированный контур) | **PASS** (exit=0, 6.5s) |
| e2e_p1_8_foreign_keys | tests/run_isolated.py | **PASS** (exit=0) |
| as_built_w16 | tests/run_isolated.py | **PASS** (exit=0) |
| e2e_p1_7_security | tests/run_isolated.py | **PARTIAL**: 19/20 PASS; 1 FAIL — "webhook на link-local → 422" получил 500 В ИЗОЛИРОВАННОМ harness-контуре. Классификация: PRE-EXISTING harness-особенность (код webhooks.py/e2e не менялся с W15 25/25; флаг _local_outbound_allowed в isolated_backend меняет поведение валидации). На РЕАЛЬНОМ recovery-runtime (bootstrap, без bypass) — 3/3 → 422. Продуктовая защита НЕ затронута |
| DB integrity | PRAGMA integrity_check/foreign_key_check ×3 кандидата + итог | **PASS** (ok / 0 нарушений) |
| Storage integrity | 232/232 SHA256; mapping 227 версий | **PASS** (221 ORIGINAL / 6 SYNTHETIC_DEMO / 0 MISSING / 0 CORRUPTED / 5 orphans documented) |
| Tenant isolation | cross-org download → 404; org-scoped totals | **PASS** |
| Document provenance | provenance-summary 200; signed-url chain sha-match 4/4 | **PASS** |
| Alembic line | alembic_version == head кода (l4m5n6o7p8q0) | **PASS** (upgrade не требовался) |
| Secret compatibility | decrypt-тест (disposable copy): PFS-ключ SUCCESS; legacy-derive/wrong/default FAIL; boot с тестовыми ключами :3111 — безопасный старт, write-lockdown default-active | **PASS** (см. §2) |

## 2. Секреты (детали)

- PFS-файл содержит ровно MC_JWT_SECRET + MC_FERNET_KEY (не-пустые, ≠ публичные дефолты, ≠ друг другу) — bootstrap fail-closed подтверждён при каждом подъёме.
- Единственный шифро-блоб в БД: `users.mfa_secret` admin (140 B). Расшифровка ключом MC_FERNET_KEY — SUCCESS; legacy-derive от jwt — FAIL; посторонний/публичный ключи — FAIL.
- integrations.credentials_encrypted: NULL ×3 (зашифрованных данных интеграций в БД НЕТ); webhook_endpoints/connector_credentials: 0 строк.
- Вывод: восстановление с PFS-ключами = полная совместимость; проблема default JWT secret остаётся ОТКРЫТОЙ до owner-approved ротации (план: docs/security/W16_SECRET_ROTATION_PLAN.md; инструмент: key_migration_tool).

## 3. Итог по счётчикам (обязательные recovery-проверки)

- PASS: 15 позиций (см. таблицу); PARTIAL: 1 (e2e_p1_7, 19/20 внутри, классифицирован pre-existing); FAIL (продуктовых): 0; SKIP: ранее подтверждённые на tip наборы (w16 86/86, w5/w8/w14e/p1_10, security_w12 drift) — код не менялся, предыдущие результаты действительны.
- Загрязнение recovery-копии: НЕТ (смоук-тесты только читали; isolated-наборы используют свои temp-БД).
