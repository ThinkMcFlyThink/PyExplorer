"""
FileOperations - delete, rename, create, and undoing what was done. All run in
background threads as "jobs" with progress + cancel in the status bar. They work
on ANY file system. (Copying and moving is services/transfer_engine.py.)

The UI is only involved through small callbacks given to __init__:
    report_errors(title, [messages])
    publish_changed([folders])          # tell open tabs to refresh
    record(kind, items)                 # for the History tab (core/file_history.py)
They are called from worker threads; the app wraps them so the actual
dialog/refresh/history entry happens on the UI thread.

``undo(kind, items)`` reverses a History record: rename/move back, trash copies and
newly created items, or take what was deleted out of the trash. It never overwrites
anything. ``restore`` and ``erase`` are for the trash itself (vfs/trash.py shows it).
"""
from __future__ import annotations

import os
from typing import Callable, List, Optional, Tuple

from ..core.formatting import plural
from ..core.paths import safe_name
from ..core.tasks import Cancelled, Job, JobManager, TaskRunner
from . import trash
from .permissions import put_back
from .platform_ops import temp_download_dir
from .safe_replace import unique_name

TRASH_FOLDER = "trash:///"                   # (vfs/trash.py; "something changed there")


class FileOperations:
    def __init__(self, vfs, runner: TaskRunner, jobs: JobManager,
                 report_errors: Callable[[str, List[str]], None],
                 publish_changed: Callable[[List[str]], None],
                 record: Optional[Callable[[str, List[dict]], None]] = None,
                 copy_to: Optional[Callable] = None) -> None:
        """``copy_to``: TransferEngine.copy_to, for what undoing a move and opening a server's file
        have to copy."""
        self._vfs = vfs
        self._runner = runner
        self._jobs = jobs
        self._report_errors = report_errors
        self._publish_changed = publish_changed
        self._record = record or (lambda kind, items: None)
        self._copy_to = copy_to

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
        job = self._jobs.start(f"{what} {plural(len(paths), 'item')}")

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
                        to_trash, place = fs.can_trash and not permanent, ""
                        if to_trash:
                            place = trash.put(path)
                        elif path in plans:
                            done = self._delete_planned(fs, plans[path], job, done, total)
                        else:
                            fs.remove_tree(path, job.token)
                        count += 1
                        gone.append({"src": path, "dst": None, "dir": is_dir, "trash": to_trash,
                                     **({"bin": place} if place else {})})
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
    def undo(self, kind: str, items: List[dict], on_done: Optional[Callable[[dict], None]] = None,
             when: float = 0.0) -> Job:
        """Reverse the ``items`` of one History record (see core/file_history.py), made at ``when``.
        ``on_done({index: None (undone) or "error message"})``. Never overwrites:
        if something is already back at the old place, that item fails instead."""
        job = self._jobs.start(f"Undoing: {kind} of {plural(len(items), 'item')}")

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
                elif kind == "access":
                    for n in reversed(range(len(items))):      # (the way back: what was closed last is opened first)
                        job.token.check()
                        fs, it = self._vfs.resolve(items[n]["src"]), items[n]
                        results[n] = self._guarded(lambda fs=fs, it=it: put_back(fs, it["src"], *it["access"]))
                elif kind == "trash":
                    changed.add(TRASH_FOLDER)
                    there = trash.items()
                    places = {i.id: i for i in there}
                    for n, it in enumerate(items):
                        job.token.check()
                        self._jobs.update(job, n / max(1, len(items)), os.path.basename(it["src"]))
                        item = places.get(it.get("bin") or "") or trash.find(it["src"], when, there)
                        results[n] = self._guarded(lambda it=it, item=item: self._restore_one(it["src"], item, job))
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
        self._copy_to(here, original, job, move=True)

    def _restore_one(self, path: str, item: Optional[trash.TrashItem], job: Job) -> None:
        if item is None:
            raise OSError(f"'{os.path.basename(path)}' is no longer in the trash")
        self._put_back(item, path, job)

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
            trash.put(path)
        else:
            fs.remove_tree(path, job.token)

    # ==================================================================
    # The trash
    # ==================================================================
    def _put_back(self, item: trash.TrashItem, to: str, job: Job) -> str:
        return trash.restore(item, to, lambda here, there: self._copy_to(here, there, job, move=True))

    def restore(self, items: List[trash.TrashItem], to: str = "",
                ask: Optional[Callable[[trash.TrashItem, str], Tuple[str, bool]]] = None,
                on_done: Optional[Callable[[List[Tuple[trash.TrashItem, str]]], None]] = None) -> Job:
        """Take ``items`` out of the trash: each to where it was, or all into the folder ``to``. Where there is
        something of that name again, ``ask(item, path)`` -> ("rename" | "overwrite" | "skip" | "cancel", for all?);
        what is replaced goes to the trash itself. ``on_done([(item, where it is now)])``."""
        job = self._jobs.start(f"Restoring {plural(len(items), 'item')}")

        def work() -> list:
            errors: List[str] = []
            back: List[Tuple[trash.TrashItem, str]] = []
            choice = ""
            local = self._vfs.local
            try:
                for n, item in enumerate(items):
                    job.token.check()
                    self._jobs.update(job, n / max(1, len(items)), item.name)
                    dest = os.path.join(to, item.name) if to else item.origin
                    try:
                        if dest and os.path.lexists(dest):
                            answer, for_all = (choice, True) if choice or ask is None else ask(item, dest)
                            answer = answer or "rename"
                            choice = answer if for_all else ""
                            if answer == "cancel":
                                raise Cancelled()
                            if answer == "skip":
                                continue
                            if answer == "overwrite":
                                trash.put(dest)
                            else:
                                folder, name = os.path.split(dest)
                                dest = os.path.join(folder, unique_name(local, folder, name, item.is_dir))
                        back.append((item, self._put_back(item, dest, job)))
                    except Cancelled:
                        raise
                    except Exception as exc:  # noqa: BLE001  (copying to another drive raises various types)
                        errors.append(f"{item.name}: {exc.strerror if isinstance(exc, OSError) and exc.strerror else exc}")
            except Cancelled:
                pass
            finally:
                self._jobs.finish(job, errors[0] if errors else None)
                self._publish_changed(sorted({os.path.dirname(path) for _item, path in back}) + [TRASH_FOLDER])
                if errors:
                    self._report_errors("Some items could not be restored", errors)
            return back

        self._runner.submit(work, pool="ops", on_done=on_done, on_error=lambda exc: None)
        return job

    def erase(self, items: List[trash.TrashItem], on_done: Optional[Callable[[int], None]] = None) -> Job:
        """Delete ``items``, which are in the trash, for good. ``on_done(how many)``."""
        job = self._jobs.start(f"Deleting {plural(len(items), 'item')} from the trash")

        def work() -> int:
            errors: List[str] = []
            count = 0
            try:
                for n, item in enumerate(items):
                    job.token.check()
                    self._jobs.update(job, n / max(1, len(items)), item.name)
                    try:
                        trash.erase(item)
                        count += 1
                    except OSError as exc:
                        errors.append(f"{item.name}: {exc.strerror or exc}")
            except Cancelled:
                pass
            finally:
                self._jobs.finish(job, errors[0] if errors else None)
                self._publish_changed([TRASH_FOLDER])
                if errors:
                    self._report_errors("Some items could not be deleted", errors)
            return count

        self._runner.submit(work, pool="ops", on_done=on_done, on_error=lambda exc: None)
        return job

    def download_to_temp(self, uri: str, on_done: Callable[[str], None]) -> Job:
        """Fetch a remote file to a temp folder (so it can be opened in an app)."""
        fs = self._vfs.resolve(uri)
        job = self._jobs.start(f"Downloading {fs.basename(uri)}")

        def work() -> str:
            try:
                target = os.path.join(temp_download_dir(), safe_name(fs.basename(uri)))
                # (one downloaded before, for another program, is replaced by how it is now)
                return self._copy_to(uri, target, job, replace=True, verify=False)
            finally:
                self._jobs.finish(job)

        self._runner.submit(work, pool="ops", on_done=on_done,
                            on_error=lambda exc: self._report_errors("Download failed", [str(exc)]))
        return job
