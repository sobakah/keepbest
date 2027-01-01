"""Where the page puts things, at the window sizes people have, in a real browser
(skipped without Chrome or Chromium)."""

import pytest

from browser import CHROME, wait_for_question
from conftest import make_video, remux, requires_ffmpeg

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


# The pictures: how much of each is in the window below the header bar, and their size.
PICTURES = """[...document.querySelectorAll('.cards .viewport, .flip .viewport')].map((e) => {
    const r = e.getBoundingClientRect(), bar = document.querySelector('.top').getBoundingClientRect().bottom;
    return {seen: (Math.min(r.bottom, innerHeight) - Math.max(r.top, bar)) / r.height, width: r.width, height: r.height}; })"""
# Buttons that stick out of their card, or a page wider than the window.
CUT_OFF = """[...document.querySelectorAll('.card button, .card a')].filter((e) => e.getBoundingClientRect().right >
    e.closest('.card').getBoundingClientRect().right - 4).map((e) => e.innerText)
    .concat(document.documentElement.scrollWidth > innerWidth ? ['the page'] : [])"""


def show_pictures(page):
    page.click(".toolbar .switch")
    page.wait("!!document.querySelector('.cards .viewport')")


@pytest.mark.parametrize("size, copies", [((1200, 1800), 1), ((1800, 1200), 3), ((2400, 480), 2)],
                         ids=["two portraits", "four landscapes", "three panoramas"])
def test_a_groups_pictures_are_seen_whole(library, keepbest_page, size, copies):
    library.photo("a.png", 1, size)
    for i in range(copies):
        library.variant("a.png", f"copy {i}.jpg", quality=85 - 10 * i)
    page = keepbest_page(library.path, "-i", "--dry-run")
    page.press("Enter")
    wait_for_question(page, "Duplicate group")
    show_pictures(page)
    for width, height in ((2560, 1300), (1920, 950), (1366, 650), (1200, 800), (1000, 850), (768, 1024)):
        page.resize(width, height)
        pictures = page.js(PICTURES)
        assert len(pictures) == copies + 1
        assert all(p["seen"] > 0.99 for p in pictures), (width, height, pictures)
        assert all(abs(p["width"] / p["height"] - size[0] / size[1]) < 0.05 for p in pictures)
        assert page.js(CUT_OFF) == [], (width, height)
        # Beside each other at one height, or a difference is hard to see.
        tops = page.js("[...document.querySelectorAll('.cards .viewport')].map((e) => Math.round(e.getBoundingClientRect().top))")
        assert len(set(tops)) == len(set(page.js("[...document.querySelectorAll('.cards .card')].map((e) => Math.round(e.getBoundingClientRect().top))")))
    page.resize(390, 800)                     # a phone: one below the other, each fits the window
    assert all(p["height"] < 600 for p in page.js(PICTURES)) and page.js(CUT_OFF) == []
    page.resize(1920, 950)
    page.js("document.querySelectorAll('.segmented button')[1].click()")
    for width, height in ((1920, 950), (1000, 850), (390, 800)):
        page.resize(width, height)
        [picture] = page.js(PICTURES)
        assert picture["seen"] > 0.99, (width, height, picture)


# What is left to scroll below, and whether the pictures and the group's first line are in sight.
REST = """(() => { const line = document.querySelector('.group-about').getBoundingClientRect();
    return {below: document.documentElement.scrollHeight - innerHeight - scrollY,
            line: line.top > document.querySelector('.top').getBoundingClientRect().bottom && line.bottom < innerHeight}; })()"""


