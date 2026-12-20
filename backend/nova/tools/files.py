"""Phase 2 file tools: manage files inside approved folders only.

Every path is checked by the folder guard (fully resolved, inside an approved folder).
Deleting always needs approval and sends items to the Recycle Bin. Replacing an
existing file needs approval. Changing more than BULK_LIMIT items at once needs one
approval that lists every item. Approved folders themselves can't be moved or deleted.
"""

from __future__ import annotations

import os
import re
import shutil
from datetime import datetime
from pathlib import Path

from pydantic import BaseModel, Field

from nova.security.paths import PathRejected, is_inside
from nova.tools.base import Assessment, Risk, Tool, ToolContext, ToolResult

BULK_LIMIT = 5
_BAD_NAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def _deny(desc: str, reason: str) -> Assessment:
    return Assessment(risk=Risk.DENY, description=desc, deny_reason=reason)


def _is_root(ctx: ToolContext, p: Path) -> bool:
    return any(os.path.normcase(str(p)) == os.path.normcase(str(a)) for a in ctx.folders.approved)


def _list(paths: list[Path]) -> str:
    return "; ".join(p.name for p in paths)


def where_is(ctx: ToolContext, missing: Path) -> str:
    """Help after a wrong path: the likely right one, and what the nearest folder holds.

    Seen with the real model: asked about D:\\...\\nova-test\\files, it looked for
    D:\\...\\nova-test\\Docs, dropping "files" from the path."""
    hint = ""
    match = best_match(ctx, missing)
    if match is not None:
        hint = f" Did you mean {match}?"
    parent = missing.parent
    while not parent.exists() and parent != parent.parent:
        parent = parent.parent
    if parent.is_dir() and any(is_inside(parent, r) for r in ctx.folders.approved):
        names = sorted(e.name + ("\\" if e.is_dir() else "") for e in parent.iterdir())[:30]
        hint += f" {parent} contains: {', '.join(names) or '(nothing)'}."
    return hint


def best_match(ctx: ToolContext, missing: Path, *, unique: bool = False) -> Path | None:
    """The existing item inside an approved folder that a wrong path most likely meant.

    With unique, only a match that clearly beats every other candidate."""
    want = [p.lower() for p in missing.parts[-2:]]
    best: list[tuple[int, int, Path]] = []
    seen = 0
    text = os.path.normcase(ctx.instruction or "")
    for root in ctx.folders.approved:
        for dirpath, dirnames, filenames in os.walk(root):
            depth = len(Path(dirpath).relative_to(root).parts)
            if depth >= 4:
                dirnames[:] = []
            for name in dirnames + filenames:
                seen += 1
                if name.lower() != want[-1]:
                    continue
                cand = Path(dirpath) / name
                score = 2 if len(want) == 2 and cand.parent.name.lower() == want[0] else 1
                named = 1 if os.path.normcase(str(cand.parent)) in text else 0
                best.append((score, named, cand))
            if seen > 5000:
                break
    if not best:
        return None
    best.sort(key=lambda t: (-t[0], -t[1], len(str(t[2]))))
    if unique and len(best) > 1 and best[1][:2] == best[0][:2]:
        return None
    return best[0][2]


def _rejected(ctx: ToolContext, raws: list[str], e: PathRejected) -> str:
    """The reason a path was refused, plus where the item probably is."""
    for raw in raws:
        try:
            ctx.folders.check(raw)
        except PathRejected:
            name = re.split(r"[\\/:]", raw.strip())[-1]
            if name:
                return str(e) + where_is(ctx, Path(name))
    return str(e)


_PATH_START = re.compile(r"(?<![\w])([A-Za-z]:\\|/)")


def named_folders(instruction: str) -> list[Path]:
    """Existing folders written out in the instruction ("In D:\\Nova AI\\files create ...").

    Paths may contain spaces, so each candidate is shortened word by word until it names
    an existing folder."""
    found: list[Path] = []
    text = instruction or ""
    for m in _PATH_START.finditer(text):
        words = text[m.start():].split(" ")
        for n in range(min(len(words), 12), 0, -1):
            cand = " ".join(words[:n]).rstrip(".,;:!?)\"'")
            try:
                if cand and os.path.isdir(cand):
                    found.append(Path(os.path.realpath(cand)))
                    break
            except (OSError, ValueError):
                continue
    return found


def _check_all(ctx: ToolContext, raws: list[str]) -> list[Path]:
    return [ctx.folders.check(r) for r in raws]


