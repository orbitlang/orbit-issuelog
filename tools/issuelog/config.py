"""Load the project profile (issuelog.ini) and resolve the tracker paths.

The tracker directory is the one that holds issuelog.ini, README.md, GUIDE.md
and the component files. The tools live inside it (tools/issuelog/), so it is
found from this file's own location rather than from the working directory:
the commands work the same wherever they are launched from.

The target, the repository whose code is under test, is found by layout:

  embedded    the tracker lives inside the target (as issues/, for example):
              [project] root in issuelog.ini says where the target is, and it
              is the same on every machine, so it is committed.
  standalone  the tracker has a repository of its own, and the target is
              wherever each person cloned it. That path is per machine, so it
              is not in issuelog.ini but in issuelog.local.ini (never
              committed), written by 'il.py target PATH' or by the question
              asked on the first interactive run. Unset, it defaults to "..".

In both layouts the ISSUELOG_TARGET environment variable, then
issuelog.local.ini, override everything else.
"""

from __future__ import annotations

import configparser
import os
import shlex
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

from . import textfile

CONFIG_NAME = "issuelog.ini"
LOCAL_NAME = "issuelog.local.ini"  # per-machine settings, never committed
TARGET_ENV = "ISSUELOG_TARGET"
LAYOUTS = ("embedded", "standalone")
STANDALONE_DEFAULT_TARGET = ".."

# tools/issuelog/config.py -> parents[0] is tools/issuelog, [1] tools, [2] the tracker.
TRACKER_DIR = Path(__file__).resolve().parents[2]

COORDINATION_MODES = ("locks", "orchestrator")
POC_KINDS = ("source", "probe")


class ConfigError(Exception):
    """The profile is missing, malformed or refers to something unknown."""


@dataclass
class PocKind:
    """How to run the PoC files of one extension."""

    extension: str  # with the dot, e.g. ".py"
    kind: str  # "source": checked against its EXPECT line; "probe": exit 0 means pass
    comment: str  # line-comment marker that introduces the EXPECT line
    command: str  # command template, e.g. "{python} {file}"


@dataclass
class Config:
    tracker: Path
    root: Path  # the target repository: PoCs run from here
    name: str
    mode: str
    stale_after_hours: float
    build_env: str
    build_candidates: List[str]
    build_marker: str
    timeout: float
    poc_kinds: Dict[str, PocKind] = field(default_factory=dict)
    run_env: Dict[str, str] = field(default_factory=dict)
    env_commands: Dict[str, str] = field(default_factory=dict)
    site_output: str = ""  # where 'il.py site' writes, relative to the tracker
    layout: str = "embedded"
    # Where root came from: "env", "local" (issuelog.local.ini), "profile"
    # (issuelog.ini) or "default" (standalone with nothing set: "..").
    root_source: str = "profile"
    badge_output: str = ""  # the badge file, relative to the tracker; empty: no badge
    badge_label: str = ""   # left half of the badge; empty: "<name> issues"

    # Well-known locations inside the tracker.
    @property
    def readme(self) -> Path:
        return self.tracker / "README.md"

    @property
    def poc_dir(self) -> Path:
        return self.tracker / "poc"

    @property
    def claims_dir(self) -> Path:
        return self.tracker / "claims"

    @property
    def state_dir(self) -> Path:
        """Results kept between commands (last PoC run); never committed."""
        return self.tracker / "state"


def _split_list(value: str) -> List[str]:
    """Split a comma- or newline-separated value, dropping empty items."""
    items = value.replace("\n", ",").split(",")
    return [item.strip() for item in items if item.strip()]


def read_local_target(tracker: Path) -> str:
    """The target saved in issuelog.local.ini, or "" if none."""
    parser = configparser.ConfigParser(interpolation=None)
    try:
        parser.read(tracker / LOCAL_NAME, encoding="utf-8")
    except configparser.Error as exc:
        raise ConfigError(f"{tracker / LOCAL_NAME}: {exc}") from exc
    return parser.get("project", "target", fallback="").strip()


def save_local_target(tracker: Path, target: Path) -> Path:
    """Remember the target for this machine. Other local settings are kept."""
    path = tracker / LOCAL_NAME
    parser = configparser.ConfigParser(interpolation=None)
    parser.optionxform = str  # type: ignore[assignment]
    parser.read(path, encoding="utf-8")
    if not parser.has_section("project"):
        parser.add_section("project")
    parser.set("project", "target", target.as_posix())
    lines = ["# Settings for this machine only: never commit this file (GUIDE.md §1).", ""]
    for section in parser.sections():
        lines.append(f"[{section}]")
        lines.extend(f"{key} = {value}" for key, value in parser.items(section))
        lines.append("")
    textfile.write(path, "\n".join(lines))
    return path


def _resolve_target(tracker: Path, layout: str, profile_root: str):
    """The target directory and where it came from (see the module docstring).

    Relative paths are relative to the tracker, wherever the command runs.
    """
    from_env = os.environ.get(TARGET_ENV, "").strip()
    if from_env:
        return (tracker / from_env).resolve(), "env"
    local = read_local_target(tracker)
    if local:
        return (tracker / local).resolve(), "local"
    if layout == "standalone":
        return (tracker / STANDALONE_DEFAULT_TARGET).resolve(), "default"
    return (tracker / profile_root).resolve(), "profile"


