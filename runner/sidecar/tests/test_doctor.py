import subprocess

import pytest
from support import FakeRuntime

from cpg_runner.doctor import Doctor


def test_doctor_returns_runtime_diagnosis():
    runtime = FakeRuntime()
    assert Doctor(runtime).diagnose() == runtime.diagnose()


def test_install_wsl_requests_elevation_and_restart():
    runtime = FakeRuntime(available=False)
    runtime.diagnose = lambda: {
        "actions": [{"id": "install-wsl", "label": "Install WSL"}],
    }
    calls = []

    def run(argv, **kwargs):
        calls.append((argv, kwargs))
        return subprocess.CompletedProcess(argv, 0, stdout=b"enabled\n", stderr=b"")

    lines = []
    Doctor(runtime, run=run).run_action("install-wsl", lines.append)
    assert calls[0][0][:2] == ["powershell.exe", "-NoProfile"]
    command = calls[0][0][-1]
    assert "-Verb RunAs" in command
    assert "--install" in command and "--no-distribution" in command
    assert "enabled" in lines
    assert any("Restart Windows" in line for line in lines)


def test_install_wsl_failure_is_not_reported_as_success():
    runtime = FakeRuntime(available=False)
    runtime.diagnose = lambda: {"actions": [{"id": "install-wsl"}]}
    lines = []
    doctor = Doctor(
        runtime,
        run=lambda argv, **kwargs: subprocess.CompletedProcess(argv, 1, b"", b"failed"),
    )
    doctor.run_action("install-wsl", lines.append)
    assert "WSL installation failed." in lines
    assert not any("Restart Windows" in line for line in lines)


def test_unoffered_action_is_rejected():
    with pytest.raises(KeyError):
        Doctor(FakeRuntime()).run_action("install-wsl", lambda line: None)
