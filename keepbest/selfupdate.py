"""A newer keepbest: found by the release tags on GitHub, installed by pipx.

The repository is private, so the check asks git (``git ls-remote``), which
uses the same access as ``pipx install`` (``gh auth setup-git``); it never
prompts for a password. At every start, in a thread, so the start doesn't wait;
the newest version found is remembered in the state folder, for a start when
GitHub can't be reached.
A pipx install is updated by pipx: ``pipx upgrade`` for an install from the
repository, ``pipx install --force`` with the new tag for one pinned to a
release (it stays pinned; injected packages, like pillow-jxl-plugin, are
injected again). Any other install gets the command to run, not a button.
After an update keepbest starts again in its own process (web.serve).
"""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from .config import NAME, PROJECT_URL, __version__
from .i18n import tr

REPO = f"{PROJECT_URL}.git"
# Another repository to ask (a local one in the tests, so they never reach GitHub).
REPO_ENV = "KEEPBEST_UPDATE_REPO"
STATE_FILE = "update_check.json"
_TAG = re.compile(r"refs/tags/(\d+)\.(\d+)\.(\d+)$")


class UpdateError(Exception):
    pass


def parse(version: str) -> tuple[int, int, int] | None:
    m = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)", version.strip())
    return tuple(int(n) for n in m.groups()) if m else None


def newer(version: str | None, than: str = __version__) -> bool:
    a, b = parse(version or ""), parse(than)
    return a is not None and b is not None and a > b


def repo() -> str:
    return os.environ.get(REPO_ENV) or REPO


def _git_env() -> dict[str, str]:
    """No password prompt, neither in a terminal nor in a window."""
    env = {k: v for k, v in os.environ.items() if k not in ("GIT_ASKPASS", "SSH_ASKPASS")}
    env["GIT_TERMINAL_PROMPT"] = "0"
    return env


def latest(url: str | None = None, timeout: float = 30) -> str:
    """The newest release tag of *url* (``repo()``)."""
    git = shutil.which("git")
    if git is None:
        raise UpdateError("git isn't installed")
    try:
        r = subprocess.run([git, "-c", "core.askPass=", "ls-remote", "--tags", "--refs", url or repo()],
                           stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout,
                           env=_git_env(), start_new_session=True)
    except subprocess.TimeoutExpired:
        raise UpdateError("GitHub didn't answer") from None
    except OSError as exc:
        raise UpdateError(f"git didn't start: {exc}") from None
    if r.returncode != 0:
        last = (r.stderr.strip().splitlines() or [f"git ended with code {r.returncode}"])[-1]
        raise UpdateError(last.removeprefix("fatal: "))
    tags = [tuple(int(n) for n in m.groups()) for line in r.stdout.splitlines() if (m := _TAG.search(line))]
    if not tags:
        raise UpdateError("no releases found")
    return ".".join(map(str, max(tags)))


def _state_path() -> Path:
    from .session import state_dir
    return state_dir() / STATE_FILE


def _load_state() -> dict:
    try:
        state = json.loads(_state_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return state if isinstance(state, dict) else {}


def available() -> str | None:
    """A newer release than this keepbest, or None. GitHub is asked at every start
    (callers run this in a thread, so the start doesn't wait for it); when it
    can't be reached, the release found last time counts."""
    state = _load_state()
    found = state.get("latest") if isinstance(state.get("latest"), str) else None
    try:
        found = latest()
    except UpdateError:
        pass
    else:
        try:
            path = _state_path()
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({"checked": time.time(), "latest": found}), encoding="utf-8")
        except OSError:
            pass
    return found if newer(found) else None


@dataclass
class Install:
    """How this keepbest was installed and how to update it: *commands* are run
    by keepbest (a pipx install), *command* is shown either way."""
    kind: str                           # "pipx", "checkout" or "other"
    command: str
    commands: list[list[str]] | None = None


