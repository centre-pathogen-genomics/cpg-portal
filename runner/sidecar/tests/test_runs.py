import os
import shutil
from datetime import datetime, timezone
from pathlib import Path

import pytest

from cpg_runner.runs import RunFolderExists, RunManager, TERMINAL_STATUSES
from cpg_runner.state import StateStore
from support import (
    BlockingDocker,
    WritingDocker,
    _work_dir,
    make_databases,
    make_runner,
    make_tool,
    wait_for,
)


def _store(tmp_path, tool):
    store = StateStore(
        tmp_path / "data",
        tool_name=tool.name,
        documents_dir=tmp_path / "documents",
        default_cpus=1,
    )
    store.ensure_dirs()
    store.save_settings(store.default_settings())
    return store


def _manager(tmp_path, tool, docker):
    return RunManager(
        tool=tool,
        runner=make_runner(),
        docker=docker,
        store=_store(tmp_path, tool),
        resources_dir=tmp_path / "resources",
        databases=make_databases(tmp_path, tool_id=tool.id),
    )


def _work_root(record):
    """The work folder inside the run's own output folder."""
    return Path(record.output_dir) / ".cpg_work"


def _keep_work(manager):
    store = manager.store
    store.save_settings(
        store.load_settings().model_copy(update={"clean_work_dir": False})
    )


def test_completed_run_copies_outputs_and_streams_status(tmp_path):
    docker = WritingDocker()
    manager = _manager(tmp_path, make_tool(), docker)
    record = manager.start({}, 1)
    wait_for(lambda: manager.get(record.id).status in TERMINAL_STATUSES)

    record = manager.get(record.id)
    assert record.status == "completed"
    assert record.exit_code == 0
    assert "line one" in record.stdout
    assert record.command == "printf hi > out.txt"
    output = Path(record.output_dir)
    assert output.name == record.name
    assert (output / "results" / "out.txt").read_text() == "hi"
    assert record.files[0].name == "out.txt"
    assert record.files[0].size == 2
    assert record.files[0].file_type == "text"

    history, _ = manager.subscribe(record.id)
    statuses = [message["status"] for message in history if message["type"] == "status"]
    assert statuses[0] == "pending"
    assert "running" in statuses
    assert statuses[-1] == "completed"
    assert docker.run_args[0][:3] == ["docker", "run", "--rm"]


def test_output_files_carry_their_targets_type(tmp_path):
    """The type comes from the target that matched, not from the suffix."""
    tool = make_tool(
        targets=[
            {"path": "out.txt", "target_type": "text", "required": True},
            {"path": "table.csv", "target_type": "csv", "required": True},
        ]
    )
    docker = WritingDocker(files={"out.txt": "hi", "table.csv": "a,b\n"})
    manager = _manager(tmp_path, tool, docker)
    record = manager.start({}, 1)
    wait_for(lambda: manager.get(record.id).status in TERMINAL_STATUSES)

    record = manager.get(record.id)
    assert record.status == "completed"
    assert {file.name: file.file_type for file in record.files} == {
        "out.txt": "text",
        "table.csv": "csv",
    }


def test_group_target_collects_matches_into_a_group(tmp_path):
    tool = make_tool(
        command="printf a > a.fasta; printf b > b.fasta",
        targets=[
            {
                "path": "*.fasta",
                "target_type": "fasta",
                "required": True,
                "group": True,
                "name": "assemblies",
            }
        ],
    )
    docker = WritingDocker(files={"a.fasta": "a", "b.fasta": "b"})
    manager = _manager(tmp_path, tool, docker)
    record = manager.start({}, 1)
    wait_for(lambda: manager.get(record.id).status in TERMINAL_STATUSES)

    record = manager.get(record.id)
    assert record.status == "completed"
    assert {file.name: file.group for file in record.files} == {
        "a.fasta": "assemblies",
        "b.fasta": "assemblies",
    }


def test_required_target_missing_fails(tmp_path):
    docker = WritingDocker(write=False)
    manager = _manager(tmp_path, make_tool(), docker)
    record = manager.start({}, 1)
    wait_for(lambda: manager.get(record.id).status in TERMINAL_STATUSES)
    record = manager.get(record.id)
    assert record.status == "failed"
    assert record.error.startswith("Missing required target(s): out.txt")


