"""Command-line entry point: find and remove duplicate images."""

from __future__ import annotations

import argparse
import importlib.util
import logging
import os
import signal
import sys
import threading
from pathlib import Path

from . import i18n, selfupdate, ui
from .config import NAME, __version__, load_config
from .i18n import tr
from .migrate import migrate_old_locations

REQUIRED_PACKAGES = {"PIL": "Pillow", "send2trash": "send2trash"}


def parse_stages(text: str) -> str:
    """'all' (or the old 'both'), or stage numbers like '1,2' or '3'; returns e.g. '1,2'."""
    text = text.strip().lower()
    if text in ("all", "both"):
        return "1,2,3"
    numbers = {part.strip() for part in text.replace(" ", ",").split(",") if part.strip()}
    if not numbers or not numbers <= {"1", "2", "3"}:
        raise argparse.ArgumentTypeError("use 'all' or stage numbers 1-3, e.g. 1,2 or 3")
    return ",".join(sorted(numbers))


def parse_trash_days(text: str) -> int:
    from .trashview import parse_days
    try:
        return parse_days(text)
    except ValueError:
        raise argparse.ArgumentTypeError("a whole number of days, 1 or more") from None


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=NAME,
        description="Find exact and visually identical duplicate images and remove the "
                    "redundant copies, keeping the best one.",
    )
    parser.add_argument("path", nargs="?", help="picture directory (default: the page asks; with --auto, "
                                                "the current directory)")
    parser.add_argument("--version", action="version", version=f"{NAME} {__version__}")
    parser.add_argument("-c", "--config", type=Path, metavar="FILE", help="use this config file instead of the search paths")

    scan = parser.add_argument_group("scanning")
    scan.add_argument("-r", "--recursive", action="store_true", help="include subdirectories")
    scan.add_argument("--exclude", action="append", metavar="DIR", default=[],
                      help="with -r, skip this subfolder (relative to the scanned folder; repeatable); "
                           "with --groups, leave out the groups' files in it (absolute or relative to their "
                           "common folder)")
    scan.add_argument("--groups", type=Path, metavar="FILE",
                      help="compare only files in the same group of this JSON file (from picktag), "
                           "every pair by its pixels, and ask about copies in different folders; instead of a folder")
    scan.add_argument("--stages", type=parse_stages, default="1,2,3", metavar="STAGES",
                      help="stages to run: 1 identical files, 2 remuxed videos, 3 visually identical "
                           "images; e.g. 1,2 or 3 (default: all)")
    scan.add_argument("--no-videos", action="store_true", help="leave video files out of the scan")
    scan.add_argument("--strictness", choices=("strict", "normal", "loose"), help="override the configured strictness")

    review = parser.add_argument_group("review")
    mode = review.add_mutually_exclusive_group()
    mode.add_argument("-i", "--interactive", action="store_true", help="ask before resolving every group")
    mode.add_argument("-y", "--auto", action="store_true",
                      help="no start screen and no questions; resolve every group automatically")
    review.add_argument("--dry-run", action="store_true", help="show what would be deleted, delete nothing")
    review.add_argument("--permanent", action="store_true",
                        help="delete permanently instead of moving to the trash; --auto needs it for "
                             "permanent deletion, a delete_mode in the config file is not enough")
    review.add_argument("--no-rename", action="store_true",
                        help='keep "(1)" in the names of kept copies')
    review.add_argument("--no-ignore", action="store_true",
                        help='show pairs marked "not duplicates" again, for this run')

    page = parser.add_argument_group("browser page")
    # The page is the only way keepbest asks: --web stays for app-menu
    # entries and scripts that pass it, --terminal explains where the questions are.
    page.add_argument("--web", action="store_true", help=argparse.SUPPRESS)
    page.add_argument("--terminal", action="store_true", help=argparse.SUPPRESS)
    page.add_argument("--no-browser", action="store_true",
                      help="only print the page's address, don't open it (without a display: always)")
    # For dbus_service's pages: end when nobody opens the page.
    page.add_argument("--unvisited-timeout", type=float, default=0, metavar="SECONDS", help=argparse.SUPPRESS)

    server = parser.add_argument_group("server mode (the page for the home network, e.g. in a container on a NAS)")
    server.add_argument("--listen", metavar="ADDRESS:PORT",
                        help="answer other devices at this address (0.0.0.0:8081), behind a login: "
                             "KEEPBEST_PROXY_KEY_FILE (a reverse proxy logs in) or KEEPBEST_PASSWORD_FILE")
    server.add_argument("--root", metavar="FOLDER", help="with --listen, the only folder the page may open")
    server.add_argument("--allow-host", action="append", metavar="NAME[:PORT]",
                        help="with --listen, a name the browser uses for this server (repeatable)")
    server.add_argument("--behind-https", action="store_true",
                        help="with --listen and the password, a reverse proxy in front speaks HTTPS")
    server.add_argument("--optimizer-host", metavar="NAME:PORT",
                        help="with --listen, the name the browser uses for media-optimizer's page "
                             "(the proxy's, e.g. nas.local:8445); without it media-optimizer isn't offered")
    server.add_argument("--optimizer-listen", metavar="ADDRESS:PORT", default="0.0.0.0:8082",
                        help="with --optimizer-host, where media-optimizer listens (default: 0.0.0.0:8082)")
    server.add_argument("--trash-days", type=parse_trash_days, metavar="DAYS",
                        help="with --listen, delete files for good once they have been in the trash of --root "
                             "for this many days (without it: never)")

    server.add_argument("--recycle-bin", action="store_true",
                        help="with --listen, move files to the NAS's own recycle bin (#recycle at the top of "
                             "their share, as on a UGREEN NAS) where there is one, instead of a trash folder")

    setup = parser.add_argument_group("app menu and D-Bus (Linux)")
    install = setup.add_mutually_exclusive_group()
    install.add_argument("--install", action="store_true",
                         help="both of the following: --install-desktop-entry and --install-dbus-service")
    install.add_argument("--uninstall", action="store_true",
                         help="remove what --install wrote, then exit (keepbest itself stays: "
                              "pipx uninstall keepbest removes it)")
    install.add_argument("--install-desktop-entry", action="store_true",
                         help="add keepbest to the app menu (it opens the page) and exit")
    install.add_argument("--remove-desktop-entry", action="store_true", help="remove that entry and exit")
    install.add_argument("--install-dbus-service", action="store_true",
                         help="let the session bus start this keepbest when a program calls it (picktag, "
                              "also from a Flatpak), then exit")
    install.add_argument("--remove-dbus-service", action="store_true", help="undo --install-dbus-service, then exit")
    install.add_argument("--dbus", action="store_true",
                         help="serve the D-Bus interface until idle (what the bus starts)")

    output = parser.add_argument_group("output")
    output.add_argument("--color", choices=("auto", "always", "never"), help="override colour handling")
    output.add_argument("-v", "--verbose", action="count", default=0, help="increase log verbosity (repeatable)")
    return parser


