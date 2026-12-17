"""Diagnose the Linux runtime and offer supported repair actions."""

import subprocess
from collections.abc import Callable
from typing import Any


class Doctor:
    def __init__(
        self, runtime: Any, *, run: Callable[..., Any] = subprocess.run
    ) -> None:
        self.runtime = runtime
        self.run = run

    def diagnose(self) -> dict[str, Any]:
        return self.runtime.diagnose()

    def run_action(self, action_id: str, emit: Callable[[str], None]) -> None:
        report = self.diagnose()
        if action_id not in {action["id"] for action in report["actions"]}:
            raise KeyError(action_id)
        if action_id != "install-wsl":
            raise KeyError(action_id)
        emit("Windows will ask for administrator permission to enable WSL.")
        try:
            result = self.run(
                [
                    "powershell.exe",
                    "-NoProfile",
                    "-Command",
                    (
                        "$ErrorActionPreference = 'Stop'; "
                        "Start-Process -FilePath 'wsl.exe' "
                        "-ArgumentList '--install', '--no-distribution' "
                        "-Verb RunAs -Wait -PassThru | ForEach-Object { exit $_.ExitCode }"
                    ),
                ],
                capture_output=True,
                check=False,
            )
        except OSError as exc:
            emit(str(exc))
            return
        for output in (result.stdout, result.stderr):
            if output:
                text = (
                    output.decode(errors="replace")
                    if isinstance(output, bytes)
                    else output
                )
                for line in text.splitlines():
                    emit(line)
        if result.returncode:
            emit("WSL installation failed.")
        else:
            emit("Restart Windows, then retry Linux runtime setup.")
