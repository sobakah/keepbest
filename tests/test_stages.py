"""End to end: the three stages, deleting, the log, renaming and the command line."""

import os
import signal
import time
from pathlib import Path

from PIL import Image

import pytest

import pictures
from conftest import asked, summary
from keepbest.config import DEFAULT_CONFIG


@pytest.fixture
def mixed(library):
    """Two exact copies, two visual copies, one edited version, one unrelated picture."""
    library.photo("a.png", 1)
    library.copy_of("a.png", "backup/a copy.png")                 # stage 1: identical
    library.variant("a.png", "a.jpg", quality=85)                 # stage 3: visually identical
    library.variant("a.png", "a small.jpg", pictures.downscaled)  # stage 3
    library.variant("a.png", "a text.jpg", pictures.with_text, quality=90)  # edited: keep
    library.photo("b.png", 2)                                     # unrelated
    return library


def test_dry_run_finds_all_stages_and_changes_nothing(mixed, run_cli):
    before = mixed.files()
    result = run_cli(mixed.path, "-r", "--auto", "--dry-run")
    assert result.returncode == 0, result.stdout + result.stderr
    assert summary(result) == {**summary(""), "scanned": 6, "exact": 1, "visual": 2}
    assert mixed.files() == before
    for stage in ("Stage 1 · Identical files", "Stage 3 · Visually identical images"):
        assert stage in result.stdout


def test_real_run_moves_copies_to_the_trash_and_logs_them(mixed, run_cli, isolated):
    result = run_cli(mixed.path, "-r", "--auto")
    assert result.returncode == 0
    assert mixed.files() == ["a text.jpg", "a.png", "b.png"]
    trash = isolated / "home" / ".local" / "share" / "Trash" / "files"
    assert sorted(p.name for p in trash.iterdir()) == ["a copy.png", "a small.jpg", "a.jpg"]
    log = (isolated / "state" / "keepbest.log").read_text()
    assert log.count("| TRASHED  |") == 3
    assert "exact copy (identical bytes), automatic" in log


def test_the_copy_number_is_removed_from_a_better_copy(library, run_cli):
    library.photo("photo (1).jpg", 3, size=(640, 480), quality=95)       # the better copy
    library.variant("photo (1).jpg", "photo.jpg", pictures.downscaled)   # smaller copy
    run_cli(library.path, "--auto")
    assert library.files() == ["photo.jpg"]
    assert summary(run_cli(library.path, "--auto"))["visual"] == 0


def three_clear_pairs(library):
    for n in (1, 2, 3):
        library.photo(f"{n}.png", n)
        library.variant(f"{n}.png", f"{n}.jpg", quality=90)


def test_clear_groups_are_removed_after_one_question(library, run_cli):
    three_clear_pairs(library)
    result = run_cli(library.path, keys=["", "", "q"], look=True)
    found = asked(result, "FoundScreen")[0]
    assert (found["clear"], found["borderline"], found["files"]) == (3, 0, 3)
    assert library.files() == ["1.png", "2.png", "3.png"]


def test_clear_groups_can_be_looked_at_before_they_are_removed(library, run_cli):
    """The overview was only reached from a borderline group."""
    three_clear_pairs(library)
    # the overview, group 2 opened and skipped; the rest without asking; finished, the session kept
    result = run_cli(library.path, keys=["", "t", "2", "s", "", "", "n", "q"], look=True)
    assert result.typos == []
    first, second, last = asked(result, "OverviewScreen")
    assert {g["status"] for g in first["groups"]} == {"pending"} and "(3 groups without asking)" in first["primary"]
    assert second["primary"] == "Continue with group 3 (2 groups without asking)"
    assert [g["status"] for g in last["groups"]] == ["done", "skipped", "done"]
    assert len(asked(result, "DecisionScreen")) == 1
    assert library.files() == ["1.png", "2.jpg", "2.png", "3.png"]


def test_a_clear_group_looked_at_is_never_removed_without_asking(library, run_cli):
    three_clear_pairs(library)
    # group 1 opened, left undecided for the overview, "Continue with group 1" asks about it again
    result = run_cli(library.path, keys=["", "t", "1", "t", "", "s", "", "n", "q"], look=True)
    assert result.typos == [] and len(asked(result, "DecisionScreen")) == 2
    assert library.files() == ["1.jpg", "1.png", "2.png", "3.png"]


