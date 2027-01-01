"""Server mode (--listen): the page for the home network behind a login,
inside one folder, the hand-over to media-optimizer as a server, and the
Trash view. servermode.py is lyrembed's and trashview.py media-optimizer's,
copied unchanged (their own tests are there); these check how keepbest uses
them. No browser, no network; the trash is a folder under tmp_path."""

from __future__ import annotations

import http.client
import json
import os
import threading
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

import pytest

import pictures
from browser import CHROME, wait_for_question
from keepbest import app, cli, handoff, servermode, trashview, web

NAS = "nas.example:8444"
KEY = "the-proxy-key"


def _mode(root: Path, **kwargs) -> servermode.ServerMode:
    values = dict(program="keepbest", host="127.0.0.1", port=0, root=root.resolve(),
                  allowed_hosts=frozenset({NAS}), proxy_key=KEY)
    values.update(kwargs)
    return servermode.ServerMode(**values)


@pytest.fixture
def share(tmp_path, monkeypatch):
    top = tmp_path / "share"
    root = top / "Photos"
    (root / "2024").mkdir(parents=True)
    (top / "Private").mkdir()
    monkeypatch.setattr(trashview, "mount_point", lambda path: top)
    return root


def _start(root: Path, **mode) -> web._Server:
    front = web.WebFront(echo=False)
    srv = web._Server(front, "", mode=_mode(root, **mode))
    front.mode = srv.mode
    threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
    return srv


@pytest.fixture
def proxied(share):
    srv = _start(share)
    yield srv
    srv.shutdown()
    srv.server_close()


def _net(srv, method, path, body=None, headers=None, key=KEY, cookie=""):
    conn = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=10)
    sent = {"Host": NAS}
    if key:
        sent[servermode.PROXY_HEADER] = key
    if cookie:
        sent["Cookie"] = cookie
    if body is not None:
        body = json.dumps(body).encode()
        sent.update({"Content-Type": "application/json", "Origin": f"{srv.mode.scheme}://{NAS}"})
    sent.update(headers or {})
    conn.request(method, path, body=body, headers=sent)
    response = conn.getresponse()
    data = response.read()
    conn.close()
    return response, data


def _ask_in_thread(front: web.WebFront, ask):
    result = []
    thread = threading.Thread(target=lambda: result.append(ask()), daemon=True)
    thread.start()
    deadline = time.monotonic() + 5
    while front.question is None and time.monotonic() < deadline:
        time.sleep(0.02)
    return thread, result


def test_server_mode_refuses_everything_without_the_proxy_key(proxied):
    for path in ("/", "/static/app.js", "/api/state", "/api/trash"):
        for key in ("", "wrong"):
            response, _ = _net(proxied, "GET", path, key=key)
            assert response.status == 403, (path, key)
    response, html = _net(proxied, "GET", "/")
    assert response.status == 200 and b"app.js" in html
    assert _net(proxied, "GET", "/api/state", headers={"Host": "evil.example:8444"})[0].status == 400
    assert _net(proxied, "POST", "/api/ping", {}, headers={"Origin": "http://nas.example:8444"})[0].status == 403
    response, data = _net(proxied, "GET", "/api/state?since=0")
    assert json.loads(data)["server"] == {"logout": False, "trash": False}
    # The address media-optimizer's page leads back to: the one this browser uses.
    assert proxied.web.page_url == f"https://{NAS}/"


def test_server_mode_has_no_desktop_actions(proxied):
    for path in ("/api/reveal", "/api/update"):
        assert _net(proxied, "POST", path, {"id": "x"})[0].status == 404, path


