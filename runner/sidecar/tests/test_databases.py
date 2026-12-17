"""The shared database store: pack sync, installs, mounts, API and GC."""

import json
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from support import (
    DataRuntime,
    FakeDoctor,
    FakeRunManager,
    FakeRuntime,
    WritingRuntime,
    make_database,
    make_databases,
    make_runner,
    make_tool,
    wait_for,
)

from cpg_runner.__main__ import main
from cpg_runner.api import create_app
from cpg_runner.config import Resources, load_resources
from cpg_runner.databases import (
    DatabaseError,
    DatabaseStore,
    gc_databases,
    hash_key,
)
from cpg_runner.installer import InstallCancelled, Installer
from cpg_runner.runs import TERMINAL_STATUSES, RunManager
from cpg_runner.state import StateStore

HEADERS = {"X-CPG-Token": "test"}
TOKEN = "test"


def _state(tmp_path: Path, tool) -> StateStore:
    store = StateStore(
        tmp_path / "data",
        tool_name=tool.name,
        documents_dir=tmp_path / "documents",
        default_cpus=1,
    )
    store.ensure_dirs()
    store.save_settings(store.default_settings())
    return store


def _install(store: DatabaseStore, key: str, runtime=None) -> None:
    store.install(
        key,
        {},
        force=False,
        runtime=runtime or DataRuntime(),
        config=make_runner().runtime,
        log=lambda line: None,
    )


def _manager(
    tmp_path: Path,
    tool,
    runtime,
    databases: DatabaseStore,
) -> RunManager:
    return RunManager(
        tool=tool,
        runner=make_runner(),
        runtime=runtime,
        store=_state(tmp_path, tool),
        resources_dir=tmp_path / "resources",
        databases=databases,
    )


def test_load_resources_reads_the_pack_databases(tmp_path):
    resources_dir = tmp_path / "resources"
    resources_dir.mkdir()
    (resources_dir / "tool.json").write_text(make_tool().model_dump_json())
    (resources_dir / "runner.json").write_text(make_runner().model_dump_json())
    entry = make_database(versions=["1", "2"], default_version="2")
    (resources_dir / "data.json").write_text(
        json.dumps([entry.model_dump(mode="json")])
    )

    resources = load_resources(resources_dir)

    assert [item.mount_name for item in resources.data] == ["mlst"]
    assert resources.data[0].database.name == "mlst"
    assert [version.version for version in resources.data[0].versions] == ["1", "2"]
    assert resources.data[0].default_version == "2"
    assert resources.data[0].database.install_command == "echo building mlst"


def test_a_pack_without_databases_has_none(tmp_path):
    resources_dir = tmp_path / "resources"
    resources_dir.mkdir()
    (resources_dir / "tool.json").write_text(make_tool().model_dump_json())
    (resources_dir / "runner.json").write_text(make_runner().model_dump_json())

    assert load_resources(resources_dir).data == []


def test_pack_sync_keeps_the_users_default_choice(tmp_path):
    entry = make_database(versions=["1", "2"], default_version="1")
    store = make_databases(tmp_path, entries=[entry])
    assert [view.is_default for view in store.views()] == [True, False]

    store.promote("mlst@2")
    assert [view.key for view in store.views() if view.is_default] == ["mlst@2"]

    # The pack marks version 1 default again; the user's choice still wins.
    reloaded = make_databases(tmp_path, entries=[entry])
    assert [view.key for view in reloaded.views() if view.is_default] == ["mlst@2"]


def test_pack_sync_drops_removed_versions_and_their_bytes(tmp_path):
    store = make_databases(
        tmp_path,
        entries=[make_database(versions=["1", "2"], default_version="1")],
    )
    _install(store, "mlst@1")
    _install(store, "mlst@2")

    updated = make_databases(
        tmp_path,
        entries=[make_database(versions=["2"], default_version="2")],
    )

    assert [view.key for view in updated.views()] == ["mlst@2"]
    artifacts = tmp_path / "databases" / "artifacts"
    assert len([path for path in artifacts.iterdir() if path.is_dir()]) == 1


