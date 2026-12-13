"""
duplicates - duplicate folders, duplicate files, and merging copies of a folder
(the Duplicates utility, ui/duplicates/). No Qt.

Folders: the biggest matches
----------------------------
    matches = find_folder_matches(roots, FolderOptions())      # roots: disk_usage Nodes (one per place)

Every file that counts (not on the Ignore list, not smaller than "ignore files under") gets a
key: its name and size, or its checksum in content mode. Each key found in more than one place
is a duplicate file, and it VOTES: its size is added to the pair of folders holding its two
copies, then to their parents, their grandparents... lined up from the file upward, until the
two sides meet (the same folder), one is inside the other (a copy inside itself), or a place
you chose to look in is reached. One pass gives every folder pair, at every level, the bytes
the two have in common:

    similarity  = bytes in common / bytes in either          (by size: a Thumbs.db can't sink a match)
    containment = bytes in common / bytes in the smaller one (1.0: all of one is inside the other)

A pair is a match if it is at least ``similar`` alike (80 %), or all of the smaller one is in
the bigger. Matches CLIMB: a match whose parents are at least ``climb`` alike (90 %) - or whose
parents still hold all of one inside the other - is folded into its parents' match, and the list
shows the biggest match found. Then:

    * matches around one folder become one group of copies (A, B, C...), around its "centre"
      (similarity doesn't chain: A ~ B and B ~ C doesn't make A ~ C, so each copy must match the
      centre);
    * a match whose copies are all inside another match's copies is listed inside it;
    * matches whose parents aren't alike enough but hold several matches between them are
      grouped under the parents ("shared folders"), with merging the parents on offer.

Files: three passes, cheapest first
-----------------------------------
    result = find_duplicate_files(roots, FileOptions(), token, progress)

Same size (from the tree: free) -> same first and last 64 KB -> same checksum of the whole file
(xxHash3 when the xxhash package is installed - several times less work for the processor - else
BLAKE2b). Only files still tied after a pass are read further. Cloud-only files are skipped
(reading them would download them) and hard links to one file are not duplicates of it.
Checksums are remembered for the session (by path, size and time), so nothing is read twice.

Comparing without reading everything
------------------------------------
Being SURE two files are the same means reading every byte of both. What can be skipped:
    * files of a size no other file has: never the same, never read;
    * the same size AND the same modification time (what rsync and robocopy trust): taken as the
      same without reading - the merge's quick check;
    * where the dates differ, the first and last 64 KB: files that changed almost always differ
      there, so they are told apart after reading a tiny part;
    * hard links: one file, nothing to read;
    * a checksum already worked out this session.
The full check (the Merge page's Checksum button) reads what is left, a few files at a time.

Merging copies of a folder
--------------------------
    plan = MergePlan.read([path_a, path_b, path_c])           # reads the copies (fresh, not the index)
    plan.check_contents(token, progress)                      # quick: size and date, a sample where dates differ
    plan.check_contents(token, progress, full=True)           # checksums, and renamed / moved files found
    d = plan.decide(entry, target, rule, picks)               # what the merged folder keeps of one file
    ops = plan.operations(target, rule, naming, picks)        # the copies and trips to the trash

TEST BUILD: ``CHANGES_ENABLED`` is False. Everything is worked out and shown, but nothing that
changes files runs: ``execute_*`` refuse unless called with ``force=True`` (the tests do that,
on files of their own).
"""
from __future__ import annotations

import fnmatch
import hashlib
import os
import re
import stat as stat_mod
import threading
import time
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from concurrent.futures import ThreadPoolExecutor

from ..core import cloud
from ..core.fileinfo import EXT_CATEGORY
from ..core.tasks import Cancelled
from .disk_usage import Node

try:                                     # (optional: much less work for the processor than BLAKE2b)
    import xxhash as _xxhash
except ImportError:                      # pragma: no cover - depends on what is installed
    _xxhash = None

# Merging, trashing, moving and linking are worked out but never carried out (a test build).
CHANGES_ENABLED = False

HASH_NAME = "xxHash3" if _xxhash is not None else "BLAKE2b"
READERS = 4                              # files read at once by the full check (disks answer faster)
SAME_TIME = 2.0                          # seconds: FAT and some copy tools keep times to 2 s

DEFAULT_IGNORE = ("Thumbs.db", "desktop.ini", ".DS_Store", "._*", ".localized", "ehthumbs.db")
MAX_COPIES_PER_FILE = 32         # a key found more often than this (LICENSE, index.js...) doesn't vote
PART = 64 * 1024                 # bytes read at each end of a file in the second pass
CHUNK = 1024 * 1024
ALL = 0.999                      # "all of it" (sizes add up in floating point)
CONTAINED_AT_LEAST = 0.5         # all of one folder in another: a match when it is at least half its size


class ChangesDisabled(RuntimeError):
    """A change was asked for while CHANGES_ENABLED is off."""


def _norm_name(name: str) -> str:
    return os.path.normcase(name)


# ======================================================================
# What counts
# ======================================================================
class Ignore:
    """The Ignore list (names, wildcards allowed, any letter case) and the smallest size that counts."""

    def __init__(self, patterns: Sequence[str] = DEFAULT_IGNORE, under: int = 0) -> None:
        self.patterns = [p for p in (s.strip() if s.strip() else s for s in patterns) if p]
        self.under = max(0, int(under))
        parts = [fnmatch.translate(p.lower()) for p in self.patterns]
        self._re = re.compile("|".join(parts)) if parts else None

    def __call__(self, name: str, size: int) -> bool:
        if size < self.under:
            return True
        return bool(self._re is not None and self._re.match(name.lower()))


@dataclass
class FolderOptions:
    similar: float = 0.80            # a match: at least this alike...
    climb: float = 0.90              # ...and folded into its parents when they are at least this alike
    ignore: Sequence[str] = DEFAULT_IGNORE
    ignore_under: int = 4096         # files smaller than this don't count
    min_folder: int = 1 << 20        # folders smaller than this (what counts) are left out
    group_parents: bool = True       # group matches whose parents hold several of them
    content: Optional[Dict[str, bytes]] = None   # path -> checksum: match by content, not name


@dataclass
class FolderMatch:
    """One row of the Folders list: copies of a folder (or, kind "shared", two parents that hold
    several matches between them)."""
    kind: str                        # identical | ignoring | contained | similar | inside | shared
    members: List[Node]
    similarity: float = 0.0          # bytes in every copy / bytes in any copy
    files_all: int = 0               # files in every copy
    files_any: int = 0               # files in any copy
    bytes_all: int = 0
    bytes_any: int = 0
    coverage: List[float] = field(default_factory=list)    # each copy's share of everything
    ignored: int = 0                 # files on the Ignore list in the copies
    suggested: int = 0               # the copy to keep: the most complete, then the newest
    can_free: int = 0                # bytes moved to the trash by merging (not counted elsewhere)
    checked: str = "name"            # name | content (verified with checksums)
    note: str = ""                   # why it stopped climbing, what it holds...
    children: List["FolderMatch"] = field(default_factory=list)
    folded: int = 0                  # matching folders inside, folded into this one
    parent: Optional["FolderMatch"] = None

    @property
    def name(self) -> str:
        """The copies' name: the one most of them have (then the shortest: "Fonts", not "Fonts (1)")."""
        if not self.members:
            return ""
        if self.kind == "inside":
            return self.members[0].name
        names = [m.name for m in self.members]
        return min(set(names), key=lambda n: (-names.count(n), len(n), n.lower()))

    @property
    def paths(self) -> List[str]:
        return [m.path for m in self.members]

    @property
    def size(self) -> int:
        return max((m.size for m in self.members), default=0)


@dataclass
class FolderResult:
    matches: List[FolderMatch]       # the list's top rows, biggest saving first
    folded: int = 0                  # matches folded into bigger ones
    can_free: int = 0
    seconds: float = 0.0

    def walk(self) -> Iterable[FolderMatch]:
        stack = list(reversed(self.matches))
        while stack:
            m = stack.pop()
            yield m
            stack.extend(reversed(m.children))