def test_server_mode_folders_stay_inside_the_root(proxied, share, monkeypatch):
    listing = json.loads(_net(proxied, "GET", "/api/folders")[1])
    assert listing["path"] == str(share.resolve()) and listing["parent"] == ""
    assert listing["home"] == listing["pictures"] == str(share.resolve())
    for outside in (str(share.parent / "Private"), str(share / ".." / "Private"), "/"):
        assert _net(proxied, "GET", f"/api/folders?path={quote(outside)}")[0].status == 403, outside
    thread, result = _ask_in_thread(proxied.web, lambda: proxied.web.ask_path("Folder"))
    qid = proxied.web.question["id"]
    response, _ = _net(proxied, "POST", "/api/answer", {"id": qid, "value": str(share.parent / "Private")})
    assert response.status == 403
    # The flow drops quotes around a path, so the check must too: with them it is a relative one,
    # inside the root when keepbest was started there.
    monkeypatch.chdir(share)
    for quoted in ("'{}'", '"\t{}"', "' \n'{}"):
        value = quoted.format(share.parent / "Private")
        response, _ = _net(proxied, "POST", "/api/answer", {"id": qid, "value": value})
        assert response.status == 403, value
    response, _ = _net(proxied, "POST", "/api/answer", {"id": qid, "value": str(share / "2024")})
    assert response.status == 200
    thread.join(5)
    assert result == [str(share / "2024")]


def test_server_mode_trash_only_where_an_update_could_go(proxied, share):
    trash = share.parent / f".Trash-{os.getuid()}"
    (trash / "files").mkdir(parents=True)
    (trash / "info").mkdir()
    (trash / "files" / "x.jpg").write_bytes(b"jpg")
    (trash / "info" / "x.jpg.trashinfo").write_text("[Trash Info]\nPath=Photos/2024/x.jpg\nDeletionDate=2026-11-30T10:00:00\n")
    listed = json.loads(_net(proxied, "GET", "/api/trash")[1])
    assert [e["path"] for e in listed["entries"]] == ["2024/x.jpg"]
    entry = listed["entries"][0]["id"]
    assert _net(proxied, "POST", "/api/trash/restore", {"ids": [entry]})[0].status == 409   # no question open
    thread, _ = _ask_in_thread(proxied.web, lambda: proxied.web.ask_path("Folder"))
    response, data = _net(proxied, "POST", "/api/trash/restore", {"ids": [entry]})
    assert response.status == 200 and json.loads(data)["count"] == 1
    assert (share / "2024" / "x.jpg").read_bytes() == b"jpg"
    proxied.web.cancel()
    thread.join(5)


@pytest.mark.parametrize("days, kept", [(30, ["new.jpg"]), (None, ["new.jpg", "old.jpg"])])
def test_server_mode_cleans_up_the_trash_only_when_told(share, monkeypatch, days, kept):
    trash = share.parent / f".Trash-{os.getuid()}"
    (trash / "files").mkdir(parents=True)
    (trash / "info").mkdir()
    for name, date in (("old.jpg", "2026-01-01T10:00:00"), ("new.jpg", datetime.now().isoformat(timespec="seconds"))):
        (trash / "files" / name).write_bytes(b"jpg")
        (trash / "info" / f"{name}.trashinfo").write_text(f"[Trash Info]\nPath=Photos/{name}\nDeletionDate={date}\n")
    made, said = [], []
    real = web._Server
    monkeypatch.setattr(web, "_Server", lambda *a, **k: made.append(real(*a, **k)) or made[-1])
    thread = threading.Thread(target=lambda: web.serve_network(lambda: 0, _mode(share), announce=said.append,
                                                               echo=False, trash_days=days), daemon=True)
    thread.start()
    deadline = time.monotonic() + 5
    while (len(said) < 4 or sorted(p.name for p in (trash / "files").iterdir()) != kept) and time.monotonic() < deadline:
        time.sleep(0.02)
    time.sleep(0.3)                                  # nobody has opened the page yet
    assert sorted(p.name for p in (trash / "files").iterdir()) == kept
    listed = json.loads(_net(made[0], "GET", "/api/trash")[1])
    assert listed["days"] == days and [e["path"] for e in listed["entries"]] == sorted(kept)
    assert any(f"clean-up of the trash is {'on: ' if days else 'off'}" in line for line in said)
    _net(made[0], "GET", "/api/state")               # the first visit: the flow runs, then ends
    while made[0].web.finished is None and time.monotonic() < deadline + 5:
        time.sleep(0.02)
    _net(made[0], "POST", "/api/close", {})
    thread.join(5)
    assert not thread.is_alive()