def require_target(config: "Config") -> None:
    """Fail clearly when the target is missing, before running anything there."""
    if not config.root.is_dir():
        raise ConfigError(f"the target {config.root} does not exist ({describe_target_source(config)}); "
                          f"set it with: python tools/il.py target PATH")


def describe_target_source(config: "Config") -> str:
    return {
        "env": f"from the {TARGET_ENV} environment variable",
        "local": f"from {LOCAL_NAME}",
        "profile": f"from [project] root in {CONFIG_NAME}",
        "default": f"standalone layout, none set: assumed {STANDALONE_DEFAULT_TARGET}",
    }[config.root_source]


def load(tracker: Path = TRACKER_DIR) -> Config:
    path = tracker / CONFIG_NAME
    if not path.is_file():
        raise ConfigError(f"{path} not found")

    # interpolation=None: values may contain '%' (Windows variables, printf
    # formats) without configparser trying to expand them.
    # optionxform=str: keep the case of keys, needed for environment variable
    # names in [run.env].
    parser = configparser.ConfigParser(interpolation=None)
    parser.optionxform = str  # type: ignore[assignment]
    try:
        parser.read(path, encoding="utf-8")
    except configparser.Error as exc:
        raise ConfigError(f"{path}: {exc}") from exc

    def get(section: str, key: str, default: str = "") -> str:
        return parser.get(section, key, fallback=default).strip()

    mode = get("coordination", "mode", "locks")
    if mode not in COORDINATION_MODES:
        raise ConfigError(f"[coordination] mode must be one of {', '.join(COORDINATION_MODES)}, not '{mode}'")

    try:
        stale = float(get("coordination", "stale_after_hours", "24"))
        timeout = float(get("poc", "timeout", "30"))
    except ValueError as exc:
        raise ConfigError(f"{path}: {exc}") from exc

    layout = get("project", "layout", "embedded")
    if layout not in LAYOUTS:
        raise ConfigError(f"[project] layout must be one of {', '.join(LAYOUTS)}, not '{layout}'")
    root, root_source = _resolve_target(tracker, layout, get("project", "root", "."))

    config = Config(
        tracker=tracker,
        root=root,
        layout=layout,
        root_source=root_source,
        name=get("project", "name", "<Project name>"),
        mode=mode,
        stale_after_hours=stale,
        build_env=get("build", "env"),
        build_candidates=_split_list(get("build", "candidates")),
        build_marker=get("build", "marker"),
        timeout=timeout,
    )

    # Every [poc.<ext>] section describes one kind of PoC file.
    for section in parser.sections():
        if not section.startswith("poc."):
            continue
        extension = "." + section[len("poc."):]
        kind = get(section, "kind", "source")
        if kind not in POC_KINDS:
            raise ConfigError(f"[{section}] kind must be one of {', '.join(POC_KINDS)}, not '{kind}'")
        command = get(section, "command")
        if not command:
            raise ConfigError(f"[{section}] needs a command")
        config.poc_kinds[extension] = PocKind(extension, kind, get(section, "comment", "#"), command)

    config.site_output = get("site", "output", "site")
    # A missing key means the default; a key left empty turns the badge off.
    config.badge_output = get("badge", "output", "badge.svg")
    config.badge_label = get("badge", "label")

    if parser.has_section("run.env"):
        config.run_env = {key: value.strip() for key, value in parser.items("run.env")}
    if parser.has_section("env"):
        config.env_commands = {key: value.strip() for key, value in parser.items("env")}

    return config


def find_build_dir(config: Config) -> Optional[Path]:
    """Return the build directory the PoCs run against, or None if there is none.

    An explicit environment variable wins; otherwise the first candidate that
    holds the marker file (or simply exists, when no marker is configured).
    """
    if config.build_env:
        explicit = os.environ.get(config.build_env)
        if explicit:
            return Path(explicit).resolve()

    for candidate in config.build_candidates:
        directory = (config.root / candidate).resolve()
        target = directory / config.build_marker if config.build_marker else directory
        if target.exists():
            return directory
    return None


def placeholders(config: Config, build: Optional[Path], file: Optional[Path] = None) -> Dict[str, str]:
    """Values available as {name} in command templates and [run.env]."""
    values = {
        "python": sys.executable,
        "root": str(config.root),
        "tracker": str(config.tracker),
        "build": str(build) if build else "",
    }
    if file is not None:
        values["file"] = str(file)
    return values


def expand(template: str, values: Dict[str, str]) -> str:
    try:
        return template.format_map(values)
    except KeyError as exc:
        raise ConfigError(f"unknown placeholder {{{exc.args[0]}}} in '{template}'") from exc


def command_argv(template: str, values: Dict[str, str]) -> List[str]:
    """Turn a command template into an argument list.

    The template is split into words *before* the placeholders are filled in,
    so a path with spaces (common on Windows: C:\\Program Files\\...) stays a
    single argument and never needs quoting. Write paths inside the template
    itself with forward slashes: shlex treats a backslash as an escape.
    """
    return [expand(word, values) for word in shlex.split(template)]