def test_stopping_before_the_clear_groups_keeps_everything(library, run_cli):
    three_clear_pairs(library)
    result = run_cli(library.path, keys=["", "q", "y"], look=True)
    assert result.returncode == 0 and len(library.files()) == 6
    assert asked(run_cli(library.path, keys=[""], look=True), "StartScreen")[0]["panel"]["open"] == 3


def test_series_numbers_are_not_removed(library, run_cli):
    library.photo("Holiday (12).png", 4)
    library.variant("Holiday (12).png", "IMG_5.jpg", quality=90)
    run_cli(library.path, "--auto")
    assert library.files() == ["Holiday (12).png"]


def test_hard_links_free_no_space(library, run_cli):
    library.photo("a.png", 5)
    os.link(library / "a.png", library / "b.png")
    result = run_cli(library.path, "--auto")
    assert "only the extra name is removed" in result.stdout
    assert "Space freed: 0 B" in result.stdout


# Without stage 1, the byte-identical copy is still in place for stage 3, which
# then finds it as a visually identical picture too: 3 instead of 2.
@pytest.mark.parametrize("stages, exact, visual", [("1", 1, 0), ("3", 0, 3), ("1,3", 1, 2), ("all", 1, 2), ("both", 1, 2)])
def test_choosing_stages(mixed, run_cli, stages, exact, visual):
    counts = summary(run_cli(mixed.path, "-r", "--auto", "--dry-run", "--stages", stages))
    assert (counts["exact"], counts["visual"]) == (exact, visual)


def test_invalid_stages_are_rejected(mixed, run_cli):
    result = run_cli(mixed.path, "--stages", "4")
    assert result.returncode == 2
    assert "stage numbers 1-3" in result.stderr


def test_exclude_leaves_out_subfolders_too(library, run_cli):
    library.photo("keep.png", 1)
    library.copy_of("keep.png", "Urlaub/Strand/copy.png")
    counts = summary(run_cli(library.path, "-r", "--exclude", "Urlaub", "--auto", "--dry-run"))
    assert (counts["scanned"], counts["exact"]) == (1, 0)


@pytest.mark.parametrize("mode, keys, code", [
    (["--auto", "--dry-run"], [], 2),     # --auto: refused, exit code 2
    ([], ["q"], 0),                       # interactive: refused, asked for another folder (q quits)
])
def test_the_home_folder_is_refused_with_the_same_message(run_cli, isolated, mode, keys, code):
    from keepbest.app import protected_message
    home = isolated / "home"
    pictures.save(pictures.photo(1), home / "a.png")
    result = run_cli(home, *mode, keys=keys)
    assert result.returncode == code
    assert protected_message(home) in " ".join(result.stdout.split())   # the same text in both modes


@pytest.mark.parametrize("args, code", [
    (["/does/not/exist", "--auto"], 2),
    (["--version"], 0),
])
def test_exit_codes(run_cli, args, code):
    assert run_cli(*args).returncode == code


def test_a_missing_config_file_is_an_error(mixed, run_cli, tmp_path):
    result = run_cli(mixed.path, "--auto", "-c", tmp_path / "nope.json")
    assert result.returncode == 2


def test_invalid_config_numbers_are_reported(mixed, run_cli, config_file):
    config_file({"compare_size": "big"})
    result = run_cli(mixed.path, "-r", "--auto", "--dry-run")
    assert "'compare_size' must be a whole number" in result.stdout
    assert summary(result)["visual"] == 2          # still compares correctly, with the default


def test_marked_pairs_are_left_out(library, run_cli):
    library.photo("a.png", 1)
    library.variant("a.png", "a.jpg", quality=85)
    library.variant("a.png", "a small.jpg", pictures.downscaled)
    # interactively: Enter starts, i marks the only group, Enter finishes
    result = run_cli(library.path, "--dry-run", "-i", keys=["", "i", ""])
    assert "Marked as not duplicates" in result.stdout
    assert (library / ".keepbest_ignore.json").exists()
    # a.jpg and a small.jpg were only marked against a.png: they are still asked about
    assert summary(run_cli(library.path, "--auto", "--dry-run"))["visual"] == 1
    run_cli(library.path, "--dry-run", "-i", keys=["", "i", ""])
    assert summary(run_cli(library.path, "--auto", "--dry-run"))["visual"] == 0
    assert summary(run_cli(library.path, "--auto", "--dry-run", "--no-ignore"))["visual"] == 2


def test_keeping_another_image_removes_the_others(library, run_cli, isolated):
    library.photo("a.png", 1)
    library.variant("a.png", "a.jpg", quality=90)
    run_cli(library.path, "-i", keys=["", "1", ""])                 # start, keep #1, finish
    assert library.files() == ["a.jpg"]
    assert "to the chosen image), user kept #1" in (isolated / "state" / "keepbest.log").read_text()


