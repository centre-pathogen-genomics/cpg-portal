import asyncio
import os
import shutil
import signal
from collections.abc import Awaitable, Callable, Collection, Mapping
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

import yaml

_CONDA_CHANNEL_URL = "https://conda.anaconda.org/"

POST_INSTALL_HEADER = "\n--- POST INSTALL ---\n"


def _failure_log(output: str, what: str, returncode: int) -> str:
    """``output`` of a failed command, followed by how it ended.

    A command can die without printing why (a kill by the OOM killer, a
    script exiting non-zero silently), so the exit status is the only trace.
    """
    reason = f"exit code {returncode}"
    # Negative: killed while we waited on it; above 128: a shell reporting
    # its child was killed (apptainer passes that status through).
    signum = -returncode if returncode < 0 else returncode - 128
    if signum > 0:
        try:
            reason += f", killed by {signal.Signals(signum).name}"
        except ValueError:
            pass
        if signum == signal.SIGKILL:
            reason += " (out of memory?)"
    return f"{output}\n\n{what} failed with {reason}".lstrip()


def _channel_name(channel: str) -> str:
    channel = channel.strip().rstrip("/")
    if channel.startswith(_CONDA_CHANNEL_URL):
        return channel[len(_CONDA_CHANNEL_URL) :]
    return channel


def environment_policy_problems(
    env_dict: Mapping[str, Any],
    *,
    allowed_channels: Collection[str],
    allowed_git_sources: Collection[str],
) -> list[str]:
    """Why ``env_dict`` may not be installed, or an empty list if it may.

    Creating an environment runs conda install scripts and pip source builds
    on the worker, so a channel (in ``channels`` or a ``channel::package``
    dependency) must be one of ``allowed_channels``, a pip requirement must
    name a PyPI package (pip is limited to wheels when it installs, see
    `CondaEnvManger.create`), and a ``git+`` requirement must start with one of
    ``allowed_git_sources``.
    """
    allowed = set(allowed_channels) | {"nodefaults"}
    git_sources = [source.rstrip("/").lower() + "/" for source in allowed_git_sources]
    problems = []

    def check_channel(channel: str) -> None:
        if _channel_name(channel) not in allowed:
            problems.append(
                f"Channel `{channel}` is not allowed; use one of "
                f"{', '.join(sorted(allowed_channels))}"
            )

    for channel in env_dict.get("channels") or []:
        check_channel(str(channel))
    for dependency in env_dict.get("dependencies") or []:
        if isinstance(dependency, str):
            if "::" in dependency:
                check_channel(dependency.split("::", 1)[0])
            continue
        pip = dependency.get("pip") if isinstance(dependency, Mapping) else None
        if pip is None or len(dependency) != 1:
            problems.append(f"Dependency `{dependency}` is not supported")
            continue
        for requirement in pip:
            requirement = str(requirement).strip()
            if requirement.startswith("git+"):
                url = requirement[len("git+") :].lower()
                if not any(url.startswith(source) for source in git_sources):
                    problems.append(
                        f"pip requirement `{requirement}` is not from an allowed "
                        "git source"
                    )
            elif requirement.startswith("-") or any(
                char in requirement for char in ("/", "\\", "@")
            ):
                problems.append(
                    f"pip requirement `{requirement}` must name a PyPI package; "
                    "URLs, paths and pip options are not allowed"
                )
    return problems


class CondaEnvMangerError(Exception):
    pass


class CondaEnvMangerInstallError(CondaEnvMangerError):
    pass


class CondaEnvMangerRemoveError(CondaEnvMangerError):
    pass


