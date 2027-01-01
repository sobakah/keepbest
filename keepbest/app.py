"""Interactive workflow: folder selection, start screen, running and summary."""

from __future__ import annotations

import json
import os
import re
import tempfile
from datetime import datetime
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from . import container, crops, handoff, running
from .config import NAME, __version__, expand
from .core_logic import (CONFIRM_OPTIONS, PRESET_NAMES,
                        ExactGroup, Group, RunContext, Stats, UserQuit, stats_from_session,
                        apply_dry_run, find_exact_duplicates, find_remuxes, find_similar_images,
                        dry_run_from_session, permanent_question, planned_changes, remaining_dry_run,
                        resolve_limit, resume_review)
from .front import (AfterDryRunScreen, BackToStart, EndScreen, FolderEntry, FolderHeader, FolderRow, FolderScreen,
                    Note, SessionPanel, SettingRow, StartScreen, ask, ask_path, banner, blank, check_stop, confirm,
                    current, error, exit_script, info, page_address, serving, show, success, transient, typed_path,
                    warn)
from .i18n import mark, tr, trn
from .image_utils import IMAGE_EXTENSIONS, STRICTNESS_PRESETS
from .video import VIDEO_EXTENSIONS, is_other_file, is_video
from .video import tools_available as video_tools_available
from .journal import Journal, resolve_journal_path
from .session import ActionLog, IgnoreList, SessionStore, resolve_log_path, state_dir
from .trashview import RECYCLE

_NATURAL_RE = re.compile(r"(\d+)")
ROOT = "."

# Choices per setting, in the order the setting key cycles through them.
STAGE_OPTIONS = mark({"1,2,3": "all", "1,2": "identical copies (1+2)", "3": "visual only (3)"})
_LEGACY_STAGES = {"both": "1,2,3", "1": "1,2", "2": "3"}  # values stored by older sessions


def stage_options(current: str) -> dict:
    """The start screen's stage choices, plus *current* if it is another combination."""
    if current in STAGE_OPTIONS:
        return worded(STAGE_OPTIONS)
    return {**worded(STAGE_OPTIONS), current: tr("stages {stages}", stages=current)}


def worded(options: dict) -> dict:
    """A setting's choices in the language in use."""
    return {value: tr(text) for value, text in options.items()}


def session_stages(matching: dict, fallback: str) -> str:
    stages = matching.get("stages", fallback)
    return _LEGACY_STAGES.get(stages, stages) if matching.get("stages_version") != 2 else stages

MODE_OPTIONS = mark({"trash": "trash", "dry_run": "dry run", "permanent": "permanent"})
VIEWER_OPTIONS = {"auto": mark("system viewer"), "identity": "Identity", "imagecompare": "Image Compare"}
SUBFOLDER_OPTIONS = mark({False: "excluded", True: "included"})
RENAME_OPTIONS = mark({True: "on", False: "off"})
VIDEO_OPTIONS = mark({True: "included", False: "excluded"})
SIMILAR_OPTIONS = mark({True: "ask about them", False: "not looked for"})



# --- file discovery ----------------------------------------------------------
def natural_key(path: Path):
    """Sort 'IMG_2' before 'IMG_10' instead of lexicographically."""
    parts = _NATURAL_RE.split(path.name.lower())
    return (str(path.parent).lower(), [int(p) if p.isdecimal() else p for p in parts])


def _natural_parts(rel: str):
    return [[int(p) if p.isdecimal() else p for p in _NATURAL_RE.split(part.lower())]
            for part in PurePosixPath(rel).parts]


def folder_of(path: Path, base: Path) -> str:
    """Folder of *path* relative to *base* in '/' form; '.' for base itself."""
    return path.parent.relative_to(base).as_posix()


def _passed_over(folder: str) -> bool:
    """Folders no scan enters: hidden ones, and a NAS's recycle bin (#recycle at the top
    of a share). A deleted file must never be the copy that is kept."""
    return folder.startswith(".") or folder == RECYCLE


def find_images(base_dir: Path, recursive: bool, excluded=frozenset(), videos: bool = True,
                now=lambda text: None) -> list[Path]:
    """Image files, skipping hidden files and folders (.thumbnails, .Trash, ...),
    a NAS's recycle bin, and never following symlinks. *excluded* folders (relative, '/' form) only
    apply to recursive scans; '.' is the main folder itself. A folder that is there
    twice (mounted in two places) is read once: its files are the same ones. *now* is
    told the folder being read."""
    extensions = IMAGE_EXTENSIONS | VIDEO_EXTENSIONS if videos else IMAGE_EXTENSIONS
    found: list[Path] = []
    seen = set()
    for root, dirs, files in os.walk(base_dir, followlinks=False):
        check_stop()
        dirs[:] = sorted(d for d in dirs if not _passed_over(d)) if recursive else []
        root_path = Path(root)
        rel = root_path.relative_to(base_dir).as_posix()
        try:
            stat = root_path.stat()
        except OSError:
            pass                  # its files are tried anyway
        else:
            if stat.st_ino and (stat.st_dev, stat.st_ino) in seen:
                continue
            seen.add((stat.st_dev, stat.st_ino))
        if recursive and rel in excluded:   # after "seen": its files don't come in by the other place either
            continue
        now(f"{base_dir.name if rel == ROOT else rel} · {trn('{n} file so far', '{n} files so far', len(found))}")
        for name in files:
            if name.startswith("."):
                continue
            path = root_path / name
            if path.suffix.lower() in extensions and not path.is_symlink() and not is_other_file(path):
                found.append(path)
    return sorted(found, key=natural_key)


# --- groups from another program (--groups) -------------------------------------
GROUPS_VERSION = 1
GROUPS_IGNORE_FILE = "groups_ignore.json"   # in the state folder: "not duplicates" marks of --groups runs


class GroupsError(ValueError):
    """A --groups file keepbest can't use; the message says why."""