def test_cancel_removes_container_and_marks_cancelled(tmp_path):
    docker = BlockingDocker()
    manager = _manager(tmp_path, make_tool(), docker)
    record = manager.start({}, 1)
    assert docker.started.wait(5)
    manager.cancel(record.id)
    assert manager.get(record.id).status == "cancelled"
    docker.release.set()
    wait_for(lambda: manager.get(record.id).finished_at is not None)
    assert manager.get(record.id).status == "cancelled"
    assert f"cpg-runner-run-{record.id}" in docker.removed


def test_output_folder_is_named_after_the_run(tmp_path):
    docker = WritingDocker()
    manager = _manager(tmp_path, make_tool(), docker)
    record = manager.start({}, 1, name="first pass")
    wait_for(lambda: manager.get(record.id).status in TERMINAL_STATUSES)
    output = Path(manager.get(record.id).output_dir)
    assert output.name == "first pass"
    assert output.parent == Path(manager.store.load_settings().output_dir)


def test_a_run_name_is_made_safe_for_a_folder(tmp_path):
    docker = WritingDocker()
    manager = _manager(tmp_path, make_tool(), docker)
    record = manager.start({}, 1, name="run:1/2")
    wait_for(lambda: manager.get(record.id).status in TERMINAL_STATUSES)
    assert Path(manager.get(record.id).output_dir).name == "run_1_2"


def test_a_duplicate_run_name_is_refused(tmp_path):
    docker = WritingDocker()
    manager = _manager(tmp_path, make_tool(), docker)
    first = manager.start({}, 1, name="same")
    wait_for(lambda: manager.get(first.id).status in TERMINAL_STATUSES)

    with pytest.raises(RunFolderExists):
        manager.start({}, 1, name="same")


def test_overwrite_output_replaces_the_folder(tmp_path):
    docker = WritingDocker()
    manager = _manager(tmp_path, make_tool(), docker)
    first = manager.start({}, 1, name="same")
    wait_for(lambda: manager.get(first.id).status in TERMINAL_STATUSES)
    leftover = Path(first.output_dir) / "leftover.txt"
    leftover.write_text("old")
    manager.store.save_settings(
        manager.store.load_settings().model_copy(update={"overwrite_output": True})
    )

    second = manager.start({}, 1, name="same")
    wait_for(lambda: manager.get(second.id).status in TERMINAL_STATUSES)
    assert manager.get(second.id).status == "completed"
    assert Path(second.output_dir) == Path(first.output_dir)
    assert not leftover.exists()
    assert (Path(second.output_dir) / "results" / "out.txt").is_file()


def test_a_reused_run_folder_keeps_the_directories_it_mounts(tmp_path):
    """A work directory deleted and re-created stops being mountable.

    Docker Desktop's file sharing remembers approved directories, and a path
    that was deleted then re-created in its place is invisible to the daemon:
    the run dies with "bind source path does not exist". Reusing a folder must
    therefore empty its mounted directories, not replace them.
    """
    docker = WritingDocker()
    manager = _manager(tmp_path, make_tool(), docker)
    first = manager.start({}, 1, name="same")
    wait_for(lambda: manager.get(first.id).status in TERMINAL_STATUSES)

    work_dirs = [_work_root(first) / name for name in ("work", "tmp")]
    before = [path.stat().st_ino for path in work_dirs]
    stale = work_dirs[0] / "stale.txt"
    stale.write_text("old")
    manager.store.save_settings(
        manager.store.load_settings().model_copy(update={"overwrite_output": True})
    )

    second = manager.start({}, 1, name="same")
    wait_for(lambda: manager.get(second.id).status in TERMINAL_STATUSES)
    assert manager.get(second.id).status == "completed"
    assert [path.stat().st_ino for path in work_dirs] == before
    assert not stale.exists()


