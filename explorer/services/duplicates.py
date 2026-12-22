"""
duplicates - duplicate folders, duplicate files, and what may be done about them
(the Duplicates utility, ui/duplicates/). No Qt. Merging copies of a folder: merging.py.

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

TEST BUILD: ``CHANGES_ENABLED`` is False. Everything is worked out and shown, but nothing that changes
files runs: every change goes through ``carry_out`` (or ``execute_hard_links``), and they refuse unless
called with ``force=True`` (the tests do that, on files of their own).
"""
from __future__ import annotations

import os
import stat as stat_mod
import time
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from ..core import cloud
from ..core.fileinfo import EXT_CATEGORY, ext_of
from ..core.paths import folder_of, name_of
from ..core.patterns import Patterns
from ..core.tasks import Cancelled, Pause
from ..core.transfer_model import Transfer
from . import hashing
from .disk_usage import Node
from .hashing import PART
from .old_versions import OldVersions
from .plan import Plan, PlanMaker

# Merging, trashing, moving and linking are worked out but never carried out (a test build).
CHANGES_ENABLED = False

DEFAULT_IGNORE = ("Thumbs.db", "desktop.ini", ".DS_Store", "._*", ".localized", "ehthumbs.db")
MAX_COPIES_PER_FILE = 32         # a key found more often than this (LICENSE, index.js...) doesn't vote
ALL = 0.999                      # "all of it" (sizes add up in floating point)
CONTAINED_AT_LEAST = 0.5         # all of one folder in another: a match when it is at least half its size


class ChangesDisabled(RuntimeError):
    """A change was asked for while CHANGES_ENABLED is off."""


def norm_name(name: str) -> str:
    return os.path.normcase(name)


# ======================================================================
# What counts
# ======================================================================
class Ignore:
    """The Ignore list (names, wildcards allowed, any letter case) and the smallest size that counts."""

    def __init__(self, patterns: Sequence[str] = DEFAULT_IGNORE, under: int = 0) -> None:
        self._listed = Patterns(patterns)
        self.under = max(0, int(under))

    def __call__(self, name: str, size: int) -> bool:
        return size < self.under or self._listed(name, name)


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
                    where[(norm_name(name), size)].append(node)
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
    for g in top:
        _add_up_shared(g)
    top.sort(key=lambda g: (g.can_free, g.size), reverse=True)
    return FolderResult(top, len(folded_pairs), sum(g.can_free for g in top), time.time() - began)


def _add_up_shared(g: FolderMatch) -> None:
    """(Shared rows hold shared rows: from below.)"""
    for k in g.children:
        _add_up_shared(k)
    if g.kind == "shared":
        g.can_free = sum(k.can_free for k in g.children)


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
    return {norm_name(d.name) for p in parents for d in p.dirs}


def _files_below(node: Node, ignore: Ignore, skip: Optional[Node] = None):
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
        for rel, size, path in _files_below(m, ignore, skip):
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
    per: List[Dict[tuple, str]] = []
    for m in members:
        per.append({(os.path.normcase(rel), size): path for rel, size, path in _files_below(m, ignore)})
    every = set(per[0]).intersection(*per[1:])
    total = sum(k[1] for k in every) * len(members) or 1
    done = 0
    differ = 0
    for key in sorted(every):
        digests = set()
        for own in per:
            try:
                digests.add(hashing.checksum(own[key], token))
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

    def forget(self, paths: Set[str]) -> None:
        """These aren't there any more: what is left, as long as there is more than one of it."""
        for g in self.groups:
            left = [c for c in g.copies if c.path not in paths]
            if len(left) < len(g.copies):
                heirs: Dict[str, FileCopy] = {}           # a file that is gone -> its first hard link, which is the file now
                for c in left:
                    if c.link_of in paths:
                        first = heirs.setdefault(c.link_of, c)
                        c.link_of = "" if first is c else first.path
                g.copies = left
        self.groups = [g for g in self.groups if g.wasted > 0]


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
    first: Dict[int, Tuple[Node, str]] = {}                # size -> the only file so far that has it
    sizes: Dict[int, List[Tuple[Node, str]]] = {}          # size -> all of them, once there are two
    for root in _outermost(roots):
        stack = [root]
        while stack:
            node = stack.pop()
            if skip and skipped(node.path):
                continue
            if not opts.hidden and node is not root and _hidden_name(node.name):
                continue
            stack.extend(node.dirs)
            for name, size in zip(node.fnames, node.fsizes):
                p.files += 1
                if size < max(1, opts.min_size) or ignore(name, size):
                    continue
                if not opts.hidden and _hidden_name(name):
                    continue
                if opts.kind != "all":
                    if EXT_CATEGORY.get(ext_of(name), "other") != opts.kind:
                        continue
                if size in sizes:
                    sizes[size].append((node, name))
                elif size in first:
                    sizes[size] = [first.pop(size), (node, name)]
                else:
                    first[size] = (node, name)
            check()
    first.clear()
    p.candidates = sum(len(v) for v in sizes.values())
    p.stage_seconds[0] = time.time() - t0
    p.stage = 2
    tell(True)

    # -- 2: the first and last 64 KB ------------------------------------------------------------
    t0 = time.time()
    by_part: Dict[Tuple[int, bytes], List[FileCopy]] = defaultdict(list)
    links: List[FileCopy] = []
    for size in sorted(sizes, reverse=True):
        seen_inodes: Dict[Tuple[int, int], FileCopy] = {}
        for node, name in sizes[size]:
            check()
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
                links.append(copy)
                continue
            try:
                part = hashing.partial_hash(path, size)
            except OSError:
                continue
            if inode is not None:
                seen_inodes[inode] = copy
            by_part[(size, part)].append(copy)
            tell()
    if links:                                              # they go with the file they are a link of
        beside = {c.path: copies for copies in by_part.values() for c in copies}
        for copy in links:
            beside[copy.link_of].append(copy)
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
                    buckets[hashing.checksum(c.path, token, read, pause)].append(c)
                except OSError:
                    continue
        for digest, same in buckets.items():
            if len(same) < 2:
                continue
            here = {c.path for c in same}
            members = same + [c for c in copies if c.link_of in here]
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
# Carrying it out (refused unless CHANGES_ENABLED, or forced by a test)
# ======================================================================
def _allowed(force: bool) -> None:
    if not (CHANGES_ENABLED or force):
        raise ChangesDisabled("Changes are switched off in this test build")


def trash_plan(old: OldVersions, files: Sequence[FileCopy] = (), folders: Sequence[str] = ()) -> Plan:
    """Duplicate files (the Files tab) or folders to the trash. A file that was changed since stays."""
    make = PlanMaker(old)
    for c in files:
        make.remove(c.folder, c.path, c.name, c)
    for path in folders:
        make.remove(folder_of(path), path, name_of(path), is_dir=True)
    return make.plan()


def carry_out(engine, kind: str, title: str, folders: List[str], plan: Plan, force: bool = False) -> Transfer:
    """Have the copy engine do it (transfer_engine.py). The only way a plan of the Duplicates utility starts."""
    _allowed(force)
    return engine.start_plan(kind, title, folders, lambda _transfer: plan)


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
