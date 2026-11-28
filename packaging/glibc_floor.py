#!/usr/bin/env python3
"""Find the newest glibc the binaries in a bundle need, and check a limit.

Why this exists: a PyInstaller bundle picks up shared libraries from the
machine that builds it, and each carries the version marks of that machine's
glibc. GitHub's ``ubuntu-latest`` image moves on - it was already Ubuntu
26.04 while this project promised "Ubuntu 24.04+" - and the result installs
but never starts: ``version `GLIBC_2.43' not found``. Every release up to
and including 0.1.2 shipped a .deb like that. Building on the oldest
supported release avoids it; this script checks that is what happened, and
tells the .deb what to depend on.

Usage::

    python packaging/glibc_floor.py scan dist/speedpulse             # newest needed
    python packaging/glibc_floor.py check --max 2.39 dist/speedpulse  # exit 1 above
    python packaging/glibc_floor.py floor --at-least 2.38 dist/speedpulse
"""

from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

_GLIBC_MARK = re.compile(r"\bGLIBC_(\d+)\.(\d+)\b")
_ELF_MAGIC = b"\x7fELF"

Version = tuple[int, int]


def newest_glibc_in(symbol_table: str) -> Version | None:
    """The newest ``GLIBC_X.Y`` version mark in ``objdump -T`` output.

    Only exact marks count: ``GLIBC_PRIVATE`` and the bare ``GLIBC_2`` that
    some objects carry say nothing about how recent a glibc is needed.
    """
    marks = [(int(major), int(minor)) for major, minor in _GLIBC_MARK.findall(symbol_table)]
    return max(marks) if marks else None


def newest_glibc_in_file(path: Path) -> Version | None:
    """The newest glibc one ELF file needs, or None if it needs none."""
    try:
        table = subprocess.run(
            ["objdump", "-T", str(path)],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:  # no objdump: not something this script can look at
        return None
    if table.returncode != 0:  # a static object, or not an object at all
        return None
    return newest_glibc_in(table.stdout)


def elf_files(root: Path) -> Iterator[Path]:
    """Regular ELF files below *root*, symbolic links aside."""
    for path in sorted(root.rglob("*")):
        if path.is_symlink() or not path.is_file():
            continue
        with path.open("rb") as handle:
            if handle.read(4) == _ELF_MAGIC:
                yield path


def scan(root: Path) -> dict[Path, Version]:
    """Newest glibc needed by each ELF file under *root* that needs any."""
    needs: dict[Path, Version] = {}
    for path in elf_files(root):
        version = newest_glibc_in_file(path)
        if version is not None:
            needs[path] = version
    return needs


def _format(version: Version) -> str:
    return f"{version[0]}.{version[1]}"


def _parse(version: str) -> Version:
    major, _, minor = version.partition(".")
    return int(major), int(minor or 0)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Newest glibc a bundle needs.")
    commands = parser.add_subparsers(dest="command", required=True)

    scan_parser = commands.add_parser("scan", help="print the newest glibc the bundle needs")
    scan_parser.add_argument("root", type=Path)

    check_parser = commands.add_parser("check", help="fail if the bundle needs more than --max")
    check_parser.add_argument("--max", required=True, metavar="X.Y")
    check_parser.add_argument("root", type=Path)

    floor_parser = commands.add_parser("floor", help="print the glibc a package should depend on")
    floor_parser.add_argument("--at-least", default="2.38", metavar="X.Y")
    floor_parser.add_argument("root", type=Path)

    args = parser.parse_args(argv)
    if shutil.which("objdump") is None:
        print("::error::objdump (binutils) is required to read version marks")
        return 2
    needs = scan(args.root)
    newest = max(needs.values(), default=(2, 0))
    if not needs:
        # An empty result would pass the check without checking anything.
        print(f"::error::no ELF binaries found under {args.root}")
        return 2

    if args.command == "scan":
        for path, version in sorted(needs.items(), key=lambda item: item[1], reverse=True)[:10]:
            print(f"{_format(version):>7}  {path.relative_to(args.root)}")
        print(f"newest glibc needed: {_format(newest)}")
        return 0

    if args.command == "check":
        limit = _parse(args.max)
        too_new = {path: v for path, v in needs.items() if v > limit}
        if not too_new:
            print(f"OK: nothing needs glibc newer than {_format(limit)}")
            return 0
        print(f"::error::the bundle needs glibc {_format(newest)}, the limit is {_format(limit)}")
        for path, version in sorted(too_new.items(), key=lambda item: item[1], reverse=True)[:20]:
            print(f"  {_format(version)}  {path.relative_to(args.root)}")
        return 1

    # floor: what a package should declare - never below --at-least
    print(_format(max(newest, _parse(args.at_least))))
    return 0


if __name__ == "__main__":
    sys.exit(main())
