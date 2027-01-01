"""The terminal front end: draws the messages front.py is told to show. The
default whenever no other front end is set, which is --auto; on the page it
keeps a log of the run in the terminal (web.py). It asks nothing."""

from __future__ import annotations

from .core_logic import CONFIRM_OPTIONS, PRESET_NAMES, decimal, format_size
from .front import Front
from .i18n import tr, trn
from .ui import Column, StyleUI, badge, dim, error, info, print_banner, print_table, progress, success, transient, warn

_TONES = {"ok": "GREEN", "bad": "RED", "note": "CYAN", "warn": "YELLOW"}


# --- badges ----------------------------------------------------------------------
def mode_badge(delete_mode: str) -> str:
    return {
        "dry_run": badge(tr("DRY RUN"), StyleUI.CYAN),
        "trash": badge(tr("TRASH"), StyleUI.YELLOW),
        "permanent": badge(tr("PERMANENT"), StyleUI.RED),
    }.get(delete_mode, badge(delete_mode.upper(), StyleUI.WHITE))


def verdict(group) -> str:
    if group.similar:
        return badge(tr("SIMILAR"), StyleUI.YELLOW)
    if group.ask:
        return badge(tr("DIFFERENT FOLDERS"), StyleUI.YELLOW)
    if group.borderline:
        return badge(tr("BORDERLINE"), StyleUI.YELLOW)
    return badge(tr("CONFIDENT"), StyleUI.GREEN)


def _tracks_badge(group) -> str:
    if group.tracks == "reordered":
        return badge(tr("TRACK ORDER"), StyleUI.YELLOW) + " "
    if group.tracks == "playback":
        return badge(tr("PLAYS DIFFERENTLY"), StyleUI.YELLOW) + " "
    if group.tracks == "same":
        return ""
    return badge(tr("TRACKS DIFFER"), StyleUI.YELLOW) + " "


# --- groups ----------------------------------------------------------------------
def _exact_heading(group, number: int, total: int, tracks: bool = False) -> None:
    extra = _tracks_badge(group) if tracks else ""
    if group.kind == "remux":
        label = badge(tr("REMUX"), StyleUI.CYAN)
        detail = tr("same video stream in different containers")
    else:
        label = badge(tr("IDENTICAL"), StyleUI.MAGENTA)
        detail = tr("{size} each", size=format_size(group.files[0]["size"]))
    detail = trn("{n} file", "{n} files", len(group.files)) + f" · {detail}"
    print(f"\n{StyleUI.BOLD}[{number}/{total}]{StyleUI.RESET} {label} {extra}{detail}")


def _exact_table(group, rel, keep_index: int | None = 0, dry: bool = False) -> None:
    """*keep_index* None: every file stays. (*dry* matters on the page only.)"""
    remux = group.kind == "remux"
    rows = []
    for i, f in enumerate(group.files):
        kept = i == keep_index
        if keep_index is None:
            action = (tr("KEEP"), StyleUI.GREEN)
        else:
            action = (tr("KEEP"), StyleUI.GREEN) if kept else (tr("DEL"), StyleUI.RED)
        row = [("▶", StyleUI.GREEN + StyleUI.BOLD) if kept else " ",
               (f"[{i}]", "key"),
               action,
               (rel(f["path"]), StyleUI.BOLD) if kept else rel(f["path"])]
        if remux:
            row += [format_size(f["size"]), (f.get("streams", ""), StyleUI.GRAY)]
        rows.append(row)
    columns = [Column(""), Column("#"), Column(tr("Action")), Column(tr("File"), flex=True)]
    if remux:
        columns += [Column(tr("Size"), align="right"), Column(tr("Streams"), optional=True)]
    print_table(columns, rows)


