"""Run the PoCs and check each one against its expectation.

A *source* PoC declares what must happen in its first EXPECT line, written
after the line-comment marker of its language:

    # EXPECT: ok                  runs or compiles cleanly (exit 0)
    # EXPECT: error               fails (exit code not 0)
    # EXPECT: error: <substring>  fails, and the output contains <substring>
    # EXPECT: contains: <substr>  runs (exit 0), and the output contains <substr>

A *probe* PoC checks itself: exit 0 means pass.
"""

from __future__ import annotations

import json
import os
import subprocess
from datetime import datetime, timezone
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional

from .config import Config, ConfigError, PocKind, command_argv, expand, find_build_dir, placeholders


class DirectiveError(Exception):
    pass


@dataclass
class Expectation:
    kind: str  # "ok", "error" or "contains"
    text: str = ""  # the substring for "error: ..." and "contains: ..."


@dataclass
class Result:
    path: Path
    passed: bool
    reason: str  # why it failed, or a short note when it passed
    output: str = ""


def parse_directive(text: str) -> Expectation:
    if text == "ok":
        return Expectation("ok")
    if text == "error":
        return Expectation("error")
    for key in ("error", "contains"):
        prefix = key + ":"
        if text.startswith(prefix):
            value = text[len(prefix):].strip()
            if not value:
                raise DirectiveError(f"'EXPECT: {prefix}' needs a substring")
            return Expectation(key, value)
    raise DirectiveError(f"unknown directive 'EXPECT: {text}'")


def read_expectation(path: Path, comment: str) -> Optional[Expectation]:
    """The first EXPECT line of a source PoC, or None if it has none."""
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        stripped = line.strip()
        if not stripped.startswith(comment):
            continue
        rest = stripped[len(comment):].strip()
        if rest.startswith("EXPECT:"):
            return parse_directive(rest[len("EXPECT:"):].strip())
    return None


def describe_exit(code: int) -> str:
    if code < 0:
        return f"killed by signal {-code}"  # POSIX: the process died on a signal
    if os.name == "nt" and code >= 0xC0000000:
        return f"exit 0x{code:08X}"  # Windows reports crashes as NTSTATUS codes
    return f"exit {code}"


def collect(config: Config, component: Optional[str] = None) -> List[Path]:
    """PoC files under poc/<component>/ whose extension has a [poc.<ext>] section."""
    if not config.poc_dir.is_dir():
        return []
    directories = sorted(d for d in config.poc_dir.iterdir() if d.is_dir())
    if component is not None:
        directories = [d for d in directories if d.name == component]
    return [f for d in directories for f in sorted(d.iterdir()) if f.is_file() and f.suffix in config.poc_kinds]


def run_one(config: Config, path: Path, build: Optional[Path]) -> Result:
    kind: PocKind = config.poc_kinds[path.suffix]

    expectation = None
    if kind.kind == "source":
        try:
            expectation = read_expectation(path, kind.comment)
        except DirectiveError as exc:
            return Result(path, False, str(exc))
        if expectation is None:
            return Result(path, False, "no 'EXPECT:' line")

    values = placeholders(config, build, path)
    try:
        argv = command_argv(kind.command, values)
        env = dict(os.environ)
        env.update({key: expand(value, values) for key, value in config.run_env.items()})
    except ConfigError as exc:
        return Result(path, False, str(exc))

    try:
        # stderr goes into the same stream: error messages are part of what
        # "EXPECT: error: ..." matches against.
        completed = subprocess.run(
            argv, cwd=str(config.root), env=env,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=config.timeout,
        )
    except subprocess.TimeoutExpired as exc:
        # A hang is a failure, never a stuck suite. Only the direct child is
        # killed: a PoC command that spawns its own workers must stop them.
        output = (exc.output or b"").decode("utf-8", errors="replace")
        return Result(path, False, f"timed out after {config.timeout:g} s", output)
    except OSError as exc:
        return Result(path, False, f"cannot run {argv[0]}: {exc.strerror or exc}")

    output = completed.stdout.decode("utf-8", errors="replace")
    code = completed.returncode
    return Result(path, *_judge(kind, expectation, code, output), output=output)


def _judge(kind: PocKind, expectation: Optional[Expectation], code: int, output: str):
    """(passed, reason) for one finished run."""
    exit_text = describe_exit(code)
    if kind.kind == "probe" or expectation is None:
        return (code == 0, exit_text)

    if expectation.kind == "ok":
        return (code == 0, exit_text)
    if expectation.kind == "error":
        if code == 0:
            return (False, "expected a failure, got exit 0")
        if expectation.text and expectation.text not in output:
            return (False, f"{exit_text}, but the output lacks '{expectation.text}'")
        return (True, exit_text)
    # contains
    if code != 0:
        return (False, f"{exit_text} (expected exit 0)")
    if expectation.text not in output:
        return (False, f"output lacks '{expectation.text}'")
    return (True, exit_text)


def build_for(config: Config, paths: List[Path]) -> Optional[Path]:
    """The build directory, or an error if a PoC command needs one and none exists."""
    build = find_build_dir(config)
    needs_build = any("{build}" in config.poc_kinds[p.suffix].command for p in paths)
    needs_build = needs_build or any("{build}" in value for value in config.run_env.values())
    if needs_build and build is None:
        where = ", ".join(config.build_candidates) or "no candidates configured"
        override = f" or set {config.build_env}" if config.build_env else ""
        raise ConfigError(f"no build directory found ({where}): build the project first{override}")
    return build


LAST_RUN = "last-run.json"


def save_results(config: Config, results: List[Result], revision: str) -> Path:
    """Record the outcome of each PoC in state/last-run.json for the site.

    A run of one component updates only that component's entries, so the file
    always holds the latest known result of every PoC, each with its own time.
    """
    path = config.state_dir / LAST_RUN
    previous = load_results(config)
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    for result in results:
        key = result.path.resolve().relative_to(config.tracker).as_posix()
        previous[key] = {"passed": result.passed, "reason": result.reason, "time": now, "revision": revision}
    config.state_dir.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(previous, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return path


def load_results(config: Config) -> Dict[str, dict]:
    path = config.state_dir / LAST_RUN
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}  # never run yet, or a damaged file: the next run rewrites it
