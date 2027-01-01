"""Saved sessions, marks, resuming, and the start screen with a saved session."""

import os
from pathlib import Path

import pytest

import pictures
from conftest import asked, shown, summary
from keepbest import core_logic, front
from keepbest import session as session_mod
from keepbest.config import DEFAULT_CONFIG
from keepbest.core_logic import (Group, RunContext, Stats, UserQuit, resume_review, review_groups,
                                stats_from_session, tighten_groups, validate_groups)
from keepbest.session import IgnoreList, SessionStore
from test_front import Scripted


def meta(path: Path) -> dict:
    stat = path.stat()
    return {"path": path, "size": stat.st_size, "mtime_ns": stat.st_mtime_ns}


FIELDS = {"width": 320, "height": 240, "resolution": 76800, "format": "JPEG", "format_rank": 2,
          "lossless": False, "bpp": 2.0, "age": 1.0, "size": 1, "mtime_ns": 1, "numbered": False}


def group(*diffs, limit=20, status="pending", images=None):
    images = images or [{**FIELDS, "path": Path(f"/x/{i}.jpg")} for i in range(len(diffs) + 1)]
    return Group(images=images, diffs=[None, *diffs], limit=limit, borderline_above=limit * 0.8, status=status)


# --- the session file ---------------------------------------------------------
def test_save_and_load(tmp_path):
    store = SessionStore(tmp_path)
    store.save({"groups": [{"status": "pending"}], "exact_groups": []})
    assert store.load()["groups"] == [{"status": "pending"}]


def test_a_folder_name_that_is_not_utf_8_has_a_session(tmp_path):
    import hashlib
    folder = tmp_path / os.fsdecode(b"Bilder \xff")
    store = SessionStore(folder)
    store.save({"groups": [{"status": "pending"}], "exact_groups": []})
    assert store.load()["groups"] == [{"status": "pending"}]
    # a valid name keeps the key it always had, so existing sessions are found
    assert SessionStore(tmp_path).path.stem == hashlib.sha1(str(tmp_path).encode("utf-8")).hexdigest()[:16]


def test_a_group_keeps_its_squares_and_older_sessions_load_without(tmp_path):
    g = group(5, 7)
    g.images[1]["spot"], g.images[2]["spot"] = (0.25, 0.5, 0.015625), (0.75, 0.125, 0.015625)
    store = SessionStore(tmp_path)
    store.save({"groups": [g.to_dict()]})
    loaded = Group.from_dict(store.load()["groups"][0])
    assert [m.get("spot") for m in loaded.images] == [None, [0.25, 0.5, 0.015625], [0.75, 0.125, 0.015625]]
    old = g.to_dict()
    for image in old["images"]:
        del image["spot"]                                    # saved by an older keepbest
    assert [m.get("spot") for m in Group.from_dict(old).images] == [None, None, None]


def test_a_failed_save_leaves_no_temporary_file(tmp_path, monkeypatch, capsys):
    store = SessionStore(tmp_path)
    store.save({"groups": [{"status": "pending"}]})
    def disk_full(*args, **kwargs):
        raise OSError("No space left on device")
    monkeypatch.setattr(session_mod.json, "dump", disk_full)
    store.save({"groups": [{"status": "done"}]})
    monkeypatch.undo()
    assert "Could not save progress" in capsys.readouterr().out
    assert store.load()["groups"] == [{"status": "pending"}]        # the previous save is intact
    assert [p.name for p in store.path.parent.iterdir()] == [store.path.name]


def test_sessions_from_the_old_location_are_found_and_moved(tmp_path, monkeypatch):
    monkeypatch.delenv("KEEPBEST_STATE_DIR")
    project = tmp_path / "project"
    project.mkdir()
    monkeypatch.setattr(session_mod, "project_dir", lambda: project)
    old = SessionStore(tmp_path)
    old.path = old._legacy                                         # as saved by an older version
    old.save({"groups": [{"status": "pending"}]})
    store = SessionStore(tmp_path)
    assert store.path.parent == project / "sessions"
    assert store.load() is not None
    store.save(store.load())
    assert store.path.exists() and not store._legacy.exists()