class ListFolder(Tool):
    name = "list_folder"
    summary = "List the files and folders inside an approved folder."

    class Args(BaseModel):
        path: str = Field(..., min_length=2, max_length=260)

    def describe(self, a):
        return f"List the folder {a.path}"

    async def assess(self, a, ctx):
        try:
            p = ctx.folders.check(a.path)
        except PathRejected as e:
            return _deny(self.describe(a), str(e))
        if not p.is_dir():
            # Listing only reads, so when one folder clearly fits, list that one (the real
            # model kept following its plan's wrong path and the task stopped).
            match = self._instead(ctx, p)
            if match is not None:
                return Assessment(risk=Risk.SAFE, description=f"List the folder {match}")
            return _deny(self.describe(a), f"{p} is not a folder." + where_is(ctx, p))
        return Assessment(risk=Risk.SAFE, description=self.describe(a))

    @staticmethod
    def _instead(ctx, p: Path) -> Path | None:
        m = best_match(ctx, p, unique=True)
        return m if m is not None and m.is_dir() else None

    async def run(self, a, ctx):
        p = ctx.folders.check(a.path)
        note = ""
        if not p.is_dir() and (m := self._instead(ctx, p)) is not None:
            note = f"Note: {p} does not exist, so NOVA listed {m}. Use this path from now on. "
            p = m
        entries = sorted(p.iterdir(), key=lambda e: (not e.is_dir(), e.name.lower()))
        lines = []
        for e in entries[:200]:
            if e.is_dir():
                lines.append(f"[folder] {e.name}")
            else:
                st = e.stat()
                when = datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M")
                lines.append(f"{e.name}  ({st.st_size} bytes, changed {when})")
        more = f"\n... and {len(entries) - 200} more" if len(entries) > 200 else ""
        return ToolResult(ok=True, message=f"{note}{p} contains {len(entries)} items:\n"
                          + ("\n".join(lines) or "(empty)") + more, data={"path": str(p)})


class CreateFolder(Tool):
    name = "create_folder"
    summary = "Create a new folder inside an approved folder."

    class Args(BaseModel):
        path: str = Field(..., min_length=2, max_length=260)

    def describe(self, a):
        return f"Create the folder {a.path}"

    async def assess(self, a, ctx):
        try:
            p = ctx.folders.check(a.path)
        except PathRejected as e:
            return _deny(self.describe(a), str(e))
        if _BAD_NAME.search(p.name):
            return _deny(self.describe(a), f"'{p.name}' is not a valid folder name.")
        if p.exists() and not p.is_dir():
            return _deny(self.describe(a), f"A file named {p.name} is already there.")
        for named in named_folders(ctx.instruction):
            # Seen with the real model: asked for Docs "in ...\\files", it made it one level up.
            if p.parent != named and is_inside(named, p.parent) and not is_inside(p, named):
                return _deny(self.describe(a), f"The user named the folder {named}. Did you "
                                               f"mean {named / p.name}?")
        return Assessment(risk=Risk.SAFE, description=f"Create the folder {p}")

    async def run(self, a, ctx):
        p = ctx.folders.check(a.path)
        existed = p.is_dir()
        p.mkdir(parents=True, exist_ok=True)
        return ToolResult(ok=p.is_dir(), verified=p.is_dir(),
                          message=f"The folder {p} {'already existed' if existed else 'was created'}.")


class _Transfer(Tool):
    """copy_files and move_files: items into a destination folder."""

    verb = "copy"

    class Args(BaseModel):
        sources: list[str] = Field(..., min_length=1, max_length=200)
        destination_folder: str = Field(..., min_length=2, max_length=260)

    def describe(self, a):
        n = len(a.sources)
        what = Path(a.sources[0]).name if n == 1 else f"{n} items"
        return f"{self.verb.capitalize()} {what} to {a.destination_folder}"

    async def assess(self, a, ctx):
        desc = self.describe(a)
        try:
            srcs = _check_all(ctx, a.sources)
            dest = ctx.folders.check(a.destination_folder)
        except PathRejected as e:
            return _deny(desc, _rejected(ctx, [*a.sources, a.destination_folder], e))
        missing = [s for s in srcs if not s.exists()]
        if missing:
            return _deny(desc, f"Not found: {missing[0]}." + where_is(ctx, missing[0]))
        if not dest.is_dir():
            return _deny(desc, f"{dest} is not an existing folder. Create it first with "
                               "create_folder." + where_is(ctx, dest))
        if self.verb == "move" and any(_is_root(ctx, s) for s in srcs):
            return _deny(desc, "An approved folder itself cannot be moved.")
        if any(s.is_dir() and is_inside(dest, s) for s in srcs):
            return _deny(desc, "A folder cannot be put inside itself.")
        if self.verb == "copy" and any(s.is_dir() for s in srcs):
            return _deny(desc, "Only files can be copied. Create a folder and copy the files "
                               "into it.")
        clashes = [dest / s.name for s in srcs if (dest / s.name).exists()
                   and os.path.normcase(str(dest / s.name)) != os.path.normcase(str(s))]
        if clashes:
            return Assessment(risk=Risk.CONFIRM, description=(
                f"{desc}, replacing existing: {_list(clashes)}"))
        if len(srcs) > BULK_LIMIT or any(s.is_dir() for s in srcs):
            return Assessment(risk=Risk.CONFIRM, description=f"{desc}: {_list(srcs)}")
        return Assessment(risk=Risk.SAFE, description=f"{desc}: {_list(srcs)}")

    async def run(self, a, ctx):
        srcs = _check_all(ctx, a.sources)
        dest = ctx.folders.check(a.destination_folder)
        done, failed = [], []
        for s in srcs:
            target = dest / s.name
            ctx.folders.check(str(target))  # re-check the final path
            try:
                if self.verb == "copy":
                    shutil.copy2(s, target)
                else:
                    if target.exists() and target.is_file():
                        target.unlink()  # approved replacement
                    shutil.move(str(s), str(target))
                ok = target.exists() and (self.verb == "copy" or not s.exists())
            except OSError as e:
                failed.append(f"{s.name} ({e.strerror or e})")
                continue
            (done if ok else failed).append(s.name)
        msg = f"{self.verb.capitalize()}d {len(done)} item(s) to {dest}: {', '.join(done) or '-'}."
        if failed:
            msg += f" Failed: {', '.join(failed)}."
        return ToolResult(ok=not failed, verified=not failed, message=msg)