def load_groups(path: Path) -> tuple[list[list[Path]], str]:
    """Read a ``--groups`` file: ``{"v": 1, "from": "picktag", "groups": [[path, ...], ...]}``
    with absolute paths (non-UTF-8 bytes as ``\\udcXX``, like the journal). Returns the
    groups of at least two usable files and the sender's name. Symlinks, hidden files,
    files in a recycle bin, of unknown kinds and files in system folders are left out."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise GroupsError(f"--groups: no such file: {path}") from None
    except (OSError, ValueError) as exc:
        raise GroupsError(f"--groups: can't read {path}: {exc}") from None
    if not isinstance(data, dict) or not isinstance(data.get("groups"), list):
        raise GroupsError(f"--groups: {path} has no list of groups")
    if data.get("v") != GROUPS_VERSION:
        raise GroupsError(f"--groups: {path} is format version {data.get('v')!r}; this {NAME} reads "
                          f"version {GROUPS_VERSION} (an update may help)")
    extensions = IMAGE_EXTENSIONS | VIDEO_EXTENSIONS
    groups: list[list[Path]] = []
    for raw in data["groups"]:
        if not isinstance(raw, list):
            continue
        files = []
        for name in raw:
            if not isinstance(name, str) or not name.startswith("/"):
                continue
            file = Path(os.path.normpath(name))
            if (file.name.startswith(".") or RECYCLE in file.parts or file.suffix.lower() not in extensions or file.is_symlink()
                    or not file.is_file() or _in_system_folder(file) or is_other_file(file)):
                continue
            # The folder part resolved, as everywhere else in keepbest (the journal's paths,
            # --exclude, the folder lock): a symlinked folder or Fedora Atomic's /home -> /var/home.
            files.append(file.parent.resolve() / file.name)
        files = list(dict.fromkeys(files))
        if len(files) >= 2:
            groups.append(files)
    sender = data.get("from")
    return groups, sender if isinstance(sender, str) and sender else tr("another program")


# Below system folders, but where pictures are: removable drives (/run/media, macOS's
# /Volumes) and, on Fedora Atomic, the home folders and /mnt (/home -> /var/home, /mnt -> /var/mnt).
USER_PLACES = ("/run/media", "/var/home", "/var/mnt", "/Volumes")


def _is_inside(path: str, folder: str) -> bool:
    return path == folder or path.startswith(folder.rstrip("/") + "/")


def _in_system_folder(path: Path) -> bool:
    resolved = path.resolve().as_posix()
    homes = {Path.home().as_posix(), Path.home().resolve().as_posix()}
    if any(_is_inside(resolved, place) for place in (*USER_PLACES, *homes)):
        return False
    return any(_is_inside(resolved, f) for f in SYSTEM_FOLDERS)


def groups_folder(groups: list[list[Path]]) -> Path:
    """The folder all files of the groups are in: names in the log and on the page are relative to it."""
    return Path(os.path.commonpath([str(f.parent) for g in groups for f in g]))


def later_groups(groups: list[list[Path]], exact_groups: list[ExactGroup],
                 renamed: dict[Path, Path]) -> list[list[Path]]:
    """The groups as the later stages see them: a removed identical copy is replaced by the
    file kept for it (also in a dry run), and a file a real run renamed has its new name."""
    now = dict(renamed)
    for group in exact_groups:
        if group.status == "done" and group.kind == "exact":
            kept = group.paths[0]
            now.update((path, renamed.get(kept, kept)) for path in group.paths[1:])
    now = {f: now.get(kept, kept) for f, kept in now.items()}   # kept in its folder, then removed for another's
    return [list(dict.fromkeys(now.get(f, f) for f in g)) for g in groups] if now else groups


def group_files(settings: dict) -> list[Path]:
    """The files of a --groups run that are still there, without videos when they are left
    out, and without those in folders switched off (relative to ``groups_base``)."""
    extensions = IMAGE_EXTENSIONS | VIDEO_EXTENSIONS if settings["videos"] else IMAGE_EXTENSIONS
    base, excluded = settings.get("groups_base"), settings.get("excluded") or set()
    found = dict.fromkeys(f for g in settings["groups"] for f in g if f.suffix.lower() in extensions
                          and not (base is not None and folder_of(f, base) in excluded))
    return sorted((f for f in found if f.is_file() and not f.is_symlink()), key=natural_key)


GROUPS_FOLDERS_FILE = "groups_excluded.json"   # in the state folder: folders left out of --groups runs


def load_groups_excluded(target: Path) -> set[str]:
    """The folders left out last time that are below *target*, relative ('.' = *target*'s own files)."""
    try:
        data = json.loads((state_dir() / GROUPS_FOLDERS_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    out = set()
    for folder in data.get("excluded", []) if isinstance(data, dict) else []:
        if not isinstance(folder, str):
            continue
        try:
            rel = Path(folder).relative_to(target).as_posix()
        except ValueError:
            continue
        out.add(ROOT if rel in ("", ".") else rel)
    return out


def save_groups_excluded(target: Path, excluded: set[str], before: set[str]) -> None:
    """Remember the folders left out (absolute), for the next --groups run: the choice for
    folders below *target* replaces the old one there, the rest is kept."""
    path = state_dir() / GROUPS_FOLDERS_FILE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        old = [f for f in data.get("excluded", []) if isinstance(f, str)]
    except (OSError, ValueError, AttributeError):
        old = []
    mine = {str(target / r) if r != ROOT else str(target) for r in before}
    kept = [f for f in old if f not in mine]
    new = sorted(set(kept) | {str(target / r) if r != ROOT else str(target) for r in excluded})
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"about": f"Folders left out of {NAME} --groups runs (picktag's Find Duplicates).",
                                    "excluded": new}, indent=1, ensure_ascii=True), encoding="utf-8")
    except OSError as exc:
        warn(tr("Could not remember the folders left out ({path}): {error}", path=path, error=exc))


class FolderIndex:
    """How many images and videos each folder below a chosen one holds. Counted once per
    folder tree until clear(), so a change on the start screen or in the folder list
    never looks at the single files again."""

    def __init__(self):
        self._kinds: dict[Path, dict[str, tuple[int, int]]] = {}
        self._entries: dict[Path, list[tuple[str, int]]] = {}
        self._fixed: dict[Path, list[Path]] = {}

    def fix(self, base_dir: Path, files: list[Path]) -> None:
        """Only these files below *base_dir* (``--groups``): the folder itself is never walked."""
        self._fixed[base_dir] = files
        self.clear()

    def folder_kinds(self, base_dir: Path) -> dict[str, tuple[int, int]]:
        """(images, videos) directly in each folder that has some, relative in '/' form."""
        if base_dir not in self._kinds:
            with transient(tr("Counting files...")) as status:
                if base_dir in self._fixed:          # those still there: a run may have removed some
                    files = [p for p in self._fixed[base_dir] if p.is_file()]
                else:
                    files = find_images(base_dir, recursive=True, videos=True, now=status.now)
                by_folder: dict[str, list[int]] = {}
                for path in files:
                    by_folder.setdefault(os.path.dirname(path), [0, 0])[is_video(path)] += 1
            self._kinds[base_dir] = {Path(folder).relative_to(base_dir).as_posix(): (images, videos)
                                     for folder, (images, videos) in by_folder.items()}
        return self._kinds[base_dir]

    def entries(self, base_dir: Path) -> list[tuple[str, int]]:
        """(relative folder, files directly in it) for every subfolder holding images or videos,
        plus the folders above them so the list reads like a tree. The main folder is not listed."""
        if base_dir not in self._entries:
            counts = {rel: sum(kinds) for rel, kinds in self.folder_kinds(base_dir).items()}
            folders = set(counts)
            for rel in counts:
                if rel != ROOT:
                    parts = PurePosixPath(rel).parts
                    folders.update("/".join(parts[:i]) for i in range(1, len(parts)))
            ordered = sorted((f for f in folders if f != ROOT), key=_natural_parts)
            self._entries[base_dir] = [(rel, counts.get(rel, 0)) for rel in ordered]
        return self._entries[base_dir]

    def in_scope(self, base_dir: Path, settings: dict) -> tuple[int, int]:
        """(images, videos) a run with *settings* looks at."""
        images = videos = 0
        for rel, (more_images, more_videos) in self.folder_kinds(base_dir).items():
            if rel not in settings["excluded"] if settings["recursive"] else rel == ROOT:
                images += more_images
                videos += more_videos
        return images, videos if settings.get("videos", True) else 0

    def clear(self) -> None:
        self._kinds.clear()
        self._entries.clear()


# System folders: never picture folders, and files there must not be touched.
SYSTEM_FOLDERS = {"/bin", "/boot", "/dev", "/etc", "/lib", "/lib32", "/lib64", "/opt", "/proc", "/run",
                  "/sbin", "/srv", "/sys", "/usr", "/var",
                  "/Applications", "/Library", "/System", "/Volumes", "/private"}   # macOS


def is_protected(path: Path) -> bool:
    """The home folder, a folder above it (/home, /Users), the root folder or a
    system folder: never scanned, to prevent large-scale accidents. Compared with
    symlinks resolved, so a home reached through one (Fedora Atomic's /home ->
    /var/home) counts too."""
    path = path.resolve()
    home = Path.home()
    homes = {home, home.resolve()}
    if path in homes or any(path in h.parents for h in homes):
        return True
    return path == Path(path.anchor) or path.as_posix() in SYSTEM_FOLDERS


def protected_message(path: Path) -> str:
    """The one message for a refused folder, with and without --auto."""
    return tr("The home folder, the folders above it, the root folder and system folders ({path}) are not "
              "scanned, to prevent large-scale deletions by accident. Please choose a specific picture folder.",
              path=path)


def resolve_directory(initial: Path | None, index: FolderIndex,
                      allow_cancel: bool = False, start: Path | None = None) -> Path | None:
    """Find a usable folder, asking until one is given.

    With *allow_cancel* an empty answer returns None instead of quitting.
    *start*: the folder the picker opens (the current one when changing).
    """
    folder = initial
    while True:
        if folder is not None:
            resolved = expand(folder).resolve()
            if is_protected(resolved):
                error("\n" + protected_message(resolved))
            elif resolved.is_dir():
                try:
                    index.clear()     # chosen again on a server, its files may have changed since
                    found = bool(index.folder_kinds(resolved))
                except BackToStart:   # stopped while counting: another folder, or the one before
                    current().stopped()
                    if allow_cancel:
                        return None
                    folder = None
                    continue
                if found:
                    other = running.claim(resolved)
                    if other is None:
                        return resolved
                    error("\n" + running.busy_message(other))
                else:
                    warn("\n" + tr("No supported images or videos found in '{folder}' (including subfolders).",
                                   folder=resolved))
            elif not resolved.exists():
                error("\n" + tr("Path does not exist: {path}", path=resolved))
            else:
                error("\n" + tr("Path is not a directory: {path}", path=resolved))

        raw = ask_path(tr("Picture folder (empty to cancel): ") if allow_cancel else tr("Picture folder: "), start,
                       can_cancel=allow_cancel)

        cleaned = typed_path(raw)
        if not cleaned or cleaned.lower() == "q":
            if allow_cancel:
                return None
            if serving():
                continue
            exit_script()
        folder = Path(cleaned)


