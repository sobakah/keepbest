"""An app-menu entry for Linux and BSD desktops (freedesktop.org), as in lyrembed.

pipx and pip cannot install desktop files, so keepbest writes its own entry
on request, pointing at the keepbest that wrote it: a pipx launcher, or the
Python and run.py of a checkout. Run it again after moving to another
installation. The entry starts the page; a folder handed over by a file
manager ("Open with keepbest") is the one it opens.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from . import container, i18n
from .config import NAME
from .i18n import mark, tr

ICON_SOURCE = Path(__file__).with_name("static") / "icon.svg"
ENTRY_NAME = f"{NAME}.desktop"
# Nothing extra: keepbest always asks on its page (older entries
# pass --web, which is accepted and changes nothing).
PAGE_ARGUMENTS: list[str] = []

# Characters that make an Exec argument need quotes (Desktop Entry spec,
# "The Exec key"); inside quotes, these four need a backslash.
_RESERVED = set(" \t\n\"'\\><~|&;$*?#()`")
_ESCAPED_IN_QUOTES = re.compile(r'(["`$\\])')


class DesktopError(Exception):
    """The entry could not be written or removed."""


def supported() -> bool:
    return sys.platform.startswith(("linux", "freebsd", "openbsd", "netbsd"))


def _data_home() -> Path:
    xdg = os.environ.get("XDG_DATA_HOME")
    return Path(xdg) if xdg else Path.home() / ".local" / "share"


def entry_path() -> Path:
    return _data_home() / "applications" / ENTRY_NAME


def icon_path() -> Path:
    return _data_home() / "icons" / "hicolor" / "scalable" / "apps" / f"{NAME}.svg"


def launch_command() -> list[str]:
    """How the running keepbest was started, so the menu starts the same one."""
    started = Path(sys.argv[0]).resolve()
    if started.name == "__main__.py":
        # python -m keepbest: the module is only found from its checkout.
        launcher = started.parent.parent / "run.py"
        return [sys.executable, str(launcher)] if launcher.is_file() else [sys.executable, "-m", NAME]
    if started.suffix == ".py":
        return [sys.executable, str(started)]
    return [str(started)]


def exec_argument(argument: str) -> str:
    """*argument* as the Exec key needs it: quoted when it has reserved
    characters, then with the string escapes every desktop-file value has.
    The spec applies the string escape first when reading, so a literal
    backslash in a quoted argument ends up as four."""
    if any(c in _RESERVED for c in argument):
        argument = '"' + _ESCAPED_IN_QUOTES.sub(r"\\\1", argument) + '"'
    return argument.replace("\\", "\\\\").replace("%", "%%")


# The entry's texts; the desktop shows the ones in its own language.
_TEXTS = {
    "GenericName": mark("Duplicate photo finder"),
    "Comment": mark("Find duplicate pictures and videos and keep the best copy"),
    # Translators: words to find keepbest with in the app menu's search, each with ";"
    "Keywords": mark("duplicates;photos;pictures;images;dedupe;videos;"),
}


def _in_every_language(key: str) -> list[str]:
    text = _TEXTS[key]
    translated = {code: i18n.catalogue(code).messages.get(text) for code in i18n.languages()}
    return [f"{key}={text}"] + [f"{key}[{code}]={found[0]}" for code, found in translated.items() if found]


def entry_text(command: list[str], icon: Path) -> str:
    exec_line = " ".join(exec_argument(a) for a in command + PAGE_ARGUMENTS) + " %f"
    return "\n".join([
        "[Desktop Entry]",
        "Type=Application",
        f"Name={NAME}",
        *_in_every_language("GenericName"),
        *_in_every_language("Comment"),
        f"Exec={exec_line}",
        f"Icon={icon}",
        # The page opens in the browser; a terminal would only show its address.
        "Terminal=false",
        # The browser's window is not keepbest's, so a startup spinner would
        # keep turning until it times out.
        "StartupNotify=false",
        # Offered for folders in file managers ("Open with").
        "MimeType=inode/directory;",
        "Categories=Graphics;Photography;",
        *_in_every_language("Keywords"),
        "",
    ])


def _refresh(applications: Path) -> None:
    """Some menus only notice a new entry after this; none needs it to work."""
    tool = shutil.which("update-desktop-database")
    if tool:
        try:
            subprocess.run([tool, str(applications)], capture_output=True, timeout=30)
        except (OSError, subprocess.SubprocessError):
            pass


def install() -> tuple[Path, Path, list[str]]:
    """Write the icon and the entry; returns their paths and the command."""
    if not supported():
        raise DesktopError(tr("App-menu entries are written for Linux and BSD desktops only."))
    # In a toolbox or distrobox the desktop reads the entry on the host.
    command = container.on_host(launch_command())
    entry, icon = entry_path(), icon_path()
    try:
        icon.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ICON_SOURCE, icon)
        entry.parent.mkdir(parents=True, exist_ok=True)
        entry.write_text(entry_text(command, icon), encoding="utf-8")
    except OSError as exc:
        raise DesktopError(tr("Could not write the app-menu entry: {error}", error=exc)) from exc
    _refresh(entry.parent)
    return entry, icon, command


def remove() -> list[Path]:
    """Delete the entry and the icon; returns what was there."""
    removed = []
    for path in (entry_path(), icon_path()):
        try:
            path.unlink()
            removed.append(path)
        except FileNotFoundError:
            continue
        except OSError as exc:
            raise DesktopError(tr("Could not remove '{path}': {error}", path=path, error=exc)) from exc
    if removed:
        _refresh(entry_path().parent)
    return removed