def test_uninstall_falls_back_to_another_installed_version(tmp_path):
    store = make_databases(
        tmp_path,
        entries=[make_database(versions=["1", "2"], default_version="1")],
    )
    assert store.required_missing() == ["mlst"]

    _install(store, "mlst@1")
    _install(store, "mlst@2")
    store.promote("mlst@2")
    store.uninstall("mlst@2")

    statuses = {view.key: view.status for view in store.views()}
    assert statuses == {"mlst@1": "installed", "mlst@2": "uninstalled"}
    assert [
        (plan.mount_name, plan.version, plan.path) for plan in store.mount_plan()
    ] == [("mlst", "1", "/data/mlst")]
    assert store.required_missing() == []

    store.uninstall("mlst@1")
    assert store.mount_plan() == []
    assert store.required_missing() == ["mlst"]


def test_a_failed_install_is_reported(tmp_path):
    store = make_databases(tmp_path, entries=[make_database()])
    runtime = DataRuntime(returncode=1)

    with pytest.raises(Exception, match="line one"):
        _install(store, "mlst@1", runtime=runtime)

    view = store.views()[0]
    assert view.status == "failed"
    assert "line one" in (view.error or "")
    assert "line one" in (view.installation_log or "")


def test_a_database_reports_installing_while_its_command_runs(tmp_path):
    store = make_databases(tmp_path, entries=[make_database()])
    started = threading.Event()
    release = threading.Event()

    class BlockingDataRuntime(DataRuntime):
        def exec(self, args, on_line, name=None) -> int:
            started.set()
            assert release.wait(5)
            return super().exec(args, on_line, name=name)

    thread = threading.Thread(
        target=store.install,
        kwargs={
            "key": "mlst@1",
            "values": {},
            "force": False,
            "runtime": BlockingDataRuntime(),
            "config": make_runner().runtime,
            "log": lambda line: None,
        },
        daemon=True,
    )
    thread.start()
    assert started.wait(5)
    assert [(view.key, view.status) for view in store.views()] == [
        ("mlst@1", "installing")
    ]
    release.set()
    thread.join(5)
    assert [(view.key, view.status) for view in store.views()] == [
        ("mlst@1", "installed")
    ]


def test_database_install_uses_guest_mounts_and_environment(tmp_path):
    entry = make_database(install_vars=[{"name": "TOKEN", "secret": True}])
    store = make_databases(tmp_path, entries=[entry])

    class MappedRuntime(FakeRuntime):
        def __init__(self):
            super().__init__()
            self.paths = {}

        def guest_path(self, path):
            guest = f"/guest/{path.name}"
            self.paths[guest] = path
            return guest

        def exec(self, args, on_line, name=None):
            data = self.paths[args[args.index("/data") - 1]]
            (data / "data.txt").write_text("db\n")
            return super().exec(args, on_line, name=name)

    runtime = MappedRuntime()
    store.install(
        "mlst@1",
        {"TOKEN": "secret=with spaces\u2028and unicode"},
        force=False,
        runtime=runtime,
        config=make_runner().runtime,
        log=lambda line: None,
    )

    args = runtime.run_args[0]
    for target in ("/data", "/config"):
        index = args.index(target)
        assert args[index - 2] == "--bind"
        assert args[index - 1] in runtime.paths
    env = {
        args[index + 1]: args[index + 2]
        for index, arg in enumerate(args)
        if arg == "--setenv"
    }
    assert env["CPG_DATA_DIR"] == "/data"
    assert env["CPG_DATA_CONFIG"] == "/config"
    assert env["CPG_DATA_NAME"] == "mlst"
    assert env["CPG_DATA_VERSION"] == "1"
    assert env["TOKEN"] == "secret=with spaces\u2028and unicode"
    assert "--unshare-net" not in args
    assert args[args.index("--chdir") + 1] == "/data"
    assert args[-3:] == ["/bin/bash", "-c", "echo building mlst 1"]
    assert runtime.names == ["data-tool-1"]
    assert (store.artifacts_dir / hash_key("mlst@1") / "data.txt").read_text() == "db\n"