def test_permanent_mode_asks_once_before_starting(mixed, run_cli, config_file):
    config_file({"delete_mode": "permanent"})
    before = mixed.files()
    declined = run_cli(mixed.path, "-r", keys=["", "n", "q"])       # start, decline, quit
    assert "Permanent mode: files are deleted for good" in declined.stdout
    assert "Nothing started." in declined.stdout
    assert mixed.files() == before
    accepted = run_cli(mixed.path, "-r", keys=["", "y", ""])        # start, confirm, quit at the end
    assert summary(accepted)["exact"] == 1
    assert "a copy.png" not in " ".join(mixed.files())


def test_declining_a_permanent_deletion_restores_the_group(library, run_cli, config_file):
    """Keeping b.png takes c.png out of the group; saying No to the deletion must
    bring the group back as it was found, so Enter then keeps a.png and removes both."""
    config_file({"delete_mode": "permanent"})
    library.photo("a.png", 1, size=(640, 480))
    library.variant("a.png", "b.png", change=lambda im: pictures.brighter(pictures.downscaled(im), 1.06))
    library.variant("a.png", "c.png", change=lambda im: pictures.brighter(pictures.downscaled(im), 0.94))
    result = run_cli(library.path, "-i", keys=["", "y", "1", "n", "", "y", ""])
    assert "Nothing deleted." in result.stdout and not result.typos
    assert library.files() == ["a.png"]


@pytest.mark.skipif(not __import__("keepbest.image_utils").image_utils.JXL_SUPPORTED,
                    reason="pillow-jxl-plugin not installed")
@pytest.mark.parametrize("prefer_jxl, kept", [(False, "a.png"), (True, "a.jxl")])
def test_prefer_jxl_chooses_between_png_and_jpeg_xl(library, run_cli, config_file, prefer_jxl, kept):
    config_file({"prefer_jxl": prefer_jxl})
    library.photo("a.png", 1)
    library.variant("a.png", "a.jxl", quality=90)                    # lossy JPEG XL copy
    result = run_cli(library.path, "--auto")
    assert summary(result)["visual"] == 1
    assert library.files() == [kept]


@pytest.fixture
def locked(library):
    """A subfolder whose files can't be removed (moving them needs write access)."""
    folder = library / "locked"
    folder.mkdir(parents=True)
    yield folder
    folder.chmod(0o755)


def test_a_failed_removal_keeps_the_copy_number(library, run_cli, locked):
    library.photo("a (1).png", 1)
    library.copy_of("a (1).png", "locked/a (2).png")
    locked.chmod(0o555)
    counts = summary(run_cli(library.path, "-r", "--auto"))
    assert (counts["failed"], counts["renamed"]) == (1, 0)
    assert library.files() == ["a (1).png", "locked/a (2).png"]


def test_a_group_nothing_could_be_removed_from_stays_open(library, run_cli, locked):
    library.photo("photo (1).png", 1, size=(640, 480))
    library.variant("photo (1).png", "locked/photo.jpg", pictures.downscaled, quality=90)
    locked.chmod(0o555)
    # start, keep #0 (fails), keep the session for the open group
    result = run_cli(library.path, "-r", "-i", keys=["", "", "", "y"])
    assert "Nothing was removed - the group stays open." in result.stdout
    assert summary(result)["renamed"] == 0
    assert "photo (1).png" in library.files()
    assert asked(run_cli(library.path, keys=["q"]), "StartScreen")[0]["primary"] == "Resume saved session (1 open group)"


@pytest.mark.parametrize("how", ["auto", "page"])
def test_a_group_that_cant_be_removed_is_tried_once(library, run_cli, locked, how):
    """The group stays open, but a run without questions doesn't start over with it for ever."""
    library.photo("photo.png", 1, size=(640, 480))
    library.variant("photo.png", "locked/photo.jpg", pictures.downscaled, quality=90)
    locked.chmod(0o555)
    if how == "auto":
        result = run_cli(library.path, "-r", "--auto")
    else:   # start, keep the session for the open group, quit
        result = run_cli(library.path, "-r", keys=["", "y", "q"])
    assert summary(result)["failed"] == 1 and result.returncode == 1
    assert library.files() == ["locked/photo.jpg", "photo.png"]
    if how == "page":
        again = asked(run_cli(library.path, keys=["q"]), "StartScreen")[0]
        assert again["primary"] == "Resume saved session (1 open group)"


