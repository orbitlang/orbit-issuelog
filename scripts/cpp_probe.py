"""Build and run one C++ probe PoC against the built libOrbiter.

Used by the [poc.cpp] section of issuelog.ini:

    python scripts/cpp_probe.py <probe.cpp> <build dir> <orbit root>

A probe is a self-checking program: it prints its own PASS/FAIL lines and
exits 0 only when every case passes. This script compiles it with clang++
(override with the CXX environment variable), runs it, and exits with the
probe's own exit code, or 2 when it cannot be built.

The orbiter headers reach <gyro/gyro.h>, so two gyro include roots are
needed, as for Orbit itself: gyro's own headers and the ones its build
generates (export.h, version.h). GYRO_INCLUDE and GYRO_BUILD_INCLUDE override
the search.
"""

import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Optional


def find_gyro_include(build: Path, root: Path) -> Optional[Path]:
    """Gyro's public headers: the path CMake fetched it from, a sibling checkout, or _deps."""
    if os.environ.get("GYRO_INCLUDE"):
        return Path(os.environ["GYRO_INCLUDE"])

    candidates = []
    cache = build / "CMakeCache.txt"
    if cache.is_file():
        match = re.search(r"^FETCHCONTENT_SOURCE_DIR_GYRO:PATH=(.*)$", cache.read_text(errors="replace"), re.M)
        if match and match.group(1).strip():
            candidates.append(Path(match.group(1).strip()))
    candidates += [root.parent / "gyro", build / "_deps" / "gyro-src"]

    for candidate in candidates:
        if (candidate / "gyro" / "include" / "gyro" / "gyro.h").is_file():
            return candidate / "gyro" / "include"
    return None


def find_gyro_build_include(build: Path) -> Optional[Path]:
    """The headers gyro's build generates (export.h), when gyro was built as a dependency."""
    if os.environ.get("GYRO_BUILD_INCLUDE"):
        return Path(os.environ["GYRO_BUILD_INCLUDE"])
    generated = build / "_deps" / "gyro-build" / "gyro" / "include"
    return generated if (generated / "gyro" / "export.h").is_file() else None


def main() -> int:
    if len(sys.argv) != 4:
        print(__doc__.strip().splitlines()[0], file=sys.stderr)
        print("usage: cpp_probe.py <probe.cpp> <build dir> <orbit root>", file=sys.stderr)
        return 2
    source, build, root = (Path(arg).resolve() for arg in sys.argv[1:])

    # Headers: the source root (#include <orbit/...>), the build tree
    # (generated version.h), stratum and gyro. Stratum and gyro are folded
    # into libOrbiter, so only -lOrbiter is linked.
    includes = [root, build / "include", root / "lib" / "stratum"]
    includes += [path for path in (find_gyro_include(build, root), find_gyro_build_include(build)) if path]

    with tempfile.TemporaryDirectory(prefix="orbit-probe-") as scratch:
        binary = Path(scratch) / source.stem
        command = [os.environ.get("CXX", "clang++"), "-std=c++17"]
        for include in includes:
            command += ["-I", str(include)]
        command += [str(source), "-L", str(build / "lib"), "-lOrbiter",
                    f"-Wl,-rpath,{build / 'lib'}", "-o", str(binary)]

        try:
            built = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        except OSError as exc:
            print(f"cannot run {command[0]}: {exc}")
            return 2
        if built.returncode != 0:
            print("build failed:")
            print(built.stdout.decode("utf-8", errors="replace"))
            return 2

        # The probe's output is the PoC's output: issuelog shows it on failure.
        return subprocess.run([str(binary)]).returncode


if __name__ == "__main__":
    sys.exit(main())