# --- folder picker -----------------------------------------------------------
def media_text(images: int, videos: int, videos_scanned: bool = True) -> str:
    """'3 images · 1 video', '2 videos', ... or '' when there are none."""
    parts = [trn("{n} image", "{n} images", images)] if images else []
    if videos:
        parts.append(trn("{n} video", "{n} videos", videos) if videos_scanned
                     else trn("{n} video (not scanned)", "{n} videos (not scanned)", videos))
    return " · ".join(parts)


def _below(rel: str, entries) -> list[str]:
    """*rel* and every listed folder beneath it."""
    return [r for r, _ in entries if r == rel or r.startswith(rel + "/")]


def parse_numbers(text: str, upper: int) -> list[int] | None:
    """'3', '2-5', '1,4 7' -> numbers in 1..upper, or None when invalid."""
    numbers = []
    for token in re.split(r"[,\s]+", text.strip()):
        if not token:
            continue
        match = re.fullmatch(r"(\d+)(?:-(\d+))?", token)
        if not match:
            return None
        low, high = int(match[1]), int(match[2] or match[1])
        low, high = min(low, high), max(low, high)
        if low < 1 or high > upper:
            return None
        numbers.extend(range(low, high + 1))
    return numbers or None


def switch_folders(excluded: set, entries: list[tuple[str, int]], numbers: list[int],
                   with_subfolders: bool = True) -> None:
    """Switch the listed folders (1-based numbers into *entries*) in *excluded*.

    Every listed folder switches on its own, judged by its state before this
    input ("4,1" selects 4 and unselects 1). With *with_subfolders*, a folder
    takes the folders below it along; parents go first, so a listed subfolder's
    own switch wins over its parent's."""
    listed = {entries[n - 1][0] for n in numbers}
    targets = {rel: rel in excluded for rel in listed}  # True = switch on
    for rel in sorted(listed, key=lambda r: r.count("/")):
        for below in (_below(rel, entries) if with_subfolders else [rel]):
            if targets[rel]:
                excluded.discard(below)
            else:
                excluded.add(below)


def subfolders_along(excluded: set, entries: list[tuple[str, int]], numbers: list[int]) -> tuple[list[str], int]:
    """What switching the listed folders would change below them: the listed
    folders concerned and how many subfolders would change with them. ([], 0)
    when the subfolders already have that state or are listed themselves."""
    alone, along = set(excluded), set(excluded)
    switch_folders(alone, entries, numbers, with_subfolders=False)
    switch_folders(along, entries, numbers)
    changed = alone ^ along
    listed = [entries[n - 1][0] for n in sorted(set(numbers))]
    parents = [rel for rel in listed if any(c.startswith(rel + "/") for c in changed)]
    return parents, len(changed)


def choose_folders(base_dir: Path, index: FolderIndex, settings: dict) -> None:
    """Tree of subfolders with on/off boxes; edits settings['excluded'] in place.

    The main folder is switched only with its own key (m): numbers, ranges,
    "all" and "none" change subfolders only, so it can't be left out by accident."""
    excluded: set[str] = settings["excluded"]
    while True:
        entries = index.entries(base_dir)
        kinds = index.folder_kinds(base_dir)
        videos_on = settings.get("videos", True)
        main_on = ROOT not in excluded
        files_text = tr("{files} directly in it",
                        files=media_text(*kinds.get(ROOT, (0, 0)), videos_on) or tr("no files"))
        header = FolderHeader(count=len(entries), main_on=main_on, files_text=files_text)
        if not entries:
            show("folder_header", header=header)
            info(tr("This folder has no subfolders with images or videos."))
            if ROOT in excluded:
                excluded.discard(ROOT)
                info(tr("The main folder was switched back on, since it is the only folder."))
            return

        listed = []
        for rel, _ in entries:
            parts = PurePosixPath(rel).parts
            listed.append(FolderEntry(rel=rel, name="  " * (len(parts) - 1) + parts[-1] + "/",
                                      on=rel not in excluded,
                                      amount=media_text(*kinds.get(rel, (0, 0)), videos_on) or "—"))
        chosen = sum(1 for rel, _ in entries if rel not in excluded)
        choice = ask(FolderScreen(
            prompt=tr("Folders: "), primary=tr("Done"),
            menu=[(tr("Select"), [
                (f"1-{len(entries)}", tr("Switch a folder on/off (asks about its subfolders)")),
                ("a", tr("Select all subfolders")),
                ("n", tr("Select no subfolders")),
                ("m", tr("Switch the main folder on/off")),
            ])],
            header=header, entries=listed, chosen=chosen,
            scope_text=media_text(*index.in_scope(base_dir, settings)) or tr("no files")))
        if choice == "":
            if chosen == 0 and not main_on:
                warn(tr("Nothing selected - no files would be scanned."))
            elif chosen == 0:
                warn(tr("No subfolder selected - only the main folder will be scanned."))
            return
        if choice == "m":
            if main_on:
                excluded.add(ROOT)
            else:
                excluded.discard(ROOT)
        elif choice == "a":  # subfolders only: the main folder keeps its own state
            excluded.difference_update(rel for rel, _ in entries)
        elif choice == "n":
            excluded.update(rel for rel, _ in entries)
        else:
            numbers = parse_numbers(choice, len(entries))
            if numbers is None:
                warn(tr("Unknown option."))
                continue
            parents, count = subfolders_along(excluded, entries, numbers)
            along = True
            if parents:
                names = ", ".join(f"{rel}/" for rel in parents)
                along = confirm(trn("Also switch the {n} subfolder below {names}?",
                                    "Also switch the {n} subfolders below {names}?", count, names=names),
                                default=True)
            switch_folders(excluded, entries, numbers, with_subfolders=along)


# --- start screen ------------------------------------------------------------
def _cycle(value, options):
    options = list(options)
    return options[(options.index(value) + 1) % len(options)] if value in options else options[0]


def _cycle_available(value, options, unavailable=()):
    """Next choice after *value*, skipping unavailable ones."""
    keys = [k for k in options if k not in unavailable]
    if not keys:
        return value
    if value not in keys:
        return keys[0]
    return keys[(keys.index(value) + 1) % len(keys)]


def session_limit(saved: dict) -> int:
    """The pixel-difference limit a saved session was matched with."""
    limit = (saved.get("matching") or {}).get("limit")
    if isinstance(limit, int):
        return limit
    return max((g.get("limit", 20) for g in saved.get("groups", [])), default=20)


def strictness_choices(config: dict, cap: int | None) -> tuple[dict, str, set, int]:
    """Options for the strictness row: (options, current, unavailable, effective limit).

    With *cap* (a saved session's limit), only that limit or stricter ones can
    be used, since loosening would need a new scan."""
    limit, preset = resolve_limit(config)
    effective = limit if cap is None else min(limit, cap)
    options = {name: f"{tr(PRESET_NAMES[name])} ({value})" for name, value in STRICTNESS_PRESETS.items()}
    by_value = {value: name for name, value in STRICTNESS_PRESETS.items()}
    current = by_value.get(effective, "custom")
    if current == "custom":
        options = {"custom": f"{tr(PRESET_NAMES['custom'])} ({effective})", **options}
    if cap is not None and cap not in by_value and cap != effective:
        options["saved"] = f"{tr(PRESET_NAMES['session'])} ({cap})"
    unavailable = {name for name, value in STRICTNESS_PRESETS.items() if cap is not None and value > cap}
    return options, current, unavailable, effective


def carry_out_mode(config: dict) -> str:
    """Delete mode for carrying out a dry run: the start screen's choice, unless
    that is a dry run itself, then the configured real mode."""
    return config["delete_mode"] if config["delete_mode"] != "dry_run" else real_delete_mode(config)