# --- "not duplicates" marks -------------------------------------------------------
def test_marks_are_remembered_until_a_file_changes(library):
    a, b = library.photo("a.png", 1), library.photo("b.png", 2)
    IgnoreList(library.path).add(meta(a), meta(b))
    assert (library / ".keepbest_ignore.json").exists()
    assert IgnoreList(library.path).contains(meta(b), meta(a))
    os.utime(b, ns=(b.stat().st_atime_ns, b.stat().st_mtime_ns + 10**9))   # "edited"
    assert not IgnoreList(library.path).contains(meta(a), meta(b))


def test_no_ignore_shows_marked_pairs(library):
    a, b = library.photo("a.png", 1), library.photo("b.png", 2)
    IgnoreList(library.path).add(meta(a), meta(b))
    assert not IgnoreList(library.path, enabled=False).contains(meta(a), meta(b))


# --- resuming ------------------------------------------------------------------
def test_changed_or_missing_files_are_dropped_on_resume(library):
    keeper, same, changed, gone = (library.photo(f"{n}.png", i) for i, n in enumerate("kscg", 1))
    g = group(5, 5, 5, images=[meta(keeper), meta(same), meta(changed), meta(gone)])
    os.utime(changed, ns=(changed.stat().st_atime_ns, changed.stat().st_mtime_ns + 10**9))
    gone.unlink()
    groups, dropped_groups, dropped_images = validate_groups([g])
    assert (dropped_groups, dropped_images) == (0, 2)
    assert [m["path"] for m in groups[0].images] == [keeper, same]


def test_a_stricter_limit_takes_out_images_above_it():
    groups, removed = tighten_groups([group(5, 15), group(14), group(18, limit=20, status="done")], 12)
    assert removed == 2
    assert [(len(g.images), g.status) for g in groups] == [(2, "pending"), (2, "done")]  # 2nd group gone
    assert groups[0].limit == 12
    assert groups[1].limit == 20                                   # finished groups are left as they are


def test_a_looser_limit_changes_nothing():
    groups, removed = tighten_groups([group(5, 15)], 28)
    assert removed == 0 and groups[0].limit == 20


def real_groups(library, count):
    """*count* groups of two real files each, keepers a.png, b.png, ..."""
    groups = []
    for i, name in enumerate("abcd"[:count]):
        keeper, copy = library.photo(f"{name}.png", 2 * i + 1), library.photo(f"{name} copy.png", 2 * i + 2)
        groups.append(group(5, images=[{**FIELDS, **meta(keeper)}, {**FIELDS, **meta(copy)}]))
    return groups


def review_context(folder, dry=True, store=None):
    ctx = RunContext(store=store, dry=dry)
    ctx.ignores, ctx.stats = IgnoreList(folder, enabled=False), Stats()
    return ctx


def test_a_resumed_session_starts_at_its_group_when_earlier_ones_are_gone(library):
    groups = real_groups(library, 4)
    saved = {"groups": [g.to_dict() for g in groups], "index": 2}          # stopped at group c
    (library / "a copy.png").unlink()                                      # group a is dropped on resume
    answers = Scripted(["q"])
    front.use(answers)
    try:
        with pytest.raises(UserQuit):
            resume_review(saved, {**DEFAULT_CONFIG, "delete_mode": "dry_run"}, "always", Stats(), str,
                          review_context(library.path))
    finally:
        front.use(None)
    assert [screen.group.images[0]["path"].name for screen in answers.asked] == ["c.png"]


