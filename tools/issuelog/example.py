"""Remove the guided example and prepare the tracker for real use ('il.py init').

The example is everything listed in example-manifest.txt, plus the README
lines between these two markers:

    <!-- issuelog:example:begin -->
    ...
    <!-- issuelog:example:end -->

Removing it is a one-way step, so 'init' lists what it will delete and asks
for confirmation unless --yes is given.
"""

from __future__ import annotations

import re
import shutil
from pathlib import Path
from typing import List, Optional

from . import claims, readme, textfile
from .config import CONFIG_NAME, Config

MANIFEST = "example-manifest.txt"
BEGIN = "<!-- issuelog:example:begin -->"
END = "<!-- issuelog:example:end -->"
NAME_PLACEHOLDER = "<Project name>"


class ExampleError(Exception):
    pass


def manifest_paths(config: Config) -> List[Path]:
    """Paths listed in the manifest, refused if any points outside the tracker."""
    manifest = config.tracker / MANIFEST
    if not manifest.is_file():
        return []
    paths = []
    for raw in manifest.read_text(encoding="utf-8").splitlines():
        entry = raw.strip()
        if not entry or entry.startswith("#"):
            continue
        path = (config.tracker / entry).resolve()
        # Safety net: a manifest edited by mistake (or "../") must never make
        # init delete files of the host project.
        if config.tracker.resolve() not in path.parents:
            raise ExampleError(f"{MANIFEST}: '{entry}' is outside the tracker directory")
        paths.append(path)
    return paths


def strip_example_blocks(lines: List[str]) -> List[str]:
    kept, inside = [], False
    for line in lines:
        marker = line.strip()
        if marker == BEGIN:
            inside = True
        elif marker == END:
            inside = False
        elif not inside:
            kept.append(line)
    if inside:
        raise ExampleError(f"README.md: '{BEGIN}' without '{END}'")
    # A removed block leaves the blank lines around it side by side: keep one.
    return [line for i, line in enumerate(kept) if line.strip() or i == 0 or kept[i - 1].strip()]


def plan(config: Config) -> List[Path]:
    """What init would delete, for the confirmation prompt."""
    return [p for p in manifest_paths(config) if p.exists()]


def init(config: Config, name: str = "", layout: Optional[str] = None) -> List[str]:
    """Delete the example, clean the README, optionally set the project name.

    Returns a list of human-readable actions taken.
    """
    actions = []
    for path in plan(config):
        if path.is_dir():
            shutil.rmtree(path)
        else:
            path.unlink()
        actions.append(f"deleted {path.relative_to(config.tracker)}")

    manifest = config.tracker / MANIFEST
    if manifest.exists():
        manifest.unlink()
        actions.append(f"deleted {MANIFEST}")

    with claims.readme_lock(config.claims_dir):
        text = config.readme.read_text(encoding="utf-8")
        lines = readme.restore_placeholders(strip_example_blocks(text.splitlines()))
        updated = "\n".join(lines) + "\n"
        if name:
            updated = updated.replace(NAME_PLACEHOLDER, name)
        if updated != text:
            textfile.write(config.readme, updated)
            actions.append("cleaned README.md")

    profile = config.tracker / CONFIG_NAME
    content = profile.read_text(encoding="utf-8")
    updated = content
    if name:
        updated = updated.replace(NAME_PLACEHOLDER, name)
    if layout and layout != config.layout:
        # Rewrite only the value of the existing key, keeping its comments.
        updated, count = re.subn(r"(?m)^layout\s*=.*$", f"layout = {layout}", updated, count=1)
        if not count:
            updated = updated.replace("[project]\n", f"[project]\nlayout = {layout}\n", 1)
    if updated != content:
        textfile.write(profile, updated)
        actions.append(f"updated {CONFIG_NAME}" + (f" (layout: {layout})" if layout and layout != config.layout else ""))

    if readme.update_index(config):
        actions.append("rebuilt the README index")
    return actions