def matching_settings(config: dict, settings: dict, target: Path, index: FolderIndex) -> dict:
    """What decided the groups of a session; stored with it and shown on resume."""
    limit, preset = resolve_limit(config)
    if settings.get("groups") is not None:
        folders = trn("{n} group from {program}", "{n} groups from {program}", len(settings["groups"]),
                      program=settings["groups_from"])
        if settings["excluded"]:
            folders += ", " + trn("{n} folder left out", "{n} folders left out", len(settings["excluded"]))
    elif not settings["recursive"]:
        folders = tr("this folder only")
    else:
        entries = index.entries(target)
        chosen = sum(1 for rel, _ in entries if rel not in settings["excluded"])
        main = tr("main folder") if ROOT not in settings["excluded"] else tr("main folder excluded")
        folders = f"{main} + " + (tr("all subfolders") if chosen == len(entries) else
                                  trn("{chosen} of {n} subfolder", "{chosen} of {n} subfolders", len(entries),
                                      chosen=chosen))
    return {"limit": limit, "preset": preset, "stages": settings["stages"], "stages_version": 2,
            "recursive": settings["recursive"], "excluded": sorted(settings["excluded"]),
            "videos": settings.get("videos", True), "similar": config["similar_copies"],
            "description": f"{tr(PRESET_NAMES[preset])} ({limit}) · {folders}"}


def session_settings(settings: dict, saved: dict | None) -> dict:
    """*settings* with the folder choice a saved session was scanned with: which
    folders and file kinds its groups come from, what the start screen counts and
    what media-optimizer gets afterwards. Older sessions without it keep *settings*."""
    matching = (saved or {}).get("matching") or {}
    result = dict(settings)
    if "recursive" in matching:
        result["recursive"] = bool(matching["recursive"])
    if isinstance(matching.get("excluded"), list):
        result["excluded"] = set(matching["excluded"])
    if "videos" in matching:
        result["videos"] = bool(matching["videos"])
    return result


def saved_rename(saved: dict, config: dict) -> bool:
    """Whether carrying out a saved dry run strips "(1)": as the dry run did."""
    return bool(saved.get("rename", config["rename_numbered"]))


def session_state(saved: dict) -> tuple[bool, bool, int]:
    """(is a dry run, dry run finished, open groups) of a saved session."""
    open_ = sum(g["status"] in ("pending", "skipped") for g in saved["groups"])
    dry = bool(saved.get("dry_run"))
    return dry, dry and (bool(saved.get("finished")) or open_ == 0), open_


def saved_dry_run(saved: dict, rename: bool) -> "DryRun":
    exact, groups = dry_run_from_session(saved)
    result = DryRun(exact_groups=exact, groups=groups, scanned=int(saved.get("scanned", 0)))
    result.to_remove, result.to_rename = planned_changes(exact, groups, rename)
    return result


_MONTHS = mark({1: "Jan", 2: "Feb", 3: "Mar", 4: "Apr", 5: "May", 6: "Jun", 7: "Jul", 8: "Aug", 9: "Sep",
                10: "Oct", 11: "Nov", 12: "Dec"})


def moment(time: datetime) -> str:
    """'05 Mar 2026 14:30', with the month in the language in use (strftime follows the system's)."""
    return tr("{day} {month} {year} {time}", day=f"{time.day:02}", month=tr(_MONTHS[time.month]), year=time.year,
              time=f"{time:%H:%M}")


def session_panel(saved: dict, plan: "DryRun | None") -> SessionPanel:
    """*plan*: what a finished dry run would do (saved_dry_run)."""
    groups = saved["groups"]
    dry, finished, open_ = session_state(saved)
    try:
        when = moment(datetime.fromisoformat(saved.get("updated", "")))
    except ValueError:
        when = tr("earlier")
    panel = SessionPanel(dry=dry, finished=finished, when=when, groups=len(groups),
                         done=sum(g["status"] == "done" for g in groups),
                         skipped=sum(g["status"] == "skipped" for g in groups),
                         ignored=sum(g["status"] == "ignored" for g in groups), open=open_,
                         description=saved.get("matching", {}).get("description"))
    if plan is not None:
        panel.groups = len(groups) + len(saved.get("exact_groups", []))
        panel.to_remove, panel.to_rename = plan.to_remove, plan.to_rename
    return panel


def _plan_text(mode: str, remove: int, rename: int) -> str:
    """What carrying out a dry run does: 'move 3 files to the trash, rename 1'."""
    if mode == "permanent":
        what = trn("permanently delete {n} file", "permanently delete {n} files", remove)
    else:
        what = trn("move {n} file to the trash", "move {n} files to the trash", remove)
    return tr("{what}, rename {n}", what=what, n=rename) if rename else what