def test_groups_passed_over_before_a_resume_are_not_called_skipped(library):
    """Jumped to group c, quit, and resumed with no questions: a and b were never shown."""
    groups = real_groups(library, 3)
    answers = Scripted([])
    front.use(answers)
    ctx = review_context(library.path, dry=False, store=SessionStore(library.path))
    ctx.groups = groups
    try:
        review_groups(groups, {**DEFAULT_CONFIG, "delete_mode": "trash"}, "never", ctx.stats, str, ctx, start=2)
    finally:
        front.use(None)
    assert [g.status for g in groups] == ["done"] * 3 and answers.asked == []
    assert library.files() == ["a.png", "b.png", "c.png"]


def test_a_group_that_failed_without_asking_opens_from_the_overview(library):
    """Picked from the overview, it shows its screen instead of failing again out of sight."""
    locked = library / "locked"
    locked.mkdir()
    keeper, copy = library.photo("a.png", 1), library.photo("locked/a copy.png", 2)
    clear = group(5, images=[{**FIELDS, **meta(keeper)}, {**FIELDS, **meta(copy)}])
    asked_about = real_groups(library, 2)[1]
    asked_about.diffs = [None, 18]                       # above 0.8 of the limit: borderline
    groups = [clear, asked_about]
    answers = Scripted(["", "", "1", "q"])               # go on, decide b, open group 1 from the overview
    front.use(answers)
    ctx = review_context(library.path, dry=False)
    ctx.groups = groups
    locked.chmod(0o555)
    try:
        with pytest.raises(UserQuit):
            review_groups(groups, {**DEFAULT_CONFIG, "delete_mode": "trash"}, "uncertain", ctx.stats, str, ctx)
    finally:
        locked.chmod(0o755)
        front.use(None)
    screens = [type(s).__name__ for s in answers.asked]
    assert screens == ["FoundScreen", "DecisionScreen", "OverviewScreen", "DecisionScreen"]
    assert answers.asked[-1].group is clear and clear.status == "pending"
    assert ctx.stats.failed == 1


def test_a_group_resolved_after_a_failure_no_longer_counts_as_failed(library, monkeypatch):
    clear = real_groups(library, 1)[0]
    keeper, other = clear.paths
    ctx = review_context(library.path, dry=False)
    trash = core_logic.send2trash

    def refuse_one(path):
        if path == other:
            raise OSError("refused")
        trash(path)
    monkeypatch.setattr(core_logic, "send2trash", refuse_one)
    config = {**DEFAULT_CONFIG, "delete_mode": "trash"}
    core_logic._resolve(clear, 0, config, ctx.stats, str, ctx, automatic=True)
    assert ctx.stats.failed == 1 and clear.is_open
    clear = Group.from_dict(clear.to_dict())             # also after resuming
    core_logic._resolve(clear, 1, config, ctx.stats, str, ctx, automatic=False)
    assert ctx.stats.failed == 0 and clear.status == "done" and not keeper.exists()


def test_groups_found_are_saved_when_the_run_stops_before_the_first(library):
    """Quit can come at any moment: the flag is looked at once."""
    class Quit(Scripted):
        def check_stop(self):
            raise KeyboardInterrupt
    store = SessionStore(library.path)
    ctx = review_context(library.path, dry=False, store=store)
    front.use(Quit([]))
    try:
        with pytest.raises(KeyboardInterrupt):
            review_groups(real_groups(library, 2), {**DEFAULT_CONFIG, "delete_mode": "trash"}, "never",
                          ctx.stats, str, ctx)
    finally:
        front.use(None)
    assert len(store.load()["groups"]) == 2