def test_a_run_folder_deleted_outside_the_app_is_shown_to_docker_again(tmp_path):
    """Docker Desktop keeps a deleted folder's old identity until its parent is
    mounted again, so a run that recreates the folder of a deleted one must
    refresh that parent first; a reused folder needs nothing."""
    docker = WritingDocker()
    manager = _manager(tmp_path, make_tool(), docker)
    manager.store.save_settings(
        manager.store.load_settings().model_copy(update={"overwrite_output": True})
    )
    first = manager.start({}, 1, name="same")
    wait_for(lambda: manager.get(first.id).status in TERMINAL_STATUSES)
    run_folder = Path(first.output_dir)
    assert len(docker.refreshed) == 1
    assert run_folder.is_relative_to(docker.refreshed[0])
    assert docker.refreshed[0].is_dir()

    reused = manager.start({}, 1, name="same")
    wait_for(lambda: manager.get(reused.id).status in TERMINAL_STATUSES)
    assert len(docker.refreshed) == 1

    shutil.rmtree(run_folder)  # what deleting it in the file manager does
    again = manager.start({}, 1, name="same")
    wait_for(lambda: manager.get(again.id).status in TERMINAL_STATUSES)
    assert manager.get(again.id).status == "completed"
    assert docker.refreshed[1:] == [run_folder.parent]


def _seq_tool():
    return make_tool(
        command="cat {{ seq }} > out.txt",
        params=[
            {
                "name": "seq",
                "param_type": "file",
                "allowed_file_types": ["fasta"],
            }
        ],
        targets=[
            {"path": "out.txt", "target_type": "text", "required": True},
            {"path": "*.fasta", "target_type": "fasta", "required": False},
        ],
    )


def test_inputs_are_mounted_beside_work_and_linked_into_it(tmp_path):
    """Docker Desktop on macOS refuses a file mount inside /work ("outside of
    rootfs"), so the user's file is mounted at /inputs and its name in the work
    directory links there: not copied, and never collected as an output."""

    class LinkDocker(WritingDocker):
        def __init__(self) -> None:
            super().__init__()
            self.link_at_start: str | None = None

        def run(self, args, on_line) -> int:
            link = _work_dir(args) / "input.fasta"
            if link.is_symlink():
                self.link_at_start = os.readlink(link)
            return super().run(args, on_line)

    docker = LinkDocker()
    manager = _manager(tmp_path, _seq_tool(), docker)
    _keep_work(manager)
    source = tmp_path / "input.fasta"
    source.write_text(">a\nACGT\n")
    record = manager.start({"seq": [str(source)]}, 1)
    wait_for(lambda: manager.get(record.id).status in TERMINAL_STATUSES)

    finished = manager.get(record.id)
    assert finished.status == "completed"
    argv = docker.run_args[0]
    assert f"type=bind,source={source},target=/inputs/input.fasta,readonly" in argv
    assert not any("target=/work/" in arg for arg in argv)
    assert docker.link_at_start == "/inputs/input.fasta"
    assert [file.name for file in finished.files] == ["out.txt"]
    assert not (_work_root(record) / "inputs").exists()
    assert source.read_text() == ">a\nACGT\n"
    assert finished.params["seq"] == "input.fasta"
    # Kept for a rerun, which offers the very same files again.
    assert finished.param_files == {"seq": [str(source)]}


def test_windows_mounts_inputs_inside_work(tmp_path, monkeypatch):
    """A symlink needs Developer Mode on Windows, where a file mount inside
    /work works: the file is mounted under its name, nothing is linked."""
    monkeypatch.setattr("cpg_runner.runs.LINK_INPUTS", False)
    docker = WritingDocker()
    manager = _manager(tmp_path, _seq_tool(), docker)
    _keep_work(manager)
    source = tmp_path / "input.fasta"
    source.write_text(">a\nACGT\n")
    record = manager.start({"seq": [str(source)]}, 1)
    wait_for(lambda: manager.get(record.id).status in TERMINAL_STATUSES)

    assert manager.get(record.id).status == "completed"
    argv = docker.run_args[0]
    assert f"type=bind,source={source},target=/work/input.fasta,readonly" in argv
    work = _work_root(record) / "work"
    assert not (work / "input.fasta").is_symlink()
    assert not (work / "input.fasta").exists()


def test_setup_files_are_rendered(tmp_path):
    tool = make_tool(
        command="true",
        params=[{"name": "x", "param_type": "str", "default": "value"}],
        setup_files=[{"name": "config.txt", "content": "x={{ x }}"}],
        targets=[],
    )
    manager = _manager(tmp_path, tool, WritingDocker())
    _keep_work(manager)
    record = manager.start({}, 1)
    wait_for(lambda: manager.get(record.id).status in TERMINAL_STATUSES)
    assert manager.get(record.id).status == "completed"
    work = _work_root(record) / "work"
    assert (work / "config.txt").read_text() == "x=value"