def start_screen(target: Path, config: dict, settings: dict, index: FolderIndex,
                 store: SessionStore | None) -> tuple[str, dict | None]:
    """Show folder, saved session and settings.

    Returns (action, saved session) with action one of 'start', 'resume',
    'open_saved' (a finished dry run's groups, still as a dry run),
    'apply_saved' (carry it out, asked first) or 'change'.
    """
    saved = store.load() if store else None
    plan = saved_dry_run(saved, saved_rename(saved, config)) if saved and session_state(saved)[1] else None
    while True:
        saved_dry, saved_finished, open_groups = session_state(saved) if saved else (False, False, 0)
        # With a saved session, the settings that decided its groups are fixed;
        # "n" discards the session and unlocks everything for a new scan.
        session = bool(saved and (open_groups or saved_finished))
        shown = session_settings(settings, saved) if session else settings
        grouped = settings.get("groups") is not None
        scope_images, scope_videos = index.in_scope(target, shown)
        in_scope = scope_images + scope_videos

        # --dry-run on the command line always wins: a saved real session or a
        # finished dry run would delete files, so they can't be continued here.
        forced_dry = bool(config.get("_cli_dry_run"))
        blocked = None
        if forced_dry and session and not saved_dry:
            blocked = tr("--dry-run was given, but the saved session is a real run that would delete files. Start "
                         "keepbest without --dry-run to resume it, or start over to discard it.")
        matching = (saved or {}).get("matching") or {}
        fixed = tr("fixed by the saved session")
        confirms, modes, names = worded(CONFIRM_OPTIONS), worded(MODE_OPTIONS), worded(RENAME_OPTIONS)
        videos, similar, subfolders = worded(VIDEO_OPTIONS), worded(SIMILAR_OPTIONS), worded(SUBFOLDER_OPTIONS)
        cap = session_limit(saved) if session and not saved_finished else None
        strictness, strict_current, strict_unavailable, _ = strictness_choices(config, cap)
        if forced_dry or (session and saved_dry and not saved_finished):
            mode = "dry_run"
        elif session:
            mode = carry_out_mode(config) if saved_finished else resume_mode(saved, config, quiet=True)
        else:
            mode = config["delete_mode"]

        rows = []
        if session:
            stages = session_stages(matching, settings["stages"])
            rows.append(SettingRow("1", tr("Stages"), stage_options(stages), stages, locked=fixed))
        else:
            rows.append(SettingRow("1", tr("Stages"), stage_options(settings["stages"]), settings["stages"]))
        if saved_finished:
            locked_limit = session_limit(saved)
            rows.append(SettingRow("2", tr("Strictness"), {"s": tr("limit {limit}", limit=locked_limit)}, "s",
                                   locked=tr("carried out as the dry run showed")))
        else:
            rows.append(SettingRow("2", tr("Strictness"), strictness, strict_current, unavailable=strict_unavailable))
            if cap is not None:
                rows.append(Note(tr("Stricter than the session's limit ({limit}) works without a new scan; looser "
                                    "needs one.", limit=cap)))
        rows.append(SettingRow("3", tr("Confirm"), confirms, settings["confirm"]))
        if forced_dry:
            rows.append(SettingRow("4", tr("Delete mode"), modes, "dry_run",
                                   locked=tr("--dry-run on the command line")))
        elif session and saved_dry and not saved_finished:
            rows.append(SettingRow("4", tr("Delete mode"), modes, "dry_run",
                                   locked=tr("a dry run resumes as a dry run")))
        elif session:
            rows.append(SettingRow("4", tr("Delete mode"), modes, mode, danger="permanent", unavailable={"dry_run"}))
        else:
            rows.append(SettingRow("4", tr("Delete mode"), modes, mode, danger="permanent"))
        if not serving():   # the apps would open on the server
            rows.append(SettingRow("5", tr("Viewer"), worded(VIEWER_OPTIONS), config["viewer"]))
        if saved_finished:
            rows.append(SettingRow("6", tr("Rename (1)"), names, saved_rename(saved, config),
                                   locked=tr("carried out as the dry run showed")))
        else:
            rows.append(SettingRow("6", tr("Rename (1)"), names, config["rename_numbered"]))
        if session:
            rows.append(SettingRow("7", tr("Videos"), videos, matching.get("videos", settings["videos"]), locked=fixed))
            rows.append(SettingRow("8", tr("Cropped copies"), similar, matching.get("similar", False), locked=fixed))
            rows.append(SettingRow("r", tr("Subfolders"), subfolders, matching.get("recursive", settings["recursive"]),
                                   locked=fixed))
        else:
            rows.append(SettingRow("7", tr("Videos"), videos, settings["videos"]))
            if settings["videos"] and not video_tools_available():
                rows.append(Note(tr("ffmpeg not found: identical video copies are found, remuxes are not.")))
            rows.append(SettingRow("8", tr("Cropped copies"), similar, config["similar_copies"]))
            if config["similar_copies"] and settings["confirm"] == "never":
                rows.append(Note(tr("Cropped copies are always asked about, so with Confirm \"never\" they are not "
                                    "looked for.")))
            elif config["similar_copies"] and not crops.available():
                rows.append(Note(tr("numpy not found: cropped copies can't be looked for.")))
            if not grouped:
                rows.append(SettingRow("r", tr("Subfolders"), subfolders, settings["recursive"]))
        if grouped:
            rows.append(Note(trn("Only files in the same group are compared, every pair by its pixels: {n} group "
                                 "from {program}.",
                                 "Only files in the same group are compared, every pair by its pixels: {n} groups "
                                 "from {program}.",
                                 len(settings["groups"]), program=settings["groups_from"]), style="hint"))
        if session and matching.get("recursive"):
            description = matching.get("description", "").split(" · ", 1)[-1]
            rows.append(SettingRow("f", tr("Folders"), {"d": description}, "d", locked=fixed))
        elif not session and (settings["recursive"] or grouped):
            entries = index.entries(target)
            rows.append(FolderRow("f", tr("Folders"), main_on=ROOT not in settings["excluded"],
                                  chosen=sum(1 for rel, _ in entries if rel not in settings["excluded"]),
                                  total=len(entries)))
        if session:
            rows.append(Note(tr("Locked settings belong to the saved session. Start over to change them all."), style="hint"))
            if settings["excluded"] and settings["excluded"] != shown["excluded"]:
                rows.append(Note(tr("--exclude doesn't apply to this session: it keeps the folders it was scanned "
                                    "with. Start over to use yours.")))
        if mode == "dry_run":
            rows.append(Note(tr("Dry runs change nothing and are not logged; their progress is saved.")))

        primary = None
        if blocked:
            pass
        elif saved and saved_finished:
            # Enter only looks: carrying it out is a button of its own that asks first.
            what = _plan_text(carry_out_mode(config), plan.to_remove, plan.to_rename)
            primary = tr("Open the saved dry run (changes nothing)")
            rows.append(Note(tr("--dry-run was given: the saved dry run can be opened, not carried out.") if forced_dry else
                             tr("Opening it changes nothing; the delete mode applies when you carry it out.")))
        elif saved and open_groups:
            primary = (trn("Resume saved dry run ({n} open group)", "Resume saved dry run ({n} open groups)", open_groups)
                       if saved_dry else
                       trn("Resume saved session ({n} open group)", "Resume saved session ({n} open groups)", open_groups))
        elif in_scope >= 2:
            primary = trn("Start scan ({n} file)", "Start scan ({n} files)", in_scope)
        elif grouped:
            rows.append(Note(tr("Fewer than two files of the groups are still there - nothing to compare.")))
        else:
            hidden_videos = index.in_scope(target, {**shown, "videos": True})[1] - scope_videos
            rows.append(Note(tr("Nothing to scan here - include videos, include subfolders or change the directory.")
                             if hidden_videos else
                             tr("Nothing to scan here - include subfolders or change the directory.")))

        numbers = ("1-4", "6-8") if serving() else ("1-8",)
        settings_menu = [(keys, tr("Next choice (not greyed-out ones)") if session else tr("Next choice for a setting"))
                         for keys in numbers]
        if grouped:
            settings_menu.append(("f", tr("Choose folders to leave out")))
        elif not session:
            settings_menu.append(("r", tr("Toggle subfolders")))
            if settings["recursive"]:
                settings_menu.append(("f", tr("Choose folders")))
        groups_menu = [(tr("Settings"), settings_menu)]
        if saved:
            session_menu = [("n", tr("Start over: discard the session, unlock all settings"))]
            if saved_finished and not forced_dry:
                session_menu.insert(0, ("a", tr("Carry it out: {what}", what=what)))
            groups_menu.append((tr("Session"), session_menu))
        groups_menu.append((tr("Navigate"), ([] if grouped else [("c", tr("Change directory"))])
                            + ([] if serving() else [("q", tr("Quit"))])))

        choice = ask(StartScreen(
            prompt=tr("Action: "), primary=primary, menu=groups_menu, target=target, in_scope=in_scope,
            scope_videos=scope_videos,
            more_in_subfolders=0 if shown["recursive"] or session else
            sum(index.in_scope(target, {**shown, "recursive": True, "excluded": {ROOT}})),
            panel=session_panel(saved, plan) if saved else None,
            mode=mode, rows=rows, blocked=blocked, nothing_to_scan=in_scope < 2,
            groups=len(settings["groups"]) if grouped else 0, groups_from=settings.get("groups_from", "")))
        if choice == "" and blocked:
            warn(blocked)
        elif choice == "":
            if saved and saved_finished:
                return "open_saved", saved
            if saved and open_groups:
                return "resume", saved
            if in_scope >= 2:
                return "start", None
        elif choice == "q":
            exit_script()
        elif grouped and choice == "f":
            choose_folders(target, index, settings)
        elif grouped and choice in ("c", "r"):
            warn(tr("Unknown option."))
        elif choice == "c":
            return "change", None
        elif choice == "a" and saved and saved_finished and not forced_dry:
            return "apply_saved", saved
        elif choice == "n" and saved:
            if confirm(tr("Discard the saved session for this folder?"), tone="warn"):
                store.delete()
                saved = plan = None
                info(tr("Saved session discarded - all settings can be changed now; Enter starts a new scan."))
        elif session and choice in ("1", "7", "8", "r", "f"):
            warn(tr("That setting belongs to the saved session. Start over to change all settings."))
        elif choice == "2" and saved_finished:
            warn(tr("A finished dry run is carried out as it showed. Start over to change all settings."))
        elif choice == "1":
            settings["stages"] = _cycle(settings["stages"], STAGE_OPTIONS)
        elif choice == "2":
            nxt = _cycle_available(strict_current, strictness, strict_unavailable)
            if nxt in STRICTNESS_PRESETS:
                config["strictness"], config["max_pixel_diff"] = nxt, None
            elif nxt == "saved":
                config["max_pixel_diff"] = cap
            if cap is not None and nxt == strict_current:
                warn(tr("Only stricter than the session's limit ({limit}) is possible without a new scan.",
                        limit=cap))
        elif choice == "3":
            settings["confirm"] = _cycle(settings["confirm"], CONFIRM_OPTIONS)
        elif choice == "4":
            if forced_dry:
                warn(tr("--dry-run was given on the command line: this run deletes nothing."))
            elif session and saved_dry and not saved_finished:
                warn(tr("A dry run resumes as a dry run. Start over to change all settings."))
            else:
                unavailable = {"dry_run"} if session else set()
                config["delete_mode"] = _cycle_available(mode, MODE_OPTIONS, unavailable)
                if config["delete_mode"] == "permanent":
                    warn(tr("Files will be deleted permanently, not moved to the trash."))
        elif choice == "5":
            config["viewer"] = _cycle(config["viewer"], VIEWER_OPTIONS)
        elif choice == "6":
            if saved_finished:
                warn(tr("A finished dry run is carried out as it showed. Start over to change all settings."))
            else:
                config["rename_numbered"] = not config["rename_numbered"]
        elif choice == "7":
            settings["videos"] = not settings["videos"]
        elif choice == "8":
            config["similar_copies"] = not config["similar_copies"]
        elif choice == "r":
            settings["recursive"] = not settings["recursive"]
        elif choice == "f" and settings["recursive"]:
            choose_folders(target, index, settings)
        else:
            warn(tr("Unknown option."))


