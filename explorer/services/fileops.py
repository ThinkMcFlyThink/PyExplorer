"""
FileOperations - copy, move, delete, rename, create. All run in background
threads as "jobs" with progress + cancel in the status bar.

They work between ANY two file systems: local -> local uses fast OS calls;
anything involving a server streams the data in 1 MB chunks. So copying
from an SFTP server to a USB stick is the same code path as a local copy.

The UI is only involved through small callbacks given to __init__:
    ask_conflict(src_entry, dst_entry) -> (choice, apply_to_all)
    report_errors(title, [messages])
    publish_changed([folders])          # tell open tabs to refresh
    record(kind, items)                 # for the History tab (core/file_history.py)
They are called from worker threads; the app wraps them so the actual
dialog/refresh/history entry happens on the UI thread.

``undo(kind, items)`` reverses a History record: rename/move back, or trash
copies and newly created items. It never overwrites anything.
"""
from __future__ import annotations

import os
import shutil
from typing import Callable, List, Optional, Tuple

from ..core.fileinfo import FileEntry
from ..core.formatting import human_size
from ..core.paths import is_inside, name_problem, safe_name
from ..core.platform_info import IS_WINDOWS
from ..core.tasks import CANCELLED, Cancelled, Job, JobManager, TaskRunner
from .platform_ops import move_to_trash, temp_download_dir
from .safe_replace import (FILE, SafeTarget, copy_link, in_the_way, is_real_folder, move_into_place, same_folder,
                           unique_name, what_is_there)

CHUNK = 1024 * 1024
FAST_LOCAL_COPY_LIMIT = 64 * 1024 * 1024     # below this, use shutil.copy2 (kernel-accelerated)


def _bad_name(name: str, dst_fs) -> Optional[str]:
    """Why an item called ``name`` (from a listing: a server's, an archive's) can't be made in
    ``dst_fs``, or None. A name like "../../.bashrc" or, on Windows, "a\\..\\b" must never
    lead a copy out of the folder it goes into."""
    return name_problem(name, windows=IS_WINDOWS and dst_fs.is_local)


class Conflict:
    OVERWRITE = "overwrite"
    SKIP = "skip"
    RENAME = "rename"        # keep both
    CANCEL = "cancel"


def resolve_conflict(dst_fs, dest_dir: str, entry: FileEntry, target: str, policy: dict,
                     ask: Callable) -> Tuple[Optional[str], bool]:
    """Where to put ``entry`` when ``target`` may already exist -> (path, replace).
    path: ``target`` (free, a folder to merge into, or a file to replace), a free name next to it
    (keep both), or None (skip). replace: the user said that the file there may go - without it,
    nothing that turns up under that name later is replaced (services/safe_replace.py).
    ``ask(entry, existing) -> (choice, apply_all)`` is asked unless ``policy["choice"]``
    already holds an answer for all. May raise Cancelled."""
    try:
        existing = dst_fs.stat(target)
    except OSError:
        return target, False                          # no conflict
    if existing.is_dir and entry.is_dir and not entry.is_link:
        return target, False                          # folders merge; files inside may conflict
    choice = policy["choice"]
    if choice is None:
        choice, apply_all = ask(entry, existing)
        if apply_all:
            policy["choice"] = choice
    if choice == Conflict.CANCEL:
        raise Cancelled()
    if choice == Conflict.SKIP:
        return None, False
    if choice == Conflict.RENAME:
        return dst_fs.join(dest_dir, unique_name(dst_fs, dest_dir, entry.name, entry.is_dir)), False
    return target, True                               # overwrite


