"""Stage 1 (identical files), Stage 2 (remuxed videos), Stage 3 (visually identical images)."""

from __future__ import annotations

import concurrent.futures
import logging
import multiprocessing
import os
import re
import sys
import threading
from collections import defaultdict
from collections.abc import Sequence
from concurrent.futures.process import BrokenProcessPool
import time
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime
from pathlib import Path

from send2trash import send2trash

from . import container, crops, trashview
from .image_utils import (JXL_SUPPORTED, STRICTNESS_PRESETS, Blurred, analyze_image,
                         aspect_ratio_close, coarse, coarse_apart, comparison_thumbnail,
                         difference_spot, has_copy_number, ignore_sigint,
                         rename_target, score_image, sha256_file)
from .front import (DecisionScreen, FoundScreen, HandledScreen, OverviewScreen, RemuxScreen, ask, banner, blank,
                    check_stop, confirm, dim, error, info, outcome, progress, serving, show, success, transient, warn)
from .i18n import mark, tr, trn
from .journal import Journal
from .ui import truncate
from .video import describe as describe_video
from .video import allow_runs as allow_video_runs
from .video import covering_copy, is_video, plays_alike, stream_hashes, tracks_identical, tracks_reordered
from .video import stop_all as stop_video_runs
from .video import probe as probe_video
from .video import tools_available as video_tools_available
from .viewer import open_image_viewer

log = logging.getLogger(__name__)

CHUNK = 8             # pictures a worker process gets at once
STOP_INTERVAL = 0.2   # seconds between two looks at whether the run was asked to stop


def quit_entry() -> tuple[str, str]:
    """The menu entry that leaves a run: a server doesn't end with it."""
    return ("q", tr("Stop and go back to settings")) if serving() else ("q", tr("Quit"))


class UserQuit(Exception):
    """Raised when the user quits mid-run, so the summary is still printed."""


@dataclass
class Stats:
    scanned: int = 0
    exact_deleted: int = 0
    remux_deleted: int = 0        # videos with the same stream in another container
    similar_deleted: int = 0
    groups_skipped: int = 0
    groups_ignored: int = 0       # marked "not duplicates"
    renamed: int = 0
    failed: int = 0
    space_saved: int = 0


class RunContext:
    """Services for one run: action log, file journal, saved session and the rename default."""

    def __init__(self, action_log=None, store=None, matching: dict | None = None,
                 created: str | None = None, rename: bool = True, dry: bool = False,
                 scanned: int = 0, journal: Journal | None = None):
        self.log = action_log
        self.journal = journal or Journal(None)
        self.store = store
        self.matching = matching or {}
        self.created = created or datetime.now().isoformat(timespec="seconds")
        self.rename = rename
        self.dry = dry            # a dry run: nothing was deleted, the session must say so
        self.scanned = scanned
        self.groups: list[Group] | None = None
        self.exact_groups: list[ExactGroup] = []   # kept for dry runs, to carry them out later
        self.index = 0
        self.finished = False
        self.ignores = None       # IgnoreList of pairs marked "not duplicates"
        self.planned: dict[Path, Path] = {}   # dry runs: renames a real run would make
        self.dropping: set[Path] = set()      # dry runs: files a real run would remove
        self.renamed: dict[Path, Path] = {}   # real runs: renames made (old -> new), for --groups
        self.now: dict[Path, Path | None] = {}   # real runs: what files became (None: removed), by first path
        self._first: dict[Path, Path] = {}       # a renamed file's present path -> its first one
        self.stats: Stats | None = None   # totals of the whole session, saved with it
        self.confirm: str | None = None   # Confirm as changed during stage 2, for the rest of the run
        self._last_save = 0.0
        self._pending = False     # a throttled save is still due

    def became(self, path: Path, new: Path | None) -> None:
        """Note a rename or removal (None). By the file's first path, because a kept
        "a (1).png" takes the name of the "a.png" removed before it."""
        first = self._first.pop(path, path)
        self.now[first] = new
        if new is not None:
            self._first[new] = first

    def record(self, kind: str, path: Path, kept: Path | None = None, detail: str = "") -> None:
        if self.log is not None:
            self.log.action(kind, path, kept, detail)

    def save(self, groups=None, index: int | None = None, finished: bool | None = None,
             throttle: bool = False) -> None:
        """Write the session. With *throttle*, at most once per second: used while
        groups are resolved automatically. Losing such a save is harmless, since a
        resumed session checks every file against the disk first."""
        if groups is not None:
            self.groups = groups
        if index is not None:
            self.index = index
        if finished is not None:
            self.finished = finished
        # Nothing is worth saving before the groups are known, except a finished dry run.
        if self.store is None or (self.groups is None and not self.finished):
            return
        now = time.monotonic()
        if throttle and now - self._last_save < 1.0:
            self._pending = True
            return
        self._pending, self._last_save = False, now
        self.store.save({
            "created": self.created, "matching": self.matching, "index": self.index,
            "dry_run": self.dry, "finished": self.finished, "scanned": self.scanned,
            "groups": [g.to_dict() for g in self.groups or []],
            # A real run removed its exact copies right away; a dry run still has to.
            "exact_groups": [e.to_dict() for e in self.exact_groups] if self.dry else [],
            "stats": asdict(self.stats) if self.stats is not None else None,
            "rename": self.rename,
        })

    def flush(self) -> None:
        """Write a throttled save that is still due (on quitting or interruption)."""
        if self._pending:
            self.save()

    @property
    def has_saved_session(self) -> bool:
        return self.store is not None and self.store.saved


def stats_from_session(data: dict, scanned: int) -> "Stats":
    """The running totals saved with a session (older sessions have none)."""
    saved = data.get("stats") or {}
    known = {f.name for f in fields(Stats)}
    stats = Stats(**{k: v for k, v in saved.items() if k in known and isinstance(v, int)})
    if not saved:
        stats.scanned = scanned
    return stats


def _popcount(x: int) -> int:
    return x.bit_count() if hasattr(x, "bit_count") else bin(x).count("1")


def format_size(size: float) -> str:
    if size < 1024:
        return f"{int(size)} B"
    for unit in ("KB", "MB", "GB"):
        size /= 1024.0
        if size < 1024:
            return f"{decimal(size, 1)} {unit}"
    return f"{decimal(size / 1024, 1)} TB"


def decimal(number: float, places: int) -> str:
    # Translators: the decimal mark, as in 1.5
    return f"{number:.{places}f}".replace(".", tr("."))


# What decided the limit: a strictness preset, max_pixel_diff, or the saved session.
PRESET_NAMES = mark({"strict": "strict", "normal": "normal", "loose": "loose", "custom": "custom",
                     "session": "session"})
# Which groups are asked about (the setting Confirm).
CONFIRM_OPTIONS = mark({"uncertain": "borderline only", "always": "every group", "never": "never"})
# While a run asks: the keys that make it ask less from there on, and the setting each stands for.
LESS = {"b": "uncertain", "a": "never"}


def resolve_limit(config: dict) -> tuple[int, str]:
    """Return (pixel difference limit, name of the preset or 'custom')."""
    if config["max_pixel_diff"] is not None:
        return int(config["max_pixel_diff"]), "custom"
    return STRICTNESS_PRESETS[config["strictness"]], config["strictness"]


# --- changing files ----------------------------------------------------------
def jxl_install_hint() -> list[str]:
    """How to add JPEG XL support to the Python keepbest runs on: a pipx install
    has its own environment, which a plain "pip install" doesn't reach."""
    parts = Path(sys.prefix).parts
    if "pipx" in parts and "venvs" in parts:
        command = f"pipx inject {Path(sys.prefix).name} pillow-jxl-plugin"
    else:
        command = f"{sys.executable} -m pip install pillow-jxl-plugin"
    version = f"{sys.version_info.major}.{sys.version_info.minor}"
    return [tr("JPEG XL needs the optional plugin: {command}", command=command),
            tr("If there is no ready-made package for Python {version} yet, pip builds it, which needs a C++ compiler "
               "and cmake, which an image-based system such as Fedora Silverblue doesn't have: the README's section "
               "on these systems shows how to build it in a toolbox.", version=version)
            if container.image_based_host() else
            tr("If there is no ready-made package for Python {version} yet, pip builds it, which needs a C++ compiler "
               "and cmake (Fedora: sudo dnf install gcc-c++ cmake).", version=version)]


def _same_file(a: Path, b: Path) -> bool:
    try:
        return a.samefile(b)
    except OSError:
        return False


def _same_entry(a: Path, b: Path) -> bool:
    """Whether two paths lead to one name in one folder, as when a folder is mounted in two
    places. Removing either removes the file; of a hard link, only the extra name goes."""
    return a.name == b.name and _same_file(a.parent, b.parent)


def execute_deletion(kept: dict, others: list[dict], delete_mode: str,
                     stats: Stats, kind: str, rel, ctx: RunContext, reason: str) -> int:
    """Remove *others*, keeping *kept* (each with path, size and mtime_ns as they were
    when compared). Returns how many were removed. A file that changed since, while its
    question was open, is another picture now: it isn't removed, nor anything for it."""
    keep, dry = kept["path"], delete_mode == "dry_run"
    if not keep.exists():  # never delete the last remaining copy
        error("  ! " + tr("Kept file vanished, nothing deleted: {path}", path=rel(keep)))
        stats.failed += 1
        return 0
    if not dry and not _stamp_matches(kept):
        error("  ! " + tr("Kept file changed since it was compared, nothing deleted: {path}", path=rel(keep)))
        stats.failed += 1
        return 0
    outcome("✓", tr("Kept"), "ok", rel(keep))

    removed = 0
    for other in others:
        path, size = other["path"], other["size"]
        hard_link = _same_file(keep, path)  # another name for the kept file: frees no space
        if hard_link:
            size = 0
        before = ctx.journal.file_state(path)  # the real size, also for a hard link
        try:
            if _same_entry(keep, path):
                raise OSError(mark("this is the kept file itself, in a folder that is there twice (mounted); left alone"))
            if not dry and path.exists() and not _stamp_matches(other):
                raise OSError(mark("changed since it was compared, left alone"))
            if delete_mode == "trash":
                if not (trashview.use_recycle_bin and trashview.into_recycle_bin(path)):
                    send2trash(path)
            elif delete_mode == "permanent":
                path.unlink()
            elif not dry:
                raise ValueError(f"unknown delete_mode {delete_mode!r}")
        except Exception as exc:
            ctx.record("FAILED", path, keep, f"{reason}; error: {exc}")
            stats.failed += 1
            error(f"  ! {tr('Failed'):<13} {rel(path)}: {tr(str(exc))}")
            continue
        # Recorded before it is shown: showing it can fail (a closed pipe), and the file is gone.
        if dry:
            ctx.dropping.add(path)
            outcome("○", tr("Would delete"), "note", rel(path))
        else:
            trashed = delete_mode == "trash"
            ctx.became(path, None)
            ctx.record("TRASHED" if trashed else "DELETED", path, keep, reason)
            ctx.journal.removed(path, before, delete_mode, keep, kind, hard_link)
            outcome("✗", tr("Trashed") if trashed else tr("Deleted"), "bad", rel(path))
        if hard_link:
            dim(" " * 18 + tr("(a hard link to {path}: only the extra name is removed, no space is freed)",
                              path=rel(keep)))
        removed += 1
        stats.space_saved += size
        if kind == "exact":
            stats.exact_deleted += 1
        elif kind == "remux":
            stats.remux_deleted += 1
        else:
            stats.similar_deleted += 1
    return removed


def rename_kept(keep: Path, group_paths: list[Path], delete_mode: str, stats: Stats,
                rel, ctx: RunContext) -> Path:
    """Remove the copy number from the kept file's name. Returns its (new) path."""
    target = rename_target(keep, group_paths)
    if target is None or not keep.exists():
        return keep
    if delete_mode == "dry_run":
        if keep in ctx.planned:  # already renamed by an earlier stage of this dry run
            return keep
        if target in ctx.planned.values():
            outcome("!", tr("Name taken"), "warn",
                    tr("another file would be renamed to {new}, {name} would keep its name",
                       new=target.name, name=keep.name))
        elif not _name_free(target, group_paths, ctx.dropping, ctx.planned):
            outcome("!", tr("Name taken"), "warn",
                    tr("{new} exists, {name} would keep its name", new=target.name, name=keep.name))
        else:
            outcome("○", tr("Would rename"), "note", f"{rel(keep)} → {target.name}")
            stats.renamed += 1
            ctx.planned[keep] = target
        return keep
    if target.exists() or target.is_symlink():  # a dangling symlink is in the way too
        outcome("!", tr("Not renamed"), "warn", tr("{name} already exists", name=target.name))
        return keep
    try:
        keep.rename(target)
    except OSError as exc:
        error("  ! " + tr("Rename failed {path}: {error}", path=rel(keep), error=exc))
        ctx.record("FAILED", keep, detail=f"rename to {target.name}; error: {exc}")
        stats.failed += 1
        return keep
    ctx.renamed[keep] = target
    ctx.became(keep, target)
    ctx.record("RENAMED", keep, detail=f"new name {target}")
    ctx.journal.renamed(keep, target, "copy_number")
    stats.renamed += 1
    outcome("✎", tr("Renamed"), "ok", f"{rel(keep)} → {target.name}")
    return target


