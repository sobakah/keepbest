"""Finding files, excluding folders and the folder list's selection logic."""

import contextlib
import json
import os
from types import SimpleNamespace

import pytest

from conftest import asked, shown

from keepbest import app, front, web
from keepbest.config import DEFAULT_CONFIG
from keepbest.app import (ROOT, FolderIndex, find_images, media_text, normalize_excluded,
                         parse_numbers, subfolders_along, switch_folders)


@pytest.fixture
def tree(library):
    library.photo("main.jpg", 1)
    library.photo("Familie/a.jpg", 2)
    library.photo("Urlaub/Strand/b.jpg", 3)
    library.photo("Urlaub/Berge/c.jpg", 4)
    library.photo(".thumbnails/hidden.jpg", 5)
    library.photo(".hidden.jpg", 6)
    return library


def names(paths, base):
    return sorted(p.relative_to(base).as_posix() for p in paths)


def test_hidden_files_and_folders_are_skipped(tree):
    assert names(find_images(tree.path, recursive=True), tree.path) == [
        "Familie/a.jpg", "Urlaub/Berge/c.jpg", "Urlaub/Strand/b.jpg", "main.jpg"]


def test_the_recycle_bin_of_a_nas_is_not_scanned(tree, run_cli, tmp_path):
    """A picture deleted there was compared like any other, and could be the copy that stayed."""
    tree.copy_of("main.jpg", "#recycle/Familie/main.jpg")
    assert not any("#recycle" in name for name in names(find_images(tree.path, recursive=True), tree.path))
    run_cli(tree.path, "-r", "--auto")
    assert {"main.jpg", "#recycle/Familie/main.jpg"} <= set(tree.files())
    assert "#recycle" not in [d["name"] for d in web.list_folders(str(tree.path))["dirs"]]
    groups = tmp_path / "groups.json"
    groups.write_text(json.dumps({"v": 1, "groups": [[str(tree / "main.jpg"), str(tree / "#recycle/Familie/main.jpg")]]}))
    assert app.load_groups(groups)[0] == []


def test_without_subfolders_only_the_main_folder_is_scanned(tree):
    assert names(find_images(tree.path, recursive=False), tree.path) == ["main.jpg"]


def test_names_with_other_digits_are_sorted_like_text(library):
    """str.isdigit() is true for these, but int() reads none of them."""
    library.photo("10²3.jpg", 1)
    library.photo("①.jpg", 2)
    library.photo("5²/a.jpg", 3)
    assert names(find_images(library.path, recursive=True), library.path) == ["10²3.jpg", "5²/a.jpg", "①.jpg"]
    assert "5²" in str(FolderIndex().entries(library.path))


def test_typescript_files_are_not_videos(library, run_cli):
    """.ts and .mts are MPEG-TS videos, but also source code."""
    for name in ("a/index.ts", "b/index.ts", "a/main.mts", "b/main.mts"):
        (library / name).parent.mkdir(exist_ok=True)
        # starts with a G, as every packet of a video does
        (library / name).write_text("GET;\n" + "".join(f"export const x{i} = {i};\n" for i in range(99)))
    before = library.files()
    assert find_images(library.path, recursive=True) == []
    run_cli(library.path, "-r", "--auto")
    assert library.files() == before


def test_a_video_with_the_wrong_ending_is_still_a_video(library):
    """An MP4 a downloader saved as .ts, or a recording that starts with damaged packets."""
    (library / "film.ts").write_bytes(b"\0\0\0\x20ftypisom\0\0\2\0" + b"\0" * 2000)
    (library / "damaged.m2ts").write_bytes(bytes(range(256)) * 8)
    assert names(find_images(library.path, recursive=False), library.path) == ["damaged.m2ts", "film.ts"]


@pytest.mark.parametrize("name, packet", [("a.ts", 188), ("a.mts", 192), ("a.m2ts", 192), ("a.ts", 204)])
@pytest.mark.parametrize("cut", [0, 100])
def test_transport_streams_are_videos(library, name, packet, cut):
    header = b"\0\0\0\0" if packet == 192 else b""        # the time code of a camera's packets
    stream = (header + b"\x47" + b"\0" * (packet - len(header) - 1)) * 20
    (library / name).write_bytes(stream[cut:])             # a recording may start within a packet
    assert names(find_images(library.path, recursive=False), library.path) == [name]


def test_a_folder_that_is_there_twice_is_read_once(tree, monkeypatch):
    """Mounted in two places. A mount needs root, so here the walk follows a symlink."""
    os.symlink(tree / "Urlaub", tree / "Zweitmal")
    walk = os.walk
    monkeypatch.setattr(os, "walk", lambda top, followlinks: walk(top, followlinks=True))
    assert names(find_images(tree.path, recursive=True), tree.path) == [
        "Familie/a.jpg", "Urlaub/Berge/c.jpg", "Urlaub/Strand/b.jpg", "main.jpg"]
    # Left out under one name, its files don't come in under the other.
    assert names(find_images(tree.path, True, {"Urlaub", "Urlaub/Berge", "Urlaub/Strand"}), tree.path) == [
        "Familie/a.jpg", "main.jpg"]