def test_database_install_rejects_an_inaccessible_store(tmp_path):
    store = make_databases(tmp_path, entries=[make_database()])

    class InaccessibleRuntime(FakeRuntime):
        def guest_path(self, path):
            return None

    runtime = InaccessibleRuntime()
    with pytest.raises(DatabaseError, match="not accessible"):
        _install(store, "mlst@1", runtime=runtime)
    assert not runtime.run_args
    assert store.views()[0].status == "failed"


def test_the_installer_installs_the_selected_databases(tmp_path):
    required = make_database()
    optional = make_database(name="kraken", required=False)
    store = make_databases(tmp_path, entries=[required, optional])
    tool = make_tool()
    runtime = DataRuntime()
    installer = Installer(
        resources=Resources(tool=tool, runner=make_runner()),
        runtime=runtime,
        doctor=FakeDoctor(),
        store=_state(tmp_path, tool),
        databases=store,
    )

    # No selection means each required database's default version, and only
    # those.
    installer.start()
    wait_for(lambda: installer.state == "installed")

    statuses = {view.database.name: view.status for view in store.views()}
    assert statuses == {"kraken": "uninstalled", "mlst": "installed"}
    assert "data-tool-1" in runtime.names


class CancellingDataRuntime(DataRuntime):
    """Blocks inside the install command until the runtime kills it."""

    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        self.started = threading.Event()
        self.release = threading.Event()

    def exec(self, args, on_line, name=None) -> int:
        self.run_args.append(args)
        self.names.append(name)
        self.started.set()
        self.release.wait(5)
        return 0

    def kill(self, name: str):
        if name == "data-tool-1":
            self.release.set()
        return super().kill(name)


def test_cancelling_a_database_install_reports_a_cancel(tmp_path):
    """Cancel must stop the running command and report a cancel, not a
    failure, so the panel re-enables and offers Install again."""
    store = make_databases(tmp_path, entries=[make_database()])
    tool = make_tool()
    runtime = CancellingDataRuntime()
    installer = Installer(
        resources=Resources(tool=tool, runner=make_runner()),
        runtime=runtime,
        doctor=FakeDoctor(),
        store=_state(tmp_path, tool),
        databases=store,
    )
    failures: list[BaseException] = []

    def install() -> None:
        try:
            installer.install_databases([("mlst@1", {})], force=False)
        except BaseException as exc:  # noqa: BLE001 - the cancel is the point
            failures.append(exc)

    thread = threading.Thread(target=install)
    thread.start()
    wait_for(runtime.started.is_set)
    installer.cancel()
    wait_for(lambda: not thread.is_alive())

    assert "data-tool-1" in runtime.removed
    assert len(failures) == 1
    assert isinstance(failures[0], InstallCancelled)
    # A cancel leaves the version uninstalled, not failed.
    assert {view.key: view.status for view in store.views()} == {
        "mlst@1": "uninstalled"
    }


def test_the_installer_installs_only_the_default_version(tmp_path):
    """A required database may offer several versions; the tool gets the
    pack's default, and the user can install another later."""
    store = make_databases(tmp_path, entries=[make_database(versions=["1", "2"])])
    tool = make_tool()
    installer = Installer(
        resources=Resources(tool=tool, runner=make_runner()),
        runtime=DataRuntime(),
        doctor=FakeDoctor(),
        store=_state(tmp_path, tool),
        databases=store,
    )

    installer.start()
    wait_for(lambda: installer.state == "installed")

    statuses = {view.key: view.status for view in store.views()}
    assert statuses == {"mlst@1": "uninstalled", "mlst@2": "installed"}