def test_the_folders_above_home_and_system_folders_are_refused(isolated, monkeypatch):
    from keepbest.app import is_protected
    home = isolated / "home"
    real_home = isolated / "var-home" / "max"
    real_home.mkdir(parents=True)
    (isolated / "linked-home").symlink_to(real_home)
    assert is_protected(home) and is_protected(isolated) and is_protected(Path("/"))
    assert is_protected(Path("/usr")) and is_protected(Path("/etc"))
    assert not is_protected(home / "Pictures") and not is_protected(Path("/mnt"))
    monkeypatch.setenv("HOME", str(isolated / "linked-home"))       # $HOME through a symlink
    assert is_protected(real_home) and is_protected(real_home.parent)
    assert not is_protected(real_home / "Pictures")


def test_a_folder_above_home_is_refused_with_auto(run_cli, isolated):
    pictures.save(pictures.photo(1), isolated / "home" / "a.png")
    pictures.save(pictures.photo(1), isolated / "home" / "b.png")
    result = run_cli(isolated, "-r", "--auto", "--dry-run")
    assert result.returncode == 2 and "are not scanned" in result.stdout


@pytest.mark.parametrize("written", ["Urlaub/../Urlaub", "./Urlaub/", "Urlaub/Strand/.."])
def test_exclude_understands_dots(library, run_cli, written):
    library.photo("keep.png", 1)
    library.copy_of("keep.png", "Urlaub/copy.png")
    counts = summary(run_cli(library.path, "-r", "--exclude", written, "--auto", "--dry-run"))
    assert (counts["scanned"], counts["exact"]) == (1, 0)


def test_exclude_outside_the_folder_is_reported(library, run_cli):
    library.photo("keep.png", 1)
    (library.path.parent / "other").mkdir()
    result = run_cli(library.path, "-r", "--exclude", "../other", "--auto", "--dry-run")
    assert "--exclude ../other is not inside" in result.stdout


@pytest.fixture
def edited_on_top(library):
    """photo.png and photo.jpg are copies; edited.png is close to both but larger,
    so it would be the recommended keeper of all three."""
    def bigger_brighter(img):
        return pictures.brighter(img.resize((640, 480)), 1.05)
    library.photo("photo.png", 1)
    library.variant("photo.png", "photo.jpg", quality=85)
    library.variant("photo.png", "edited.png", bigger_brighter)
    return library


def test_copies_are_still_found_next_to_an_image_marked_against_them(edited_on_top, run_cli):
    first = run_cli(edited_on_top.path, "--dry-run", "-i", keys=["", "i", ""])   # mark the whole group
    assert "Marked as not duplicates" in first.stdout
    again = run_cli(edited_on_top.path, "--auto", "--dry-run")
    assert summary(again)["visual"] == 1                             # photo.png and photo.jpg


def test_i0_takes_only_the_recommended_image_out(edited_on_top, run_cli):
    # start, "only #0 is different", keep the new #0, finish
    result = run_cli(edited_on_top.path, "-i", keys=["", "i0", "", ""])
    assert "Marked #0 edited.png as not a duplicate of the others." in result.stdout
    assert edited_on_top.files() == [".keepbest_ignore.json", "edited.png", "photo.png"]
    assert summary(run_cli(edited_on_top.path, "--auto", "--dry-run"))["visual"] == 0   # nothing left


def save_with_second_picture(img, path, **options):
    """An MPO (as cameras write .jpg files with a second picture) or a two-page TIFF."""
    second = pictures.photo(9, img.size).convert("RGB")
    fmt = "MPO" if path.suffix == ".jpg" else "TIFF"
    img.convert("RGB").save(path, format=fmt, save_all=True, append_images=[second], **options)
    return path


def test_an_mpo_photo_is_compared_and_kept(library, run_cli):
    save_with_second_picture(pictures.photo(1, (320, 240)), library / "camera.jpg", quality=95)
    library.variant("camera.jpg", "export.jpg", quality=80)
    result = run_cli(library.path, "--auto", "--dry-run")
    assert "animated" not in result.stdout
    assert "Kept         camera.jpg" in result.stdout and "Would delete export.jpg" in result.stdout


