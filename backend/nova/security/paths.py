"""Approved-folder checks. The agent may only touch files inside folders the user approved.

Every path is fully resolved (symlinks and '..' removed) before it is compared, so a
path cannot escape an approved folder through tricks like ``Approved\\..\\Windows``.
"""

from __future__ import annotations

import ntpath
import os
import re
from pathlib import Path, PurePath, PureWindowsPath

_WIN_RESERVED = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}
_BAD_CHARS = re.compile(r'[<>"|?*\x00-\x1f]')


class PathRejected(ValueError):
    pass


def _check_windows_name_rules(raw: str) -> None:
    if raw.startswith(("\\\\?\\", "\\\\.\\", "//?/", "//./")):
        raise PathRejected("Device paths are not allowed.")
    if raw.startswith(("\\\\", "//")):
        raise PathRejected("Network paths are not allowed.")
    _drive, rest = ntpath.splitdrive(raw)
    if ":" in rest:
        raise PathRejected("Alternate data streams are not allowed.")
    for part in PureWindowsPath(rest).parts:
        if part in ("\\", "/"):
            continue
        if _BAD_CHARS.search(part):
            raise PathRejected(f"The name '{part}' contains characters Windows does not allow.")
        stem = part.split(".")[0].upper()
        if stem in _WIN_RESERVED:
            raise PathRejected(f"'{part}' is a reserved Windows name.")


def resolve(raw: str, *, windows_rules: bool | None = None) -> Path:
    if not raw or not raw.strip():
        raise PathRejected("Empty path.")
    raw = os.path.expandvars(os.path.expanduser(raw.strip()))
    if windows_rules if windows_rules is not None else os.name == "nt":
        _check_windows_name_rules(raw)
    p = Path(raw)
    if not p.is_absolute():
        raise PathRejected("Use a full path, for example C:\\Users\\you\\Documents\\note.txt.")
    return Path(os.path.realpath(p))


def _key(p: PurePath) -> str:
    return os.path.normcase(str(p))


def is_inside(child: Path, parent: Path) -> bool:
    c, par = _key(child), _key(parent).rstrip("\\/")
    return c == par or c.startswith(par + os.sep)


class FolderGuard:
    def __init__(self, approved: list[str]):
        self.approved = [Path(os.path.realpath(a)) for a in approved]

    def check(self, raw: str) -> Path:
        """Return the resolved path if it is inside an approved folder, else raise."""
        p = resolve(raw)
        if not self.approved:
            raise PathRejected("No folders are approved yet. Add one in Settings > Approved folders.")
        if not any(is_inside(p, a) for a in self.approved):
            raise PathRejected(f"'{p}' is outside your approved folders.")
        return p
