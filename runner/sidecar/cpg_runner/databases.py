"""Reference databases: one shared store of installed bytes per machine.

A tool's pack carries database *definitions* only. The bytes live once per
machine, keyed by ``sha256(name@version)[:16]``, and every tool that mounts the
same version shares them. Each tool keeps its own reference file under
``refs/<toolId>.json``: which versions it may mount, which one is its default,
and whether that version is installed. The shared artifact store is where the
install commands actually write.

The runner maps the portal model onto this store:

* a ``pinned`` database names its versions upstream, so each version in the
  pack is installed exactly as named;
* a ``rolling`` database has no upstream version, so every install fetches
  today's data and becomes a new dated local version, keeping the old one.
"""

import hashlib
import json
import os
import shutil
import sys
import tempfile
import uuid
from collections import deque
from collections.abc import Callable, Iterable, Mapping
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from .docker_args import build_data_install_args
from .docker_cli import Docker
from .filelock import exclusive_lock

ARTIFACTS_DIR = "artifacts"
REFS_DIR = "refs"
INSTALL_LOCK = ".install.lock"
MANIFEST_NAME = "manifest.json"
FAILURE_SUFFIX = ".failed.json"
INSTALL_LOG_SUFFIX = ".install.log"
STAGING_PREFIX = ".staging-"
CONFIG_PREFIX = ".config-"
ENV_PREFIX = ".env-"
TRASH_PREFIX = ".trash-"
DATA_MOUNT_ROOT = "/data"
# Lines kept so a failed install can say why it failed.
FAILURE_TAIL_LINES = 20
# Lines kept in the per-version install log the panel shows on demand.
INSTALL_LOG_LINES = 200


class DatabaseError(Exception):
    """A database could not be installed."""


class InstallCancelled(Exception):
    """Raised inside a database install once the user cancels it."""


class DatabaseBusy(DatabaseError):
    """Another install holds the shared lock."""


class InstallVarSpec(BaseModel):
    """One value the install command receives in its environment."""

    name: str
    description: str | None = None
    secret: bool = False
    required: bool = True
    default: str | None = None
    # The portal stores a secret default but never sends it; a `default_set`
    # value still has to be supplied here.
    default_set: bool = False


class DatabaseDefinition(BaseModel):
    """The logical database a pack attaches, without any of its bytes."""

    name: str
    description: str | None = None
    versioning: Literal["rolling", "pinned"] = "rolling"
    install_command: str
    size_bytes: int | None = None
    install_vars: list[InstallVarSpec] = Field(default_factory=list)


class VersionDefinition(BaseModel):
    """One version the pack offers, snapshotting the template when needed."""

    version: str
    install_command: str | None = None
    install_vars: list[InstallVarSpec] | None = None
    size_bytes: int | None = None


class PackDatabase(BaseModel):
    """One mounted database as the tool's pack carries it."""

    mount_name: str
    required: bool = True
    # The version label a run uses by default; blank on an older pack.
    default_version: str | None = None
    database: DatabaseDefinition
    versions: list[VersionDefinition] = Field(default_factory=list)


class DatabaseSpec(BaseModel):
    """One installable version in a tool's reference file.

    ``local`` marks a version this machine installed from a fresh fetch; the
    pack only knows the versions the portal published, so local versions are
    kept across pack syncs while the mount is still attached.
    """

    mount_name: str
    required: bool = True
    is_default: bool = True
    local: bool = False
    database: DatabaseDefinition
    version: str
    install_command: str
    install_vars: list[InstallVarSpec] = Field(default_factory=list)
    size_bytes: int | None = None


class DatabaseView(DatabaseSpec):
    key: str
    status: Literal["installed", "installing", "uninstalled", "failed"]
    installed_at: str | None = None
    installed_size_bytes: int | None = None
    error: str | None = None
    installation_log: str | None = None
    # Tool ids whose refs list this same version. The bytes are shared, so an
    # uninstall removes them for those tools too.
    shared_with: list[str] = Field(default_factory=list)


class MountPlan(BaseModel):
    key: str
    mount_name: str
    version: str
    database_name: str
    host: Path
    path: str


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def hash_key(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]


def _read_json(path: Path) -> object | None:
    try:
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return None


