import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from cpg_runner.runtime import HostRuntime, LimaRuntime, WslRuntime, _loader


def config(sha="a" * 64, arch="linux-amd64"):
    return SimpleNamespace(
        sha256=sha, arch=arch, tag="test", url="https://example.test"
    )


def result(argv, code=0, stdout=b"", stderr=b""):
    return subprocess.CompletedProcess(argv, code, stdout, stderr)


class FakeHost(HostRuntime):
    """An in-memory guest: exercise the lifecycle without a VM or bwrap."""

    def __init__(self, path, tools_dir=None):
        super().__init__(path, tools_dir)
        self.files = set()
        self.children = {}
        self.calls = []
        self.fail_extract = False

    def _guest_probe(self, argv, *, timeout=30):
        self.calls.append(list(argv))
        if argv[:2] == ["test", "-f"]:
            return result(argv, 0 if argv[2] in self.files else 1)
        if argv[0] == "find":
            lines = "\n".join(self.children.get(argv[1], []))
            return result(argv, stdout=lines.encode())
        if argv[:2] == ["/bin/sh", "-c"] and "chmod -R" in argv[2]:
            self.files.discard(argv[-1])
            return result(argv)
        return result(argv)

    def _stream(self, argv, on_line):
        self.calls.append(list(argv))
        if argv[0] == "touch":
            self.files.add(argv[1])
        if argv[0] == "tar" and self.fail_extract:
            return 1
        return 0


def test_ensure_marks_only_completed_extraction_and_reuses_it(tmp_path):
    runtime = FakeHost(tmp_path / "runtime")
    cfg = config()
    runtime.fail_extract = True
    with pytest.raises(RuntimeError, match="extract"):
        runtime.ensure(cfg, tmp_path / "archive.tar.gz", lambda line: None)
    assert not runtime.installed(cfg)
    runtime.fail_extract = False
    runtime.ensure(cfg, tmp_path / "archive.tar.gz", lambda line: None)
    assert runtime.installed(cfg)
    extracts = [call for call in runtime.calls if call[0] == "tar"]
    assert len(extracts) == 2
    assert "--no-same-owner" in extracts[-1]
    assert "--no-same-permissions" in extracts[-1]
    assert "--exclude=./dev/*" in extracts[-1]
    assert "--exclude=dev/*" in extracts[-1]
    runtime.ensure(cfg, tmp_path / "archive.tar.gz", lambda line: None)
    assert len([call for call in runtime.calls if call[0] == "tar"]) == 2


def test_gc_preserves_referenced_roots_and_tool_environments(tmp_path):
    tools = tmp_path / "tools"
    pack = tools / "kept" / "pack"
    pack.mkdir(parents=True)
    (pack / "runner.json").write_text(json.dumps({"runtime": {"sha256": "a" * 64}}))
    runtime = FakeHost(tmp_path / "runtime")
    runtime.children = {
        f"{runtime.state}/conda": ["kept", "removed"],
        f"{runtime.state}/rootfs": [
            "a" * 16,
            "a" * 16 + ".ok",
            "b" * 16,
            "b" * 16 + ".ok",
        ],
    }
    runtime.gc(tools)
    removed = [
        call[-1]
        for call in runtime.calls
        if call[:2] == ["/bin/sh", "-c"] and "chmod -R" in call[2]
    ]
    assert removed == [
        f"{runtime.state}/conda/removed",
        f"{runtime.state}/rootfs/{'b' * 16}",
        f"{runtime.state}/rootfs/{'b' * 16}.ok",
    ]


def test_gc_keeps_roots_when_any_pack_is_unreadable(tmp_path):
    tools = tmp_path / "tools"
    (tools / "bad" / "pack").mkdir(parents=True)
    runtime = FakeHost(tmp_path / "runtime")
    runtime.children[f"{runtime.state}/rootfs"] = ["b" * 16]
    runtime.gc(tools)
    assert not any(
        call[0] == "find" and call[1].endswith("/rootfs") for call in runtime.calls
    )


