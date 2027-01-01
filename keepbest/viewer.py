"""Opening the images of a duplicate group in a viewer, and a file in its folder.
In a toolbox or distrobox, Flatpak, the default viewer and the file manager are
the host's (container.py)."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

from . import container
from .front import warn  # on the page when it runs there
from .i18n import tr

# Comparison apps: viewer name -> (display name, Flatpak app id, native command or None).
COMPARE_APPS = {
    "identity": ("Identity", "org.gnome.gitlab.YaLTeR.Identity", None),
    "imagecompare": ("Image Compare", "io.github.gimletlove.imagecompare", "imagecompare"),
}

_flatpak_state: dict[str, bool | None] = {}


def _flatpak_installed(app_id: str) -> bool | None:
    """True/False whether the Flatpak app is installed; None if Flatpak itself is missing."""
    if app_id not in _flatpak_state:
        inside = container.container() is not None
        # In a container Flatpak is the host's: there, a missing flatpak makes
        # `flatpak-spawn --host flatpak info` fail like a missing app would.
        if (shutil.which("flatpak") is None and not inside) or (inside and container._host_program("flatpak") == "flatpak"):
            _flatpak_state[app_id] = None
        else:
            try:
                result = subprocess.run(container.host_command(["flatpak", "info", app_id]),
                                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except OSError:
                _flatpak_state[app_id] = None
            else:
                _flatpak_state[app_id] = result.returncode == 0
    return _flatpak_state[app_id]


def _start(argv: list[str]) -> bool:
    """Start a viewer in the background; False if it can't be started (not installed)."""
    try:
        # Own session: Ctrl+C in keepbest must not close a comparison window you still look at.
        subprocess.Popen(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError:
        return False
    return True


def _open_compare_app(viewer: str, paths: list[str]) -> str | None:
    """Open *paths* in a comparison app. Returns its name, or None if it is unavailable."""
    name, app_id, native = COMPARE_APPS[viewer]
    if native and shutil.which(native) and _start([native, *paths]):  # e.g. Image Compare from its RPM/DEB
        return name
    installed = _flatpak_installed(app_id)
    if installed is None:
        warn(tr("{name} needs Flatpak, which is not installed. Falling back to the default viewer.", name=name))
        return None
    if not installed:
        warn(tr("{name} is not installed. Install it with:  flatpak install flathub {app_id}", name=name,
                app_id=app_id))
        warn(tr("Falling back to the default viewer."))
        return None
    # The sandbox cannot see your folders; --file-forwarding with @@ ... @@ hands
    # exactly these files to the app through the document portal.
    if not _start(container.flatpak_on_host(["flatpak", "run", "--file-forwarding", app_id, "@@", *paths, "@@"])):
        warn(tr("{name} could not be started. Falling back to the default viewer.", name=name))
        return None
    return name


def open_image_viewer(filepaths, viewer_mode: str = "auto") -> str | None:
    """Open the images with the configured viewer. Returns the name of the viewer
    used, or None (after a warning) when none could be started."""
    # Absolute paths, so Flatpaks and external tools find the files.
    paths = [str(p.resolve()) for p in filepaths]

    if viewer_mode in COMPARE_APPS:
        used = _open_compare_app(viewer_mode, paths)
        if used:
            return used
    # 'auto', and the fallback: the system's default viewer, one window per image.
    opener = "open" if sys.platform == "darwin" else "xdg-open"
    for path in paths:
        if sys.platform == "win32":
            try:
                os.startfile(path)
                continue
            except OSError:
                pass
        elif _start(container.host_command([opener, path])):
            continue
        warn(tr("No viewer could be started ({reason}). Set \"viewer\" in the config to one that is installed.",
                reason=tr("no default app") if sys.platform == "win32" else tr("{program} not found", program=opener)))
        return None
    return tr("the default viewer")


def show_in_folder(path) -> str | None:
    """Open the file manager at *path*'s folder, with the file selected where
    the file manager can do that. Returns how, or None when nothing started."""
    path = Path(path).resolve()
    if sys.platform == "darwin":
        return "Finder" if _start(["open", "-R", str(path)]) else None
    if sys.platform == "win32":
        return "Explorer" if _start(["explorer", f"/select,{path}"]) else None
    # The desktop's file manager selects the file (Nautilus, Dolphin, Nemo, ...).
    if shutil.which("gdbus") and subprocess.run(
            ["gdbus", "call", "--session", "--dest", "org.freedesktop.FileManager1",
             "--object-path", "/org/freedesktop/FileManager1",
             "--method", "org.freedesktop.FileManager1.ShowItems", f"['{path.as_uri()}']", ""],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10).returncode == 0:
        return tr("the file manager")
    return tr("the file manager") if _start(container.host_command(["xdg-open", str(path.parent)])) else None
