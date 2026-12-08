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

## What this repository contains now (hub content)

The GitHub plugin channel is size-limited, so this repo currently holds the documentation & configuration hub. The **full source tree (915 files / ~28 MB)** is pushed from the downloaded project archive — see below. `MANIFEST.md` lists every file of that clean tree plus the exclusion table.

Present in this repo already:

- `README.md`, `MANIFEST.md`
- root configs: `package.json`, `tsconfig.json`, `next.config.ts`, `tailwind.config.ts`, `postcss.config.mjs`, `eslint.config.mjs`, `components.json`, `prisma/schema.prisma`
- backend metadata: `mini-services/modulcontrol-backend/requirements.txt` (pinned versions), `mini-services/modulcontrol-backend/package.json`
- core docs: [`docs/architecture.md`](docs/architecture.md), [`docs/api.md`](docs/api.md), [`docs/database.md`](docs/database.md), [`docs/modules.md`](docs/modules.md), [`docs/security.md`](docs/security.md), [`docs/workflows.md`](docs/workflows.md)

## Pushing the full source code

**Important:** the sandbox-side git *history* contains blobs over GitHub's 100 MB hard limit (a ~404 MB demo DB snapshot and legacy backups). A plain full-history push **will be rejected** (`GH001: file exceeds 100 MB`). Push a **fresh single-commit history of the clean tree** instead (Option A). The sandbox repo itself is never rewritten.

### Option A — fresh single-commit history (recommended)

Run locally in the extracted `MODULCONTROL_FULL_PROJECT` project root:

```bash
cd <project-root>

# 1. Fresh history (works whether or not the archive carries .git)
if [ -d .git ]; then
  git checkout --orphan gh-clean
  git rm -r --cached . -q
else
  git init -b gh-clean
fi

# 2. Exclude heavy / runtime artifacts (matches MANIFEST.md exclusions)
cat >> .git/info/exclude <<'EOF'
mini-services/modulcontrol-backend/data-w12/
*.db
*.db-wal
*.db-shm
*.sqlite
*.dump
*.pdf
tool-results/
diagnostics/
*.tar
*.tar.gz
*.zip
*.gz
EOF

# 3. Stage the clean tree, then restore the hub files from GitHub
git add -A
git remote add origin https://github.com/sveshnikov38-arch/modulcontrol.git
git fetch origin
git checkout origin/main -- README.md MANIFEST.md
git add README.md MANIFEST.md
git commit -m "MODULCONTROL: full clean-tree snapshot (915 files, ~28 MB)"
git push origin gh-clean:main --force
```

(`--force` is expected: the fresh history intentionally replaces the hub-only commit on `main`.)

### Option B — keep milestone history, strip heavy blobs (optional)

```bash
git clone --no-local <path-to-downloaded-project> modulcontrol-history
cd modulcontrol-history
pip install git-filter-repo
git filter-repo --strip-blobs-bigger-than 90M
git remote add origin https://github.com/sveshnikov38-arch/modulcontrol.git
git push origin HEAD:main --force
```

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
