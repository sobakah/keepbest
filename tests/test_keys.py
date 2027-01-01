"""What keys do on the page, in a real browser (skipped without Chrome or Chromium):
Enter removes files, so it must reach the question only when it is meant for it."""

import subprocess
import sys
import threading
import time

import pytest

from browser import CHROME, Browser
from conftest import ADDRESS, REPO, make_video, remux, requires_ffmpeg
from keepbest import servermode, web
from keepbest.front import FolderEntry, FolderHeader, FolderScreen

pytestmark = pytest.mark.skipif(CHROME is None, reason="no Chrome or Chromium")
QUESTION = "document.querySelector('.question:not(.stale) .prompt')?.innerText"


def wait_for_question(page, title):
    page.wait(f"{QUESTION} === {title!r}")
    page.js("new Promise((done) => setTimeout(done, 100))")   # it takes keys just after it is drawn


@pytest.fixture
def browser(tmp_path):
    started = []

    def start(url, hosts=""):
        started.append(Browser(tmp_path / "chrome", hosts))
        started[-1].open(url)
        return started[-1]
    yield start
    for each in started:
        each.close()


@pytest.fixture
def keepbest_page(config_file, browser):
    """keepbest on a folder and a browser showing its page."""
    processes = []

    def start(*args):
        proc = subprocess.Popen([sys.executable, "-m", "keepbest", "-c", str(config_file.path), "--no-browser",
                                 *map(str, args)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, cwd=REPO)
        processes.append(proc)
        page = browser(ADDRESS.search(proc.stdout.readline()).group(1))
        wait_for_question(page, "Settings")
        return page
    yield start
    for proc in processes:
        proc.terminate()
        proc.wait(timeout=20)
        proc.stdout.close()


def test_a_held_enter_decides_one_group(library, keepbest_page):
    for i in range(4):
        library.photo(f"{i}.png", i + 1)
        library.variant(f"{i}.png", f"{i}.jpg", quality=85)
    page = keepbest_page(library.path, "-i")
    page.press("Enter")
    wait_for_question(page, "Duplicate group")
    page.press("Enter", repeats=15)
    page.wait("document.body.innerText.includes('Trashed')")
    time.sleep(0.5)                                       # time for more answers, if there were any
    assert len(library.files()) == 7
    page.press("Enter")                                   # pressed again, it decides the next one
    page.wait("document.body.innerText.split('Trashed').length > 2")
    assert len(library.files()) == 6


@requires_ffmpeg
def test_enter_on_a_link_opens_it_and_answers_nothing(library, keepbest_page):
    remux(make_video(library / "a.mp4"), library / "b.mkv")
    page = keepbest_page(library.path, "-i")
    page.press("Enter")
    wait_for_question(page, "Remuxed videos")
    page.js("document.querySelector('article.card a').focus()")
    page.press("Enter")
    time.sleep(0.5)
    assert page.js(QUESTION) == "Remuxed videos" and library.files() == ["a.mp4", "b.mkv"]
    page.press("Enter")                                   # still on the link
    time.sleep(0.5)
    assert page.js(QUESTION) == "Remuxed videos"
    page.click("article.card a")                          # with the mouse, Enter is free for the question again
    page.press("Enter")
    page.wait("document.body.innerText.includes('Trashed')")
    assert library.files() == ["a.mp4"]


def test_the_folder_list_stays_on_the_page_while_it_changes(browser, tmp_path):
    """Each change was a moment without any question on the page: the list vanished and came back."""
    front = web.WebFront(echo=False)
    server = web._Server(front, "token")
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
    answers = []

    def flow():
        on = True
        while not answers or answers[-1] != "":
            answers.append(front.ask(FolderScreen(
                prompt="Folders: ", primary="Done", menu=[("Select", [("1-1", "Switch"), ("m", "Main folder")])],
                header=FolderHeader(1, True, "no files"), entries=[FolderEntry("a", "a/", on, "1 image")],
                chosen=int(on), scope_text="1 image")))
            on = not on
            with front.transient("Counting files..."):   # what it works out takes a moment
                time.sleep(0.8)
        front.confirm("Settings again?")
    threading.Thread(target=flow, daemon=True).start()
    try:
        page = browser(f"http://127.0.0.1:{server.port}/?token=token")
        wait_for_question(page, "Choose folders to scan")
        page.js("""(() => { const tree = document.querySelector('.tree'); window.missing = 0;
            setInterval(() => { if (document.querySelector('.tree') !== tree) window.missing++; }, 10); })()""")
        page.click(".tree input")
        page.wait("!document.querySelector('.tree input').checked && !document.querySelector('.stale')")
        page.press("m")                                   # keys work again after a click on a box
        page.wait("document.querySelector('.tree input').checked && !document.querySelector('.stale')")
        page.press("Enter")
        time.sleep(0.5)
        assert page.js("window.missing") == 0 and answers == ["1", "m", ""]
        wait_for_question(page, "Settings again?")
        assert page.js("!document.querySelector('.tree')")
    finally:
        front.page_gone()
        server.shutdown()
        server.server_close()


def test_keys_answer_nothing_behind_the_trash_view(tmp_path, browser):
    """Server mode's Trash view hides the question, which goes on waiting."""
    front = web.WebFront(echo=False)
    mode = servermode.ServerMode(program="keepbest", host="127.0.0.1", port=0, root=tmp_path,
                                 allowed_hosts=frozenset({"nas.example:8444"}), password="pw")
    server = web._Server(front, "", mode=mode)
    front.mode = mode
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
    answers = []
    asking = threading.Thread(target=lambda: answers.append(front.confirm("Go on?", default=True)), daemon=True)
    asking.start()
    try:
        page = browser("http://nas.example:8444/", hosts=f"MAP nas.example:8444 127.0.0.1:{server.port}")
        page.wait("document.activeElement?.id === 'password'")
        page.press("p")
        page.press("w")
        page.press("Enter")
        wait_for_question(page, "Go on?")
        page.click("button[title='What went to the trash']")
        page.wait("!!document.querySelector('main > [hidden]')")
        page.click("main h1")                             # the focus is on no button
        page.press("Enter")
        page.press("y")
        time.sleep(0.5)
        assert answers == []
        page.click("button[title='What went to the trash']")
        page.js("document.activeElement.blur()")
        wait_for_question(page, "Go on?")
        page.press("Enter")
        asking.join(timeout=10)
        assert answers == [True]
    finally:
        server.shutdown()
        server.server_close()