class _Tree:
    """What counts in every folder below the roots: bytes and files (everything below it)."""

    def __init__(self, roots: Sequence[Node], ignore: Ignore) -> None:
        self.roots = list(roots)
        self.root_set = set(self.roots)
        self.bytes: Dict[Node, int] = {}
        self.files: Dict[Node, int] = {}
        self.ignored: Dict[Node, int] = {}
        self.depth: Dict[Node, int] = {}
        self.nodes: List[Node] = []
        for root in self.roots:
            order, stack = [], [(root, 0)]
            while stack:
                node, d = stack.pop()
                self.depth[node] = d
                order.append(node)
                stack.extend((c, d + 1) for c in node.dirs)
            for node in reversed(order):            # children before their parents
                b = f = ig = 0
                for name, size in zip(node.fnames, node.fsizes):
                    if ignore(name, size):
                        ig += 1
                    else:
                        b += size
                        f += 1
                for c in node.dirs:
                    b += self.bytes[c]
                    f += self.files[c]
                    ig += self.ignored[c]
                self.bytes[node], self.files[node], self.ignored[node] = b, f, ig
            self.nodes.extend(order)

    def above(self, upper: Node, lower: Node) -> bool:
        """``upper`` is ``lower`` or a folder above it."""
        du, dl = self.depth.get(upper), self.depth.get(lower)
        if du is None or dl is None or du > dl:
            return False
        node = lower
        for _ in range(dl - du):
            node = node.parent
        return node is upper

    def place_of(self, node: Node) -> Node:
        while node.parent is not None and node not in self.root_set:
            node = node.parent
        return node


def _pair(x: Node, y: Node) -> Tuple[Node, Node]:
    return (x, y) if id(x) < id(y) else (y, x)


class _Votes:
    """Bytes in common for every folder pair, at every level (see the module docstring)."""

    def __init__(self, tree: _Tree, ignore: Ignore, content: Optional[Dict[str, bytes]], token=None) -> None:
        self.tree = tree
        self.bytes: Dict[Tuple[Node, Node], int] = defaultdict(int)
        where: Dict[tuple, List[Node]] = defaultdict(list)
        count = 0
        for node in tree.nodes:
            for name, size in zip(node.fnames, node.fsizes):
                if ignore(name, size):
                    continue
                if content is not None:
                    digest = content.get(os.path.join(node.path, name))
                    if digest is None:
                        continue
                    where[(size, digest)].append(node)
                else:
                    where[(_norm_name(name), size)].append(node)
            count += 1
            if token is not None and count % 2000 == 0 and token.cancelled:
                raise Cancelled()
        self.keys = 0
        for key, nodes in where.items():
            if len(nodes) < 2 or len(nodes) > MAX_COPIES_PER_FILE:
                continue
            self.keys += 1
            size = key[0] if content is not None else key[1]
            for i in range(len(nodes)):
                for j in range(i + 1, len(nodes)):
                    self._climb(nodes[i], nodes[j], size)

    def _climb(self, x: Node, y: Node, size: int) -> None:
        tree, votes = self.tree, self.bytes
        while x is not None and y is not None and x is not y:
            votes[_pair(x, y)] += size
            if tree.above(x, y) or tree.above(y, x):
                return                                   # a copy inside itself: no higher
            if x in tree.root_set or y in tree.root_set:
                return                                   # a place you chose to look in
            x, y = x.parent, y.parent

    def shared(self, x: Node, y: Node) -> int:
        return self.bytes.get(_pair(x, y), 0)


@dataclass
class _PairStats:
    shared: int
    similarity: float
    containment: float
    inside: bool                     # one is inside the other


def _stats(tree: _Tree, votes: _Votes, x: Node, y: Node) -> _PairStats:
    bx, by = tree.bytes.get(x, 0), tree.bytes.get(y, 0)
    shared = votes.shared(x, y)
    inside = tree.above(x, y) or tree.above(y, x)
    if inside:                                         # compare the inner one with the rest of the outer
        outer, inner = (x, y) if tree.above(x, y) else (y, x)
        bo, bi = tree.bytes[outer] - tree.bytes[inner], tree.bytes[inner]
        shared = min(shared, bo, bi)
        union = bo + bi - shared
        return _PairStats(shared, shared / union if union else 0.0, shared / min(bo, bi) if min(bo, bi) else 0.0,
                          True)
    shared = min(shared, bx, by)
    union = bx + by - shared
    small = min(bx, by)
    return _PairStats(shared, shared / union if union else 0.0, shared / small if small else 0.0, False)


