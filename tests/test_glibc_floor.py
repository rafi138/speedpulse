"""``packaging/glibc_floor.py``: the guard against shipping a bundle built for a
newer glibc than the supported distributions have."""

import importlib.util
import shutil
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "packaging" / "glibc_floor.py"
if not SCRIPT.exists():  # the sdist ships src/ and tests/ only
    pytest.skip("packaging/ is not part of this source tree", allow_module_level=True)


def _load():
    spec = importlib.util.spec_from_file_location("glibc_floor", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _system_libc() -> Path | None:
    """A real ELF library on this machine: the C library itself."""
    if not sys.platform.startswith("linux") or shutil.which("objdump") is None:
        return None
    import ctypes

    try:
        ctypes.CDLL("libc.so.6")
    except OSError:
        return None
    # Where the dynamic linker actually mapped it, whatever the architecture.
    with open("/proc/self/maps", encoding="utf-8") as maps:
        for line in maps:
            path = line.rstrip("\n").partition(" /")[2]
            if path.endswith("/libc.so.6"):
                return Path("/" + path)
    return None


def test_newest_version_mark_wins():
    assert _load().newest_glibc_in("GLIBC_2.2.5 GLIBC_2.34 GLIBC_2.4 GLIBC_2.38") == (2, 38)
    assert _load().newest_glibc_in("no marks here") is None


def test_marks_that_say_nothing_are_ignored():
    # Carried by many objects; neither tells how recent a glibc is needed.
    table = "GLIBC_PRIVATE GLIBC_2 GLIBC_2.2.5"
    assert _load().newest_glibc_in(table) == (2, 2)
    assert _load().newest_glibc_in("GLIBC_PRIVATE GLIBC_2") is None


def test_version_marks_need_word_boundaries():
    assert _load().newest_glibc_in("XGLIBC_2.99 GLIBC_2.39.1") == (2, 39)


def test_scan_finds_the_needs_of_a_real_library(tmp_path):
    libc = _system_libc()
    if libc is None:
        pytest.skip("needs objdump and a glibc system")
    module = _load()
    shutil.copy2(libc, tmp_path / "libcopy.so.6")
    (tmp_path / "not-elf.txt").write_text("GLIBC_9.9", encoding="utf-8")

    needs = module.scan(tmp_path)
    # The C library itself is where the marks are defined, so it has them all.
    assert needs == {tmp_path / "libcopy.so.6": module.newest_glibc_in_file(libc)}
    assert needs[tmp_path / "libcopy.so.6"] >= (2, 2)


def test_check_fails_above_the_limit_and_passes_under_it(tmp_path, capsys):
    libc = _system_libc()
    if libc is None:
        pytest.skip("needs objdump and a glibc system")
    module = _load()
    shutil.copy2(libc, tmp_path / "libcopy.so.6")

    assert module.main(["check", "--max", "1.0", str(tmp_path)]) == 1
    failure = capsys.readouterr().out
    assert "::error::" in failure and "libcopy.so.6" in failure

    assert module.main(["check", "--max", "99.0", str(tmp_path)]) == 0


def test_floor_is_never_below_the_minimum(tmp_path, capsys):
    libc = _system_libc()
    if libc is None:
        pytest.skip("needs objdump and a glibc system")
    module = _load()
    shutil.copy2(libc, tmp_path / "libcopy.so.6")
    needed = module.newest_glibc_in_file(libc)
    assert needed is not None

    # The floor follows the bundle, but is never reported below --at-least.
    for at_least in ("2.0", "2.38", "99.0"):
        assert module.main(["floor", "--at-least", at_least, str(tmp_path)]) == 0
    low, middle, high = capsys.readouterr().out.split()
    assert (low, high) == (f"{needed[0]}.{needed[1]}", "99.0")
    assert middle == (low if needed >= (2, 38) else "2.38")


def test_nothing_found_is_an_error_not_a_pass(tmp_path, capsys):
    # A wrong path must not sail through the check unchecked.
    for command in (["check", "--max", "2.39"], ["floor", "--at-least", "2.38"], ["scan"]):
        assert _load().main([*command, str(tmp_path)]) == 2
    assert "::error::no ELF binaries found" in capsys.readouterr().out


def test_a_missing_objdump_is_an_error(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr("shutil.which", lambda name: None)
    assert _load().main(["check", "--max", "2.39", str(tmp_path)]) == 2
    assert "objdump" in capsys.readouterr().out


def test_floor_follows_the_bundle_when_it_needs_more(tmp_path, capsys):
    libc = _system_libc()
    if libc is None:
        pytest.skip("needs objdump and a glibc system")
    shutil.copy2(libc, tmp_path / "libcopy.so.6")
    assert _load().main(["floor", "--at-least", "2.38", str(tmp_path)]) == 0
    needed = _load().newest_glibc_in_file(libc)
    assert capsys.readouterr().out.strip() == f"{needed[0]}.{needed[1]}"


def test_scan_of_a_directory_without_binaries_is_empty(tmp_path):
    (tmp_path / "readme.md").write_text("hello", encoding="utf-8")
    assert _load().scan(tmp_path) == {}
