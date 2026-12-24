"""
pod_links - the links that fill a Pod (see core/pods.py). No Qt.

    make_link(target, link)        a link at ``link`` to ``target``: how depends on the system
    add_to_pod(pod, sources)       a link in the Pod for each source (free names: "x (2)")
    remove_pod(pod)                the links and the marker go; the originals stay
    relink(link, target)           the link leads somewhere else from now on

Linux / macOS: symbolic links, for files and folders alike.
Windows: symbolic links need Developer Mode (or administrator rights), so:
    folders -> a directory junction (works without either, on local drives)
    files   -> a symbolic link if allowed, else a hard link (same drive only)
A hard link is the file itself under a second name: deleting the Pod still
leaves the original, but deleting the original leaves the Pod's copy. Folders on
network shares need symbolic links.
"""
from __future__ import annotations

import itertools
import os
from dataclasses import dataclass, field
from typing import List

from ..core.formatting import reason
from ..core.paths import name_of, numbered
from ..core.platform_info import IS_WINDOWS
from ..core.pods import MARKER, write_marker


@dataclass
class PodResult:
    made: List[str] = field(default_factory=list)       # the new links
    errors: List[str] = field(default_factory=list)
    kept: List[str] = field(default_factory=list)       # remove_pod: items that are not links (left alone)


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
                          f"(Settings → System → For developers): {reason(exc)}") from exc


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
        name = name_of(src)
        name = next(n for n in itertools.chain([name], numbered(name)) if not os.path.lexists(os.path.join(pod, n)))
        link = os.path.join(pod, name)
        try:
            make_link(os.path.realpath(src), link)
            result.made.append(link)
        except OSError as exc:
            result.errors.append(f"{os.path.basename(src)}: {reason(exc)}")
    return result


def relink(link: str, target: str) -> None:
    """``link`` leads to ``target`` from now on (its original was moved); its name stays. Raises OSError - then it is
    what it was."""
    from ..vfs.local import is_link_path
    if not is_link_path(link):
        raise OSError(f"{name_of(link)} is not a link")
    if not os.path.exists(target):
        raise OSError(f"{target} is not there")
    folder, name = os.path.split(link)
    spares = (os.path.join(folder, f".{n}") for n in itertools.chain([name], numbered(name)))
    new, old = itertools.islice((p for p in spares if not os.path.lexists(p)), 2)
    make_link(os.path.realpath(target), new)
    try:
        if IS_WINDOWS:                                        # (nothing can take the place of a link to a folder there)
            os.rename(link, old)
        try:
            os.replace(new, link)
        except OSError:
            if IS_WINDOWS:
                os.rename(old, link)
            raise
    except OSError:
        os.remove(new)
        raise
    if IS_WINDOWS:
        os.remove(old)                                        # (the link itself, also one to a folder)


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
                result.errors.append(f"{name}: {reason(exc)}")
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