def test_a_file_with_several_pictures_is_never_removed(library, run_cli):
    library.photo("big.png", 1, size=(640, 480))                    # a better copy of page 1
    with Image.open(library / "big.png") as img:
        save_with_second_picture(img.resize((320, 240)), library / "pages.tif")
    library.variant("big.png", "small.jpg", pictures.downscaled, quality=85)
    result = run_cli(library.path, "--auto", "--dry-run")
    assert "Would delete small.jpg" in result.stdout
    assert "pages.tif" not in result.stdout


def test_keeping_another_image_never_removes_a_file_with_several_pictures(library, run_cli):
    save_with_second_picture(pictures.photo(1, (640, 480)), library / "pages.tif")
    library.variant("pages.tif", "small.jpg", pictures.downscaled, quality=85)
    result = run_cli(library.path, "-i", keys=["", "1", "s", ""])  # keep small.jpg instead, then skip
    assert "nothing would be removed" in result.stdout
    assert library.files() == ["pages.tif", "small.jpg"]


def test_keeping_another_image_leaves_a_file_with_several_pictures_out(library, run_cli):
    """With a third file in the group, the choice is carried out for that one."""
    save_with_second_picture(pictures.photo(1, (640, 480)), library / "pages.tif")
    library.variant("pages.tif", "medium.jpg", pictures.downscaled, quality=95)
    library.variant("pages.tif", "small.jpg", pictures.downscaled, quality=70)
    result = run_cli(library.path, "-i", keys=["", "1", "", ""])   # keep #1 instead, confirm, finish
    assert "holds several pictures, only ever kept" in result.stdout
    assert library.files() == ["medium.jpg", "pages.tif"]


@pytest.mark.skipif(__import__("keepbest.image_utils").image_utils.JXL_SUPPORTED,
                    reason="the hint only appears without pillow-jxl-plugin")
def test_without_the_jxl_plugin_the_hint_names_this_python(library, run_cli):
    library.photo("a.png", 1)
    library.photo("b.png", 2)
    (library / "c.jxl").write_bytes(b"\xff\x0a not really")
    result = run_cli(library.path, "--auto", "--dry-run")
    from keepbest.core_logic import jxl_install_hint   # pip, or pipx inject in a pipx venv
    assert jxl_install_hint()[0] in " ".join(result.stdout.split())


def test_a_pipx_install_is_told_to_inject_the_plugin(monkeypatch):
    import sys
    from keepbest.core_logic import jxl_install_hint
    monkeypatch.setattr(sys, "prefix", "/home/u/.local/share/pipx/venvs/keepbest")
    assert "pipx inject keepbest pillow-jxl-plugin" in jxl_install_hint()[0]


def test_the_kept_file_is_not_removed_by_another_path_to_it(library):
    """A folder mounted in two places; a symlink does the same here."""
    from keepbest.core_logic import RunContext, Stats, execute_deletion
    library.photo("disk/a.png", 1)
    os.symlink(library / "disk", library / "again")
    os.link(library / "disk/a.png", library / "disk/link.png")
    files = [{"path": p, "size": p.stat().st_size, "mtime_ns": p.stat().st_mtime_ns}
             for p in (library / "disk/a.png", library / "again/a.png", library / "disk/link.png")]
    stats = Stats()
    assert execute_deletion(files[0], files[1:], "trash", stats, "exact", str, RunContext(), "") == 1
    assert stats.failed == 1 and (library / "disk/a.png").exists()
    assert not (library / "disk/link.png").exists()                # a hard link is only an extra name


def _dies_on_bad(path, factor):
    """Runs in a worker process."""
    if "bad" in path or ("once" in path and not os.path.exists(path)):
        if "once" in path:
            open(path, "w").close()
        os.kill(os.getpid(), signal.SIGKILL)                        # what the system does when memory runs out
    return path, factor


def test_a_worker_process_that_dies_costs_only_its_picture(tmp_path):
    from keepbest.core_logic import _parallel, _Workers
    names = [f"{n}" for n in range(400)]
    names[5] = names[200] = "bad"
    workers = _Workers()
    try:
        results = _parallel(workers, _dies_on_bad, names, "Reading", 2, lost=lambda name: "lost")
        assert results == ["lost" if n == "bad" else (n, 2) for n in names]
        names[5] = names[200] = "good"
        names[100] = str(tmp_path / "once")                         # works when taken again by itself
        assert _parallel(workers, _dies_on_bad, names, "Reading", 1) == [(n, 1) for n in names]
    finally:
        workers.shutdown()


def test_only_as_many_workers_as_processors_allowed(monkeypatch):
    """A container can be limited to a few of the computer's processors."""
    from keepbest.core_logic import _Workers
    monkeypatch.setattr(os, "cpu_count", lambda: 16)
    monkeypatch.setattr(os, "process_cpu_count", lambda: 2, raising=False)
    workers = _Workers()
    workers.shutdown()
    assert workers.count == 2


