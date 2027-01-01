"""The notification when a run needs its reader, in a real browser (skipped without Chrome or
Chromium), and the port that lets the browser remember its permission."""

import socket
import time

import pytest

from browser import CHROME, wait_for_question
from keepbest import cli, web

in_browser = pytest.mark.skipif(CHROME is None, reason="no Chrome or Chromium")
# In place of the browser's own: nothing shows on a desktop. *looking*: the page is in front.
STAND_IN = """(() => { window.sent = []; document.hasFocus = () => window.looking;
    window.Notification = class { constructor(title, options) { sent.push(options.body); } close() {} };
    Notification.requestPermission = async () => (Notification.permission = window.allowed); })()"""
DONE = "The analysis is finished. The duplicates are waiting for you."


def choose(page, allowed="granted"):
    page.js(STAND_IN)
    page.js(f"window.allowed = {allowed!r}")
    page.click(".notify .choice")


@in_browser
@pytest.mark.parametrize("looking, on, expected", [(False, True, [DONE]), (True, True, []), (False, False, [])],
                         ids=["elsewhere", "looking", "off"])
def test_a_finished_analysis_is_told_to_who_looks_elsewhere(library, keepbest_page, looking, on, expected):
    library.photo("a.png", 1)
    library.variant("a.png", "a.jpg", quality=85)
    page = keepbest_page(library.path, "-i", "--dry-run")
    page.js(STAND_IN)
    if on:
        choose(page)
        page.wait("document.querySelector('.notify .choice.on').innerText === 'on' && sent.length === 1")
    page.js(f"window.sent = []; window.looking = {str(looking).lower()}")
    page.press("Enter")
    wait_for_question(page, "Duplicate group")
    assert page.js("sent") == expected
    page.press("Enter")                       # the next question comes at once, without work before it
    wait_for_question(page, "Duplicate groups overview")
    assert page.js("sent") == expected


@in_browser
def test_a_browser_that_refuses_notifications_says_so(library, keepbest_page):
    library.photo("a.png", 1)
    page = keepbest_page(library.path)
    choose(page, "denied")
    page.wait("document.querySelector('.notify').innerText.includes('blocks notifications')")
    assert page.js("sent") == [] and page.js("document.querySelector('.notify .choice.on').innerText") == "off"


@in_browser
def test_a_closed_page_leaves_the_next_keepbest_alone(library, keepbest_page):
    """It would load itself again there, now that both have the same address."""
    library.photo("a.png", 1)
    library.photo("b.png", 2)
    page = keepbest_page(library.path)
    page.press("Enter")
    page.wait("document.querySelector('.question .prompt')?.innerText === 'What next?'")
    page.js("new Promise((done) => setTimeout(done, 200))")
    page.press("q")
    page.click(".status .btn-primary")
    page.wait("document.body.innerText.includes('You can close this tab')")
    page.js("""(() => { window.asked = 0; const real = fetch; window.fetch = (...a) => { asked++; return real(...a); }; })()""")
    time.sleep(2.5)                           # it asked again every two seconds
    assert page.js("asked") == 0


def test_the_page_keeps_its_port(monkeypatch, library, config_file):
    asked = {}
    monkeypatch.setattr(web, "serve", lambda flow, **options: asked.update(options) or 0)
    assert cli.main(["-c", str(config_file.path), "--no-browser", str(library.path)]) == 0
    assert asked["port"] == web.PORT
    with socket.socket() as other:            # another keepbest has it
        other.bind(("127.0.0.1", 0))
        other.listen()
        taken = other.getsockname()[1]
        server, restarted = web._server(web.WebFront(echo=False), taken, "system")
        server.server_close()
        assert server.port != taken and not restarted
    server, _ = web._server(web.WebFront(echo=False), taken, "system")
    server.server_close()
    assert server.port == taken