def _name_free(target: Path, group_paths: list[Path], dropping: set[Path], planned: dict[Path, Path]) -> bool:
    """Whether a real run would find *target* free: no file has that name (a dangling
    symlink counts), or that file is removed by then (*dropping*, or a copy in the
    group itself), and no earlier rename (*planned*) takes it."""
    if target in planned.values():
        return False
    return not (target.exists() or target.is_symlink()) or target in group_paths or target in dropping


def replay_dry_run(exact_groups: list["ExactGroup"], groups: list["Group"],
                   rename: bool) -> tuple[set[Path], dict[Path, Path]]:
    """The files a dry run's decisions remove and the renames they make, taken in
    the order a real run makes them: Stage 1 and 2 groups, then Stage 3."""
    dropping, planned = set(), {}
    decided = [(e.paths, e.paths[0], rename) for e in exact_groups if e.status == "done"]
    decided += [(g.paths, g.images[g.kept or 0]["path"], g.rename) for g in groups if g.status == "done"]
    for paths, keep, renaming in decided:
        dropping.update(p for p in paths if p != keep)
        target = rename_target(keep, paths) if renaming else None
        # one file can be the keeper of a Stage 1 and a Stage 2 group: renamed once
        if target is not None and keep not in planned and _name_free(target, paths, dropping, planned):
            planned[keep] = target
    return dropping, planned


# --- Stage 1: identical files -------------------------------------------------
@dataclass
class ExactGroup:
    """Files with identical content; files[0] is kept. Each entry: path, size,
    mtime_ns, and for remuxes a 'streams' description.

    kind "exact": byte-identical files. kind "remux": videos whose video stream
    is identical, in different containers (tracks may differ).
    """
    files: list[dict]
    kind: str = "exact"
    status: str = "done"              # done | skipped (nobody decided on it)
    decision: str | None = "automatic"  # 'automatic' or 'user', for the log; None: unknown (old session)
    tracks: str = "same"              # remuxes: same | covered | playback | reordered | differ (see find_remuxes)
    ask: bool = False                 # --groups: copies in different folders, asked about

    @property
    def paths(self) -> list[Path]:
        return [f["path"] for f in self.files]

    def to_dict(self) -> dict:
        return {"kind": self.kind, "files": [{**f, "path": str(f["path"])} for f in self.files],
                "status": self.status, "decision": self.decision, "tracks": self.tracks}

    @classmethod
    def from_dict(cls, data: dict) -> "ExactGroup":
        return cls([{**f, "path": Path(f["path"])} for f in data["files"]], data.get("kind", "exact"),
                   status=data.get("status", "done"), decision=data.get("decision"),
                   tracks=data.get("tracks", "same"))


REMUX_REASON = "remux (same video stream, other container)"


def _reason(group: ExactGroup, how: str) -> str:
    if group.kind == "remux":
        return f"{REMUX_REASON}, {how}"
    return f"exact copy (identical bytes), {how}"


def _apply_exact(group: ExactGroup, number: int, total: int, config: dict, stats: Stats,
                 rel, ctx: RunContext, reason: str | None = None, shown: bool = True) -> Path:
    """Show one exact/remux group and remove its copies. Returns the kept file's path."""
    keep = group.paths[0]
    if shown:
        show("exact_heading", group=group, number=number, total=total)
        show("exact_table", group=group, rel=rel, dry=config["delete_mode"] == "dry_run")
    removed = execute_deletion(group.files[0], group.files[1:], config["delete_mode"], stats,
                               group.kind, rel, ctx, reason or _reason(group, "automatic"))
    if ctx.rename and removed:  # with every copy still there, "(1)" still tells them apart
        keep = rename_kept(keep, group.paths, config["delete_mode"], stats, rel, ctx)
    return keep


def _apart(paths: list[Path]) -> bool:
    return len({p.parent for p in paths}) > 1


def _within(copies: list[list[Path]], hints: list[list[Path]]) -> list[list[Path]]:
    """*copies*, lists of files with the same content, split so that only files which
    share a group of *hints* (``--groups``) stay together."""
    member = defaultdict(list)
    for n, hint in enumerate(hints):
        for path in hint:
            member[path].append(n)
    result = []
    for paths in copies:
        last, pairs = {}, []     # a group's file before this one: linked through the group
        for i, path in enumerate(paths):
            for n in member[path]:
                if n in last:
                    pairs.append((last[n], i))
                last[n] = i
        parts = _components(len(paths), pairs)
        linked = {i for part in parts for i in part}
        result += [[paths[i] for i in part] for part in parts] + [[p] for i, p in enumerate(paths) if i not in linked]
    return result


def _asked_later(path: Path, config: dict, stages: set[str]) -> bool:
    """Whether stage 2 or 3 compares *path*, so that it asks about its copies: none does for
    animations, files with several pictures, unreadable ones and stages switched off."""
    if is_video(path):
        return "2" in stages and video_tools_available() and probe_video(path) is not None
    if "3" not in stages:
        return False
    meta = analyze_image(path, config["hash_size"], config["format_ranks"])
    return not meta.get("error") and not meta["animated"] and meta["frames"] == 1


def find_exact_duplicates(files: list[Path], config: dict, stats: Stats, rel, ctx: RunContext,
                          hints: list[list[Path]] | None = None, ask: bool = False,
                          stages: set[str] = frozenset("123")) -> tuple[list[Path], list[ExactGroup]]:
    """Returns (files left for the next stages, the exact groups found). With *hints*
    (``--groups``), only files in the same group count; with *ask* too, copies in
    different folders are left for the next of the *stages*, which ask about them,
    or are asked about here when none of those would."""
    banner(tr("Stage 1 · Identical files"), step="1")

    by_size = defaultdict(list)
    with progress(tr("Reading file sizes"), len(files), tr("Only files of the same size can be identical.")) as bar:
        for f in files:
            bar.now(rel(f))
            try:
                by_size[f.stat().st_size].append(f)
            except OSError as exc:
                error(tr("Cannot read {path}: {error}", path=rel(f), error=exc))
            bar.advance()

    # Only files sharing a size can be identical, so most files are never read.
    remaining = [grp[0] for grp in by_size.values() if len(grp) == 1]
    to_hash = [(f, size) for size, grp in by_size.items() if len(grp) > 1 for f in grp]
    by_hash = defaultdict(list)
    with progress(tr("Hashing same-size files"), sum(size for _, size in to_hash), size=True,
                  about=trn("{n} file has the same size as another one. Reading them whole shows which are identical.",
                            "{n} files have the same size as another one. Reading them whole shows which are identical.",
                            len(to_hash))) as bar:
        for n, (f, left) in enumerate(to_hash, 1):
            bar.now(_nth(n, len(to_hash), rel(f)))

            def read(size: int) -> None:
                nonlocal left
                check_stop()
                size = min(size, left)      # it can have grown since
                left -= size
                bar.advance(size)
            try:
                by_hash[sha256_file(f, read=read)].append(f)
            except OSError as exc:
                error(tr("Cannot read {path}: {error}", path=rel(f), error=exc))
            bar.advance(left)

    copies = list(by_hash.values())
    apart: list[list[Path]] = []       # copies in different folders to ask about here
    if hints is not None:
        copies = _within(copies, hints)
        if ask:
            apart = [paths for paths in copies if _apart(paths)]
            later = _threaded(lambda paths: _asked_later(paths[0], config, stages), apart,
                              min(8, os.cpu_count() or 4), tr("Looking at groups"), name=lambda paths: rel(paths[0]))
            if any(later):
                dim(tr("Identical files in different folders may be there on purpose: they are not removed here, the "
                       "next stages ask."))
            apart = [paths for paths, asked in zip(apart, later) if not asked]
            folders = defaultdict(list)
            for n, paths in enumerate(copies):
                for path in paths:
                    folders[n, path.parent].append(path)
            copies = list(folders.values())

    def exact_group(paths: list[Path]) -> ExactGroup | None:
        """The files as a group, the one to keep first; None when fewer than two can be read."""
        stats_by_path = {}
        for p in paths:
            try:
                stats_by_path[p] = p.stat()
            except OSError as exc:  # gone or unreadable since it was hashed
                error(tr("Cannot read {path}: {error}", path=rel(p), error=exc))
        if len(stats_by_path) < 2:
            return None
        # Keep a name without "(1)" if there is one (in a dry run: would have none by now), otherwise the oldest copy.
        ordered = sorted(stats_by_path, key=lambda p: (has_copy_number(ctx.planned.get(p, p)),
                                                       stats_by_path[p].st_mtime, str(p)))
        return ExactGroup([{"path": p, "size": stats_by_path[p].st_size, "mtime_ns": stats_by_path[p].st_mtime_ns}
                           for p in ordered], ask=_apart(ordered) and ask)

    groups: list[ExactGroup] = []
    for paths in copies:
        if len(paths) == 1:
            remaining.append(paths[0])
            continue
        group = exact_group(paths)
        if group is None:
            remaining.extend(p for p in paths if p.exists())
        else:
            groups.append(group)

    if not groups and not apart:
        dim(tr("No exact duplicates found."))
    total = len(groups) + len(apart)
    now = {}        # a file that was removed or renamed -> the one that is there for it
    for number, group in enumerate(groups, 1):
        check_stop()
        kept = _apply_exact(group, number, total, config, stats, rel, ctx)
        now.update(dict.fromkeys(group.paths, kept))
        remaining.append(kept)
    first = len(groups)
    for number, paths in enumerate(apart, 1):
        check_stop()
        group = exact_group(list(dict.fromkeys(now.get(p, p) for p in paths)))
        if group is None:
            continue
        kept = _decide_remux(group, first + number, total, config, "always", stats, rel, ctx,
                             lambda: (number, len(apart)))
        if kept is not None:
            remaining = [p for p in remaining if p not in group.paths] + [kept]
        groups.append(group)

    return sorted(remaining), groups


def _fate(delete_mode: str, others: int) -> str:
    """What happens to the files of a group that aren't kept."""
    if delete_mode == "dry_run":
        return trn("delete the other {n} (dry run)", "delete the other {n} (dry run)", others)
    if delete_mode == "permanent":
        return trn("permanently delete the other {n}", "permanently delete the other {n}", others)
    return trn("move the other {n} to the trash", "move the other {n} to the trash", others)


def permanent_question(files: int) -> str:
    return trn("Permanently delete {n} file? This cannot be undone.",
               "Permanently delete {n} files? This cannot be undone.", files)


def _less_entries(*keys: str) -> list[tuple[str, list[tuple[str, str]]]]:
    """The menu section with these keys of LESS; none without a key."""
    labels = {"b": tr("From now on, ask about borderline groups only"), "a": tr("From now on, don't ask any more")}
    return [(tr("Confirm"), [(key, labels[key]) for key in keys])] if keys else []


def _agree_less(mode: str, groups: list, config: dict, left_alone: bool = False) -> bool:
    """Before a run asks less: what it then does to *groups* without asking. A dry
    run changes nothing, so it isn't asked about. *left_alone*: crops are skipped."""
    permanent = config["delete_mode"] == "permanent"
    if groups and config["delete_mode"] != "dry_run":
        count = trn("{n} group", "{n} groups", len(groups))
        files = trn("{n} file", "{n} files", sum(len(g.paths) - 1 for g in groups))
        text = (tr("Without asking from now on: {groups}, {files} deleted for good.", groups=count, files=files)
                if permanent else
                tr("Without asking from now on: {groups}, {files} to the trash.", groups=count, files=files))
        borderline = sum(isinstance(g, Group) and g.borderline for g in groups)
        if borderline:
            text += " " + tr("Borderline groups among them: {n}.", n=borderline)
        if left_alone:
            text += " " + tr("Cropped or changed copies are left alone.")
        if not confirm(text + " " + tr("Go on?"), default=not permanent, tone="danger" if permanent else "warn"):
            return False
    info(tr("Confirm is now set to: {choice}. You still decide on the groups you have already seen.",
            choice=tr(CONFIRM_OPTIONS[mode])))
    return True