@pytest.mark.parametrize(
    ("arch", "triplet", "loader"),
    [
        ("linux-arm64", "aarch64-linux-gnu", "ld-linux-aarch64.so.1"),
        ("linux-amd64", "x86_64-linux-gnu", "ld-linux-x86-64.so.2"),
    ],
)
def test_rootfs_bwrap_loader(arch, triplet, loader):
    library = f"/root/usr/lib/{triplet}"
    assert _loader("/root", arch) == [
        f"{library}/{loader}",
        "--library-path",
        library,
        "/root/usr/bin/bwrap",
    ]


def test_wsl_decodes_utf16_and_maps_only_drive_paths(tmp_path):
    calls = []

    def runner(argv, **kwargs):
        calls.append(argv)
        if "-l" in argv:
            return result(argv, stdout="Ubuntu\r\ncpg-runner\r\n".encode("utf-16-le"))
        return result(argv)

    runtime = WslRuntime(tmp_path, runner=runner)
    assert runtime._running()
    assert runtime.guest_path(r"C:\a\b c") == "/mnt/c/a/b c"
    assert runtime.guest_path(r"\\server\share\input") is None
    assert runtime.guest_path(r"C:relative") is None
    assert calls[-1] == ["wsl.exe", "-l", "-q", "--running"]


def test_gc_does_not_start_a_stopped_lima_instance(tmp_path):
    calls = []

    def runner(argv, **kwargs):
        calls.append(argv)
        return result(argv, stdout=b'{"name":"cpg-runner","status":"Stopped"}\n')

    runtime = LimaRuntime(tmp_path, runner=runner, binary="limactl")
    runtime.gc(tmp_path / "tools")
    assert all("start" not in call and "shell" not in call for call in calls)


def test_kill_before_launch_rejects_that_launch_and_can_be_reset(tmp_path):
    runtime = FakeHost(tmp_path)
    runtime.kill("install-tool")
    assert (
        runtime.exec(["echo", "should not run"], lambda line: None, name="install-tool")
        == 130
    )
    assert not any(
        call and call[0] == "/bin/sh" and "exec" in call[2] for call in runtime.calls
    )
    runtime.kill("install-tool")
    runtime.reset_cancellation("install-tool")
    assert runtime.exec(["echo", "run"], lambda line: None, name="install-tool") == 0


def test_wsl_missing_diagnosis_is_actionable(tmp_path):
    runtime = WslRuntime(
        tmp_path, runner=lambda argv, **kw: result(argv, 1, stderr=b"not installed")
    )
    report = runtime.diagnose()
    assert report["blocking"] == "wsl_missing"
    assert report["error"] == "not installed"
    assert report["actions"][0]["id"] == "install-wsl"
    assert not report["ready"]


def test_start_existing_lima_does_not_import_or_download(tmp_path):
    calls = []

    def runner(argv, **kwargs):
        calls.append(argv)
        if "list" in argv:
            return result(argv, stdout=b'{"status":"Stopped"}\n')
        return result(argv)

    runtime = LimaRuntime(tmp_path, runner=runner, binary="limactl")
    markers = tmp_path / "rootfs"
    markers.mkdir()
    (markers / ("a" * 16 + ".ok")).touch()
    assert runtime.start_if_installed(config())
    assert ["limactl", "start", "--tty=false", "cpg-runner"] in calls
    assert not any("create" in call or "shell" in call for call in calls)


def test_start_missing_lima_does_not_boot(tmp_path):
    calls = []

    def runner(argv, **kwargs):
        calls.append(argv)
        return result(argv, 1)

    runtime = LimaRuntime(tmp_path, runner=runner, binary="limactl")
    assert not runtime.start_if_installed(config())
    assert all("start" not in call and "create" not in call for call in calls)