def find_folder_matches(roots: Sequence[Node], options: Optional[FolderOptions] = None, token=None,
                        progress: Optional[Callable[[str], None]] = None) -> FolderResult:
    """The biggest matching folders under ``roots`` (see the module docstring)."""
    began = time.time()
    opts = options or FolderOptions()
    ignore = Ignore(opts.ignore, opts.ignore_under)
    roots = _outermost(roots)
    if progress:
        progress("Adding up the folders")
    tree = _Tree(roots, ignore)
    if progress:
        progress("Comparing the files in them")
    votes = _Votes(tree, ignore, opts.content, token)
    if progress:
        progress("Finding the biggest matches")

    def accepted(x: Node, y: Node, s: _PairStats) -> bool:
        if s.inside:
            outer, inner = (x, y) if tree.above(x, y) else (y, x)
            small = min(tree.bytes[outer] - tree.bytes[inner], tree.bytes[inner])
            return small >= opts.min_folder and s.similarity >= opts.similar
        if min(tree.bytes.get(x, 0), tree.bytes.get(y, 0)) < opts.min_folder:
            return False
        if min(tree.files.get(x, 0), tree.files.get(y, 0)) < 2:
            return False
        # All of one in the other counts too - when the smaller is at least half the bigger (else
        # "everything in this small folder is somewhere in that big one" is no match of folders).
        return s.similarity >= opts.similar or (s.containment >= ALL and s.similarity >= CONTAINED_AT_LEAST)

    def climb_stop(x: Node, y: Node) -> Tuple[bool, str]:
        """(True, "") when the pair folds into its parents' match; else (False, why it stopped)."""
        if x in tree.root_set or y in tree.root_set:
            return False, "place"
        px, py = x.parent, y.parent
        if px is None or py is None:
            return False, "place"
        if px is py:
            return False, "same"
        if tree.above(px, py) or tree.above(py, px):
            return False, "inside"
        s = _stats(tree, votes, px, py)
        if s.similarity >= opts.climb or (s.containment >= ALL and s.similarity >= opts.similar
                                          and accepted(px, py, s)):
            return True, ""
        return False, f"parents:{s.similarity:.3f}"

    reported: List[Tuple[Node, Node, _PairStats, str]] = []
    folded_pairs: List[Tuple[Node, Node]] = []
    for n, ((x, y), _shared) in enumerate(votes.bytes.items()):
        if token is not None and n % 5000 == 0 and token.cancelled:
            raise Cancelled()
        s = _stats(tree, votes, x, y)
        if not accepted(x, y, s):
            continue
        if s.inside:
            reported.append((x, y, s, "inside"))
            continue
        climbs, why = climb_stop(x, y)
        if climbs:
            folded_pairs.append((x, y))
        else:
            reported.append((x, y, s, why))

    # -- copies around a centre --------------------------------------------------------------
    # A copy nested inside another is a row of its own ("copy nested inside"), never part of a group
    # of copies: no two copies of a group may be one inside the other (merging would trash one with
    # the other, or the other's own parent).
    groups: List[FolderMatch] = []
    nested_pairs = set()
    for x, y, s, _why in reported:
        if s.inside and _pair(x, y) not in nested_pairs:
            nested_pairs.add(_pair(x, y))
            outer, inner = (x, y) if tree.above(x, y) else (y, x)
            g = _group(tree, ignore, [outer, inner], opts.content)
            g.note = "inside"
            groups.append(g)
    links: Dict[Node, List[Tuple[Node, _PairStats, str]]] = defaultdict(list)
    for x, y, s, why in reported:
        if not s.inside:
            links[x].append((y, s, why))
            links[y].append((x, s, why))
    order = sorted(links, key=lambda n: (len(links[n]), tree.bytes.get(n, 0)), reverse=True)
    used: set = set()

    def nested(a: Node, b: Node) -> bool:
        return tree.above(a, b) or tree.above(b, a)

    for centre in order:
        if centre in used:
            continue
        members, why = [centre], ""
        for o, s, w in sorted(links[centre], key=lambda t: -t[1].similarity):
            if o in used or o is centre or any(nested(o, m) for m in members):
                continue
            members.append(o)
            why = why or w
        if len(members) < 2:
            continue
        g = _group(tree, ignore, members, opts.content)
        while len(g.members) > 2 and g.similarity < opts.similar:      # (similarity doesn't chain:
            weakest = min(range(len(g.members)), key=lambda i: g.coverage[i])   # drop the weakest copy)
            g = _group(tree, ignore, [m for i, m in enumerate(g.members) if i != weakest], opts.content)
        if g.similarity < opts.similar and not (g.kind == "contained" and g.similarity >= CONTAINED_AT_LEAST):
            continue                               # not alike enough, measured file by file: no match
        used.update(g.members)
        g.note = why
        groups.append(g)

    # -- nesting: a match whose copies are all inside another match's copies -------------------
    groups.sort(key=lambda g: g.size, reverse=True)
    for g in groups:
        best = None
        for h in groups:
            if h is g or h.kind == "inside" or h.size < g.size:
                continue
            inside = [any(tree.above(hm, gm) and hm is not gm for hm in h.members) for gm in g.members]
            if all(inside) and (best is None or h.size < best.size):
                best = h
            elif any(inside) and not g.note.startswith("also:"):
                k = sum(inside)
                g.note = f"also:{k}:{h.name}"
        if best is not None:
            g.parent = best
            best.children.append(g)
    top = [g for g in groups if g.parent is None]

    # -- what each match folds in --------------------------------------------------------------
    for x, y in folded_pairs:
        holder = None
        for g in groups:
            if x in g.members and y in g.members:
                holder = None                          # the match itself, not something inside it
                break
            if any(tree.above(m, x) for m in g.members) and any(tree.above(m, y) for m in g.members):
                if holder is None or g.size < holder.size:
                    holder = g
        if holder is not None:
            holder.folded += 1

    # -- parents that hold several matches -----------------------------------------------------
    if opts.group_parents:
        by_parents: Dict[Tuple[int, ...], List[FolderMatch]] = defaultdict(list)
        for g in top:
            if g.kind == "inside" or len(g.members) != 2:
                continue
            parents = [m.parent for m in g.members]
            if any(p is None for p in parents) or parents[0] is parents[1]:
                continue
            if tree.above(parents[0], parents[1]) or tree.above(parents[1], parents[0]):
                continue
            by_parents[tuple(sorted(id(p) for p in parents))].append(g)
        for kids in by_parents.values():
            if len(kids) < 2:
                continue
            parents = [m.parent for m in kids[0].members]
            header = _group(tree, ignore, parents, opts.content)
            header.kind = "shared"
            header.note = f"shared:{len(kids)}:{len(_subfolders(parents))}"
            header.children = sorted(kids, key=lambda k: k.size, reverse=True)
            for k in kids:
                k.parent = header
                top.remove(k)
            top.append(header)

    # -- only the outermost rows at the top ------------------------------------------------------
    # A row whose copies are all inside another row's copies goes under that row - the smallest such
    # (shared rows too: "Calibre/Brian Jacques" under "Calibre", when neither pair is alike enough to
    # be a match itself but both hold matches). It is still there, inside the row it belongs to.
    homes: Dict[int, FolderMatch] = {}
    for g in top:
        best = None
        for h in top:
            if h is g or h.kind == "inside" or h.size < g.size:
                continue
            if all(any(tree.above(hm, gm) and hm is not gm for hm in h.members) for gm in g.members):
                if best is None or h.size < best.size:
                    best = h
        if best is not None:
            homes[id(g)] = best
    for g in [g for g in top if id(g) in homes]:
        h = homes[id(g)]
        g.parent = h
        h.children.append(g)
        h.children.sort(key=lambda k: k.size, reverse=True)
        top.remove(g)
        if h.kind == "shared" and g.kind == "shared":       # (its note: "...and 8 more partly match")
            _s, kids, folders, *more = h.note.split(":")
            h.note = f"shared:{kids}:{folders}:{int(more[0]) + 1 if more else 1}"

    # -- what merging would free, counted once ---------------------------------------------------
    counted: List[Node] = []
    for g in sorted(top, key=lambda g: g.size, reverse=True):
        if g.kind == "shared":
            continue
        extra = [m for i, m in enumerate(g.members) if i != g.suggested]
        if g.kind == "inside":
            extra = [g.members[1]]
        g.can_free = sum(m.size for m in extra if not any(tree.above(c, m) for c in counted))
        counted.extend(extra)
    for g in groups:
        if g.parent is not None and g.kind != "shared":
            extra = [m for i, m in enumerate(g.members) if i != g.suggested] if g.kind != "inside" else [g.members[1]]
            g.can_free = sum(m.size for m in extra)
    def shared_free(g: FolderMatch) -> int:               # (shared rows hold shared rows: add up from below)
        for k in g.children:
            shared_free(k)
        if g.kind == "shared":
            g.can_free = sum(k.can_free for k in g.children)
        return g.can_free

    for g in top:
        shared_free(g)
    top.sort(key=lambda g: (g.can_free, g.size), reverse=True)
    return FolderResult(top, len(folded_pairs), sum(g.can_free for g in top), time.time() - began)


def _outermost(roots: Sequence[Node]) -> List[Node]:
    """The places, without one that is inside another (it is already looked at)."""
    out: List[Node] = []
    for r in sorted(roots, key=lambda n: len(n.path)):
        p = os.path.normcase(r.path.rstrip("/\\"))
        if not any(p == os.path.normcase(o.path.rstrip("/\\")) or
                   p.startswith(os.path.normcase(o.path.rstrip("/\\")) + os.sep) for o in out):
            out.append(r)
    return out


def _subfolders(parents: List[Node]) -> set:
    return {_norm_name(d.name) for p in parents for d in p.dirs}


def _files_below(tree_or_none, node: Node, ignore: Ignore, skip: Optional[Node] = None):
    """(relative path, size, path) of every file that counts below ``node`` (``skip``: a folder left out)."""
    stack = [(node, "")]
    while stack:
        n, rel = stack.pop()
        if n is skip:
            continue
        for name, size in zip(n.fnames, n.fsizes):
            if not ignore(name, size):
                yield (rel + name, size, os.path.join(n.path, name))
        for d in n.dirs:
            stack.append((d, rel + d.name + os.sep))


def _group(tree: _Tree, ignore: Ignore, members: List[Node], content: Optional[Dict[str, bytes]]) -> FolderMatch:
    """The exact figures of a group of copies: what is in every one, what in any."""
    inside = len(members) == 2 and (tree.above(members[0], members[1]) or tree.above(members[1], members[0]))
    if not inside:                                     # A, B, C... in the order of their paths
        members = sorted(members, key=lambda m: os.path.normcase(m.path))
    keys: List[Dict[tuple, int]] = []
    for i, m in enumerate(members):
        skip = members[1] if inside and i == 0 else None
        own: Dict[tuple, int] = {}
        for rel, size, path in _files_below(tree, m, ignore, skip):
            if content is not None and path in content:
                key = ("c", size, content[path])
            else:
                key = (os.path.normcase(rel), size)
            own[key] = size
        keys.append(own)
    union: Dict[tuple, int] = {}
    for own in keys:
        union.update(own)
    every = set(keys[0]).intersection(*keys[1:]) if keys else set()
    bytes_any = sum(union.values())
    bytes_all = sum(union[k] for k in every)
    coverage = [(sum(own.values()) / bytes_any) if bytes_any else 0.0 for own in keys]
    g = FolderMatch("similar", list(members), bytes_all / bytes_any if bytes_any else 0.0, len(every), len(union),
                    bytes_all, bytes_any, coverage)
    g.ignored = sum(tree.ignored.get(m, 0) for m in members) if not inside else tree.ignored.get(members[1], 0)
    newest = [_newest(m) for m in members]
    g.suggested = max(range(len(members)), key=lambda i: (round(coverage[i], 4), newest[i]))
    if inside:
        g.kind, g.suggested = "inside", 0
    elif bytes_all == bytes_any and len(every) == len(union):
        raw_same = len({(m.files, m.size) for m in members}) == 1
        g.kind = "identical" if raw_same else "ignoring"
    elif len(members) == 2 and min(len(k) for k in keys) == len(every):
        g.kind = "contained"
    if content is not None:
        g.checked = "content"
    return g


def _newest(node: Node, limit: int = 2000) -> float:
    """When anything in the folder last changed (the folder's own times; quick, not exact)."""
    best = 0.0
    stack, seen = [node], 0
    while stack and seen < limit:
        n = stack.pop()
        seen += 1
        try:
            best = max(best, os.stat(n.path).st_mtime)
        except OSError:
            pass
        stack.extend(n.dirs)
    return best


