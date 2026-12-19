"""Generate the static status site: one self-contained HTML file.

The page holds its data, styles and scripts inline, so it opens straight from
disk (file://) with no server and no network: browsers refuse to fetch a
separate JSON file from a page opened that way. The front end lives in web/
(index.html, style.css, app.js) and is assembled here around the data.

Regenerate it at the end of every analysis cycle: `il.py site` (or
`il.py site --run` to rerun the PoCs first).
"""

from __future__ import annotations

import html
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional

from . import claims, envinfo, model, runner, textfile
from .config import Config

WEB_DIR = Path(__file__).resolve().parent / "web"
DEFAULT_OUTPUT = "site"


class SiteError(Exception):
    pass


def collect(config: Config) -> Dict:
    """Everything the page shows, as plain JSON-ready data."""
    components = model.load_components(config.tracker)
    known = model.findings_by_id(components)
    results = runner.load_results(config)

    # PoCs, each tied to the finding it is named after (if any) and to its last result.
    pocs: List[Dict] = []
    by_stem = {c.stem: c for c in components}
    for path in runner.collect(config):
        component = by_stem.get(path.parent.name)
        key = path.relative_to(config.tracker).as_posix()
        pocs.append({
            "path": key,
            "component": path.parent.name,
            "finding": model.poc_finding_id(path, component.prefix) if component else None,
            "kind": config.poc_kinds[path.suffix].kind,
            "extension": path.suffix,
            "result": results.get(key),
        })
    pocs_of: Dict[str, List[str]] = {}
    for poc in pocs:
        if poc["finding"]:
            pocs_of.setdefault(poc["finding"], []).append(poc["path"])

    findings = []
    for component in components:
        for f in component.findings:
            findings.append({
                "id": f.id,
                "component": component.stem,
                "title": model.plain(f.title),
                "severity": f.severity,
                "severityText": f.severity_text,
                "status": f.status,
                "statusDate": f.status_date,
                "foundDate": f.found_date,
                "reproducibility": model.plain(f.reproducibility),
                "location": model.plain(f.location),
                "summary": f.summary,
                # Only links to findings that exist; check reports the others.
                "related": [{"relation": r, "id": t} for r, t in f.related if t in known and t != f.id],
                "mentions": [m for m in f.mentions if m in known and m not in {t for _, t in f.related}],
                "pocs": pocs_of.get(f.id, []),
            })

    readme_lines = config.readme.read_text(encoding="utf-8").splitlines() if config.readme.is_file() else []
    try:
        current_claims = claims.list_claims(config.claims_dir)
    except claims.ClaimError:
        current_claims = []  # a damaged claim file is check's business, not the site's

    return {
        "project": config.name,
        "generated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "revision": envinfo.revision(config.root),
        "mode": config.mode,
        "components": [
            {
                "stem": c.stem,
                "file": c.path.name,
                "name": c.name or c.stem,
                "description": model.plain(c.description),
                "prefix": c.prefix,
                "lastReviewed": c.last_reviewed,
            }
            for c in components
        ],
        "findings": findings,
        "pocs": pocs,
        "log": [{"date": d, "text": model.plain(t)} for d, t in model.read_log(readme_lines)],
        "priorities": [{"id": fid, "done": struck} for _, fid, struck in model.read_priorities(readme_lines)],
        "claims": [{"component": c.component, "agent": c.agent, "task": c.task, "since": c.created}
                   for c in current_claims],
    }


def _script_json(data: Dict) -> str:
    """JSON that is safe inside a <script> element.

    A '</script>' or '<!--' in any string (a finding title, a log entry) would
    end the element early; escaping '<' as \\u003c keeps the JSON identical
    once parsed while making those sequences impossible.
    """
    return json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")


def render(data: Dict) -> str:
    try:
        template = (WEB_DIR / "index.html").read_text(encoding="utf-8")
        style = (WEB_DIR / "style.css").read_text(encoding="utf-8")
        script = (WEB_DIR / "app.js").read_text(encoding="utf-8")
    except OSError as exc:
        raise SiteError(f"site template missing: {exc}") from exc
    # Plain replacement, not str.format: CSS and JS are full of braces.
    return (template
            .replace("{{TITLE}}", html.escape(f"{data['project']}: issue status"))
            .replace("/*{{STYLE}}*/", style)
            .replace("/*{{SCRIPT}}*/", script)
            .replace("{{DATA}}", _script_json(data)))


def generate(config: Config, output: Optional[Path] = None) -> Path:
    directory = output or (config.tracker / (config.site_output or DEFAULT_OUTPUT))
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / "index.html"
    data = collect(config)
    # Relative link from the page back to the component files, wherever the page is written.
    data["trackerHref"] = Path(os.path.relpath(config.tracker, directory)).as_posix().rstrip("/") + "/"
    textfile.write(target, render(data))
    return target
