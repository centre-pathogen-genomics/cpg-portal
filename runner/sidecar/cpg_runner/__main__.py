"""Start the sidecar: uvicorn on loopback, one READY line on stdout."""

import argparse
import json
import os
import sys
import threading
import time
from pathlib import Path

import uvicorn

from .api import create_app
from .config import LegacyPackError, load_resources
from .databases import DatabaseStore, gc_databases
from .doctor import Doctor
from .installer import Installer
from .runs import RunManager
from .runtime import make_runtime
from .state import StateStore


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="cpg-runner")
    parser.add_argument("--port", type=int, default=0)
    # Validated in main(), so --gc can run without a tool to serve.
    parser.add_argument("--data-dir")
    parser.add_argument("--documents-dir")
    parser.add_argument("--resources-dir")
    parser.add_argument("--databases-dir")
    parser.add_argument("--runtime-dir")
    parser.add_argument("--tools-dir")
    parser.add_argument(
        "--gc",
        action="store_true",
        help="Collect unreferenced databases, environments and root filesystems, then exit",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.gc:
        for flag, value in (
            ("--databases-dir", args.databases_dir),
            ("--tools-dir", args.tools_dir),
            ("--runtime-dir", args.runtime_dir),
        ):
            if not value:
                print(f"{flag} is required with --gc", file=sys.stderr)
                return 2
        gc_databases(Path(args.databases_dir))
        make_runtime(Path(args.runtime_dir), Path(args.tools_dir)).gc(
            Path(args.tools_dir)
        )
        return 0
    token = os.environ.get("CPG_RUNNER_TOKEN")
    if not token:
        print("CPG_RUNNER_TOKEN is required", file=sys.stderr)
        return 2
    for flag, value in (
        ("--data-dir", args.data_dir),
        ("--documents-dir", args.documents_dir),
        ("--resources-dir", args.resources_dir),
        ("--databases-dir", args.databases_dir),
        ("--runtime-dir", args.runtime_dir),
    ):
        if not value:
            print(f"{flag} is required", file=sys.stderr)
            return 2

    resources_dir = Path(args.resources_dir)
    try:
        resources = load_resources(resources_dir)
    except LegacyPackError as exc:
        print(exc, file=sys.stderr)
        return 3
    databases = DatabaseStore(
        databases_dir=Path(args.databases_dir),
        tool_id=resources.tool.id,
        pack_entries=resources.data,
    )
    store = StateStore(
        Path(args.data_dir),
        tool_name=resources.tool.name,
        documents_dir=Path(args.documents_dir),
        default_cpus=resources.tool.default_cpus or resources.tool.min_cpus,
    )
    store.ensure_dirs()

    # The pack says whether the tool's runs may reach the internet; seed the
    # per-run network choice from it the first time, so a tool configured
    # offline stays offline until its owner changes the setting.
    store.apply_network_default(resources.runner.network)

    runtime = make_runtime(Path(args.runtime_dir), Path(args.data_dir).parent.parent)
    try:
        runtime.start_if_installed(resources.runner.runtime)
    except RuntimeError as exc:
        print(f"Could not start Linux runtime: {exc}", file=sys.stderr)
    doctor = Doctor(runtime)
    installer = Installer(
        resources=resources,
        runtime=runtime,
        doctor=doctor,
        store=store,
        databases=databases,
    )
    runs = RunManager(
        tool=resources.tool,
        runner=resources.runner,
        runtime=runtime,
        store=store,
        resources_dir=resources_dir,
        databases=databases,
    )
    app = create_app(
        token=token,
        tool=resources.tool,
        runner=resources.runner,
        runtime=runtime,
        doctor=doctor,
        installer=installer,
        runs=runs,
        store=store,
        databases=databases,
        environment_yml=(
            resources.environment_yml.read_text()
            if resources.environment_yml is not None
            else None
        ),
    )

    config = uvicorn.Config(app, host="127.0.0.1", port=args.port, log_level="info")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started and thread.is_alive():
        time.sleep(0.02)
    if not server.started:
        print("CPG Runner sidecar failed to start", file=sys.stderr)
        return 1

    sockets = server.servers[0].sockets
    port = sockets[0].getsockname()[1]
    print(f"CPG_RUNNER_READY {json.dumps({'port': port})}", flush=True)
    try:
        while thread.is_alive():
            thread.join(0.5)
    except KeyboardInterrupt:
        server.should_exit = True
        thread.join()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
