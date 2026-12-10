"""Execute tool commands inside an Apptainer container.

Tool commands are arbitrary pipelines defined by tool authors and driven by user
parameters, so they are executed in a sandbox container that only sees what a
run legitimately needs:

* ``/work`` - the run's working directory, read-write, where targets are written.
* ``/tmp`` - the run's scratch directory, read-write, discarded with the run.
* ``/inputs`` - the run's input files, read-only, one bind mount per file.
* ``/conda/<tool_id>`` - the tool's conda environment, read-only.
* the reference data directory (``SANDBOX_DATA_PATH``, ``/DB`` by default) -
  read-only, at the same path it has on the worker.

The container root filesystem is read-only, ``--containall`` gives it private
mount/PID/IPC/UTS namespaces with a minimal ``/dev`` and a cleaned environment,
``--no-privs`` drops all capabilities from the container process, and the
command runs as an unprivileged user (``SANDBOX_UID``) instead of the worker's
root. The rest of the worker - its filesystem, ``/storage``, its environment
with database credentials, other tools' environments - is not visible from
inside either way.

What the container can reach on the network is set by ``network``:

``none`` (default)
    Its own network namespace with a loopback interface only: no internet, no
    database, no redis, no nats.
``internet``
    A network namespace of its own, masqueraded out of the worker so it can
    download from the internet, with every private address dropped by
    ``scripts/sandbox_network_setup.sh``. Database, redis and nats stay out of
    reach. Requires the worker to apply those rules before it starts.
``host``
    The worker's network namespace, i.e. access to everything the worker can
    reach. Only useful for debugging a tool.
"""

import os
import shlex
import shutil
from collections.abc import Mapping, Sequence
from pathlib import Path

APPTAINER_BIN = "apptainer"

CONTAINER_WORK_DIR = "/work"
CONTAINER_TMP_DIR = "/tmp"
CONTAINER_INPUTS_DIR = "/inputs"

# CNI networks configured in the worker image, see container/*.conf.
LOOPBACK_NETWORK = "loopback"
INTERNET_NETWORK = "internet"

NETWORK_MODES = ("none", "internet", "host")

# Written by scripts/sandbox_setup.sh once the rules for the "internet" mode are
# in place, and checked here so a worker started without them cannot hand out a
# run that reaches the private networks.
NETWORK_READY_FILE = "/run/sandbox-network-ready"

# Same for the cgroup delegation that lets apptainer limit a run to its CPUs.
CGROUPS_READY_FILE = "/run/sandbox-cgroups-ready"

# Tool code runs as this user and group ("nobody" in the sandbox image), never
# as the worker's root. The worker is privileged, so a root process in the
# container keeps write access to uid-gated kernel files such as
# /proc/sys/kernel/core_pattern even with every capability dropped, which is a
# way out to the host. Anything a sandboxed command writes to has to belong to
# this user, see `give_to_sandbox`.
SANDBOX_UID = 65534
SANDBOX_GID = 65534


class SandboxError(Exception):
    """Raised when a run cannot be executed inside the sandbox."""


def conda_activation(conda_prefix: Path) -> str:
    """Shell snippet activating ``conda_prefix`` without conda being installed.

    The environment is mounted at the same path it has on the worker, so the
    interpreters, shebangs and hardcoded paths inside it keep working. Only
    ``CONDA_PREFIX``, ``PATH`` and the environment's own activation hooks have
    to be applied.
    """
    prefix = shlex.quote(str(conda_prefix))
    return (
        f"export CONDA_PREFIX={prefix}; "
        f"export PATH={prefix}/bin:$PATH; "
        'if [ -d "$CONDA_PREFIX/etc/conda/activate.d" ]; then '
        'for hook in "$CONDA_PREFIX"/etc/conda/activate.d/*.sh; do '
        'if [ -r "$hook" ]; then . "$hook"; fi; '
        "done; fi"
    )


def check_sandbox_image(image: str) -> None:
    """Raise :class:`SandboxError` if this worker cannot run the sandbox."""
    if shutil.which(APPTAINER_BIN) is None:
        raise SandboxError(
            f"'{APPTAINER_BIN}' was not found, it is required to run tools in a "
            "container"
        )
    if "://" not in image and not Path(image).exists():
        raise SandboxError(
            f"Sandbox image '{image}' was not found, build it with "
            "`scripts/build_sandbox_image.sh`"
        )


def check_sandbox_limits() -> None:
    """Raise :class:`SandboxError` if runs cannot be limited to their CPUs."""
    if not Path(CGROUPS_READY_FILE).exists():
        raise SandboxError(
            "This worker cannot limit runs to their CPUs, the cgroup rules are "
            "applied by `scripts/sandbox_setup.sh` when the worker starts"
        )


def check_sandbox_network(network: str) -> None:
    """Raise :class:`SandboxError` if ``network`` is not usable as requested."""
    if network != "internet":
        return
    if not Path(NETWORK_READY_FILE).exists():
        raise SandboxError(
            "Sandbox network mode 'internet' is not ready on this worker, the "
            "network rules are applied by `scripts/sandbox_network_setup.sh` "
            "when the worker starts"
        )