def test_a_run_mounts_and_renders_its_database(tmp_path):
    store = make_databases(tmp_path, entries=[make_database()])
    _install(store, "mlst@1")
    tool = make_tool(command="cat {{ database.path }}/data.txt > out.txt")
    runtime = WritingRuntime()
    manager = _manager(tmp_path, tool, runtime, store)

    record = manager.start({}, 1)
    wait_for(lambda: manager.get(record.id).status in TERMINAL_STATUSES)

    done = manager.get(record.id)
    assert done.status == "completed", done.stdout
    assert "/data/mlst" in done.command
    assert done.data == [
        {
            "name": "mlst",
            "version_id": None,
            "version": "1",
            "path": "/data/mlst",
            "content_sha256": None,
        }
    ]
    args = runtime.run_args[0]
    assert args[args.index("/data/mlst") - 2] == "--ro-bind"


def test_mount_plan_honours_a_run_selection(tmp_path):
    store = make_databases(
        tmp_path,
        entries=[make_database(versions=["1", "2"], default_version="1")],
    )
    _install(store, "mlst@1")
    _install(store, "mlst@2")

    assert [plan.key for plan in store.mount_plan()] == ["mlst@1"]
    assert [plan.key for plan in store.mount_plan({"mlst": "mlst@2"})] == ["mlst@2"]
    with pytest.raises(DatabaseError, match="not installed"):
        store.mount_plan({"mlst": "mlst@3"})
    with pytest.raises(DatabaseError, match="mounts no database"):
        store.mount_plan({"nope": "mlst@1"})


def test_a_run_can_pick_a_non_default_version(tmp_path):
    store = make_databases(
        tmp_path,
        entries=[make_database(versions=["1", "2"], default_version="1")],
    )
    _install(store, "mlst@1")
    _install(store, "mlst@2")
    tool = make_tool(command="cat {{ databases['mlst'].path }}/data.txt > out.txt")
    runtime = WritingRuntime()
    manager = _manager(tmp_path, tool, runtime, store)

    record = manager.start({}, 1, databases={"mlst": "mlst@2"})
    wait_for(lambda: manager.get(record.id).status in TERMINAL_STATUSES)

    done = manager.get(record.id)
    assert done.status == "completed", done.stdout
    assert done.data == [
        {
            "name": "mlst",
            "version_id": None,
            "version": "2",
            "path": "/data/mlst",
            "content_sha256": None,
        }
    ]
    args = runtime.run_args[0]
    assert args[args.index("/data/mlst") - 2] == "--ro-bind"


def test_a_run_refuses_a_missing_required_database(tmp_path):
    store = make_databases(tmp_path, entries=[make_database()])
    manager = _manager(tmp_path, make_tool(), FakeRuntime(), store)

    with pytest.raises(ValueError, match="Required database not installed: mlst"):
        manager.start({}, 1)


def _client(tmp_path: Path, store: DatabaseStore, *, runtime=None) -> TestClient:
    tool = make_tool()
    state = _state(tmp_path, tool)
    runtime = runtime or DataRuntime()
    app = create_app(
        token=TOKEN,
        tool=tool,
        runner=make_runner(),
        runtime=runtime,
        doctor=FakeDoctor(),
        installer=Installer(
            resources=Resources(tool=tool, runner=make_runner()),
            runtime=runtime,
            doctor=FakeDoctor(),
            store=state,
            databases=store,
        ),
        runs=FakeRunManager(),
        store=state,
        databases=store,
    )
    return TestClient(app)


def test_the_api_installs_updates_and_uninstalls_a_database(tmp_path):
    store = make_databases(tmp_path, entries=[make_database()])
    client = _client(tmp_path, store)

    listed = client.get("/api/data", headers=HEADERS).json()
    assert listed["databases"][0]["key"] == "mlst@1"
    assert listed["databases"][0]["status"] == "uninstalled"
    assert listed["databases"][0]["database"]["name"] == "mlst"
    assert listed["databases"][0]["version"] == "1"
    assert listed["required_missing"] == ["mlst"]

    installed = client.post("/api/data/mlst@1/install", json={}, headers=HEADERS)
    assert installed.status_code == 200, installed.text
    assert installed.json()["status"] == "installed"

    removed = client.delete("/api/data/mlst@1", headers=HEADERS)
    assert removed.status_code == 200, removed.text
    assert removed.json()["databases"][0]["status"] == "uninstalled"
    assert removed.json()["required_missing"] == ["mlst"]


