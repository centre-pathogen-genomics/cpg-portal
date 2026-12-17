# AGENTS.md

Instructions for coding agents working in this repository. `development.md` and
`deployment.md` remain the human-facing sources; when a README disagrees with
this file or `development.md`, treat the README as stale.

## What this is

**CPG Portal** — a data-driven task platform. Tools (tasks) are configured,
stored and run through the API; the frontend renders forms, logs and results
from the tool metadata. Runs execute in an Apptainer sandbox on a Taskiq worker.

Monorepo layout:

| Path | What | Stack |
| --- | --- | --- |
| `backend/` | API, worker, scheduler, sandbox, migrations | Python 3.14, FastAPI, SQLModel, Alembic, Taskiq (NATS broker + Redis results), Apptainer |
| `frontend/` | Web portal | React 19, Vite 8, TanStack Router/Query/Table, Tailwind v4, shadcn/ui, bun |
| `runner/` | Desktop app for running one tool locally | Electron + TS, Python FastAPI sidecar, bundled Linux runtime (Lima / WSL / bubblewrap) |
| `scripts/` | Root dev/CI helpers (`generate-client.sh`, `test.sh`, …) | bash / Python |
| `compose*.yml` | Dev and deployment stacks | Docker Compose |

The FastAPI/SQLModel skills in `.agents/skills/` (symlinks, need `uv sync`)
carry the framework guidance; load `skill://fastapi` and `skill://sqlmodel`
when your harness supports skills. This file only adds repo-specific rules.

## Toolchain

- Python **3.14** (`uv`, workspace root owns the lock; `backend/` is the member).
- **bun** 1.3.x; workspace members `frontend`, `runner` (`bun.lock` at root).
- Docker Compose v2 (`docker compose`, not `docker-compose`).
- `prek` runs the pre-commit hooks (`uv run prek …`).

`.env` is committed with local defaults and `changethis` placeholders. Compose
and tests depend on it; never add real secrets, never print values.

## Commands

### Whole stack

```bash
docker compose watch            # dev stack: reload, mailcatcher, traefik, playwright
```

Dev URLs: frontend `:5173`, API `:8000` (`/docs`, `/redoc`), Adminer `:8080`,
Traefik UI `:8090`, MailCatcher `:1080`, Playwright report `:9323`.
Postgres `5432`, Redis `6379`, NATS `4222/8222`.

The first start builds the sandbox image and runs `prestart` (DB wait →
`alembic upgrade head` → `initial_data.py`, which seeds the superuser and a
"Sleep" example tool).

### Backend — run every command from `backend/`

CWD matters: `Settings` loads `../.env`, `alembic.ini` is CWD-relative, and
tests import `app`/`tests` as top-level packages.

```bash
cd backend
uv sync                                              # from repo root: uv sync --package app
uv run fastapi dev app/main.py                       # dev API
uv run pytest                                        # tests (own _test DB)
uv run bash scripts/tests-start.sh                   # wait for DB + coverage run
bash scripts/lint.sh                                 # mypy app; ty check app; ruff check; ruff format --check
bash scripts/format.sh                               # ruff fix + format
uv run alembic revision --autogenerate -m "message"  # then review the file
uv run alembic upgrade head
```

Worker (needs Postgres + NATS + Redis, and the sandbox image):

```bash
cd backend
uv run taskiq worker app.tkq:broker app.tasks --max-async-tasks 5
```

### Frontend

```bash
bun install                     # repo root; workspaces
bun run dev                     # frontend Vite on :5173
cd frontend
bun run build                   # tsc (src only) + vite build
bun run lint                    # biome check --write --unsafe (MUTATES files)
bunx tsc -p tsconfig.json --noEmit   # full typecheck, includes tests
bun run test                    # Playwright E2E
```

There is no unit-test runner in the frontend — Playwright only.

### Runner

```bash
bun install
bash runner/scripts/dev.sh                    # builds sidecar if stale, Vite :5174, Electron
bun run --cwd runner build                    # renderer/dist + dist/electron
bun run --cwd runner package                  # electron-builder
bash runner/scripts/build-apps.sh [--unsigned] [platform]
cd runner/sidecar && uv run pytest -q         # sidecar tests
cd runner && bunx tsc --noEmit -p tsconfig.json
```