def test_a_run_keeps_the_given_name_or_names_itself(tmp_path):
    manager = _manager(tmp_path, make_tool(), WritingDocker())

    named = manager.start({}, 1, name="  my run  ")
    assert named.name == "my run"

    unnamed = manager.start({}, 1)
    # Named after the tool and the day, numbered after the runs before it.
    assert unnamed.name == f"my tool-{datetime.now(timezone.utc):%Y%m%d}-002"


def test_a_local_run_may_use_more_cpus_than_the_tool_allows(tmp_path):
    """The tool's maximum is the portal's limit, not this computer's."""
    manager = _manager(tmp_path, make_tool(max_cpus=2), WritingDocker())
    record = manager.start({}, 8)
    assert record.cpus == 8
    wait_for(lambda: manager.get(record.id).status in TERMINAL_STATUSES)


def test_a_run_still_gets_the_tools_minimum(tmp_path):
    manager = _manager(tmp_path, make_tool(min_cpus=4), WritingDocker())
    record = manager.start({}, 1)
    assert record.cpus == 4
    wait_for(lambda: manager.get(record.id).status in TERMINAL_STATUSES)


def test_a_run_works_in_the_output_folder_and_cleans_up_afterwards(tmp_path):
    docker = WritingDocker()
    manager = _manager(tmp_path, make_tool(), docker)
    record = manager.start({}, 1)
    wait_for(lambda: manager.get(record.id).status in TERMINAL_STATUSES)

    work_mount = next(
        arg for arg in docker.run_args[0] if arg.endswith(",target=/work")
    )
    work_dir = Path(work_mount.split("source=", 1)[1].split(",", 1)[0])
    assert work_dir == _work_root(record) / "work"

    finished = manager.get(record.id)
    assert finished.status == "completed"
    assert finished.work_dir is None
    # The results and the report stay; the work folder goes with the run.
    output = Path(finished.output_dir)
    assert (output / "results" / "out.txt").read_text() == "hi"
    assert (output / "README.md").is_file()
    work_root = output / ".cpg_work"
    assert work_root.is_dir()
    assert not any(any(path.iterdir()) for path in work_root.iterdir())


def test_the_work_folder_can_be_kept(tmp_path):
    manager = _manager(tmp_path, make_tool(), WritingDocker())
    _keep_work(manager)
    record = manager.start({}, 1)
    wait_for(lambda: manager.get(record.id).status in TERMINAL_STATUSES)

    finished = manager.get(record.id)
    assert finished.work_dir == str(_work_root(record))
    assert (Path(finished.work_dir) / "work" / "out.txt").read_text() == "hi"
    assert (Path(finished.output_dir) / "results" / "out.txt").is_file()


def test_outputs_come_with_their_provenance(tmp_path):
    resources = tmp_path / "resources"
    resources.mkdir()
    (resources / "environment.yml").write_text("channels: [conda-forge]\n")
    tool = make_tool(
        post_install="conda install -y fastqc",
        explanation_of_results_markdown="## What you get\n\nOne row per gene.",
    )
    manager = RunManager(
        tool=tool,
        runner=make_runner(),
        docker=WritingDocker(),
        store=_store(tmp_path, tool),
        resources_dir=resources,
        databases=make_databases(tmp_path, tool_id=tool.id),
    )
    record = manager.start({}, 1)
    wait_for(lambda: manager.get(record.id).status in TERMINAL_STATUSES)
    record = manager.get(record.id)
    assert record.status == "completed"

    output = Path(record.output_dir)
    readme = (output / "README.md").read_text()
    assert readme.startswith(f"# {record.name}")
    assert "**Method** — `my tool` 1.2" in readme
    assert "**Run** — " in readme
    assert "1 CPU" in readme
    assert "network access on" in readme
    assert "One row per gene." in readme
    assert "`results/out.txt`" in readme
    assert (output / "log.txt").read_text() == record.stdout
    assert (output / "environment.yml").read_text() == "channels: [conda-forge]\n"

    install = output / "install.sh"
    script = install.read_text()
    assert script.startswith("#!/usr/bin/env bash")
    assert "env create --yes --file environment.yml --prefix ./env" in script
    assert "conda install -y fastqc" in script
    assert os.access(install, os.X_OK)

    command = output / "command.sh"
    assert command.read_text().splitlines()[0] == "#!/usr/bin/env bash"
    assert 'export PATH="$PWD/env/bin:$PATH"' in command.read_text()
    assert "printf hi > out.txt" in command.read_text()
    # The container's own activation would not resolve here.
    assert "/conda/" not in command.read_text()
    assert os.access(command, os.X_OK)
    # The post-install step lives in install.sh, not in a second script.
    assert not (output / "post_install.sh").exists()

    assert "## Reproducing this run" in readme
    assert "./install.sh" in readme
    assert "./command.sh" in readme
    assert "`install.sh`" in readme


