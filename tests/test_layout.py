"""Where the page puts things, at the window sizes people have, in a real browser
(skipped without Chrome or Chromium)."""

import pytest

from browser import CHROME, wait_for_question

pytestmark = pytest.mark.skipif(CHROME is None, reason="no Chrome or Chromium")
# How far the open question's first line is below the header bar.
START = """(() => document.querySelector('.question').getBoundingClientRect().top
    - document.querySelector('.top').getBoundingClientRect().bottom)()"""


def decide(page, number, total):
    """Enter, and the next group is there."""
    page.press("Enter")
    page.wait(f"document.querySelector('.crumbs')?.innerText.includes('Group {number} of {total}')")
    page.js("new Promise((done) => setTimeout(done, 200))")


def test_a_group_opens_at_its_start(library, keepbest_page):
    for i in range(4):
        library.photo(f"{i}.png", i + 1)
        library.variant(f"{i}.png", f"{i}.jpg", quality=85)
    page = keepbest_page(library.path, "-i", "--dry-run")
    page.resize(1000, 600)
    page.press("Enter")
    wait_for_question(page, "Duplicate group")
    assert abs(page.js(START)) < 2
    decide(page, 2, 4)
    assert abs(page.js(START)) < 2
    page.resize(390, 700)                     # the log above takes more lines, the header bar two
    assert abs(page.js(START)) < 2
    page.js("scrollTo(0, 0)")                 # reading the log above: the next group doesn't pull the page away
    page.js("new Promise((done) => setTimeout(done, 200))")
    decide(page, 3, 4)
    assert page.js("scrollY") == 0
