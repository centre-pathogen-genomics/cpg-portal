"""The bundle configuration read from ``--resources-dir``."""

import json
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from .databases import PackDatabase


class ToolConfig(BaseModel):
    id: str
    name: str
    version: str = ""
    description: str | None = None
    explanation_of_results_markdown: str | None = None
    # What the portal says about the tool: picture, links and badges.
    image: str | None = None
    url: str | None = None
    docs_url: str | None = None
    paper_doi: str | None = None
    license: str | None = None
    github_repo: str | None = None
    tags: list[str] = Field(default_factory=list)
    badges: list[dict] = Field(default_factory=list)
    command: str
    params: list[dict] = Field(default_factory=list)
    targets: list[dict] = Field(default_factory=list)
    timeline: list[dict] = Field(default_factory=list)
    setup_files: list[dict] = Field(default_factory=list)
    post_install: str | None = None
    min_cpus: int = 1
    max_cpus: int | None = None
    default_cpus: int | None = None

    @field_validator("version", mode="before")
    @classmethod
    def _empty_version(cls, value):
        return value or ""


class RuntimeConfig(BaseModel):
    arch: Literal["linux-arm64", "linux-amd64"]
    tag: str
    url: str
    sha256: str = Field(pattern=r"^[0-9a-fA-F]{64}$")


class RunnerConfig(BaseModel):
    schema_version: int = 1
    platform: str
    runtime: RuntimeConfig
    tool_name: str
    # The tool's own network policy: "internet"/"none" decide the per-run
    # default, "default" keeps the app's own choice. A pack from before the
    # field existed says nothing and behaves as "default".
    network: str = "default"


class Resources(BaseModel):
    """Everything the app needs from the download directory."""

    tool: ToolConfig
    runner: RunnerConfig
    environment_yml: Path | None = None
    # The databases the pack attached; a pack from before this feature has no
    # data.json and so carries none.
    data: list[PackDatabase] = Field(default_factory=list)

    @property
    def needs_environment(self) -> bool:
        return self.environment_yml is not None


def _read_json(path: Path) -> object:
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def load_tool(resources_dir: Path) -> ToolConfig:
    payload = _read_json(resources_dir / "tool.json")
    if isinstance(payload, dict) and isinstance(payload.get("tool"), dict):
        payload = payload["tool"]
    return ToolConfig.model_validate(payload)


class LegacyPackError(ValueError):
    """A pack made for CPG Runner 1.x, which ran tools in Docker."""


def load_runner(resources_dir: Path) -> RunnerConfig:
    payload = _read_json(resources_dir / "runner.json")
    if isinstance(payload, dict) and "runtime" not in payload:
        raise LegacyPackError(
            "This tool was added with CPG Runner 1.x. Remove it and add it "
            "again from the portal."
        )
    return RunnerConfig.model_validate(payload)


def load_data(resources_dir: Path) -> list[PackDatabase]:
    path = resources_dir / "data.json"
    if not path.is_file():
        return []
    try:
        payload = _read_json(path)
    except (OSError, ValueError):
        return []
    if not isinstance(payload, list):
        return []
    entries: list[PackDatabase] = []
    for item in payload:
        if not isinstance(item, dict):
            continue
        try:
            entries.append(PackDatabase.model_validate(item))
        except ValueError:
            continue
    return entries


def load_resources(resources_dir: Path) -> Resources:
    environment_yml = resources_dir / "environment.yml"
    return Resources(
        tool=load_tool(resources_dir),
        runner=load_runner(resources_dir),
        environment_yml=environment_yml if environment_yml.is_file() else None,
        data=load_data(resources_dir),
    )
