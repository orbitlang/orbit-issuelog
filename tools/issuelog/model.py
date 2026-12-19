"""Read the tracker's Markdown files into plain data.

The parser understands exactly the format GUIDE.md defines and nothing more:

    # <component>: bug report
    **Component:** `paths` (files) · **ID prefix:** `PREFIX`
    ...
    ## PREFIX-NNN: Title
    **Severity:** High (...) · **Status:** FIXED (YYYY-MM-DD) · **Location:** `file:line`
    **Found:** ... · **Reproducibility:** ...

It never fails on unexpected input: anything it cannot read is recorded as a
problem on the object, for `check` to report with its line number.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterator, List, Optional, Tuple

STATUSES = ("OPEN", "PARTIAL", "FIXED", "WONTFIX")
OPEN_STATUSES = ("OPEN", "PARTIAL")  # both count as open in the index
SEVERITIES = ("Critical", "High", "Medium", "Low", "Info")
# Open findings at these levels turn the badge red and lead the dashboard.
URGENT_SEVERITIES = ("Critical", "High")

# Files of the tracker directory that are not component reports.
NON_COMPONENT_FILES = {"README.md", "GUIDE.md"}

TITLE_RE = re.compile(r"^# (.+?): bug report\s*$")
COMPONENT_RE = re.compile(r"^\*\*Component:\*\*\s*(.+?)\s*·\s*\*\*ID prefix:\*\*\s*`([A-Z][A-Z0-9]*)`")
REVIEWED_RE = re.compile(r"\*\*Last reviewed:\*\*\s*(\d{4}-\d{2}-\d{2})")
FINDING_RE = re.compile(r"^## ([A-Z][A-Z0-9]*)-(\d{3,}): (\S.*)$")
STATUS_RE = re.compile(
    r"\*\*Severity:\*\*\s*(.+?)\s*·\s*\*\*Status:\*\*\s*([A-Z]+)(?:\s*\((\d{4}-\d{2}-\d{2})[^)]*\))?"
)
INDEX_COUNT_RE = re.compile(r"(\d+)\s*/\s*(\d+)(?:\s*\(\+(\d+) WONTFIX\))?")
LINK_RE = re.compile(r"\[([^\]]+\.md)\]\(([^)]+)\)")
# Text left by 'il.py new-finding' that the author must replace.
SKELETON_MARKERS = ("<What the code does", "<link to poc/", "<a concrete remedy", "<always | N of M runs", "`<file:line>`")

FOUND_RE = re.compile(r"^\*\*Found:\*\*\s*(\d{4}-\d{2}-\d{2})?")
REPRO_RE = re.compile(r"\*\*Reproducibility:\*\*\s*(.+?)\s*$")
LOCATION_RE = re.compile(r"\*\*Location:\*\*\s*(.+?)\s*$")
ID_RE = re.compile(r"\b([A-Z][A-Z0-9]*-\d{3,})\b")
# Field lines of a finding, skipped when looking for its summary paragraph.
FIELD_RE = re.compile(r"^\*\*(Severity|Found|Related|Location):\*\*")

# A PoC file named after a finding: "parse-007.orb", "parse-007-empty-input.py".
POC_NAME_RE = re.compile(r"^([a-z][a-z0-9]*)-(\d{3,})(?:[-_.].*)?$")
LOG_ENTRY_RE = re.compile(r"^- (\d{4}-\d{2}-\d{2}): (.+)$")

PRIORITY_RE = re.compile(r"^- (~~)?\*\*([A-Z][A-Z0-9]*-\d{3,})\*\*")


@dataclass
class Finding:
    id: str
    prefix: str
    number: int
    title: str
    line: int  # 1-based line of the "## " heading
    severity: str = ""  # first word of the severity field, e.g. "High"
    status: str = ""
    status_date: str = ""
    has_location: bool = False
    has_found: bool = False
    has_details: bool = False  # an archived "Original report" block
    has_placeholders: bool = False  # skeleton text not replaced yet
    component: str = ""  # stem of the component file
    severity_text: str = ""  # the whole severity field, qualifier included
    location: str = ""
    found_date: str = ""
    reproducibility: str = ""
    # Typed links from the **Related:** line: (relation, finding id).
    related: List[Tuple[str, str]] = field(default_factory=list)
    related_line: int = 0
    # Other finding IDs named anywhere in the text (weaker, untyped links).
    mentions: List[str] = field(default_factory=list)
    summary: str = ""  # first paragraph, as plain text
    problems: List[Tuple[int, str]] = field(default_factory=list)

    @property
    def is_open(self) -> bool:
        return self.status in OPEN_STATUSES


@dataclass
class Component:
    path: Path
    name: str = ""
    description: str = ""  # the **Component:** value, reused in the README index
    prefix: str = ""
    last_reviewed: str = ""
    findings: List[Finding] = field(default_factory=list)
    problems: List[Tuple[int, str]] = field(default_factory=list)

    @property
    def stem(self) -> str:
        return self.path.stem

    def counts(self) -> Tuple[int, int, int]:
        """(open, total, wontfix) as the README index shows them."""
        open_count = sum(1 for f in self.findings if f.is_open)
        wontfix = sum(1 for f in self.findings if f.status == "WONTFIX")
        return open_count, len(self.findings), wontfix

    def next_number(self) -> int:
        return max((f.number for f in self.findings), default=0) + 1


def outside_code(lines: List[str]) -> Iterator[Tuple[int, str]]:
    """Yield (index, line) for the lines that are not inside a fenced code block.

    Findings quote code, and an archived report may quote another finding, so a
    "## " inside a fence must not be taken for a heading. A fence opens with
    three or more backticks or tildes and closes with at least as many of the
    same character, which is how nested ```` ``` ```` blocks work.
    """
    fence: Optional[str] = None
    for index, line in enumerate(lines):
        stripped = line.strip()
        match = re.match(r"^(`{3,}|~{3,})", stripped)
        if fence is None:
            if match:
                fence = match.group(1)
                continue
            yield index, line
        elif match and stripped == stripped[0] * len(stripped) and stripped[0] == fence[0] and len(stripped) >= len(fence):
            fence = None