@pytest.fixture
def recycle(share, monkeypatch):
    """A share with the NAS's recycle bin, and --recycle-bin."""
    (share.parent / "#recycle").mkdir()
    probe = share / "probe"
    probe.touch()
    try:
        os.setxattr(probe, "user.probe", b"1")
    except (AttributeError, OSError):
        pytest.skip("no extended attributes here")
    probe.unlink()
    monkeypatch.setattr(trashview, "use_recycle_bin", True)
    return share.parent / "#recycle"


def notes(path):
    return [name for name in os.listxattr(path) if name.startswith("user.")]


def between_mounts(monkeypatch, bin_folder):
    """The bin is a mount of its own, as in a container: nothing can be renamed into or out of it."""
    import errno

    def refusing(real):
        def move(source, target, **kwargs):
            if (bin_folder in Path(source).parents) != (bin_folder in Path(target).parents):
                raise OSError(errno.EXDEV, "Invalid cross-device link")
            real(source, target, **kwargs)
        return move
    for name in ("rename", "link"):
        monkeypatch.setattr(os, name, refusing(getattr(os, name)))


@pytest.mark.parametrize("mounts", [False, True])
def test_the_recycle_bin_of_the_nas_gets_the_copies(share, recycle, visit, monkeypatch, mounts):
    if mounts:
        between_mounts(monkeypatch, recycle)
    began = time.time_ns()
    v = visit(confirm="never")
    small = share / "a small.jpg"
    before = (small.read_bytes(), small.stat().st_mtime_ns)
    v.answer("", "StartScreen")
    v.question("EndScreen")
    moved = recycle / "Photos" / "a small.jpg"            # its path in the share, as the NAS has it
    assert not small.exists() and (moved.read_bytes(), moved.stat().st_mtime_ns) == before
    assert began < int(os.getxattr(moved, "user.enter_recycle_timestamp")) < time.time_ns()
    assert not list(share.parent.glob(".Trash*"))
    (recycle / "Photos" / "by the NAS.jpg").write_bytes(b"jpg")   # deleted over the network: not ours to list
    listed = json.loads(_net(v.srv, "GET", "/api/trash")[1])
    assert listed["recycleBin"] and [e["path"] for e in listed["entries"]] == ["a small.jpg"]
    assert trashview.delete_older(share, 1, datetime(2100, 1, 1)) == (0, [])        # the NAS empties it
    response, data = _net(v.srv, "POST", "/api/trash/restore", {"ids": [listed["entries"][0]["id"]]})
    assert json.loads(data)["count"] == 1 and not moved.exists()
    assert (small.read_bytes(), small.stat().st_mtime_ns) == before and notes(small) == []


def test_the_recycle_bin_keeps_what_it_has(share, recycle):
    for content in (b"first", b"second"):
        (share / "x.jpg").write_bytes(content)
        assert trashview.into_recycle_bin(share / "x.jpg")
    assert sorted(p.name for p in (recycle / "Photos").iterdir()) == ["x (1).jpg", "x.jpg"]
    entries = trashview.entries(share)
    assert [e.original for e in entries] == [share.resolve() / "x.jpg"] * 2
    newest = next(e for e in entries if e.files_path.read_bytes() == b"second")
    assert trashview.restore(share, [newest.id]) == ([share.resolve() / "x.jpg"], [])
    assert (share / "x.jpg").read_bytes() == b"second"
    assert trashview.delete(share, [e.id for e in entries]) == (1, []) and trashview.entries(share) == []


def test_a_copy_that_fails_leaves_the_file_alone(share, recycle, monkeypatch):
    between_mounts(monkeypatch, recycle)
    (share / "x.jpg").write_bytes(b"jpg")
    monkeypatch.setattr(os, "fsync", lambda fd: (_ for _ in ()).throw(OSError(28, "No space left on device")))
    with pytest.raises(OSError):
        trashview.into_recycle_bin(share / "x.jpg")
    assert (share / "x.jpg").read_bytes() == b"jpg" and notes(share / "x.jpg") == []
    assert not [p for p in recycle.rglob("*") if p.is_file()]


