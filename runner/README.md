# CPG Runner (desktop app)

The desktop app that runs a tool on the visitor's own machine. It is an
Electron shell around two things: a Python sidecar that serves the local API and
drives Docker, and a renderer that reuses the portal's components.

## Run it in development

```bash
bun install                     # workspace root, once
bash runner/scripts/dev.sh      # or: bun run --cwd runner dev
```

That starts three processes:

| Process | What it does |
|---|---|
| vite (`127.0.0.1:5174`) | serves the renderer with hot reload |
| Electron | the window, pointed at vite |
| the sidecar | launched by Electron itself, on its own port, serving the API |

There is one origin for the UI: main's app server serves the built renderer
itself (in development the window loads vite, which is the same origin only for
the page). Every tool's API is proxied by that server under `/t/<tool id>/api/**`
to the tool's own sidecar, so the sidecars are API-only — no page, no assets.

A tool is therefore a route (`/t/<tool id>/tool`, `/t/<tool id>/run/<run id>`),
not an origin. Switching tools does not load a page: main sends
`runner:show-tool` and the router navigates, so the sidebar and the run settings
panel keep their state. A reload needs no lookup either — the tool id is in the
path, and the router's `beforeLoad` sets the API prefix before the page loads.
In development main passes its proxy origin as `?api=` so that prefix is
absolute (vite's page origin is not the API's); the renderer keeps it in session
storage, so a reload still reaches the API after `?api=` leaves the address bar.

State lives in `runner/.dev/userdata`, so a dev session never sees or touches the
tools installed in the real app (`~/Library/Application Support/cpg-runner`).
A dev session starts on the first-run screen: add a tool with its "Add tool
from file system" button or by dropping a `.cpgpack` on the window, or open a
pack at startup:

```bash
CPG_RUNNER_DEV_PACK=/path/to/tool.cpgpack bash runner/scripts/dev.sh
```

Useful overrides:

| Variable | Default | Meaning |
|---|---|---|
| `CPG_RUNNER_DEV_UI_PORT` | `5174` | vite port |
| `CPG_RUNNER_DEV_PACK` | unset | pack to import and open at startup |
| `CPG_RUNNER_PORTAL_URL` | `http://127.0.0.1:8000` | where the runtime image comes from |

Electron's binary is downloaded the first time (`bunx electron --version` does
it). The sidecar is assembled into `sidecar/build/cpg-runner-<platform>/` by
`sidecar/build-sidecar.sh`: a relocatable CPython from
[python-build-standalone](https://github.com/astral-sh/python-build-standalone)
with the sidecar's dependencies installed for that platform, and the sidecar's
own code copied in. Both are cached and the script is a no-op when nothing
changed.

The interpreter is pinned in `sidecar/python.lock` (release, version, and the
checksum of each platform's archive); the dependencies come from `sidecar/uv.lock`
via `uv export`. `uv pip install --python-platform` fetches each platform's
wheels, so **one host assembles the tree for every platform** — building the
macOS app for both architectures no longer needs two machines. The app starts
it as `python -I -m cpg_runner`: no install step at runtime, the host's Python
environment ignored, and the bytecode cache kept in the app's data directory
(`pycache/`) instead of the signed bundle.

## Layout

```
electron/          main.ts (window, pack import, one sidecar per tool) and preload.ts
renderer/          the UI: tool list, tool page, run page; `@` points at frontend/src
sidecar/           FastAPI app (cpg_runner/), build-sidecar.sh, python.lock, tests
runtime/           Dockerfile and build.sh for the shared runtime image
scripts/           dev.sh, build-apps.sh
```

The renderer deliberately reuses portal code — `ToolRunForm`, `StatusBadge`,
`RunTime`, `OutputAccordion`, `Common/Markdown`, `Common/CodeBlock` — so the two
stay one product. Anything the desktop app needs that the portal also has should
be fixed in `frontend/src`, not copied into `renderer/src`.

The run page's Results section is that rule at its most literal: the drawn
previews are the portal's `Render/FileRenderer`, which only asks its host where a
file's bytes come from. The runner answers with a `FileLoaderProvider` reading
`/runs/<id>/files/<index>`, so the portal's HTTP client and file ids stay out of
the desktop bundle. An output's type is the `target_type` of the tool target
that matched it — the runner records it with the file, so nothing guesses from
the name — and each viewer (csv, tsv, markdown, json, fasta, genbank, newick,
vega, html, images) is a lazy chunk, loaded only when a file of that type is
drawn.

## What a run leaves behind

Each run owns one folder in the output folder, `<output folder>/<tool>-<timestamp>/`,
and works inside its `.cpg_work/` (`work` and `tmp` bind-mounted there; each
chosen input file is mounted read-only as `/inputs/<name>` and linked into the
work folder as `<name>`, like the portal's sandbox — the user's own file, never
a copy. On Windows it is mounted as `/work/<name>` instead, with no link).
The folder keeps the run's provenance at its top level and what the tool
produced in `results/`, so it describes itself after the app is gone:

| Path | What it holds |
|---|---|
| `results/` | the files the tool's targets name |
| `README.md` | the run's name, date and CPUs, the results explanation, the reproduction steps, and the file list |
| `log.txt` | everything the run printed |
| `command.sh` | the command, runnable in the folder (it puts `./env` on `PATH` when `install.sh` made it) |
| `environment.yml` | the tool's conda environment, when it has one |
| `install.sh` | builds that environment as `./env` (`mamba`/`conda env create`) and runs the post-install step, which lives only here |

A run that fails or is cancelled gets the folder too, with its log, command and
a README that says what happened — that is the only place its output survives.

`Clean up work folder` (on by default) removes `.cpg_work` once the run
finishes; turn it off to inspect the inputs and leftovers, which the run page
then links as a work folder.

## Test and build

```bash
cd runner/sidecar && uv run pytest -q          # sidecar
bash runner/sidecar/build-sidecar.sh --target linux-x64 --smoke   # one platform's tree
cd runner && bunx tsc --noEmit -p tsconfig.json
bash runner/scripts/build-apps.sh mac-arm64    # needs signing secrets; --allow-unsigned for a local check
bash runner/scripts/check-release-version.sh runner-1.0.3   # release tag must equal package.json's version
bash runner/runtime/build.sh                   # Docker runtime images
```

A packaged app talks to the portal named by `CPG_RUNNER_DEFAULT_PORTAL_URL` at
build time (`bun run build:main` inlines it; the release workflow sets
`https://portal.cpg.unimelb.edu.au`). Unset, a local build falls back to
`http://localhost:8000`; `CPG_RUNNER_PORTAL_URL` at launch and a portal chosen
in Settings both override it.

`deployment.md` in the repository root covers the release artifacts, signing
secrets and the endpoints that serve them.
