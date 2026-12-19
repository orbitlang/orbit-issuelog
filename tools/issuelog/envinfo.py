"""Describe the environment a test ran in, for the **Found:** line of a finding."""

from __future__ import annotations

import platform
import subprocess
from datetime import date
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from .config import Config, command_argv, placeholders


def _first_line(argv: List[str], cwd: Path) -> Optional[str]:
    """First non-empty output line of a command, or None if it fails."""
    try:
        completed = subprocess.run(argv, cwd=str(cwd), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if completed.returncode != 0:
        return None
    for line in completed.stdout.decode("utf-8", errors="replace").splitlines():
        if line.strip():
            return line.strip()
    return None


def revision(root: Path) -> str:
    """Short commit hash of the repository, marked '-dirty' with local changes.

    Only changes to tracked files count: untracked files, such as a standalone
    tracker cloned inside the target's directory, do not change what is built.
    """
    commit = _first_line(["git", "rev-parse", "--short", "HEAD"], root)
    if commit is None:
        return "no git revision"
    try:
        status = subprocess.run(["git", "status", "--porcelain", "--untracked-files=no"], cwd=str(root), stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, timeout=10).stdout
    except (OSError, subprocess.TimeoutExpired):
        status = b""
    return f"{commit}-dirty" if status.strip() else commit


def system() -> str:
    """e.g. 'Linux 6.8 x86_64', 'Windows 11 AMD64', 'macOS 14.5 arm64'."""
    name = platform.system()
    if name == "Darwin":
        return f"macOS {platform.mac_ver()[0]} {platform.machine()}"
    release = platform.release().split("-")[0]
    return f"{name} {release} {platform.machine()}"


def collect(config: Config) -> Tuple[str, str, Dict[str, str]]:
    """(revision, system, extra) where extra holds the [env] commands' answers."""
    extra = {}
    values = placeholders(config, None)
    for label, template in config.env_commands.items():
        answer = _first_line(command_argv(template, values), config.root) if template else None
        extra[label] = answer or "unavailable"
    return revision(config.root), system(), extra


def found_line(config: Config) -> str:
    """A ready **Found:** line; the build type and tools are left to the author."""
    rev, sys_name, extra = collect(config)
    details = ", ".join([sys_name] + list(extra.values()))
    return f"**Found:** {date.today().isoformat()} · {rev} · {details} · **Reproducibility:** <always | N of M runs | not reproduced>"