def test_a_file_that_vanishes_while_it_is_copied_is_not_lost(share, recycle, monkeypatch):
    """The NAS empties its bin during a restore: the copy is the only one left, and was deleted."""
    between_mounts(monkeypatch, recycle)
    (share / "x.jpg").write_bytes(b"jpg")
    assert trashview.into_recycle_bin(share / "x.jpg")
    [entry] = trashview.entries(share)
    copy = trashview._copy
    monkeypatch.setattr(trashview, "_copy", lambda source, target: (copy(source, target), source.unlink()))
    assert trashview.restore(share, [entry.id]) == ([share.resolve() / "x.jpg"], [])
    assert (share / "x.jpg").read_bytes() == b"jpg"


def test_a_file_that_cannot_be_removed_stays_in_one_place(share, recycle, monkeypatch):
    between_mounts(monkeypatch, recycle)
    (share / "x.jpg").write_bytes(b"jpg")
    unlink = Path.unlink

    def refuse(path, *args, **kwargs):
        if path == share / "x.jpg":
            raise PermissionError(13, "Permission denied")
        unlink(path, *args, **kwargs)
    monkeypatch.setattr(Path, "unlink", refuse)
    with pytest.raises(PermissionError):
        trashview.into_recycle_bin(share / "x.jpg")
    assert (share / "x.jpg").read_bytes() == b"jpg" and not [p for p in recycle.rglob("*") if p.is_file()]


@pytest.mark.parametrize("mounts", [False, True])
def test_a_restore_never_replaces_a_file_that_just_came(share, recycle, monkeypatch, mounts):
    """It looked for one first, then copied for as long as that took, and replaced what had come."""
    if mounts:
        between_mounts(monkeypatch, recycle)
    (share / "x.jpg").write_bytes(b"old")
    assert trashview.into_recycle_bin(share / "x.jpg")
    [entry] = trashview.entries(share)
    move = trashview._move
    monkeypatch.setattr(trashview, "_move", lambda *paths: ((share / "x.jpg").write_bytes(b"new"), move(*paths)))
    restored, [problem] = trashview.restore(share, [entry.id])
    assert restored == [] and "something is at" in problem
    assert (share / "x.jpg").read_bytes() == b"new" and entry.files_path.read_bytes() == b"old"
    assert not list(share.glob(".*.part"))


@pytest.mark.parametrize("links", [False, True])
def test_a_name_taken_in_the_recycle_bin_gets_a_number(share, recycle, monkeypatch, links):
    """keepbest's and media-optimizer's servers can move files of one name at the same moment."""
    if not links:
        monkeypatch.setattr(os, "link", lambda *a, **k: (_ for _ in ()).throw(OSError(1, "Operation not permitted")))
    (share / "x.jpg").write_bytes(b"ours")
    move = trashview._move

    def late(source, target):
        monkeypatch.setattr(trashview, "_move", move)
        target.write_bytes(b"theirs")
        move(source, target)
    monkeypatch.setattr(trashview, "_move", late)
    assert trashview.into_recycle_bin(share / "x.jpg")
    assert {p.name: p.read_bytes() for p in (recycle / "Photos").iterdir()} == {"x.jpg": b"theirs", "x (1).jpg": b"ours"}


@pytest.mark.parametrize("mounted", [False, True])
def test_a_share_that_cannot_be_read_hides_no_other(share, recycle, monkeypatch, mounted):
    """Path.is_dir as it is before Python 3.14, which the container's image has."""
    root, locked = share.parent.parent.resolve(), share.parent.parent.resolve() / "locked"
    locked.mkdir()

    def is_dir(path, **kwargs):
        if locked in path.parents:
            raise PermissionError(13, "Permission denied")
        return os.path.isdir(path)
    monkeypatch.setattr(Path, "is_dir", is_dir)
    monkeypatch.setattr(trashview, "mounts_below", lambda root: [locked] if mounted else [])
    (share / "x.jpg").write_bytes(b"jpg")
    assert trashview.into_recycle_bin(share / "x.jpg")
    assert trashview.recycle_bins(root) == [(recycle.resolve(), share.parent.resolve())]
    assert [e.original.name for e in trashview.entries(root)] == ["x.jpg"]