def test_auto_reads_the_folder_once(tree, monkeypatch):
    from keepbest import app
    from keepbest.config import load_config
    calls, find = [], app.find_images
    monkeypatch.setattr(app, "find_images", lambda *args, **kwargs: calls.append(args) or find(*args, **kwargs))
    settings = {"stages": "1", "recursive": True, "no_ignore": False, "videos": True, "confirm": "never"}
    assert app.run(tree.path, load_config()[0], settings, auto=True) == 0
    assert len(calls) == 1


def test_symlinks_are_not_followed(tree):
    os.symlink(tree / "main.jpg", tree / "link.jpg")
    assert "link.jpg" not in names(find_images(tree.path, recursive=True), tree.path)


def test_exclude_takes_the_subfolders_along(tree):
    excluded = normalize_excluded(tree.path, ["Urlaub"])
    assert excluded == {"Urlaub", "Urlaub/Strand", "Urlaub/Berge"}
    assert names(find_images(tree.path, True, excluded), tree.path) == ["Familie/a.jpg", "main.jpg"]


def test_exclude_dot_leaves_out_only_the_main_folder(tree):
    excluded = normalize_excluded(tree.path, ["."])
    assert names(find_images(tree.path, True, excluded), tree.path) == [
        "Familie/a.jpg", "Urlaub/Berge/c.jpg", "Urlaub/Strand/b.jpg"]


def test_exclusions_only_apply_to_recursive_scans(tree):
    assert names(find_images(tree.path, False, {ROOT}), tree.path) == ["main.jpg"]


def test_files_in_scope(tree):
    index = FolderIndex()
    settings = {"recursive": True, "excluded": set(), "videos": True}
    assert index.in_scope(tree.path, settings) == (4, 0)
    assert index.in_scope(tree.path, {**settings, "excluded": {"Urlaub/Strand"}}) == (3, 0)
    assert index.in_scope(tree.path, {**settings, "recursive": False}) == (1, 0)


# --- the folder list ----------------------------------------------------------
def test_a_changed_setting_looks_at_no_file_again(tree, monkeypatch):
    """With tens of thousands of files, every click took seconds on a NAS."""
    looked = []
    monkeypatch.setattr(app, "is_video", lambda path: looked.append(path) or False)

    class Clicks(front.Front):
        keys = ["3", "r", "r", "f", "1", "m", "", "7"]
        screens = []

        def show(self, kind, data):
            pass

        def confirm(self, question, default=False, tone=""):
            return True

        def ask(self, screen, again=False):
            self.screens.append(screen)
            if not self.keys:
                raise front.BackToStart
            return self.keys.pop(0)
    monkeypatch.setattr(front, "_front", Clicks())
    monkeypatch.setattr(app, "transient", lambda text: contextlib.nullcontext(SimpleNamespace(now=lambda text: None)))
    settings = {"stages": "1,2,3", "recursive": True, "no_ignore": False, "videos": True, "confirm": "uncertain",
                "excluded": set()}
    with pytest.raises(front.BackToStart):
        app.start_screen(tree.path, dict(DEFAULT_CONFIG), settings, FolderIndex(), None)
    assert [s.in_scope for s in Clicks.screens if hasattr(s, "in_scope")] == [4, 4, 1, 4, 2, 2]
    assert len(looked) == 4                          # each file once


def test_a_folder_can_be_switched_without_its_subfolders(entries):
    excluded = set()
    switch_folders(excluded, entries, [2], with_subfolders=False)    # Urlaub only
    assert excluded == {"Urlaub"}


def test_subfolders_along_tells_what_would_change(entries):
    assert subfolders_along(set(), entries, [2]) == (["Urlaub"], 2)          # Berge and Strand
    assert subfolders_along(set(), entries, [1]) == ([], 0)                  # Familie has none
    assert subfolders_along(set(), entries, [2, 3, 4]) == ([], 0)            # all listed themselves
    assert subfolders_along(set(), entries, [2, 4]) == (["Urlaub"], 1)       # only Berge goes along
    assert subfolders_along({"Urlaub"}, entries, [2]) == ([], 0)             # they are on already


def test_the_folder_list_asks_before_switching_subfolders(tree, run_cli):
    # f opens the list, 2 is Urlaub with Berge and Strand below it
    declined = run_cli(tree.path, "-r", keys=["f", "2", "n", "", "q"])
    question = next(q for q in declined.questions if q["kind"] == "confirm")
    assert question["prompt"] == "Also switch the 2 subfolders below Urlaub/?" and question["default"] is True
    assert asked(declined, "FolderScreen")[-1]["chosen"] == 3                # of 4
    accepted = run_cli(tree.path, "-r", keys=["f", "2", "", "", "q"])        # Enter = yes
    assert asked(accepted, "FolderScreen")[-1]["chosen"] == 1
    no_question = run_cli(tree.path, "-r", keys=["f", "1", "", "q"])         # Familie has none
    assert not any(q["kind"] == "confirm" for q in no_question.questions)


