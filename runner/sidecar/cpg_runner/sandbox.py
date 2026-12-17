"""Build bubblewrap commands without touching the host or the guest."""

from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .config import RuntimeConfig
    from .runtime import Runtime


def parse_env_file(path: str | Path) -> dict[str, str]:
    """Read KEY=VALUE lines, retaining the entire value without shell parsing."""
    values: dict[str, str] = {}
    for line in Path(path).read_text(encoding="utf-8").split("\n"):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if not key:
            raise ValueError("An environment variable name cannot be empty")
        values[key] = value
    return values


_DEFAULT_ENV = {
    "PATH": "/opt/conda/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
    "HOME": "/tmp",
    "LANG": "C.UTF-8",
    "LC_ALL": "C.UTF-8",
    "PYTHONUNBUFFERED": "1",
}


def build_sandbox(
    runtime: "Runtime",
    config: "RuntimeConfig",
    *,
    binds: Iterable[tuple[str, str, str]] = (),
    env: Mapping[str, str] | None = None,
    network: bool = True,
    chdir: str = "/work",
    command: str,
    tmp: str | None = None,
) -> list[str]:
    """Return argv; all source paths must already be visible in the guest."""
    root = runtime.rootfs(config).rstrip("/")
    args = [
        *runtime.bwrap(config),
        "--die-with-parent",
        "--new-session",
        "--unshare-user",
        "--unshare-pid",
        "--unshare-ipc",
        "--unshare-uts",
        "--unshare-cgroup",
    ]
    if not network:
        args.append("--unshare-net")
    for directory in ("usr", "etc", "opt", "var"):
        args.extend(("--ro-bind", f"{root}/{directory}", f"/{directory}"))
    for link in ("bin", "sbin", "lib"):
        args.extend(("--symlink", f"usr/{link}", f"/{link}"))
    if config.arch == "linux-amd64":
        args.extend(("--symlink", "usr/lib64", "/lib64"))
    if network:
        args.extend(("--ro-bind", "/etc/resolv.conf", "/etc/resolv.conf"))
    args.extend(("--proc", "/proc", "--dev", "/dev"))
    args.extend(
        ("--bind", str(tmp), "/tmp") if tmp is not None else ("--tmpfs", "/tmp")
    )
    for directory in ("/work", "/inputs", "/conda"):
        args.extend(("--dir", directory))
    for option, source, destination in binds:
        if option not in ("--bind", "--ro-bind"):
            raise ValueError(f"Unsupported bind option: {option}")
        args.extend((option, str(source), str(destination)))
    args.append("--clearenv")
    values = {**_DEFAULT_ENV, **(env or {})}
    for key, value in values.items():
        args.extend(("--setenv", key, str(value)))
    args.extend(("--chdir", chdir, "/bin/bash", "-c", command))
    return args