class CopyFiles(_Transfer):
    name = "copy_files"
    summary = "Copy files into a folder (both inside approved folders)."
    verb = "copy"


class MoveFiles(_Transfer):
    name = "move_files"
    summary = "Move files or folders into a folder (both inside approved folders)."
    verb = "move"


class RenameFile(Tool):
    name = "rename_file"
    summary = "Rename a file or folder inside an approved folder (new name only, no path)."

    class Args(BaseModel):
        path: str = Field(..., min_length=2, max_length=260)
        new_name: str = Field(..., min_length=1, max_length=200)

    def describe(self, a):
        return f"Rename {Path(a.path).name} to {a.new_name}"

    async def assess(self, a, ctx):
        desc = self.describe(a)
        try:
            p = ctx.folders.check(a.path)
        except PathRejected as e:
            return _deny(desc, _rejected(ctx, [a.path], e))
        if not p.exists():
            return _deny(desc, f"{p} was not found." + where_is(ctx, p))
        if _is_root(ctx, p):
            return _deny(desc, "An approved folder itself cannot be renamed.")
        if _BAD_NAME.search(a.new_name) or a.new_name.strip(" .") != a.new_name or \
                a.new_name in (".", ".."):
            return _deny(desc, f"'{a.new_name}' is not a valid name (no path or special characters).")
        target = p.with_name(a.new_name)
        try:
            ctx.folders.check(str(target))
        except PathRejected as e:
            return _deny(desc, str(e))
        if target.exists() and os.path.normcase(str(target)) != os.path.normcase(str(p)):
            return _deny(desc, f"Something named {a.new_name} is already there.")
        return Assessment(risk=Risk.SAFE, description=desc)

    async def run(self, a, ctx):
        p = ctx.folders.check(a.path)
        target = ctx.folders.check(str(p.with_name(a.new_name)))
        p.rename(target)
        ok = target.exists()
        return ToolResult(ok=ok, verified=ok, message=f"Renamed to {target}." if ok else
                          f"{p.name} could not be renamed.")


class DeleteFiles(Tool):
    name = "delete_files"
    summary = "Move files or folders to the Recycle Bin (always asks the user first)."

    class Args(BaseModel):
        paths: list[str] = Field(..., min_length=1, max_length=200)

    def describe(self, a):
        n = len(a.paths)
        return f"Move {Path(a.paths[0]).name if n == 1 else f'{n} items'} to the Recycle Bin"

    async def assess(self, a, ctx):
        desc = self.describe(a)
        try:
            paths = _check_all(ctx, a.paths)
        except PathRejected as e:
            return _deny(desc, _rejected(ctx, a.paths, e))
        missing = [p for p in paths if not p.exists()]
        if missing:
            return _deny(desc, f"Not found: {missing[0]}." + where_is(ctx, missing[0]))
        if any(_is_root(ctx, p) for p in paths):
            return _deny(desc, "An approved folder itself cannot be deleted.")
        return Assessment(risk=Risk.CONFIRM, description=f"{desc}: {_list(paths)}")

    async def run(self, a, ctx):
        from send2trash import send2trash

        paths = _check_all(ctx, a.paths)
        done, failed = [], []
        for p in paths:
            try:
                send2trash(str(p))
            except Exception as e:  # noqa: BLE001
                failed.append(f"{p.name} ({e})")
                continue
            (failed if p.exists() else done).append(p.name)
        msg = f"Moved {len(done)} item(s) to the Recycle Bin: {', '.join(done) or '-'}."
        if failed:
            msg += f" Failed: {', '.join(failed)}."
        return ToolResult(ok=not failed, verified=not failed, message=msg)


FILE_TOOLS = [ListFolder, CreateFolder, CopyFiles, MoveFiles, RenameFile, DeleteFiles]