def _group_table(group, rel, keep_index: int = 0, done: bool = False, dry: bool = False) -> None:
    rows = []
    for i, (meta, diff) in enumerate(zip(group.images, group.diffs)):
        kept = i == keep_index
        if done:
            action = (tr("KEPT"), StyleUI.GREEN) if kept else (tr("GONE"), StyleUI.GRAY)
        else:
            action = (tr("KEEP"), StyleUI.GREEN) if kept else (tr("DEL"), StyleUI.RED)
        if diff is None:
            diff_cell = ("—", StyleUI.GRAY)
        else:
            diff_cell = (str(diff), StyleUI.YELLOW if diff > group.borderline_above else StyleUI.GREEN)
        rows.append([
            ("▶", StyleUI.GREEN + StyleUI.BOLD) if kept else " ",
            (f"[{i}]", "key"),
            action,
            (rel(meta["path"]), StyleUI.BOLD) if kept else rel(meta["path"]),
            (meta["format"], StyleUI.MAGENTA),
            ({True: tr("lossless"), None: tr("unknown")}.get(meta["lossless"], tr("lossy")), StyleUI.GRAY),
            f"{meta['width']}x{meta['height']}",
            format_size(meta["size"]),
            (decimal(meta["bpp"], 2), StyleUI.GRAY),
            diff_cell,
        ])
    print_table([
        Column(""), Column("#"), Column(tr("Action")), Column(tr("File"), flex=True, min_width=16),
        Column(tr("Fmt")), Column(tr("Type"), optional=True), Column(tr("Resolution"), align="right"),
        Column(tr("Size"), align="right"), Column(tr("BPP"), align="right", optional=True),
        Column(tr("Diff"), align="right"),
    ], rows)


def _group_heading(group) -> str:
    return (f"{verdict(group)} " + tr("worst difference {worst} of {limit} allowed", worst=group.worst, limit=group.limit)
            + f" {StyleUI.GRAY}{tr('(0 = pixel-identical)')}{StyleUI.RESET}")


# --- messages --------------------------------------------------------------------
# core_logic's labels: the column is as wide as the longest in the language.
_LABELS = ("Kept", "Would delete", "Trashed", "Deleted", "Name taken", "Would rename", "Not renamed", "Renamed")


def _outcome(symbol: str, label: str, tone: str, name: str) -> None:
    color = getattr(StyleUI, _TONES[tone])
    width = max(len(tr(text)) for text in _LABELS) + 1
    print(f"  {color}{symbol} {label:<{width}}{StyleUI.RESET}{name}")


def _summary(stats, delete_mode: str, log_entries: int = 0, log_path=None,
             note: str | None = None, totals_note: str | None = None) -> None:
    dry = delete_mode == "dry_run"

    def line(*entries) -> None:
        print("  " + "   ".join(f"{style}{label}: {value}{StyleUI.RESET if style else ''}"
                                for style, label, value in entries))

    print_banner(tr("Summary - dry run") if dry else tr("Summary"))
    remuxed = [(StyleUI.GREEN, tr("Remuxed videos to remove") if dry else tr("Remuxed videos removed"),
                stats.remux_deleted)] if stats.remux_deleted else []
    line(("", tr("Scanned"), stats.scanned),
         (StyleUI.GREEN, tr("Exact copies to remove") if dry else tr("Exact copies removed"), stats.exact_deleted),
         *remuxed,
         (StyleUI.GREEN, tr("Identical images to remove") if dry else tr("Identical images removed"),
          stats.similar_deleted))
    ignored = [(StyleUI.MAGENTA, tr("Not duplicates"), stats.groups_ignored)] if stats.groups_ignored else []
    line((StyleUI.GREEN, tr("To rename") if dry else tr("Renamed"), stats.renamed),
         (StyleUI.YELLOW, tr("Groups skipped"), stats.groups_skipped), *ignored,
         (StyleUI.RED, tr("Failed"), stats.failed),
         (StyleUI.BOLD, tr("Space that would be freed") if dry else tr("Space freed"), format_size(stats.space_saved)))
    if totals_note:
        print(f"  {StyleUI.GRAY}{totals_note}{StyleUI.RESET}")
    if dry:
        print(f"  {StyleUI.GRAY}{tr('Nothing was deleted or renamed.')}{StyleUI.RESET}")
    if log_entries:
        print(f"  {StyleUI.GRAY}{trn('Log ({n} entry):', 'Log ({n} entries):', log_entries)} {log_path}{StyleUI.RESET}")
    if note:
        print(f"  {StyleUI.CYAN}{note}{StyleUI.RESET}")