def verify_match(match: FolderMatch, token=None, progress: Optional[Callable[[int, int], None]] = None,
                 ignore: Optional[Ignore] = None) -> FolderMatch:
    """Check by content what name and size say is in every copy: the files are read and
    compared with checksums. Files that differ no longer count as the same."""
    ignore = ignore or Ignore()
    members = match.members
    tree = _Tree(members, ignore)
    per: List[Dict[tuple, str]] = []
    for m in members:
        per.append({(os.path.normcase(rel), size): path for rel, size, path in _files_below(tree, m, ignore)})
    every = set(per[0]).intersection(*per[1:])
    total = sum(k[1] for k in every) * len(members) or 1
    done = 0
    differ = 0
    for key in sorted(every):
        digests = set()
        for own in per:
            try:
                digests.add(checksum(own[key], token))
            except OSError:
                digests.add(None)
            done += key[1]
            if progress:
                progress(done, total)
        if len(digests) != 1 or None in digests:
            differ += key[1]
    if differ:
        match.bytes_all -= differ
        match.similarity = match.bytes_all / match.bytes_any if match.bytes_any else 0.0
        if match.kind in ("identical", "ignoring"):
            match.kind = "similar"
    match.checked = "content" if not differ else "differs"
    return match


# ======================================================================
# Reading files: checksums
# ======================================================================
def partial_hash(path: str, size: int) -> bytes:
    """The first and last 64 KB (the whole file, when that's all it is)."""
    h = hashlib.blake2b(digest_size=16)
    with open(path, "rb") as fh:
        if size <= 2 * PART:
            h.update(fh.read())
        else:
            h.update(fh.read(PART))
            fh.seek(-PART, os.SEEK_END)
            h.update(fh.read(PART))
    return h.digest()


def new_hash():
    """The checksum used for whole files: xxHash3 (128 bits) when installed, else BLAKE2b."""
    return _xxhash.xxh3_128() if _xxhash is not None else hashlib.blake2b(digest_size=32)


def full_hash(path: str, token=None, read: Optional[Callable[[int], None]] = None, pause=None) -> bytes:
    """The checksum of the whole file (read now; see checksum() for the remembered one)."""
    h = new_hash()
    with open(path, "rb") as fh:
        while True:
            if token is not None and token.cancelled:
                raise Cancelled()
            if pause is not None:
                pause.wait()
            block = fh.read(CHUNK)
            if not block:
                break
            h.update(block)
            if read is not None:
                read(len(block))
    return h.digest()


_CACHE: Dict[tuple, bytes] = {}
_CACHE_LOCK = threading.Lock()
CACHE_MAX = 500_000


def checksum(path: str, token=None, read: Optional[Callable[[int], None]] = None, pause=None,
             reads: Optional[List[int]] = None) -> bytes:
    """The whole file's checksum, remembered for the session by (path, size, time): a file Verify,
    Files or a merge has read isn't read again while it is unchanged. ``reads``: bytes really read
    are added to reads[0]."""
    st = os.stat(path)
    key = (path, st.st_size, st.st_mtime_ns)
    with _CACHE_LOCK:
        hit = _CACHE.get(key)
    if hit is not None:
        if read is not None:
            read(st.st_size)
        return hit
    digest = full_hash(path, token, read, pause)
    if reads is not None:
        reads[0] += st.st_size
    with _CACHE_LOCK:
        if len(_CACHE) >= CACHE_MAX:
            _CACHE.clear()
        _CACHE[key] = digest
    return digest


def forget_checksums() -> None:
    with _CACHE_LOCK:
        _CACHE.clear()


class Pause:
    """Pause / resume a running search (the worker waits between files)."""

    def __init__(self) -> None:
        self._go = threading.Event()
        self._go.set()

    def pause(self) -> None:
        self._go.clear()

    def resume(self) -> None:
        self._go.set()

    @property
    def paused(self) -> bool:
        return not self._go.is_set()

    def wait(self) -> None:
        self._go.wait()


# ======================================================================
# Duplicate files
# ======================================================================
TYPE_CHOICES = (("all", "All files"), ("image", "Pictures"), ("video", "Videos"), ("audio", "Music"),
                ("document", "Documents"), ("archive", "Archives"), ("code", "Code"), ("executable", "Programs"))


@dataclass
class FileOptions:
    min_size: int = 1 << 20
    kind: str = "all"                         # all | a category of core/fileinfo.EXT_CATEGORY
    ignore: Sequence[str] = DEFAULT_IGNORE
    skip_below: Sequence[str] = ()            # folders left out (the duplicate folders already listed)
    skip_cloud: bool = True                   # cloud-only files: checking would download them
    links_count: bool = False                 # hard links to one file count as duplicates (off: they don't)
    hidden: bool = False                      # hidden and system files


@dataclass
class FileCopy:
    path: str
    folder: str
    name: str
    size: int
    mtime: float
    link_of: str = ""                         # a hard link to this path (the same file)


@dataclass
class FileGroup:
    size: int
    digest: bytes
    copies: List[FileCopy]

    @property
    def wasted(self) -> int:
        return self.size * (len([c for c in self.copies if not c.link_of]) - 1)


@dataclass
class FilesProgress:
    stage: int = 1                            # 1 size | 2 first and last 64 KB | 3 full checksum
    files: int = 0                            # files looked at (stage 1)
    candidates: int = 0                       # same size as another (after stage 1)
    after_part: int = 0                       # still alike after stage 2
    part_read: int = 0                        # bytes read in stage 2
    full_total: int = 0                       # bytes to read in stage 3
    full_read: int = 0
    stage_seconds: List[float] = field(default_factory=lambda: [0.0, 0.0, 0.0])
    skipped_cloud: int = 0
    links: int = 0
    began: float = 0.0
    current: str = ""


@dataclass
class FilesResult:
    groups: List[FileGroup]
    progress: FilesProgress
    seconds: float = 0.0

    @property
    def wasted(self) -> int:
        return sum(g.wasted for g in self.groups)

    @property
    def extra_copies(self) -> int:
        return sum(len([c for c in g.copies if not c.link_of]) - 1 for g in self.groups)


def _hidden_name(name: str) -> bool:
    return name.startswith(".")