def test_the_api_update_installs_a_new_dated_version_for_a_rolling_database(
    tmp_path,
):
    store = make_databases(tmp_path, entries=[make_database(versioning="rolling")])
    client = _client(tmp_path, store)
    installed = client.post("/api/data/mlst@latest/install", json={}, headers=HEADERS)
    assert installed.status_code == 200, installed.text
    first = installed.json()
    assert first["key"] != "mlst@latest"
    assert first["version"] != "latest"
    assert first["local"] is True
    assert first["is_default"] is True

    response = client.post(
        f"/api/data/{first['key']}/update", json={"vars": {}}, headers=HEADERS
    )

    assert response.status_code == 200, response.text
    updated = response.json()
    assert updated["key"] != first["key"]
    assert updated["local"] is True
    assert updated["is_default"] is True
    statuses = {view.key: view.status for view in store.views()}
    assert statuses[first["key"]] == "installed"
    assert statuses[updated["key"]] == "installed"


def test_a_new_version_can_be_given_a_version(tmp_path):
    store = make_databases(
        tmp_path, entries=[make_database(versions=["1"], default_version="1")]
    )
    client = _client(tmp_path, store)
    client.post("/api/data/mlst@1/install", json={}, headers=HEADERS)

    response = client.post(
        "/api/data/mlst@1/update",
        json={"version": "2"},
        headers=HEADERS,
    )

    assert response.status_code == 200, response.text
    updated = response.json()
    assert updated["key"] == "mlst@2"
    assert updated["version"] == "2"
    assert updated["is_default"] is True
    statuses = {view.key: view.status for view in store.views()}
    assert statuses == {"mlst@1": "installed", "mlst@2": "installed"}


def test_a_new_pinned_version_can_override_command_and_size(tmp_path):
    store = make_databases(tmp_path, entries=[make_database()])
    client = _client(tmp_path, store)

    response = client.post(
        "/api/data/mlst@1/update",
        json={
            "version": "2026-02",
            "install_command": "fetch --new {{ dest }}",
            "size_bytes": 4096,
        },
        headers=HEADERS,
    )

    assert response.status_code == 200, response.text
    view = response.json()
    assert view["key"] == "mlst@2026-02"
    assert view["install_command"] == "fetch --new {{ dest }}"
    assert view["size_bytes"] == 4096


def test_a_new_version_needs_a_command(tmp_path):
    store = make_databases(tmp_path, entries=[make_database()])
    client = _client(tmp_path, store)

    response = client.post(
        "/api/data/mlst@1/update",
        json={"version": "2026-02", "install_command": "  "},
        headers=HEADERS,
    )

    assert response.status_code == 400
    assert "command is required" in response.json()["detail"]


def test_a_new_version_rejects_a_version_that_exists(tmp_path):
    store = make_databases(tmp_path, entries=[make_database()])
    client = _client(tmp_path, store)
    client.post("/api/data/mlst@1/install", json={}, headers=HEADERS)

    response = client.post(
        "/api/data/mlst@1/update",
        json={"version": "1"},
        headers=HEADERS,
    )

    assert response.status_code == 400
    assert "already exists" in response.json()["detail"]


def test_a_pinned_new_version_needs_a_label(tmp_path):
    store = make_databases(tmp_path, entries=[make_database()])
    client = _client(tmp_path, store)
    client.post("/api/data/mlst@1/install", json={}, headers=HEADERS)

    response = client.post(
        "/api/data/mlst@1/update", json={"vars": {}}, headers=HEADERS
    )

    assert response.status_code == 400
    assert "needs a version label" in response.json()["detail"]