def test_without_a_recycle_bin_the_usual_trash_is_used(share, recycle):
    recycle.rmdir()
    (share / "x.jpg").write_bytes(b"jpg")
    assert not trashview.into_recycle_bin(share / "x.jpg")
    recycle.mkdir()
    os.link(share / "x.jpg", share / "y.jpg")             # its other name would carry the notes
    assert not trashview.into_recycle_bin(share / "x.jpg") and notes(share / "y.jpg") == []


def test_server_mode_password_login(share):
    srv = _start(share, proxy_key="", password="pw")
    try:
        response, html = _net(srv, "GET", "/", key="")
        assert response.status == 200 and b"login.js" in html
        for name in ("login.js", "base.css", "style.css", "logo.svg", "icon.svg"):
            assert _net(srv, "GET", f"/static/{name}", key="")[0].status == 200, name
        assert _net(srv, "GET", "/static/app.js", key="")[0].status == 403
        assert _net(srv, "POST", "/api/login", {"password": "no"}, key="")[0].status == 403
        response, _ = _net(srv, "POST", "/api/login", {"password": "pw"}, key="")
        cookie = response.getheader("Set-Cookie").split(";")[0]
        assert json.loads(_net(srv, "GET", "/api/state", key="", cookie=cookie)[1])["server"]["logout"] is True
        assert _net(srv, "POST", "/api/logout", {}, key="", cookie=cookie)[0].status == 200
        assert _net(srv, "GET", "/api/state", key="", cookie=cookie)[0].status == 403
    finally:
        srv.shutdown()
        srv.server_close()


def test_server_page_closing_cancels_nothing_and_start_again_ends(share, monkeypatch):
    made = []
    real = web._Server
    monkeypatch.setattr(web, "_Server", lambda *a, **k: made.append(real(*a, **k)) or made[-1])
    asked = []

    def flow():
        asked.append(web.front_mod.current().confirm("Go on?"))
        return 0
    result = []
    thread = threading.Thread(target=lambda: result.append(web.serve_network(flow, _mode(share), announce=lambda m: None,
                                                                             echo=False)), daemon=True)
    thread.start()
    deadline = time.monotonic() + 5
    while not made and time.monotonic() < deadline:
        time.sleep(0.02)
    srv = made[0]
    _net(srv, "GET", "/api/state")                   # the first visit starts the flow
    while srv.web.question is None and time.monotonic() < deadline:
        time.sleep(0.02)
    srv.closing_at = time.monotonic() - web.CLOSE_GRACE - 5
    srv.last_contact = time.monotonic() - web.HEARTBEAT_TIMEOUT - 5
    time.sleep(1.5)
    assert srv.web.question is not None and not srv.web.gone     # still waiting for an answer
    _net(srv, "POST", "/api/answer", {"id": srv.web.question["id"], "value": True})
    while srv.web.finished is None and time.monotonic() < deadline:
        time.sleep(0.02)
    time.sleep(1.2)
    assert asked == [True] and thread.is_alive()                 # the end stays shown
    _net(srv, "POST", "/api/close", {})                          # "Start again"
    thread.join(5)
    assert result == [0]


class Visitor:
    """A browser on a server that runs the real flow on *root*."""

    def __init__(self, root: Path, monkeypatch, mode=None, **config):
        from keepbest.config import DEFAULT_CONFIG
        made, real = [], web._Server
        monkeypatch.setattr(web, "_Server", lambda *a, **k: made.append(real(*a, **k)) or made[-1])
        config = {**DEFAULT_CONFIG, "strictness": "loose", "log_file": None, "journal_file": None, **config}
        settings = {"stages": "1,2,3", "recursive": True, "no_ignore": False, "videos": True,
                    "confirm": config["confirm"]}
        self.result = []
        self.thread = threading.Thread(daemon=True, target=lambda: self.result.append(web.serve_network(
            lambda: app.run(root, config, settings, auto=False), mode or _mode(root), announce=lambda m: None, echo=False)))
        self.thread.start()
        self.wait(lambda: made)
        self.srv, self.last = made[0], 0
        _net(self.srv, "GET", "/api/state")

    @staticmethod
    def wait(ready, timeout=20.0):
        deadline = time.monotonic() + timeout
        while not ready():
            assert time.monotonic() < deadline, "nothing came"
            time.sleep(0.01)

    def question(self, screen=None) -> dict:
        """The next question; *screen*: which one it has to be."""
        self.wait(lambda: self.srv.web.question is not None and self.srv.web.question["id"] > self.last)
        q = self.srv.web.question
        assert screen is None or q.get("screen", q["kind"]) == screen, q
        return q

    def answer(self, value, screen=None) -> dict:
        q = self.question(screen)
        self.last = q["id"]
        assert _net(self.srv, "POST", "/api/answer", {"id": q["id"], "value": value})[0].status == 200, (q, value)
        return q

    def stop(self) -> None:
        q = self.srv.web.question
        self.last = q["id"] if q else self.last
        assert _net(self.srv, "POST", "/api/quit", {})[0].status == 200

    def kinds(self) -> list[str]:
        return [e["kind"] for e in json.loads(_net(self.srv, "GET", "/api/state")[1])["events"]]


