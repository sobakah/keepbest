"""What keys do on the page, in a real browser (skipped without Chrome or Chromium):
Enter removes files, so it must reach the question only when it is meant for it."""

import subprocess
import sys
import time

import pytest

from browser import CHROME, Browser
from conftest import ADDRESS, REPO, make_video, remux, requires_ffmpeg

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
