"""
SearchService - runs the Search tab's searches ("Everything"-style).

    search.search(spec, arrivals, on_progress, on_done, on_error)

Steps for every location in the spec:
  1. find an index that covers it (services/index_manager.py) - or build one
     first (the whole computer takes a while once; after that it is saved);
  2. the fast name scan over the names in the index (file_index.py) -
     milliseconds, even for millions of files;
  3. the filters (type, extensions, size, date, hidden, excluded folders) over
     the index's compact arrays, one after the other;
  4. the full query check, only for query parts the scan could not settle;
  5. if "containing text" was asked: read the remaining FILES (in parallel)
     and keep those that contain it (services/content_search.py).
With a tag in the query (tag:work) none of the first three are needed: only what
has that tag is looked at, and the list of that is at hand (core/tags.py).

What is found is put in order and shown while the search goes on (``arrivals``:
core/folder_model.py); it stops after ``spec.max_results``. A stale index still answers at once,
and a fresh one is built in the background (open Search tabs re-run when it
is ready - see IndexManager.on_updated). The indexes are shared with Disk
usage: a folder it has read is searched without reading the disk again.
"""
from __future__ import annotations

import math
import time
from dataclasses import dataclass
from typing import Callable, Iterator, List, Optional, Sequence, Tuple

from ..core.fileinfo import FileEntry
from ..core.folder_model import Arrivals, Listing
from ..core.paths import index_dir, is_inside, name_of
from ..core.query import compile_query, scan_terms, wanted_tags
from ..core.search_spec import SearchSpec
from ..core.tasks import Cancelled, CancelToken, TaskRunner
from .content_search import ContentMatcher
from .crew import Crew
from .file_index import DIR, HIDDEN, Block, FileIndex, pattern_for
from .index_manager import IndexManager

CONTENT_WORKERS = 4          # files read at once when searching inside files, at most
CONTENT_FILES = 200          # after so many, what was found among them is shown


@dataclass
class SearchStats:
    matches: int
    seconds: float
    indexed: int              # entries in the indexes searched
    built_now: bool           # an index had to be built for this search
    truncated: bool
    content_checked: int = 0  # files whose contents were read