def test_wsl_import_creates_user_and_configures_default(tmp_path):
    calls = []

    def runner(argv, **kwargs):
        calls.append(argv)
        if "-l" in argv:
            return result(argv, stdout="Other\r\n".encode("utf-16-le"))
        if "test" in argv:
            return result(argv, 1)
        return result(argv)

    runtime = WslRuntime(tmp_path, runner=runner)
    archive = tmp_path / "rootfs.tar.gz"
    runtime._ensure_started(archive, lambda line: None)
    assert [
        "wsl.exe",
        "--import",
        "cpg-runner",
        str(tmp_path / "wsl"),
        str(archive),
        "--version",
        "2",
    ] in calls
    setup = next(call for call in calls if "useradd -m -u 1000" in call[-1])
    assert "-u" in setup and setup[setup.index("-u") + 1] == "root"
    assert "appendWindowsPath=false" in setup[-1]
    assert ["wsl.exe", "--terminate", "cpg-runner"] in calls


def test_wsl_passes_guest_argv_without_a_second_shell(tmp_path):
    # Without --exec, wsl.exe joins the command line and hands it to the
    # distro's shell, which would expand `$1` in the pidfile wrapper.
    runtime = WslRuntime(tmp_path, runner=lambda argv, **kwargs: result(argv))
    command = runtime._command(["/bin/sh", "-c", 'echo $$ > "$1"', "sh", "a b"])
    assert "--" not in command
    exec_at = command.index("--exec")
    assert command[exec_at + 1 :] == [
        "/bin/sh",
        "-c",
        'exec "$@"',
        "sh",
        "/bin/sh",
        "-c",
        'echo $$ > "$1"',
        "sh",
        "a b",
    ]


def test_system_bwrap_falls_back_to_rootfs_loader_on_probe_failure(
    tmp_path, monkeypatch
):
    calls = []

    def runner(argv, **kwargs):
        calls.append(argv)
        return result(argv, 1, stderr=b"user namespaces denied")

    runtime = HostRuntime(tmp_path, runner=runner)
    monkeypatch.setattr(Path, "is_file", lambda self: str(self) == "/usr/bin/bwrap")
    assert runtime.bwrap(config()) == _loader(runtime.rootfs(config()), "linux-amd64")
    assert calls[-1] == [
        "/usr/bin/bwrap",
        "--unshare-user",
        "--ro-bind",
        "/",
        "/",
        "true",
    ]


def test_lima_reports_old_macos_and_rejects_unshared_paths(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "cpg_runner.runtime.platform.mac_ver", lambda: ("12.7.1", ("", "", ""), "")
    )
    monkeypatch.setattr(Path, "home", staticmethod(lambda: tmp_path / "home"))
    runtime = LimaRuntime(tmp_path / "runtime", binary="limactl")
    assert runtime.diagnose()["blocking"] == "unsupported_os"
    assert runtime.guest_path(tmp_path / "home" / "file name") == str(
        (tmp_path / "home" / "file name").resolve()
    )
    assert runtime.guest_path(tmp_path / "unshared" / "file") is None


def test_lima_creates_with_bounded_memory_and_packaged_template(tmp_path, monkeypatch):
    calls = []

    def runner(argv, **kwargs):
        calls.append(argv)
        if "list" in argv:
            return result(argv, 1)
        if argv[:3] == ["sysctl", "-n", "hw.memsize"]:
            return result(argv, stdout=str(64 * 1024**3).encode())
        return result(argv)

    monkeypatch.setattr("cpg_runner.runtime.os.cpu_count", lambda: 8)
    runtime = LimaRuntime(tmp_path, runner=runner, binary="limactl")
    runtime._ensure_started(tmp_path / "archive", lambda line: None)
    create = next(call for call in calls if "create" in call)
    assert "--memory=16" in create
    assert "--cpus=8" in create
    assert Path(create[-1]).name == "cpg-vm.yaml"
    assert ["limactl", "start", "--tty=false", "cpg-runner"] in calls