def test_what_is_left_of_a_dry_run(tmp_path):
    """A kept "a (1).png" that took the name of the removed "a.png" is not paired with it again:
    with the same size and time, the kept file would be taken for its own copy."""
    a1, a, b, small, gone = (tmp_path / n for n in ("a (1).png", "a.png", "b.png", "b small.png", "b tiny.png"))
    ctx = review_context(tmp_path, dry=False)
    ctx.became(a, None)
    ctx.became(a1, a)
    ctx.became(gone, None)
    first = group(5, status="done", images=[{**FIELDS, "path": a1}, {**FIELDS, "path": a}])
    second = group(7, 9, status="done", images=[{**FIELDS, "path": p} for p in (gone, b, small)])
    first.kept, second.kept = 0, 1
    later = core_logic.ExactGroup([{"path": a1, "size": 1, "mtime_ns": 1}, {"path": small, "size": 1, "mtime_ns": 1}])
    data = {"groups": [first.to_dict(), second.to_dict()], "exact_groups": [later.to_dict()], "scanned": 5}
    exact_groups, groups = core_logic.dry_run_from_session(core_logic.remaining_dry_run(data, ctx.now))
    assert [g.paths for g in exact_groups] == [[a, small]]
    assert [(g.paths, g.kept, g.diffs) for g in groups] == [([b, small], 0, [7, 9])]
    ctx.became(small, None)
    assert core_logic.remaining_dry_run(data, ctx.now) is None


def test_statistics_continue_from_the_session():
    stats = stats_from_session({"stats": {"scanned": 51, "exact_deleted": 1, "similar_deleted": 7}}, 0)
    assert (stats.scanned, stats.exact_deleted, stats.similar_deleted) == (51, 1, 7)
    assert stats_from_session({}, 12).scanned == 12              # older sessions


def test_automatic_progress_is_saved_at_most_once_a_second():
    class CountingStore:
        saved = False
        count = 0
        def save(self, data):
            self.count += 1
            self.saved = True
    store = CountingStore()
    ctx = RunContext(store=store)
    ctx.stats, ctx.groups = Stats(), [group(5)]
    for _ in range(100):
        ctx.save(throttle=True)
    assert store.count == 1
    ctx.flush()
    assert store.count == 2


# --- end to end ----------------------------------------------------------------
@pytest.fixture
def three_groups(library):
    for seed in (1, 2, 3):
        library.photo(f"p{seed}.png", seed)
        library.variant(f"p{seed}.png", f"p{seed}.jpg", quality=85)
    return library


def test_an_interrupted_session_ends_with_the_same_totals(three_groups, run_cli, library, tmp_path):
    single = tmp_path / "single"
    import shutil
    shutil.copytree(library.path, single)
    expected = summary(run_cli(single, "--auto"))

    # run 1: start, resolve group 1, quit at group 2, keep the progress
    first = run_cli(library.path, "-i", keys=["", "", "q", ""])
    assert "Progress saved" in first.stdout
    # run 2: resume, resolve groups 2 and 3, finish, quit
    second = run_cli(library.path, "-i", keys=["", "", "", "", ""])
    assert "Resuming" in second.stdout
    totals = summary(second)
    assert (totals["scanned"], totals["visual"]) == (expected["scanned"], expected["visual"]) == (6, 3)
    assert "Totals for the whole session" in second.stdout


def test_the_start_screen_locks_the_session_settings(three_groups, run_cli):
    run_cli(three_groups.path, "-i", keys=["", "q", ""])            # leave a saved session
    before, after = asked(run_cli(three_groups.path, keys=["2", "q"]), "StartScreen")
    stages = next(row for row in before["rows"] if row.get("label") == "Stages")
    assert stages["locked"] and before["primary"].startswith("Resume saved session")
    strictness = {o["label"]: o for o in next(row for row in after["rows"] if row.get("label") == "Strictness")["options"]}
    assert strictness["strict (12)"]["current"] and strictness["loose (28)"]["unavailable"]   # after pressing 2


