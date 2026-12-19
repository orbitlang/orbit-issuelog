"""Command-line interface: python tools/il.py <command> [options]."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import List, Optional

from . import badge, check, claims, envinfo, example, model, readme, runner, scaffold, site
from . import config as profile
from .config import Config, ConfigError, load


def _rel(config: Config, path: Path) -> str:
    """A path relative to the tracker when possible, with forward slashes."""
    try:
        return path.resolve().relative_to(config.tracker).as_posix()
    except ValueError:
        return str(path)


# --- commands --------------------------------------------------------------

def cmd_run(config: Config, args: argparse.Namespace) -> int:
    profile.require_target(config)
    paths = runner.collect(config, args.component)
    if args.component and not paths:
        print(f"no PoCs for component '{args.component}'")
        return 1
    build = runner.build_for(config, paths)

    failed = 0
    results = []
    for path in paths:
        result = runner.run_one(config, path, build)
        results.append(result)
        if result.passed:
            print(f"  PASS  {_rel(config, path)}")
            continue
        failed += 1
        print(f"  FAIL  {_rel(config, path)}  ({result.reason})")
        if args.verbose and result.output.strip():
            for line in result.output.rstrip().splitlines()[-args.tail:]:
                print(f"        | {line}")
    print(f"\ntotal: {len(paths)}  pass: {len(paths) - failed}  fail: {failed}")
    if results:
        runner.save_results(config, results, envinfo.revision(config.root))
    return 1 if failed else 0


def cmd_flaky(config: Config, args: argparse.Namespace) -> int:
    profile.require_target(config)
    path = Path(args.poc).resolve()
    if not path.is_file() or path.suffix not in config.poc_kinds:
        print(f"{args.poc}: not a PoC file with a [poc{path.suffix}] section")
        return 1
    build = runner.build_for(config, [path])

    failures = 0
    reasons = {}
    for attempt in range(1, args.runs + 1):
        result = runner.run_one(config, path, build)
        if not result.passed:
            failures += 1
            reasons[result.reason] = reasons.get(result.reason, 0) + 1
        if not args.quiet:
            print(f"  run {attempt:>3}: {'pass' if result.passed else 'FAIL  ' + result.reason}")

    rate = 100.0 * failures / args.runs
    print(f"\n{_rel(config, path)}: failed {failures} of {args.runs} runs ({rate:.1f}%)")
    for reason, count in sorted(reasons.items(), key=lambda item: -item[1]):
        print(f"  {count} x {reason}")
    if 0 < failures < args.runs:
        print(f"For the finding: **Reproducibility:** {failures} of {args.runs} runs")
    return 0


def cmd_check(config: Config, args: argparse.Namespace) -> int:
    problems = check.run(config)
    errors = [p for p in problems if p.level == "error"]
    shown = errors if args.errors_only else problems
    for problem in shown:
        where = _rel(config, problem.path) + (f":{problem.line}" if problem.line else "")
        print(f"{problem.level.upper():7} {where}: {problem.message}")
    warnings = len(problems) - len(errors)
    print(f"\n{len(errors)} error(s), {warnings} warning(s)")
    return 1 if errors else 0


def cmd_index(config: Config, args: argparse.Namespace) -> int:
    changed = readme.update_index(config)
    print("README index updated" if changed else "README index already up to date")
    return 0


def cmd_log(config: Config, args: argparse.Namespace) -> int:
    print(readme.append_log(config, args.text))
    return 0


def _finding(config: Config, finding_id: str) -> model.Finding:
    finding = model.findings_by_id(model.load_components(config.tracker)).get(finding_id)
    if finding is None:
        raise readme.ReadmeError(f"{finding_id} is not a finding")
    return finding


def cmd_priority(config: Config, args: argparse.Namespace) -> int:
    if args.action == "list":
        lines = config.readme.read_text(encoding="utf-8").splitlines()
        known = model.findings_by_id(model.load_components(config.tracker))
        entries = model.read_priorities(lines)
        if not entries:
            print("no priorities")
        for _, finding_id, struck in entries:
            finding = known.get(finding_id)
            state = finding.status if finding else "unknown finding"
            print(f"  {'done ' if struck else 'open '} {finding_id:12} {state:8} {finding.title if finding else ''}")
        return 0
    if not args.id:
        print(f"priority {args.action} needs a finding ID")
        return 2
    finding = _finding(config, args.id)
    if args.action == "add":
        print(readme.add_priority(config, finding, args.text or finding.title))
    else:
        print(readme.close_priority(config, finding, args.text))
    return 0


def cmd_site(config: Config, args: argparse.Namespace) -> int:
    if args.run:
        profile.require_target(config)
        paths = runner.collect(config)
        build = runner.build_for(config, paths)
        results = [runner.run_one(config, path, build) for path in paths]
        if results:
            runner.save_results(config, results, envinfo.revision(config.root))
        print(f"ran {len(results)} PoC(s): {sum(r.passed for r in results)} passed")
    output = site.generate(config, Path(args.output) if args.output else None)
    print(f"site written to {output}")
    if config.badge_output:  # the badge follows the site, unless the profile turned it off
        print(f"badge written to {badge.generate(config)}")
    return 0


def cmd_badge(config: Config, args: argparse.Namespace) -> int:
    print(f"badge written to {badge.generate(config, Path(args.output) if args.output else None)}")
    return 0


def cmd_new_component(config: Config, args: argparse.Namespace) -> int:
    name = scaffold.new_component(config, args.name, args.prefix, args.description)
    print(f"created {name} and poc/{args.name}/; README index updated")
    return 0


def cmd_new_finding(config: Config, args: argparse.Namespace) -> int:
    finding_id = scaffold.new_finding(config, args.component, args.title, args.severity, args.location, args.agent)
    print(f"added {finding_id} at the top of {args.component}.md; README index updated")
    print(f"next: replace the <placeholders>, add poc/{args.component}/{finding_id.lower()}.<ext>, run 'il.py check'")
    return 0


def cmd_claim(config: Config, args: argparse.Namespace) -> int:
    if config.mode == "orchestrator" and not args.by:
        print("coordination mode is 'orchestrator': only the orchestrator assigns components; pass --by <orchestrator>")
        return 1
    if not (config.tracker / f"{args.component}.md").is_file():
        print(f"{args.component}.md does not exist")
        return 1
    made = claims.claim(config.claims_dir, args.component, args.agent, args.task, args.by or "")
    by = f", assigned by {made.assigned_by}" if made.assigned_by else ""
    print(f"'{made.component}' claimed by {made.agent}{by}")
    return 0


def cmd_release(config: Config, args: argparse.Namespace) -> int:
    holder = claims.release(config.claims_dir, args.component, args.agent, args.force)
    print(f"'{holder.component}' released (was held by {holder.agent})")
    return 0


def cmd_claims(config: Config, args: argparse.Namespace) -> int:
    current = claims.list_claims(config.claims_dir)
    print(f"coordination mode: {config.mode}")
    if not current:
        print("no claims")
    for claim in current:
        stale = "  STALE" if claim.age_hours() > config.stale_after_hours else ""
        by = f" (assigned by {claim.assigned_by})" if claim.assigned_by else ""
        task = f": {claim.task}" if claim.task else ""
        print(f"  {claim.component:20} {claim.agent}{by}, {claim.age_hours():.1f} h{task}{stale}")
    return 0


def cmd_env(config: Config, args: argparse.Namespace) -> int:
    profile.require_target(config)
    rev, system, extra = envinfo.collect(config)
    print(f"target:   {config.root}")
    print(f"revision: {rev}")
    print(f"system:   {system}")
    for label, answer in extra.items():
        print(f"{label + ':':9} {answer}")
    print()
    print(envinfo.found_line(config))
    return 0


def cmd_target(config: Config, args: argparse.Namespace) -> int:
    if args.path:
        path = Path(args.path).expanduser().resolve()  # relative to where the command runs
        if not path.is_dir():
            print(f"error: {path} is not a directory", file=sys.stderr)
            return 2
        saved = profile.save_local_target(config.tracker, path)
        print(f"target set to {path} (saved in {_rel(config, saved)}, for this machine only)")
        if config.root_source == "env":
            print(f"note: {profile.TARGET_ENV} is set and still wins over it")
        return 0
    print(f"layout:   {config.layout}")
    print(f"target:   {config.root}{'' if config.root.is_dir() else '  (does not exist)'}")
    print(f"source:   {profile.describe_target_source(config)}")
    if config.root.is_dir():
        print(f"revision: {envinfo.revision(config.root)}")
    return 0


def ask_target(config: Config) -> Config:
    """First interactive run of a standalone tracker: ask where the target is.

    Only when a person is at the terminal: agents and scripts never block on a
    question, they get the ".." default (and a warning from check).
    """
    if config.root_source != "default" or not (sys.stdin.isatty() and sys.stdout.isatty()):
        return config
    print("This tracker is standalone (its own repository) and does not know yet")
    print("where the repository under test, the target, is on this machine.")
    while True:
        answer = input(f"Target directory [{config.root}]: ").strip()
        path = Path(answer).expanduser().resolve() if answer else config.root
        if path.is_dir():
            break
        print(f"{path} is not a directory")
    saved = profile.save_local_target(config.tracker, path)
    print(f"saved in {_rel(config, saved)} (change it with: python tools/il.py target PATH)\n")
    return load()


def cmd_init(config: Config, args: argparse.Namespace) -> int:
    doomed = example.plan(config)
    if doomed and not args.yes:
        print("This removes the guided example for good:")
        for path in doomed:
            print(f"  {_rel(config, path)}")
        print("and its entries in README.md.")
        if input("Continue? [y/N] ").strip().lower() not in ("y", "yes"):
            print("nothing changed")
            return 1
    layout = args.layout
    if layout is None and not args.yes and sys.stdin.isatty():
        print("Where does this tracker live?")
        print("  embedded    inside the project it tracks (as issues/, for example)")
        print("  standalone  in a repository of its own, next to a clone of the project")
        while layout not in profile.LAYOUTS:
            layout = input(f"Layout [{config.layout}]: ").strip() or config.layout
    actions = example.init(config, args.name, layout)
    for action in actions:
        print(action)
    if not actions:
        print("nothing to do: the tracker is already initialized")
    ask_target(load())  # a tracker that just became standalone needs its target
    return 0


# --- argument parsing ------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="il.py", description="Keep the issue tracker consistent and its PoCs running.")
    sub = parser.add_subparsers(dest="command", metavar="<command>", required=True)

    p = sub.add_parser("run", help="run the PoCs and check their expectations")
    p.add_argument("component", nargs="?", help="only the PoCs of this component")
    p.add_argument("-v", "--verbose", action="store_true", help="show the output of failing PoCs")
    p.add_argument("--tail", type=int, default=20, help="output lines shown per failure with -v (default 20)")
    p.set_defaults(handler=cmd_run)

    p = sub.add_parser("flaky", help="run one PoC many times and report its failure rate")
    p.add_argument("poc", help="path to the PoC file")
    p.add_argument("-n", "--runs", type=int, default=20, help="number of runs (default 20)")
    p.add_argument("-q", "--quiet", action="store_true", help="print only the summary")
    p.set_defaults(handler=cmd_flaky)

    p = sub.add_parser("check", help="check the tracker format and the README index")
    p.add_argument("--errors-only", action="store_true", help="hide warnings")
    p.set_defaults(handler=cmd_check)

    p = sub.add_parser("index", help="rebuild the component table of README.md")
    p.set_defaults(handler=cmd_index)

    p = sub.add_parser("log", help="append a dated entry to the README review log")
    p.add_argument("text", help="the entry, without the date")
    p.set_defaults(handler=cmd_log)

    p = sub.add_parser("priority", help="add, close or list Top priorities entries")
    p.add_argument("action", choices=("add", "close", "list"))
    p.add_argument("id", nargs="?", help="finding ID (add, close)")
    p.add_argument("text", nargs="?", default="",
                   help="add: the summary (default: the finding's title); close: how it was fixed")
    p.set_defaults(handler=cmd_priority)

    p = sub.add_parser("site", help="generate the static status site (dashboard, stats, timeline, graph)")
    p.add_argument("-o", "--output", help="output directory (default: [site] output, else site/)")
    p.add_argument("--run", action="store_true", help="run all PoCs first, so the site shows fresh results")
    p.set_defaults(handler=cmd_site)

    p = sub.add_parser("badge", help="write only the status badge (an SVG for the project's README)")
    p.add_argument("-o", "--output", help="output file (default: [badge] output, else badge.svg)")
    p.set_defaults(handler=cmd_badge)

    p = sub.add_parser("new-component", help="create a component file and its PoC directory")
    p.add_argument("name", help="file name without .md, lowercase kebab-case (e.g. parser)")
    p.add_argument("prefix", help="ID prefix, uppercase (e.g. PARSE)")
    p.add_argument("description", help="the **Component:** value, e.g. \"`src/parser` (parser.c, ast.h)\"")
    p.set_defaults(handler=cmd_new_component)

    p = sub.add_parser("new-finding", help="add a finding skeleton with the next free ID")
    p.add_argument("component", help="component file name without .md")
    p.add_argument("title", help="short noun phrase naming the defect")
    p.add_argument("-s", "--severity", default="Medium", help="Critical, High, Medium, Low or Info, with an optional qualifier")
    p.add_argument("-l", "--location", default="", help="e.g. \"`src/x.c:42` (`parse_expr`)\"")
    p.add_argument("--agent", help="your agent name, required when the component is claimed")
    p.set_defaults(handler=cmd_new_finding)

    p = sub.add_parser("claim", help="claim a component before working on it")
    p.add_argument("component")
    p.add_argument("--agent", required=True, help="who will own the component")
    p.add_argument("--task", default="", help="what the agent is doing")
    p.add_argument("--by", default="", help="the orchestrator assigning it (required in orchestrator mode)")
    p.set_defaults(handler=cmd_claim)

    p = sub.add_parser("release", help="release a component when done")
    p.add_argument("component")
    p.add_argument("--agent", required=True)
    p.add_argument("--force", action="store_true", help="release a claim held by someone else")
    p.set_defaults(handler=cmd_release)

    p = sub.add_parser("claims", help="list the current claims")
    p.set_defaults(handler=cmd_claims)

    p = sub.add_parser("env", help="describe the environment for a **Found:** line")
    p.set_defaults(handler=cmd_env)

    p = sub.add_parser("init", help="remove the guided example and set the project name")
    p.add_argument("--name", default="", help="project name to put in README.md and issuelog.ini")
    p.add_argument("--layout", choices=profile.LAYOUTS,
                   help="embedded: the tracker lives inside the project; standalone: it has its own repository")
    p.add_argument("-y", "--yes", action="store_true", help="do not ask for confirmation")
    p.set_defaults(handler=cmd_init)

    p = sub.add_parser("target", help="show the target (the repository under test), or set it for this machine")
    p.add_argument("path", nargs="?", help="the target directory, saved in issuelog.local.ini")
    p.set_defaults(handler=cmd_target)

    return parser


EXPECTED_ERRORS = (
    ConfigError, claims.ClaimError, readme.ReadmeError, scaffold.ScaffoldError, example.ExampleError,
    site.SiteError,
)


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        config = load()
        if args.command != "target":  # 'target' shows or sets it: no question first
            config = ask_target(config)
        return args.handler(config, args)
    except EXPECTED_ERRORS as exc:
        # Known failures get one clear line, not a traceback.
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        return 130