def parse_component(path: Path) -> Component:
    component = Component(path=path)
    lines = path.read_text(encoding="utf-8").splitlines()
    current: Optional[Finding] = None
    bodies: Dict[str, List[str]] = {}  # finding id -> its lines outside code blocks

    for index, line in outside_code(lines):
        number = index + 1

        heading = FINDING_RE.match(line)
        if heading:
            prefix, digits, title = heading.groups()
            current = Finding(f"{prefix}-{digits}", prefix, int(digits), title.strip(), number, component=path.stem)
            component.findings.append(current)
            continue

        if line.startswith("## "):
            component.problems.append((number, f"heading is not a finding ('## PREFIX-NNN: Title'): {line[3:].strip()}"))
            current = None
            continue

        if current is None:
            # Still in the file header.
            title = TITLE_RE.match(line)
            if title and not component.name:
                component.name = title.group(1).strip()
            header = COMPONENT_RE.match(line)
            if header:
                component.description, component.prefix = header.group(1).strip(), header.group(2)
            reviewed = REVIEWED_RE.search(line)
            if reviewed:
                component.last_reviewed = reviewed.group(1)
            continue

        # Inside a finding: only the first status line counts, so an archived
        # original report (with its own old status line) does not override it.
        status = STATUS_RE.search(line)
        if status and not current.status:
            current.severity = status.group(1).split()[0]
            current.status = status.group(2)
            current.status_date = status.group(3) or ""
            current.severity_text = status.group(1)
            location = LOCATION_RE.search(line)
            current.has_location = location is not None
            current.location = location.group(1) if location else ""
        if line.startswith("**Found:**"):
            current.has_found = True
            current.found_date = FOUND_RE.match(line).group(1) or ""
            repro = REPRO_RE.search(line)
            current.reproducibility = repro.group(1) if repro else ""
        if line.startswith("**Related:**") and not current.related_line:
            current.related_line = number
            current.related = parse_related(line[len("**Related:**"):])
        if "<details>" in line:
            current.has_details = True
        for mentioned in ID_RE.findall(line):
            if mentioned != current.id and mentioned not in current.mentions:
                current.mentions.append(mentioned)
        bodies.setdefault(current.id, []).append(line)
        if any(marker in line for marker in SKELETON_MARKERS):
            current.has_placeholders = True

    for finding in component.findings:
        finding.summary = summarize(bodies.get(finding.id, []))
        if not finding.status:
            finding.problems.append((finding.line, "no '**Severity:** ... · **Status:** ...' line"))

    return component


def parse_related(text: str) -> List[Tuple[str, str]]:
    """'found while checking VM-030 · root cause of IR-012' -> [(relation, id), ...].

    Items are separated by ' · ' or ';'. The relation is the item's text with
    the ID taken out; an item with an ID alone gets the relation 'related'.
    """
    links = []
    for item in re.split(r"\s+·\s+|;", text):
        for finding_id in ID_RE.findall(item):
            relation = " ".join(ID_RE.sub("", item).replace("`", "").split()) or "related"
            links.append((relation, finding_id))
    return links


