"""Component claims and the short lock that serializes README writes.

A claim is a small JSON file, claims/<component>.json, saying which agent owns
a component and since when. It is created with O_CREAT | O_EXCL: the operating
system guarantees that, of two agents creating the same file at the same
moment, exactly one succeeds. That is what makes a claim safe without a server
or a lock daemon, on Windows as on Unix.

Claims only coordinate agents that share one checkout (the same directory on
disk). Agents working in separate clones cannot see each other's claims: use
the orchestrator mode there (GUIDE.md §12).
"""

from __future__ import annotations

import contextlib
import getpass
import json
import os
import socket
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator, List, Optional

README_LOCK = ".readme.lock"
README_LOCK_WAIT = 10.0  # seconds a writer waits for another one to finish
README_LOCK_STALE = 60.0  # a README lock older than this was left by a crashed writer


class ClaimError(Exception):
    pass


@dataclass
class Claim:
    component: str
    agent: str
    task: str
    assigned_by: str  # empty when the agent claimed the component itself
    created: str  # ISO 8601, UTC
    host: str
    user: str

    def age_hours(self) -> float:
        created = datetime.fromisoformat(self.created)
        return (datetime.now(timezone.utc) - created).total_seconds() / 3600


def _claim_path(claims_dir: Path, component: str) -> Path:
    return claims_dir / f"{component}.json"


def _create_exclusive(path: Path, content: str) -> bool:
    """Create path with content only if it does not exist yet. Atomic."""
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        return False
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(content)
    return True


def read_claim(claims_dir: Path, component: str) -> Optional[Claim]:
    path = _claim_path(claims_dir, component)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        raise ClaimError(f"{path}: unreadable claim ({exc})") from exc
    return Claim(**data)


def list_claims(claims_dir: Path) -> List[Claim]:
    if not claims_dir.is_dir():
        return []
    return [c for c in (read_claim(claims_dir, p.stem) for p in sorted(claims_dir.glob("*.json"))) if c]


def _user() -> str:
    # getuser() reads environment variables and the password database; on a
    # minimal Windows or container setup it can find neither and raise.
    try:
        return getpass.getuser()
    except Exception:  # noqa: BLE001 - any failure just means "unknown"
        return "unknown"


def claim(claims_dir: Path, component: str, agent: str, task: str = "", assigned_by: str = "") -> Claim:
    new = Claim(
        component=component,
        agent=agent,
        task=task,
        assigned_by=assigned_by,
        created=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        host=socket.gethostname(),
        user=_user(),
    )
    if not _create_exclusive(_claim_path(claims_dir, component), json.dumps(new.__dict__, indent=2) + "\n"):
        holder = read_claim(claims_dir, component)
        owner = holder.agent if holder else "another agent"
        raise ClaimError(f"'{component}' is already claimed by {owner}")
    return new


def release(claims_dir: Path, component: str, agent: str, force: bool = False) -> Claim:
    holder = read_claim(claims_dir, component)
    if holder is None:
        raise ClaimError(f"'{component}' is not claimed")
    if holder.agent != agent and not force:
        raise ClaimError(f"'{component}' is claimed by {holder.agent}, not {agent} (use --force to take it away)")
    _claim_path(claims_dir, component).unlink()
    return holder


def require_owner(claims_dir: Path, component: str, agent: Optional[str]) -> None:
    """Refuse to write a component that another agent has claimed."""
    holder = read_claim(claims_dir, component)
    if holder is None:
        return
    if agent is None:
        raise ClaimError(f"'{component}' is claimed by {holder.agent}: pass --agent to write it")
    if holder.agent != agent:
        raise ClaimError(f"'{component}' is claimed by {holder.agent}, not {agent}")


@contextlib.contextmanager
def readme_lock(claims_dir: Path) -> Iterator[None]:
    """Hold an exclusive lock while reading, changing and writing README.md.

    Writes to the README are read-modify-write: without the lock, two agents
    updating it at once would each overwrite the other's change.
    """
    path = claims_dir / README_LOCK
    deadline = time.monotonic() + README_LOCK_WAIT
    owner = f"{socket.gethostname()} pid {os.getpid()}\n"

    while not _create_exclusive(path, owner):
        # A writer that crashed while holding the lock never removes it.
        # Nobody holds the README for a minute, so an older lock is stale.
        try:
            if time.time() - path.stat().st_mtime > README_LOCK_STALE:
                path.unlink()
                continue
        except FileNotFoundError:
            continue  # released between our attempt and the stat
        if time.monotonic() > deadline:
            raise ClaimError(f"README.md is locked by another writer ({path}); retry, or delete the file if no one is writing")
        time.sleep(0.1)

    try:
        yield
    finally:
        with contextlib.suppress(FileNotFoundError):
            path.unlink()