# --- running -----------------------------------------------------------------
def show_summary(stats: Stats, delete_mode: str, action_log: ActionLog | None = None,
                  note: str | None = None, totals_note: str | None = None) -> None:
    show("summary", stats=stats, delete_mode=delete_mode,
         log_entries=action_log.entries if action_log is not None else 0,
         log_path=action_log.path if action_log is not None else None, note=note, totals_note=totals_note)


@dataclass
class DryRun:
    """What a finished dry run found and decided, so it can be carried out without a rescan."""
    exact_groups: list[ExactGroup] = field(default_factory=list)
    groups: list[Group] = field(default_factory=list)
    scanned: int = 0
    to_remove: int = 0
    to_rename: int = 0

    @property
    def has_changes(self) -> bool:
        return bool(self.to_remove or self.to_rename)


def real_delete_mode(base_config: dict) -> str:
    """The configured delete mode, or 'trash' if the configured one is a dry run too."""
    mode = base_config.get("_configured_delete_mode", base_config.get("delete_mode", "trash"))
    return "trash" if mode == "dry_run" else mode


def _summary_text(stats: Stats) -> str:
    return (f"{stats.exact_deleted + stats.remux_deleted + stats.similar_deleted} removed, {stats.renamed} renamed, "
            f"{stats.groups_skipped} skipped, {stats.groups_ignored} marked not duplicates, {stats.failed} failed")


def _keep_the_rest(store: SessionStore | None, ctx: RunContext) -> None:
    """Carrying out a dry run stopped early: its saved copy keeps what is left to do."""
    saved = store.load() if store is not None and ctx.now else None
    if saved is None:
        return
    rest = remaining_dry_run(saved, ctx.now)
    if rest is None:
        store.delete()
    else:
        store.save(rest)


def run_scan(target: Path, config: dict, settings: dict, index: FolderIndex,
             store: SessionStore | None, resume: dict | None = None,
             from_dry: DryRun | None = None, open_overview: bool = False) -> tuple[Stats, bool, DryRun | None]:
    """Run a new scan, resume a saved one, or carry out a finished dry run.

    Returns (stats, quit_requested, dry_run_result). The last one is only set
    after a dry run (new or resumed) that finished normally.
    """
    dry = config["delete_mode"] == "dry_run"
    if config.get("_cli_dry_run") and not dry:  # safety net: the screens never get here
        raise RuntimeError("--dry-run was given, but a real run was about to start")
    applying = from_dry is not None
    # Applying asks nothing, so it saves nothing new. The saved dry run is only
    # deleted once applying has finished, so an interrupted apply can be repeated.
    ctx_store = None if applying else store

    fresh = resume is None and from_dry is None
    grouped = settings.get("groups") is not None
    if not fresh:
        files = []
    elif grouped:
        files = group_files(settings)
    else:
        with transient(tr("Reading the folders...")) as status:
            files = find_images(target, settings["recursive"], settings["excluded"], settings["videos"], status.now)
    if fresh:
        scanned = len(files)
    else:
        scanned = from_dry.scanned if from_dry else int(resume.get("scanned", 0))
    # A resumed session continues its running totals.
    stats = stats_from_session(resume, scanned) if resume else Stats(scanned=scanned)
    limit, preset = resolve_limit(config)
    if resume and limit >= session_limit(resume):  # a looser limit doesn't apply to a saved session
        limit, preset = session_limit(resume), "session"
    kind = ("resumed dry run" if resume and dry else "resumed session" if resume
            else "dry run applied" if applying else "new scan")
    action_log = ActionLog(
        None if dry else resolve_log_path(config["log_file"]),
        f"{NAME} {__version__} · folder {target} · mode {config['delete_mode']} · "
        f"limit {limit} ({preset}) · {kind}",
    )
    journal = Journal(None if dry else resolve_journal_path(config.get("journal_file")))
    ctx = RunContext(
        action_log, ctx_store,
        # only saved with a session: without one (--auto), its count of folders would read the folder again
        matching=resume.get("matching") if resume
        else matching_settings(config, settings, target, index) if ctx_store is not None else None,
        created=resume.get("created") if resume else None,
        rename=config["rename_numbered"], dry=dry, scanned=scanned, journal=journal,
    )
    if grouped:   # the files can be anywhere: marks by their whole path, in the state folder
        ctx.ignores = IgnoreList(Path("/"), enabled=not settings.get("no_ignore", False),
                                 file=state_dir() / GROUPS_IGNORE_FILE)
    else:
        ctx.ignores = IgnoreList(target, enabled=not settings.get("no_ignore", False))
    ctx.stats = stats
    totals_note = None
    if resume and resume.get("stats"):
        try:
            since = moment(datetime.fromisoformat(resume.get("created", "")))
        except ValueError:
            since = tr("the first run")
        totals_note = tr("Totals for the whole session since {since}, including earlier runs.", since=since)

    def rel(path: Path) -> str:
        try:
            return str(path.relative_to(target))
        except ValueError:
            return str(path)

    journal.start(target)
    try:
        keep_session = False
        if resume:
            info("\n" + tr("Opening the saved dry run for {target} - it changes nothing", target=target) if open_overview
                 else "\n" + tr("Resuming the saved dry run for {target}", target=target) if dry
                 else "\n" + tr("Resuming the saved session for {target}", target=target))
            keep_session = resume_review(resume, config, settings["confirm"], stats, rel, ctx, open_overview)
        elif from_dry:
            info("\n" + tr("Applying the dry run for real ({mode}) - no rescan",
                           mode=tr(MODE_OPTIONS[config["delete_mode"]])))
            apply_dry_run(from_dry.exact_groups, from_dry.groups, config, stats, rel, ctx)
        else:
            videos = sum(1 for f in files if is_video(f))
            found = tr("{images} and {videos}", images=trn("{n} image", "{n} images", len(files) - videos),
                       videos=trn("{n} video", "{n} videos", videos))
            if grouped:
                info("\n" + tr("Comparing {files} in {groups}, below {target}", files=found, target=target,
                               groups=trn("{n} group from {program}", "{n} groups from {program}",
                                          len(settings["groups"]), program=settings["groups_from"])))
            else:
                info("\n" + tr("Scanning {files} in {target}", files=found, target=target))
            stages = set(settings["stages"].split(","))
            remaining, exact_groups, remux_groups = files, [], []

            def hints() -> list[list[Path]] | None:
                return later_groups(settings["groups"], exact_groups, ctx.renamed) if grouped else None

            if "1" in stages:
                remaining, exact_groups = find_exact_duplicates(
                    files, config, stats, rel, ctx, settings["groups"] if grouped else None,
                    ask=settings["confirm"] != "never", stages=stages)
                ctx.exact_groups = exact_groups
            if "2" in stages:
                remaining, remux_groups = find_remuxes(remaining, config, settings["confirm"], stats, rel, ctx,
                                                       hints())
            ctx.exact_groups = exact_groups + remux_groups
            remaining = [f for f in remaining if not is_video(f)]  # visual matching is for images only
            if "3" in stages:
                if len(remaining) > 1:
                    keep_session, groups = find_similar_images(remaining, config, settings["confirm"],
                                                               stats, rel, ctx, hints())
                    ctx.groups = groups
                else:
                    warn("\n" + tr("Not enough images left for a visual comparison."))
    except UserQuit:
        ctx.flush()
        journal.end(1 if stats.failed else 0, interrupted=False)
        warn("\n" + tr("Stopped by user."))
        note = None
        if ctx.has_saved_session:
            if confirm(tr("Save progress so you can continue this comparison later?"), default=True):
                note = tr("Progress saved - choose this folder again to resume.")
            else:
                store.delete()
                note = tr("Saved progress deleted.")
        action_log.end(f"quit by user · {_summary_text(stats)}")
        show_summary(stats, config["delete_mode"], action_log, note, totals_note)
        return stats, True, None
    except KeyboardInterrupt:
        ctx.flush()
        if applying:
            _keep_the_rest(store, ctx)
        journal.end(130, interrupted=True)
        action_log.end(f"interrupted · {_summary_text(stats)}")
        note = None
        if ctx.has_saved_session:
            note = tr("Progress saved - run keepbest on this folder again to resume.")
        elif applying and store is not None and store.load() is not None:
            note = tr("The saved dry run is still there - carry it out again to finish; files already handled are "
                      "skipped.")
        elif fresh:
            note = tr("Stopped early, and there is nothing to resume: the next run starts over.")
        blank()
        show_summary(stats, config["delete_mode"], action_log, note, totals_note)
        raise
    except Exception:  # the page stays to show it, so the run must not look unfinished
        ctx.flush()
        if applying:
            _keep_the_rest(store, ctx)
        journal.end(1, interrupted=False)
        action_log.end(f"stopped on an error · {_summary_text(stats)}")
        raise

    journal.end(1 if stats.failed else 0, interrupted=False)
    if grouped and not dry:   # the next pass (Back to settings) knows the kept files by their new names
        removed = [g for g in ctx.exact_groups if not any(p.exists() for p in g.paths[1:])]
        settings["groups"] = later_groups(settings["groups"], removed, ctx.renamed)
        index.fix(target, list(dict.fromkeys(f for g in settings["groups"] for f in g)))
    note = None
    result = None
    if dry and from_dry is None:
        result = DryRun(exact_groups=ctx.exact_groups, groups=ctx.groups or [], scanned=scanned)
        result.to_remove, result.to_rename = planned_changes(result.exact_groups, result.groups, ctx.rename)
        if store is not None:
            if result.has_changes:
                ctx.save(finished=True)  # kept until it is carried out
                if config.get("_cli_dry_run"):
                    note = tr("Dry run saved - to carry it out without a rescan, start keepbest on this folder "
                              "again without --dry-run and carry it out from the start screen.")
                else:
                    note = tr("Dry run saved - it can also be carried out later from the start screen.")
            else:
                store.delete()
    elif store is not None:
        if keep_session:
            note = tr("Session kept - choose this folder again to review the skipped groups.")
        else:
            store.delete()
    action_log.end(f"finished · {_summary_text(stats)}")
    show_summary(stats, config["delete_mode"], action_log, note, totals_note)
    return stats, False, result