def pipx_metadata(prefix: str | Path | None = None) -> dict | None:
    try:
        meta = json.loads((Path(prefix or sys.prefix) / "pipx_metadata.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return meta if isinstance(meta, dict) else None


def _pip_args(package: dict) -> list[str]:
    """The pip options pipx saved for *package*, as its option. In one word: a
    lone "--pre" after "--pip-args" would be taken for an option of pipx."""
    return [f"--pip-args={shlex.join(package['pip_args'])}"] if package.get("pip_args") else []


def how_installed(version: str, prefix: str | Path | None = None,
                  package_dir: Path = Path(__file__).resolve().parent) -> Install:
    """The way to *version* for this install (*prefix*: its venv, ``sys.prefix``)."""
    meta = pipx_metadata(prefix)
    if meta is not None:
        main = meta.get("main_package") or {}
        name = main.get("package") or NAME
        url = main.get("package_or_url") or ""
        pipx = shutil.which("pipx") or "pipx"
        if main.get("pinned"):          # held back with `pipx pin`: that stays the owner's call
            return Install("pinned", f"pipx unpin {name}\npipx upgrade {name}")
        # A release named in the URL ("...keepbest.git@1.0.0", maybe "keepbest[jxl] @ ..."): the new one, still pinned.
        pinned = re.fullmatch(r"(.*git\+\S+?\.git)@[^/@\s]+", url)
        if pinned:
            commands = [[pipx, "install", "--force", *meta.get("venv_args", []),
                         *_pip_args(main),
                         f"{pinned.group(1)}@{version}"]]
            # --force starts a new venv: what was injected goes in again, with its own pip
            # options (a folder of wheels, as the README has it for image-based systems).
            injected: dict[tuple[str, ...], list[str]] = {}
            for package, info in sorted((meta.get("injected_packages") or {}).items()):
                info = info or {}
                injected.setdefault(tuple(_pip_args(info)), []).append(info.get("package_or_url") or package)
            commands += [[pipx, "inject", name, *packages, *options] for options, packages in injected.items()]
        else:
            commands = [[pipx, "upgrade", name]]
        return Install("pipx", "\n".join(shlex.join(["pipx", *c[1:]]) for c in commands), commands)
    top = package_dir.parent
    if (top / ".git").exists():
        return Install("checkout", f"git -C {shlex.quote(str(top))} pull")
    return Install("other", f"pipx install --force git+{REPO}")


def install(commands: list[list[str]], log: Path, timeout: float = 900) -> tuple[int, str]:
    """Run the update (pipx clones and builds: about a minute); return the exit
    code of the first command that failed (else 0) and the end of the output,
    which is also kept in *log*."""
    out, code = [], 0
    for argv in commands:
        out.append(f"$ {shlex.join(argv)}")
        try:
            r = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout,
                               env=_git_env(), start_new_session=True)
        except subprocess.TimeoutExpired:
            code = 124
            out.append(tr("stopped after {seconds} seconds", seconds=f"{timeout:.0f}"))
        except OSError as exc:
            code = 127
            out.append(str(exc))
        else:
            code = r.returncode
            out.append((r.stdout + r.stderr).strip())
        if code != 0:
            break
    text = "\n".join(line for line in out if line)
    try:
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text(text + "\n", encoding="utf-8")
    except OSError:
        pass
    return code, "\n".join(text.splitlines()[-6:])


def restart_argv() -> list[str]:
    """The command keepbest was started with, to start it again after an update."""
    first = Path(sys.argv[0])
    if first.name == NAME and os.access(first, os.X_OK):
        return [str(first), *sys.argv[1:]]
    if first.name == "__main__.py":     # python -m keepbest
        return [sys.executable, "-m", NAME, *sys.argv[1:]]
    return [sys.executable, *sys.argv]


def restart(argv: list[str]) -> None:
    """Start *argv* in this process's place (it keeps the process id, so a
    program waiting for keepbest, like picktag, still gets its exit code)."""
    sys.stdout.flush()
    sys.stderr.flush()
    os.execv(argv[0], argv)
