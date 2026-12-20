"""Phase 2 package 4: file tools inside approved folders."""

import sys
import uuid
from pathlib import Path

import pytest

from nova.browser.controller import FakeBrowser
from nova.computer.fake import fake_backend
from nova.computer.runner import ThreadRunner
from nova.config import AppSettings
from nova.security.paths import FolderGuard
from nova.tools.base import Risk, ToolContext
from nova.tools.builtin import default_registry
from tests.conftest import TRASH_HOME

reg = default_registry()


@pytest.fixture
def ctx(approved, tmp_path):
    computer, _ = fake_backend()
    return ToolContext(task_id="t", computer=computer, automation=ThreadRunner("t"),
                       browser=FakeBrowser(), browser_runner=ThreadRunner("b"),
                       settings=AppSettings(), folders=FolderGuard([str(approved)]),
                       data_dir=tmp_path, instruction="tidy my files")


async def risk(ctx, tool, **args):
    t, a = reg.parse(tool, args)
    return await t.assess(a, ctx)


async def run(ctx, tool, **args):
    t, a = reg.parse(tool, args)
    return await t.run(a, ctx)


def _files(folder, *names):
    for n in names:
        (folder / n).write_text(n)
    return [str(folder / n) for n in names]


async def test_paths_outside_approved_folders_are_refused(ctx, tmp_path, approved):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "x.txt").write_text("x")
    for tool, args in [("list_folder", {"path": str(outside)}),
                       ("create_folder", {"path": str(outside / "new")}),
                       ("copy_files", {"sources": [str(outside / "x.txt")],
                                       "destination_folder": str(approved)}),
                       ("move_files", {"sources": _files(approved, "a.txt"),
                                       "destination_folder": str(outside)}),
                       ("rename_file", {"path": str(outside / "x.txt"), "new_name": "y.txt"}),
                       ("delete_files", {"paths": [str(outside / "x.txt")]})]:
        r = await risk(ctx, tool, **args)
        assert r.risk == Risk.DENY and "outside your approved folders" in r.deny_reason, tool


async def test_list_and_create_folder(ctx, approved):
    _files(approved, "b.txt")
    assert (await risk(ctx, "create_folder", path=str(approved / "Reports"))).risk == Risk.SAFE
    r = await run(ctx, "create_folder", path=str(approved / "Reports"))
    assert r.ok and (approved / "Reports").is_dir()
    r = await run(ctx, "list_folder", path=str(approved))
    assert "[folder] Reports" in r.message and "b.txt" in r.message
    r = await risk(ctx, "create_folder", path=str(approved / "bad|name"))
    assert r.risk == Risk.DENY


async def test_copy_and_move_small_sets_run_without_asking(ctx, approved):
    dest = approved / "Reports"
    dest.mkdir()
    srcs = _files(approved, "a.txt", "b.txt")
    assert (await risk(ctx, "move_files", sources=srcs, destination_folder=str(dest))).risk \
        == Risk.SAFE
    r = await run(ctx, "move_files", sources=srcs, destination_folder=str(dest))
    assert r.ok and r.verified and sorted(p.name for p in dest.iterdir()) == ["a.txt", "b.txt"]
    assert not (approved / "a.txt").exists()
    r = await run(ctx, "copy_files", sources=[str(dest / "a.txt")], destination_folder=str(approved))
    assert r.ok and (approved / "a.txt").read_text() == "a.txt" and (dest / "a.txt").exists()


async def test_replacing_bulk_and_folder_moves_need_approval(ctx, approved):
    dest = approved / "Out"
    dest.mkdir()
    (dest / "a.txt").write_text("old")
    r = await risk(ctx, "copy_files", sources=_files(approved, "a.txt"), destination_folder=str(dest))
    assert r.risk == Risk.CONFIRM and "replacing existing: a.txt" in r.description
    many = _files(approved, *[f"f{i}.txt" for i in range(6)])
    r = await risk(ctx, "move_files", sources=many, destination_folder=str(dest))
    assert r.risk == Risk.CONFIRM and "f5.txt" in r.description
    (approved / "Sub").mkdir()
    r = await risk(ctx, "move_files", sources=[str(approved / "Sub")], destination_folder=str(dest))
    assert r.risk == Risk.CONFIRM
    r = await risk(ctx, "copy_files", sources=[str(approved / "Sub")], destination_folder=str(dest))
    assert r.risk == Risk.DENY and "Only files" in r.deny_reason


async def test_approved_folder_itself_is_protected(ctx, approved, tmp_path):
    other = tmp_path / "Other"
    other.mkdir()
    ctx.folders = FolderGuard([str(approved), str(other)])
    r = await risk(ctx, "move_files", sources=[str(approved)], destination_folder=str(other))
    assert r.risk == Risk.DENY
    assert (await risk(ctx, "delete_files", paths=[str(approved)])).risk == Risk.DENY
    assert (await risk(ctx, "rename_file", path=str(approved), new_name="X")).risk == Risk.DENY
    r = await risk(ctx, "move_files", sources=[str(approved)], destination_folder=str(approved / "x"))
    assert r.risk == Risk.DENY


async def test_rename(ctx, approved):
    p = _files(approved, "draft.txt", "final.txt")
    assert (await risk(ctx, "rename_file", path=p[0], new_name="notes.txt")).risk == Risk.SAFE
    r = await run(ctx, "rename_file", path=p[0], new_name="notes.txt")
    assert r.ok and (approved / "notes.txt").exists() and not (approved / "draft.txt").exists()
    r = await risk(ctx, "rename_file", path=str(approved / "notes.txt"), new_name="final.txt")
    assert r.risk == Risk.DENY and "already there" in r.deny_reason
    r = await risk(ctx, "rename_file", path=str(approved / "notes.txt"), new_name="..\\evil.txt")
    assert r.risk == Risk.DENY


async def test_delete_always_asks_and_uses_the_recycle_bin(ctx, approved, tmp_path):
    name = f"old-{uuid.uuid4().hex[:8]}.txt"
    p = _files(approved, name)
    r = await risk(ctx, "delete_files", paths=p)
    assert r.risk == Risk.CONFIRM and "Recycle Bin" in r.description and name in r.description
    r = await run(ctx, "delete_files", paths=p)
    assert r.ok and not (approved / name).exists()
    if sys.platform.startswith("linux"):
        trashed = (list(TRASH_HOME.rglob(name))  # or a per-drive trash folder
                   + list(Path(approved.anchor).glob(f".Trash-*/files/{name}")))
        assert trashed, "the file should be in the trash, not gone"
    assert (await risk(ctx, "delete_files", paths=p)).risk == Risk.DENY  # already gone


async def test_new_folder_goes_in_the_folder_the_user_named(ctx, approved):
    """Seen with the real model: asked for Docs in ...\\files, it made it one level up."""
    named = approved / "my files"
    named.mkdir()
    ctx.instruction = f"In {named} create a folder called Docs and move a.txt into it."
    r = await risk(ctx, "create_folder", path=str(approved / "Docs"))
    assert r.risk == Risk.DENY and f"Did you mean {named / 'Docs'}?" in r.deny_reason
    assert (await risk(ctx, "create_folder", path=str(named / "Docs"))).risk == Risk.SAFE


async def test_garbled_path_gets_a_hint(ctx, approved):
    (approved / "sub").mkdir()
    (approved / "sub" / "a.txt").write_text("A")
    r = await risk(ctx, "move_files", sources=[str(approved) + ":sub\\a.txt"],
                   destination_folder=str(approved))
    assert r.risk == Risk.DENY and f"Did you mean {approved / 'sub' / 'a.txt'}?" in r.deny_reason
