"""What the program shows and asks, apart from how it looks.

The flow (app.py, core_logic.py) never prints or reads input itself: it calls
the functions here, and the current front end draws them: the page (web.py)
whenever there are questions, else the terminal (terminal.py), which only
shows messages (--auto). Every question that has a whole screen is a Screen
with its data and the keys it understands; the answer is a key (the page's
buttons send them, and its keyboard shortcuts are the same keys).
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path


class Front:
    """A front end. show() gets every message by kind (see the functions
    below and terminal.py for the kinds) with its data; the questions block
    until they are answered."""

    def show(self, kind: str, data: dict) -> None:
        raise NotImplementedError

    def ask(self, screen: "Screen", again: bool = False) -> str:
        """The key chosen on *screen*: "" for its primary action. *again*: the
        same screen asked once more."""
        raise NotImplementedError

    def confirm(self, question: str, default: bool = False, tone: str = "") -> bool:
        """A yes/no question; *tone* "warn" or "danger" colours it."""
        raise NotImplementedError

    def ask_path(self, prompt: str, start: Path | None = None, can_cancel: bool = False) -> str:
        """A folder path, as typed (unstripped). *start*: the current folder,
        where the page's folder picker opens; *can_cancel*: an empty answer keeps it."""
        raise NotImplementedError

    def progress(self, label: str, total: int, about: str = "", size: bool = False):
        """Context manager for long work, a counter: advance() counts, now(text) says what is
        worked on, refresh() shows that while one thing takes long. *about*: a sentence on what the
        work is for; *size*: bytes are counted. advance() may raise as check_stop does, so files
        are never changed inside one."""
        raise NotImplementedError

    def transient(self, text: str):
        """Context manager: a status line while short work runs, with now(text) as for progress."""
        raise NotImplementedError

    @property
    def serving(self) -> bool:
        """Whether the page is a server's (--listen): nothing opens in apps of this
        computer, and keepbest doesn't end but returns to its start screen."""
        return False

    def start_afresh(self) -> None:
        """A run starts from the start screen: a server's page forgets the one before."""

    def stopped(self) -> None:
        """The run that was asked to stop has ended (BackToStart): go on."""

    @property
    def stopping(self) -> bool:
        """Whether the run was asked to stop (Quit on the page)."""
        return False

    def check_stop(self) -> None:
        """Raise a KeyboardInterrupt when the run was asked to stop. Long work calls
        it where it can end safely: never between changing a file and recording that."""


class BackToStart(KeyboardInterrupt):
    """A server's run was stopped on the page: it ends as on Ctrl+C (progress saved,
    summary), and app.run shows the start screen again."""


_front: Front | None = None


def use(front: Front | None) -> None:
    """Send output and questions to *front*; None is the terminal again."""
    global _front
    _front = front


def page_address() -> str:
    """The address of the page the flow runs on ("" outside one), for another
    program's page to lead back to."""
    return getattr(_front, "page_url", "")


def current() -> Front:
    if _front is None:
        from .terminal import TERMINAL
        return TERMINAL
    return _front


# --- output --------------------------------------------------------------------
def show(kind: str, **data) -> None:
    current().show(kind, data)


def banner(text: str, step: str = "") -> None:
    """A heading in the log. *step*: the stage it begins ("1" to "3", "optimizer"), for the page's step bar."""
    show("banner", text=text, step=step)


def info(text: str) -> None:
    show("info", text=text)


def success(text: str) -> None:
    show("success", text=text)


def warn(text: str) -> None:
    show("warn", text=text)


def error(text: str) -> None:
    show("error", text=text)


def dim(text: str) -> None:
    show("dim", text=text)


def blank() -> None:
    show("blank")


def outcome(symbol: str, label: str, tone: str, name: str) -> None:
    """One line of what happened to a file; *tone* is ok, bad, note or warn."""
    show("outcome", symbol=symbol, label=label, tone=tone, name=name)


def exit_script(code: int = 0) -> None:
    """End the program; a server goes back to its start screen instead."""
    if serving():
        raise BackToStart
    show("goodbye")
    sys.exit(code)


# --- questions -----------------------------------------------------------------
def ask(screen: "Screen", again: bool = False) -> str:
    return current().ask(screen, again)