class CondaEnvManger:
    """Conda environment"""

    def __init__(
        self,
        path: Path,
        env_dict: dict,
        post_install_command: str = None,
        version: str | None = None,
        post_install_runner: Callable[[Path, str], Awaitable[tuple[int, str]]]
        | None = None,
    ):
        """``post_install_runner(prefix, command)`` runs the post-install
        command, returning its exit code and output; without one the command
        runs on this machine with the environment activated."""
        self.env_dict = env_dict
        self.post_install_command = post_install_command
        self.path = path
        self.activate_command = f"source /opt/conda/bin/activate '{self.path}'"
        self.version = version
        self.post_install_runner = post_install_runner

    @property
    def is_created(self):
        return self.path.exists()

    @property
    def env_yaml_str(self) -> str:
        yaml_str = yaml.dump(self.env_dict, default_flow_style=False)
        if self.version:
            yaml_str = self.format_with_version(yaml_str)
        return yaml_str

    def format_with_version(self, s: str) -> str:
        if not self.version:
            return s
        return s.replace("{{version}}", self.version).replace(
            "{{ version }}", self.version
        )

    async def _run_command(self, cmd, cwd=None, env=None):
        proc = await asyncio.create_subprocess_shell(
            cmd,
            cwd=cwd,
            env=env,
            shell=True,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            executable="/bin/bash",
        )
        stdout, _ = await proc.communicate()
        return proc.returncode, stdout.decode(errors="replace").strip()

    async def _run_post_install(self):
        command = self.format_with_version(self.post_install_command)
        if self.post_install_runner is not None:
            returncode, stdout = await self.post_install_runner(self.path, command)
        else:
            returncode, stdout = await self._run_command(
                f"{self.activate_command}; {command}", cwd=self.path
            )
        if returncode != 0:
            raise CondaEnvMangerInstallError(
                _failure_log(stdout, "Post-install command", returncode)
            )
        return stdout

    async def create(self):
        with NamedTemporaryFile(suffix=".yaml") as tmp:
            tmp.write(self.env_yaml_str.encode())
            tmp.flush()  # Ensure all data is written before the file is used.
            print(f"Environment file path: {tmp.name}")
            print(f"Environment file content:\n{self.env_yaml_str}")
            command = f"mamba env create --yes --quiet -f {tmp.name} -p {self.path}"
            # PyPI packages only as wheels: building an sdist runs its code as
            # root here. Direct `git+` requirements are still built; which of
            # them are allowed is checked before (`environment_policy_problems`).
            returncode, stdout = await self._run_command(
                command, env={**os.environ, "PIP_ONLY_BINARY": ":all:"}
            )
            if returncode != 0:
                raise CondaEnvMangerInstallError(
                    _failure_log(stdout, "mamba env create", returncode)
                )
            if self.post_install_command:
                try:
                    post_install_stdout = await self._run_post_install()
                except CondaEnvMangerInstallError as e:
                    print(f"Failed to run post install command: {e}")
                    try:
                        await self.remove()
                    except CondaEnvMangerRemoveError as remove_error:
                        print(f"Removing the failed environment failed: {remove_error}")
                    # The environment's own output belongs in the log too.
                    raise CondaEnvMangerInstallError(
                        f"{stdout}{POST_INSTALL_HEADER}{e}"
                    ) from e
                stdout += f"{POST_INSTALL_HEADER}{post_install_stdout}"
        return stdout

    async def update(self) -> str:
        """Run the post-install command again, leaving the environment alone."""
        if not self.path.exists():
            raise CondaEnvMangerError(f"Conda environment '{self.path}' does not exist")
        if not self.post_install_command:
            return "No post-install command to run."
        return await self._run_post_install()

    async def remove(self) -> None:
        if not self.path.exists():
            raise CondaEnvMangerRemoveError(
                f"Conda environment '{self.path}' does not exist"
            )
        # Deleting the directory, instead of `conda env remove`, does not run
        # the pre-unlink scripts inside the environment, which the sandboxed
        # post-install command could write, as root.
        try:
            await asyncio.to_thread(shutil.rmtree, self.path)
        except OSError as e:
            raise CondaEnvMangerRemoveError(str(e)) from e

    async def pin(self) -> str:
        if not self.path.exists():
            raise CondaEnvMangerError(f"Conda environment '{self.path}' does not exist")
        command = f"conda env export -p {self.path} --no-builds"
        returncode, stdout = await self._run_command(command)
        if returncode != 0:
            raise CondaEnvMangerError(stdout)
        return stdout
