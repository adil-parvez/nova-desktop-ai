import os

import pytest

from nova.security.paths import FolderGuard, PathRejected, _check_windows_name_rules, resolve


def test_inside_approved_folder(approved):
    g = FolderGuard([str(approved)])
    assert g.check(str(approved / "note.txt")) == (approved / "note.txt").resolve()
    assert g.check(str(approved / "sub" / "x.txt")).name == "x.txt"


def test_outside_rejected(approved, tmp_path):
    g = FolderGuard([str(approved)])
    with pytest.raises(PathRejected, match="outside"):
        g.check(str(tmp_path / "other.txt"))


def test_dotdot_escape_rejected(approved):
    g = FolderGuard([str(approved)])
    with pytest.raises(PathRejected):
        g.check(str(approved / ".." / "escape.txt"))


def test_prefix_sibling_not_confused(tmp_path, approved):
    sibling = tmp_path / "ApprovedEvil"
    sibling.mkdir()
    g = FolderGuard([str(approved)])
    with pytest.raises(PathRejected):
        g.check(str(sibling / "x.txt"))


@pytest.mark.skipif(os.name == "nt", reason="symlinks need admin on Windows")
def test_symlink_escape_rejected(approved, tmp_path):
    outside = tmp_path / "secret"
    outside.mkdir()
    (approved / "link").symlink_to(outside, target_is_directory=True)
    g = FolderGuard([str(approved)])
    with pytest.raises(PathRejected):
        g.check(str(approved / "link" / "x.txt"))


def test_relative_and_empty_rejected(approved):
    g = FolderGuard([str(approved)])
    for bad in ["", "   ", "note.txt", "docs/note.txt"]:
        with pytest.raises(PathRejected):
            g.check(bad)


def test_no_folders_approved(tmp_path):
    with pytest.raises(PathRejected, match="No folders"):
        FolderGuard([]).check(str(tmp_path / "a.txt"))


@pytest.mark.parametrize("raw", [
    r"\\?\C:\Windows\x.txt", r"\\.\PhysicalDrive0", r"\\server\share\x.txt",
    r"C:\Users\me\file.txt:hidden", r"C:\Users\me\CON.txt", r"C:\Users\me\nul",
    r"C:\Users\me\bad|name.txt", r"C:\Users\me\what?.txt",
])
def test_windows_name_rules(raw):
    with pytest.raises(PathRejected):
        _check_windows_name_rules(raw)


def test_windows_name_rules_accepts_normal():
    _check_windows_name_rules(r"C:\Users\me\Documents\NOVA\note 1.txt")


def test_resolve_expands_home():
    assert resolve("~/x.txt").is_absolute()