### Regenerate the API client

Any change to backend routes/schemas requires:

```bash
bash scripts/generate-client.sh
```

It exports `app.main`'s OpenAPI to `frontend/openapi.json`, runs `openapi-ts`,
then lints. Commit the resulting `frontend/src/client/**`. Pre-commit
(`generate-frontend-sdk`) and CI regenerate it; a stale client fails PRs.

### Pre-commit

```bash
uv run prek install -f
uv run prek run --all-files
```

Hooks auto-fix (ruff, biome, EOF, generated SDK, release notes) — re-stage and
re-run after they modify files.

## Backend conventions

**Routes.** Every module declares `router = PermissionAPIRouter(resource="<name>")`.
GET/POST/PUT/PATCH/DELETE map to `read/create/update/update/delete`; override
with `action=`, or drop the permission dependency with `public=True` (auth is
still whatever the handler declares). Register in `app/api/main.py` with **both**
`prefix` and `tags` — the OpenAPI unique-id generator reads `route.tags[0]`, so
an untagged router breaks client generation. The first docstring paragraph
becomes the permission description shown in RBAC.

**Models/schemas.** All ORM models and API schemas live in `app/models.py`
(one module, deliberately). Layering: `XBase` → `XCreate`/`XUpdate` →
`X(table=True)` → `XPublic`/`XsPublic`. UUID PKs, `StrEnum` enums, JSONB via
`sa.Column(JSON)`, naive-UTC timestamps. Relationships use
`Relationship(back_populates=...)`; cascades are explicit.

**Migrations.** Autogenerate is a draft. Native enums, partial indexes and data
backfills must be hand-written. Keep a single Alembic head. `alembic` is
excluded from mypy/ruff.

**DI.** Routes take `SessionDep`, `CurrentUser`, `CurrentUserOrAnonymous`,
`FileDep` from `app/api/deps.py`; do not construct sessions. Config is the
`Settings` singleton in `app/core/config.py`.

**Worker tasks.** `@broker.task` in `app/tasks.py`; atomic claim via
`UPDATE … WHERE status='pending'`; call `record_run` on terminal status and
`dispatch_pending_runs` when resources free up. New task modules must be
imported by the worker CLI (`app.tasks` is the discovery module).

**RBAC is synced destructively at startup.** Permissions not registered by
imported routes are deleted, and the default role's set is replaced. A renamed
or removed route requires updating `DEFAULT_ROLE_PERMISSIONS`.

**Shared pure modules.** `app/run_spec.py`, `app/core/file_types.py` and
`app/sandbox.py` are imported by `runner/sidecar`. Keep them free of FastAPI,
SQLModel, settings and DB imports.

**Errors.** `HTTPException` with explicit status codes; don't invent response
shapes. Trailing slashes are exact (`redirect_slashes=False`). Note
`routes/files.py` has `@router.post("{id}/save")` without a leading slash — its
real path is `/api/v1/files{id}/save`; don't "fix" it casually, the generated
client depends on it.

## Frontend conventions

- **Routes are files** under `src/routes/`. `src/routeTree.gen.ts` is generated
  by the TanStack plugin — never edit it. Authenticated pages nest under
  `_layout`; `_layout.tsx` guards all paths except `/` and `/tools/*`. Add
  sidebar entries manually in `components/Common/SidebarItems.tsx`.
- **`src/client/**` is generated** (`@hey-api/openapi-ts`) — never hand-edit.
  Use the generated React Query helpers (`readToolByNameOptions`,
  `installToolMutation`, `…QueryKey`) for data fetching; use generated service
  classes for imperative calls.
- **Styling**: Tailwind v4 utilities + CSS-variable design tokens in
  `src/index.css`; shadcn/ui primitives in `components/ui` (`cva` + `cn()`).
  No CSS modules, no global state library — TanStack Query for server state,
  `useState`/context otherwise.
- **Forms**: react-hook-form + zod resolver + shadcn `Form*` components.
- **Naming**: PascalCase component files and domain folders, kebab-case UI
  primitives, `useX.ts` hooks. `@/*` aliases `src/*`.
- **No Vite dev proxy**: the app calls `VITE_API_URL` directly, so backend CORS
  must include `http://localhost:5173`. All `VITE_*` values are baked at build
  time.
