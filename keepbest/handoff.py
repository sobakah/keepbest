"""Hand a folder over to media-optimizer after a run, and come back afterwards.

media-optimizer (github.com/sobakah/media-optimizer) converts pictures and
videos to more efficient formats; running it after the duplicates are gone
saves converting copies. It runs as a child process, so keepbest's end menu
returns when it exits. Its page takes over keepbest's tab and leads back to
it; the results it writes (--results) are shown next to keepbest's own
numbers when it is done.
"""
from __future__ import annotations

import codecs
import json
import os
import re
import selectors
import shutil
import signal
import subprocess
from pathlib import Path

from . import trashview
from .core_logic import format_size
from .front import stopping
from .i18n import tr

COMMAND = "media-optimizer"
_child: subprocess.Popen | None = None   # the media-optimizer running now, for interrupt()
_stopped = False                         # Ctrl+C or a closed terminal reached the last run()
# Server mode (cli sets these): media-optimizer runs as a server too, behind the
# same proxy on a port of its own. server_mode without a name for it: not offered,
# its page would have no address the browser reaches.
server_mode = False
server: tuple[str, str, str] | None = None   # (its --listen, its name for the browser, the root)
trash_days: int | None = None                # --trash-days, passed on


def available() -> str | None:
    """The path of media-optimizer if it is installed (and in server mode
    reachable), else None."""
    if server_mode and server is None:
        return None
    return shutil.which(COMMAND)


def folder_env(recursive: bool, excluded) -> dict[str, str]:
    """keepbest's folder choice as media-optimizer settings, so it covers the
    same folders and does not ask about subfolders again. Both use the same
    model: an excluded folder ('/' form, '.' = the main folder) loses only its
    own files. JSON, because a folder name may contain ':'."""
    if not recursive:
        return {"MO_SUBFOLDERS": "exclude", "MO_EXCLUDE_FOLDERS": "[]"}
    return {"MO_SUBFOLDERS": "include", "MO_EXCLUDE_FOLDERS": json.dumps(sorted(excluded))}


def run(target: Path, output, return_url: str, recursive: bool = True, excluded=(),
        results_file: Path | None = None) -> int:
    """Run media-optimizer on *target* and return its exit code; *output* gets
    each line it prints. It shows its own page, whose address it prints, and
    its last button leads back to *return_url* (keepbest's page). With
    *results_file*, it writes its results there when its run ends
    (read_results).

    interrupt() stops it as Ctrl+C would; stopped_from_terminal() tells a
    Ctrl+C in the terminal from a run stopped on a page, also an exit code of 130.

    MO_CALLER tells media-optimizer who started it. The folder choice of this
    run is passed on (folder_env).
    """
    global _child, _stopped
    _stopped = False
    executable = available()
    if executable is None:
        return 127
    env = {**os.environ, "MO_CALLER": "keepbest", **folder_env(recursive, excluded),
           "PYTHONUNBUFFERED": "1"}  # lines as they come, not when a pipe's buffer is full
    argv = [executable, "run", str(target), "--web", "--no-browser", "--return-url", return_url,
            "--return-name", "keepbest"]
    if results_file is not None:
        argv += ["--results", str(results_file)]
    if server is not None:
        # Its login comes from the environment (MEDIA_OPTIMIZER_PROXY_KEY_FILE or
        # _PASSWORD_FILE, compose's); its "Back to" leads to keepbest's page there.
        listen, host, root = server
        argv += ["--listen", listen, "--root", root, "--allow-host", host, "--allow-return", return_url]
        if trash_days:   # the same trash: its page says the same about it
            argv += ["--trash-days", str(trash_days)]
        if trashview.use_recycle_bin:
            argv.append("--recycle-bin")
    captured = {"stdin": subprocess.DEVNULL, "stdout": subprocess.PIPE, "stderr": subprocess.STDOUT}
    # Ctrl+C and a closed terminal (where keepbest was started) reach
    # media-optimizer directly (same process group); it stops its encoders cleanly. keepbest must neither stop nor kill
    # it then. A SIGTERM sent only to keepbest is passed on. The handlers are in
    # place before the start, so no signal slips through in between; they are
    # Python handlers, not SIG_IGN, because an ignored signal would stay ignored
    # in media-optimizer, while a handler is reset to the default there.
    child = None
    pending: list[int] = []

    def ignore(signum, frame):
        global _stopped
        _stopped = True

    def forward(signum, frame):
        if child is None:
            pending.append(signum)  # arrived while starting: sent right after
        else:
            child.send_signal(signum)

    previous = {name: signal.getsignal(getattr(signal, name))
                for name in ("SIGINT", "SIGHUP", "SIGTERM") if hasattr(signal, name)}
    for name in previous:
        signal.signal(getattr(signal, name), forward if name == "SIGTERM" else ignore)
    try:
        try:
            child = _child = subprocess.Popen(argv, env=env, **captured)
        except OSError:
            return 127
        for signum in pending:
            child.send_signal(signum)
        if stopping():   # Quit while it was being started, when interrupt() found no child
            child.send_signal(signal.SIGINT)
        _pass_on(child, output)
        return child.wait()
    finally:
        _child = None
        for name, handler in previous.items():
            signal.signal(getattr(signal, name), handler)