@pytest.mark.parametrize("copies", [1, 11], ids=["two", "twelve"])
def test_a_wide_group_is_as_high_as_the_window(library, keepbest_page, copies):
    """The page scrolled on: the group's number left the window, and the log came into it."""
    library.photo("a.png", 1, (1200, 1800))
    for i in range(copies):
        library.variant("a.png", f"copy {i}.jpg", quality=90 - 3 * i)
    page = keepbest_page(library.path, "-i", "--dry-run")
    page.press("Enter")
    wait_for_question(page, "Duplicate group")
    page.resize(1400, 700)
    show_pictures(page)
    for width, height in ((2560, 1300), (1920, 950), (1400, 700), (1920, 950), (1400, 710)):
        page.resize(width, height)
        page.js("new Promise((done) => setTimeout(done, 300))")     # the arrangement comes to rest
        assert page.js(REST) == {"below": 0, "line": True} and abs(page.js(START)) < 2, (width, height)
    # What doesn't fit is in reach: its column scrolls, and the rest stays.
    for column, last in ((".group-side", ".strip"), (".group-pictures", ".card:last-child")):
        page.js(f"document.querySelector('{column}').scrollTo(0, 9999)")
        assert page.js(f"document.querySelector('{last}').getBoundingClientRect().bottom") <= 710, column
        assert page.js(REST) == {"below": 0, "line": True}
    column = ".group-pictures" if copies > 1 else ".group-side"
    for key, end in (("Home", 0), ("PageDown", 1), ("End", 2)):     # the page's keys go to it
        page.js(f"document.body.dispatchEvent(new KeyboardEvent('keydown', {{key: '{key}', bubbles: true}}))")
        at, rest = page.js(f"(() => {{ const c = document.querySelector('{column}'); return [c.scrollTop, c.scrollHeight - c.clientHeight - c.scrollTop]; }})()")
        assert at == 0 if end == 0 else at > 100 if end == 1 else rest < 2, key


def test_the_flip_view_offers_what_a_card_does(library, keepbest_page):
    library.photo("a.png", 1, (900, 600))
    for i in range(2):
        library.variant("a.png", f"copy {i}.jpg", quality=85 - 10 * i)
    page = keepbest_page(library.path, "-i", "--dry-run")
    page.press("Enter")
    wait_for_question(page, "Duplicate group")
    show_pictures(page)
    card = page.js("document.querySelectorAll('.cards .card')[2].innerText")
    page.js("document.querySelectorAll('.segmented button')[1].click()")
    page.wait("!!document.querySelector('.flip')")
    page.js("[...document.querySelectorAll('.group-side .zoom')].find((e) => e.innerText === '#2').click()")
    page.wait("document.querySelector('.group-side .file').innerText.startsWith('copy')")
    side = page.js("document.querySelector('.group-side').innerText")
    for text in ("900×600", "BPP", "Keep", "Not a duplicate", "Show in folder"):
        assert text in card and text in side, text
    page.js("[...document.querySelectorAll('.group-side button')].find((e) => e.innerText.trim() === 'Not a duplicate').click()")
    page.wait("document.querySelectorAll('.question:not(.stale) .flip').length && !document.querySelector('.group-side').innerText.includes('#2')")


def test_an_edge_only_the_other_picture_has_is_in_sight(library, keepbest_page):
    """It lay outside #0's frame, so both pictures looked the same."""
    library.photo("whole.jpg", 1, (1600, 1200))
    library.variant("whole.jpg", "better.jpg", lambda img: img.crop((0, 0, 1600, 1110)), quality=92)
    library.variant("whole.jpg", "whole.jpg", lambda img: img, quality=15)
    page = keepbest_page(library.path, "-i", "--dry-run")
    page.press("Enter")
    wait_for_question(page, "Duplicate group")
    show_pictures(page)
    better, whole = page.js("""[...document.querySelectorAll('.cards .card')].map((card) => {
        const box = card.querySelector('.viewport').getBoundingClientRect(), img = card.querySelector('img').getBoundingClientRect();
        return {name: card.querySelector('.file').innerText, out: Math.max(img.bottom - box.bottom, box.top - img.top),
                part: img.height / box.height}; })""")
    assert better["name"] == "better.jpg" and better["part"] == pytest.approx(.925, abs=.01)
    assert whole["out"] < 1 and whole["part"] == pytest.approx(1, abs=.01)


