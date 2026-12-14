"""Pure builders for the ``docker run`` commands the sidecar issues."""

from collections.abc import Sequence
from pathlib import Path

from app.sandbox import CONTAINER_INPUTS_DIR

CONDA_VOLUME_PREFIX = "cpg-runner-conda-"
# conda downloads every package into this cache; sharing it between tools means
# the second environment reuses the first one's downloads.
CONDA_PKGS_VOLUME = "cpg-runner-conda-pkgs"


def conda_volume_name(tool_id: str) -> str:
    return f"{CONDA_VOLUME_PREFIX}{tool_id}"


def run_container_name(run_id: str) -> str:
    return f"cpg-runner-run-{run_id}"


def install_container_name(tool_id: str) -> str:
    return f"cpg-runner-install-{tool_id}"


DATA_CONTAINER_PREFIX = "cpg-runner-data-"


def data_container_name(tool_id: str) -> str:
    return f"{DATA_CONTAINER_PREFIX}{tool_id}"


def build_run_args(
    *,
    docker_bin: str,
    run_id: str,
    cpus: int,
    network: bool,
    work_dir: str | Path,
    tmp_dir: str | Path,
    image_tag: str,
    shell_command: str,
    tool_id: str | None = None,
    input_files: Sequence[tuple[str, str]] = (),
    data_mounts: Sequence[tuple[str | Path, str]] = (),
    nested_inputs: bool = False,
) -> list[str]:
    """The argv for one run.

    ``input_files`` are the chosen files as (host path, name the tool sees),
    each mounted read-only as ``/inputs/<name>``: the file the user picked,
    never a copy of it. The caller links that name into the work directory.
    With ``nested_inputs`` they are mounted as ``/work/<name>`` instead, which
    Docker Desktop on macOS refuses. ``data_mounts`` are the installed
    databases as (host directory, container path), also read-only.
    """
    inputs_dir = "/work" if nested_inputs else CONTAINER_INPUTS_DIR
    args = [
        docker_bin,
        "run",
        "--rm",
        "--name",
        run_container_name(run_id),
        "--cpus",
        str(cpus),
        "--network",
        "bridge" if network else "none",
        "--mount",
        f"type=bind,source={work_dir},target=/work",
        "--mount",
        f"type=bind,source={tmp_dir},target=/tmp",
    ]
    for source, name in input_files:
        args += [
            "--mount",
            f"type=bind,source={source},target={inputs_dir}/{name},readonly",
        ]
    for host, target in data_mounts:
        args += [
            "--mount",
            f"type=bind,source={host},target={target},readonly",
        ]
    if tool_id is not None:
        args += [
            "--mount",
            (
                f"type=volume,source={conda_volume_name(tool_id)},"
                f"target=/conda/{tool_id},readonly"
            ),
        ]
    args += [
        "-e",
        "PYTHONUNBUFFERED=1",
        "--workdir",
        "/work",
        image_tag,
        "/bin/bash",
        "-c",
        shell_command,
    ]
    return args


def build_env_create_args(
    *,
    docker_bin: str,
    tool_id: str,
    image_tag: str,
    environment_yml: str | Path,
) -> tuple[list[str], str]:
    target = f"/conda/{tool_id}"
    command = (
        f"set -euo pipefail; mamba env create --yes -f /tmp/environment.yml -p {target}"
    )
    args = [
        docker_bin,
        "run",
        "--rm",
        "--name",
        install_container_name(tool_id),
        "--mount",
        f"type=bind,source={environment_yml},target=/tmp/environment.yml,readonly",
        "--mount",
        f"type=volume,source={conda_volume_name(tool_id)},target={target}",
        "--mount",
        f"type=volume,source={CONDA_PKGS_VOLUME},target=/opt/conda/pkgs",
        "-e",
        "PYTHONUNBUFFERED=1",
        image_tag,
        "/bin/bash",
        "-lc",
        command,
    ]
    return args, command


def build_post_install_args(
    *,
    docker_bin: str,
    tool_id: str,
    image_tag: str,
    post_install: str,
) -> tuple[list[str], str]:
    target = f"/conda/{tool_id}"
    command = (
        f"set -euo pipefail; source /opt/conda/bin/activate {target}; {post_install}"
    )
    args = [
        docker_bin,
        "run",
        "--rm",
        "--name",
        install_container_name(tool_id),
        "--mount",
        f"type=volume,source={conda_volume_name(tool_id)},target={target}",
        "-e",
        "PYTHONUNBUFFERED=1",
        image_tag,
        "/bin/bash",
        "-lc",
        command,
    ]
    return args, command


def build_data_install_args(
    *,
    docker_bin: str,
    tool_id: str,
    image_tag: str,
    artifact_dir: Path,
    config_dir: Path,
    env_file: Path,
    install_command: str,
) -> list[str]:
    """The argv that runs one database version's install into a staging tree.

    Database installs always get network access: they download data, and they
    are not the tool's own runs, so the per-run network setting does not apply.
    """
    return [
        docker_bin,
        "run",
        "--rm",
        "--name",
        data_container_name(tool_id),
        "--network",
        "bridge",
        "--mount",
        f"type=bind,source={artifact_dir},target=/data",
        "--mount",
        f"type=bind,source={config_dir},target=/config",
        "--env-file",
        str(env_file),
        "--workdir",
        "/data",
        image_tag,
        "/bin/bash",
        "-lc",
        install_command,
    ]


def build_clean_args(*, docker_bin: str, image_tag: str) -> list[str]:
    """Command that clears the shared package cache with libmamba itself.

    Preferred over deleting the volume: it needs no coordination with a
    concurrent install (which holds the volume mounted), and it is what
    libmamba's own "your package cache may be corrupted" error recommends.
    """
    return [
        docker_bin,
        "run",
        "--rm",
        "--mount",
        f"type=volume,source={CONDA_PKGS_VOLUME},target=/opt/conda/pkgs",
        "-e",
        "PYTHONUNBUFFERED=1",
        image_tag,
        "/bin/bash",
        "-lc",
        "mamba clean --all --yes",
    ]


def build_share_refresh_args(
    *, docker_bin: str, image_tag: str, host_dir: str | Path
) -> list[str]:
    """A container that only mounts ``host_dir`` read-only, then exits.

    Docker Desktop caches the host directories it has shared. A directory
    deleted outside Docker and created again at the same path stays invisible
    to the daemon, with everything below it: a bind source there fails with
    "bind source path does not exist" until Docker restarts. Mounting an
    existing parent makes the daemon look at its children again.
    """
    return [
        docker_bin,
        "run",
        "--rm",
        "--network",
        "none",
        "--mount",
        f"type=bind,source={host_dir},target=/share,readonly",
        image_tag,
        "true",
    ]