def normalize_excluded(target: Path, folders) -> set[str]:
    result = set()
    for folder in folders or ():
        path = expand(folder)
        # "sub/../sub" or "../other" are tidied up first, so they match the folder
        # they name, or are reported when they lead outside the scanned folder.
        path = path.resolve() if path.is_absolute() else Path(os.path.normpath(target / path))
        try:
            path = path.relative_to(target)
        except ValueError:
            warn(tr("--exclude {folder} is not inside {target}, ignored.", folder=folder, target=target))
            continue
        rel = path.as_posix().strip("/") or ROOT
        if rel != ROOT and not (target / rel).is_dir():
            warn(tr("--exclude {folder}: no such folder in {target}, ignored.", folder=folder, target=target))
            continue
        result.add(rel)
        if rel != ROOT:  # like the folder list: a folder takes its subfolders along
            for root, dirs, _ in os.walk(target / rel, followlinks=False):
                dirs[:] = [d for d in dirs if not _passed_over(d)]
                result.update((Path(root) / d).relative_to(target).as_posix() for d in dirs)
    return result


def run(initial: Path | None, base_config: dict, base_settings: dict, auto: bool, exclude=(),
        groups: tuple[list[list[Path]], str] | None = None) -> int:
    """The whole program after the command line. *initial* None (a page started
    from the app menu) asks for the folder first. *groups* (``--groups``, from
    ``load_groups``): only files in the same group are compared, no folder."""
    index = FolderIndex()
    use_sessions = bool(base_config.get("save_sessions", True)) and not auto
    if groups is not None:
        return run_groups(*groups, base_config, base_settings, auto, index, exclude)

    if auto:
        target = expand(initial).resolve()
        if not target.is_dir():
            error(tr("Not a directory: {target}", target=target))
            return 2
        if is_protected(target):
            error(protected_message(target))
            return 2
        other = running.claim(target)
        if other is not None:
            error(running.busy_message(other))
            return 2
        settings = {**base_settings, "excluded": normalize_excluded(target, exclude)}
        stats, _, _ = run_scan(target, dict(base_config), settings, index, store=None)
        return 1 if stats.failed else 0

    target = resolve_directory(initial, index)
    config = dict(base_config)
    settings = {**base_settings, "excluded": normalize_excluded(target, exclude)}
    while True:
        try:
            store = SessionStore(target) if use_sessions else None
            action, saved = start_screen(target, config, settings, index, store)
            if action == "change":
                changed = resolve_directory(None, index, allow_cancel=True, start=target)
                if changed is None:
                    info(tr("Keeping the current folder."))
                else:
                    target = changed
                    settings["excluded"] = set()  # folder choices belong to the old folder
                    success(tr("Switched to {target}.", target=target))
                continue

            current().start_afresh()
            choice = None
            freed = 0  # by the real run: shown with media-optimizer's numbers
            # A saved session continues with the folders it was scanned with.
            run_settings = session_settings(settings, saved) if action != "start" else settings
            if action == "apply_saved":
                run_config = {**config, "rename_numbered": saved_rename(saved, config)}
                stats = carry_out_dry_run(target, run_config, base_config, run_settings, index, store,
                                          saved_dry_run(saved, run_config["rename_numbered"]),
                                          mode=carry_out_mode(config))
                if stats is None:  # declined
                    continue
                real_run = True
                freed = stats.space_saved
            else:
                run_config = config
                if action == "resume":
                    run_config = {**config, "delete_mode": resume_mode(saved, config)}
                elif action == "open_saved":
                    run_config = {**config, "delete_mode": "dry_run"}
                if run_config["delete_mode"] == "permanent" and not confirm_permanent():
                    continue
                try:
                    stats, quit_requested, dry_result = run_scan(
                        target, run_config, run_settings, index, store, open_overview=action == "open_saved",
                        resume=saved if action in ("resume", "open_saved") else None)
                finally:
                    index.clear()  # files were removed or renamed, recount on the next screen
                if quit_requested:
                    exit_script(1 if stats.failed else 0)
                real_run = run_config["delete_mode"] != "dry_run"
                freed = stats.space_saved if real_run else 0
                # Started with --dry-run, nothing is carried out in this run; the saved
                # dry run can be carried out by starting again without it.
                if dry_result is not None and dry_result.has_changes and not config.get("_cli_dry_run"):
                    outcome = continue_after_dry_run(target, config, base_config, run_settings, index, store,
                                                     dry_result)
                    real_run = isinstance(outcome, Stats)  # it was carried out
                    choice, freed = (None, outcome.space_saved) if real_run else (outcome, 0)
                    if real_run:
                        stats = outcome   # the exit code says whether removing failed

            if choice is None:
                choice = end_menu(target, run_settings, index, offer_optimizer=real_run, freed=freed)
            if choice == "change":
                changed = resolve_directory(None, index, allow_cancel=True, start=target)
                if changed is not None:
                    target = changed
                    settings["excluded"] = set()
                    success(tr("Switched to {target}.", target=target))
            elif choice != "back":
                exit_script(1 if stats.failed else 0)
        except BackToStart:   # a server's page: stopped, left the review, or opened again
            current().stopped()
            index.clear()


def run_groups(groups: list[list[Path]], sender: str, base_config: dict, base_settings: dict, auto: bool,
               index: FolderIndex, exclude=()) -> int:
    """A ``--groups`` run: the files another program (picktag) found together. No
    folder to choose or change and no saved sessions; the folder lock covers the
    folder all files are in, so no other run deletes among them meanwhile."""
    if not groups:
        info(tr("No groups from {sender} with two or more files left - nothing to compare.", sender=sender))
        return 0
    target = groups_folder(groups)
    other = running.claim(target)
    if other is not None:
        error(running.busy_message(other))
        return 2
    index.fix(target, list(dict.fromkeys(f for g in groups for f in g)))
    remembered = load_groups_excluded(target)
    excluded = normalize_excluded(target, exclude) if exclude else set(remembered)
    shown = set(excluded)   # --exclude is for this run only: only a change on the page is remembered
    settings = {**base_settings, "recursive": True, "excluded": excluded, "groups": groups,
                "groups_from": sender, "groups_base": target}
    if excluded:
        info(trn("{n} folder left out.", "{n} folders left out.", len(excluded)) if exclude else
             trn("{n} folder left out, as last time.", "{n} folders left out, as last time.", len(excluded)))
    if auto:
        stats, _, _ = run_scan(target, dict(base_config), settings, index, store=None)
        return 1 if stats.failed else 0
    config = dict(base_config)
    while True:
        action, _ = start_screen(target, config, settings, index, None)
        if settings["excluded"] != shown:
            save_groups_excluded(target, settings["excluded"], remembered)
            remembered = shown = set(settings["excluded"])
        if config["delete_mode"] == "permanent" and not confirm_permanent():
            continue
        stats, quit_requested, dry_result = run_scan(target, config, settings, index, None)
        index.clear()
        if quit_requested:
            exit_script(1 if stats.failed else 0)
        choice = None
        if dry_result is not None and dry_result.has_changes and not config.get("_cli_dry_run"):
            outcome = continue_after_dry_run(target, config, base_config, settings, index, None, dry_result,
                                             can_change=False)
            if isinstance(outcome, Stats):
                stats = outcome   # the exit code says whether removing failed
            else:
                choice = outcome
        if choice is None:
            choice = end_menu(target, settings, index, offer_optimizer=False, can_change=False)
        if choice != "back":
            exit_script(1 if stats.failed else 0)