class FileOperations:
    def __init__(self, vfs, runner: TaskRunner, jobs: JobManager,
                 ask_conflict: Callable[[FileEntry, FileEntry], Tuple[str, bool]],
                 report_errors: Callable[[str, List[str]], None],
                 publish_changed: Callable[[List[str]], None],
                 record: Optional[Callable[[str, List[dict]], None]] = None) -> None:
        self._vfs = vfs
        self._runner = runner
        self._jobs = jobs
        self._ask_conflict = ask_conflict
        self._report_errors = report_errors
        self._publish_changed = publish_changed
        self._record = record or (lambda kind, items: None)

    # ==================================================================
    # Copy / move
    # ==================================================================
    def transfer(self, sources: List[str], dest_dir: str, move: bool,
                 on_done: Optional[Callable[[List[str]], None]] = None) -> Job:
        """Copy (or move) ``sources`` into ``dest_dir``. ``on_done(new_paths)``."""
        verb = "Moving" if move else "Copying"
        job = self._jobs.start(f"{verb} {len(sources)} item{'s' if len(sources) != 1 else ''}")
        self._runner.submit(self._transfer_work, job, list(sources), dest_dir, move, pool="ops",
                            on_done=on_done, on_error=lambda exc: None)
        return job

    def _transfer_work(self, job: Job, sources: List[str], dest_dir: str, move: bool) -> List[str]:
        errors: List[str] = []
        created: List[str] = []
        changed = {dest_dir}
        policy = {"choice": None}          # remembered answer when "apply to all" is ticked
        dst_fs = self._vfs.resolve(dest_dir)
        tops: List[dict] = []               # one per source: what the History tab records
        steps_left: List[int] = []          # plan steps of each top still to finish
        # A move between drives copies file by file: each original goes once ITS copy is made,
        # and the source folders go at the end if that left them empty. Whatever was skipped or
        # failed stays where it was - a move never deletes something it didn't move.
        emptied: List[Tuple[object, str]] = []    # (fs, source folder), parents first
        try:
            # ---- phase 1: plan ------------------------------------------
            self._jobs.update(job, None, "Preparing…")
            plan = []                       # (kind, src_fs, src_entry, dst_path, replace what is there?, top)
            total = 0
            for src in sources:
                job.token.check()
                src_fs = self._vfs.resolve(src)
                try:
                    entry = src_fs.stat(src)
                except OSError as exc:
                    errors.append(f"{src}: {exc}")
                    continue
                if entry.is_dir and is_inside(dest_dir, src):
                    errors.append(f"Cannot put '{entry.name}' inside itself")
                    continue
                parent = src_fs.parent(src)
                if parent:
                    changed.add(parent)
                here_already = same_folder(src_fs, parent, dst_fs, dest_dir)
                if here_already and move:
                    continue                                    # moving onto itself: nothing to do
                name = entry.name
                problem = _bad_name(name, dst_fs)
                if problem:
                    errors.append(f"{name}: can't be made here ({problem})")
                    continue
                target, replace = dst_fs.join(dest_dir, name), False
                if here_already:                                # copy into same folder = duplicate
                    target = dst_fs.join(dest_dir, unique_name(dst_fs, dest_dir, name, entry.is_dir))
                else:
                    target, replace = resolve_conflict(dst_fs, dest_dir, entry, target, policy, self._ask_conflict)
                    if target is None:
                        continue
                top = len(tops)
                existed = dst_fs.exists(target)
                tops.append({"src": src, "dst": target, "dir": entry.is_dir})
                if existed and entry.is_dir and not entry.is_link:
                    # its contents were mixed with a folder that was already there: taking the
                    # whole folder back (or trashing it) would take the old contents too
                    tops[top]["blocked"] = "Merged into a folder that already existed"
                elif existed and not move:
                    tops[top]["blocked"] = "Replaced an existing file, which can't be brought back"
                elif existed:
                    tops[top]["note"] = "Replaced an existing file (that one can't be brought back)"
                start = len(plan)
                by_rename = move and src_fs is dst_fs and src_fs.same_volume(src, dest_dir)
                for kind, s_entry, d_path, may in self._expand(src_fs, entry, target, dst_fs, job, policy, by_rename,
                                                               replace):
                    if kind == "skip":                          # (d_path: why, if it isn't the user's choice)
                        if d_path:
                            errors.append(f"{s_entry.name}: not {'moved' if move else 'copied'} ({d_path})")
                        continue
                    plan.append((kind, src_fs, s_entry, d_path, may, top))
                    if kind == "file":
                        total += s_entry.size
                    elif kind == "mkdir" and move:
                        emptied.append((src_fs, s_entry.path))
                steps_left.append(len(plan) - start)
                if not (by_rename and len(plan) - start == 1 and plan[start][0] == "rename"):
                    created.append(target)                       # (a plain move: once it is done)

            # ---- phase 2: do it ------------------------------------------
            done_bytes = 0
            for kind, src_fs, entry, dst, may, top in plan:
                job.token.check()
                try:
                    if kind == "rename":
                        named = move_into_place(dst_fs, entry.path, dst, may)
                        if dst == tops[top]["dst"]:
                            tops[top]["dst"] = named                 # ("photo (2).jpg" if the name was taken since)
                            created.append(named)
                    elif kind == "mkdir":
                        there = what_is_there(dst_fs, dst)
                        if there == FILE:
                            raise in_the_way(dst_fs, dst, FILE)
                        if there is None:
                            dst_fs.mkdir(dst)
                    elif kind == "file":
                        self._jobs.update(job, done_bytes / total if total else None,
                                          f"{entry.name}  ({human_size(done_bytes)} of {human_size(total)})")
                        done_bytes, named = self._copy_file(src_fs, entry, dst_fs, dst, job, done_bytes, total, may)
                        if dst == tops[top]["dst"] and named != dst:
                            tops[top]["dst"] = named
                            created[created.index(dst)] = named
                        if move:                                 # its copy is made: now the original goes
                            if entry.is_link and src_fs.is_local:
                                src_fs.remove_tree(entry.path)   # (the link only - a folder link too)
                            else:
                                src_fs.remove_file(entry.path)
                    steps_left[top] -= 1
                except Cancelled:
                    raise
                except OSError as exc:
                    errors.append(f"{entry.name}: {exc}")
            for fs, folder in reversed(emptied):                # deepest first
                try:
                    fs.remove_dir(folder)
                except OSError:
                    pass                                         # it still holds what wasn't moved
        except Cancelled:
            errors.append(CANCELLED)
        finally:
            finished = [t for t, left in zip(tops, steps_left) if left == 0]
            if finished:
                self._record("move" if move else "copy", finished)
            self._jobs.finish(job, errors[0] if errors else None)
            self._publish_changed(sorted(changed))
            real_errors = [e for e in errors if e != CANCELLED]
            if real_errors:
                self._report_errors("Some items could not be " + ("moved" if move else "copied"), real_errors)
        return created

    def _expand(self, src_fs, entry: FileEntry, target: str, dst_fs, job: Job, policy: dict,
                by_rename: bool = False, replace: bool = False):
        """Turn one source into a flat list of (kind, entry, dst, replace) steps (recursive).
        ``by_rename``: a move within one drive. ONE rename - unless it is a folder and one of that
        name is there: then what is in it moves, item by item, into that folder (which keeps
        everything it had)."""
        if by_rename and is_real_folder(src_fs, entry) and dst_fs.is_dir(target):
            by_rename = src_fs.same_volume(entry.path, target)   # (else: a drive mounted there, or a link to one)
        elif by_rename:
            yield ("rename", entry, target, replace)
            return
        elif not entry.is_dir or entry.is_link:
            yield ("file", entry, target, replace)
            return
        yield ("mkdir", entry, target, False)
        merging = dst_fs.exists(target)
        for child in src_fs.list_dir(entry.path):
            job.token.check()
            problem = _bad_name(child.name, dst_fs)
            if problem:
                yield ("skip", child, problem, False)         # (the caller reports it)
                continue
            child_target, child_replace = dst_fs.join(target, child.name), False
            if merging:                                         # (two folders of one name: no question)
                child_target, child_replace = resolve_conflict(dst_fs, target, child, child_target, policy,
                                                               self._ask_conflict)
                if child_target is None:
                    yield ("skip", child, None, False)            # the user chose to skip it
                    continue
            yield from self._expand(src_fs, child, child_target, dst_fs, job, policy, by_rename, child_replace)

    def _copy_file(self, src_fs, entry: FileEntry, dst_fs, dst: str, job: Job, done: int, total: int,
                   replace: bool = False) -> Tuple[int, str]:
        """-> (bytes done so far, the name the copy got)"""
        if entry.is_link and src_fs.is_local and dst_fs.is_local:
            points_to_folder = os.path.isdir(entry.path)
            try:                                         # a link stays a link (as in the transfer window)
                return done, copy_link(dst_fs, entry.path, dst, replace)
            except OSError:
                if points_to_folder or not IS_WINDOWS:
                    raise
                # Windows makes links only in Developer Mode: copy the file it points at instead
        target = SafeTarget(dst_fs, dst, entry.path if src_fs.is_local else "", replace)    # (beside a file being replaced)
        try:
            if src_fs.is_local and dst_fs.is_local and entry.size < FAST_LOCAL_COPY_LIMIT:
                target.open().close()                    # (made here: copy2 would write over anything)
                shutil.copy2(entry.path, target.write_to)
                target.commit()
                return done + entry.size, target.path
            with src_fs.open_read(entry.path) as reader, target.open() as writer:
                while True:
                    job.token.check()
                    chunk = reader.read(CHUNK)
                    if not chunk:
                        break
                    writer.write(chunk)
                    done += len(chunk)
                    self._jobs.update(job, done / total if total else None,
                                      f"{entry.name}  ({human_size(done)} of {human_size(total)})")
            if entry.mtime:
                dst_fs.set_mtime(target.write_to, entry.mtime)
            if src_fs.is_local and dst_fs.is_local:
                try:
                    shutil.copymode(entry.path, target.write_to)
                except OSError:
                    pass
            target.commit()
        except BaseException:
            target.discard()                  # don't leave half-copied files around
            raise
        return done, target.path

    # ==================================================================
    # Delete
    # ==================================================================
    def delete(self, paths: List[str], permanent: bool, on_done: Optional[Callable] = None) -> Job:
        """Trash (where there is a trash) or delete ``paths``.

        On a server (SFTP, SMB, FTP) every file and folder is a separate request, so a
        folder of thousands of files takes a while: those are counted first and then
        deleted one by one, with "1,234 of 5,000" progress. Local folders go in one
        fast call each (shutil.rmtree)."""
        what = "Deleting" if permanent else "Moving to trash"
        job = self._jobs.start(f"{what} {len(paths)} item{'s' if len(paths) != 1 else ''}")

        def work() -> int:
            errors: List[str] = []
            changed = set()
            count = 0
            gone: List[dict] = []
            try:
                plans = self._plan_remote_deletes(paths, permanent, job)
                total = sum(len(p) for p in plans.values())
                done = 0
                for i, path in enumerate(paths):
                    job.token.check()
                    fs = self._vfs.resolve(path)
                    if path not in plans:
                        self._jobs.update(job, i / max(1, len(paths)) if not total else None, fs.basename(path))
                    parent = fs.parent(path)
                    if parent:
                        changed.add(parent)
                    try:
                        is_dir = fs.is_dir(path) if path not in plans else plans[path][-1][1]
                        to_trash = fs.can_trash and not permanent
                        if to_trash:
                            move_to_trash(path)
                        elif path in plans:
                            done = self._delete_planned(fs, plans[path], job, done, total)
                        else:
                            fs.remove_tree(path, job.token)
                        count += 1
                        gone.append({"src": path, "dst": None, "dir": is_dir, "trash": to_trash})
                    except Cancelled:
                        raise
                    except Exception as exc:  # noqa: BLE001  (trash helpers raise various types)
                        errors.append(f"{fs.basename(path)}: {exc}")
            except Cancelled:
                pass
            finally:
                for kind, trashed in (("trash", True), ("delete", False)):
                    items = [{k: v for k, v in g.items() if k != "trash"} for g in gone if g["trash"] == trashed]
                    if items:
                        self._record(kind, items)
                self._jobs.finish(job, errors[0] if errors else None)
                self._publish_changed(sorted(changed))
                if errors:
                    self._report_errors("Some items could not be deleted", errors)
            return count

        self._runner.submit(work, pool="ops", on_done=on_done, on_error=lambda exc: None)
        return job

    def _plan_remote_deletes(self, paths: List[str], permanent: bool, job: Job) -> dict:
        """{path: [(item, is_dir), ...]} for every path to delete item by item (on a server),
        each list in an order that can be deleted: a folder's contents before the folder.
        Reports "Counting… n items" while it lists. Unreadable paths are left out (the
        delete then reports their error)."""
        plans: dict = {}
        counted = 0
        for path in paths:
            fs = self._vfs.resolve(path)
            if fs.is_local or (fs.can_trash and not permanent):
                continue
            items: List[Tuple[str, bool]] = []
            try:
                stack = [(fs.stat(path), False)]
                while stack:                               # (a loop, not recursion: any depth works)
                    job.token.check()
                    entry, listed = stack.pop()
                    folder = entry.is_dir and not entry.is_link
                    if folder and not listed:
                        stack.append((entry, True))        # the folder itself, after its contents
                        stack.extend((child, False) for child in fs.list_dir(entry.path))
                        continue
                    items.append((entry.path, folder))
                    counted += 1
                    if counted % 25 == 0:
                        self._jobs.update(job, None, f"Counting… {counted:,} items")
            except OSError:
                continue                                   # deleted the usual way, which reports the error
            plans[path] = items
        return plans

    def _delete_planned(self, fs, items: List[Tuple[str, bool]], job: Job, done: int, total: int) -> int:
        """Delete ``items`` (from _plan_remote_deletes) one by one with progress. Returns the
        new ``done`` count. If something can't be deleted, its folders are left (they aren't
        empty) and the first error is raised once everything else is gone."""
        first_error: Optional[Exception] = None
        kept: set = set()                                  # folders holding something that stayed
        for path, is_dir in items:
            job.token.check()
            done += 1
            self._jobs.update(job, done / total if total else None,
                              f"{fs.basename(path)}  ({done:,} of {total:,})")
            if is_dir and path in kept:
                continue
            try:
                if is_dir:
                    fs.remove_dir(path)
                else:
                    fs.remove_file(path)
            except OSError as exc:
                first_error = first_error or exc
                parent = fs.parent(path)
                while parent and parent not in kept:      # every folder above it stays too
                    kept.add(parent)
                    parent = fs.parent(parent)
        if first_error is not None:
            raise first_error
        return done

    # ==================================================================
    # Small, quick operations
    # ==================================================================
    def _quick(self, fn: Callable[[], str], folder: str, on_done, on_error) -> None:
        def work() -> str:
            result = fn()
            self._publish_changed([folder])
            return result
        self._runner.submit(work, pool="ops", on_done=on_done, on_error=on_error)

    def rename(self, path: str, new_name: str, on_done=None, on_error=None) -> None:
        fs = self._vfs.resolve(path)
        parent = fs.parent(path) or path

        def work() -> str:
            if "/" in new_name or (fs.is_local and os.sep in new_name):
                raise OSError("Names cannot contain path separators")
            target = fs.join(parent, new_name)
            if fs.exists(target) and not self._same_item(fs, parent, path, target):
                raise FileExistsError(f"'{new_name}' already exists")
            fs.rename(path, target)
            self._record("rename", [{"src": path, "dst": target, "dir": fs.is_dir(target)}])
            return target
        self._quick(work, parent, on_done, on_error)

    @staticmethod
    def _same_item(fs, parent: str, path: str, target: str) -> bool:
        """photo.jpg -> Photo.jpg where capitals don't matter: ``target`` "exists", but is ``path``
        itself. Where they do matter (Linux), the two can be different files side by side."""
        if fs.normalize(target).lower() != fs.normalize(path).lower():
            return False
        if fs.basename(target) == fs.basename(path):
            return True
        names = {e.name for e in fs.list_dir(parent)}
        return not (fs.basename(path) in names and fs.basename(target) in names)

    def make_folder(self, folder: str, name: str, on_done=None, on_error=None) -> None:
        fs = self._vfs.resolve(folder)

        def work() -> str:
            target = fs.join(folder, unique_name(fs, folder, name, True))
            fs.mkdir(target)
            self._record("create", [{"src": None, "dst": target, "dir": True}])
            return target
        self._quick(work, folder, on_done, on_error)

    def make_file(self, folder: str, name: str, on_done=None, on_error=None) -> None:
        fs = self._vfs.resolve(folder)

        def work() -> str:
            target = fs.join(folder, unique_name(fs, folder, name, False))
            with fs.open_write(target):
                pass
            self._record("create", [{"src": None, "dst": target, "dir": False}])
            return target
        self._quick(work, folder, on_done, on_error)

    # ==================================================================
    # Undo (the History tab)
    # ==================================================================
    def undo(self, kind: str, items: List[dict], on_done: Optional[Callable[[dict], None]] = None) -> Job:
        """Reverse the ``items`` of one History record (see core/file_history.py).
        ``on_done({index: None (undone) or "error message"})``. Never overwrites:
        if something is already back at the old place, that item fails instead."""
        job = self._jobs.start(f"Undoing: {kind} of {len(items)} item{'s' if len(items) != 1 else ''}")

        def work() -> dict:
            results: dict = {}
            changed = set()
            for it in items:
                for p in (it.get("src"), it.get("dst")):
                    if p:
                        parent = self._vfs.resolve(p).parent(p)
                        if parent:
                            changed.add(parent)
            try:
                if kind == "rename":
                    self._undo_renames(items, results, job)
                elif kind == "move":
                    for n, it in enumerate(items):
                        job.token.check()
                        self._jobs.update(job, n / max(1, len(items)), self._vfs.resolve(it["dst"]).basename(it["dst"]))
                        results[n] = self._guarded(lambda it=it: self._move_back(it["dst"], it["src"], job))
                elif kind in ("copy", "create"):
                    for n, it in enumerate(items):
                        job.token.check()
                        results[n] = self._guarded(lambda it=it: self._remove_made(it["dst"], kind, job))
                else:
                    for n in range(len(items)):
                        results[n] = "This can't be undone"
            except Cancelled:
                for n in range(len(items)):
                    results.setdefault(n, "Cancelled")
            except Exception as exc:  # noqa: BLE001  (e.g. a server that went away: report, don't stall)
                for n in range(len(items)):
                    results.setdefault(n, str(exc) or exc.__class__.__name__)
            finally:
                failed = [m for m in results.values() if m]
                self._jobs.finish(job, failed[0] if failed else None)
                self._publish_changed(sorted(changed))
            return results

        self._runner.submit(work, pool="ops", on_done=on_done,
                            on_error=lambda exc: self._report_errors("Undo failed", [str(exc)]))
        return job

    @staticmethod
    def _guarded(fn: Callable[[], None]) -> Optional[str]:
        try:
            fn()
            return None
        except Cancelled:
            raise
        except Exception as exc:  # noqa: BLE001  (trash helpers / servers raise various types)
            return str(exc) or exc.__class__.__name__

    def _undo_renames(self, items: List[dict], results: dict, job: Job) -> None:
        from .bulk_rename import rename_all            # (handles swaps a<->b and chains safely)
        back = []
        for n, it in enumerate(items):
            fs = self._vfs.resolve(it["dst"])
            if not fs.exists(it["dst"]):
                results[n] = f"'{fs.basename(it['dst'])}' is no longer there"
            else:
                back.append((n, it["dst"], it["src"]))
        # rename_all refuses to overwrite ("already exists") unless the name is freed by the batch
        outcome = rename_all(self._vfs, [(dst, src) for _, dst, src in back], job.token)
        errors = dict(outcome.errors)
        for n, dst, _ in back:
            results[n] = errors.get(dst)

    def _move_back(self, here: str, original: str, job: Job) -> None:
        """Move ``here`` to exactly ``original`` (same name), across file systems if needed."""
        src_fs, dst_fs = self._vfs.resolve(here), self._vfs.resolve(original)
        if not src_fs.exists(here):
            raise OSError(f"'{src_fs.basename(here)}' is no longer at {src_fs.parent(here) or here}")
        if dst_fs.exists(original):
            raise FileExistsError(f"Something called '{dst_fs.basename(original)}' is already back in "
                                  f"{dst_fs.parent(original) or original}")
        folder = dst_fs.parent(original)
        if folder and not dst_fs.exists(folder):
            raise OSError(f"The folder {folder} no longer exists")
        if src_fs is dst_fs and folder and src_fs.same_volume(here, folder):
            src_fs.rename(here, original)
            return
        entry = src_fs.stat(here)
        steps = list(self._expand(src_fs, entry, original, dst_fs, job, {"choice": Conflict.CANCEL}))
        total = sum(e.size for kind, e, _, _ in steps if kind == "file")
        done = 0
        for kind, e, dst, _ in steps:
            job.token.check()
            if kind == "skip":
                raise OSError(f"{e.name}: {dst or 'skipped'}")
            if kind == "mkdir":
                dst_fs.mkdir(dst)
            else:
                done, _ = self._copy_file(src_fs, e, dst_fs, dst, job, done, total)
        src_fs.remove_tree(here, job.token)

    def _remove_made(self, path: str, kind: str, job: Job) -> None:
        """Undo a copy / "new folder": the item goes to the trash where there is one."""
        fs = self._vfs.resolve(path)
        if not fs.exists(path):
            return                                     # already gone: nothing to undo
        if kind == "create" and fs.is_dir(path) and next(iter(fs.list_dir(path)), None) is not None:
            raise OSError(f"'{fs.basename(path)}' isn't empty any more")
        if kind == "create" and not fs.is_dir(path) and fs.stat(path).size > 0:
            raise OSError(f"'{fs.basename(path)}' isn't empty any more")
        if fs.can_trash:
            move_to_trash(path)
        else:
            fs.remove_tree(path, job.token)

    def download_to_temp(self, uri: str, on_done: Callable[[str], None]) -> Job:
        """Fetch a remote file to a temp folder (so it can be opened in an app)."""
        fs = self._vfs.resolve(uri)
        local_fs = self._vfs.local
        job = self._jobs.start(f"Downloading {fs.basename(uri)}")

        def work() -> str:
            try:
                entry = fs.stat(uri)
                target = os.path.join(temp_download_dir(), safe_name(entry.name))
                # (one downloaded before, for another program, is replaced by how it is now)
                return self._copy_file(fs, entry, local_fs, target, job, 0, entry.size, replace=True)[1]
            finally:
                self._jobs.finish(job)

        self._runner.submit(work, pool="ops", on_done=on_done,
                            on_error=lambda exc: self._report_errors("Download failed", [str(exc)]))
        return job