def test_the_start_screen_says_when_exclude_does_not_apply(library, run_cli):
    """A saved session keeps the folders it was scanned with, and says so."""
    library.photo("in/a.png", 1, size=(640, 480))
    library.variant("in/a.png", "in/a small.jpg", change=pictures.downscaled)
    library.photo("other/b.png", 2, size=(640, 480))
    library.variant("other/b.png", "other/b small.jpg", change=pictures.downscaled)
    run_cli(library.path, "-r", "-i", keys=["", "q", ""])                  # all folders, saved

    def notes(*args):
        rows = asked(run_cli(library.path, *args, keys=["q"]), "StartScreen")[0]["rows"]
        return [row["text"] for row in rows if row["type"] == "note"]

    assert any("--exclude" in text for text in notes("-r", "--exclude=other"))
    assert not any("--exclude" in text for text in notes("-r"))             # nothing was asked for


def test_n_discards_the_session_and_unlocks_everything(three_groups, run_cli):
    run_cli(three_groups.path, "-i", keys=["", "q", ""])
    result = run_cli(three_groups.path, keys=["n", "y", "q"])
    assert "Saved session discarded" in result.stdout
    last = asked(result, "StartScreen")[-1]
    assert not any(row.get("locked") for row in last["rows"]) and last["primary"].startswith("Start scan")


# --- --dry-run always wins --------------------------------------------------------
def test_dry_run_does_not_resume_a_real_session(three_groups, run_cli):
    run_cli(three_groups.path, "-i", keys=["", "q", ""])            # leave a real (trash) session
    before = three_groups.files()
    result = run_cli(three_groups.path, "--dry-run", keys=["", "4", "q"])   # Enter, try the mode, quit
    assert "the saved session is a real run that would delete files" in shown(result)
    assert "this run deletes nothing" in result.stdout
    assert "Resuming" not in result.stdout
    assert three_groups.files() == before


def test_dry_run_does_not_carry_out_a_saved_dry_run(three_groups, run_cli):
    run_cli(three_groups.path, "--dry-run", keys=["", "q"])         # finish a dry run, keep it saved
    before = three_groups.files()
    result = run_cli(three_groups.path, "--dry-run", keys=["a", "q"])   # no carrying out on offer
    assert [key for _, key in result.typos] == ["a"]
    assert "the saved dry run can be opened, not carried out" in shown(result)
    assert three_groups.files() == before
    carried_out = run_cli(three_groups.path, keys=["a", "y", ""])   # without --dry-run it can be
    assert summary(carried_out)["visual"] == 3


def test_coming_back_to_a_saved_dry_run_changes_nothing(three_groups, run_cli, tmp_path):
    """Enter on the start screen opens a saved dry run (as a dry run); carrying it
    out is a button of its own that asks, No by default: Enter alone never deletes."""
    run_cli(three_groups.path, "--dry-run", keys=["", "q"])         # finish a dry run, keep it saved
    before = three_groups.files()
    result = run_cli(three_groups.path, keys=["", "", "", "", ""])
    assert [q.get("screen") or q["kind"] for q in result.questions][:5] == [
        "StartScreen", "OverviewScreen", "AfterDryRunScreen", "confirm", "AfterDryRunScreen"]
    assert "Carry out the dry run: move 3 files to the trash?" in shown(result)
    assert "Nothing changed - the dry run stays saved." in result.stdout
    assert three_groups.files() == before
    assert not (tmp_path / "state" / "journal.jsonl").exists()      # no real run started


def test_a_decision_changed_in_an_opened_dry_run_is_carried_out(one_group, run_cli):
    run_cli(one_group.path, "--dry-run", "-i", keys=["", "1", ""])  # keep #1, finish
    # open it, open group 1, keep its #2 instead, finish, carry it out, yes
    result = run_cli(one_group.path, "-i", keys=["", "1", "2", "", "", "y"])
    (handled,) = asked(result, "HandledScreen")
    chosen = handled["group"]["images"][2]["name"]
    assert chosen != "a 95.jpg" and one_group.files() == [chosen]


def test_dry_run_is_not_carried_out_right_after_it_finished(three_groups, run_cli):
    before = three_groups.files()
    result = run_cli(three_groups.path, "--dry-run", keys=["", "", ""])   # start, then Enter twice
    assert "Carry it out" not in shown(result)
    assert "start keepbest on this folder again without --dry-run" in result.stdout
    assert three_groups.files() == before