def _remux_decision(group: ExactGroup, place, config: dict, rel, ask_less=None) -> int | None:
    """Ask which file of a remux group, or of identical files in different folders, to
    keep. Returns its index, or None to skip. *place*(): its (number, total) among the
    groups asked about. *ask_less*: offered as LESS's "b"; returns
    whether it was done."""
    count = len(group.files)
    others = "1" if count == 2 else f"1-{count - 1}"
    while True:
        number, total = place()
        choice = ask(RemuxScreen(
            prompt=(tr("Remux {number}/{total} action: ", number=number, total=total) if group.kind == "remux"
                    else tr("Group {position} action: ", position=f"{number}/{total}")),
            primary=tr("Keep ▶ #0 {name}, {fate}", name=truncate(rel(group.paths[0]), 40, keep_end=True),
                       fate=_fate(config["delete_mode"], count - 1)),
            menu=[(tr("Resolve"), [(others, tr("Keep that file instead")), ("s", tr("Skip, keep all files"))]),
                  *_less_entries(*(["b"] if ask_less else [])), (tr("Navigate"), [quit_entry()])],
            group=group, number=number, total=total, rel=rel))
        if choice == "q":
            raise UserQuit
        if choice == "s":
            dim(tr("Skipped - all files kept."))
            return None
        if choice == "b" and ask_less:
            if ask_less():
                ask_less = None
            continue
        keep_index = 0 if choice == "" else int(choice) if choice.isdigit() else None
        if keep_index is None or not 0 <= keep_index < count:
            warn(tr("Unknown option."))
            continue
        if keep_index != 0:
            blank()
            show("exact_table", group=group, rel=rel, keep_index=keep_index, dry=config["delete_mode"] == "dry_run")
        if config["delete_mode"] == "permanent" and not confirm(
                permanent_question(count - 1), tone="danger"):
            info(tr("Nothing deleted."))
            continue
        return keep_index


def _nth(n: int, total: int, name: str) -> str:
    """What a counter of bytes is at."""
    return tr("File {n} of {total}: {name}", n=n, total=total, name=name)


def _result(future, bar=None):
    """The future's result. Waiting for it notices a stop on the page, and *bar* shows what it is."""
    while not future.done():
        check_stop()
        if bar is not None:
            bar.refresh()
        concurrent.futures.wait([future], timeout=STOP_INTERVAL)
    return future.result()


def _threaded(fn, items: list, workers: int, label: str, about: str = "", name=str, size=None) -> list:
    """fn over items in threads, with a progress bar that shows the *name* of the one it waits
    for, and counts their *size* instead of the items where that is given. On Ctrl+C, SIGTERM or Quit the
    running ffprobe/ffmpeg are stopped and queued work is dropped, so the program
    ends at once instead of waiting until every file in progress is read to the end."""
    if not items:
        return []
    pool = concurrent.futures.ThreadPoolExecutor(workers)
    results = []
    try:
        with progress(label, sum(map(size, items)) if size else len(items), about, size is not None) as bar:
            futures = [pool.submit(fn, item) for item in items]
            for n, (item, future) in enumerate(zip(items, futures), 1):
                bar.now(_nth(n, len(items), name(item)) if size else name(item))
                results.append(_result(future, bar))
                bar.advance(size(item) if size else 1)
    except BaseException:
        stop_video_runs()
        pool.shutdown(wait=False, cancel_futures=True)
        raise
    pool.shutdown()
    return results


def _durations_close(a: float, b: float) -> bool:
    """Within 1 s, or 1 % of the longer one (the same for both files of a pair)."""
    return abs(a - b) <= max(1.0, max(a, b) * 0.01)


def remux_candidates(metas: list[dict]) -> list[dict]:
    """Videos another video could be a remux of: same codec and resolution, nearly
    the same duration. Only these get the (slow) stream hash."""
    buckets = defaultdict(list)
    for meta in metas:
        buckets[(meta["codec"], meta["width"], meta["height"])].append(meta)
    candidates = []
    for bucket in buckets.values():
        bucket.sort(key=lambda m: m["duration"])
        for i, meta in enumerate(bucket):
            neighbours = bucket[max(0, i - 1):i] + bucket[i + 1:i + 2]
            if any(_durations_close(meta["duration"], n["duration"]) for n in neighbours):
                candidates.append(meta)
    return candidates


def find_remuxes(files: list[Path], config: dict, confirm_mode: str, stats: Stats, rel,
                 ctx: RunContext, hints: list[list[Path]] | None = None) -> tuple[list[Path], list[ExactGroup]]:
    """Find videos whose video stream is identical in different containers.

    ffprobe reads only the headers; the stream hash (which reads the whole file,
    without decoding) is computed only for videos that another video could
    match: same codec and resolution, nearly the same duration. With *hints*
    (``--groups``), only videos in the same group count, and copies in different
    folders are asked about.
    Returns (files left, the remux groups carried out)."""
    videos = [f for f in files if is_video(f)]
    if len(videos) < 2:
        return files, []
    banner(tr("Stage 2 · Remuxed videos"), step="2")
    if not video_tools_available():
        warn(tr("ffmpeg/ffprobe not found - remuxed videos can't be detected (identical copies still are)."))
        return files, []

    workers = min(8, os.cpu_count() or 4)
    allow_video_runs()
    metas = _threaded(probe_video, videos, workers, tr("Reading video details"),
                      tr("Only videos of the same format, resolution and length are compared further."), rel)
    unreadable = [v for v, m in zip(videos, metas) if m is None]
    if unreadable:
        warn(trn("{n} video could not be read and was left out of the remux check.",
                 "{n} videos could not be read and were left out of the remux check.", len(unreadable)))
    metas = [m for m in metas if m is not None]

    candidates = remux_candidates(metas)

    by_hash = defaultdict(list)
    for meta, hashes in zip(candidates, _threaded(
            stream_hashes, candidates, min(4, workers), tr("Hashing video streams"),
            trn("{n} video could be the same as another one. Reading its picture and sound shows whether it is.",
                "{n} videos could be the same as another one. Reading their picture and sound shows which are.",
                len(candidates)),
            lambda meta: rel(meta["path"]), lambda meta: meta["size"])):
        if hashes is None:
            warn(tr("Could not read the video stream of {path}; left out.", path=rel(meta['path'])))
        else:
            digest, meta["tracks"] = hashes
            by_hash[(meta["codec"], digest)].append(meta)

    same = list(by_hash.values())
    if hints is not None:
        by_path = {m["path"]: m for g in same for m in g}
        same = [[by_path[p] for p in paths] for paths in _within([[m["path"] for m in g] for g in same], hints)]
    # The name a dry run's Stage 1 would give a file decides, as in a real run.
    found = [sorted(g, key=lambda m: (-len(m.get("extra_videos", [])), -len(m["audio"]), -len(m["subtitles"]),
                                      -len(m.get("data", [])), has_copy_number(ctx.planned.get(m["path"], m["path"])),
                                      m["mtime_ns"], str(m["path"])))
             for g in same if len(g) > 1]
    found.sort(key=lambda g: str(g[0]["path"]).lower())
    if not found:
        dim(tr("No remuxed videos found."))
        return files, []

    in_groups = {m["path"] for g in found for m in g}
    remaining = [f for f in files if f not in in_groups]
    groups: list[ExactGroup] = []
    for members in found:
        # Only byte-identical tracks in the same order count as the same; otherwise
        # recommend a file that contains every track of the others, if there is one.
        covering = covering_copy(members)
        if tracks_identical(members):
            tracks = "same"
        elif covering is not None:
            tracks = "covered"
            members.insert(0, members.pop(covering))
        else:
            tracks = "reordered" if tracks_reordered(members) else "differ"
        if tracks in ("same", "covered") and not plays_alike(members):
            tracks = "playback"
        group = ExactGroup([{"path": m["path"], "size": m["size"], "mtime_ns": m["mtime_ns"],
                             "streams": describe_video(m)} for m in members], kind="remux", tracks=tracks)
        group.ask = hints is not None and _apart(group.paths)
        groups.append(group)  # skipped ones too: a dry run carried out says it left them alone

    def place() -> tuple[int, int]:
        mode = ctx.confirm or confirm_mode
        before = sum(g.status == "skipped" or g.decision == "user" for g in groups[:number - 1])
        return before + 1, before + 1 + sum(_asks_remux(g, mode) for g in groups[number:])

    def ask_less() -> bool:
        clear = [g for g in groups[number:] if g.tracks == "same" and not g.ask]
        if _agree_less("uncertain", clear, config):
            ctx.confirm = "uncertain"
            return True
        return False

    for number, group in enumerate(groups, 1):
        check_stop()
        mode = ctx.confirm or confirm_mode
        kept = _decide_remux(group, number, len(groups), config, mode, stats, rel, ctx, place,
                             ask_less if mode == "always" else None)
        if kept is None:
            remaining.extend(group.paths)
        else:
            remaining.append(kept)
    return sorted(remaining), groups


def _asks_remux(group: ExactGroup, confirm_mode: str) -> bool:
    return confirm_mode == "always" or (confirm_mode == "uncertain" and (group.ask or group.tracks != "same"))


def _decide_remux(group: ExactGroup, number: int, total: int, config: dict, confirm_mode: str,
                  stats: Stats, rel, ctx: RunContext, place, ask_less=None) -> Path | None:
    """Resolve one remux (or exact) group, asking as *confirm_mode* says. *number* and *total*
    count every group, *place* those asked about (_remux_decision). Returns the kept file's (new) path, or None when the group was skipped or left alone."""
    if confirm_mode == "never" and group.tracks in ("differ", "reordered", "playback"):
        # Nobody is asked, and any choice would lose a track, change the default one
        # or lose a correction: leave the files alone.
        show("exact_heading", group=group, number=number, total=total, tracks=True)
        show("exact_table", group=group, rel=rel, keep_index=None, dry=config["delete_mode"] == "dry_run")
        if group.tracks == "reordered":
            warn("  " + tr("Left alone: the files have the same tracks in another order (another default language or "
                    "sound). Run without --auto to choose."))
        elif group.tracks == "playback":
            warn("  " + tr("Left alone: the files have the same video but play differently (rotated, sound shifted, or "
                    "another default sound track). Run without --auto to choose."))
        else:
            warn("  " + tr("Left alone: the files have other tracks (sound, subtitles, ...) and none contains all of "
                    "them. Run without --auto to choose."))
        group.status = "skipped"
        stats.groups_skipped += 1
        return None
    ask = _asks_remux(group, confirm_mode)
    keep_index = _remux_decision(group, place, config, rel, ask_less) if ask else 0
    if keep_index is None:
        group.status = "skipped"
        stats.groups_skipped += 1
        return None
    if keep_index:
        group.files.insert(0, group.files.pop(keep_index))
    how = "automatic" if not ask else ("confirmed by user" if keep_index == 0 else "chosen by user")
    group.status, group.decision = "done", "user" if ask else "automatic"
    return _apply_exact(group, number, total, config, stats, rel, ctx, reason=_reason(group, how), shown=not ask)


# --- Stage 3: finding groups -------------------------------------------------
# "spot": where the image differs most from the group's #0 (left, top, size as
# fractions; image_utils.difference_spot), for the page. Older sessions have none.
# "place": in a similar group, the image's (left, top, width, height) in #0's frame
# (crops.py): within 0 to 1 it shows a part of #0, beyond it more; None: the same part.
_SAVED_FIELDS = ("width", "height", "resolution", "format", "format_rank", "lossless", "lossless_rank",
                 "bpp", "age", "size", "mtime_ns", "numbered", "frames", "spot", "place")