def end_menu(target: Path, settings: dict, index: FolderIndex, offer_optimizer: bool, freed: int = 0,
             can_change: bool = True) -> str:
    """The menu after a run. Returns 'back', 'change' or 'quit'.

    After a real run, media-optimizer is offered for the same folder if it is
    installed; its page leads back to this one, so it needs keepbest's page.
    When it exits, this menu comes back for a new run. *freed* is what the run
    freed, added up with what media-optimizer saves.
    """
    optimizer = bool(offer_optimizer and page_address() and handoff.available())
    while True:
        groups = []
        if optimizer:
            groups.append((tr("Next"), [("m", tr("Optimize this folder with media-optimizer (on its page)"))]))
        change = [("c", tr("Change directory"))] if can_change else []
        if serving():   # it doesn't end: Enter leads back
            groups.append((tr("Navigate"), change))
            answer = ask(EndScreen(prompt=tr("Action: "), primary=tr("Back to settings"), menu=groups)) or "b"
        else:
            groups.append((tr("Navigate"), [("b", tr("Back to settings (scan again)")), *change, ("q", tr("Quit"))]))
            answer = ask(EndScreen(prompt=tr("Action: "), primary=tr("Quit"), menu=groups))
        if answer == "m" and optimizer:
            run_optimizer(target, settings, freed)
            index.clear()  # media-optimizer converts and renames files
            optimizer = False
            continue
        if answer in ("", "q", "b") or (answer == "c" and can_change):
            return {"b": "back", "c": "change"}.get(answer, "quit")
        warn(tr("Unknown option."))  # a typo must not end the program



def run_optimizer(target: Path, settings: dict, freed: int = 0) -> None:
    check_stop()
    banner(tr("Next · media-optimizer"), step="optimizer")  # a step of its own on the page, as keepbest's stages
    info(tr("Starting media-optimizer on {target}.", target=target))
    if not settings["recursive"]:
        info(tr("It gets the same choice: only the main folder, no subfolders."))
    elif settings["excluded"]:
        info(trn("It gets the same folder choice: {n} folder left out.",
                 "It gets the same folder choice: {n} folders left out.", len(settings["excluded"])))
    # Its page takes over this tab and leads back here.
    show("tool_start", name="media-optimizer", handoff=True, command=f"media-optimizer run {target} --web")
    with tempfile.TemporaryDirectory(prefix=f"{NAME}_mo_") as tmp:
        results_file = Path(tmp) / "results.json"
        code = handoff.run(target, lambda line: show("tool_line", text=line), page_address(),
                           settings["recursive"], settings["excluded"], results_file=results_file)
        results = handoff.summary(handoff.read_results(results_file), freed)
    show("tool_end", code=code, results=results)
    blank()
    if handoff.stopped_from_terminal():
        raise KeyboardInterrupt  # the tab is on the page that just went away: nobody would answer here
    if code == 127:
        # The home folder is shared: one installed on the host is on PATH here, its Python isn't.
        error(tr("media-optimizer could not be started.") + (
            " " + tr("It is installed outside this container: install it inside it too.")
            if container.container() else ""))
    elif results is None and code == 0:
        info(tr("media-optimizer was closed without a run."))  # a run writes its results
    success(tr("Back in {name}. Scan again or change the directory.", name=NAME) if serving() else
            tr("Back in {name}. Scan again, quit or change the directory.", name=NAME))


def confirm_permanent() -> bool:
    """Asked once before an interactive run deletes permanently: only the groups
    you decide on are asked about one by one, everything else is not."""
    warn("\n" + tr("Permanent mode: files are deleted for good, not moved to the trash. Identical copies, remuxes "
                   "and clear matches are removed without asking; only the groups you decide on ask again."))
    if confirm(tr("Delete permanently?"), tone="danger"):
        return True
    info(tr("Nothing started."))
    return False


def resume_mode(saved: dict, config: dict, quiet: bool = False) -> str:
    """A session continues the way it was started: a dry run as a dry run, a
    real run never as a dry run (its earlier deletions already happened)."""
    if saved.get("dry_run"):
        mode = "dry_run"
        if config["delete_mode"] != mode and not quiet:
            info(tr("The saved session is a dry run, so it continues as a dry run."))
    else:
        mode = config["delete_mode"] if config["delete_mode"] != "dry_run" else real_delete_mode(config)
        if config["delete_mode"] == "dry_run" and not quiet:
            info(tr("The saved session is a real run, so it continues with: {mode}.",
                    mode=tr(MODE_OPTIONS[mode])))
    return mode


def carry_out_dry_run(target: Path, config: dict, base_config: dict, settings: dict,
                      index: FolderIndex, store, dry: DryRun, mode: str | None = None) -> Stats | None:
    """Apply a dry run for real, after a yes (default no) in every mode. None if declined."""
    real_mode = mode or real_delete_mode(base_config)
    if real_mode == "permanent":
        if not confirm(permanent_question(dry.to_remove), tone="danger"):
            return None
    else:
        what = _plan_text(real_mode, dry.to_remove, dry.to_rename)
        if not confirm(tr("Carry out the dry run: {what}?", what=what), tone="warn"):
            info(tr("Nothing changed - the dry run stays saved.") if store is not None else tr("Nothing changed."))
            return None
    real_config = {**config, "delete_mode": real_mode}
    try:
        stats, quit_requested, _ = run_scan(target, real_config, settings, index, store, from_dry=dry)
    finally:
        index.clear()
    if quit_requested:
        exit_script(1 if stats.failed else 0)
    return stats


def continue_after_dry_run(target: Path, config: dict, base_config: dict, settings: dict,
                           index: FolderIndex, store, dry: DryRun, can_change: bool = True) -> str | Stats:
    """Offer to carry out a finished dry run without rescanning.

    Returns 'back' or 'change' when the user navigates away, the real run's
    Stats after it has been done (the normal end menu follows).
    """
    real_mode = real_delete_mode(base_config)
    while True:
        choice = after_dry_run_menu(dry, real_mode, can_open=store is not None, can_change=can_change)
        if choice == "quit":
            if store is not None:
                info(tr("The dry run stays saved - choose this folder again to carry it out."))
            exit_script(0)
        if choice in ("back", "change"):
            return choice
        if choice == "open" and store is not None and store.load() is not None:
            # its groups again, still a dry run: decisions can change, nothing is touched
            _, quit_requested, result = run_scan(target, {**config, "delete_mode": "dry_run"}, settings, index,
                                                 store, resume=store.load(), open_overview=True)
            if quit_requested:
                exit_script(0)
            dry = result or dry
            continue
        if choice != "apply":
            warn(tr("Unknown option."))
            continue
        stats = carry_out_dry_run(target, config, base_config, settings, index, store, dry)
        if stats is not None:
            return stats


def after_dry_run_menu(dry: DryRun, real_mode: str, can_open: bool = True, can_change: bool = True) -> str:
    """Offer to carry out the dry run (asked first). Returns 'apply', 'open', 'back', 'change' or 'quit'."""
    what = _plan_text(real_mode, dry.to_remove, dry.to_rename)
    menu = [(tr("Navigate"), [("b", tr("Back to settings"))] + ([("c", tr("Change directory"))] if can_change else [])
             + ([] if serving() else [("q", tr("Quit"))]))]
    if can_open:
        menu.insert(0, (tr("Dry run"), [("o", tr("Open its groups again (still a dry run, changes nothing)"))]))
    answer = ask(AfterDryRunScreen(
        prompt=tr("Action: "), primary=tr("Carry it out: {what}", what=what), menu=menu, real_mode=real_mode))
    if answer == "c" and not can_change:
        return "unknown"
    return {"": "apply", "o": "open", "b": "back", "c": "change", "q": "quit"}.get(answer, "unknown")