def test_a_dry_run_chosen_on_the_start_screen_can_still_be_carried_out(three_groups, run_cli):
    result = run_cli(three_groups.path, keys=["4", "", "", "y"])    # trash -> dry run, start, carry out, yes
    assert "Carry it out: move 3 files to the trash" in shown(result)
    assert len(three_groups.files()) == 3


# --- undoing a decision -------------------------------------------------------------
@pytest.fixture
def one_group(library):
    """One group of three images: a.png (#0), a 95.jpg (#1), a.jpg (#2)."""
    library.photo("a.png", 1)
    library.variant("a.png", "a 95.jpg", quality=95)
    library.variant("a.png", "a.jpg", quality=90)
    return library


def test_a_dry_run_decision_can_be_undone(one_group, run_cli):
    # start, keep #1, jump to group 1 in the overview, undo, keep #0, finish, quit
    result = run_cli(one_group.path, "--dry-run", "-i", keys=["", "1", "1", "u", "", "", ""])
    assert "Undo this decision and choose again" in shown(result)
    assert "Decision undone - choose again." in result.stdout
    assert summary(result)["visual"] == 2                      # counted once, not twice
    assert one_group.files() == ["a 95.jpg", "a.jpg", "a.png"]
    run_cli(one_group.path, keys=["a", "y"])                   # carry out the saved dry run
    assert one_group.files() == ["a.png"]                      # the second choice counts


def test_keeping_another_file_changes_a_dry_run_decision(one_group, run_cli):
    """A decided group's Keep on another file undoes the decision and keeps that one."""
    # start, keep #1, open group 1 in the overview, keep its #2 instead, finish, quit
    result = run_cli(one_group.path, "--dry-run", "-i", keys=["", "1", "1", "2", "", ""])
    (handled,) = asked(result, "HandledScreen")
    chosen = handled["group"]["images"][2]["name"]
    assert handled["group"]["images"][handled["group"]["kept"]]["name"] == "a 95.jpg"
    assert "Keep another file, or skip the group, to change it." in handled["note"]
    assert handled["primary"] == "Back to the overview"
    assert summary(result)["visual"] == 2                      # counted once, not twice
    run_cli(one_group.path, keys=["a", "y"])                   # carry out the saved dry run
    assert one_group.files() == [chosen]


def test_a_group_opened_from_the_overview_leads_back_to_it(library, run_cli):
    for seed in (1, 2, 3):
        library.photo(f"{seed}.png", seed)
        library.variant(f"{seed}.png", f"{seed}.jpg", quality=90)
    # start, the overview from group 1, open group 2, keep its #0: the overview again; continue, skip group 3
    result = run_cli(library.path, "--dry-run", "-i", keys=["", "t", "2", "", "", "s"])
    assert [q.get("screen") for q in result.questions][:6] == [
        "StartScreen", "DecisionScreen", "OverviewScreen", "DecisionScreen", "OverviewScreen", "DecisionScreen"]
    back = result.questions[4]
    assert back["primary"] == "Continue with group 3"            # the walk's next group, not group 2's
    assert result.questions[5]["place"] == [3, 3]


def test_going_back_shows_a_clear_group_instead_of_deciding_it(library, run_cli):
    for seed in (1, 2):
        library.photo(f"{seed}.png", seed)
        library.variant(f"{seed}.png", f"{seed}.jpg", quality=90)
    library.photo("3.png", 3)
    library.variant("3.png", "3 bright.png", lambda img: pictures.brighter(img, 1.11))   # asked about
    # start, the overview first, decide group 2 there, continue with group 3, back to group 1, skip it
    result = run_cli(library.path, keys=["", "t", "2", "", "", "p", "s", "s", "", "n", "q"], look=True)
    assert [q["number"] for q in asked(result, "DecisionScreen")][:3] == [2, 3, 1]
    assert library.files() == ["1.jpg", "1.png", "2.png", "3 bright.png", "3.png"]