def _stage3_header(limit: int, preset: str, confirm_mode: str, delete_mode: str) -> None:
    print(tr("Limit {limit} ({preset})", limit=limit, preset=tr(PRESET_NAMES[preset])) + " · "
          + tr("Confirm: {choice}", choice=tr(CONFIRM_OPTIONS[confirm_mode])) + f"   {mode_badge(delete_mode)}")


def _folder_header(header) -> None:
    print_banner(trn("Choose folders to scan ({n} subfolder)", "Choose folders to scan ({n} subfolders)", header.count))
    if header.main_on:
        print(f"  [{StyleUI.GREEN}  m{StyleUI.RESET}] {StyleUI.GREEN}[✓]{StyleUI.RESET} {StyleUI.BOLD}{tr('Main folder')}{StyleUI.RESET}"
              f"  {StyleUI.GRAY}{header.files_text}{StyleUI.RESET}\n")
    else:
        print(f"  [{StyleUI.GREEN}  m{StyleUI.RESET}] {StyleUI.GRAY}[ ]{StyleUI.RESET} {StyleUI.YELLOW}{tr('Main folder: excluded')}"
              f"{StyleUI.RESET}  {StyleUI.GRAY}{header.files_text}{StyleUI.RESET}\n")


def _tool_end(code: int, results: dict | None) -> None:
    dim(tr("exit code {code}", code=code))
    if not results:
        return
    info("media-optimizer: " + " · ".join(f"{label} {value}" for label, value in results["tiles"]))
    for line in results["stages"]:
        dim(f"  {line}")
    if results["together"]:
        success(results["together"])


_MESSAGES = {
    "banner": lambda text, step="": print_banner(text),
    "info": lambda text: info(text),
    "success": lambda text: success(text),
    "warn": lambda text: warn(text),
    "error": lambda text: error(text),
    "dim": lambda text: dim(text),
    "blank": lambda: print(),
    "goodbye": lambda: print(f"\n{StyleUI.YELLOW}{tr('Program terminated.')}{StyleUI.RESET}"),
    "outcome": _outcome,
    "exact_heading": _exact_heading,
    "exact_table": _exact_table,
    "group_line": lambda group, position: print(f"\n{StyleUI.BOLD}[{position}]{StyleUI.RESET} {_group_heading(group)}"),
    "group_table": _group_table,
    "stage3_header": _stage3_header,
    "summary": _summary,
    "folder_header": lambda header: _folder_header(header),
    # media-optimizer on the page: its command, exit code and numbers (its lines stay on the page)
    "tool_start": lambda name, command, handoff=False: info(f"$ {command}"),
    "tool_line": lambda text: None,
    "tool_end": lambda code, results=None: _tool_end(code, results),
}


class NeedsPage(RuntimeError):
    """A question outside the page: only the page asks."""


class TerminalFront(Front):
    """Messages in the terminal: --auto's whole output, and the log of a run
    on the page. Questions are the page's (web.py); --auto asks none."""

    def show(self, kind: str, data: dict) -> None:
        _MESSAGES[kind](**data)

    def ask(self, screen, again: bool = False) -> str:
        raise NeedsPage(f"asked in the terminal: {screen.prompt!r}")

    def confirm(self, question: str, default: bool = False, tone: str = "") -> bool:
        raise NeedsPage(f"asked in the terminal: {question!r}")

    def ask_path(self, prompt: str, start=None) -> str:
        raise NeedsPage(f"asked in the terminal: {prompt!r}")

    def progress(self, label: str, total: int, about: str = "", size: bool = False):
        return progress(label, total, format_size if size else str)

    def transient(self, text: str):
        return transient(text)


TERMINAL = TerminalFront()