def find_duplicate_files(roots: Sequence[Node], options: Optional[FileOptions] = None, token=None,
                         progress: Optional[Callable[[FilesProgress], None]] = None, pause: Optional[Pause] = None,
                         every: float = 0.2) -> FilesResult:
    """Files with the same content under ``roots`` (see the module docstring)."""
    opts = options or FileOptions()
    ignore = Ignore(opts.ignore, 0)
    p = FilesProgress(began=time.time())
    last = [0.0]

    def tell(force: bool = False) -> None:
        if progress is not None and (force or time.monotonic() - last[0] >= every):
            last[0] = time.monotonic()
            progress(p)

    def check() -> None:
        if token is not None and token.cancelled:
            raise Cancelled()
        if pause is not None:
            pause.wait()

    skip = [os.path.normcase(s.rstrip("/\\")) for s in opts.skip_below]

    def skipped(path: str) -> bool:
        np = os.path.normcase(path.rstrip("/\\"))
        return any(np == s or np.startswith(s + os.sep) for s in skip)

    # -- 1: the same size (from the tree: nothing read) ---------------------------------------
    t0 = time.time()
    by_size: Dict[int, List[Tuple[Node, int]]] = defaultdict(list)
    for root in _outermost(roots):
        stack = [root]
        while stack:
            node = stack.pop()
            if skip and skipped(node.path):
                continue
            if not opts.hidden and node is not root and _hidden_name(node.name):
                continue
            stack.extend(node.dirs)
            for i, (name, size) in enumerate(zip(node.fnames, node.fsizes)):
                p.files += 1
                if size < max(1, opts.min_size) or ignore(name, size):
                    continue
                if not opts.hidden and _hidden_name(name):
                    continue
                if opts.kind != "all":
                    dot = name.rfind(".")
                    if EXT_CATEGORY.get(name[dot + 1:].lower() if dot > 0 else "", "other") != opts.kind:
                        continue
                by_size[size].append((node, i))
            check()
    sizes = {s: items for s, items in by_size.items() if len(items) > 1}
    p.candidates = sum(len(v) for v in sizes.values())
    p.stage_seconds[0] = time.time() - t0
    p.stage = 2
    tell(True)

    # -- 2: the first and last 64 KB ------------------------------------------------------------
    t0 = time.time()
    by_part: Dict[Tuple[int, bytes], List[FileCopy]] = defaultdict(list)
    for size in sorted(sizes, reverse=True):
        seen_inodes: Dict[Tuple[int, int], FileCopy] = {}
        for node, i in sizes[size]:
            check()
            name = node.fnames[i]
            path = os.path.join(node.path, name)
            p.current = path
            try:
                st = os.stat(path, follow_symlinks=False)
            except OSError:
                continue
            if not stat_mod.S_ISREG(st.st_mode) or st.st_size != size:
                continue                                   # changed since it was read
            if opts.skip_cloud and cloud.state_from_stat(st) == cloud.ONLINE:
                p.skipped_cloud += 1
                continue
            if not opts.hidden and getattr(st, "st_file_attributes", 0) & 0x6:     # hidden / system (Windows)
                continue
            copy = FileCopy(path, node.path, name, size, st.st_mtime)
            inode = (st.st_dev, st.st_ino) if st.st_ino else None
            if inode is not None and inode in seen_inodes and not opts.links_count:
                copy.link_of = seen_inodes[inode].path
                p.links += 1
                by_part[(size, b"link:" + seen_inodes[inode].path.encode("utf-8", "replace"))].append(copy)
                continue
            try:
                part = partial_hash(path, size)
            except OSError:
                continue
            p.part_read += min(size, 2 * PART)
            if inode is not None:
                seen_inodes[inode] = copy
            by_part[(size, part)].append(copy)
            tell()
    # hard links go with the file they are a link of
    links = {k: v for k, v in by_part.items() if k[1].startswith(b"link:")}
    for key, copies in links.items():
        del by_part[key]
        target = key[1][5:].decode("utf-8", "replace")
        for k, v in by_part.items():
            if any(c.path == target for c in v):
                v.extend(copies)
                break
    alike = {k: v for k, v in by_part.items() if len([c for c in v if not c.link_of]) > 1}
    p.after_part = sum(len(v) for v in alike.values())
    p.stage_seconds[1] = time.time() - t0
    p.stage = 3
    p.full_total = sum(k[0] * len([c for c in v if not c.link_of]) for k, v in alike.items() if k[0] > 2 * PART)
    tell(True)

    # -- 3: the whole file ------------------------------------------------------------------------
    t0 = time.time()
    groups: List[FileGroup] = []

    def read(n: int) -> None:
        p.full_read += n
        tell()

    for (size, part), copies in sorted(alike.items(), key=lambda kv: kv[0][0], reverse=True):
        check()
        real = [c for c in copies if not c.link_of]
        if size <= 2 * PART:                               # the second pass read all of it
            buckets = {part: real}
        else:
            buckets = defaultdict(list)
            for c in real:
                p.current = c.path
                try:
                    buckets[checksum(c.path, token, read, pause)].append(c)
                except OSError:
                    continue
        for digest, same in buckets.items():
            if len(same) < 2:
                continue
            members = list(same) + [c for c in copies if c.link_of and any(c.link_of == s.path for s in same)]
            members.sort(key=lambda c: (c.link_of != "", c.mtime))
            groups.append(FileGroup(size, digest, members))
    p.stage_seconds[2] = time.time() - t0
    p.stage = 4
    p.current = ""
    tell(True)
    groups.sort(key=lambda g: g.wasted, reverse=True)
    return FilesResult(groups, p, time.time() - p.began)


KEEP_RULES = (("oldest", "oldest copy"), ("newest", "newest copy"), ("shortest", "copy with the shortest path"),
              ("first", "first copy found"))


def keep_one(group: FileGroup, rule: str = "oldest", prefer: Sequence[str] = ()) -> FileCopy:
    """The copy to keep in a group: one in a "always keep copies in" folder first, then the rule."""
    real = [c for c in group.copies if not c.link_of] or group.copies
    preferred = [os.path.normcase(f.rstrip("/\\")) for f in prefer]

    def inside(c: FileCopy) -> bool:
        np = os.path.normcase(c.path)
        return any(np.startswith(f + os.sep) for f in preferred)

    pool = [c for c in real if inside(c)] or real
    if rule == "newest":
        return max(pool, key=lambda c: c.mtime)
    if rule == "shortest":
        return min(pool, key=lambda c: (len(c.path), c.path))
    if rule == "first":
        return pool[0]
    return min(pool, key=lambda c: c.mtime)


# ======================================================================
# Merging copies of a folder
# ======================================================================
LETTERS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
RULES = (("newest", "the newest version"), ("largest", "the largest version"),
         ("target", "{L}'s version (the copy you merge into)"),
         ("all", "every version (the extra ones renamed)"), ("manual", "the version I click in the table"))
NAMINGS = (("letter", "add the copy's letter: report (B).pdf"), ("date", "add the date: report (2025-06-02).pdf"),
           ("folder", "put them in a folder: Other versions\\B\\report.pdf"))


@dataclass
class Version:
    path: str
    size: int
    mtime: float
    digest: Optional[bytes] = None            # the whole file's checksum (the full check)
    sample: Optional[bytes] = None            # the first and last 64 KB (the quick check, where dates differ)
    inode: Optional[tuple] = None             # (device, inode): two hard links are one file


@dataclass
class Entry:
    """A file or folder of the merged folder: what each copy has at that place."""
    rel: str
    name: str
    is_dir: bool
    versions: List[Optional[Version]]
    ignored: bool = False
    children: List["Entry"] = field(default_factory=list)
    parent: Optional["Entry"] = None

    def has(self, i: int) -> bool:
        return self.versions[i] is not None

    @property
    def present(self) -> List[int]:
        return [i for i, v in enumerate(self.versions) if v is not None]

    @property
    def size(self) -> int:
        if self.is_dir:
            return sum(c.size for c in self.children)
        return max((v.size for v in self.versions if v is not None), default=0)

    def size_groups(self) -> List[List[int]]:
        """The copies that have this file, grouped by size (different sizes are never the same file)."""
        groups: Dict[int, List[int]] = {}
        for i in self.present:
            groups.setdefault(self.versions[i].size, []).append(i)
        return list(groups.values())

    @staticmethod
    def _group_level(vs: List["Version"]) -> str:
        if all(v.digest is not None for v in vs):
            return "d"
        if all(v.sample is not None for v in vs):
            return "q"
        return "s"

    def content_ids(self) -> List[Optional[tuple]]:
        """What each copy holds, as surely as is known. Copies of different sizes differ; among copies of
        one size: the checksums when all are known, else the 64 KB samples, else the time (within 2 s)."""
        out: List[Optional[tuple]] = [None] * len(self.versions)
        for idx in self.size_groups():
            vs = [self.versions[i] for i in idx]
            if len(idx) == 1:
                out[idx[0]] = ("z", vs[0].size, idx[0])
                continue
            level = self._group_level(vs)
            firsts: List[float] = []
            for i, v in zip(idx, vs):
                if level == "d":
                    out[i] = ("d", v.digest)
                elif level == "q":
                    out[i] = ("q", v.size, v.sample)
                else:
                    when = next((t for t in firsts if abs(t - v.mtime) <= SAME_TIME), None)
                    if when is None:
                        firsts.append(v.mtime)
                        when = v.mtime
                    out[i] = ("s", v.size, when)
        return out

    def level(self) -> str:
        """How surely the copies of this file are known to be the same or not: d (checksums) | q (a sample)
        | s (size and date) - the weakest of its groups of one size - or z (no two of one size: they differ)."""
        levels = [self._group_level([self.versions[i] for i in idx]) for idx in self.size_groups() if len(idx) > 1]
        if not levels:
            return "z"
        return "s" if "s" in levels else "q" if "q" in levels else "d"

    def comparison(self) -> Tuple[str, bool]:
        """How the copies of this file compare, in words, and whether that is sure:
        ("identical (checksum)", True), ("probably identical (same size and date)", False),
        ("different (size)", True)..."""
        present = self.present
        if len(present) < 2:
            return ("", True)
        ids = self.content_ids()
        level = self.level()
        if len({ids[i] for i in present}) == 1:
            return {"d": ("identical (checksum)", True), "q": ("probably identical (start and end match)", False)}.get(
                level, ("probably identical (same size and date)", False))
        if level == "z":
            return ("different (size)", True)              # no two of one size
        if level == "s" and len(self.size_groups()) == 1:
            return ("probably different (date)", False)    # (until the quick comparison has looked)
        method = {"d": "checksum", "q": "start or end", "s": "size"}[level]
        sure = level == "d" or len({ids[i] for i in present}) == len(present)
        return (f"different ({method})", sure)

    def walk(self) -> Iterable["Entry"]:
        stack = [self]
        while stack:
            e = stack.pop()
            yield e
            stack.extend(reversed(e.children))


