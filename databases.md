# Reference databases

A reference database is a named data set a tool mounts at run time: a Kraken
index, an MLST scheme, a GISAID extract. Each database has a definition, an
install command and the variables that command needs, plus one or more
immutable versions.

The portal keeps its own installed copy of every version for portal runs. The
desktop runner keeps one store per machine, under `userData/databases`, shared
by every tool installed there.

The tool pack carries definitions only — never database bytes. So each machine
decides once per version what is installed, and installing or running a tool
needs no portal session.

## The whole picture

```mermaid
flowchart TB
    subgraph Portal
        api["Portal API + worker"]
        pg[("Postgres")]
        artifacts[("DATA_ARTIFACTS_PATH/version id")]
    end
    subgraph Computer["This computer"]
        pack["Tool pack (.cpgpack): tool, runner, environment_yml, data, readme"]
        app["Electron main + renderer"]
        sidecar["Sidecar, one process per tool"]
        store[("userData/databases")]
        docker["Tool runtime container"]
    end
    api --> pg
    api -->|"install command writes the version's bytes"| artifacts
    api -->|"GET /api/v1/tools/name/TOOL/runner-pack"| pack
    pack -->|"import rewrites refs/TOOLID.json"| app
    app -->|"spawns and proxies /t/TOOLID/api"| sidecar
    sidecar -->|"artifact keyed by sha256(name@version)"| store
    sidecar -->|"install and run containers"| docker
    docker -.->|"bind /data/MOUNT read-only"| store
```

The pack is the only thing that crosses between the two sides: the portal's
installed copy never travels to a machine. A machine's installs touch only its
own store, and since that store is machine-wide, two tools that mount the same
name and version share one set of bytes.

## Portal: databases, versions and attachments

`Database` is the logical database. Its fields are a build template:
`name` (unique), `description`, `install_command`, `size_bytes`,
`install_vars`, `versioning` and `update_interval_days`. `versioning` is
chosen when the database is created:

- **rolling** — the database has no upstream version. Every build is a dated
  snapshot, so a blank version label becomes the UTC timestamp
  `YYYYMMDD.HHMMSS` (`-2` appended on a same-second collision).
- **pinned** — the database names versions upstream (a dated tarball, a
  released assembly). Adding a version requires that label and may override
  the template's install command or variables for it.

`DatabaseVersion` is one immutable snapshot: `version`, `install_command`,
`install_vars`, `size_bytes`, `definition_hash`, `status`, `path`,
`installed_at`, `installed_size_bytes`, `content_sha256` and
`installation_log`, unique per `(database_id, version)`. Editing the database
template only affects future versions; an existing version keeps the command
and variables it was created with. The `definition_hash` identifies the build
definition, excluding secret defaults so rotating a credential does not change
it.

A version's install state lives on its row:

| Status | Meaning |
| --- | --- |
| `uninstalled` | Defined, no bytes on this portal. |
| `install_queued` | Handed to a worker. |
| `installing` | The install command is running. |
| `installed` | Published bytes and a manifest exist. |
| `failed` | The last install failed; the log says why. |

`ToolDatabase` attaches a database to one tool version under a mount name. The
key is `(tool_id, name)`, where `name` is the mount name the run sees
(`/data/<name>`). The row also holds `required` and `default_version_id`. The
attachment is to the database, not to a version: a newly installed version is
available immediately. `default_version_id = null` means the newest installed
version wins; a non-null value pins one version, and if that version is not
installed the database is unavailable rather than silently replaced.

## Portal: installing and choosing versions

Creating a version snapshots the template (or the overrides supplied with it)
and can queue its install in the same request. Installing writes the admin's
supplied values to an owner-only file on the shared artifact volume; only that
path travels through the task broker, and the worker deletes the file after
reading it. Secret defaults stay in the database for the installer, but API
responses replace them with `default_set`.

The install command runs with:

- `CPG_DATA_DIR` — the staging directory the command must populate.
- `CPG_DATA_CONFIG` — a writable scratch directory.
- `CPG_DATA_NAME` and `CPG_DATA_VERSION` — the database name and version.
- One environment variable per install variable. A value supplied for this
  install wins, then the worker's environment, then the version's default. A
  missing required value fails the install.

