from types import SimpleNamespace

import pytest

from cpg_runner.sandbox import build_sandbox, parse_env_file


class FakeRuntime:
    def rootfs(self, config):
        return "/state/rootfs/1234"

    def bwrap(self, config):
        return ["loader", "--library-path", "/libs", "bwrap"]


def _position(args, *items):
    return next(i for i in range(len(args)) if tuple(args[i : i + len(items)]) == items)


def test_sandbox_orders_rootfs_resolver_and_user_binds():
    args = build_sandbox(
        FakeRuntime(),
        SimpleNamespace(arch="linux-amd64"),
        binds=[("--ro-bind", "/host/input with spaces", "/inputs/input")],
        env={"CONDA_PKGS_DIRS": "/pkgs", "HOME": "/work"},
        tmp="/host/tmp",
        command="echo hello",
        chdir="/work",
    )
    assert args[:4] == ["loader", "--library-path", "/libs", "bwrap"]
    assert _position(args, "--ro-bind", "/state/rootfs/1234/etc", "/etc") < _position(
        args, "--ro-bind", "/etc/resolv.conf", "/etc/resolv.conf"
    )
    assert _position(args, "--dir", "/inputs") < _position(
        args, "--ro-bind", "/host/input with spaces", "/inputs/input"
    )
    assert ["--symlink", "usr/lib64", "/lib64"] == args[
        _position(args, "--symlink", "usr/lib64", "/lib64") : _position(
            args, "--symlink", "usr/lib64", "/lib64"
        )
        + 3
    ]
    assert _position(args, "--bind", "/host/tmp", "/tmp")
    assert _position(args, "--setenv", "HOME", "/work")
    assert _position(args, "--setenv", "CONDA_PKGS_DIRS", "/pkgs")
    assert args[-5:] == ["--chdir", "/work", "/bin/bash", "-c", "echo hello"]
    assert "--unshare-net" not in args


def test_offline_arm_sandbox_has_no_guest_dns_or_lib64():
    args = build_sandbox(
        FakeRuntime(),
        SimpleNamespace(arch="linux-arm64"),
        network=False,
        command="true",
    )
    assert "--unshare-net" in args
    assert "/etc/resolv.conf" not in args
    assert "/lib64" not in args
    assert _position(args, "--tmpfs", "/tmp")


def test_invalid_bind_is_rejected():
    with pytest.raises(ValueError):
        build_sandbox(
            FakeRuntime(),
            SimpleNamespace(arch="linux-arm64"),
            binds=[("--bind-try", "/tmp", "/work")],
            command="true",
        )


def test_env_file_preserves_values_and_ignores_comments(tmp_path):
    path = tmp_path / "database.env"
    path.write_text(
        "# comment\n  # another\n\nTOKEN=a=b c\nSPACED=  value with spaces  \nEMPTY=\n",
        encoding="utf-8",
    )
    assert parse_env_file(path) == {
        "TOKEN": "a=b c",
        "SPACED": "  value with spaces  ",
        "EMPTY": "",
    }