def configure_logging(verbosity: int) -> None:
    level = logging.WARNING
    if verbosity == 1:
        level = logging.INFO
    elif verbosity >= 2:
        level = logging.DEBUG
    logging.basicConfig(level=level, format="%(levelname)s %(name)s: %(message)s", stream=sys.stderr)


def stop_on_signals() -> None:
    """Closing the terminal (SIGHUP) or `kill` / a shutdown (SIGTERM) stop the
    program like Ctrl+C: progress is saved once more and the log is closed."""
    def interrupt(signum, frame):
        raise KeyboardInterrupt
    for name in ("SIGTERM", "SIGHUP"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), interrupt)


def missing_packages() -> list[str]:
    return [pip for module, pip in REQUIRED_PACKAGES.items() if importlib.util.find_spec(module) is None]


def graphical_session() -> bool:
    """Whether a browser can be shown here: on Linux and BSD only with a display
    (not over SSH or on a console)."""
    if sys.platform.startswith(("linux", "freebsd", "openbsd", "netbsd")):
        return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))
    return True


def _desktop_entry(install: bool) -> int:
    from . import desktop

    try:
        if install:
            entry, icon, command = desktop.install()
            ui.success(tr("Added {name} to the app menu: {path}", name=NAME, path=entry))
            ui.info(tr("It starts: {command}", command=" ".join(command + desktop.PAGE_ARGUMENTS)))
            ui.info(tr("Run this again after installing {name} elsewhere (pipx, another checkout).", name=NAME))
        else:
            removed = desktop.remove()
            ui.success(tr("Removed: {paths}", paths=", ".join(str(p) for p in removed)) if removed else
                       tr("There was no app-menu entry."))
    except desktop.DesktopError as exc:
        ui.error(str(exc))
        return 2
    return 0


def _dbus_service(install: bool) -> int:
    from . import dbus_service

    try:
        if install:
            path, command, unreloaded = dbus_service.install_service_file()
            ui.success(tr("The session bus starts {name} for {bus}: {path}", name=NAME, bus=dbus_service.BUS_NAME,
                          path=path))
            ui.info(tr("It starts: {command}", command=f"{' '.join(command)} --dbus"))
            if unreloaded:
                ui.warn(tr("Could not tell the bus to read it ({error}); it does at the next login.", error=unreloaded))
            ui.info(tr("Run this again after installing {name} elsewhere (pipx, another checkout).", name=NAME))
        else:
            removed = dbus_service.remove_service_file()
            ui.success(tr("Removed: {paths}", paths=removed) if removed else tr("There was no D-Bus service file."))
    except OSError as exc:
        ui.error(tr("Could not write the D-Bus service file: {error}", error=exc) if install else
                 tr("Could not remove the D-Bus service file: {error}", error=exc))
        return 2
    return 0