A successful install is published atomically to
`DATA_ARTIFACTS_PATH/<version id>` with a `manifest.json`; a failed install
leaves the previous artifact and no partial tree. Secret values are scrubbed
from the log.

Runs resolve one installed version per attachment:

1. A pinned `default_version_id`, if set and installed.
2. Otherwise the most recently installed version.

A run may request a specific version per mount (`data: [{name, version_id}` or
`{name, version}]`). The version must belong to the attached database and must
be installed; an unknown mount, a foreign version or an uninstalled required
version fails the run instead of falling back. A required mount with nothing
installed raises `DataNotInstalled`; an optional one is skipped. Each run
records what it mounted — `name`, `version_id`, `version`, container `path`
and `content_sha256` — and the container gets each at `/data/<name>`,
read-only.

Administrators manage the lifecycle as follows:

- **Uninstall a version** removes its bytes. A pinned version keeps its
  definition and can be installed again; a rolling version is a dated snapshot,
  so it is deleted outright and the next update creates a new one. Attachments
  stay, and runs that need a version are refused until one is installed.
- **Delete a version** is allowed only when it is not installed, not being
  installed and not pinned as a tool's default.
- **Delete a database** is allowed only when no tool attaches it and none of
  its versions is installed or busy.
- `update_interval_days` only drives a stale indicator in the portal; a stale
  database is never reinstalled automatically.

## The pack: definitions, not bytes

`GET /api/v1/tools/name/{tool_name}/runner-pack` returns the tool configuration plus a
`data` list. Each entry has exactly this shape:

```json
{
  "mount_name": "kraken",
  "required": true,
  "default_version": "2026-01-15",
  "database": {
    "name": "kraken-db",
    "description": "Standard Kraken 2 index",
    "versioning": "pinned",
    "install_command": "...",
    "size_bytes": 123456789,
    "install_vars": []
  },
  "versions": [
    {
      "version": "2026-01-15",
      "install_command": "...",
      "install_vars": [],
      "size_bytes": 123456789
    }
  ]
}
```

A **rolling** database carries `"versions": []` and `"default_version": null`:
its portal snapshots are artifacts, not installable definitions, so the runner
fetches current data and dates it locally instead.

`install_vars` entries are public install variable specs: a secret default is
replaced by `default_set`, never sent. A pack never contains bytes, artifact
paths, version ids or install state. A tool without database attachments
carries `"data": []`; older sidecars ignore the key.

## Desktop runner: one shared store

```text
userData/databases/
├── .install.lock              one machine-wide install lock
├── refs/
│   └── <toolId>.json          versions this tool may mount, defaults, local flags
└── artifacts/
    ├── <sha256(name@version)[:16]>/
    │   ├── manifest.json
    │   └── ... installed bytes
    ├── <hash>.install.log     tail of the last install's output
    └── <hash>.failed.json     last failure for that version
```

The key is `name@version`. The directory is the first 16 hex characters of
that key's SHA-256, so every tool that mounts the version shares the bytes;
each tool's ref file records what it mounts and which entry is its default.
`local: true` marks a dated version this machine installed from a fresh fetch
(the pack only knows versions the portal published).

A version is `installed` when its manifest exists, `failed` when only a
failure file exists, `uninstalled` otherwise, and `installing` while its
command runs. Install state is derived from the store, never stored in the
portal.

## Desktop runner: sync, install, mount

**Import and sync.** Importing a pack rewrites `refs/<toolId>.json` from its
`data` entries. A version the machine already had keeps the user's default
choice; `required` and the definition follow the pack, so a tool update can
change them. A key the pack no longer lists is dropped and its bytes are
collected by GC. Locally installed dated versions survive a sync while their
mount is still attached.

**Installing.** Installing an already-complete version reuses its bytes. A
new install holds `.install.lock` (another tool may finish the same key while
this one waits), runs the version's command in a container with `/data`
bound to a staging tree and `/config` to a scratch directory, network enabled
and an owner-only `--env-file`, then writes `manifest.json` and publishes with
a rename that keeps the old artifact until the new one is in place. A failure
writes `<hash>.failed.json` and leaves the previous install untouched. A
database failing never fails the tool install: required entries install by
default, optional ones when selected, and the Databases panel is where a
failure is retried.