def read_results(path: Path) -> dict | None:
    """media-optimizer's results file (format 1), or None: none written (no run
    started) or not one keepbest can read."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("v") != 1 or not isinstance(data.get("stages"), list):
        return None
    return data


def _count(stage: dict, *outcomes: str) -> int:
    return sum(int((stage.get("outcomes") or {}).get(name, 0)) for name in outcomes)


def summary(results: dict | None, freed: int = 0) -> dict | None:
    """media-optimizer's numbers as keepbest shows them: tiles as in keepbest's
    own summary, a line per stage, and with *freed* (what keepbest's run freed)
    the space both freed together: a tile, and a line saying who freed what."""
    if not results:
        return None
    stages = [s for s in results["stages"] if isinstance(s, dict)]
    dry = bool(results.get("dry_run"))
    before, after = int(results.get("before") or 0), int(results.get("after") or 0)
    saved = before - after
    tiles = [(tr("Would be converted") if dry else tr("Converted"),
              sum(_count(s, "dry") for s in stages) if dry else int(results.get("converted") or 0))]
    if before:
        tiles.append((tr("Space saved") if saved >= 0 else tr("Space added"), format_size(abs(saved))))
    together = None
    if freed > 0 and saved > 0 and not dry:
        tiles.append((tr("Freed together"), format_size(freed + saved)))
        together = tr("{freed} by keepbest + {saved} by media-optimizer: {total} less in this folder.",
                      freed=format_size(freed), saved=format_size(saved), total=format_size(freed + saved))
    tiles += [(tr("Skipped"), sum(_count(s, "skipped", "cached") for s in stages)),
              (tr("Failed"), int(results.get("failed") or 0))]
    lines = []
    for s in stages:
        title = s.get("title") or s.get("stage")
        if s.get("state") == "earlier":
            lines.append(tr("{title}: done in the run it resumed", title=title))
        elif s.get("state") == "waiting":
            lines.append(tr("{title}: not reached", title=title))
        else:
            counted = [(_count(s, "converted"), tr("converted")),
                       (_count(s, "dry"), tr("would be converted")),
                       (_count(s, "skipped", "cached"), tr("skipped")),
                       (_count(s, "discarded"), tr("kept (result larger)")),
                       (_count(s, "failed"), tr("failed"))]
            parts = [f"{n} {label}" for n, label in counted if n]
            if s.get("before"):
                parts.append(f"{format_size(s['before'])} → {format_size(s.get('after') or 0)}")
            lines.append(f"{title}: {', '.join(parts) or tr('nothing to do')}"
                         + (" " + tr("(stopped here)") if s.get("state") == "running" else ""))
    return {"tiles": tiles, "stages": lines, "together": together, "dry": dry, "code": results.get("code")}


def _pass_on(child: subprocess.Popen, output) -> None:
    """Hand the child's output to *output* line by line until the child has
    ended. A program it started that still holds the pipe (a stray encoder)
    must not keep keepbest waiting, so the pipe is not read to its end."""
    if os.name == "nt":  # select() takes no pipes there: read to the end
        for raw in child.stdout:
            output(raw.decode("utf-8", "replace").rstrip("\r\n"))
        return
    decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
    pending = ""
    fd = child.stdout.fileno()
    with selectors.DefaultSelector() as selector:
        selector.register(fd, selectors.EVENT_READ)
        while True:
            # Checked before looking: what it wrote before it ended is in the pipe by then.
            ended = child.poll() is not None
            if selector.select(timeout=0 if ended else 0.2):
                data = os.read(fd, 65536)
                if not data:
                    break
                *lines, pending = re.split(r"\r?\n", pending + decoder.decode(data))
                for line in lines:
                    output(line)
            elif ended:
                break
    pending += decoder.decode(b"", final=True)
    if pending:
        output(pending)
    child.stdout.close()


def stopped_from_terminal() -> bool:
    """Whether Ctrl+C or a closed terminal reached the last run()."""
    return _stopped


def interrupt() -> bool:
    """Stop the running media-optimizer as Ctrl+C would; False when none runs."""
    child = _child
    if child is None or child.poll() is not None:
        return False
    child.send_signal(signal.SIGINT)
    return True