def test_folders_count_images_and_videos_apart(tree):
    (tree.path / "Urlaub" / "clip.mp4").write_bytes(b"not decoded")   # the list goes by extension
    (tree.path / "Urlaub" / "Strand" / "wave.mkv").write_bytes(b"not decoded")
    kinds = FolderIndex().folder_kinds(tree.path)
    assert kinds == {ROOT: (1, 0), "Familie": (1, 0), "Urlaub": (0, 1), "Urlaub/Strand": (1, 1),
                     "Urlaub/Berge": (1, 0)}


@pytest.mark.parametrize("images, videos, scanned, text", [
    (1, 0, True, "1 image"),
    (3, 1, True, "3 images · 1 video"),
    (0, 2, True, "2 videos"),
    (2, 1, False, "2 images · 1 video (not scanned)"),
    (0, 0, True, ""),
])
def test_media_text(images, videos, scanned, text):
    assert media_text(images, videos, scanned) == text


def test_the_folder_list_shows_images_and_videos(tree, run_cli):
    (tree.path / "Urlaub" / "clip.mp4").write_bytes(b"not decoded")
    (tree.path / "Urlaub" / "Strand" / "wave.mkv").write_bytes(b"not decoded")
    screen = asked(run_cli(tree.path, "-r", keys=["f", "", "q"]), "FolderScreen")[0]   # open the list, done, quit
    assert screen["header"]["files_text"] == "1 image directly in it"
    assert [(e["name"], e["depth"], e["amount"]) for e in screen["entries"]] == [
        ("Familie", 0, "1 image"), ("Urlaub", 0, "1 video"), ("Berge", 1, "1 image"), ("Strand", 1, "1 image · 1 video")]
    assert (screen["chosen"], screen["scopeText"]) == (4, "4 images · 2 videos")


def test_the_folder_list_marks_videos_that_are_not_scanned(tree, run_cli):
    (tree.path / "Urlaub" / "clip.mp4").write_bytes(b"not decoded")
    screen = asked(run_cli(tree.path, "-r", "--no-videos", keys=["f", "", "q"]), "FolderScreen")[0]
    assert {e["name"]: e["amount"] for e in screen["entries"]}["Urlaub"] == "1 video (not scanned)"
    assert (screen["chosen"], screen["scopeText"]) == (4, "4 images")


@pytest.fixture
def entries(tree):
    found = FolderIndex().entries(tree.path)
    assert [rel for rel, _ in found] == ["Familie", "Urlaub", "Urlaub/Berge", "Urlaub/Strand"]
    return found


def test_each_listed_folder_switches_on_its_own(entries):
    excluded = {"Urlaub", "Urlaub/Berge", "Urlaub/Strand"}           # only Familie selected
    switch_folders(excluded, entries, [4, 1])                        # "4,1": select Strand, unselect Familie
    assert excluded == {"Familie", "Urlaub", "Urlaub/Berge"}


def test_a_parent_takes_its_subfolders_along(entries):
    excluded = set()
    switch_folders(excluded, entries, [2])
    assert excluded == {"Urlaub", "Urlaub/Berge", "Urlaub/Strand"}


def test_a_listed_subfolder_keeps_its_own_choice(entries):
    excluded = {"Urlaub/Berge"}
    switch_folders(excluded, entries, [2, 3])                        # Urlaub off, Berge on
    assert excluded == {"Urlaub", "Urlaub/Strand"}


def test_the_main_folder_is_never_switched_by_numbers(entries):
    excluded = {ROOT}
    switch_folders(excluded, entries, [1, 2, 3, 4])
    assert ROOT in excluded


@pytest.mark.parametrize("text, upper, expected", [
    ("3", 5, [3]), ("2-4", 5, [2, 3, 4]), ("4-2", 5, [2, 3, 4]), ("1,3 5", 5, [1, 3, 5]),
    ("0", 5, None), ("6", 5, None), ("a", 5, None), ("", 5, None),
])
def test_parse_numbers(text, upper, expected):
    assert parse_numbers(text, upper) == expected


def test_with_videos_switched_off_the_hint_names_them(library, run_cli):
    (library / "a.mp4").write_bytes(b"not really a video")
    (library / "b.mp4").write_bytes(b"not really a video either")
    result = run_cli(library.path, "--no-videos", keys=["", "q"])          # Enter: nothing to scan
    assert "Nothing to scan here - include videos, include subfolders or change the directory." in shown(result)


def test_reading_the_folders_says_where_it_is(tree):
    told = []
    find_images(tree.path, recursive=True, now=told.append)
    assert told[0] == f"{tree.path.name} · 0 files so far" and any(text.startswith("Urlaub/Berge · ") for text in told)