@pytest.fixture
def visit(share, library, monkeypatch):
    """Server mode on a folder with a clear group and a borderline one."""
    visitors = []

    def start(**config):
        photos = type(library)(share)
        photos.photo("a.png", 1)
        photos.variant("a.png", "a small.jpg", quality=90)
        visitors.append(Visitor(share, monkeypatch, **config))
        return visitors[-1]
    yield start
    for v in visitors:
        v.srv.web.page_gone()      # the flow ends at its next question
        v.srv.stop.set()
        v.thread.join(10)


@pytest.mark.skipif(CHROME is None, reason="no Chrome or Chromium")
def test_server_mode_trash_view_gives_the_group_back_where_it_was(visit, browser, share):
    def top(selector):
        return page.js(f"document.querySelector('{selector}').getBoundingClientRect().top")
    # Browser.click would scroll the page to the button, which is always in sight.
    trash = "document.querySelector(\"button[title='What went to the trash']\").click()"
    v = visit(confirm="always", delete_mode="dry_run", mode=_mode(share, proxy_key="", password="pw"))
    page = browser(f"http://{NAS}/", hosts=f"MAP {NAS} 127.0.0.1:{v.srv.port}")
    page.wait("document.activeElement?.id === 'password'")
    for key in ("p", "w", "Enter"):
        page.press(key)
    wait_for_question(page, "Settings")
    page.resize(1000, 400)
    page.press("Enter")
    wait_for_question(page, "Duplicate group")
    for further in (0, 60):                               # at its start, and further down
        page.js(f"scrollBy(0, {further})")
        page.js("new Promise((done) => setTimeout(done, 200))")
        before, scrolled = top(".question"), page.js("scrollY")
        assert scrolled > 100
        page.js(trash)
        page.wait("!!document.querySelector('main > [hidden]')")
        page.js("new Promise((done) => setTimeout(done, 200))")
        assert page.js("scrollY") == 0
        page.js(trash)
        page.wait("!document.querySelector('main > [hidden]')")
        page.js("new Promise((done) => setTimeout(done, 200))")
        assert abs(top(".question") - before) < 2


def test_server_mode_offers_no_viewer_and_no_quit(visit):
    v = visit(confirm="always", delete_mode="dry_run")
    start = v.answer("", "StartScreen")
    assert "Viewer" not in [r.get("label") for r in start["rows"]]
    assert not {"5", "q"} & set(start["keys"]) and {"4", "6", "7"} <= set(start["keys"])
    group = v.answer("", "DecisionScreen")
    assert "v" not in group["keys"]
    assert "Quit" not in json.dumps(group["menu"])
    v.answer("", "OverviewScreen")
    assert "q" not in v.answer("b", "AfterDryRunScreen")["keys"]
    v.question("StartScreen")


def test_server_mode_counts_again_when_the_page_is_opened_later(visit, share, monkeypatch):
    v = visit()
    assert v.question("StartScreen")["inScope"] == 2
    v.answer("4")                                 # a changed setting stays
    mode = v.question("StartScreen")["rows"]
    pictures.photo(5).save(share / "new.png")
    v.last = v.srv.web.question["id"]
    _net(v.srv, "GET", "/")                       # opened again at once: as it is
    time.sleep(0.2)
    assert v.srv.web.question["id"] == v.last and v.srv.web.question["inScope"] == 2
    monkeypatch.setattr(web, "RECOUNT_AFTER", 0)
    _net(v.srv, "GET", "/")
    again = v.question("StartScreen")
    assert again["inScope"] == 3 and again["rows"] == mode
    # a folder chosen again is counted again too
    monkeypatch.setattr(web, "RECOUNT_AFTER", 1000)
    (share / "new.png").unlink()
    v.answer("c")
    v.answer(str(share), "path")
    assert v.question("StartScreen")["inScope"] == 2


