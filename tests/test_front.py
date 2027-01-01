"""The flow talks only to the front end: another one than the terminal sees every
message and question, and nothing reaches the terminal behind its back."""

from contextlib import contextmanager

import pytest

import pictures
from keepbest import front, web
from keepbest.config import load_config
from keepbest.front import (DecisionScreen, EndScreen, FolderScreen, Front, HandledScreen, OverviewScreen,
                            StartScreen)


class Scripted(Front):
    """Answers screens and yes/no questions from a list, as a page's buttons would."""

    def __init__(self, answers):
        self.answers = list(answers)
        self.asked, self.shown = [], []

    def show(self, kind, data):
        self.shown.append(kind)

    def ask(self, screen, again=False):
        self.asked.append(screen)
        answer = self.answers.pop(0)
        offered = {key for _, items in screen.menu for key, _ in items}
        # a key the screen offers, Enter for its primary action, or a number from a range like "1-3"
        assert answer in offered or (answer == "" and screen.primary) or answer.lstrip("i").isdigit(), answer
        return answer

    def confirm(self, question, default=False, tone=""):
        self.asked.append(question)
        return self.answers.pop(0)

    def ask_path(self, prompt, start=None):
        self.asked.append(prompt)
        return self.answers.pop(0)

    @contextmanager
    def progress(self, label, total, about="", size=False):
        yield Silent()

    @contextmanager
    def transient(self, text):
        yield Silent()


class Silent:
    """A counter or status line nobody sees."""
    def advance(self, amount=1):
        pass

    def now(self, text):
        pass

    def refresh(self):
        pass


@pytest.fixture
def run_with(config_file, capfd):
    """Run keepbest in this process with a Scripted front end; returns it."""
    from keepbest import app

    def run(folder, answers, recursive=False, confirm="uncertain", auto=False):
        config, _ = load_config(config_file.path)
        config["_configured_delete_mode"], config["_cli_dry_run"] = config["delete_mode"], False
        settings = {"stages": "1,2,3", "recursive": recursive, "no_ignore": False, "videos": True,
                    "confirm": confirm}
        scripted = Scripted(answers)
        front.use(scripted)
        try:
            with pytest.raises(SystemExit) if not auto else _returns():
                app.run(folder, config, settings, auto=auto)
        finally:
            front.use(None)
        out, err = capfd.readouterr()
        assert out == "" and err == ""
        assert scripted.answers == []      # every answer was asked for
        return scripted
    return run


@contextmanager
def _returns():
    yield


def screens(scripted):
    return [type(q) for q in scripted.asked if not isinstance(q, str)]


def test_a_review_goes_through_the_front_end(library, run_with):
    library.photo("a.png", 1, size=(640, 480))
    library.variant("a.png", "a small.jpg", change=pictures.downscaled)
    scripted = run_with(library.path, ["", "", "", "q"], confirm="always")
    assert screens(scripted) == [StartScreen, DecisionScreen, OverviewScreen, EndScreen]
    decision = scripted.asked[1]
    assert [m["path"].name for m in decision.group.images] == ["a.png", "a small.jpg"]
    assert library.files() == ["a.png"]
    assert {"banner", "stage3_header", "outcome", "summary", "goodbye"} <= set(scripted.shown)


def test_marks_and_navigation_are_keys(library, run_with):
    library.photo("a.png", 1, size=(640, 480))
    library.variant("a.png", "a small.jpg", change=pictures.downscaled)
    # mark as not duplicates, open it again from the overview, continue, finish, quit
    scripted = run_with(library.path, ["", "i", "1", "", "", "q"], confirm="always")
    assert screens(scripted) == [StartScreen, DecisionScreen, OverviewScreen, HandledScreen,
                                 OverviewScreen, EndScreen]
    assert sorted(library.files()) == [".keepbest_ignore.json", "a small.jpg", "a.png"]


def test_folders_and_confirmations(library, run_with):
    library.photo("a.png", 1)
    library.copy_of("a.png", "sub/a.png")
    library.copy_of("a.png", "sub/deeper/a.png")
    # folder list: switch "sub" off and, asked about the folder below it, say no; done; start; quit
    scripted = run_with(library.path, ["f", "1", False, "", "", "q"], recursive=True)
    assert FolderScreen in screens(scripted)
    assert any(isinstance(q, str) and q.startswith("Also switch") for q in scripted.asked)
    assert library.files() == ["a.png", "sub/a.png"]


def test_the_terminal_asks_nothing():
    """--auto's front end shows messages only; a question there is a bug."""
    from keepbest.terminal import TERMINAL, NeedsPage
    with pytest.raises(NeedsPage):
        TERMINAL.ask(EndScreen(prompt="Action: ", primary="Quit", menu=[]))
    with pytest.raises(NeedsPage):
        TERMINAL.confirm("Delete?")


def test_auto_asks_nothing(library, run_with):
    library.photo("a.png", 1)
    library.copy_of("a.png", "b.png")
    scripted = run_with(library.path, [], auto=True)
    assert scripted.asked == [] and library.files() == ["a.png"]


# --- what long work is at ------------------------------------------------------------------
def test_the_page_learns_what_a_counter_waits_for(monkeypatch):
    """Sent at most every PROGRESS_INTERVAL, the name before a long file could be the last one shown."""
    clock = [100.0]
    monkeypatch.setattr(web.time, "monotonic", lambda: clock[0])
    front_end = web.WebFront(echo=False)
    sent = []
    monkeypatch.setattr(front_end, "_update", lambda event: sent.append(dict(event)))
    with front_end.progress("Reading", 100, "To compare them.", size=True) as bar:
        bar.now("small.png")
        bar.advance(40)
        bar.now("long.mp4")                      # right after: not sent at once
        assert sent[-1]["now"] == "small.png"
        clock[0] += web.PROGRESS_INTERVAL
        bar.refresh()                            # while it waits for the long one
        assert (sent[-1]["now"], sent[-1]["done"], sent[-1]["elapsed"]) == ("long.mp4", 40, 0.2)
        count = len(sent)
        clock[0] += 5
        bar.refresh()                            # nothing new
        assert len(sent) == count
        bar.advance(60)
    assert sent[-1]["done"] == 100 and not sent[-1]["running"] and sent[-1]["now"] == ""
    assert sent[-1]["about"] == "To compare them." and sent[-1]["size"]


def test_the_terminal_counter_names_the_file_on_one_line(monkeypatch, capsys):
    from keepbest import ui
    from keepbest.terminal import TERMINAL
    monkeypatch.setattr(ui.sys.stdout, "isatty", lambda: True, raising=False)
    monkeypatch.setattr(ui, "terminal_width", lambda: 60)
    with TERMINAL.progress("Reading", 2048, size=True) as bar:
        bar._last_draw = 0
        bar.now("a folder with a long name/and\nanother one/pic\udcff.png")
        line = capsys.readouterr().out.split("\r")[-1]
    shown = ui._ANSI_RE.sub("", line)
    assert shown.startswith("Reading... 0 B/2.0 KB (0%) · …") and shown.rstrip().endswith("/pic?.png")
    assert "\n" not in shown and ui.display_width(shown) <= 60
