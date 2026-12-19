"""Write the README index: regenerate the component table, append to the log.

The component table is never edited by hand: it is rebuilt from the component
files, so its counts cannot drift. Existing rows keep their order (creation
order); components without a row are appended at the end.
"""

from __future__ import annotations

from datetime import date
from typing import List

from . import claims, model, textfile
from .config import Config

PLACEHOLDER = "*(none yet)*"
TABLE_HEADER = ["| File | Component | Findings (open/total) |", "|---|---|---|"]
EMPTY_ROW = f"| {PLACEHOLDER} | | |"


class ReadmeError(Exception):
    pass


def format_count(open_count: int, total: int, wontfix: int) -> str:
    text = f"{open_count}/{total}"
    return f"{text} (+{wontfix} WONTFIX)" if wontfix else text


def index_rows(config: Config, lines: List[str]) -> List[str]:
    components = {c.path.name: c for c in model.load_components(config.tracker)}

    # Keep the current row order, then add the components that have no row yet.
    order = [row.file for row in model.read_index(lines) if row.file in components]
    order += sorted(name for name in components if name not in order)

    rows = []
    for name in order:
        component = components[name]
        description = component.description or "(no **Component:** line)"
        prefix = f" (prefix `{component.prefix}`)" if component.prefix else ""
        rows.append(f"| [{name}]({name}) | {description}{prefix} | {format_count(*component.counts())} |")
    return rows or [EMPTY_ROW]


def _read(config: Config) -> List[str]:
    if not config.readme.is_file():
        raise ReadmeError(f"{config.readme} not found")
    return config.readme.read_text(encoding="utf-8").splitlines()


def _write(config: Config, lines: List[str]) -> None:
    textfile.write(config.readme, "\n".join(lines) + "\n")


def _bounds(lines: List[str], title: str):
    bounds = model.section_bounds(lines, title)
    if bounds is None:
        raise ReadmeError(f"README.md has no '## {title}' section")
    return bounds


def update_index(config: Config) -> bool:
    """Rebuild the component table. Returns True if the README changed."""
    with claims.readme_lock(config.claims_dir):
        lines = _read(config)
        start, end = _bounds(lines, "Index")

        # The table is the block of '|' lines in the section that is not inside
        # an HTML comment (the comment shows the row format and must stay).
        table = [i for i, line in model.visible_lines(lines, start, end) if line.startswith("|")]
        new_table = TABLE_HEADER + index_rows(config, lines)
        if table:
            first, last = table[0], table[-1]
            updated = lines[:first] + new_table + lines[last + 1:]
        else:
            # No table yet: put it at the end of the section, before its trailing blank lines.
            insert_at = end
            while insert_at > start and not lines[insert_at - 1].strip():
                insert_at -= 1
            updated = lines[:insert_at] + [""] + new_table + lines[insert_at:]

        if updated == lines:
            return False
        _write(config, updated)
        return True


def append_log(config: Config, text: str, day: str = "") -> str:
    """Append '- YYYY-MM-DD: text' at the end of the review log."""
    entry = f"- {day or date.today().isoformat()}: {text.strip()}"
    with claims.readme_lock(config.claims_dir):
        lines = _read(config)
        _insert_at_section_end(lines, *_bounds(lines, "Review log"), entry)
        _write(config, lines)
    return entry


def _insert_at_section_end(lines: List[str], start: int, end: int, entry: str) -> None:
    """Insert entry after the last non-blank line of a section, dropping '(none yet)'."""
    for index, line in model.visible_lines(lines, start, end):
        if line.strip() == PLACEHOLDER:
            del lines[index]
            end -= 1
            break
    insert_at = end
    while insert_at > start and not lines[insert_at - 1].strip():
        insert_at -= 1
    lines.insert(insert_at, entry)


def add_priority(config: Config, finding: model.Finding, summary: str) -> str:
    """Append '- **ID**: summary' to Top priorities."""
    entry = f"- **{finding.id}**: {summary.strip()}"
    with claims.readme_lock(config.claims_dir):
        lines = _read(config)
        if any(fid == finding.id for _, fid, _ in model.read_priorities(lines)):
            raise ReadmeError(f"{finding.id} is already in Top priorities")
        _insert_at_section_end(lines, *_bounds(lines, "Top priorities"), entry)
        _write(config, lines)
    return entry


def close_priority(config: Config, finding: model.Finding, how: str) -> str:
    """Strike a priority through, tagged with the finding's closing status and date."""
    if finding.is_open:
        raise ReadmeError(f"{finding.id} is still {finding.status}: close the finding first")
    with claims.readme_lock(config.claims_dir):
        lines = _read(config)
        entry = next((e for e in model.read_priorities(lines) if e[1] == finding.id), None)
        if entry is None:
            raise ReadmeError(f"{finding.id} is not in Top priorities")
        line_no, _, struck = entry
        if struck:
            raise ReadmeError(f"{finding.id} is already struck through")
        index = line_no - 1
        text = lines[index][2:].strip()  # drop the "- " bullet
        tag = ", ".join(part for part in (f"{finding.status} {finding.status_date}".strip(), how.strip()) if part)
        lines[index] = f"- ~~{text}~~ *({tag})*"
        _write(config, lines)
    return lines[index]


def restore_placeholders(lines: List[str]) -> List[str]:
    """Put '(none yet)' back into the sections left without visible content."""
    for title in ("Top priorities", "Review log"):
        bounds = model.section_bounds(lines, title)
        if bounds is None:
            continue
        start, end = bounds
        if any(line.strip() for _, line in model.visible_lines(lines, start, end)):
            continue
        insert_at = end
        while insert_at > start and not lines[insert_at - 1].strip():
            insert_at -= 1
        lines[insert_at:insert_at] = ["", PLACEHOLDER]
    return lines