def test_what_decided_for_a_file_stands_out_beside_its_picture(library, keepbest_page):
    library.photo("a.png", 1, (900, 600))
    library.variant("a.png", "small.png", lambda img: img.resize((450, 300)))
    page = keepbest_page(library.path, "-i", "--dry-run")
    page.press("Enter")
    wait_for_question(page, "Duplicate group")
    won = "[...document.querySelectorAll('.win')].map((e) => e.innerText)"
    assert page.js(won) == ["900×600"]        # the table's cell
    show_pictures(page)
    assert page.js(won) == ["900×600"]
    page.js("document.querySelectorAll('.segmented button')[1].click()")
    page.wait("!!document.querySelector('.flip')")
    assert page.js(won) == ["900×600"]


def test_a_wide_window_is_used(library, keepbest_page):
    library.photo("a.png", 1, (1800, 1200))
    library.variant("a.png", "b.jpg", quality=85)
    page = keepbest_page(library.path, "-i", "--dry-run")
    page.press("Enter")
    wait_for_question(page, "Duplicate group")
    page.resize(1920, 950)
    show_pictures(page)
    page.js("new Promise((done) => setTimeout(done, 200))")
    assert all(p["width"] > 650 for p in page.js(PICTURES))
    beside = page.js("""[document.querySelector('.group-side').getBoundingClientRect().left,
        document.querySelector('.cards').getBoundingClientRect().right]""")
    assert beside[0] > beside[1]
    page.js("scrollBy(0, 200)")               # to the end of what is beside them: the pictures stay
    page.js("new Promise((done) => setTimeout(done, 200))")
    assert all(p["seen"] > 0.99 for p in page.js(PICTURES))


@requires_ffmpeg
def test_a_video_fits_the_window(library, keepbest_page):
    remux(make_video(library / "a.mp4"), library / "b.mkv")
    page = keepbest_page(library.path, "-i", "--dry-run")
    page.press("Enter")
    wait_for_question(page, "Remuxed videos")
    page.click(".question .switch")
    page.wait("!!document.querySelector('.player')")
    for width, height in ((2560, 1300), (1920, 950), (1366, 650), (1000, 850), (390, 800)):
        page.resize(width, height)
        left, bottom, wide = page.js("""(() => { const r = document.querySelector('.player').getBoundingClientRect();
            return [r.left, r.bottom, r.width]; })()""")
        assert abs(page.js(START)) < 2 and bottom <= height and left < 30, (width, height)
        assert wide > width * 0.6 and page.js(CUT_OFF) == [], (width, height)


def test_the_overview_uses_a_wide_window(library, keepbest_page):
    for i in range(9):
        library.photo(f"{i}.png", i + 1)
        library.variant(f"{i}.png", f"{i}.jpg", quality=85)
    page = keepbest_page(library.path, "-i", "--dry-run")
    page.press("Enter")
    wait_for_question(page, "Duplicate group")
    page.press("t")
    wait_for_question(page, "Duplicate groups overview")
    page.resize(2560, 900)                    # all nine in one row
    assert page.js("new Set([...document.querySelectorAll('.grid > li')].map((e) => e.getBoundingClientRect().top)).size") == 1
    page.resize(390, 800)
    assert page.js(CUT_OFF) == []


def test_going_on_is_in_reach_all_over_the_overview(library, keepbest_page):
    for i in range(9):
        library.photo(f"{i}.png", i + 1)
        library.variant(f"{i}.png", f"{i}.jpg", quality=85)
    page = keepbest_page(library.path, "-i", "--dry-run")
    page.press("Enter")
    wait_for_question(page, "Duplicate group")
    page.press("t")
    wait_for_question(page, "Duplicate groups overview")
    page.resize(390, 600)
    for down in (0, 300, 9999):
        page.js(f"scrollBy(0, {down})")
        # the button itself is at its place, nothing lies over it
        assert page.js("""(() => { const r = document.querySelector('.question .btn-primary').getBoundingClientRect();
            return document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2)?.closest('button')?.innerText; })()""") \
            .startswith("Continue with group 1"), down