def plain(text: str) -> str:
    """Markdown inline text -> plain text, for summaries shown outside Markdown."""
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)  # [label](link) -> label
    text = text.replace("**", "").replace("`", "")
    return re.sub(r"(?<!\w)\*(\S[^*]*)\*", r"\1", text).strip()  # *emphasis*, not a*b


def summarize(body: List[str], limit: int = 280) -> str:
    """The first prose paragraph of a finding, as plain text.

    Field lines, HTML, tables and rules are skipped; the paragraph ends at the
    first blank line after it starts, and never reaches into the archived
    original report (<details>), which is history rather than the current state.
    """
    words: List[str] = []
    for line in body:
        stripped = line.strip()
        if stripped.startswith("<details>"):
            break
        if not stripped:
            if words:
                break
            continue
        if FIELD_RE.match(stripped) or stripped.startswith(("<", "|", "#", "---")):
            continue
        words.append(plain(stripped))
    text = " ".join(words)
    return text if len(text) <= limit else text[:limit - 3].rstrip() + "..."


def load_components(tracker: Path) -> List[Component]:
    """Every component report of the tracker, in file-name order."""
    files = sorted(p for p in tracker.glob("*.md") if p.name not in NON_COMPONENT_FILES)
    return [parse_component(p) for p in files]


# --- README ----------------------------------------------------------------

README_SECTIONS = ("Index", "Top priorities", "Review log")


@dataclass
class IndexRow:
    line: int
    file: str
    open: Optional[int]
    total: Optional[int]
    wontfix: int


def section_bounds(lines: List[str], title: str) -> Optional[Tuple[int, int]]:
    """(start, end) line indexes of the body of '## <title>', end exclusive."""
    start = None
    for index, line in outside_code(lines):
        if start is None:
            if line.strip() == f"## {title}":
                start = index + 1
        elif line.startswith("## "):
            return start, index
    return (start, len(lines)) if start is not None else None


def visible_lines(lines: List[str], start: int, end: int) -> Iterator[Tuple[int, str]]:
    """Lines of a range that are outside HTML comments (the README's instructions)."""
    in_comment = False
    for index in range(start, end):
        line = lines[index]
        if in_comment:
            if "-->" in line:
                in_comment = False
            continue
        if line.strip().startswith("<!--"):
            in_comment = "-->" not in line
            continue
        yield index, line


def read_index(lines: List[str]) -> List[IndexRow]:
    bounds = section_bounds(lines, "Index")
    if bounds is None:
        return []
    rows = []
    for index, line in visible_lines(lines, *bounds):
        if not line.startswith("|"):
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        link = LINK_RE.search(cells[0]) if cells else None
        if link is None:
            continue  # header, separator or the "(none yet)" placeholder
        count = INDEX_COUNT_RE.search(cells[-1])
        rows.append(IndexRow(
            line=index + 1,
            file=link.group(2),
            open=int(count.group(1)) if count else None,
            total=int(count.group(2)) if count else None,
            wontfix=int(count.group(3)) if count and count.group(3) else 0,
        ))
    return rows


def read_priorities(lines: List[str]) -> List[Tuple[int, str, bool]]:
    """(line, finding id, struck through) for each entry of 'Top priorities'."""
    bounds = section_bounds(lines, "Top priorities")
    if bounds is None:
        return []
    entries = []
    for index, line in visible_lines(lines, *bounds):
        match = PRIORITY_RE.match(line)
        if match:
            entries.append((index + 1, match.group(2), bool(match.group(1))))
    return entries


def read_log(lines: List[str]) -> List[Tuple[str, str]]:
    """(date, text) for each entry of 'Review log'."""
    bounds = section_bounds(lines, "Review log")
    if bounds is None:
        return []
    entries = []
    for _, line in visible_lines(lines, *bounds):
        match = LOG_ENTRY_RE.match(line.strip())
        if match:
            entries.append((match.group(1), match.group(2)))
    return entries


def poc_finding_id(path: Path, prefix: str) -> Optional[str]:
    """The finding a PoC file is named after, if its name starts with the component's prefix."""
    match = POC_NAME_RE.match(path.stem)
    if match is None or match.group(1).upper() != prefix:
        return None
    return f"{prefix}-{match.group(2)}"


def findings_by_id(components: List[Component]) -> Dict[str, Finding]:
    return {f.id: f for c in components for f in c.findings}