def test_skipping_instead_changes_a_dry_run_decision(one_group, run_cli):
    # start, keep #1, open group 1, skip it instead, keep the kept one (nothing changes), finish, quit
    result = run_cli(one_group.path, "--dry-run", "-i", keys=["", "1", "1", "s", "", ""])
    assert summary(result)["visual"] == 0 and summary(result)["skipped"] == 1
    same = run_cli(one_group.path, "--dry-run", "-i", keys=["n", "", "1", "1", "0", "", "", ""])
    assert "That file is the one kept already." in same.stdout


def test_a_real_decision_offers_no_undo(one_group, run_cli):
    # start, keep #1, jump to group 1, "u" does nothing here, finish, quit
    result = run_cli(one_group.path, "-i", keys=["", "1", "1", "u", "", ""])
    assert "Undo this decision" not in shown(result) and "Skip instead" not in shown(result)
    assert one_group.files() == ["a 95.jpg"]


def test_a_handled_group_offers_only_its_own_keys(one_group, run_cli):
    # start, keep #1, open group 1 from the overview, a key it has no button for, continue, finish, quit
    result = run_cli(one_group.path, "--dry-run", "-i", keys=["", "1", "1", "mm", "", "", ""])
    assert [(q["screen"], key) for q, key in result.typos] == [("HandledScreen", "mm")]
    assert result.returncode == 0


# --- asking less during the review ----------------------------------------------
def review(groups, folder, mode, confirm, answers, dry=False):
    """review_groups with these answers; returns what was asked and the context."""
    scripted, ctx = Scripted(answers), review_context(folder, dry=dry)
    ctx.groups = groups
    front.use(scripted)
    try:
        review_groups(groups, {**DEFAULT_CONFIG, "delete_mode": mode}, confirm, ctx.stats, str, ctx)
    finally:
        front.use(None)
    return [s if isinstance(s, str) else type(s).__name__ for s in scripted.asked], ctx


def offered(screen) -> list[str]:
    return [key for _, items in screen.menu for key, _ in items if key in core_logic.LESS]


def test_asking_about_every_group_changes_to_borderline_ones_only(library):
    groups = real_groups(library, 4)
    groups[2].diffs = [None, 18]                                   # c: borderline
    # a decided; on b: borderline only, agreed, b itself still asked about; then only c
    asked_for, ctx = review(groups, library.path, "trash", "always", ["", "b", True, "", "", ""])
    assert asked_for == ["DecisionScreen", "DecisionScreen",
                         "Without asking from now on: 1 group, 1 file to the trash. Go on?",
                         "DecisionScreen", "DecisionScreen", "OverviewScreen"]
    assert [g.decision for g in groups] == ["user", "user", "user", "automatic"]
    assert library.files() == ["a.png", "b.png", "c.png", "d.png"]


def test_asking_less_declined_changes_nothing(library):
    groups = real_groups(library, 2)
    asked_for, ctx = review(groups, library.path, "trash", "always", ["b", False, "s", "s", "", False])
    assert asked_for[1].startswith("Without asking from now on") and asked_for.count("DecisionScreen") == 3
    assert len(library.files()) == 4


def test_no_more_questions_names_borderline_groups_and_leaves_crops_alone(library):
    groups = real_groups(library, 4)
    groups[1].diffs, groups[3].similar = [None, 18], True
    asked_for, ctx = review(groups, library.path, "permanent", "always", ["a", True, "", True, "", False])
    assert asked_for[1] == ("Without asking from now on: 2 groups, 2 files deleted for good. Borderline groups among "
                            "them: 1. Cropped or changed copies are left alone. Go on?")
    assert asked_for[2] == "DecisionScreen"                         # the group on the screen stays the owner's
    assert [g.status for g in groups] == ["done", "done", "done", "skipped"]
    assert library.files() == ["a.png", "b.png", "c.png", "d copy.png", "d.png"]


