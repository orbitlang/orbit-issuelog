"""Read and write the tracker's text files the same way on every system."""

from __future__ import annotations

from pathlib import Path


def write(path: Path, text: str) -> None:
    """Write UTF-8 text with LF line endings, also on Windows.

    A tracker shared by several systems must not see every line change because
    one of them wrote CRLF. (Path.write_text only takes newline= from Python
    3.10, hence open().)
    """
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