class SearchService:
    def __init__(self, vfs, runner: TaskRunner, settings, cache_dir: Optional[str] = None,
                 devices: Callable[[], list] = lambda: [], on_index_updated: Callable[[str], None] = lambda r: None
                 ) -> None:
        self._vfs = vfs
        self._runner = runner
        self._settings = settings
        self.indexes = IndexManager(vfs, settings, cache_dir or index_dir(), devices,
                                    post=runner.dispatcher.post, on_updated=on_index_updated)
        self.tags = None                             # core.tags.Tags, once there is one

    # -- life cycle --------------------------------------------------------------
    def start(self) -> None:
        """Load the indexes saved last time, in the background (startup stays fast) -
        unless "search.load_at_start" is off: then the first search loads them."""
        if self._settings.get("search.load_at_start", True):
            self._runner.submit(self.indexes.ensure_loaded, pool="search")

    def close(self) -> None:
        self.indexes.close()

    def folder_changed(self, folder: str) -> None:
        self.indexes.folder_changed(folder)

    def refresh(self, folder: Optional[str] = None, everywhere: bool = False,
                on_started: Callable[[int], None] = lambda count: None) -> None:
        """Rebuild indexes in the background: every one (``everywhere``), or the one that
        covers ``folder`` - else the whole computer's. ``on_started(how many)``: UI thread."""
        def work() -> int:
            with self.indexes.searching():
                self.indexes.ensure_loaded()
                if everywhere:
                    roots = self.indexes.roots()
                else:
                    idx = self.indexes.index_for(folder) if folder else None
                    roots = [idx.root] if idx is not None else self.indexes.computer_roots()
            for root in roots:
                self.indexes.refresh_in_background(root, self._runner)
            return len(roots)
        self._runner.submit(work, pool="search", on_done=on_started)

    # -- searching ------------------------------------------------------------------
    def search(self, spec: SearchSpec, arrivals: Arrivals, on_progress: Callable[[str], None],
               on_done: Callable[[SearchStats, Optional[Listing]], None], on_error: Callable[[BaseException], None]) -> None:
        """``arrivals`` has the results shown while they are found; ``on_done`` (UI thread) gets all of them."""
        token = arrivals.token

        def progress(text: str) -> None:
            self._runner.dispatcher.post(lambda: None if token.cancelled else on_progress(text))

        def work() -> Tuple[SearchStats, Optional[Listing]]:
            try:
                with self.indexes.searching():
                    stats = self._run(spec, token, arrivals.add, progress)
                return stats, arrivals.whole()
            finally:
                self._runner.submit(arrivals.close, pool="rubbish")

        self._runner.submit(work, pool="search", token=token, on_done=lambda both: on_done(*both), on_error=on_error)

    def locations(self, spec: SearchSpec) -> List[str]:
        """The folders to search: the whole computer's roots, or the chosen ones
        without any that sit inside another chosen one."""
        if spec.whole_computer:
            return self.indexes.computer_roots()
        chosen = [loc for loc in dict.fromkeys(spec.locations) if loc]
        return [loc for loc in chosen if not any(o != loc and is_inside(loc, o) for o in chosen)]

    def _run(self, spec: SearchSpec, token: CancelToken, send: Callable[[List[FileEntry]], None],
             progress: Callable[[str], None]) -> SearchStats:
        start = time.monotonic()
        query = compile_query(spec.name, spec.case_sensitive)        # QueryError -> on_error
        names = wanted_tags(spec.name)
        if self.tags is not None and (names or spec.tags):
            return self._run_tagged(spec, names, query, token, send, start)
        if not self.indexes.loaded:
            progress("Loading the search index…")
            if not self.indexes.ensure_loaded(lambda: token.cancelled):
                return SearchStats(0, 0.0, 0, False, False)
        terms, exact = scan_terms(spec.name, spec.case_sensitive)
        patterns = sorted((pattern_for(*t) for t in terms), key=lambda p: -p.weight)
        matcher = None
        if spec.content:
            matcher = ContentMatcher(spec.content, spec.content_case, spec.content_regex,
                                     spec.content_whole_word, spec.content_max_mb * 1024 * 1024,
                                     spec.content_binary)              # re.error -> on_error
        plan: List[Tuple[FileIndex, str]] = []
        built_now = False
        for loc in self.locations(spec):
            idx = self.indexes.index_for(loc)
            if idx is not None and idx.folder_id(loc) is None:
                idx = None                          # a folder made after the index was built: read it now
            if idx is None:
                built_now = True
                name = name_of(loc)
                progress(f"Indexing {name}…")
                try:
                    idx = self.indexes.build(
                        loc, token, lambda st, name=name: progress(f"Indexing {name}… {st.entries:,} items"))
                except Cancelled:
                    return SearchStats(0, time.monotonic() - start, 0, built_now, False)
            elif self.indexes.is_stale(idx):
                self.indexes.refresh_in_background(idx.root, self._runner)
            plan.append((idx, loc))
        if token.cancelled:
            return SearchStats(0, time.monotonic() - start, 0, built_now, False)
        if matcher is not None:
            progress("Looking inside files…")
        found = 0
        checked = [0]
        truncated = False
        verify = not query.is_empty and not exact
        limit = max(1, spec.max_results)
        crew = Crew(CONTENT_WORKERS, "px-content")

        def matching() -> Iterator[List[FileEntry]]:
            for idx, loc in plan:
                for block, places in self._candidates(idx, loc, spec, patterns):
                    entries = idx.entries(block, places)
                    if verify:
                        entries = [e for e in entries if query.match(e)]
                    if matcher is None:
                        yield entries
                        continue
                    for k in range(0, len(entries), CONTENT_FILES):
                        yield self._with_content(entries[k:k + CONTENT_FILES], matcher, crew, token, checked)

        try:
            for entries in matching():
                truncated = found + len(entries) >= limit
                send(entries[:limit - found])
                found = min(limit, found + len(entries))
                if truncated or token.cancelled:
                    break
        finally:
            crew.close()
        return SearchStats(found, time.monotonic() - start, sum(idx.count for idx, _ in plan), built_now, truncated,
                           checked[0])

    # -- by tag: only what has one of them -------------------------------------------------
    def _run_tagged(self, spec: SearchSpec, names: Optional[List[str]], query, token: CancelToken,
                    send: Callable[[List[FileEntry]], None], start: float) -> SearchStats:
        having = [{p for n in group for p in self.tags.paths(n)} for group in (names, spec.tags) if group]
        paths = set.intersection(*having)
        places = None if spec.whole_computer else self.locations(spec)
        matcher = ContentMatcher(spec.content, spec.content_case, spec.content_regex, spec.content_whole_word,
                                 spec.content_max_mb * 1024 * 1024, spec.content_binary) if spec.content else None
        crew = Crew(1)
        found, checked = 0, [0]
        try:
            for path in sorted(paths):
                if token.cancelled or found >= spec.max_results:
                    break
                if places is not None and not any(is_inside(path, p) for p in places) or not self._vfs.connected(path):
                    continue
                try:
                    entry = self._vfs.resolve(path).stat(path)
                except OSError:
                    continue                                          # (gone, or its drive isn't here)
                if not spec.accepts(entry) or not query.match(entry):
                    continue
                if matcher is not None and not self._with_content([entry], matcher, crew, token, checked):
                    continue
                send([entry])
                found += 1
        finally:
            crew.close()
        return SearchStats(found, time.monotonic() - start, len(paths), False, found >= spec.max_results, checked[0])

    # -- the fast part: name scan + filters over the index -------------------------------
    def _candidates(self, idx: FileIndex, location: str, spec: SearchSpec, patterns: list
                    ) -> Iterator[Tuple[Block, Sequence[int]]]:
        """The entries that pass the name scan and every filter: (block, places in it)."""
        excluded = {n.lower() for n in spec.exclude}
        lo, hi = spec.size_min, spec.size_max
        files_only = spec.kind == "files" or lo is not None or hi is not None or bool(spec.extensions)
        # The index keeps whole seconds: compare in whole seconds too (12:00:00.4 is "12:00:00").
        after = None if spec.modified_after is None else math.floor(spec.modified_after)
        before = None if spec.modified_before is None else math.floor(spec.modified_before)
        exts = tuple("." + e.lower() for e in spec.extensions)
        hidden = idx.folders.hidden
        for block, places in idx.found(patterns, idx.within(location, spec.exclude)):
            parent, flags, size, mtime, name = block.parent, block.flags, block.size, block.mtime, block.names.get
            if files_only:
                places = [k for k in places if not flags[k] & DIR]
            if spec.kind == "folders":
                places = [k for k in places if flags[k] & DIR]
            if not spec.include_hidden:
                places = [k for k in places if not flags[k] & HIDDEN and not hidden[parent[k]]]
            if lo is not None:
                places = [k for k in places if size[k] >= lo]
            if hi is not None:
                places = [k for k in places if size[k] <= hi]
            if after is not None:
                places = [k for k in places if mtime[k] >= after]
            if before is not None:
                places = [k for k in places if mtime[k] <= before]
            if exts:
                places = [k for k in places if name(k, True).endswith(exts)]
            if excluded:                            # (such a folder itself, e.g. node_modules)
                places = [k for k in places if not (flags[k] & DIR and name(k, True) in excluded)]
            yield block, places

    # -- the slow part: looking inside files -------------------------------------------------
    def _with_content(self, entries: List[FileEntry], matcher: ContentMatcher, crew: Crew, token: CancelToken,
                      checked: list) -> List[FileEntry]:
        files = [e for e in entries if not e.is_dir]
        if not files:
            return []
        fs = self._vfs.resolve(files[0].path)
        if fs.is_local:
            check = lambda e: matcher.match_local(e.path, token)      # noqa: E731
        else:
            check = lambda e: matcher.match_stream(fs, e.path, e.size, token)  # noqa: E731
        out = []
        for e, snippet in zip(files, crew.map(lambda e: None if token.cancelled else check(e), files)):
            checked[0] += 1
            if snippet is not None:
                e.extra = {"snippet": str(snippet), "match": (getattr(snippet, "start", 0), getattr(snippet, "end", 0))}
                out.append(e)
        return out