def test_the_api_update_can_replace_the_current_version(tmp_path):
    store = make_databases(tmp_path, entries=[make_database()])
    runtime = DataRuntime()
    client = _client(tmp_path, store, runtime=runtime)
    client.post("/api/data/mlst@1/install", json={}, headers=HEADERS)

    response = client.post(
        "/api/data/mlst@1/update",
        json={"create_new": False},
        headers=HEADERS,
    )

    assert response.status_code == 200, response.text
    replaced = response.json()
    assert replaced["key"] == "mlst@1"
    assert replaced["status"] == "installed"
    # The install command ran again, over the same shared version.
    assert len(runtime.run_args) == 2
    assert [view.key for view in store.views()] == ["mlst@1"]


def test_a_rolling_database_installs_as_a_dated_version(tmp_path):
    entry = make_database(version="20261129.055233", versioning="rolling")
    store = make_databases(tmp_path, entries=[entry])
    # A rolling database's versions are portal artifacts, not definitions: the
    # runner only carries one "fetch current data" prompt.
    assert [(view.key, view.status) for view in store.views()] == [
        ("mlst@latest", "uninstalled")
    ]

    client = _client(tmp_path, store)
    installed = client.post(
        "/api/data/mlst@latest/install",
        json={},
        headers=HEADERS,
    )
    assert installed.status_code == 200, installed.text
    view = installed.json()
    assert view["key"] != "mlst@latest"
    assert view["local"] is True
    assert view["is_default"] is True
    assert view["status"] == "installed"
    assert [entry.key for entry in store.views()] == [view["key"]]

    # A pack re-import does not bring the prompt back.
    reloaded = make_databases(tmp_path, entries=[entry])
    assert [entry.key for entry in reloaded.views()] == [view["key"]]


def test_rolling_pack_versions_are_ignored(tmp_path):
    entry = make_database(
        versions=["20261129.055233", "20261130.002800"],
        default_version="20261130.002800",
        versioning="rolling",
    )
    store = make_databases(tmp_path, entries=[entry])

    assert [(view.key, view.is_default) for view in store.views()] == [
        ("mlst@latest", True)
    ]


def test_a_rolling_database_without_versions_has_an_install_prompt(tmp_path):
    entry = make_database(versioning="rolling", versions=[])
    store = make_databases(tmp_path, entries=[entry])

    assert [(view.key, view.status) for view in store.views()] == [
        ("mlst@latest", "uninstalled")
    ]
    _install(store, "mlst@latest")
    assert store.required_missing() == []
    assert [view.local for view in store.views()] == [True]


def test_uninstalling_a_rolling_snapshot_removes_it_and_restores_the_prompt(
    tmp_path,
):
    store = make_databases(
        tmp_path,
        entries=[
            make_database(
                versioning="rolling",
                versions=["20260101.000000"],
                default_version="20260101.000000",
            )
        ],
    )
    _install(store, "mlst@latest")
    snapshot = next(view for view in store.views() if view.local)
    artifacts = tmp_path / "databases" / "artifacts"

    store.uninstall(snapshot.key)

    views = {view.key: view.status for view in store.views()}
    # The snapshot is gone, not left as an uninstalled row; the pack prompt is
    # back as the fresh "install current data" action.
    assert snapshot.key not in views
    assert views == {"mlst@latest": "uninstalled"}
    assert not (artifacts / hash_key(snapshot.key)).exists()

    replacement = store.install_new_version(
        "mlst@latest",
        {},
        version="20260102.000000",
        runtime=DataRuntime(),
        config=make_runner().runtime,
        log=lambda line: None,
    )
    assert replacement.key == "mlst@20260102.000000"
    assert replacement.status == "installed"


def test_uninstalling_a_pinned_version_keeps_it_reinstallable(tmp_path):
    store = make_databases(tmp_path, entries=[make_database()])
    _install(store, "mlst@1")

    store.uninstall("mlst@1")

    views = {view.key: view.status for view in store.views()}
    assert views == {"mlst@1": "uninstalled"}

    _install(store, "mlst@1")
    assert store.views()[0].status == "installed"