def test_a_tool_without_environment_or_post_install_saves_what_it_has(tmp_path):
    manager = _manager(tmp_path, make_tool(), WritingDocker())
    record = manager.start({}, 1)
    wait_for(lambda: manager.get(record.id).status in TERMINAL_STATUSES)

    readme = (Path(manager.get(record.id).output_dir) / "README.md").read_text()
    assert "does not describe its results" in readme
    output = Path(manager.get(record.id).output_dir)
    assert not (output / "environment.yml").exists()
    assert not (output / "install.sh").exists()
    assert (output / "log.txt").is_file()
    assert "## Reproducing this run" in readme
    assert "./command.sh" in readme
    assert "runtime image" in readme


def test_a_failed_run_still_reports_itself(tmp_path):
    manager = _manager(tmp_path, make_tool(), WritingDocker(write=False))
    record = manager.start({}, 1)
    wait_for(lambda: manager.get(record.id).status in TERMINAL_STATUSES)

    failed = manager.get(record.id)
    assert failed.status == "failed"
    output = Path(failed.output_dir)
    readme = (output / "README.md").read_text()
    assert "## Failure" in readme
    assert "Missing required target(s): out.txt" in readme
    assert (output / "log.txt").is_file()
    assert (output / "command.sh").is_file()
    work_root = output / ".cpg_work"
    assert work_root.is_dir()
    assert not any(any(path.iterdir()) for path in work_root.iterdir())


def test_the_readme_names_the_method_without_the_tools_marketing(tmp_path):
    tool = make_tool(
        image="https://example.org/ngmaster.png",
        url="https://github.com/MDU-PHL/ngmaster",
        docs_url="https://example.org/docs",
        paper_doi="10.1099/mgen.0.000076",
        license="GPL-3.0",
        github_repo="MDU-PHL/ngmaster",
        tags=["AMR detection", "cpg"],
        badges=[
            {"badge": "https://img.shields.io/badge/py3-py", "url": "https://x.test"}
        ],
    )
    manager = _manager(tmp_path, tool, WritingDocker())
    record = manager.start({}, 1)
    wait_for(lambda: manager.get(record.id).status in TERMINAL_STATUSES)

    readme = (Path(manager.get(record.id).output_dir) / "README.md").read_text()
    # The analysis is the subject; the software's picture and badges are not.
    assert "example.org/ngmaster.png" not in readme
    assert "img.shields.io" not in readme
    assert "#AMR detection" not in readme
    assert "#cpg" not in readme
    # The method is named, with its version and where to read more.
    assert "**Method** — `my tool` 1.2 · [docs](https://example.org/docs)" in readme
    assert "[source](https://github.com/MDU-PHL/ngmaster)" in readme
    assert "[DOI](https://doi.org/10.1099/mgen.0.000076)" in readme
    assert "GPL-3.0" in readme


def test_the_readme_records_the_inputs_the_analysis_ran_on(tmp_path):
    tool = make_tool(
        params=[
            {"name": "sample", "param_type": "file", "required": True},
            {"name": "min_length", "param_type": "int", "default": 50},
        ],
    )
    sample = tmp_path / "sample.fastq"
    sample.write_text("@read\nACGT\n")
    manager = _manager(tmp_path, tool, WritingDocker())
    record = manager.start({"sample": [str(sample)], "min_length": 80}, 1)
    wait_for(lambda: manager.get(record.id).status in TERMINAL_STATUSES)

    readme = (Path(manager.get(record.id).output_dir) / "README.md").read_text()
    assert "## Inputs" in readme
    assert "| Parameter | Value |" in readme
    assert f"| `sample` | `{sample}` |" in readme
    assert "| `min_length` | `80` |" in readme