def _install() -> int:
    """--install: the app-menu entry and the D-Bus service; both are tried."""
    codes = [_desktop_entry(install=True), _dbus_service(install=True)]
    return max(codes)


def _uninstall() -> int:
    """--uninstall: what --install wrote, the app-menu entry and the D-Bus service; both are tried."""
    codes = [_desktop_entry(install=False), _dbus_service(install=False)]
    return max(codes)


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.dbus:
        # The service starts each run with keepbest's own config; a path or
        # a mode given with it would be silently ignored.
        defaults = vars(parser.parse_args([]))
        given = [key for key, value in vars(args).items()
                 if key not in ("dbus", "verbose") and value != defaults[key]]
        if given:
            parser.error("--dbus takes no other options: it serves the D-Bus interface until idle")
    if args.unvisited_timeout < 0:
        parser.error("--unvisited-timeout must be 0 (wait for ever) or a positive number of seconds")
    if args.unvisited_timeout and args.auto:
        parser.error("--unvisited-timeout and --auto don't go together: --auto shows no page")
    if args.web and args.auto:
        parser.error("--web and --auto don't go together: --auto asks nothing, so there is no page to show")
    if args.terminal:
        parser.error(f"there are no terminal screens: {NAME} asks on its page in the "
                     "browser (--no-browser only prints its address), or asks nothing with --auto")
    if args.permanent and args.dry_run:
        parser.error("--permanent and --dry-run don't go together")
    if args.groups and (args.path or args.recursive):
        parser.error("--groups names the files itself: no folder or -r with it")
    if args.listen:
        refused = [flag for flag, on in (
            ("--auto", args.auto), ("--groups", args.groups), ("--unvisited-timeout", args.unvisited_timeout),
            ("--install", args.install), ("--uninstall", args.uninstall),
            ("--install-desktop-entry", args.install_desktop_entry),
            ("--remove-desktop-entry", args.remove_desktop_entry),
            ("--install-dbus-service", args.install_dbus_service),
            ("--remove-dbus-service", args.remove_dbus_service), ("--dbus", args.dbus)) if on]
        if refused:
            parser.error(f"{refused[0]} doesn't go with --listen: server mode is the page for the home "
                         "network, without desktop actions")
    else:
        given = [flag for flag, on in (("--root", args.root), ("--allow-host", args.allow_host),
                                       ("--behind-https", args.behind_https),
                                       ("--optimizer-host", args.optimizer_host),
                                       ("--trash-days", args.trash_days),
                                       ("--recycle-bin", args.recycle_bin)) if on]
        if given:
            parser.error(f"{given[0]} only applies together with --listen")
    if args.trash_days and args.dry_run:
        parser.error("--trash-days deletes files, so it doesn't go with --dry-run")
    configure_logging(args.verbose)

    moved, migration_warnings = migrate_old_locations()  # before the config is looked for
    config, warnings = load_config(args.config)
    if not args.dbus:   # programs read its answers, in English
        i18n.set_default(i18n.choose(config["language"], i18n.environment()))
        if i18n.language() != i18n.SOURCE:
            _, warnings = load_config(args.config)   # again, for warnings in that language
    warnings = migration_warnings + warnings
    if args.color:
        config["color"] = args.color
    if args.permanent:
        config["delete_mode"] = "permanent"
    elif args.auto and config["delete_mode"] == "permanent":
        # --auto asks nothing, borderline groups included: a config set up for the
        # page must not delete for good in a script.
        config["delete_mode"] = "trash"
        warnings.append(tr("delete_mode is \"permanent\" in the config file, but --auto deletes permanently "
                           "only with --permanent: files go to the trash."))
    config["_configured_delete_mode"] = config["delete_mode"]  # what "for real" means after a dry run
    if args.dry_run:
        config["delete_mode"] = "dry_run"
    config["_cli_dry_run"] = args.dry_run  # the start screen then never deletes anything
    if args.no_rename:
        config["rename_numbered"] = False
    if args.strictness:
        config["strictness"], config["max_pixel_diff"] = args.strictness, None
    ui.apply_color_settings(config["color"])

    if args.install or args.uninstall:
        return _install() if args.install else _uninstall()
    if args.install_desktop_entry or args.remove_desktop_entry:
        return _desktop_entry(install=args.install_desktop_entry)
    if args.install_dbus_service or args.remove_dbus_service:
        return _dbus_service(install=args.install_dbus_service)

    for message in moved:
        ui.info(message)
    for message in warnings:
        ui.warn(tr("Warning: {message}", message=message))
    if args.config and not args.config.is_file():
        ui.error(tr("Config file not found: {path}", path=args.config))
        return 2

    missing = missing_packages()
    if missing:
        ui.error(tr("Missing required packages: {packages}", packages=", ".join(missing)))
        print(tr("To run {name} without installing it, set up the packages once in the project folder:", name=NAME))
        print("  python3 -m venv .venv")
        print(f"  .venv/bin/pip install {' '.join(missing)}")
        print("  .venv/bin/python run.py /path/to/pictures")
        print(tr("Or install {name} with pipx, which takes care of this (see the README).", name=NAME))
        return 2
    if args.dbus:
        from . import dbus_service
        return dbus_service.serve()
    settings = {
        "stages": args.stages,
        "recursive": args.recursive,
        "no_ignore": args.no_ignore,
        "videos": config["include_videos"] and not args.no_videos,
        "confirm": "always" if args.interactive else "never" if args.auto else config["confirm"],
    }

    from . import app  # imports Pillow/send2trash, so only after the dependency check
    stop_on_signals()
    groups = None
    if args.groups:
        try:
            groups = app.load_groups(args.groups)
        except app.GroupsError as exc:
            ui.error(str(exc))
            return 2

    if args.listen:
        return _serve_network(args, app, config, settings)
    if not args.auto:  # questions: the page asks them
        from . import web
        initial = Path(args.path) if args.path else None  # from the app menu: the page asks
        return web.serve(lambda: app.run(initial, config, settings, auto=False, exclude=args.exclude, groups=groups),
                         open_browser=not args.no_browser and graphical_session(), port=web.PORT,
                         check_updates=config["check_for_updates"], unvisited=args.unvisited_timeout,
                         language=config["language"])
    update = _UpdateCheck() if config["check_for_updates"] else None
    try:
        code = app.run(Path(args.path or "."), config, settings, auto=args.auto, exclude=args.exclude, groups=groups)
        sys.stdout.flush()
    except KeyboardInterrupt:
        print("\n\n" + tr("Program aborted by user."))
        return 130
    except BrokenPipeError:   # "keepbest --auto | head": nobody reads the rest
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())   # or Python complains at its end
        print(tr("The output was closed, so the run stopped there."), file=sys.stderr)
        return 1
    if update is not None:
        update.report()
    return code