@dataclass
class Group:
    images: list[dict]            # images[0] is the recommended keeper
    diffs: list[int | None]       # difference of each image to images[0]
    limit: int
    borderline_above: float
    status: str = "pending"       # pending | skipped | done | ignored ("not duplicates") | over (_settle_shared)
    kept: int | None = None
    removed: int = 0
    rename: bool = True           # strip "(1)" from the kept file's name
    decision: str | None = None   # 'automatic' or 'user', for the log
    undo: dict | None = None      # dry runs: the group before its decision, to decide again
    failed: int = 0               # failures of attempts that removed nothing, in the totals until it is done
    similar: bool = False         # crops or strongly changed copies of #0 (find_similar): always asked about
    ask: bool = False             # --groups: copies in different folders, asked about
    away: list[tuple[dict, int | None]] = field(default_factory=list)   # dry runs: see _settle_shared

    @property
    def worst(self) -> int:
        return max(d for d in self.diffs if d is not None)

    @property
    def borderline(self) -> bool:
        return self.similar or self.ask or self.worst > self.borderline_above

    @property
    def paths(self) -> list[Path]:
        return [m["path"] for m in self.images]

    @property
    def is_open(self) -> bool:
        """Still waiting for a decision (not resolved, not marked "not duplicates")."""
        return self.status in ("pending", "skipped")

    def to_dict(self) -> dict:
        undo = None
        if self.undo is not None:
            undo = {**self.undo, "images": [_image_to_dict(m) for m in self.undo["images"]]}
        return {
            "images": [_image_to_dict(m) for m in self.images],
            "diffs": self.diffs, "limit": self.limit, "borderline_above": self.borderline_above,
            "status": self.status, "kept": self.kept, "removed": self.removed, "rename": self.rename,
            "decision": self.decision, "undo": undo, "failed": self.failed, "similar": self.similar,
            "away": [[_image_to_dict(m), d] for m, d in self.away],
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Group":
        undo = data.get("undo")
        if undo is not None:
            undo = {**undo, "images": [_image_from_dict(m) for m in undo["images"]]}
        return cls(images=[_image_from_dict(m) for m in data["images"]], diffs=list(data["diffs"]),
                   limit=data["limit"], borderline_above=data["borderline_above"], status=data["status"],
                   kept=data.get("kept"), removed=data.get("removed", 0), rename=data.get("rename", True),
                   decision=data.get("decision"), undo=undo, failed=data.get("failed", 0),
                   similar=data.get("similar", False),
                   away=[(_image_from_dict(m), d) for m, d in data.get("away", [])])


def _image_to_dict(meta: dict) -> dict:
    return {"path": str(meta["path"]), **{k: meta.get(k) for k in _SAVED_FIELDS}}


def _image_from_dict(data: dict) -> dict:
    return {**data, "path": Path(data["path"])}


def _snapshot(group: Group) -> dict:
    """The group's images and scores as they are now, for undoing a decision."""
    return {"images": [dict(m) for m in group.images], "diffs": list(group.diffs), "rename": group.rename}


def undo_decision(group: Group, stats: Stats, ctx: RunContext | None = None) -> None:
    """Take back a dry run's decision: the group is open again, with the images it
    had before (also those a chosen keeper had taken out), and the totals no
    longer count it, nor *ctx* its removals and rename."""
    undo = group.undo
    if ctx is not None:
        kept = group.kept or 0
        ctx.dropping.difference_update(m["path"] for i, m in enumerate(group.images) if i != kept)
        if undo["stats"].get("renamed"):
            ctx.planned.pop(group.images[kept]["path"], None)
    for name, amount in undo["stats"].items():
        setattr(stats, name, getattr(stats, name) - amount)
    group.images = [dict(m) for m in undo["images"]]
    group.diffs = list(undo["diffs"])
    group.rename = undo.get("rename", group.rename)
    group.status, group.kept, group.removed, group.decision, group.undo = "pending", None, 0, None, None


def _candidate_pairs(hashes: list[int], n_bits: int, max_dist: int) -> set[tuple[int, int]]:
    """All index pairs with Hamming distance <= max_dist.

    Uses multi-index hashing (split the hash into max_dist+1 chunks; any pair
    within max_dist agrees exactly on at least one chunk) when the chunks are
    big enough to be selective, otherwise compares every pair directly.
    """
    k = max_dist + 1
    width = n_bits // k
    n = len(hashes)
    about = tr("Each picture's fingerprint is compared with all others.")
    if width < 6:
        pairs = set()
        # Row i compares n-1-i pairs: taking the rows from both ends in turn makes
        # every two rows the same work, so the counter moves at an even pace.
        order = [r for i in range((n + 1) // 2) for r in dict.fromkeys((i, n - 1 - i))]
        with progress(tr("Finding candidates"), n, about) as bar:
            for i in order:
                h = hashes[i]
                pairs.update((i, j) for j in range(i + 1, n) if _popcount(h ^ hashes[j]) <= max_dist)
                bar.advance()
        return pairs
    pairs, checked = set(), set()
    with progress(tr("Finding candidates"), k, about) as bar:
        for c in range(k):
            start = c * width
            w = width if c < k - 1 else n_bits - start
            mask = (1 << w) - 1
            buckets = defaultdict(list)
            for idx, h in enumerate(hashes):
                buckets[(h >> start) & mask].append(idx)
            for members in buckets.values():
                for a in range(len(members)):
                    check_stop()
                    for b in range(a + 1, len(members)):
                        pair = (members[a], members[b])
                        if pair in checked:
                            continue
                        checked.add(pair)
                        if _popcount(hashes[pair[0]] ^ hashes[pair[1]]) <= max_dist:
                            pairs.add(pair)
            bar.advance()
    return pairs


def _components(n: int, pairs) -> list[list[int]]:
    parent = list(range(n))

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for a, b in pairs:
        parent[find(a)] = find(b)
    comps = defaultdict(list)
    for i in range(n):
        comps[find(i)].append(i)
    return [c for c in comps.values() if len(c) > 1]


def _safe_thumbnail(path: Path, size: int):
    try:
        return comparison_thumbnail(path, size)
    except Exception:
        return None


_stopped = None              # in a worker process: set when the run was stopped


def _start_worker(stopped) -> None:
    global _stopped
    _stopped = stopped
    ignore_sigint()


def _chunk(fn, items: list, extra: tuple) -> list:
    """fn over a few items in one worker process; after a stop, none of those left."""
    return [fn(item, *extra) for item in items if not _stopped.value]


class _Workers:
    """Worker processes. When one dies (out of memory, a crash in a decoder), Python
    gives up the whole pool with all queued work: restart() makes a new one."""

    def __init__(self) -> None:
        # Those this process may use (a container can be limited); Python before 3.13 can't tell.
        available = getattr(os, "process_cpu_count", os.cpu_count)()
        self.count = min(available or 4, 61)        # 61: the most Windows takes
        # Without a lock, as an Event has: a process killed while it holds that one (Python ends the
        # others when one dies) would leave every later look at it waiting for ever.
        self._stopped = multiprocessing.Value("b", 0, lock=False)
        self._start()

    def _start(self) -> None:
        # Workers ignore Ctrl+C; the main process cancels queued work so an
        # interrupt stops at once instead of finishing every pending image.
        self._pool = concurrent.futures.ProcessPoolExecutor(self.count, initializer=_start_worker,
                                                            initargs=(self._stopped,))
        self.submit, self.shutdown = self._pool.submit, self._pool.shutdown

    def restart(self) -> None:
        self.shutdown(wait=False, cancel_futures=True)
        self._start()

    def stop(self) -> None:
        """End with the picture each process is at. shutdown() alone leaves them all they
        were handed: a minute's work for big pictures on a slow computer. Never by killing
        them: one killed while it hands over a result leaves this process waiting for the rest."""
        self._stopped.value = 1
        self.shutdown(wait=False, cancel_futures=True)


def _parallel(workers: _Workers, fn, items: list, label: str, *extra, lost=lambda item: None,
              about: str = "", name=str) -> list:
    """fn over items in the worker processes; the results in order. The progress bar shows the
    *name* of the first of those it waits for. When a process
    dies, the pictures being worked on are taken again one at a time, and *lost*(item)
    is the result of one whose process dies then too; the others go on as before."""
    results = {}
    chunks = [items[i:i + CHUNK] for i in range(0, len(items), CHUNK)]
    waiting = list(range(len(chunks)))
    with progress(label, len(items), about) as bar:
        while waiting:
            futures = {}
            try:
                for n in waiting:
                    futures[n] = workers.submit(_chunk, fn, chunks[n], extra)
            except BrokenProcessPool:
                pass
            for n, future in futures.items():
                bar.now(name(chunks[n][0]))
                try:
                    results[n] = _result(future, bar)
                except BrokenProcessPool:
                    continue
                for _ in chunks[n]:
                    bar.advance()
            waiting = [n for n in waiting if n not in results]
            if not waiting:
                break
            workers.restart()
            # Work is handed out in order, so what a process had is among the first ones.
            suspects, waiting = waiting[:workers.count], waiting[workers.count:]
            for n in suspects:
                results[n] = []
                for item in chunks[n]:
                    bar.now(name(item))
                    try:
                        results[n].append(_result(workers.submit(fn, item, *extra), bar))
                    except BrokenProcessPool:
                        workers.restart()
                        results[n].append(lost(item))
                    bar.advance()
    return [result for n in range(len(chunks)) for result in results[n]]


def _unreadable(path: Path) -> dict:
    """analyze_image's result for a picture whose worker process dies."""
    return {"path": path, "error": mark("reading it ended the process (out of memory, or a damaged file)")}


def drop_ignored(groups: list[Group], ignores) -> tuple[list[Group], int]:
    """Leave out images marked "not duplicates" of their group's recommended image.
    Returns (remaining groups, images left out)."""
    if ignores is None or not ignores.enabled or not len(ignores):
        return groups, 0
    kept, hidden = [], 0
    for group in groups:
        if not group.is_open:
            kept.append(group)
            continue
        pairs = [(m, d) for m, d in zip(group.images[1:], group.diffs[1:])
                 if not ignores.contains(group.images[0], m)]
        hidden += len(group.images) - 1 - len(pairs)
        if pairs:
            group.images = [group.images[0]] + [m for m, _ in pairs]
            group.diffs = [None] + [d for _, d in pairs]
            kept.append(group)
    return kept, hidden


def report_ignored(hidden: int, groups: list[Group]) -> None:
    if hidden:
        remaining = sum(g.is_open for g in groups)
        dim(tr("{images}, {groups} (--no-ignore shows them again).",
               images=trn("{n} image you marked as not a duplicate was left out",
                          "{n} images you marked as not duplicates were left out", hidden),
               groups=trn("{n} group remains", "{n} groups remain", remaining)))


COARSE_LOAD = 32             # --groups: the size pictures are loaded at for the pre-check


def hint_pairs(metas: list[dict], hints: list[list[Path]]) -> set[tuple[int, int]]:
    """Every pair of images that share a group of *hints* (``--groups``): those are
    the candidates instead of the hash's, and each is compared pixel by pixel."""
    index = {m["path"]: i for i, m in enumerate(metas)}
    pairs = set()
    for hint in hints:
        members = sorted({index[p] for p in hint if p in index})
        pairs.update((a, b) for n, a in enumerate(members) for b in members[n + 1:])
    return pairs


def find_groups(files: list[Path], config: dict, rel, ignores=None,
                planned: dict[Path, Path] | None = None,
                hints: list[list[Path]] | None = None, left: list[dict] | None = None) -> tuple[list[Group], int]:
    """Group visually identical images around the best one of each cluster.

    Images marked "not duplicates" of an anchor (*ignores*) stay out of its group
    and are compared with the rest again, so two copies of each other are still
    found next to a better image they were both marked against. *planned*: the
    names a dry run's Stage 1 would give files, which rank like in a real run.
    *hints* (``--groups``): only images in the same group are compared, every
    such pair by its pixels, without the hash as a filter first. *left* gets the
    images no group would remove, for find_similar.
    Returns (groups, images left out of every group by such a mark)."""
    limit, _ = resolve_limit(config)
    borderline_above = limit * float(config["uncertain_ratio"])
    hash_size = config["hash_size"]
    max_hash = config["hash_max_distance"]

    workers = _Workers()
    try:
        results = _parallel(workers, analyze_image, files, tr("Analyzing images"),
                            hash_size, config["format_ranks"], config["prefer_jxl"], lost=_unreadable, name=rel,
                            about=tr("Each picture is opened for its size, its format and a fingerprint of what it "
                                     "shows."))

        for r in results:
            if planned and "error" not in r and r["path"] in planned:
                r["numbered"] = has_copy_number(planned[r["path"]])
        failed = [r for r in results if "error" in r]
        animated = [r for r in results if "error" not in r and r["animated"]]
        metas = [r for r in results if "error" not in r and not r["animated"]]
        if failed:
            warn(trn("{n} file could not be decoded and was skipped:",
                     "{n} files could not be decoded and were skipped:", len(failed)))
            for r in failed[:10]:
                dim(f"  • {rel(r['path'])}: {tr(r['error'])}")
            if len(failed) > 10:
                dim("  • " + tr("... and {n} more", n=len(failed) - 10))
            if any(r["path"].suffix.lower() == ".jxl" for r in failed) and not JXL_SUPPORTED:
                for line in jxl_install_hint():
                    warn("  " + line)
        if animated:
            dim(trn("{n} animated image skipped (only exact duplicates are handled for those).",
                    "{n} animated images skipped (only exact duplicates are handled for those).", len(animated)))

        if hints is None:
            pairs = _candidate_pairs([m["hash"] for m in metas], 2 * hash_size * hash_size, max_hash)
        else:
            # every pair of a group, but not those whose pictures, averaged down,
            # already differ by more than the limit allows (coarse_apart): loaded
            # small first, so only pictures with a pair left are loaded in full
            pairs = hint_pairs(metas, hints)
            seen = sorted({i for pair in pairs for i in pair})
            small = _parallel(workers, _safe_thumbnail, [metas[i]["path"] for i in seen], tr("Looking at groups"),
                              COARSE_LOAD, name=rel, about=tr("A small version of each picture rules out clear "
                                                              "differences."))
            rough = {i: coarse(t) for i, t in zip(seen, small)}
            pairs = {(a, b) for a, b in pairs if not coarse_apart(rough[a], rough[b], limit)}
        components = _components(len(metas), pairs)
        involved = sorted({i for comp in components for i in comp})

        thumbs = {}
        if involved:
            paths = [metas[i]["path"] for i in involved]
            for i, t in zip(involved, _parallel(workers, _safe_thumbnail, paths,
                                                 tr("Loading pictures"), config["compare_size"], name=rel,
                                                 about=trn("{n} picture looks like another one and is loaded to be "
                                                           "compared closely.",
                                                           "{n} pictures look like another one and are loaded to be "
                                                           "compared closely.", len(paths)))):
                if t is not None:
                    thumbs[i] = t
    except BaseException:
        workers.stop()
        raise
    workers.shutdown(wait=True)

    # The counter counts candidate pairs: each one the anchor is compared with
    # (or skips), then those of the images that leave with its group.
    near = defaultdict(set)
    for a, b in pairs:
        if a in thumbs and b in thumbs:
            near[a].add(b)
            near[b].add(a)
    counted, stop = threading.Lock(), threading.Event()

    def count(amount=1):
        with counted:
            bar.advance(amount)

    def compare(anchor, i, blurred):
        """(score, spot) of image *i* against the anchor; None once stopped."""
        if stop.is_set():
            return None
        diff, spot = difference_spot(thumbs[anchor], thumbs[i], blurred)
        log.debug("%s vs %s: hash distance %d, pixel diff %d", metas[anchor]["path"].name, metas[i]["path"].name,
                  _popcount(metas[anchor]["hash"] ^ metas[i]["hash"]), diff)
        count()
        return diff, spot

    def settle(comp):
        """Group one cluster around its best images in turn: (groups, images kept
        out by a mark). Clusters share no image, so they are settled in parallel,
        and a big cluster's anchor is compared with the others in parallel too."""
        found, marked, blurred = [], set(), Blurred()
        candidate = (lambda a, i: i in near[a]) if hints is not None else (
            lambda a, i: _popcount(metas[a]["hash"] ^ metas[i]["hash"]) <= max_hash)
        comp = [i for i in comp if i in thumbs]
        comp.sort(key=lambda i: score_image(metas[i]), reverse=True)
        while len(comp) > 1:
            anchor, rest = comp[0], comp[1:]
            candidates = []
            for i in rest:
                if ignores is not None and ignores.contains(metas[anchor], metas[i]):
                    marked.add(i)
                elif metas[i].get("frames", 1) > 1:
                    # Several pictures in one file (MPO, multi-page TIFF): the others
                    # may hold something the anchor lacks, so it is only ever kept.
                    pass
                # Every deleted image is checked directly against the image that is
                # KEPT, so A~B and B~C can never chain into deleting a C unlike A.
                elif (candidate(anchor, i)
                      and aspect_ratio_close(metas[anchor], metas[i], config["max_aspect_diff"])):
                    candidates.append(i)
            with counted:
                bar.now(rel(metas[anchor]["path"]))
            count(len(near[anchor].intersection(rest)) - len(candidates))   # those not compared
            spread = inner.map if len(candidates) >= 8 else map
            scores = list(spread(compare, [anchor] * len(candidates), candidates, [blurred] * len(candidates)))
            if stop.is_set():
                return found, marked
            members = [(i, diff) for i, (diff, _) in zip(candidates, scores) if diff <= limit]
            gone = {i for i, _ in members}
            leftover = [i for i in rest if i not in gone]
            blurred.forget(thumbs[anchor])
            if members:
                for i, (diff, spot) in zip(candidates, scores):
                    if i in gone:
                        metas[i]["spot"] = spot  # where it differs most from the anchor
                metas[anchor]["spot"] = None
                found.append(Group(
                    images=[metas[anchor]] + [metas[i] for i, _ in members],
                    diffs=[None] + [d for _, d in members],
                    limit=limit,
                    borderline_above=borderline_above,
                ))
                left = set(leftover)
                for i in gone:
                    blurred.forget(thumbs[i])
                count(sum(len(near[i] & left) for i in gone) + sum(len(near[i] & gone) for i in gone) // 2)
            comp = leftover
        return found, marked

    groups: list[Group] = []
    marked_out = set()   # kept out of a group by a mark
    with progress(tr("Comparing pixels"), sum(map(len, near.values())) // 2,
                  tr("Each possible pair is compared point by point. This decides what is a duplicate.")) as bar:
        pool = concurrent.futures.ThreadPoolExecutor(os.cpu_count())
        inner = concurrent.futures.ThreadPoolExecutor(os.cpu_count())
        try:
            # the largest first, so a big cluster doesn't start last; taken as they
            # end, so an error or interrupt in any of them stops the others at once
            futures = [pool.submit(settle, comp) for comp in sorted(components, key=len, reverse=True)]
            for future in concurrent.futures.as_completed(futures):
                found, marked = future.result()
                groups += found
                marked_out |= marked
        except BaseException:
            stop.set()   # the threads end at their next comparison
            raise
        finally:
            pool.shutdown(cancel_futures=True)
            inner.shutdown(cancel_futures=True)

    # Stable, predictable order: by the keeper's path.
    groups.sort(key=lambda g: str(g.images[0]["path"]).lower())
    info(" · ".join([trn("Analyzed {n} image", "Analyzed {n} images", len(metas)),
                     trn("{n} candidate pair", "{n} candidate pairs", len(pairs)),
                     trn("{n} duplicate group", "{n} duplicate groups", len(groups))]))
    grouped = {id(m) for g in groups for m in g.images}
    if left is not None:
        removed = {id(m) for g in groups for m in g.images[1:]}
        left += [m for m in metas if id(m) not in removed]
    return groups, sum(1 for i in marked_out if id(metas[i]) not in grouped)


def find_similar(images: list[dict], config: dict, rel, ignores=None,
                 hints: list[list[Path]] | None = None) -> list[Group]:
    """Group pictures that show a part of another one, or the same one changed more
    than the limit allows, around the one that shows most. *images* are those the
    normal groups keep or don't have, so a picture can be in a normal group (as the
    one to keep) and in one of these; _settle_shared keeps them in step. Every
    picture is compared with its group's #0, pixel by pixel."""
    images = [m for m in images if m.get("search")]
    if len(images) < 2:
        return []
    limit = resolve_limit(config)[0] + crops.MARGIN
    pairs = None if hints is None else hint_pairs(images, hints)

    def wanted(a: int, b: int) -> bool:
        return ((pairs is None or (min(a, b), max(a, b)) in pairs)
                and not (ignores is not None and ignores.contains(images[a], images[b])))

    searched, shapes = [m["search"] for m in images], [m["width"] / m["height"] for m in images]
    with progress(tr("Looking for cropped copies"), crops.search_steps(len(images)),
                  tr("Does a picture show a part of another one? Parts of many sizes are compared with the whole "
                     "pictures.")) as bar:
        found = crops.search(searched, shapes, wanted, bar.advance)
    with progress(tr("Fitting cropped copies"), len(found),
                  tr("Possible parts are moved and scaled until they fit.")) as bar:
        found = crops.refine(searched, shapes, found, bar.advance)
    if not found:
        return []
    workers = _Workers()
    try:
        results = _parallel(workers, crops.compare, [(images[a], images[b], box) for a, b, _, box in found],
                            tr("Comparing cropped copies"), config["compare_size"], limit, config["max_aspect_diff"],
                            about=tr("Each part that fits is compared point by point with its place in the whole "
                                     "picture."), name=lambda task: rel(task[1]["path"]))
    except BaseException:
        workers.stop()
        raise
    workers.shutdown(wait=True)

    # {the picture that shows more, or the better one where both show the same: {the other one: result}}
    shows = defaultdict(dict)
    for (a, b, _, _), result in zip(found, results):
        if result is None:
            continue
        if result[2] is None and crops.part_is_better(images[a], images[b], None):
            a, b = b, a
        if b not in shows[a] or result[0] < shows[a][b][0]:
            shows[a][b] = result
    parts = {b for others in shows.values() for b in others}
    groups, used = [], set()

    def beside(a: int, b: int) -> bool:
        """Whether *b* can be in a group around *a*: compared now, where the search didn't."""
        if b not in shows[a] and wanted(a, b):
            result = crops.match(images[a], images[b], config["compare_size"], limit, config["max_aspect_diff"])
            if result is not None:
                shows[a][b] = result
        return b in shows[a]

    for a in sorted(shows, key=lambda i: (i not in parts, score_image(images[i])), reverse=True):
        others = sorted((b for b in shows[a] if b not in used), key=lambda i: score_image(images[i]), reverse=True)
        if a in used or not others:
            continue
        # A better picture without a narrow edge becomes #0, unless the group would lose one of the others.
        for b in [b for b in others if crops.part_is_better(images[a], images[b], shows[a][b][2])]:
            shows[b][a] = crops.turned(shows[a][b])
            if all(beside(b, c) for c in others if c != b):
                a, others = b, sorted((c for c in shows[b] if c not in used), key=lambda i: score_image(images[i]),
                                      reverse=True)
                break
        used.update([a, *others])
        members = [{**images[b], "spot": shows[a][b][1], "place": shows[a][b][2]} for b in others]
        groups.append(Group(images=[{**images[a], "spot": None, "place": None}, *members],
                            diffs=[None] + [shows[a][b][0] for b in others], limit=limit,
                            borderline_above=limit * float(config["uncertain_ratio"]), similar=True))
    groups.sort(key=lambda g: str(g.images[0]["path"]).lower())
    return groups


# --- Stage 3: presenting and resolving groups --------------------------------
def _how(automatic: bool, keep_index: int) -> str:
    if automatic:
        return "automatic"
    return "confirmed by user" if keep_index == 0 else f"user kept #{keep_index}"


def _match(group: Group) -> str:
    """For the log: what kind of match a group is."""
    return "similar picture" if group.similar else "visual match"


def _resolve(group: Group, keep_index: int, config: dict, stats: Stats, rel,
             ctx: RunContext, automatic: bool, reason: str | None = None,
             before: dict | None = None) -> None:
    """Carry out a decision. In a dry run, the group as it was *before* (default:
    as it is now) and what the decision added to the totals are kept, so it can
    be undone (undo_decision)."""
    dry = config["delete_mode"] == "dry_run"
    if dry:
        before = before or _snapshot(group)
        totals = asdict(stats)
    keep = group.images[keep_index]["path"]
    others = [m for i, m in enumerate(group.images) if i != keep_index]
    group.decision = "automatic" if automatic else "user"
    if reason is None:
        reason = f"{_match(group)} (worst diff {group.worst}/{group.limit}), {_how(automatic, keep_index)}"
    failed_before = stats.failed
    group.removed = execute_deletion(group.images[keep_index], others, config["delete_mode"], stats, "similar",
                                     rel, ctx, reason)
    if not group.removed and not dry:
        # Nothing could be removed: the group stays open, so a resumed session can
        # try again, and the kept file keeps its "(1)" while the copies are there.
        group.decision = None
        group.failed += stats.failed - failed_before
        if group.status == "done":  # carrying out a dry run's decision
            group.status = "pending"
        warn("  " + tr("Nothing was removed - the group stays open."))
        return
    if group.rename:
        name = rename_kept(keep, group.paths, config["delete_mode"], stats, rel, ctx)
        group.images[keep_index]["path"] = name
        if name != keep:   # another group can have the picture too: a normal one and a similar one
            for meta in (m for g in ctx.groups or [] if g is not group for m in g.images):
                if meta["path"] == keep:
                    meta["path"] = name
    group.kept = keep_index
    group.status = "done"
    stats.failed -= group.failed   # what couldn't be removed before is kept now, or was tried again
    group.failed = 0
    if dry:
        added = {name: value - totals[name] for name, value in asdict(stats).items() if value != totals[name]}
        group.undo = {**before, "stats": added}
    else:  # files are really gone: nothing to undo
        group.undo = None


def _settle_shared(group: Group, ctx: RunContext) -> None:
    """Take out of an open group what another group's decision removed: a picture can
    be in a normal group and in a similar one. Without its #0, or with nothing beside
    it, nothing is left to decide (status "over"). A dry run's decisions can change,
    so there the pictures wait in *away*."""
    def gone(meta: dict) -> bool:
        return meta["path"] in ctx.dropping if ctx.dry else not _stamp_matches(meta)

    members = list(zip(group.images, group.diffs))
    if ctx.dry:
        members += group.away
    here = [(m, d) for m, d in members if not gone(m)]
    if len(here) > 1 and here[0][0] is group.images[0]:
        group.images, group.diffs = [m for m, _ in here], [d for _, d in here]
        if ctx.dry:
            group.away = [(m, d) for m, d in members if gone(m)]
    else:
        group.status = "over"


def _reopen_shared(group: Group, groups: list[Group], stats: Stats, ctx: RunContext) -> None:
    """A dry run's decision on *group* was taken back: those on similar groups with one
    of its pictures followed from it, so they are open again too."""
    paths = set(group.paths)
    for other in groups:
        if other is group or not (other.similar or group.similar):
            continue
        if other.status == "over" and not paths.isdisjoint([*other.paths, *(m["path"] for m, _ in other.away)]):
            other.status = "pending"
        elif (other.similar and other.status == "done" and other.undo is not None
              and not paths.isdisjoint([*other.paths, *(m["path"] for m, _ in other.away)])):
            undo_decision(other, stats, ctx)


def regroup_around(group: Group, keep_index: int, config: dict) -> list[tuple[dict, int | None]] | None:
    """Make image *keep_index* the group's keeper (#0), comparing every other image
    with it afresh: so far they were only compared with the recommended image, and
    two images that are each close to it can still differ from each other by twice
    the limit. Images above the limit leave the group and stay on disk.

    Returns the images taken out with their new score (None: could not be
    compared), or None, leaving the group unchanged, if no image is close enough."""
    keeper = group.images[keep_index]
    size = config["compare_size"]
    anchor = None if group.similar else _safe_thumbnail(keeper["path"], size)
    close, far = [], []
    for i, meta in enumerate(group.images):
        if i == keep_index:
            continue
        if (meta.get("frames") or 1) > 1:
            far.append((meta, "frames", None))
            continue
        score = spot = None
        if group.similar:
            score, spot, meta["place"] = (crops.match(keeper, meta, size, group.limit, config["max_aspect_diff"])
                                          or (None, None, meta.get("place")))
        elif anchor is not None and aspect_ratio_close(keeper, meta, config["max_aspect_diff"]):
            thumb = _safe_thumbnail(meta["path"], size)
            if thumb is not None:
                score, spot = difference_spot(anchor, thumb)
        (close if score is not None and score <= group.limit else far).append((meta, score, spot))
    if not close:
        return None
    for meta, _, spot in close:
        meta["spot"] = spot
    keeper["spot"] = None
    if group.similar:
        keeper["place"] = None
    group.images = [keeper] + [m for m, _, _ in close]
    group.diffs = [None] + [d for _, d, _ in close]
    return [(m, score) for m, score, _ in far]


def _far_text(score, limit: int) -> str:
    """Why regroup_around left an image out of the group."""
    if score == "frames":
        return tr("holds several pictures, only ever kept")
    return tr("no match") if score is None else tr("differs by {score} > {limit}", score=score, limit=limit)


def _keep_description(group: Group, delete_mode: str, rel) -> str:
    """Text for the Enter line: which file stays, its new name, what happens to the rest."""
    others = len(group.images) - 1
    keep = group.images[0]["path"]
    name, fate = truncate(rel(keep), 34, keep_end=True), _fate(delete_mode, others)
    target = rename_target(keep, group.paths) if group.rename else None
    if target is not None:
        return tr("Keep ▶ #0 {name} as {new}, {fate}", name=name, new=truncate(target.name, 24, keep_end=True), fate=fate)
    return tr("Keep ▶ #0 {name}, {fate}", name=name, fate=fate)


def _decision_screen(group: Group, where: dict, config: dict, stats: Stats, rel, ctx: RunContext,
                     preset=None, less: Sequence[str] = ()) -> str:
    """Full screen for one group. Returns 'next', 'prev', 'overview' or a value of LESS,
    whose keys *less* are offered. *where*: the screen's place, number and total. *preset*: the answer chosen on the group's handled
    screen (a file's path to keep, or "s"), carried out without asking."""
    while True:
        # Always show the group again: messages in between push it away, and the
        # options are useless without it.
        count = len(group.images)
        others = "1" if count == 2 else f"1-{count - 1}"
        renamable = any(rename_target(p, group.paths) for p in group.paths)
        resolve = [(others, tr("Keep that image instead")), ("s", tr("Skip, keep all files")),
                   ("i", tr("Not duplicates of #0 - don't show them together again"))]
        if count > 2:
            resolve.append((f"i1-i{count - 1}", tr("Only that image is not a duplicate")))
            resolve.append(("i0", tr("Only #0 is different: compare the others with each other")))
        if renamable:
            resolve.append(("n", tr("Remove \"(1)\" from kept name: on") if group.rename else
                            tr("Remove \"(1)\" from kept name: off")))
        number = next((n for n, m in enumerate(group.images) if m["path"] == preset), None)
        choice = "s" if preset == "s" else None if number is None else str(number) if number else ""
        preset = None
        if choice is None:
            # A server has no viewer apps; the page shows the pictures itself.
            compare = [] if serving() else [(tr("Compare"), [("v", tr("Open images in viewer"))])]
            choice = ask(DecisionScreen(
                prompt=tr("Group {position} action: ", position=_position(**where)),
                primary=_keep_description(group, config["delete_mode"], rel),
                menu=[(tr("Resolve"), resolve), *compare, *_less_entries(*less),
                      (tr("Navigate"), [("p", tr("Previous open group")), ("t", tr("Groups overview")), quit_entry()])],
                group=group, rel=rel, **where))

        if choice == "s":
            if group.status == "pending":
                group.status = "skipped"
                stats.groups_skipped += 1
            dim(tr("Skipped - all files kept."))
            return "next"
        if choice == "q":
            raise UserQuit
        if choice == "p":
            return "prev"
        if choice == "t":
            return "overview"
        if choice in less:
            return LESS[choice]
        if choice == "i":
            for meta in group.images[1:]:
                ctx.ignores.add(group.images[0], meta)
            if group.status == "skipped":
                stats.groups_skipped -= 1
            group.status = "ignored"
            stats.groups_ignored += 1
            dim(tr("Marked as not duplicates of #0 - they won't be shown together again."))
            return "next"
        if choice == "i0" and count > 2:
            for meta in group.images[1:]:
                ctx.ignores.add(group.images[0], meta)
            dim(tr("Marked #0 {path} as not a duplicate of the others.", path=rel(group.images[0]['path'])))
            del group.images[0], group.diffs[0]
            group.away = []     # compared with the old #0 only: they must not come back beside the new one
            with transient(tr("Comparing the other images with each other...")):
                far = regroup_around(group, 0, config)
            if far is None:
                if group.status == "skipped":
                    stats.groups_skipped -= 1
                group.status = "ignored"
                stats.groups_ignored += 1
                dim(tr("The other images are not close enough to each other - nothing left to decide here."))
                return "next"
            for meta, score in far:
                shown = _far_text(score, group.limit)
                warn("  " + tr("Kept, not a duplicate of the new #0: {path} ({shown})", path=rel(meta['path']), shown=shown))
            ctx.save()
            continue
        single = re.fullmatch(r"i(\d+)", choice)
        if single:
            number = int(single[1])
            if not 1 <= number < count:
                warn(tr("Choose an image from 1 to {last}.", last=count - 1))
                continue
            ctx.ignores.add(group.images[0], group.images[number])
            dim(tr("Marked #{number} {path} as not a duplicate.", number=number,
                   path=rel(group.images[number]['path'])))
            del group.images[number], group.diffs[number]
            if len(group.images) == 1:
                if group.status == "skipped":
                    stats.groups_skipped -= 1
                group.status = "ignored"
                stats.groups_ignored += 1
                return "next"
            ctx.save()
            continue
        if choice == "n" and renamable:
            group.rename = not group.rename
            ctx.save()
            continue
        if choice == "v":
            used = open_image_viewer(group.paths, config["viewer"])
            if used:
                dim(trn("Opened {n} image with {app}.", "Opened {n} images with {app}.", count, app=used))
            continue

        # Enter keeps the recommendation.
        keep_index = 0 if choice == "" else int(choice) if choice.isdigit() else None
        if keep_index is None or not 0 <= keep_index < count:
            warn(tr("Unknown option."))
            continue

        reason = None
        before = _snapshot(group)  # with every image, also those a chosen keeper takes out
        if keep_index != 0:
            chosen = keep_index
            with transient(tr("Comparing the other images with #{chosen}...", chosen=chosen)):
                far = regroup_around(group, chosen, config)
            if far is None:
                warn(tr("No other image is close enough to #{chosen} (limit {limit}) - nothing would be removed. "
                        "Keep another image or skip the group.", chosen=chosen, limit=group.limit))
                continue
            keep_index = 0
            blank()
            show("group_table", group=group, rel=rel, dry=config["delete_mode"] == "dry_run")  # the new selection, numbered afresh, before acting on it
            for meta, score in far:
                shown = _far_text(score, group.limit)
                warn("  " + tr("Kept, not a duplicate of #{chosen}: {path} ({shown})", chosen=chosen,
                        path=rel(meta['path']), shown=shown))
            reason = (f"{_match(group)} (worst diff {group.worst}/{group.limit} to the chosen image), "
                      f"user kept #{chosen}")
            ctx.save()
        if config["delete_mode"] == "permanent" and not confirm(
                permanent_question(len(group.images) - 1), tone="danger"):
            info(tr("Nothing deleted."))
            if reason is not None:  # another keeper regrouped it: back to the group as found
                group.images = [dict(m) for m in before["images"]]
                group.diffs = list(before["diffs"])
                group.rename = before["rename"]
                ctx.save()
            continue
        was_skipped = group.status == "skipped"
        _resolve(group, keep_index, config, stats, rel, ctx, automatic=False, reason=reason, before=before)
        if was_skipped and group.status == "done":
            stats.groups_skipped -= 1
        return "next"


def _position(place: tuple[int, int] | None, number: int, total: int) -> str:
    return "{}/{}".format(*(place or (number, total)))


def _handled_screen(group: Group, where: dict, rel, back: bool = False):
    """A resolved or "not duplicates" group. Returns 'next', 'prev', 'overview', or
    for a dry run's decision 'undo', or ('change', answer): keep another file
    (its path) or skip the group ("s") instead, carried out after the undo."""
    can_undo = group.status == "done" and group.undo is not None
    if group.status == "ignored":
        note = "\n" + tr("Marked as not duplicates - all files were kept. Delete .keepbest_ignore.json in the "
                         "scanned folder to be asked about such pairs again.")
    elif group.status == "over":
        note = "\n" + tr("Nothing left to decide: a picture of this group was removed or changed meanwhile.")
    else:
        kept = rel(group.images[group.kept or 0]["path"])
        if can_undo:
            note = "\n" + trn("Already decided in this dry run: keep {kept}, {n} file would be removed. "
                              "Keep another file, or skip the group, to change it.",
                              "Already decided in this dry run: keep {kept}, {n} files would be removed. "
                              "Keep another file, or skip the group, to change it.", group.removed, kept=kept)
        else:
            note = "\n" + trn("Already handled: kept {kept}, {n} file removed.",
                              "Already handled: kept {kept}, {n} files removed.", group.removed, kept=kept)
    menu = [(tr("Navigate"), [("p", tr("Previous open group")), ("t", tr("Groups overview")), quit_entry()])]
    count = len(group.images)
    if can_undo:
        menu.insert(0, (tr("Change"), [(f"0-{count - 1}", tr("Keep that file instead")),
                                       ("s", tr("Skip instead, keep all files")),
                                       ("u", tr("Undo this decision and choose again"))]))
    screen = HandledScreen(prompt=tr("Group {position} action: ", position=_position(**where)),
                           primary=tr("Back to the overview") if back else tr("Continue"), menu=menu,
                           group=group, rel=rel, note=note, **where)
    again = False
    while True:
        choice = ask(screen, again)
        again = True
        if choice == "q":
            raise UserQuit
        if choice == "u" and can_undo:
            return "undo"
        if can_undo and choice == "s":
            return "change", "s"
        if can_undo and choice.isdigit() and int(choice) < count:
            if int(choice) == (group.kept or 0):
                dim(tr("That file is the one kept already."))
                continue
            return "change", group.images[int(choice)]["path"]
        if choice in ("", "p", "t"):
            return {"p": "prev", "t": "overview"}.get(choice, "next")
        warn(tr("Unknown option."))


def _look_first(groups: list[Group], clear: list[int], config: dict) -> bool:
    """Asked once before a real run removes the *clear* groups by itself: whether
    to look at the groups in the overview first."""
    choice = ask(FoundScreen(
        prompt=tr("Action: "), primary=tr("Continue"),
        menu=[(tr("Navigate"), [("t", tr("Groups overview")), quit_entry()])],
        clear=len(clear), borderline=sum(g.status == "pending" for g in groups) - len(clear),
        files=sum(len(groups[i].images) - 1 for i in clear), mode=config["delete_mode"]))
    if choice == "q":
        raise UserQuit
    return choice == "t"


def _overview(groups: list[Group], current: int | None, rel, clear: int = 0,
              less: Sequence[str] = (), unasked: Sequence[int] = ()) -> tuple[int | str | None, bool]:
    """Tree-style list of all groups. Returns (a group index, None to finish, or a value
    of LESS, whose keys *less* are offered; whether that group was opened from the list,
    rather than continued with). *clear*: how many groups continuing decides without asking;
    *unasked*: the open groups nobody is asked about."""
    if current is None:
        primary = tr("Finish and show summary")
    else:
        primary = tr("Continue with group {number}", number=current + 1)
        if clear:
            primary = trn("Continue with group {number} ({n} group without asking)",
                          "Continue with group {number} ({n} groups without asking)", clear, number=current + 1)
    while True:
        choice = ask(OverviewScreen(
            prompt=tr("Action: "), primary=primary,
            menu=[*_less_entries(*less),
                  (tr("Navigate"), [(f"1-{len(groups)}", tr("Jump to group")), quit_entry()])],
            groups=groups, current=current, rel=rel, unasked=frozenset(unasked)))
        if choice == "":
            return current, False
        if choice == "q":
            raise UserQuit
        if choice in less:
            return LESS[choice], False
        if choice.isdigit() and 1 <= int(choice) <= len(groups):
            return int(choice) - 1, True
        warn(tr("Unknown option."))


def _next_open(groups: list[Group], after: int) -> int | None:
    """The first group not asked about yet after *after*, else the first one before
    it (skipped groups are open too, but the walk doesn't go back to them)."""
    order = list(range(after + 1, len(groups))) + list(range(after))
    return next((i for i in order if groups[i].status == "pending"), None)


def review_groups(groups: list[Group], config: dict, confirm_mode: str, stats: Stats, rel,
                  ctx: RunContext, start: int = 0, overview_first: bool = False) -> bool:
    """Walk through the groups.

    Groups that need no confirmation are resolved as the walk reaches them, in a
    real run only after one question (_look_first); the others get a full screen,
    and so does every group opened from the overview. The log and the overview number the
    complete list ([3/12]); a screen first says which of the groups asked about it is. The session is saved before every screen
    and after every decision; while groups are resolved automatically, at
    most once per second.
    Returns True when the user wants to keep the saved session.
    """
    total = len(groups)
    index = start
    revisit = start > 0    # arrived via overview/prev/resume: show handled groups too
    interactive = False    # at least one decision screen was shown
    tried = set()          # resolved without asking: not again in this walk if nothing could be removed
    asked = set()          # shown to decide on, or undone: never resolved automatically (again)
    preset = None          # a changed decision's new answer, for the decision screen
    opened = False         # the group was opened from the overview: back there once it is done
    shared = any(g.similar for g in groups)   # groups can have a picture in common
    ctx.groups = groups
    finished = False       # "Finish" was chosen in the overview: don't show it again at the end

    def needs_prompt(i: int, mode: str | None = None) -> bool:
        mode = mode or confirm_mode
        return (mode == "always" or (mode == "uncertain" and groups[i].borderline)
                or i in asked or i in tried)   # failed without asking: ask now

    def not_asked(mode: str | None = None) -> list[int]:
        return [i for i, g in enumerate(groups) if g.status == "pending" and not needs_prompt(i, mode)]

    def clear_groups(mode: str | None = None) -> list[int]:
        return [i for i in not_asked(mode) if not groups[i].similar]   # those are skipped then, not decided

    def where(i: int) -> dict:
        """Group *i*'s number, and its place among those that were asked about or will be."""
        def counts(n: int) -> bool:
            status = groups[n].status
            if status == "pending":
                return needs_prompt(n)
            if status == "skipped":     # with "never", the similar ones are skipped without asking
                return needs_prompt(n) or confirm_mode != "never"
            return n in asked if status == "over" else status == "ignored" or groups[n].decision == "user"
        counted = [n for n in range(total) if counts(n)]
        return {"place": (counted.index(i) + 1, len(counted)) if i in counted else None, "number": i + 1, "total": total}

    def less() -> list[str]:
        """The keys of LESS that would spare a question."""
        keys, most = [], len(not_asked())
        for key, mode in LESS.items():
            if len(not_asked(mode)) > most:
                keys.append(key)
                most = len(not_asked(mode))
        return keys

    def ask_less(mode: str) -> None:
        nonlocal confirm_mode
        clear = clear_groups(mode)
        if _agree_less(mode, [groups[i] for i in clear], config, left_alone=len(clear) < len(not_asked(mode))):
            confirm_mode = mode

    def overview(current: int | None) -> tuple[int | None, bool]:
        while True:
            choice, was_opened = _overview(groups, current, rel, len(clear_groups()), less(), not_asked())
            if not isinstance(choice, str):
                return choice, was_opened
            ask_less(choice)
            if current is None:   # at the end: there is something to go on with again
                current = next(iter(not_asked()), None)

    if not overview_first and confirm_mode == "uncertain" and not ctx.dry and clear_groups():
        ctx.save(groups, index)
        overview_first = _look_first(groups, clear_groups(), config)
    elif not overview_first and confirm_mode != "never" and not_asked():   # otherwise that question says it
        unasked = len(not_asked())
        info(tr("{asked}, {unasked}.",
                asked=trn("You are asked about {n} group", "You are asked about {n} groups",
                          sum(g.status == "pending" for g in groups) - unasked),
                unasked=trn("{n} is settled without asking", "{n} are settled without asking", unasked)))
    if overview_first:     # an opened dry run, or asked for: the groups as a list first
        choice, opened = overview(_next_open(groups, -1))
        index, revisit, interactive = (total, True, True) if choice is None else (choice, True, True)
        finished = choice is None

    while True:
        if index >= total:
            ctx.save(groups, total - 1)
            # Passed over (resumed or opened further down): the clear ones always, the
            # others only when nothing was asked since; else the overview shows them.
            first = next((i for i, g in enumerate(groups) if g.status == "pending" and i not in tried
                          and not (interactive and needs_prompt(i))), None)
            if first is not None and not finished:
                index, revisit = first, False
                continue
            if interactive and not finished:
                success("\n" + tr("Reached the last group."))
                choice, opened = overview(None)
                if choice is not None:
                    index, revisit = choice, True
                    continue
            if ctx.dry:  # a dry run's session is always kept, to carry it out later
                return True
            left = sum(g.is_open for g in groups)
            if left and ctx.store is not None:
                return confirm(trn("Keep the saved session to come back to the {n} open group later?",
                                   "Keep the saved session to come back to the {n} open groups later?", left))
            return False

        group = groups[index]

        if shared and group.is_open and (group.similar or group.status == "skipped"):
            paths = set(group.paths)
            first = next((i for i, g in enumerate(groups) if g.status == "pending" and not g.similar
                          and not paths.isdisjoint(g.paths)), None)
            if group.similar and first is not None:   # opened from the overview: the other group's decision can change this one
                info(tr("Group {first} comes first: it has copies of a picture in group {number}.", first=first + 1,
                        number=index + 1))
                index = first
                continue
            was_skipped = group.status == "skipped"
            _settle_shared(group, ctx)
            if group.status == "over":
                stats.groups_skipped -= was_skipped
                ctx.save(groups, index)
                if not opened:   # only shown to whoever opens it
                    index, revisit = index + 1, False
                    continue
            elif (group.similar and group.status == "pending" and confirm_mode == "never"   # a resumed one, or asking less
                  and not opened and not needs_prompt(index)):
                group.status = "skipped"
                stats.groups_skipped += 1
                index, revisit = index + 1, False
                continue

        if group.status == "skipped" and index in asked and not revisit:   # in this walk: not again
            index += 1
            continue
        if not group.is_open:
            if not revisit:
                index += 1
                continue
            ctx.save(groups, index)
            navigation = _handled_screen(group, where(index), rel, back=opened)
        elif group.status == "pending" and not opened and not needs_prompt(index):
            try:
                check_stop()
            except KeyboardInterrupt:   # perhaps before the first save: don't lose the groups found
                ctx.save(groups, index)
                raise
            show("group_line", group=group, position=f"{index + 1}/{total}")
            show("group_table", group=group, rel=rel, dry=config["delete_mode"] == "dry_run")
            _resolve(group, 0, config, stats, rel, ctx, automatic=True)
            tried.add(index)
            index, revisit = index + 1, False   # from the overview it was True: the next ones may be done
            ctx.save(groups, min(index, total - 1), throttle=True)
            continue
        else:
            interactive = True
            asked.add(index)
            ctx.save(groups, index)
            navigation = _decision_screen(group, where(index), config, stats, rel, ctx, preset, less())
            preset = None

        revisit = False
        if isinstance(navigation, tuple):   # changed on its handled screen: undo, then the new answer
            _reopen_shared(group, groups, stats, ctx)
            undo_decision(group, stats, ctx)
            asked.add(index)
            preset = navigation[1]
            ctx.save(groups, index)
            revisit = True
        elif navigation == "undo":
            _reopen_shared(group, groups, stats, ctx)
            undo_decision(group, stats, ctx)
            asked.add(index)
            ctx.save(groups, index)
            info(tr("Decision undone - choose again."))
            revisit = True
        elif navigation == "next" and opened:   # back to the list it was opened from
            choice, opened = overview(_next_open(groups, index))
            index, revisit, finished = (total, True, True) if choice is None else (choice, True, False)
        elif navigation == "next":
            index += 1
        elif navigation == "prev":
            earlier = [i for i in range(index) if groups[i].is_open]
            if earlier:
                index, revisit = earlier[-1], True
                asked.add(index)   # shown, also when it is a clear one
            else:
                warn(tr("No earlier open group."))
                revisit = True
        elif navigation in LESS.values():
            ask_less(navigation)
            revisit = True
        elif navigation == "overview":
            choice, opened = overview(index)
            index, revisit = (index if choice is None else choice), True


def find_similar_images(files: list[Path], config: dict, confirm_mode: str, stats: Stats, rel,
                        ctx: RunContext, hints: list[list[Path]] | None = None) -> tuple[bool, list[Group]]:
    """Returns (keep the saved session?, the groups found)."""
    confirm_mode = ctx.confirm or confirm_mode
    limit, preset = resolve_limit(config)
    banner(tr("Stage 3 · Visually identical images"), step="3")
    show("stage3_header", limit=limit, preset=preset, confirm_mode=confirm_mode, delete_mode=config["delete_mode"])

    similar = config["similar_copies"] and confirm_mode != "never"   # always asked about
    left = []
    groups, hidden = find_groups(files, config, rel, ctx.ignores, ctx.planned, hints, left)
    report_ignored(hidden, groups)
    if similar and crops.available():
        more = find_similar(left, config, rel, ctx.ignores, hints)
        if more:
            info(trn("{n} more group of cropped or changed copies - you are asked about it.",
                     "{n} more groups of cropped or changed copies - you are asked about each.", len(more)))
        groups += more
    if hints is not None:
        for group in groups:
            group.ask = _apart(group.paths)
    if not groups:
        dim(tr("No visually identical images found."))
        return False, groups
    for group in groups:
        group.rename = ctx.rename
    return review_groups(groups, config, confirm_mode, stats, rel, ctx), groups


# --- resuming ----------------------------------------------------------------
def _stamp_matches(meta: dict) -> bool:
    """Whether the file still has the size and mtime it had when it was read."""
    try:
        stat = meta["path"].stat()
    except OSError:
        return False
    return stat.st_mtime_ns == meta["mtime_ns"] and stat.st_size == meta["size"]


def validate_groups(groups: list[Group]) -> tuple[list[Group], int, int]:
    """Check open groups against the disk. Images that vanished or changed are
    dropped; a group whose keeper changed, or with fewer than two images left,
    is dropped entirely. Returns (groups, dropped groups, dropped images)."""
    kept_groups, dropped_groups, dropped_images = [], 0, 0
    for group in groups:
        if not group.is_open:
            kept_groups.append(group)
            continue
        if not _stamp_matches(group.images[0]):
            dropped_groups += 1
            continue
        pairs = [(m, d) for m, d in zip(group.images[1:], group.diffs[1:]) if _stamp_matches(m)]
        dropped_images += len(group.images) - 1 - len(pairs)
        if not pairs:
            dropped_groups += 1
            continue
        group.images = [group.images[0]] + [m for m, _ in pairs]
        group.diffs = [None] + [d for _, d in pairs]
        kept_groups.append(group)
    return kept_groups, dropped_groups, dropped_images


def tighten_groups(groups: list[Group], limit: int) -> tuple[list[Group], int]:
    """Apply a stricter limit to the open groups, without a new scan: every group
    keeps the score of each of its images, so images above *limit* are taken out
    and groups left with only their recommended image disappear. A looser limit
    changes nothing. Returns (groups, images taken out)."""
    removed, normal = 0, limit
    for group in groups:
        limit = normal + crops.MARGIN if group.similar else normal
        if group.is_open and limit < group.limit:
            keep = [(m, d) for m, d in zip(group.images[1:], group.diffs[1:]) if d is not None and d <= limit]
            removed += len(group.images) - 1 - len(keep)
            group.images = [group.images[0]] + [m for m, _ in keep]
            group.diffs = [None] + [d for _, d in keep]
            group.away = [(m, d) for m, d in group.away if d is None or d <= limit]
            group.limit = limit
    if removed:
        groups = [g for g in groups if not g.is_open or len(g.images) > 1]
    return groups, removed


def resume_review(data: dict, config: dict, confirm_mode: str, stats: Stats, rel, ctx: RunContext,
                  open_overview: bool = False) -> bool:
    """Continue a saved session. *open_overview*: a finished dry run opened again,
    its groups shown in the overview, where decided ones can still change."""
    if ctx.dry:
        title = (tr("Stage 3 · Visually identical images (opened) - dry run") if open_overview else
                 tr("Stage 3 · Visually identical images (resumed) - dry run"))
    else:
        title = tr("Stage 3 · Visually identical images (resumed)")
    banner(title, step="3")
    ctx.exact_groups = [ExactGroup.from_dict(e) for e in data.get("exact_groups", [])]
    loaded = [Group.from_dict(g) for g in data["groups"]]
    groups, dropped_groups, dropped_images = validate_groups(loaded)
    ctx.groups = groups
    if dropped_groups or dropped_images:
        warn(tr("Files changed on disk since the session was saved; dropped: {groups}, {images}. Run a new scan to "
                "pick them up again.", groups=trn("{n} group", "{n} groups", dropped_groups),
                images=trn("{n} image", "{n} images", dropped_images)))
    groups, hidden = drop_ignored(groups, ctx.ignores)
    ctx.groups = groups
    report_ignored(hidden, groups)
    new_limit, _ = resolve_limit(config)
    groups, tightened = tighten_groups(groups, new_limit)
    if tightened:
        ctx.groups = groups
        info(tr("Stricter limit {limit}: {images}; {groups}.", limit=new_limit,
                images=trn("{n} image above it no longer counts as a duplicate",
                           "{n} images above it no longer count as duplicates", tightened),
                groups=trn("{n} open group remains", "{n} open groups remain", sum(g.is_open for g in groups))))
    # Settings that don't need a new scan apply to the groups still open.
    for group in groups:
        if group.is_open:
            group.borderline_above = group.limit * float(config["uncertain_ratio"])
            group.rename = ctx.rename
    if ctx.dry:  # what the decisions so far remove and rename, for the renames still to come
        ctx.dropping, ctx.planned = replay_dry_run(ctx.exact_groups, groups, ctx.rename)
    open_groups = [i for i, g in enumerate(groups) if g.is_open]
    if open_overview and groups:
        return review_groups(groups, config, confirm_mode, stats, rel, ctx, overview_first=True)
    if not open_groups:
        info(tr("Nothing left to review in the saved session."))
        return False
    done = len(groups) - len(open_groups)
    info(trn("Resuming: {done} of {n} group already done, {left} to go.",
             "Resuming: {done} of {n} groups already done, {left} to go.", len(groups), done=done, left=len(open_groups)))
    # The saved index counts every group saved; the ones left out above moved the rest up.
    remaining = set(map(id, groups))
    saved_index = sum(id(g) in remaining for g in loaded[:int(data.get("index", 0))])
    start = saved_index if saved_index in open_groups else open_groups[0]
    return review_groups(groups, config, confirm_mode, stats, rel, ctx, start=start)


# --- continuing after a dry run ----------------------------------------------
def _check_exact(groups: list[ExactGroup]) -> tuple[list[ExactGroup], int]:
    """Drop files that changed since the dry run; returns (groups, files dropped)."""
    checked, dropped = [], 0
    for group in groups:
        if not _stamp_matches(group.files[0]):
            dropped += len(group.files)
            continue
        files = [group.files[0]] + [f for f in group.files[1:] if _stamp_matches(f)]
        dropped += len(group.files) - len(files)
        if len(files) > 1:
            checked.append(ExactGroup(files, group.kind, group.status, group.decision, group.tracks))
    return checked, dropped


def _check_decided(groups: list[Group]) -> tuple[list[Group], int]:
    """Like validate_groups, but the keeper is the image chosen in the dry run."""
    checked, dropped = [], 0
    for group in groups:
        keep_index = group.kept if group.kept is not None else 0
        keeper = group.images[keep_index]
        if not _stamp_matches(keeper):
            dropped += len(group.images)
            continue
        others = [i for i, m in enumerate(group.images) if i != keep_index and _stamp_matches(m)]
        dropped += len(group.images) - 1 - len(others)
        if not others:
            continue
        # Rebuild with the keeper first. Diffs were measured against the original
        # #0; that image itself gets its diff to the kept one (stored on the keeper).
        diffs = [None]
        for i in others:
            if group.diffs[i] is None:  # the original #0: its score and spot are stored on the keeper
                diffs.append(group.diffs[keep_index])
                group.images[i]["spot"] = keeper.get("spot")
            else:
                diffs.append(group.diffs[i])
        keeper["spot"] = None
        group.images = [keeper] + [group.images[i] for i in others]
        group.diffs = diffs
        group.kept = 0
        checked.append(group)
    return checked, dropped


def _follow_renames(groups: list[Group], renamed: dict[Path, Path]) -> None:
    """Stages 1 and 2 may have renamed a file ("a (1).png" -> "a.png") that Stage 3 groups refer to."""
    for group in groups:
        for meta in group.images:
            if meta["path"] in renamed:
                meta["path"] = renamed[meta["path"]]


def _apply_all_exact(exact_groups: list[ExactGroup], config: dict, stats: Stats, rel,
                     ctx: RunContext) -> dict[Path, Path]:
    """Carry out a dry run's Stage 1 and 2 groups as they were decided. Those
    skipped in the dry run are left alone. Returns {old path: new path} of the renames."""
    renamed = {}
    for kind, step, title in (("exact", "1", tr("Stage 1 · Identical files")),
                              ("remux", "2", tr("Stage 2 · Remuxed videos"))):
        of_kind = [g for g in exact_groups if g.kind == kind]
        if of_kind:
            banner(title, step=step)
        for number, group in enumerate(of_kind, 1):
            check_stop()
            for f in group.files:  # an earlier group may have renamed it
                f["path"] = renamed.get(f["path"], f["path"])
            old_path = group.paths[0]
            if group.status == "skipped":
                stats.groups_skipped += 1
                continue
            how = {"automatic": "automatic", "user": "chosen by user"}.get(group.decision, "decided")
            new_path = _apply_exact(group, number, len(of_kind), config, stats, rel, ctx,
                                    _reason(group, f"{how} in the dry run"))
            if new_path != old_path:
                renamed[old_path] = new_path
    skipped = sum(g.status == "skipped" for g in exact_groups)
    if skipped:
        dim("\n" + trn("{n} group of stages 1 and 2 skipped in the dry run was left as it is.",
                       "{n} groups of stages 1 and 2 skipped in the dry run were left as they are.", skipped))
    return renamed


def apply_dry_run(exact_groups: list[ExactGroup], groups: list[Group], config: dict,
                  stats: Stats, rel, ctx: RunContext) -> None:
    """Carry out exactly what the dry run showed, without asking again."""
    exact_groups, dropped_files = _check_exact(exact_groups)
    renamed = _apply_all_exact(exact_groups, config, stats, rel, ctx)
    _follow_renames(groups, renamed)

    decided = [g for g in groups if g.status == "done"]
    skipped = [g for g in groups if g.status != "done"]
    decided, dropped_images = _check_decided(decided)
    ctx.groups = decided
    if dropped_files or dropped_images:
        warn(trn("{n} file changed on disk since the dry run and was left alone.",
                 "{n} files changed on disk since the dry run and were left alone.", dropped_files + dropped_images))
    if decided or skipped:
        banner(tr("Stage 3 · Visually identical images"), step="3")
    for number, group in enumerate(decided, 1):
        check_stop()
        _settle_shared(group, ctx)
        if group.status == "over":
            continue
        how = "automatic" if group.decision == "automatic" else "chosen by user"
        reason = f"{_match(group)} (worst diff {group.worst}/{group.limit}), {how} in the dry run"
        show("group_line", group=group, position=f"{number}/{len(decided)}")
        show("group_table", group=group, rel=rel, dry=config["delete_mode"] == "dry_run")
        automatic = group.decision == "automatic"
        _resolve(group, 0, config, stats, rel, ctx, automatic=automatic, reason=reason)
    if skipped:
        stats.groups_skipped += sum(g.status not in ("ignored", "over") for g in skipped)
        dim("\n" + trn("{n} group skipped or marked as not duplicates in the dry run was left as it is.",
                       "{n} groups skipped or marked as not duplicates in the dry run were left as they are.",
                       len(skipped)))


def remaining_dry_run(data: dict, now: dict[Path, Path | None]) -> dict | None:
    """A saved dry run without what a stopped carry-out already did (*now*:
    RunContext.now), the other files by their present names; None if nothing is left."""
    def present(entries: list[dict]) -> list[dict]:
        found = [{**e, "path": now.get(e["path"], e["path"])} for e in entries]
        return [e for e in found if e["path"] is not None]

    exact_groups, groups = dry_run_from_session(data)
    for group in exact_groups:
        group.files = present(group.files)
    for group in groups:
        here = [i for i, m in enumerate(group.images) if now.get(m["path"], m["path"]) is not None]
        if len(here) < len(group.images):   # partly carried out: no going back to the group as found
            if group.kept is not None:
                group.kept = here.index(group.kept) if group.kept in here else None
            group.removed, group.undo = len(here) - 1, None
        elif group.undo is not None:
            group.undo["images"] = present(group.undo["images"])
        group.diffs = [group.diffs[i] for i in here]
        group.images = present(group.images)
    exact_groups = [g for g in exact_groups if len(g.files) > 1]
    groups = [g for g in groups if len(g.images) > 1 and (g.status != "done" or g.kept is not None)]
    if not any(g.status == "done" for g in [*exact_groups, *groups]):
        return None
    return {**data, "exact_groups": [g.to_dict() for g in exact_groups], "groups": [g.to_dict() for g in groups]}


def planned_changes(exact_groups: list[ExactGroup], groups: list[Group], rename: bool) -> tuple[int, int]:
    """(files a dry run would remove, files it would rename)."""
    remove = sum(len(e.files) - 1 for e in exact_groups if e.status == "done")
    remove += sum(g.removed for g in groups if g.status == "done")
    return remove, len(replay_dry_run(exact_groups, groups, rename)[1])


def dry_run_from_session(data: dict) -> tuple[list[ExactGroup], list[Group]]:
    return ([ExactGroup.from_dict(e) for e in data.get("exact_groups", [])],
            [Group.from_dict(g) for g in data.get("groups", [])])