def give_to_sandbox(path: Path) -> None:
    """Make ``path`` and everything below it writable by the sandbox user.

    Symlinks are not followed, so a link the tree contains cannot hand a file
    elsewhere on the worker to the sandbox.
    """
    os.lchown(path, SANDBOX_UID, SANDBOX_GID)
    for root, dirs, files in os.walk(path):
        for name in (*dirs, *files):
            os.lchown(os.path.join(root, name), SANDBOX_UID, SANDBOX_GID)


def unshare_hardlinks(path: Path) -> None:
    """Replace every hard-linked regular file below ``path`` with its own copy.

    Conda hard links environment files to its shared package cache, so the
    same inode belongs to every environment that installed the package. Before
    a sandboxed command may write to one environment, its files must stop being
    the files of the others.
    """
    for root, _dirs, files in os.walk(path):
        for name in files:
            file_path = Path(root) / name
            if not file_path.is_symlink() and file_path.lstat().st_nlink > 1:
                copy = file_path.with_name(f".{name}.unshare")
                shutil.copy2(file_path, copy, follow_symlinks=False)
                os.replace(copy, file_path)


def exec_env(values: Mapping[str, str] | None = None) -> dict[str, str]:
    """Environment of the ``apptainer exec`` process.

    Only what apptainer itself needs from the worker, nothing of its secrets.
    ``values`` reach the command inside the container through apptainer's
    ``APPTAINERENV_`` prefix, which ``--containall`` keeps. They are not on the
    command line, so secrets among them do not show up in the process list.
    """
    env = {
        "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
        "LANG": "C.UTF-8",
    }
    if "HOME" in os.environ:
        env["HOME"] = os.environ["HOME"]
    for name, value in (values or {}).items():
        env[f"APPTAINERENV_{name}"] = value
    return env


def _exec_args(*, cpus: int | None, network: str, dns: str) -> list[str]:
    if network not in NETWORK_MODES:
        raise SandboxError(
            f"Unknown sandbox network mode '{network}', expected one of "
            f"{', '.join(NETWORK_MODES)}"
        )
    argv = [
        APPTAINER_BIN,
        "exec",
        "--containall",
        "--no-privs",
        # The second gid sets the supplementary groups: without it the process
        # keeps root's group 0.
        "--security",
        f"uid:{SANDBOX_UID},gid:{SANDBOX_GID}:{SANDBOX_GID}",
    ]
    if cpus is not None:
        # The run only gets the CPUs it reserved, the scheduler hands the rest
        # to other runs.
        argv += ["--cpus", str(cpus)]
    if network == "none":
        argv += ["--net", f"--network={LOOPBACK_NETWORK}"]
    elif network == "internet":
        argv += ["--net", f"--network={INTERNET_NETWORK}", "--dns", dns]
    return argv


def _shell(command: str) -> list[str]:
    # The sandbox user's home is not writable; tools that keep caches or
    # config under $HOME get the scratch directory instead.
    return ["/bin/bash", "-c", f"export HOME={CONTAINER_TMP_DIR}; {command}"]


def sandbox_exec_command(
    *,
    image: str,
    work_dir: Path,
    tmp_dir: Path,
    inputs_dir: Path,
    input_files: Mapping[str, Path],
    conda_prefix: Path | None,
    data_path: Path | None,
    data_mounts: Sequence[tuple[Path, str]] = (),
    cpus: int,
    network: str,
    dns: str,
    command: str,
) -> list[str]:
    """Build the ``apptainer exec`` argv for a single run.

    ``work_dir`` and ``tmp_dir`` must belong to the sandbox user, see
    `give_to_sandbox`.
    """
    argv = _exec_args(cpus=cpus, network=network, dns=dns)
    argv += [
        "--pwd",
        CONTAINER_WORK_DIR,
        "--bind",
        f"{work_dir}:{CONTAINER_WORK_DIR}",
        "--bind",
        f"{tmp_dir}:{CONTAINER_TMP_DIR}",
        "--bind",
        f"{inputs_dir}:{CONTAINER_INPUTS_DIR}:ro",
    ]
    for name, location in input_files.items():
        argv += ["--bind", f"{location}:{CONTAINER_INPUTS_DIR}/{name}:ro"]
    if conda_prefix is not None:
        argv += ["--bind", f"{conda_prefix}:{conda_prefix}:ro"]
    if data_path is not None:
        # Legacy reference data keeps its path, so existing commands work.
        argv += ["--bind", f"{data_path}:{data_path}:ro"]
    for host_path, container_path in data_mounts:
        # A selected artifact is mounted at the stable path the command sees.
        argv += ["--bind", f"{host_path}:{container_path}:ro"]
    argv += [image, *_shell(command)]
    return argv


def sandbox_install_command(
    *,
    image: str,
    writable: Sequence[Path],
    tmp_dir: Path,
    pwd: Path,
    dns: str,
    command: str,
) -> list[str]:
    """Build the ``apptainer exec`` argv for an install-time command.

    Tool post-install and database install commands run in the same sandbox as
    a run, with internet access and, read-write at the same path they have on
    the worker, only the directories they install into (``writable``). Each of
    them and ``tmp_dir`` must belong to the sandbox user.
    """
    argv = _exec_args(cpus=None, network=INTERNET_NETWORK, dns=dns)
    argv += ["--pwd", str(pwd), "--bind", f"{tmp_dir}:{CONTAINER_TMP_DIR}"]
    for path in writable:
        argv += ["--bind", f"{path}:{path}"]
    argv += [image, *_shell(command)]
    return argv