def test_a_shared_version_lists_the_other_tools_and_uninstalls_for_all(
    tmp_path,
):
    entry = make_database()
    first = make_databases(tmp_path, tool_id="tool-1", entries=[entry])
    second = make_databases(tmp_path, tool_id="tool-2", entries=[entry])
    _install(first, "mlst@1")

    assert first.views()[0].shared_with == ["tool-2"]
    assert second.views()[0].shared_with == ["tool-1"]
    assert second.views()[0].status == "installed"

    first.uninstall("mlst@1")

    # The bytes are shared, so they go for both tools and either can install
    # the version again.
    assert first.views()[0].status == "uninstalled"
    assert second.views()[0].status == "uninstalled"


def test_pack_sync_keeps_locally_created_versions(tmp_path):
    store = make_databases(tmp_path, entries=[make_database()])
    client = _client(tmp_path, store)
    client.post("/api/data/mlst@1/install", json={}, headers=HEADERS)
    updated = client.post(
        "/api/data/mlst@1/update", json={"version": "2"}, headers=HEADERS
    ).json()

    reloaded = make_databases(tmp_path, entries=[make_database()])
    views = {view.key: view for view in reloaded.views()}
    assert updated["key"] in views
    assert views[updated["key"]].status == "installed"
    assert views[updated["key"]].is_default is True

    # A pack that no longer attaches the mount drops the local version.
    assert make_databases(tmp_path, entries=[]).views() == []


def test_the_api_promotes_the_default_and_rejects_unknown_keys(tmp_path):
    store = make_databases(
        tmp_path,
        entries=[make_database(versions=["1", "2"], default_version="1")],
    )
    client = _client(tmp_path, store)
    client.post("/api/data/mlst@1/install", json={}, headers=HEADERS)
    client.post("/api/data/mlst@2/install", json={}, headers=HEADERS)

    promoted = client.post("/api/data/mlst@2/default", headers=HEADERS)
    assert promoted.status_code == 200, promoted.text
    assert promoted.json()["is_default"] is True

    missing = client.post("/api/data/nope@9/install", json={}, headers=HEADERS)
    assert missing.status_code == 404


def test_the_api_installs_only_the_chosen_databases(tmp_path):
    required = make_database()
    optional = make_database(name="kraken", required=False)
    store = make_databases(tmp_path, entries=[required, optional])
    client = _client(tmp_path, store)

    response = client.post(
        "/api/install",
        json={"databases": [{"key": "kraken@1", "vars": {}}]},
        headers=HEADERS,
    )
    assert response.status_code == 202, response.text
    wait_for(
        lambda: (
            {view.database.name: view.status for view in store.views()}
            == {"kraken": "installed", "mlst": "uninstalled"}
        )
    )


def test_gc_removes_unreferenced_artifacts(tmp_path, monkeypatch):
    store = make_databases(tmp_path, entries=[make_database()])
    _install(store, "mlst@1")
    artifacts = tmp_path / "databases" / "artifacts"
    leftover = artifacts / ".staging-leftover"
    leftover.mkdir()

    store.ref_path.unlink()
    monkeypatch.setattr("cpg_runner.__main__.make_runtime", lambda *args: FakeRuntime())
    assert (
        main(
            [
                "--gc",
                "--databases-dir",
                str(tmp_path / "databases"),
                "--tools-dir",
                str(tmp_path / "tools"),
                "--runtime-dir",
                str(tmp_path / "runtime"),
            ]
        )
        == 0
    )

    assert not leftover.exists()
    assert [path for path in artifacts.iterdir() if path.is_dir()] == []


def test_gc_keeps_an_artifact_another_tool_references(tmp_path):
    store = make_databases(tmp_path, entries=[make_database()], tool_id="tool-1")
    _install(store, "mlst@1")
    other = make_databases(tmp_path, entries=[make_database()], tool_id="tool-2")

    gc_databases(tmp_path / "databases")

    assert other.views()[0].status == "installed"
    store.ref_path.unlink()
    gc_databases(tmp_path / "databases")
    artifacts = tmp_path / "databases" / "artifacts"
    assert [path.name for path in artifacts.iterdir() if path.is_dir()] == [
        hash_key("mlst@1")
    ]