- `bun run lint` rewrites files; `components/ui/**`, `src/client/**` and
  `routeTree.gen.ts` are excluded.

## Runner conventions

Layers: Electron main (`electron/main.ts`) owns the window, a same-origin
HTTP/WS proxy, and one Python sidecar per installed tool; the preload bridge
exposes `window.cpgRunner`; the renderer reuses portal components via the `@`
alias into `frontend/src`. The sidecar (`sidecar/cpg_runner/`) binds loopback
only, requires `X-CPG-Token` on every request, and prints
`CPG_RUNNER_READY {"port":N}` on stdout. The IPC surface in
`electron/preload.ts` and `renderer/src/types.d.ts` is hand-maintained on both
sides — change them together.

The `.cpgpack` file is a **single JSON document**, not an archive. Tool
identity is name+version: importing replaces the same name+version. The
sidecar must stay a **one-folder** PyInstaller build (one-file unpacking costs
10–15 s per launch). Tools run without Docker: a Lima VM (macOS), a WSL
distro (Windows) or the host (Linux) runs them under bubblewrap in the
`runner/runtime` root filesystem; the rootfs checksum in the pack is the cache
key. `sidecar/cpg_runner/runtime.py` (transports) and `sandbox.py` (bwrap
argv) own that boundary.

## Testing

- **Backend**: `backend/tests/` (~230 tests). The suite creates and migrates
  its own `app_test` database (session-scoped autouse fixtures) and runs with
  `TOTAL_CPUS=1000` and open registration. There is **no per-test rollback** —
  use unique random names and clean up; never point tests at the dev DB. Tests
  that use the `client` fixture start Taskiq/WebSocket services, so NATS and
  Redis must be reachable. CI enforces ≥90% coverage.
- **Frontend**: Playwright E2E in `frontend/tests/`; the setup project logs in
  as the superuser from `.env`.
- **Runner**: pytest for the sidecar only; no Electron/renderer unit tests.
- New tests must catch real regressions, not echo implementation details.

## Gotchas

- **Python 3.14 syntax is required** (e.g. `except A, B:` without parentheses in
  `api/deps.py`). Older interpreters fail to parse the backend.
- **Locks**: root `uv.lock` and `bun.lock` are authoritative.
  `backend/uv.lock` is a stale template artifact — do not edit or trust it.
- **Generated/never-hand-edit**: `frontend/src/client/**`,
  `frontend/openapi.json` (ignored), `frontend/src/routeTree.gen.ts`,
  `backend/app/email-templates/build/*.html` (exported from `src/*.mjml`).
- **Sandbox**: `SANDBOX_ENABLED=true` by default; the worker is privileged and
  needs the Apptainer image, cgroup readiness and (for `internet`) network
  readiness. Rebuild after editing `backend/container/runtime.def`. Use
  `SANDBOX_ENABLED=false` only for local runs without the stack.
- **Frontend `src/client` + backend routes are coupled**: adding an endpoint
  without tags breaks OpenAPI generation.
- **Copier scaffolding is dead**: do not run `copier copy/update`; `.env` is
  hand-maintained.
- **Deploy workflow drift**: `deploy-staging.yml` / `deploy-production.yml`
  invoke `docker-compose.yml`, which does not exist; actual stacks are
  `compose.yml` (dev + override) and `docker-compose.httpOnly.yml` (+ its
  traefik file). `release-notes.md` is also absent while
  `latest-changes.yml` / the `add-release-date` hook reference it.
- **Contributions**: non-org PRs may not modify `pyproject.toml` or `uv.lock`
  (enforced by `guard-dependencies.yml`); every PR needs one of the labels in
  `labeler.yml`. AI-generated PR text is explicitly unwelcome — write your own.

## Before you finish

- Backend change: `cd backend && bash scripts/lint.sh && uv run pytest`.
- Any backend route/schema change: `bash scripts/generate-client.sh` and commit
  `frontend/src/client/**`.
- Frontend change: `cd frontend && bun run lint && bun run build`, plus the
  relevant Playwright spec.
- Runner change: `cd runner && bunx tsc --noEmit -p tsconfig.json`, sidecar
  `pytest` when touching `sidecar/`, and a dev-run sanity check for
  Electron/main changes.
- Stage and run `uv run prek run --all-files` once at the end.