@dataclass
class Decision:
    kind: str                         # same | copy | diff | ign | out (left out) | moved (renamed / moved)
    keep: List[int]                   # the copies whose version the merged folder holds
    result: str
    waiting: bool = False             # "the one I click": still to be picked
    own: bool = False                 # picked by hand (not the rule)
    differ: bool = False


def _how_moved(e: Entry, other: Entry) -> str:
    same_folder = os.path.dirname(e.rel) == os.path.dirname(other.rel)
    same_name = _norm_name(e.name) == _norm_name(other.name)
    return "renamed" if same_folder else "moved" if same_name else "renamed and moved"


class MergePlan:
    """Copies of one folder, side by side, and what merging them into one would do."""

    def __init__(self, roots: List[str], top: Entry, ignore: Ignore) -> None:
        self.roots = roots
        self.top = top
        self.ignore = ignore
        self.checked = False                       # compared well enough to decide (the quick check done)
        self.level = "none"                        # none | quick | full (checksums; renamed / moved found)
        self.errors: List[str] = []
        self.read_bytes = 0                        # bytes read to compare (not counting remembered checksums)
        self._moved: List[List[Tuple["Entry", int]]] = []     # the same content at more than one place
        self._same_as: Dict[int, Dict[str, Tuple["Entry", int, bool]]] = {}

    @property
    def count(self) -> int:
        return len(self.roots)

    def nested(self) -> List[Tuple[int, int]]:
        """(outer, inner) copies that are one inside the other: they can't be merged (merging would
        move one to the trash with the other in it, or trash the folder it is merged into)."""
        out = []
        norm = [os.path.normcase(os.path.abspath(r)).rstrip("/\\") for r in self.roots]
        for i, a in enumerate(norm):
            for j, b in enumerate(norm):
                if i != j and (b == a or b.startswith(a + os.sep)):
                    out.append((i, j))
        return out

    # -- reading --------------------------------------------------------------------------------
    @classmethod
    def read(cls, roots: Sequence[str], ignore: Optional[Ignore] = None, token=None) -> "MergePlan":
        ignore = ignore or Ignore(DEFAULT_IGNORE, 0)
        roots = list(roots)
        n = len(roots)
        top = Entry("", os.path.basename(roots[0].rstrip("/\\")) or roots[0], True, [None] * n)
        plan = cls(roots, top, ignore)
        for i, root in enumerate(roots):
            try:
                st = os.stat(root)
            except OSError as exc:
                plan.errors.append(f"{root}: {exc.strerror or exc}")
                continue
            top.versions[i] = Version(root, 0, st.st_mtime)
            plan._read_into(top, root, i, n, token)
        plan._sort(top)
        return plan

    def _read_into(self, entry: Entry, folder: str, i: int, n: int, token) -> None:
        stack = [(entry, folder)]
        while stack:
            if token is not None and token.cancelled:
                raise Cancelled()
            e, path = stack.pop()
            try:
                with os.scandir(path) as it:
                    items = list(it)
            except OSError as exc:
                self.errors.append(f"{path}: {exc.strerror or exc}")
                continue
            index = {_norm_name(c.name): c for c in e.children}
            for de in items:
                try:
                    if de.is_symlink():
                        continue
                    st = de.stat(follow_symlinks=False)
                except OSError:
                    continue
                is_dir = stat_mod.S_ISDIR(st.st_mode)
                if not is_dir and not stat_mod.S_ISREG(st.st_mode):
                    continue
                key = _norm_name(de.name)
                child = index.get(key)
                if child is None or child.is_dir != is_dir:
                    rel = (e.rel + os.sep if e.rel else "") + de.name
                    child = Entry(rel, de.name, is_dir, [None] * n, parent=e)
                    child.ignored = not is_dir and self.ignore(de.name, 1 << 62)
                    e.children.append(child)
                    index[key] = child
                child.versions[i] = Version(de.path, 0 if is_dir else st.st_size, st.st_mtime,
                                            inode=(st.st_dev, st.st_ino) if st.st_ino else None)
                if is_dir:
                    stack.append((child, de.path))

    def _sort(self, entry: Entry) -> None:
        for e in entry.walk():
            e.children.sort(key=lambda c: (not c.is_dir, c.name.lower()))

    def files(self) -> Iterable[Entry]:
        return (e for e in self.top.walk() if not e.is_dir)

    # -- comparing contents ----------------------------------------------------------------------------
    def to_check(self) -> List[Entry]:
        """The quick check's work: files the same size in more than one copy whose times differ (more
        than 2 s) and that aren't one file (hard links). Those are sampled; the rest are taken as the same."""
        return [e for e, _vs in self._to_sample()]

    def _to_sample(self) -> List[Tuple[Entry, List[Version]]]:
        out = []
        for e in self.files():
            if e.ignored:
                continue
            for idx in e.size_groups():
                vs = [e.versions[i] for i in idx]
                if len(vs) < 2 or Entry._group_level(vs) != "s":
                    continue
                if len({v.inode for v in vs}) == 1 and vs[0].inode is not None:
                    continue                               # hard links: one file
                if max(v.mtime for v in vs) - min(v.mtime for v in vs) > SAME_TIME:
                    out.append((e, vs))
        return out

    def assumed_same(self) -> int:
        """Files in more than one copy taken as the same without their checksums."""
        n = 0
        for e in self.files():
            if e.ignored or len(e.present) < 2:
                continue
            ids = e.content_ids()
            for idx in e.size_groups():
                if len(idx) > 1 and Entry._group_level([e.versions[i] for i in idx]) != "d" and \
                        len({ids[i] for i in idx}) < len(idx):
                    n += 1
                    break
        return n

    def check_contents(self, token=None, progress: Optional[Callable[[int, int], None]] = None,
                       pause: Optional[Pause] = None, full: bool = False) -> None:
        """Compare the copies' files. Quick (the default): only files the same size whose times differ
        are read, 64 KB at each end. ``full``: checksums of every file in more than one copy, and of
        every file that has a twin of the same size elsewhere (renamed or moved) - files of a size no
        other file has are never read."""
        if full:
            self._check_full(token, progress, pause)
            return
        todo = self._to_sample()
        total = sum(min(v.size, 2 * PART) for _e, vs in todo for v in vs) or 1
        done = 0
        for _e, vs in todo:
            for v in vs:
                if token is not None and token.cancelled:
                    raise Cancelled()
                if pause is not None:
                    pause.wait()
                try:
                    v.sample = partial_hash(v.path, v.size)
                except OSError as exc:
                    self.errors.append(f"{v.path}: {exc.strerror or exc}")
                    v.sample = b"unreadable:" + v.path.encode("utf-8", "replace")
                done += min(v.size, 2 * PART)
                self.read_bytes += min(v.size, 2 * PART)
                if progress is not None:
                    progress(done, total)
        self.checked = True
        if self.level == "none":
            self.level = "quick"
        if progress is not None:
            progress(total, total)

    def _check_full(self, token, progress, pause) -> None:
        files = [e for e in self.files() if not e.ignored]
        jobs: Dict[int, Version] = {}                    # id(version) -> version, to checksum
        for e in files:                                  # 1. the same place, the same size, in two copies or more
            for idx in e.size_groups():
                if len(idx) > 1:
                    for i in idx:
                        v = e.versions[i]
                        if v.digest is None:
                            jobs[id(v)] = v
        by_size: Dict[int, List[Tuple[Entry, int]]] = defaultdict(list)     # 2. twins elsewhere
        for e in files:
            for i in e.present:
                by_size[e.versions[i].size].append((e, i))
        for size, items in by_size.items():
            if size == 0 or len({id(e) for e, _i in items}) < 2:
                continue                                 # a size only one file has: never read
            if not any(len(e.present) < self.count for e, _i in items):
                continue                                 # every one is in every copy at its place
            samples: Dict[bytes, List[Tuple[Entry, int]]] = defaultdict(list)
            for e, i in items:
                v = e.versions[i]
                if v.sample is None and v.digest is None:
                    try:
                        v.sample = partial_hash(v.path, v.size)
                        self.read_bytes += min(size, 2 * PART)
                    except OSError as exc:
                        self.errors.append(f"{v.path}: {exc.strerror or exc}")
                        continue
                samples[v.sample or v.digest].append((e, i))
            for same in samples.values():
                if len({id(e) for e, _i in same}) > 1:
                    for e, i in same:
                        v = e.versions[i]
                        if v.digest is None:
                            jobs[id(v)] = v
        todo = list(jobs.values())
        # one read for hard links of one file
        by_inode: Dict[tuple, List[Version]] = defaultdict(list)
        for v in todo:
            by_inode[v.inode or ("path", v.path)].append(v)
        heads = [vs[0] for vs in by_inode.values()]
        total = sum(v.size for v in heads) or 1
        done = [0]
        lock = threading.Lock()
        reads = [0]

        def read(k: int) -> None:
            with lock:
                done[0] += k
            if progress is not None:
                progress(done[0], total)

        def one(v: Version) -> None:
            try:
                v.digest = checksum(v.path, token, read, pause, reads)
            except Cancelled:
                raise
            except OSError as exc:
                self.errors.append(f"{v.path}: {exc.strerror or exc}")
                v.digest = b"unreadable:" + v.path.encode("utf-8", "replace")

        with ThreadPoolExecutor(max_workers=READERS, thread_name_prefix="px-checksum") as pool:
            for future in [pool.submit(one, v) for v in heads]:
                future.result()
        for vs in by_inode.values():
            for v in vs[1:]:
                v.digest = vs[0].digest
        self.read_bytes += reads[0]
        # the same content at more than one place
        where: Dict[bytes, List[Tuple[Entry, int]]] = defaultdict(list)
        for e in files:
            for i in e.present:
                d = e.versions[i].digest
                if d is not None and not d.startswith(b"unreadable:"):
                    where[d].append((e, i))
        self._moved = [items for items in where.values() if len({id(e) for e, _i in items}) > 1]
        self._same_as = {}
        self.checked = True
        self.level = "full"
        if progress is not None:
            progress(total, total)

    def same_as(self, target: int) -> Dict[str, Tuple["Entry", int, bool]]:
        """Files the kept copy lacks at their place but has (or will have) under another name or in
        another folder: rel -> (the other file, the copy it is in, whether that is the kept copy)."""
        hit = self._same_as.get(target)
        if hit is not None:
            return hit
        out: Dict[str, Tuple[Entry, int, bool]] = {}
        for items in self._moved:
            in_target = sorted((e for e, i in items if i == target), key=lambda e: e.rel.lower())
            entries = sorted({id(e): e for e, _i in items}.values(), key=lambda e: e.rel.lower())
            if in_target:
                anchor, copy, kept = in_target[0], target, True
            else:
                anchor = entries[0]
                copy, kept = next(i for e, i in items if e is anchor), False
            for e in entries:
                if e is not anchor and not e.has(target):
                    out[e.rel] = (anchor, copy, kept)
        self._same_as[target] = out
        return out

    def moved(self, target: int) -> int:
        return len(self.same_as(target))

    # -- figures ----------------------------------------------------------------------------------------
    def coverage(self) -> List[float]:
        """Each copy's share of everything (by size; ignored files left out)."""
        total, own = 0, [0] * self.count
        for e in self.files():
            if e.ignored:
                continue
            ids = e.content_ids()
            kinds: Dict[tuple, int] = {}
            for i in e.present:
                kinds.setdefault(ids[i], e.versions[i].size)
            total += sum(kinds.values())
            for i in e.present:
                own[i] += e.versions[i].size
        return [o / total if total else 0.0 for o in own]

    def totals(self) -> Tuple[int, int, int, int]:
        """(files in every copy, files in any copy, bytes in every copy, bytes in any copy)."""
        fa = fy = ba = by = 0
        for e in self.files():
            if e.ignored:
                continue
            fy += 1
            by += e.size
            ids = e.content_ids()
            if len(e.present) == self.count and len({ids[i] for i in e.present}) == 1:
                fa += 1
                ba += e.size
        return fa, fy, ba, by

    def only_in(self, i: int) -> Tuple[int, int, int]:
        """(files only this copy has, their bytes, files where this copy has the newest version)."""
        files = size = newest = 0
        for e in self.files():
            if e.ignored:
                continue
            if e.present == [i]:
                files += 1
                size += e.versions[i].size
            elif e.has(i) and len(e.present) > 1:
                ids = e.content_ids()
                if len({ids[j] for j in e.present}) > 1 and \
                        max(e.present, key=lambda j: e.versions[j].mtime) == i:
                    newest += 1
        return files, size, newest

    def newest_change(self, i: int) -> float:
        return max((e.versions[i].mtime for e in self.files() if e.has(i)), default=0.0)

    def folder_bytes(self, i: int) -> int:
        return sum(e.versions[i].size for e in self.files() if e.has(i))

    def folder_files(self, i: int) -> int:
        return sum(1 for e in self.files() if e.has(i))

    def suggested(self) -> int:
        cov = self.coverage()
        return max(range(self.count), key=lambda i: (round(cov[i], 4), self.newest_change(i)))

    # -- deciding -----------------------------------------------------------------------------------------
    def decide(self, e: Entry, target: int, rule: str = "newest", picks: Optional[Dict[str, List[int]]] = None,
               naming: str = "letter") -> Decision:
        """What the merged folder holds of one file (see Decision)."""
        picks = picks or {}
        own = picks.get(e.rel)
        if own is None:                                 # a folder left out leaves out what is in it
            up = e.parent
            while up is not None and own is None:
                folder_pick = picks.get(up.rel) if up.rel else None
                if folder_pick == []:
                    own = []
                up = up.parent
        has = e.present
        ids = e.content_ids()
        kinds = []
        for i in has:
            if ids[i] not in kinds:
                kinds.append(ids[i])
        differ = len(kinds) > 1
        t = target
        L = LETTERS
        if e.ignored:
            return Decision("ign", [t] if e.has(t) else [], "On the Ignore list: left as it is")
        if not differ:
            src = t if e.has(t) else (has[0] if has else t)
            if own == []:
                return Decision("out", [], "Not kept: goes to the trash", own=True)
            if own is None and not e.has(t) and self.level == "full":
                twin = self.same_as(t).get(e.rel)
                if twin is not None:
                    other, j, kept = twin
                    how = _how_moved(e, other)
                    text = (f"Already in {L[t]} as {other.rel} ({how}): not copied again" if kept else
                            f"Identical to {L[j]}'s {other.rel} ({how}), which is copied in: not copied twice")
                    return Decision("moved", [], text)
            if e.has(t):
                return Decision("same", [t], f"Already in {L[t]}", own=own is not None)
            others = [L[i] for i in has if i != src]
            same_in = f" (identical in {', '.join(others)})" if others else ""
            return Decision("copy", [src], f"Copy into {L[t]} from {L[src]}{same_in}", own=own is not None)
        if own is not None:
            keep = [i for i in range(self.count) if i in own and e.has(i)]
        elif rule == "manual":
            return Decision("diff", [], "Choose a version: click it", waiting=True, differ=True)
        elif rule == "all":
            keep = [next(i for i in has if ids[i] == k) for k in kinds]
        elif rule == "target" and e.has(t):
            keep = [t]
        elif rule == "largest":
            keep = [max(has, key=lambda i: (e.versions[i].size, e.versions[i].mtime))]
        else:
            keep = [max(has, key=lambda i: (e.versions[i].mtime, e.versions[i].size))]
        if not keep:
            return Decision("out", [], "Not kept: every version goes to the trash", own=True, differ=True)
        if own is None and e.has(t):                    # the winner is what the copy merged into has already
            keep = [t if ids[i] == ids[t] else i for i in keep]
            keep = sorted(set(keep))
        main = t if t in keep else keep[0]
        if main == t:
            text = f"Keep {L[t]}'s version"
        elif e.has(t):
            text = f"Replace {L[t]}'s version with {L[main]}'s"
        else:
            text = f"Copy {L[main]}'s version into {L[t]}"
        why = {"newest": "newest", "largest": "largest", "target": "the copy you merge into"}.get(rule, "")
        if own is not None:
            text += " (your choice)"
        elif rule in ("newest", "largest", "target") and len(keep) == 1:
            text += f" ({why})"
        more = [i for i in keep if i != main]
        if more:
            text += "; also keep " + ", ".join(f"{L[i]}'s as {self.extra_name(e, i, naming)}" for i in more)
        return Decision("diff", keep, text, own=own is not None, differ=True)

    def extra_name(self, e: Entry, i: int, naming: str = "letter") -> str:
        """The name a second version gets when both are kept (relative to the merged folder's folder)."""
        name = e.name
        dot = name.rfind(".")
        stem, ext = (name[:dot], name[dot:]) if dot > 0 else (name, "")
        v = e.versions[i]
        if naming == "date" and v is not None:
            return f"{stem} ({time.strftime('%Y-%m-%d', time.localtime(v.mtime))}){ext}"
        if naming == "folder":
            return os.path.join("Other versions", LETTERS[i], name)
        return f"{stem} ({LETTERS[i]}){ext}"

    def folder_summary(self, e: Entry, target: int, rule: str, picks=None) -> Tuple[int, int, int, int]:
        """(files that differ, files copied in, files left out, files waiting) below a folder."""
        diff = copy = out = waiting = 0
        for f in e.walk():
            if f.is_dir:
                continue
            d = self.decide(f, target, rule, picks)
            if d.waiting:
                waiting += 1
            if d.kind == "diff":
                diff += 1
            elif d.kind == "copy":
                copy += 1
            elif d.kind == "out":
                out += 1
        return diff, copy, out, waiting

    # -- what merging does ---------------------------------------------------------------------------------
    def operations(self, target: int, rule: str = "newest", naming: str = "letter",
                   picks: Optional[Dict[str, List[int]]] = None,
                   into: Optional[str] = None) -> List[Tuple[str, str, str]]:
        """The steps, in order: ("copy", from, to), ("replace", from, to) (the old one to the trash
        first), ("trash", path, "") ... and last the other copies to the trash. ``into``: a new folder
        that everything goes into (then every copy goes to the trash)."""
        dest_root = into or self.roots[target]
        ops: List[Tuple[str, str, str]] = []
        for e in self.files():
            d = self.decide(e, target, rule, picks, naming)
            if d.kind == "ign":
                continue
            here = os.path.join(dest_root, e.rel)
            if d.kind == "out":
                if e.has(target) and into is None:
                    ops.append(("trash", e.versions[target].path, ""))
                continue
            if not d.keep:
                continue
            main = target if target in d.keep else d.keep[0]
            if into is not None:
                ops.append(("copy", e.versions[main].path, here))
            elif main != target:
                ops.append(("replace" if e.has(target) else "copy", e.versions[main].path, here))
            for i in d.keep:
                if i == main:
                    continue
                extra = self.extra_name(e, i, naming)
                folder = os.path.dirname(here) if naming != "folder" else os.path.join(dest_root, os.path.dirname(e.rel))
                ops.append(("copy", e.versions[i].path, os.path.join(folder, extra)))
        for i, root in enumerate(self.roots):
            if i != target or into is not None:
                ops.append(("trash", root, ""))
        return ops

    def summary(self, target: int, rule: str = "newest", picks=None) -> Tuple[int, int, int, int, int]:
        """(files copied in, bytes copied in, files replaced, bytes freed, files waiting)."""
        copied = size = replaced = waiting = 0
        for e in self.files():
            d = self.decide(e, target, rule, picks)
            if d.waiting:
                waiting += 1
            if not d.keep or d.kind in ("ign", "same"):
                continue
            for i in d.keep:
                if i != target:
                    copied += 1
                    size += e.versions[i].size
            if e.has(target) and target not in d.keep:
                replaced += 1
        freed = sum(self.folder_bytes(i) for i in range(self.count) if i != target)
        return copied, size, replaced, freed, waiting


