"""The status badge: a small SVG image for the project's README.

The badge is one line, a label and a value, in the usual two-part badge shape:

    [ <project> issues | 107/143 fixed ]

Unlike the site it is meant to be committed, so that the project's README can
show it with a relative link: ![issues](issues/badge.svg). It is plain SVG with
no script and no external font, so code hosts render it as an image.

The value counts FIXED findings over all findings. The value color says what
is still open:
    green   nothing open
    amber   open findings, none of them Critical or High
    red     at least one open Critical or High finding
    gray    no findings yet
The text is white on every color, with at least 4.5:1 contrast.
"""

from __future__ import annotations

import hashlib
import html
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from . import model, textfile
from .config import Config

DEFAULT_OUTPUT = "badge.svg"

COLORS = {
    "none": "#5F6472",   # gray: no findings yet
    "clear": "#2E7D4F",  # green: nothing open
    "open": "#99600B",   # amber: open findings, none Critical or High
    "high": "#B4233C",   # red: an open Critical or High finding
}
LABEL_BACKGROUND = "#3A3F4B"

# Approximate advance widths, in pixels, of Verdana at 11px (the usual badge
# font). They size the two halves; the SVG also sets textLength, so a fallback
# font with other metrics is squeezed or stretched to fit instead of spilling.
_WIDTHS: Dict[str, float] = {
    " ": 3.9, "!": 4.3, ".": 4.3, ",": 4.3, ":": 4.9, ";": 4.9, "/": 4.9, "-": 4.9,
    "_": 7.0, "(": 5.5, ")": 5.5, "[": 5.5, "]": 5.5, "%": 12.0, "+": 9.2, "&": 8.0,
    "\u00b7": 4.3,
}
_WIDTHS.update({d: 7.0 for d in "0123456789"})
_WIDTHS.update(dict(zip("abcdefghijklmnopqrstuvwxyz", (
    6.7, 6.8, 5.7, 6.8, 6.6, 3.9, 6.8, 7.0, 3.0, 3.8, 6.5, 3.0, 10.7,
    7.0, 6.7, 6.8, 6.8, 4.7, 5.7, 4.3, 7.0, 6.5, 9.0, 6.5, 6.5, 5.8))))
_WIDTHS.update(dict(zip("ABCDEFGHIJKLMNOPQRSTUVWXYZ", (
    7.5, 7.5, 7.7, 8.5, 7.0, 6.3, 8.5, 8.3, 4.6, 5.0, 7.6, 6.1, 9.3,
    8.2, 8.7, 6.6, 8.7, 7.7, 7.5, 6.8, 8.1, 7.5, 10.9, 7.5, 6.8, 7.5))))
_DEFAULT_WIDTH = 7.5  # anything else, e.g. accented letters
_PADDING = 6          # on each side of each text


def text_width(text: str) -> float:
    return sum(_WIDTHS.get(ch, _DEFAULT_WIDTH) for ch in text)


def summarize(components: List[model.Component]) -> Tuple[str, str]:
    """The value text and the color key for these components."""
    findings = [f for c in components for f in c.findings]
    if not findings:
        return "none yet", "none"
    fixed = sum(f.status == "FIXED" for f in findings)
    open_findings = [f for f in findings if f.status in model.OPEN_STATUSES]
    if any(f.severity in model.URGENT_SEVERITIES for f in open_findings):
        color = "high"
    elif open_findings:
        color = "open"
    else:
        color = "clear"
    return f"{fixed}/{len(findings)} fixed", color


def render(label: str, value: str, color: str) -> str:
    """The SVG for one badge. Widths are whole pixels so edges stay sharp."""
    left = round(text_width(label)) + 2 * _PADDING
    right = round(text_width(value)) + 2 * _PADDING
    width = left + right
    title = html.escape(f"{label}: {value}")
    label_text, value_text = html.escape(label), html.escape(value)
    # Ids unique to this badge: two badges inlined in one HTML page would
    # otherwise share each other's clip path and gradient.
    uid = hashlib.sha1(f"{label}\0{value}\0{color}".encode("utf-8")).hexdigest()[:8]
    # Text is drawn at 10x and scaled down, as common badges do, so that
    # renderers that round font sizes still place it precisely.
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="20" role="img" aria-label="{title}">
  <title>{title}</title>
  <linearGradient id="shine-{uid}" x2="0" y2="100%">
    <stop offset="0" stop-color="#fff" stop-opacity=".1"/>
    <stop offset="1" stop-opacity=".1"/>
  </linearGradient>
  <clipPath id="round-{uid}"><rect width="{width}" height="20" rx="3" fill="#fff"/></clipPath>
  <g clip-path="url(#round-{uid})">
    <rect width="{left}" height="20" fill="{LABEL_BACKGROUND}"/>
    <rect x="{left}" width="{right}" height="20" fill="{COLORS[color]}"/>
    <rect width="{width}" height="20" fill="url(#shine-{uid})"/>
  </g>
  <g fill="#fff" text-anchor="middle" font-family="Verdana,Geneva,DejaVu Sans,sans-serif" font-size="110">
    <text x="{left * 5}" y="150" fill="#010101" fill-opacity=".3" transform="scale(.1)" textLength="{(left - 2 * _PADDING) * 10}">{label_text}</text>
    <text x="{left * 5}" y="140" transform="scale(.1)" textLength="{(left - 2 * _PADDING) * 10}">{label_text}</text>
    <text x="{(left + right / 2) * 10:.0f}" y="150" fill="#010101" fill-opacity=".3" transform="scale(.1)" textLength="{(right - 2 * _PADDING) * 10}">{value_text}</text>
    <text x="{(left + right / 2) * 10:.0f}" y="140" transform="scale(.1)" textLength="{(right - 2 * _PADDING) * 10}">{value_text}</text>
  </g>
</svg>
"""


def generate(config: Config, output: Optional[Path] = None) -> Path:
    """Write the badge to output, else where the profile says; return its path."""
    components = model.load_components(config.tracker)
    value, color = summarize(components)
    label = config.badge_label or f"{config.name} issues"
    path = output or config.tracker / (config.badge_output or DEFAULT_OUTPUT)
    path.parent.mkdir(parents=True, exist_ok=True)
    textfile.write(path, render(label, value, color))
    return path