def _write_json(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = tempfile.NamedTemporaryFile(
        "w",
        encoding="utf-8",
        dir=path.parent,
        prefix=path.name + ".",
        suffix=".tmp",
        delete=False,
    )
    try:
        with handle:
            json.dump(payload, handle, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(handle.name, path)
    except BaseException:
        try:
            os.unlink(handle.name)
        except OSError:
            pass
        raise


def _remove(path: Path) -> None:
    try:
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path, ignore_errors=True)
        else:
            path.unlink(missing_ok=True)
    except OSError:
        pass


def _tree_size(path: Path) -> int:
    return sum(
        item.stat().st_size for item in path.rglob("*") if item.is_file()
    )


def _ref_entries(path: Path) -> Iterable[dict]:
    payload = _read_json(path)
    entries = payload.get("entries") if isinstance(payload, dict) else None
    if not isinstance(entries, list):
        return []
    return [item for item in entries if isinstance(item, dict)]


def _entry_key(item: dict) -> str | None:
    key = item.get("key")
    if isinstance(key, str) and key:
        return key
    try:
        return DatabaseStore.key_of(DatabaseSpec.model_validate(item))
    except ValueError:
        return None


def _collected_hashes(databases_dir: Path) -> set[str]:
    """Every artifact hash any tool's ref file mentions."""
    collected: set[str] = set()
    refs = databases_dir / REFS_DIR
    if not refs.is_dir():
        return collected
    for path in refs.glob("*.json"):
        for item in _ref_entries(path):
            key = _entry_key(item)
            if key is not None:
                collected.add(hash_key(key))
    return collected


def gc_databases(databases_dir: Path) -> None:
    """Delete bytes no ref file mentions, and leftovers of interrupted work.

    Runs under the install lock, so no install is using a staging, config or
    env directory while it is removed.
    """
    databases_dir = Path(databases_dir)
    if not databases_dir.is_dir():
        return
    with exclusive_lock(databases_dir / INSTALL_LOCK):
        collected = _collected_hashes(databases_dir)
        artifacts = databases_dir / ARTIFACTS_DIR
        if not artifacts.is_dir():
            return
        for path in sorted(artifacts.iterdir()):
            name = path.name
            if name.startswith(
                (STAGING_PREFIX, CONFIG_PREFIX, ENV_PREFIX, TRASH_PREFIX)
            ):
                _remove(path)
            elif name.endswith(FAILURE_SUFFIX):
                if name[: -len(FAILURE_SUFFIX)] not in collected:
                    _remove(path)
            elif name.endswith(INSTALL_LOG_SUFFIX):
                if name[: -len(INSTALL_LOG_SUFFIX)] not in collected:
                    _remove(path)
            elif name not in collected:
                _remove(path)


def _resolved_spec(entry: PackDatabase, version: VersionDefinition) -> DatabaseSpec:
    """One pack version as an installable ref entry."""
    return DatabaseSpec(
        mount_name=entry.mount_name,
        required=entry.required,
        is_default=entry.default_version == version.version,
        database=entry.database,
        version=version.version,
        install_command=version.install_command or entry.database.install_command,
        install_vars=(
            version.install_vars
            if version.install_vars is not None
            else entry.database.install_vars
        ),
        size_bytes=(
            version.size_bytes
            if version.size_bytes is not None
            else entry.database.size_bytes
        ),
    )


class DatabaseStore:
    """The databases of one tool, on top of the shared artifact store."""

    def __init__(
        self,
        *,
        databases_dir: Path,
        tool_id: str,
        pack_entries: list[PackDatabase],
    ) -> None:
        self.databases_dir = Path(databases_dir)
        self.tool_id = tool_id
        self.pack_entries = list(pack_entries)
        self.refs_dir = self.databases_dir / REFS_DIR
        self.artifacts_dir = self.databases_dir / ARTIFACTS_DIR
        self.databases_dir.mkdir(parents=True, exist_ok=True)
        self.refs_dir.mkdir(parents=True, exist_ok=True)
        self.artifacts_dir.mkdir(parents=True, exist_ok=True)
        # Keys whose install command is running right now. Only this process
        # installs into the store, so an in-memory set is the whole truth the
        # API needs to show a row as installing instead of uninstalled.
        self._installing: set[str] = set()
        self.sync()

    @property
    def ref_path(self) -> Path:
        return self.refs_dir / f"{self.tool_id}.json"

    @staticmethod
    def key_of(spec: DatabaseSpec) -> str:
        return f"{spec.database.name}@{spec.version}"

    # -- pack sync ---------------------------------------------------------

    def sync(self) -> None:
        """Rewrite this tool's ref file from the pack it was imported with.

        A key the user already has keeps their default choice; its `required`
        flag and definition follow the pack, which is what a tool update
        carries. A key the pack no longer lists is dropped, and its bytes are
        collected by the GC when no other tool uses them.
        """
        stored = {self.key_of(entry): entry for entry in self._read_ref()}
        merged: dict[str, DatabaseSpec] = {}
        # Which pack entries are rolling, by mount and database name.
        rolling_groups: set[tuple[str, str]] = set()
        pack_specs: dict[tuple[str, str], list[DatabaseSpec]] = {}

        for entry in self.pack_entries:
            group = (entry.mount_name, entry.database.name)
            versions = entry.versions
            if entry.database.versioning == "rolling":
                rolling_groups.add(group)
                versions = self._prompt_versions(entry)
            specs = [_resolved_spec(entry, version) for version in versions]
            pack_specs[group] = specs
            for spec in specs:
                key = self.key_of(spec)
                previous = stored.get(key)
                if previous is not None:
                    spec = spec.model_copy(update={"is_default": previous.is_default})
                merged[key] = spec

        # Local dated versions are not in the pack, but they belong to a mount
        # the pack still attaches; a detached mount drops them.
        attached = {
            (spec.mount_name, spec.database.name) for spec in self.pack_entries
        }
        local_groups: set[tuple[str, str]] = set()
        for key, entry in stored.items():
            if not entry.local:
                continue
            group = (entry.mount_name, entry.database.name)
            if group not in attached:
                continue
            merged[key] = entry
            local_groups.add(group)

        # A rolling database's pack versions are history, not installable
        # artifacts: keep one prompt per mount while nothing is installed here,
        # and none once a dated install exists.
        for group in rolling_groups:
            specs = pack_specs.get(group, [])
            if group in local_groups:
                for spec in specs:
                    merged.pop(self.key_of(spec), None)
                continue
            chosen = self._prompt_spec(specs)
            for spec in specs:
                if chosen is None or spec is not chosen:
                    merged.pop(self.key_of(spec), None)

        self._keep_one_default(merged, stored)
        self._write_ref(list(merged.values()))
        self.gc()

    @staticmethod
    def _prompt_versions(entry: PackDatabase) -> list[VersionDefinition]:
        """The one "fetch current data" prompt a rolling database offers.

        A rolling database's versions are portal artifacts, not installable
        definitions, so the pack does not carry them. The runner needs one row
        for its install action; installing it always produces a dated local
        version.
        """
        return [
            VersionDefinition(
                version="latest",
                install_command=entry.database.install_command,
                install_vars=entry.database.install_vars,
                size_bytes=entry.database.size_bytes,
            )
        ]

    @staticmethod
    def _prompt_spec(specs: list[DatabaseSpec]) -> DatabaseSpec | None:
        if not specs:
            return None
        default = next((spec for spec in specs if spec.is_default), None)
        if default is not None:
            return default
        return max(specs, key=lambda spec: spec.version)

    @staticmethod
    def _keep_one_default(
        entries: dict[str, DatabaseSpec], stored: dict[str, DatabaseSpec]
    ) -> None:
        groups: dict[str, list[str]] = {}
        for key, spec in entries.items():
            groups.setdefault(spec.mount_name, []).append(key)
        for keys in groups.values():
            defaults = [key for key in keys if entries[key].is_default]
            if not defaults:
                # Nothing in the pack named a default (or the named version is
                # gone): the newest version wins, a local one over the pack's.
                chosen = max(
                    keys,
                    key=lambda key: (
                        entries[key].local,
                        entries[key].version,
                    ),
                )
                entries[chosen] = entries[chosen].model_copy(
                    update={"is_default": True}
                )
                continue
            if len(defaults) == 1:
                continue
            # The user's choice (a key they already had) wins over the pack's,
            # and a locally installed dated version wins over both.
            chosen = next(
                (
                    key
                    for key in defaults
                    if key in stored and entries[key].local
                ),
                None,
            ) or next(
                (key for key in defaults if key in stored), defaults[0]
            )
            for key in defaults:
                if key != chosen:
                    entries[key] = entries[key].model_copy(
                        update={"is_default": False}
                    )

    # -- reads -------------------------------------------------------------

    def _read_ref(self) -> list[DatabaseSpec]:
        if not self.ref_path.exists():
            return []
        payload = _read_json(self.ref_path)
        if payload is None:
            # An unreadable ref is rebuilt from the pack on the next sync.
            print(
                f"Could not read {self.ref_path}; "
                "rebuilding it from the tool's pack.",
                file=sys.stderr,
            )
            return []
        entries: list[DatabaseSpec] = []
        for item in payload.get("entries") if isinstance(payload, dict) else []:
            if not isinstance(item, dict):
                continue
            try:
                entries.append(DatabaseSpec.model_validate(item))
            except ValueError:
                continue
        return entries

    def _write_ref(self, entries: list[DatabaseSpec]) -> None:
        ordered = sorted(
            entries,
            key=lambda entry: (
                entry.mount_name,
                entry.version,
                entry.database.name,
            ),
        )
        _write_json(
            self.ref_path,
            {
                "entries": [
                    {"key": self.key_of(entry), **entry.model_dump(mode="json")}
                    for entry in ordered
                ]
            },
        )

    def _entry(self, key: str) -> DatabaseSpec:
        for entry in self._read_ref():
            if self.key_of(entry) == key:
                return entry
        raise KeyError(key)

    def _artifact_dir(self, key: str) -> Path:
        return self.artifacts_dir / hash_key(key)

    def _failure_path(self, key: str) -> Path:
        return self.artifacts_dir / f"{hash_key(key)}{FAILURE_SUFFIX}"

    def _install_log_path(self, key: str) -> Path:
        return self.artifacts_dir / f"{hash_key(key)}{INSTALL_LOG_SUFFIX}"

    def _manifest(self, key: str) -> dict | None:
        payload = _read_json(self._artifact_dir(key) / MANIFEST_NAME)
        return payload if isinstance(payload, dict) else None

    def _failure(self, key: str) -> dict | None:
        payload = _read_json(self._failure_path(key))
        return payload if isinstance(payload, dict) else None

    def _status(self, key: str) -> str:
        if self._manifest(key) is not None:
            return "installed"
        if self._failure(key) is not None:
            return "failed"
        return "uninstalled"

    def _view(
        self, spec: DatabaseSpec, shared_with: list[str] | None = None
    ) -> DatabaseView:
        key = self.key_of(spec)
        manifest = self._manifest(key)
        failure = self._failure(key) if manifest is None else None
        status = "installed" if manifest is not None else "uninstalled"
        if manifest is None and failure is not None:
            status = "failed"
        # An install in flight outranks the old bytes: the row has to say what
        # the installer is doing, not what it is replacing.
        if key in self._installing:
            status = "installing"
        installation_log: str | None = None
        try:
            text = self._install_log_path(key).read_text(encoding="utf-8").strip()
            installation_log = text or None
        except OSError:
            pass
        return DatabaseView(
            **spec.model_dump(),
            key=key,
            status=status,
            installed_at=manifest.get("installed_at") if manifest else None,
            installed_size_bytes=(
                manifest.get("size_bytes") if manifest else None
            ),
            error=failure.get("error") if failure else None,
            installation_log=installation_log,
            shared_with=(
                self._shared_with(key)
                if shared_with is None
                else shared_with
            ),
        )

    def views(self) -> list[DatabaseView]:
        shared = self._shared_map()
        return [
            self._view(spec, shared.get(self.key_of(spec), []))
            for spec in self._read_ref()
        ]

    def _groups(self) -> dict[str, list[DatabaseSpec]]:
        groups: dict[str, list[DatabaseSpec]] = {}
        for entry in self._read_ref():
            groups.setdefault(entry.mount_name, []).append(entry)
        for entries in groups.values():
            entries.sort(key=lambda entry: entry.version)
        return groups

    def required_missing(self) -> list[str]:
        missing: list[str] = []
        for mount_name, entries in self._groups().items():
            if not any(entry.required for entry in entries):
                continue
            if any(
                self._status(self.key_of(entry)) == "installed"
                for entry in entries
            ):
                continue
            missing.append(mount_name)
        return missing

    def mount_plan(
        self, selection: Mapping[str, str] | None = None
    ) -> list[MountPlan]:
        """The version each mount gets, honouring a per-run selection.

        ``selection`` maps a mount name to the key the run asked for; every
        other mount falls back to its default installed version. A key or mount
        that is not installed here is an error, not a silent fallback: the run
        must mount what it says it mounts.
        """
        pending = dict(selection or {})
        plans: list[MountPlan] = []
        for mount_name, entries in self._groups().items():
            installed = [
                entry
                for entry in entries
                if self._status(self.key_of(entry)) == "installed"
            ]
            wanted = pending.pop(mount_name, None)
            if wanted is not None:
                chosen = next(
                    (
                        entry
                        for entry in installed
                        if self.key_of(entry) == wanted
                    ),
                    None,
                )
                if chosen is None:
                    raise DatabaseError(
                        f"Database {wanted} is not installed, so /data/"
                        f"{mount_name} cannot mount it"
                    )
            else:
                chosen = next(
                    (entry for entry in installed if entry.is_default),
                    installed[0] if installed else None,
                )
            if chosen is None:
                continue
            key = self.key_of(chosen)
            plans.append(
                MountPlan(
                    key=key,
                    mount_name=mount_name,
                    version=chosen.version,
                    database_name=chosen.database.name,
                    host=self._artifact_dir(key),
                    path=f"{DATA_MOUNT_ROOT}/{mount_name}",
                )
            )
        if pending:
            raise DatabaseError(
                "This tool mounts no database named "
                + ", ".join(sorted(pending))
            )
        return plans

    # -- mutations ---------------------------------------------------------

    def promote(self, key: str) -> DatabaseView:
        entries = self._read_ref()
        target = next(
            (entry for entry in entries if self.key_of(entry) == key), None
        )
        if target is None:
            raise KeyError(key)
        updated = [
            entry.model_copy(
                update={
                    "is_default": (
                        self.key_of(entry) == key
                        if entry.mount_name == target.mount_name
                        else entry.is_default
                    )
                }
            )
            for entry in entries
        ]
        self._write_ref(updated)
        return self._view(target.model_copy(update={"is_default": True}))

    def uninstall(self, key: str) -> None:
        """Delete the shared bytes, for every tool that lists this version.

        A pinned version keeps its definition in each tool's ref (the pack
        lists it), so every tool sees it `uninstalled` and can install it
        again. A rolling database's dated local version is a snapshot, not a
        definition: it is removed outright, and the pack's prompt comes back
        as the fresh "install current data" action.
        """
        entry = self._entry(key)
        rolling_snapshot = (
            entry.local and entry.database.versioning == "rolling"
        )
        with exclusive_lock(self.databases_dir / INSTALL_LOCK):
            _remove(self._artifact_dir(key))
            self._failure_path(key).unlink(missing_ok=True)
            self._install_log_path(key).unlink(missing_ok=True)
            if rolling_snapshot:
                self._write_ref(
                    [
                        item
                        for item in self._read_ref()
                        if self.key_of(item) != key
                    ]
                )
        if rolling_snapshot:
            # Rebuild the ref from the pack so the mount offers a fresh dated
            # install again; the GC then finds the bytes unreferenced.
            self.sync()

    def _shared_map(self) -> dict[str, list[str]]:
        """The other tools that list each key, by key."""
        users: dict[str, list[str]] = {}
        for path in self.refs_dir.glob("*.json"):
            if path == self.ref_path:
                continue
            for item in _ref_entries(path):
                key = _entry_key(item)
                if key is not None:
                    users.setdefault(key, []).append(path.stem)
        return users

    def _shared_with(self, key: str) -> list[str]:
        return sorted(self._shared_map().get(key, []))

    # -- install -----------------------------------------------------------

    def install(
        self,
        key: str,
        values: dict[str, str],
        *,
        force: bool,
        docker: Docker,
        image_tag: str,
        log: Callable[[str], None],
        cancelled: Callable[[], None] | None = None,
    ) -> DatabaseView:
        entry = self._entry(key)
        if entry.database.versioning != "pinned":
            # There is nothing to replace: every install fetches today's data,
            # so it becomes a new version dated at install time.
            return self.install_new_version(
                key,
                values,
                docker=docker,
                image_tag=image_tag,
                log=log,
                cancelled=cancelled,
            )
        self._install_entry(
            entry,
            values,
            force=force,
            docker=docker,
            image_tag=image_tag,
            log=log,
            cancelled=cancelled,
        )
        return self._view(entry)

    def _install_entry(
        self,
        entry: DatabaseSpec,
        values: dict[str, str],
        *,
        force: bool,
        docker: Docker,
        image_tag: str,
        log: Callable[[str], None],
        cancelled: Callable[[], None] | None = None,
    ) -> None:
        key = self.key_of(entry)
        spec = entry
        if not force and self._status(key) == "installed":
            log(
                f"Database {spec.database.name} v{spec.version} is already installed."
            )
            return
        resolved = self._resolve_values(spec, values)
        with exclusive_lock(
            self.databases_dir / INSTALL_LOCK,
            on_wait=lambda: log("Waiting for another database install to finish…"),
        ):
            # Another tool may have installed the same version while this one
            # waited for the lock.
            if not force and self._status(key) == "installed":
                log(
                    f"Database {spec.database.name} v{spec.version} "
                    "is already installed."
                )
                return
            self._install_locked(
                key,
                entry,
                resolved,
                docker=docker,
                image_tag=image_tag,
                log=log,
                cancelled=cancelled,
            )
        log(f"Database {spec.database.name} v{spec.version} installed.")

    def install_new_version(
        self,
        key: str,
        values: dict[str, str],
        *,
        version: str | None = None,
        install_command: str | None = None,
        size_bytes: int | None = None,
        docker: Docker,
        image_tag: str,
        log: Callable[[str], None],
        cancelled: Callable[[], None] | None = None,
    ) -> DatabaseView:
        """Install a fresh copy as a new version, keeping the current one.

        A blank version is the UTC date of this install, because the bytes are
        whatever the command fetched just now. A pinned database names its
        versions upstream, so it needs an explicit label. The old versions stay
        installed and attached, so the user can keep using them.
        """
        source = self._entry(key)
        pinned = source.database.versioning == "pinned"
        # A pack prompt for a rolling database stands in until the first dated
        # install replaces it.
        placeholder = not source.local and not pinned
        existing = {self.key_of(entry) for entry in self._read_ref()}
        label = (version or "").strip()
        if pinned and not label:
            raise DatabaseError(
                "A pinned database needs a version label for a new version"
            )
        resolved_version = label or self._dated_version(
            source.database.name, existing
        )
        new_key = f"{source.database.name}@{resolved_version}"
        if new_key in existing:
            raise DatabaseError(
                f"{source.database.name} v{resolved_version} already exists; "
                "type a different version."
            )
        command = (
            install_command
            if install_command is not None
            else source.install_command
        )
        if not command.strip():
            raise DatabaseError("Install command is required")
        derived = source.model_copy(
            update={
                "local": True,
                "is_default": True,
                "version": resolved_version,
                "install_command": command,
                "size_bytes": (
                    size_bytes if size_bytes is not None else source.size_bytes
                ),
            }
        )
        self._install_entry(
            derived,
            values,
            force=False,
            docker=docker,
            image_tag=image_tag,
            log=log,
            cancelled=cancelled,
        )

        # Only touch the ref once the bytes are in place, so a failed install
        # leaves the old default alone.
        kept = [
            entry.model_copy(update={"is_default": False})
            if entry.mount_name == derived.mount_name and entry.is_default
            else entry
            for entry in self._read_ref()
            if not (placeholder and self.key_of(entry) == key)
        ]
        kept.append(derived)
        self._write_ref(kept)
        self.gc()
        return self._view(derived)

    @staticmethod
    def _dated_version(name: str, existing: set[str]) -> str:
        base = datetime.now(timezone.utc).strftime("%Y%m%d.%H%M%S")
        version = base
        suffix = 2
        while f"{name}@{version}" in existing:
            version = f"{base}-{suffix}"
            suffix += 1
        return version

    @staticmethod
    def _resolve_values(
        spec: DatabaseSpec, values: dict[str, str]
    ) -> dict[str, str]:
        declared = {variable.name: variable for variable in spec.install_vars}
        extra = set(values) - set(declared)
        if extra:
            raise DatabaseError(
                f"Unknown install variables: {', '.join(sorted(extra))}"
            )
        resolved: dict[str, str] = {}
        for variable in spec.install_vars:
            value = values.get(variable.name)
            if value is None:
                value = variable.default if not variable.secret else None
            value = "" if value is None else str(value)
            if "\n" in value or "\r" in value:
                raise DatabaseError(
                    f"Install value for {variable.name} must be one line"
                )
            if variable.required and value == "":
                raise DatabaseError(
                    f"Missing required install variable: {variable.name}"
                )
            resolved[variable.name] = value
        return resolved

    @staticmethod
    def _env_file(spec: DatabaseSpec, values: dict[str, str]) -> str:
        lines = [
            "CPG_DATA_DIR=/data",
            "CPG_DATA_CONFIG=/config",
            f"CPG_DATA_NAME={spec.database.name}",
            f"CPG_DATA_VERSION={spec.version}",
        ]
        lines += [f"{name}={value}" for name, value in values.items()]
        return "\n".join(lines) + "\n"

    def _install_locked(
        self,
        key: str,
        entry: DatabaseSpec,
        values: dict[str, str],
        *,
        docker: Docker,
        image_tag: str,
        log: Callable[[str], None],
        cancelled: Callable[[], None] | None,
    ) -> None:
        spec = entry
        token = uuid.uuid4().hex
        staging = self.artifacts_dir / f"{STAGING_PREFIX}{token}"
        config = self.artifacts_dir / f"{CONFIG_PREFIX}{token}"
        env_file = self.artifacts_dir / f"{ENV_PREFIX}{token}"
        recent: deque[str] = deque(maxlen=FAILURE_TAIL_LINES)
        log_lines: deque[str] = deque(maxlen=INSTALL_LOG_LINES)

        def emit(line: str) -> None:
            recent.append(line)
            log_lines.append(line)
            log(line)

        self._installing.add(key)
        try:
            staging.mkdir(parents=True, exist_ok=True)
            config.mkdir(parents=True, exist_ok=True)
            env_file.write_text(
                self._env_file(spec, values), encoding="utf-8"
            )
            env_file.chmod(0o600)
            if cancelled is not None:
                cancelled()
            log(f"Installing database {spec.database.name} v{spec.version}…")
            args = build_data_install_args(
                docker_bin=docker.binary,
                tool_id=self.tool_id,
                image_tag=image_tag,
                artifact_dir=staging,
                config_dir=config,
                env_file=env_file,
                install_command=spec.install_command,
            )
            returncode = docker.run(args, emit)
            if cancelled is not None:
                cancelled()
            if returncode != 0:
                tail = "\n".join(recent)
                raise DatabaseError(
                    f"Database install failed\n\n{tail}"
                    if tail
                    else "Database install failed"
                )
            size = _tree_size(staging)
            _write_json(
                staging / MANIFEST_NAME,
                {
                    "key": key,
                    "name": spec.database.name,
                    "version": spec.version,
                    "installed_at": _now(),
                    "size_bytes": size,
                },
            )
            self._publish(staging, self._artifact_dir(key), token)
            self._failure_path(key).unlink(missing_ok=True)
        except InstallCancelled:
            # A cancel is not a failure: drop the half-built staging tree and
            # leave no failure record for the panel to retry from.
            _remove(staging)
            _remove(config)
            env_file.unlink(missing_ok=True)
            raise
        except Exception as exc:
            _remove(staging)
            _remove(config)
            env_file.unlink(missing_ok=True)
            _write_json(
                self._failure_path(key),
                {"error": str(exc), "at": _now()},
            )
            if isinstance(exc, DatabaseError):
                raise
            raise DatabaseError(str(exc)) from exc
        finally:
            self._installing.discard(key)
            _remove(config)
            env_file.unlink(missing_ok=True)
            self._write_install_log(key, log_lines)

    def _write_install_log(self, key: str, lines: deque[str]) -> None:
        """Keep the tail of this version's install output for the panel."""
        try:
            self._install_log_path(key).write_text(
                "\n".join(lines) + ("\n" if lines else ""),
                encoding="utf-8",
            )
        except OSError:
            pass

    def _publish(self, staging: Path, target: Path, token: str) -> None:
        """Swap a finished staging tree into place, keeping the old one until
        the new one is in position so a run never sees a half-installed tree."""
        trash = self.artifacts_dir / f"{TRASH_PREFIX}{token}"
        replaced = False
        if target.exists():
            os.replace(target, trash)
            replaced = True
        try:
            os.replace(staging, target)
        except OSError:
            if replaced:
                os.replace(trash, target)
            raise
        _remove(trash)

    def gc(self) -> None:
        gc_databases(self.databases_dir)