# ======================================================================
# Carrying it out (refused unless CHANGES_ENABLED, or forced by a test)
# ======================================================================
def _allowed(force: bool) -> None:
    if not (CHANGES_ENABLED or force):
        raise ChangesDisabled("Changes are switched off in this test build")


def _copy_verified(src: str, dst: str, token=None) -> None:
    """Copy one file and read both back: the copy must have the same checksum. Never overwrites."""
    if os.path.lexists(dst):
        raise FileExistsError(f"{dst} already exists")
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    h = new_hash()
    tmp = dst + ".pyx-part"
    try:
        with open(src, "rb") as fi, open(tmp, "wb") as fo:
            while True:
                if token is not None and token.cancelled:
                    raise Cancelled()
                block = fi.read(CHUNK)
                if not block:
                    break
                h.update(block)
                fo.write(block)
            fo.flush()
            os.fsync(fo.fileno())
        if full_hash(tmp, token) != h.digest():
            raise OSError(f"The copy of {src} doesn't match the original")
        os.replace(tmp, dst)
        st = os.stat(src)
        os.utime(dst, (st.st_atime, st.st_mtime))
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def execute_merge(ops: List[Tuple[str, str, str]], trash: Callable[[str], None], token=None,
                  progress: Optional[Callable[[int, int, str], None]] = None, force: bool = False) -> List[str]:
    """Carry out ``MergePlan.operations``: copies (verified) and trips to the trash. Every copy is
    made and checked BEFORE anything of the other copies goes to the trash; one failure and nothing
    more is trashed. Returns the problems (empty: all done)."""
    _allowed(force)
    problems: List[str] = []
    roots = [os.path.normcase(os.path.abspath(p)).rstrip("/\\") for kind, p, _d in ops if kind == "trash"]
    dests = [os.path.normcase(os.path.abspath(d)) for kind, _s, d in ops if kind in ("copy", "replace")]
    for d in dests:                                    # (never trash a folder something is copied into)
        if any(d == r or d.startswith(r + os.sep) for r in roots):
            return [f"{d} would be moved to the trash after copying into it: nothing was done."]
    copies = [op for op in ops if op[0] in ("copy", "replace")]
    trashing = [op for op in ops if op[0] == "trash"]
    for n, (kind, src, dst) in enumerate(copies):
        if progress:
            progress(n, len(copies), dst)
        try:
            if kind == "replace" and os.path.lexists(dst):
                trash(dst)
            _copy_verified(src, dst, token)
        except Cancelled:
            raise
        except OSError as exc:
            problems.append(f"{dst}: {exc}")
    if problems:
        return problems + ["Nothing was moved to the trash, because not every copy could be made."]
    for kind, path, _ in trashing:
        try:
            trash(path)
        except OSError as exc:
            problems.append(f"{path}: {exc}")
    return problems