def test_server_mode_stopping_a_review_returns_to_the_settings(visit):
    v = visit(confirm="always")
    v.answer("", "StartScreen")
    v.question("DecisionScreen")
    v.stop()
    back = v.question("StartScreen")
    assert back["panel"]["open"] == 1 and "Resume" in back["primary"]   # progress is saved
    assert "summary" in v.kinds() and v.srv.web.finished is None
    v.answer("", "StartScreen")
    v.answer("q", "DecisionScreen")                    # its own key asks about the saved progress
    v.answer(False, "confirm")
    start = v.question("StartScreen")
    assert start["panel"] is None
    v.stop()                                           # nothing runs here: nothing happens
    assert v.srv.web.question["id"] == start["id"] and not v.srv.web.stopping


def test_server_mode_stopping_running_work_returns_to_the_settings(visit, monkeypatch):
    v = visit()
    working, go_on = threading.Event(), threading.Event()
    real = app.find_similar_images

    def slow(*args):
        working.set()
        go_on.wait(10)
        return real(*args)
    monkeypatch.setattr(app, "find_similar_images", slow)
    v.answer("", "StartScreen")
    assert working.wait(20)
    v.stop()
    go_on.set()
    assert v.question("StartScreen")["inScope"] == 2
    monkeypatch.setattr(app, "find_similar_images", real)
    v.answer("", "StartScreen")                        # and the next run isn't stopped
    v.answer("", "FoundScreen")
    end = v.answer("", "EndScreen")
    assert end["primary"] == "Back to settings" and not {"q", "b"} & set(end["keys"])
    assert v.question("StartScreen")["nothingToScan"]


def test_server_mode_forgets_a_run_when_the_next_one_starts(visit):
    v = visit(delete_mode="dry_run")
    v.answer("", "StartScreen")
    v.answer("b", "AfterDryRunScreen")
    v.answer("n", "StartScreen")
    v.answer(True, "confirm")
    first = json.loads(_net(v.srv, "GET", "/api/state")[1])
    v.answer("", "StartScreen")
    v.question("AfterDryRunScreen")
    second = json.loads(_net(v.srv, "GET", "/api/state")[1])
    assert [e["kind"] for e in second["events"]].count("summary") == 1
    assert second["firstEvent"] > first["events"][-1]["id"] >= first["firstEvent"]
    assert [e["id"] for e in second["events"]] == list(range(second["firstEvent"],
                                                             second["firstEvent"] + len(second["events"])))


def test_handoff_starts_media_optimizer_as_a_server(fake_command, monkeypatch, tmp_path):
    cmd = fake_command("media-optimizer", script="echo 'media-optimizer is running at https://nas.example:8445/'")
    monkeypatch.setattr(handoff, "server_mode", True)
    monkeypatch.setattr(handoff, "server", None)
    assert handoff.available() is None                           # no address for its page: not offered
    monkeypatch.setattr(handoff, "server", ("0.0.0.0:8082", "nas.example:8445", str(tmp_path)))
    lines = []
    assert handoff.run(tmp_path, lines.append, "https://nas.example:8444/") == 0
    call = cmd.calls()[0]
    for pair in (["--listen", "0.0.0.0:8082"], ["--root", str(tmp_path)], ["--allow-host", "nas.example:8445"],
                 ["--allow-return", "https://nas.example:8444/"], ["--return-url", "https://nas.example:8444/"]):
        i = call.index(pair[0])
        assert call[i:i + 2] == pair, pair
    assert "--trash-days" not in call
    monkeypatch.setattr(handoff, "trash_days", 30)
    handoff.run(tmp_path, lines.append, "https://nas.example:8444/")
    call = cmd.calls()[1]
    assert call[call.index("--trash-days") + 1] == "30" and "--recycle-bin" not in call
    monkeypatch.setattr(trashview, "use_recycle_bin", True)
    handoff.run(tmp_path, lines.append, "https://nas.example:8444/")
    assert "--recycle-bin" in cmd.calls()[2]


