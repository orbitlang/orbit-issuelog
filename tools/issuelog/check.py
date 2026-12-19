"""Check that the tracker follows GUIDE.md and that its index tells the truth.

Errors break the format or make the index lie: they must be fixed. Warnings
point at things that are probably wrong but may be deliberate (a finding
imported from an older tracker without a Found line, for example).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional

from . import claims, model
from .config import CONFIG_NAME, LOCAL_NAME, Config, describe_target_source
from .example import MANIFEST
from .runner import DirectiveError, read_expectation

DATED_STATUSES = ("PARTIAL", "FIXED", "WONTFIX")


@dataclass
class Problem:
    level: str  # "error" or "warning"
    path: Path
    line: Optional[int]
    message: str


class Checker:
    def __init__(self, config: Config):
        self.config = config
        self.problems: List[Problem] = []

    def error(self, path: Path, line: Optional[int], message: str) -> None:
        self.problems.append(Problem("error", path, line, message))

    def warn(self, path: Path, line: Optional[int], message: str) -> None:
        self.problems.append(Problem("warning", path, line, message))

    # --- entry point ---------------------------------------------------------

    def run(self) -> List[Problem]:
        components = model.load_components(self.config.tracker)
        for component in components:
            self.check_component(component)
        self.check_prefixes(components)
        self.check_readme(components)
        self.check_pocs(components)
        self.check_claims(components)
        self.check_related(components)
        self.check_target()
        if (self.config.tracker / MANIFEST).exists():
            self.warn(self.config.tracker / MANIFEST, None,
                      "the guided example is still here: run 'il.py init' before tracking real issues")
        return self.problems

    # --- component files -----------------------------------------------------

    def check_component(self, component: model.Component) -> None:
        path = component.path
        if not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", component.stem):
            self.error(path, None, "file name must be lowercase kebab-case")
        if not component.name:
            self.error(path, 1, "missing the title line '# <component>: bug report'")
        if not component.prefix:
            self.error(path, None, "missing '**Component:** ... · **ID prefix:** `PREFIX`'")
        if not component.last_reviewed:
            self.warn(path, None, "missing '**Last reviewed:** YYYY-MM-DD'")
        for line, message in component.problems:
            self.error(path, line, message)

        seen: Dict[int, int] = {}
        previous: Optional[model.Finding] = None
        for finding in component.findings:
            self.check_finding(component, finding)
            if finding.number in seen:
                self.error(path, finding.line, f"{finding.id} is a duplicate (first at line {seen[finding.number]})")
            seen.setdefault(finding.number, finding.line)
            # Newest first: each heading must carry a lower number than the one above.
            if previous is not None and finding.number > previous.number:
                self.error(path, finding.line, f"{finding.id} is out of order: findings go newest first")
            previous = finding

        # IDs are never deleted, so a hole in the sequence means one was.
        numbers = sorted(seen)
        missing = sorted(set(range(1, numbers[-1] + 1)) - set(numbers)) if numbers else []
        if missing:
            ids = ", ".join(f"{component.prefix}-{n:03d}" for n in missing)
            self.warn(path, None, f"missing IDs {ids}: findings are never deleted (GUIDE.md §6)")

    def check_finding(self, component: model.Component, finding: model.Finding) -> None:
        path = component.path
        for line, message in finding.problems:
            self.error(path, line, message)
        if component.prefix and finding.prefix != component.prefix:
            self.error(path, finding.line, f"{finding.id} does not use the file's prefix {component.prefix}")
        if finding.has_placeholders:
            self.error(path, finding.line, f"{finding.id} still holds skeleton <placeholders>")
        if not finding.status:
            return
        if finding.status not in model.STATUSES:
            self.error(path, finding.line, f"{finding.id}: unknown status {finding.status}")
        if finding.severity not in model.SEVERITIES:
            self.error(path, finding.line, f"{finding.id}: severity must start with {', '.join(model.SEVERITIES)}")
        if finding.status in DATED_STATUSES and not finding.status_date:
            self.error(path, finding.line, f"{finding.id}: {finding.status} needs a date, e.g. {finding.status} (2026-01-31)")
        if not finding.has_location:
            self.warn(path, finding.line, f"{finding.id}: no **Location:**")
        if finding.status in ("FIXED", "WONTFIX") and not finding.has_details:
            self.warn(path, finding.line, f"{finding.id}: {finding.status} without the archived original report (<details>)")
        if finding.is_open and not finding.has_found:
            self.warn(path, finding.line, f"{finding.id}: no **Found:** line (date, revision, environment)")

    def check_prefixes(self, components: List[model.Component]) -> None:
        owners: Dict[str, Path] = {}
        for component in components:
            if not component.prefix:
                continue
            if component.prefix in owners:
                self.error(component.path, None, f"prefix {component.prefix} is already used by {owners[component.prefix].name}")
            owners.setdefault(component.prefix, component.path)

    # --- README --------------------------------------------------------------

    def check_readme(self, components: List[model.Component]) -> None:
        readme = self.config.readme
        if not readme.is_file():
            self.error(readme, None, "README.md not found")
            return
        lines = readme.read_text(encoding="utf-8").splitlines()
        for title in model.README_SECTIONS:
            if model.section_bounds(lines, title) is None:
                self.error(readme, None, f"missing section '## {title}'")

        by_name = {c.path.name: c for c in components}
        rows = model.read_index(lines)
        listed = set()
        for row in rows:
            listed.add(row.file)
            component = by_name.get(row.file)
            if component is None:
                self.error(readme, row.line, f"index lists {row.file}, which does not exist")
                continue
            expected = component.counts()
            if (row.open, row.total, row.wontfix) != expected:
                self.error(readme, row.line, f"index count for {row.file} is wrong, expected "
                           f"{expected[0]}/{expected[1]}" + (f" (+{expected[2]} WONTFIX)" if expected[2] else "")
                           + ": run 'il.py index'")
        for name in sorted(set(by_name) - listed):
            self.error(readme, None, f"{name} has no row in the index: run 'il.py index'")

        known = model.findings_by_id(components)
        for line, finding_id, struck in model.read_priorities(lines):
            finding = known.get(finding_id)
            if finding is None:
                self.error(readme, line, f"priority {finding_id} is not a finding")
            elif struck and finding.is_open:
                self.warn(readme, line, f"priority {finding_id} is struck through but still {finding.status}")
            elif not struck and not finding.is_open:
                self.warn(readme, line, f"priority {finding_id} is {finding.status}: strike it through with the date")

    # --- PoCs ----------------------------------------------------------------

    def check_pocs(self, components: List[model.Component]) -> None:
        poc_dir = self.config.poc_dir
        if not poc_dir.is_dir():
            return
        by_stem = {c.stem: c for c in components}
        known = model.findings_by_id(components)

        for directory in sorted(d for d in poc_dir.iterdir() if d.is_dir()):
            component = by_stem.get(directory.name)
            if component is None:
                self.warn(directory, None, "PoC directory without a matching component file")
            for path in sorted(p for p in directory.iterdir() if p.is_file()):
                kind = self.config.poc_kinds.get(path.suffix)
                if kind is None:
                    continue  # helper files (headers, data) are not PoCs
                self.check_poc(path, kind, component, known)

    def check_poc(self, path: Path, kind, component: Optional[model.Component], known) -> None:
        if kind.kind == "source":
            try:
                if read_expectation(path, kind.comment) is None:
                    self.error(path, None, f"no '{kind.comment} EXPECT:' line")
            except DirectiveError as exc:
                self.error(path, None, str(exc))

        # A PoC named after an ID must point at an existing finding of its
        # component; a descriptive name such as "phi-regalloc" points at none.
        if component is None:
            return
        finding_id = model.poc_finding_id(path, component.prefix)
        if finding_id is not None and finding_id not in known:
            self.error(path, None, f"named after {finding_id}, which is not a finding")

    # --- links between findings -----------------------------------------------

    def check_related(self, components: List[model.Component]) -> None:
        known = model.findings_by_id(components)
        for component in components:
            for finding in component.findings:
                for relation, target in finding.related:
                    if target not in known:
                        self.error(component.path, finding.related_line,
                                   f"{finding.id}: **Related:** names {target}, which is not a finding")
                    elif target == finding.id:
                        self.error(component.path, finding.related_line, f"{finding.id} is related to itself")

    # --- target ------------------------------------------------------------

    def check_target(self) -> None:
        """The target must exist; in standalone layout it should be set on purpose."""
        config = self.config
        profile = config.tracker / CONFIG_NAME
        if not config.root.is_dir():
            self.error(profile, None, f"the target {config.root} does not exist ({describe_target_source(config)}): "
                                      "set it with 'il.py target PATH'")
        elif config.root_source == "default":
            self.warn(profile, None, f"standalone layout with no target set: assuming {config.root}; "
                                     "confirm it with 'il.py target PATH'")
        ignore = config.tracker / ".gitignore"
        if (config.tracker / LOCAL_NAME).exists() and ignore.is_file() \
                and LOCAL_NAME not in ignore.read_text(encoding="utf-8").split():
            self.warn(ignore, None, f"{LOCAL_NAME} holds per-machine paths: add it to .gitignore")

    # --- claims --------------------------------------------------------------

    def check_claims(self, components: List[model.Component]) -> None:
        stems = {c.stem for c in components}
        try:
            current = claims.list_claims(self.config.claims_dir)
        except claims.ClaimError as exc:
            self.error(self.config.claims_dir, None, str(exc))
            return
        for claim in current:
            path = self.config.claims_dir / f"{claim.component}.json"
            if claim.component not in stems:
                self.warn(path, None, f"claim on '{claim.component}', which is not a component")
            if claim.age_hours() > self.config.stale_after_hours:
                self.warn(path, None, f"claim by {claim.agent} is {claim.age_hours():.0f} h old: finished or abandoned?")


def run(config: Config) -> List[Problem]:
    return Checker(config).run()