**rolling vs pinned.**

- A **pinned** install runs the named version's command and publishes those
  exact bytes under `name@version`.
- A **rolling** install always fetches current data and becomes a new local
  version dated at install time (`YYYYMMDD.HHMMSS`, incremented on collision).
  The old versions stay installed and attached; the new one becomes the
  mount's default only after it publishes, so a failed fetch changes nothing.
  The pack carries no rolling versions at all; until the first local install
  the runner offers one "update to latest" prompt per mount.

**Updating.** Updating with `create_new: false` re-installs the same
`name@version` in place, replacing shared bytes for every tool that mounts it.
With `create_new: true` it creates another local version — a dated snapshot
for a rolling database, a named one for a pinned database — and makes it the
default after publish.

**Mounting.** `POST /api/runs` takes `databases: {mount: key}`. A requested
key must be an installed version of that mount; an unknown mount or an
uninstalled key fails the run loudly. Other mounts use their default installed
version, else the first installed one. Installed databases are bound
read-only at `/data/<mount>`.

**Other operations.** `POST /api/data/{key}/default` makes one version the
mount's default. `DELETE /api/data/{key}` deletes the bytes only when no other
tool's ref lists the key. A pinned version keeps its entry as `uninstalled` so
it can be installed again; a rolling database's dated local snapshot is removed
from the ref outright, and the pack's prompt returns as the fresh "install
current data" action. GC removes artifacts no ref mentions, along with staging,
config, env and trash leftovers of interrupted installs and failure files for
versions nothing references. A mount marked `required` with no installed
version is reported in `required_missing` and blocks runs. The local API
exposes this as `GET /api/data -> {databases, required_missing}`, with each
view carrying its key, mount, defaults, definition, status, install state and
error.

## Key rules

- Identity is `name@version`. Byte directories are
  `sha256(name@version)[:16]`, shared across tools.
- A database's definition is editable; every version is immutable.
- A rolling database's label is the build date; a pinned database's label is
  its upstream name. A rolling install on the runner is always a new dated
  snapshot; a pinned install reproduces the named version.
- A mount's default is one version. `default_version_id = null` on the portal
  and the newest installed version otherwise; the runner keeps one default per
  mount in its ref file.
- A tool that mounts two or more databases must address them by name with
  `databases['name']`; `database` is only valid for a single mount, and a
  command that uses it is rejected when the tool is saved (create, update or
  attach), not when a user tries to run it.
- Unknown, foreign or uninstalled version selections fail; nothing silently
  falls back to another version.
- Required mounts without an installed version block runs and appear in
  `required_missing`.
- Artifacts are per version, refs are per tool, installs are machine-wide, and
  uninstall only removes bytes no ref mentions.

## Where the code is

| Concept | Code |
| --- | --- |
| Models | `backend/app/models.py` — `Database`, `DatabaseVersion`, `ToolDatabase`, `Versioning`, `InstallVar` |
| Portal routes | `backend/app/api/routes/databases.py` — create/update database, add version, queue install, uninstall, delete |
| Portal install and selection | `backend/app/databases.py` — `install_version`, `resolved_version`, `resolve_run_data`, `mounts_for_run` |
| Portal run command | `backend/app/run_spec.py` — `database` / `databases` template values |
| Pack | `backend/app/api/routes/tools.py` — `_pack_data`, `download_runner_pack` |
| Runner store | `runner/sidecar/cpg_runner/databases.py` — `DatabaseStore`, `gc_databases`, `mount_plan` |
| Runner installer | `runner/sidecar/cpg_runner/installer.py` |
| Runner runs | `runner/sidecar/cpg_runner/runs.py`; `runner/sidecar/cpg_runner/docker_args.py` — `build_run_args`, `build_data_install_args` |
| Local API | `runner/sidecar/cpg_runner/api.py` — `/api/data*`, `/api/install`, `/api/runs` |
| App import | `runner/electron/main.ts` |