def execute_trash(paths: Sequence[str], trash: Callable[[str], None], force: bool = False) -> List[str]:
    """Duplicate files to the trash (the Files tab)."""
    _allowed(force)
    problems = []
    for p in paths:
        try:
            trash(p)
        except OSError as exc:
            problems.append(f"{p}: {exc}")
    return problems


def execute_hard_links(pairs: Sequence[Tuple[str, str]], force: bool = False) -> List[str]:
    """Replace each duplicate (second) with a hard link to the copy kept (first). Same drive only."""
    _allowed(force)
    problems = []
    for keep, dup in pairs:
        tmp = dup + ".pyx-link"
        try:
            os.link(keep, tmp)
            os.replace(tmp, dup)
        except OSError as exc:
            problems.append(f"{dup}: {exc}")
            if os.path.lexists(tmp):
                os.remove(tmp)
    return problems


def execute_move(paths: Sequence[str], folder: str, force: bool = False) -> List[str]:
    """Move duplicate files into ``folder`` (never over a file there)."""
    _allowed(force)
    problems = []
    for p in paths:
        dst = os.path.join(folder, os.path.basename(p))
        stem, ext = os.path.splitext(dst)
        n = 2
        while os.path.lexists(dst):
            dst = f"{stem} ({n}){ext}"
            n += 1
        try:
            os.replace(p, dst)
        except OSError as exc:
            problems.append(f"{p}: {exc}")
    return problems


def describe_ops(ops: List[Tuple[str, str, str]], limit: int = 12) -> str:
    """The steps in words (the test build shows them instead of doing them)."""
    lines = []
    for kind, a, b in ops[:limit]:
        if kind == "copy":
            lines.append(f"copy  {a}\n   →  {b}")
        elif kind == "replace":
            lines.append(f"replace  {b}\n   with  {a}")
        else:
            lines.append(f"to the trash  {a}")
    if len(ops) > limit:
        lines.append(f"… and {len(ops) - limit:,} more")
    return "\n".join(lines)