def test_a_crop_on_the_screen_is_still_asked_about_after_the_change(library):
    groups = real_groups(library, 3)
    groups[0].similar, groups[2].diffs = True, [None, 18]
    asked_for, ctx = review(groups, library.path, "trash", "always", ["a", True, "s", "", False])
    assert asked_for[:3:2] == ["DecisionScreen", "DecisionScreen"]
    assert [g.status for g in groups] == ["skipped", "done", "done"]


def test_asking_less_from_the_overview_at_the_end_goes_on_with_the_rest(library):
    """Jumped to the last group: the first two are still open when the list is through."""
    groups = real_groups(library, 3)
    asked_for, ctx = review(groups, library.path, "dry_run", "always", ["t", "3", "s", "b", "", "", ""], dry=True)
    assert not any(a.startswith("Without") for a in asked_for)     # a dry run changes nothing
    assert [g.status for g in groups] == ["done", "done", "skipped"]


def test_asking_less_is_offered_only_where_it_spares_a_question(library):
    groups = real_groups(library, 3)
    groups[2].diffs = [None, 18]
    scripted, ctx = Scripted(["", "", "", ""]), review_context(library.path)
    ctx.groups = groups
    front.use(scripted)
    try:
        review_groups(groups, {**DEFAULT_CONFIG, "delete_mode": "dry_run"}, "always", ctx.stats, str, ctx)
    finally:
        front.use(None)
    assert [offered(s) for s in scripted.asked] == [["b", "a"], ["a"], [], []]


@pytest.mark.parametrize("fourth", ["s", ""])
def test_asking_less_from_the_overview_does_not_return_to_groups_already_seen(library, fourth):
    """Group 4 was skipped or decided, then group 3 goes by itself: 4 came up again right after it."""
    groups = real_groups(library, 4)
    asked_for, ctx = review(groups, library.path, "trash", "always",
                            ["t", "4", fourth, "1", "s", "2", "s", "b", True, "", "", False])
    assert asked_for.count("DecisionScreen") == 4 and "HandledScreen" not in asked_for
    assert [g.status for g in groups] == ["skipped", "skipped", "done", "skipped" if fourth else "done"]


def test_a_screen_counts_only_the_groups_asked_about(library, run_cli):
    """It said "Group 2 of 5" although three of them were settled without asking."""
    for seed in (1, 3, 5):                                     # clear
        library.photo(f"{seed}.png", seed)
        library.variant(f"{seed}.png", f"{seed}.jpg", quality=90)
    for seed in (2, 4):                                        # borderline
        library.photo(f"{seed}.png", seed)
        library.variant(f"{seed}.png", f"{seed} bright.png", lambda img: pictures.brighter(img, 1.085))
    # start, the overview from the first question, open clear group 3 there, skip it, go on with group 4, finish
    result = run_cli(library.path, "--dry-run", keys=["", "t", "3", "s", "", "s", "", "q"])
    assert not result.typos, result.typos
    places = [(q["place"], q["number"], q["total"]) for q in asked(result, "DecisionScreen")]
    assert places == [([1, 2], 2, 5), ([2, 3], 3, 5), ([3, 3], 4, 5)]   # one opened is one more
    assert [g["unasked"] for g in asked(result, "OverviewScreen")[0]["groups"]] == [False, False, True, False, True]
    assert "You are asked about 2 groups, 3 are settled without asking." in result.stdout


def test_without_clear_groups_every_group_counts(library, run_cli):
    for seed in (1, 2):
        library.photo(f"{seed}.png", seed)
        library.variant(f"{seed}.png", f"{seed}.jpg", quality=90)
    result = run_cli(library.path, "--dry-run", "-i", keys=["", "s", "s", "", "q"])
    assert [q["place"] for q in asked(result, "DecisionScreen")] == [[1, 2], [2, 2]]
    assert "without asking" not in result.stdout
