"""Create component files and finding skeletons in the format of GUIDE.md.

The skeletons hold placeholders in <angle brackets>: the author replaces them
before the finding counts as filed.
"""

from __future__ import annotations

import re
from datetime import date
from typing import List, Optional

from . import claims, model, readme, textfile
from .config import Config
from .envinfo import found_line

STEM_RE = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")
PREFIX_RE = re.compile(r"[A-Z][A-Z0-9]*")


class ScaffoldError(Exception):
    pass


def component_header(name: str, description: str, prefix: str, stem: str) -> List[str]:
    return [
        f"# {name}: bug report",
        "",
        f"**Component:** {description} · **ID prefix:** `{prefix}`",
        f"**PoCs:** [`poc/{stem}/`](poc/{stem}/) · **Last reviewed:** {date.today().isoformat()}",
        "**Status:** OPEN · PARTIAL · FIXED · WONTFIX, see [GUIDE.md](GUIDE.md).",
        "",
        "---",
        "",
    ]


def new_component(config: Config, stem: str, prefix: str, description: str) -> str:
    if not STEM_RE.fullmatch(stem):
        raise ScaffoldError(f"'{stem}' is not a lowercase kebab-case name")
    if not PREFIX_RE.fullmatch(prefix):
        raise ScaffoldError(f"'{prefix}' is not an uppercase prefix")
    path = config.tracker / f"{stem}.md"
    # Compare case-insensitively: on Windows and macOS "readme.md" is README.md.
    if path.name.lower() in {n.lower() for n in model.NON_COMPONENT_FILES}:
        raise ScaffoldError(f"{path.name} is reserved")
    if path.exists():
        raise ScaffoldError(f"{path.name} already exists")
    for component in model.load_components(config.tracker):
        if component.prefix == prefix:
            raise ScaffoldError(f"prefix {prefix} is already used by {component.path.name}")

    content = "\n".join(component_header(stem, description, prefix, stem)).rstrip("\n") + "\n"
    textfile.write(path, content)
    (config.poc_dir / stem).mkdir(parents=True, exist_ok=True)
    readme.update_index(config)
    return path.name


def finding_skeleton(finding_id: str, title: str, severity: str, location: str, found: str) -> List[str]:
    return [
        f"## {finding_id}: {title}",
        f"**Severity:** {severity} · **Status:** OPEN · **Location:** {location}",
        found,
        "",
        "<What the code does, why it is wrong, and what the user sees.>",
        "",
        "**PoC:** <link to poc/... and the observed result, marked (confirmed live)>",
        "",
        "**Fix:** <a concrete remedy; say if a probe fix confirmed it>",
        "",
        "---",
        "",
    ]


def new_finding(config: Config, stem: str, title: str, severity: str, location: str, agent: Optional[str] = None) -> str:
    path = config.tracker / f"{stem}.md"
    if not path.is_file():
        raise ScaffoldError(f"{path.name} does not exist: create it with 'il.py new-component'")
    if severity.split()[0] not in model.SEVERITIES:
        raise ScaffoldError(f"severity must start with one of {', '.join(model.SEVERITIES)}")
    claims.require_owner(config.claims_dir, stem, agent)

    component = model.parse_component(path)
    if not component.prefix:
        raise ScaffoldError(f"{path.name} has no ID prefix in its header")
    finding_id = f"{component.prefix}-{component.next_number():03d}"

    lines = path.read_text(encoding="utf-8").splitlines()
    # Newest first: the finding goes right after the header's '---' rule,
    # which is the first rule outside a code block.
    rule = next((i for i, line in model.outside_code(lines) if line.strip() == "---"), None)
    if rule is None:
        raise ScaffoldError(f"{path.name} has no '---' rule closing its header")
    insert_at = rule + 1
    while insert_at < len(lines) and not lines[insert_at].strip():
        insert_at += 1

    skeleton = finding_skeleton(finding_id, title, severity, location or "`<file:line>` (`<function>`)", found_line(config))
    updated = lines[:rule + 1] + [""] + skeleton + lines[insert_at:]
    textfile.write(path, "\n".join(updated).rstrip("\n") + "\n")
    readme.update_index(config)
    return finding_id