def confirm(question: str, default: bool = False, tone: str = "") -> bool:
    return current().confirm(question, default, tone)


def typed_path(raw: str) -> str:
    """The folder meant by a typed or pasted answer to ask_path: without the quotes
    a file manager or shell puts around it. Cleaning the result again changes nothing:
    server mode checks what the flow then opens."""
    while (cleaned := raw.strip().strip("'\"")) != raw:
        raw = cleaned
    return raw


def ask_path(prompt: str, start: Path | None = None, can_cancel: bool = False) -> str:
    return current().ask_path(prompt, start, can_cancel)


def progress(label: str, total: int, about: str = "", size: bool = False):
    return current().progress(label, total, about, size)


def transient(text: str):
    return current().transient(text)


def stopping() -> bool:
    return current().stopping


def serving() -> bool:
    return current().serving


def check_stop() -> None:
    current().check_stop()


# --- screens -------------------------------------------------------------------
Menu = list  # [(group title, [(key, label), ...]), ...]


@dataclass
class Screen:
    """A question with a whole screen. *prompt* names the question, *primary*
    is what Enter does (None: Enter does nothing special), *menu* the other
    keys in groups."""
    prompt: str
    primary: str | None
    menu: Menu


@dataclass
class SettingRow:
    """A start-screen setting with its choices; *locked* gives the reason it can't change."""
    key: str
    label: str
    options: dict
    current: object
    danger: object = None
    unavailable: object = ()
    locked: str | None = None


@dataclass
class FolderRow:
    """The start screen's folder choice, changed on its own screen."""
    key: str
    label: str
    main_on: bool
    chosen: int
    total: int


@dataclass
class Note:
    """A line between the settings; *style* "dim" or "hint" (two shades of grey in the terminal)."""
    text: str
    style: str = "dim"


@dataclass
class SessionPanel:
    """A saved session on the start screen."""
    dry: bool
    finished: bool
    when: str
    groups: int
    done: int
    skipped: int
    ignored: int
    open: int
    to_remove: int = 0
    to_rename: int = 0
    description: str | None = None


@dataclass
class StartScreen(Screen):
    target: Path
    in_scope: int
    scope_videos: int
    more_in_subfolders: int        # files the subfolder setting leaves out (0: don't mention)
    panel: SessionPanel | None
    mode: str
    rows: list                     # SettingRow, FolderRow and Note, in order
    blocked: str | None            # why Enter can't start anything
    nothing_to_scan: bool
    groups: int = 0                # --groups: how many (no folder to change), and from which program
    groups_from: str = ""


@dataclass
class FolderEntry:
    rel: str
    name: str                      # indented like a tree, with a trailing "/"
    on: bool
    amount: str


@dataclass
class FolderHeader:
    count: int                     # subfolders listed
    main_on: bool
    files_text: str                # what the main folder holds directly


@dataclass
class FolderScreen(Screen):
    header: FolderHeader
    entries: list[FolderEntry]
    chosen: int
    scope_text: str


@dataclass
class DecisionScreen(Screen):
    """A visual duplicate group waiting for a decision. *place*: its (number, total) among
    the groups asked about; *number* and *total* count every group, as the overview does."""
    group: object
    place: tuple[int, int] | None
    number: int
    total: int
    rel: object


@dataclass
class HandledScreen(Screen):
    """A group already decided or marked "not duplicates". *place*: None for one decided without asking."""
    group: object
    place: tuple[int, int] | None
    number: int
    total: int
    rel: object
    note: str


@dataclass
class FoundScreen(Screen):
    """Before a real run removes the clear groups without asking: a chance to look at them."""
    clear: int                     # groups
    borderline: int
    files: int                     # what goes from the clear ones
    mode: str


@dataclass
class OverviewScreen(Screen):
    groups: list
    current: int | None
    rel: object
    unasked: frozenset = frozenset()   # indexes of the open groups that are settled without asking


@dataclass
class RemuxScreen(Screen):
    group: object
    number: int                    # among the groups asked about
    total: int
    rel: object


@dataclass
class EndScreen(Screen):
    """The menu after a run."""


@dataclass
class AfterDryRunScreen(Screen):
    real_mode: str
