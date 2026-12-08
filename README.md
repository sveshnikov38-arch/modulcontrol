# MODULCONTROL

Construction-industry project management platform: the full commercial lifecycle — **lead → client → RFQ → quote → contract → project → procurement / supply → execution → as-built → closure** — built around a governed single source of truth (Project Truth), a strict financial canon and permission-gated state machines.

> The product, docs and domain model are in Russian; code identifiers are English.

## System contours

| Contour | Stack | Port | Role |
|---|---|---|---|
| Landing + SPA | Next.js 16 (App Router), React 19, TypeScript 5, Tailwind 4, shadcn/ui | :3000 | Public landing + working demo UI; `/api/mc/**` server proxy → backend |
| Demo backend | FastAPI, SQLAlchemy 2 (aiosqlite), Alembic | :3014 | Disposable demo contour; lifecycle strictly via **DEMO-GATE** (`scripts/start_demo.sh`: PY-ENV → CHECK → LOCK → RESET → SEED → START → HEALTHY) |
| Governed runtime | same backend, production image | :3010 | **WRITE_LOCKDOWN ACTIVE** — production evidence, read-only by design (DB baseline SHA256 `632160348d766f70…`) |

Architecture in depth: [docs/architecture.md](docs/architecture.md) (components, layers, ADR-001…006).

## Verified status (full working-lifecycle E2E re-test, 12.2026)

- **phase_v3 battery: 22/22 PASS** — idempotent lead→client conversion (WON), quote approval lanes (≥25% auto / 10–25% MANAGER / <10% Margin Guard + override → `APPROVED_WITH_EXCEPTION`), contract `SIGNED→ACTIVE` auto-creates the project, closure gates (documents / CRITICAL issues) with override → `COMPLETED_WITH_EXCEPTION`, document & issue gates, search
- Three-dimensional workflow semantics clarified and verified: `workflow_status` / `margin_guard_status` / `override_status` are independent dimensions, not a regression
- UI golden path browser-verified (landing → CTA → dashboard → projects), mobile 390px — no horizontal overflow
- Rate limiting (10×401 → 429), SSE realtime tickets, RBAC (~165 permissions), org tenant guard — all verified
- Fix milestone: commit `64c7f6c` **E2E-AUDIT-FIXES** — 8 UX/policy refinements, zero behavior removed, all gates/FSM semantics preserved

## Repository contents — full mirror (12.2026)

This repository is now a **complete mirror of the project's clean tree**. Commit `810e88f` — fast-forwarded on top of the preserved hub commits — carries **917 files**: every file of the 915-file working tree enumerated in [`MANIFEST.md`](MANIFEST.md), plus this README and the manifest itself. All 915 mirrored files were verified byte-for-byte against the source working tree (git blob SHA comparison: **0 mismatches**).

Excluded by design (see the MANIFEST exclusion table): runtime databases, archives, PDFs, `tool-results/`, `diagnostics/` — reproducible or local-only artifacts. The governed runtime contour (:3010) and its data were never touched.

Highlights of what is now on `main`:

- full frontend: `src/` (Next.js 16 App Router, all views and components), root configs, `prisma/schema.prisma`
- full backend: `mini-services/modulcontrol-backend/app/` (34 API routers, core, events, schemas), Alembic `migrations/versions/`, operational `scripts/` (DEMO-GATE, backup/restore, security tooling), backend tests
- complete docs corpus: `docs/` (architecture, api, database, modules, security, workflows + wave/audit/pilot reports), ADRs, acceptance registries

## Core documentation index

| Doc | Contents |
|---|---|
| [docs/architecture.md](docs/architecture.md) | components, backend layers (modular monolith), ADRs, cross-cutting contours (Truth / financial canon / workflows) |
| [docs/api.md](docs/api.md) | `/api/v1` surface (324+ paths), unified `{data, meta}` / `{error}` envelope, 202 job pattern, idempotency, pagination |
| [docs/database.md](docs/database.md) | 14 table groups, Alembic-only schema changes, constraints/indices, soft delete |
| [docs/modules.md](docs/modules.md) | map of 34 API routers by business area |
| [docs/security.md](docs/security.md) | auth (bcrypt / MFA TOTP / API keys), RBAC+ABAC+ACL, tenant isolation, encryption, audit, backup/DR |
| [docs/workflows.md](docs/workflows.md) | 17 entity state machines, edge-permissions, endpoint-only transitions |

## Stack summary

- **Frontend**: Next.js 16 App Router, React 19, TypeScript 5, Tailwind CSS 4, shadcn/ui (New York), TanStack Query/Table, Zustand, Framer Motion
- **Backend**: FastAPI, SQLAlchemy 2 async (aiosqlite / asyncpg), Alembic, Pydantic v2, JWT + refresh rotation, Fernet vault, outbox events
- **Data**: SQLite today → PostgreSQL target (ADR-001); document storage: private dir + S3 interface (ADR-005)
- **Ops**: Caddy edge proxy, structured JSON logs with `X-Request-ID`, `/live` `/ready` `/health` `/metrics`, daily full backups + offsite