def _serve_network(args, app, config: dict, settings: dict) -> int:
    """--listen: the page for the home network (web.serve_network)."""
    from . import handoff, servermode, trashview, web

    try:
        mode = servermode.from_options(NAME, args.listen, args.root, args.allow_host, args.behind_https)
        if args.optimizer_host:
            servermode.parse_listen(args.optimizer_listen)
            if ":" not in args.optimizer_host:
                raise servermode.SetupError("--optimizer-host takes NAME:PORT, the proxy's address for "
                                            "media-optimizer's page, such as nas.local:8445")
    except (servermode.SetupError, RuntimeError) as exc:  # RuntimeError: --root ~name, without such a user
        ui.error(str(exc))
        return 2
    # SIGINT is server mode's stop (a container's STOPSIGNAL). Started in the
    # background of a non-interactive shell it arrives ignored, and Python then
    # installs no handler: take it back, as Ctrl+C.
    signal.signal(signal.SIGINT, signal.default_int_handler)
    handoff.server_mode, handoff.trash_days = True, args.trash_days
    trashview.use_recycle_bin = args.recycle_bin
    if args.optimizer_host:
        handoff.server = (args.optimizer_listen, args.optimizer_host, str(mode.root))
    initial = Path(args.path) if args.path and mode.is_inside(Path(args.path)) else None
    try:
        return web.serve_network(lambda: app.run(initial, config, settings, auto=False, exclude=args.exclude),
                                 mode, optimizer_host=args.optimizer_host or "", trash_days=args.trash_days,
                                 language=config["language"])
    except OSError as exc:
        ui.error(tr("Cannot listen at {address}: {error}", address=args.listen, error=exc.strerror or exc))
        return 2


class _UpdateCheck:
    """--auto asks nothing: a newer keepbest gets a line with the command at the end."""

    WAIT = 5.0  # at most this long after the run, for a check that hasn't answered yet

    def __init__(self) -> None:
        self.found: str | None = None
        self.thread = threading.Thread(target=self._check, name=f"{NAME}-update-check", daemon=True)
        self.thread.start()

    def _check(self) -> None:
        self.found = selfupdate.available()

    def report(self) -> None:
        self.thread.join(self.WAIT)
        if self.found is not None:
            how = selfupdate.how_installed(self.found)
            print()
            ui.info(tr("{name} {version} is available (this is {current}). To update:", name=NAME,
                       version=self.found, current=__version__))
            for line in how.command.splitlines():
                print(f"  {line}")


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
