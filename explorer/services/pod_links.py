"""
pod_links - the links that fill a Pod (see core/pods.py). No Qt.

    make_link(target, link)        a link at ``link`` to ``target``: how depends on the system
    add_to_pod(pod, sources)       a link in the Pod for each source (free names: "x (2)")
    remove_pod(pod)                the links and the marker go; the originals stay

Linux / macOS: symbolic links, for files and folders alike.
Windows: symbolic links need Developer Mode (or administrator rights), so:
    folders -> a directory junction (works without either, on local drives)
    files   -> a symbolic link if allowed, else a hard link (same drive only)
A hard link is the file itself under a second name: deleting the Pod still
leaves the original, but deleting the original leaves the Pod's copy. Folders on
network shares need symbolic links.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import List

from ..core.platform_info import IS_WINDOWS
from ..core.pods import MARKER, write_marker


@dataclass
class PodResult:
    made: List[str] = field(default_factory=list)       # the new links
    errors: List[str] = field(default_factory=list)
    kept: List[str] = field(default_factory=list)       # remove_pod: items that are not links (left alone)


def _free(folder: str, name: str) -> str:
    """``name``, or "name (2).ext"... if the Pod already holds that name."""
    stem, ext = os.path.splitext(name)
    candidate, n = name, 2
    while os.path.lexists(os.path.join(folder, candidate)):
        candidate = f"{stem} ({n}){ext}"
        n += 1
    return candidate


def _junction(target: str, link: str) -> None:
    """A directory junction, through Windows' own call. (Never "cmd /c mklink": cmd reads
    & | ^ < > in a folder's name as commands, and Windows names may hold them.)"""
    try:
        import _winapi
        create = _winapi.CreateJunction
    except (ImportError, AttributeError):
        raise OSError("This Python can't make directory junctions") from None
    create(target, link)


def make_link(target: str, link: str) -> None:
    """Make ``link`` point at ``target`` (an existing file or folder). Raises OSError."""
    target = os.path.abspath(target)
    is_dir = os.path.isdir(target)
    if not IS_WINDOWS:
        os.symlink(target, link, target_is_directory=is_dir)
        return
    if is_dir:
        try:
            _junction(target, link)                          # no special rights needed
            return
        except OSError:
            os.symlink(target, link, target_is_directory=True)   # (network folders: needs Developer Mode)
            return
    try:
        os.symlink(target, link)
    except OSError:
        try:
            os.link(target, link)                            # same drive: a hard link
        except OSError as exc:
            raise OSError(f"Windows allows links to files on another drive only in Developer Mode "
                          f"(Settings → System → For developers): {exc.strerror or exc}") from exc


def add_to_pod(pod: str, sources: List[str]) -> PodResult:
    result = PodResult()
    for src in sources:
        if "://" in src:
            result.errors.append(f"{src}: only files on this computer can go into a Pod")
            continue
        src = os.path.abspath(src)
        if not os.path.lexists(src):
            result.errors.append(f"{src}: not found")
            continue
        if os.path.normcase(os.path.dirname(src)) == os.path.normcase(os.path.abspath(pod)):
            continue                                          # already in this Pod
        name = _free(pod, os.path.basename(src.rstrip("/\\")) or src)
        link = os.path.join(pod, name)
        try:
            make_link(os.path.realpath(src), link)
            result.made.append(link)
        except OSError as exc:
            result.errors.append(f"{os.path.basename(src)}: {getattr(exc, 'strerror', None) or exc}")
    return result


def remove_pod(pod: str) -> PodResult:
    """Delete a Pod: its links and its marker. The originals are never touched. Anything in it
    that is NOT a link (a file saved straight into the Pod) is left there, with the folder."""
    from ..vfs.local import is_link_path
    result = PodResult()
    for name in os.listdir(pod):
        path = os.path.join(pod, name)
        if name == MARKER:
            continue
        if is_link_path(path) or (IS_WINDOWS and _is_hard_link(path)):
            try:
                if IS_WINDOWS and os.path.isdir(path):
                    os.rmdir(path)                            # the junction / folder link only
                else:
                    os.remove(path)                           # the link only
            except OSError as exc:
                result.errors.append(f"{name}: {exc.strerror or exc}")
        else:
            result.kept.append(path)
    if not result.kept and not result.errors:
        try:
            os.remove(os.path.join(pod, MARKER))
        except OSError:
            pass
        os.rmdir(pod)
    return result


def _is_hard_link(path: str) -> bool:
    try:
        return os.path.isfile(path) and os.stat(path).st_nlink > 1
    except OSError:
        return False


def create_pod(folder: str, name: str) -> str:
    path = os.path.join(folder, name)
    os.mkdir(path)
    write_marker(path)
    return path