def test_a_file_that_vanishes_while_hashing_is_left_out(library, monkeypatch):
    from keepbest import core_logic
    from keepbest.core_logic import RunContext, Stats, find_exact_duplicates
    library.photo("a.png", 1)
    library.copy_of("a.png", "b.png")
    library.copy_of("a.png", "c.png")
    real = core_logic.sha256_file

    def hash_then_vanish(path, read):
        digest = real(path)
        if path.name == "c.png":
            path.unlink()                                           # gone before the group is made
        return digest
    monkeypatch.setattr(core_logic, "sha256_file", hash_then_vanish)
    files = sorted(library.path.iterdir())
    _, groups = find_exact_duplicates(files, {"delete_mode": "dry_run"}, Stats(), lambda p: p.name, RunContext())
    assert [[f["path"].name for f in g.files] for g in groups] == [["a.png", "b.png"]]


def _slow(*args):
    """A picture that takes a second, in a worker process."""
    time.sleep(1)


def test_stopping_ends_the_worker_processes(tmp_path, monkeypatch):
    # They finished every picture they had been handed already: with big JPEG XL
    # files all processors stayed busy long after the page said it had stopped.
    from keepbest import core_logic
    from keepbest.config import DEFAULT_CONFIG
    from keepbest.front import BackToStart
    made, real = [], core_logic._Workers._start

    def start(self):
        real(self)
        made.append(self._pool)
    monkeypatch.setattr(core_logic._Workers, "_start", start)
    monkeypatch.setattr(core_logic, "analyze_image", _slow)
    processes = []

    def stop():
        processes.extend(made[0]._processes.values())
        raise BackToStart
    monkeypatch.setattr(core_logic, "check_stop", stop)
    files = [tmp_path / f"{n}.png" for n in range(2000)]
    with pytest.raises(BackToStart):
        core_logic.find_groups(files, DEFAULT_CONFIG, str)
    deadline = time.monotonic() + 5     # for all together: each was handed 16 pictures
    for process in processes:
        process.join(max(0, deadline - time.monotonic()))
    assert processes and not any(process.is_alive() for process in processes)


def _die_while_looking(*args):
    """A worker killed while it looks whether the run was stopped: a lock it held stays locked."""
    from keepbest import core_logic
    lock = getattr(core_logic._stopped, "_cond", None) or getattr(core_logic._stopped, "get_lock", lambda: None)()
    if lock is not None:
        lock.acquire()
    os._exit(1)


def test_a_worker_that_dies_while_looking_for_a_stop_blocks_nobody():
    from concurrent.futures.process import BrokenProcessPool
    from keepbest import core_logic
    workers = core_logic._Workers()
    try:
        with pytest.raises(BrokenProcessPool):
            workers.submit(core_logic._chunk, _die_while_looking, [1], ()).result(timeout=20)
        workers.restart()
        assert workers.submit(core_logic._chunk, abs, [-1], ()).result(timeout=20) == [1]
    finally:
        for process in list((workers._pool._processes or {}).values()):
            process.terminate()


def test_files_read_whole_count_by_their_size(library, monkeypatch):
    """One big file counted like a small one, and the counter stood still while it was read."""
    from keepbest import core_logic, ui
    (library / "a.png").write_bytes(b"x" * 3_000_000)
    library.copy_of("a.png", "b.png")
    library.photo("other size.png", 1)
    seen = []

    class Bar(ui.progress):
        def advance(self, amount=1):
            super().advance(amount)
            seen.append((self.label, self.done, self.total, self.item))

    monkeypatch.setattr(core_logic, "progress", lambda label, total, about="", size=False: Bar(label, total))
    config = {**DEFAULT_CONFIG, "delete_mode": "dry_run"}
    core_logic.find_exact_duplicates(sorted(library.path.iterdir()), config, core_logic.Stats(), lambda p: p.name,
                                     core_logic.RunContext(dry=True))
    hashing = [s[1:] for s in seen if s[0] == "Hashing same-size files"]
    assert hashing[0] == (1 << 20, 6_000_000, "File 1 of 2: a.png")
    assert hashing[-1] == (6_000_000, 6_000_000, "File 2 of 2: b.png") and len(hashing) > 4
    assert [s[3] for s in seen if s[0] == "Reading file sizes"] == ["a.png", "b.png", "other size.png"]