def test_server_mode_follows_only_the_optimizer_it_started(share):
    front = web.WebFront(echo=False)
    front.mode, front.optimizer_host = _mode(share), "nas.example:8445"
    front.show("tool_start", {"name": "media-optimizer", "command": "x", "handoff": True})
    front.show("tool_line", {"text": "media-optimizer is running at https://evil.example:8445/"})
    assert front._tool["url"] is None
    front.show("tool_line", {"text": "media-optimizer is running at https://nas.example:8445/"})
    assert front._tool["url"] == "https://nas.example:8445/"


@pytest.mark.parametrize("argv, message", [
    (["--root", "/x"], "--root only applies together with --listen"),
    (["--listen", "0.0.0.0:8081", "--auto"], "--auto doesn't go with --listen"),
    (["--listen", "0.0.0.0:8081", "--install"], "--install doesn't go with --listen"),
    (["--trash-days", "30"], "--trash-days only applies together with --listen"),
    (["--recycle-bin"], "--recycle-bin only applies together with --listen"),
    (["--listen", "0.0.0.0:8081", "--root", "/x", "--trash-days", "0"], "a whole number of days, 1 or more"),
    (["--listen", "0.0.0.0:8081", "--root", "/x", "--trash-days", "30", "--dry-run"], "doesn't go with --dry-run"),
])
def test_server_mode_options(argv, message, capsys):
    with pytest.raises(SystemExit):
        cli.main(argv)
    assert message in capsys.readouterr().err


def test_server_mode_does_not_start_without_a_login(share, monkeypatch, capsys):
    monkeypatch.delenv("KEEPBEST_PROXY_KEY_FILE", raising=False)
    monkeypatch.delenv("KEEPBEST_PASSWORD_FILE", raising=False)
    assert cli.main(["--listen", "127.0.0.1:18998", "--root", str(share)]) == 2
    assert "needs a login" in capsys.readouterr().out


def test_server_mode_stops_on_sigint_even_when_started_with_it_ignored(share, tmp_path):
    # Started in the background of a script, SIGINT arrived ignored and the
    # container's stop signal did nothing.
    import signal
    import subprocess
    import sys
    key = tmp_path / "key"
    key.write_text("k\n")
    env = {**os.environ, "KEEPBEST_PROXY_KEY_FILE": str(key), "PYTHONPATH": os.pathsep.join(sys.path)}
    proc = subprocess.Popen([sys.executable, "-m", "keepbest", "--listen", "127.0.0.1:18997", "--root", str(share)],
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env,
                            preexec_fn=lambda: signal.signal(signal.SIGINT, signal.SIG_IGN))
    try:
        assert "is running at" in proc.stdout.readline()
        proc.send_signal(signal.SIGINT)
        assert proc.wait(timeout=10) == 130
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()


def test_server_mode_stopped_while_it_prints_its_address(share):
    def stopped(message):
        raise KeyboardInterrupt
    assert web.serve_network(lambda: 0, _mode(share), announce=stopped, echo=False) == 130


def test_server_mode_ends_at_once_when_stopped_in_the_flow(share):
    # A container's stop (SIGINT) ended the flow, then keepbest waited for
    # "Start again" until the container was killed.
    def flow():
        raise KeyboardInterrupt
    result = []
    mode = _mode(share)
    thread = threading.Thread(target=lambda: result.append(web.serve_network(flow, mode, announce=lambda m: None,
                                                                             echo=False)), daemon=True)
    made = []
    real = web._Server

    def capture(*args, **kwargs):
        made.append(real(*args, **kwargs))
        return made[-1]
    web._Server = capture
    try:
        thread.start()
        deadline = time.monotonic() + 5
        while not made and time.monotonic() < deadline:
            time.sleep(0.02)
        _net(made[0], "GET", "/api/state")           # the first visit starts the flow
        thread.join(5)
    finally:
        web._Server = real
    assert not thread.is_alive() and result == [130]
