"""Cropped copies (crops.py): found at any size, always asked about, in step with the normal groups."""

import json

import pytest

import pictures
from conftest import asked, shown, summary
from keepbest import crops
from keepbest.image_utils import analyze_image

pytest.importorskip("numpy")
SIZE = (800, 600)


def cut(left, top, width, height, scale=1.0):
    def change(img):
        w, h = img.size
        part = img.crop((round(left * w), round(top * h), round((left + width) * w), round((top + height) * h)))
        return pictures.downscaled(part, scale)
    return change


@pytest.fixture
def cropped(library):
    """a.png and a smaller, compressed crop of it, next to other pictures."""
    library.photo("a.png", 1, SIZE)
    library.variant("a.png", "part.jpg", cut(.1, .2, .7, .6, .8), quality=80)
    for seed in range(2, 6):
        library.photo(f"other {seed}.png", seed, SIZE)
    return library


def metas(library, *names):
    return [analyze_image(library / n, 8, {"PNG": 3, "JPEG": 2}) for n in names]


def match(library, keeper, other, limit=32):
    return crops.match(*metas(library, keeper, other), 512, limit, .02)


# --- recognising -----------------------------------------------------------------
@pytest.mark.parametrize("box, scale", [
    ((.1, .2, .7, .6), 1), ((0, .15, 1, .75), .5), ((.3, 0, .6, 1), .7), ((.05, .05, .9, .9), 1), ((.3, .25, .55, .55), .6)])
def test_a_crop_is_recognised_at_any_size(library, box, scale):
    library.photo("a.png", 7, SIZE)
    library.variant("a.png", "part.jpg", cut(*box, scale), quality=75)
    score, spot, place = match(library, "a.png", "part.jpg")
    assert score <= 20
    assert place == pytest.approx(box, abs=.01)
    # where they differ most is a place of the part
    assert place[0] - .01 <= spot[0] <= place[0] + place[2] and place[1] - .01 <= spot[1] <= place[1] + place[3]


def test_seen_from_the_crop_the_picture_is_bigger(cropped):
    left, top, width, height = match(cropped, "part.jpg", "a.png")[2]
    assert (left, top, width, height) == pytest.approx((-.1 / .7, -.2 / .6, 1 / .7, 1 / .6), abs=.03)


def test_an_edited_crop_is_another_picture(library):
    library.photo("a.png", 1, SIZE)
    library.variant("a.png", "part.png", lambda img: pictures.with_patch(cut(.1, .2, .7, .6)(img)))
    assert match(library, "a.png", "part.png") is None


def test_different_pictures_and_plain_ones_are_not_similar(library):
    from PIL import Image
    library.photo("a.png", 1, SIZE)
    library.photo("b.png", 2, SIZE)
    sky = Image.linear_gradient("L").resize(SIZE).convert("RGB")
    pictures.save(sky, library / "sky.png")
    pictures.save(sky.crop((0, 100, 800, 500)), library / "sky part.png")
    everything = metas(library, "a.png", "b.png", "sky.png", "sky part.png")
    found = crops.search([m["search"] for m in everything], [m["width"] / m["height"] for m in everything])
    assert crops.refine([m["search"] for m in everything], [m["width"] / m["height"] for m in everything], found) == []


def test_the_memory_does_not_grow_with_every_pair(library, monkeypatch):
    """Many pictures of one shape are compared in parts, which find the same as all at once."""
    import tracemalloc

    import numpy as np
    library.photo("a.png", 1, SIZE)
    library.variant("a.png", "part.jpg", cut(.1, .2, .7, .6), quality=80)
    smalls = [m["search"] for m in metas(library, "a.png", "part.jpg")]
    smalls += [s.tobytes() for s in np.random.default_rng(1).integers(0, 255, (1500, crops.SIDE, crops.SIDE), np.uint8)]
    few = [(w, h) for w, h in crops._shares() if .55 < w < .8 and .55 < h < .8]
    monkeypatch.setattr(crops, "_shares", lambda: few)
    found, peaks = [], []
    for columns in (len(smalls), 100):
        monkeypatch.setattr(crops, "COLUMNS", columns)
        tracemalloc.start()
        found.append([(a, b, round(value, 4), box) for a, b, value, box in crops.search(smalls, [4 / 3] * len(smalls))])
        peaks.append(tracemalloc.get_traced_memory()[1])
        tracemalloc.stop()
    assert found[0] == found[1] and found[0]
    assert peaks[1] < peaks[0] / 2, peaks


# --- asking ----------------------------------------------------------------------
def test_a_crop_is_asked_about_and_the_whole_picture_recommended(cropped, run_cli):
    result = run_cli(cropped.path, keys=["", "", "", "q"])
    [decision] = asked(result, "DecisionScreen")
    group = decision["group"]
    assert [i["name"] for i in group["images"]] == ["a.png", "part.jpg"]
    assert group["why"] == "similar" and group["borderline"] and group["images"][1]["beaten"] == "part"
    assert group["images"][1]["place"] == pytest.approx([.1, .2, .7, .6], abs=.01)
    assert summary(result)["visual"] == 1
    assert cropped.files() == ["a.png"] + [f"other {n}.png" for n in range(2, 6)]


@pytest.mark.parametrize("edge, kept", [(.01, "big.jpg"), (.02, "big.jpg"), (.1, "small.jpg")])
def test_a_narrow_edge_does_not_outweigh_the_resolution(library, run_cli, edge, kept):
    """The same crop at two sizes: the smaller one was recommended, as it showed 1 % more."""
    library.photo("small.jpg", 1, (1600, 1200))
    library.variant("small.jpg", "big.jpg", cut(edge, edge, 1 - 2 * edge, 1 - 2 * edge), quality=90)
    library.variant("small.jpg", "small.jpg", cut(0, 0, 1, 1, .5), quality=90)
    [decision] = asked(run_cli(library.path, keys=["", "", "", "q"]), "DecisionScreen")
    best, other = decision["group"]["images"]
    assert best["name"] == kept and other["beaten"] == ("part" if kept == "small.jpg" else "resolution")
    share = (1 - 2 * edge) ** 2
    assert other["place"][2] * other["place"][3] == pytest.approx(share if kept == "small.jpg" else 1 / share, abs=.02)
    assert -.01 <= decision["group"]["spot"][0] <= 1 and -.01 <= decision["group"]["spot"][1] <= 1


@pytest.mark.parametrize("whole, part, kept, why", [(15, 92, "part.jpg", "bpp"), (85, 85, "whole.jpg", "part"),
                                                    (92, 15, "whole.jpg", "bpp")], ids=["worse", "alike", "better"])
def test_a_narrow_edge_does_not_outweigh_the_compression(library, run_cli, whole, part, kept, why):
    """The one with the edge has some more pixels for it, which isn't a better resolution."""
    library.photo("whole.jpg", 1, (1600, 1200))
    library.variant("whole.jpg", "part.jpg", cut(.01, .01, .98, .98), quality=part)
    library.variant("whole.jpg", "whole.jpg", cut(0, 0, 1, 1), quality=whole)
    [decision] = asked(run_cli(library.path, keys=["", "", "", "q"]), "DecisionScreen")
    best, other = decision["group"]["images"]
    assert (best["name"], other["beaten"]) == (kept, why)


@pytest.mark.parametrize("third", [(0, 0, .5, .8), (0, 0, .94, 1)], ids=["a crop", "another better one"])
def test_no_picture_is_lost_to_a_better_one_without_an_edge(library, run_cli, third):
    """The better one took the whole picture into its group, and what matched only that one was never asked about."""
    library.photo("whole.jpg", 1, (1600, 1200))
    library.variant("whole.jpg", "better.jpg", cut(.06, 0, .94, 1), quality=92)
    library.variant("whole.jpg", "third.jpg", cut(*third), quality=92)
    library.variant("whole.jpg", "whole.jpg", cut(0, 0, 1, 1), quality=15)
    decisions = asked(run_cli(library.path, keys=["", "s", "s", "s", "q"]), "DecisionScreen")
    assert {n for d in decisions for n in names(d)} == {"whole.jpg", "better.jpg", "third.jpg"}


@pytest.mark.parametrize("how", ["auto", "never", "off"])
def test_crops_are_left_alone_without_questions(cropped, run_cli, config_file, how):
    before = cropped.files()
    if how != "auto":
        config_file({"confirm": "never"} if how == "never" else {"similar_copies": False})
    result = run_cli(cropped.path, "--auto") if how == "auto" else run_cli(cropped.path, keys=["", "q"])
    assert summary(result)["visual"] == 0 and not asked(result, "DecisionScreen")
    assert cropped.files() == before


def test_the_crop_can_be_kept_instead(cropped, run_cli):
    result = run_cli(cropped.path, keys=["", "1", "", "q"])
    assert summary(result)["visual"] == 1
    assert "part.jpg" in cropped.files() and "a.png" not in cropped.files()


def test_a_marked_crop_is_not_shown_again(cropped, run_cli):
    run_cli(cropped.path, keys=["", "i", "", "q"])
    assert not asked(run_cli(cropped.path, keys=["", "q"]), "DecisionScreen")
    assert "part.jpg" in cropped.files()


def test_a_heavily_changed_copy_is_asked_about(library, run_cli):
    """Above the limit, but not by much: the same shape, so there is no part to show."""
    library.photo("a.png", 1, SIZE)
    library.variant("a.png", "a bright.png", lambda img: pictures.brighter(img, 1.11))
    result = run_cli(library.path, keys=["", "", "", "q"])
    [decision] = asked(result, "DecisionScreen")
    assert decision["group"]["why"] == "similar" and decision["group"]["worst"] > 20
    assert decision["group"]["images"][1]["place"] is None


# --- a picture in a normal group and a similar one ---------------------------------
@pytest.fixture
def shared(cropped):
    """Besides the crop, a copy of the crop: a normal group whose kept file is in the similar one."""
    (cropped / "part.jpg").rename(cropped / "part (1).jpg")
    cropped.variant("part (1).jpg", "part.jpg", quality=60)
    return cropped


def rest(library):
    return [f for f in library.files() if not f.startswith("other")]


def test_the_normal_group_comes_first_and_its_new_name_counts(shared, run_cli):
    result = run_cli(shared.path, keys=["", "", "", "q"])   # the clear group goes by itself
    [decision] = asked(result, "DecisionScreen")
    assert [i["name"] for i in decision["group"]["images"]] == ["a.png", "part.jpg"]
    assert summary(result)["visual"] == 2 and summary(result)["failed"] == 0
    assert rest(shared) == ["a.png"]


def test_a_similar_group_opened_first_waits_for_the_normal_one(shared, run_cli):
    result = run_cli(shared.path, keys=["", "t", "2", "1", "", "", "q"], look=True)
    decisions = asked(result, "DecisionScreen")
    assert "Group 1 comes first" in shown(result)
    assert {i["name"] for i in decisions[0]["group"]["images"]} == {"part (1).jpg", "part.jpg"}
    # the other copy was chosen there, so the one in the similar group is gone: nothing left to decide
    assert len(decisions) == 1
    assert rest(shared) == ["a.png", "part.jpg"]


def test_undoing_the_normal_group_opens_the_similar_one_again(shared, run_cli):
    """In a dry run: start, keep a.png, back to the first group, keep the other copy, finish, carry out."""
    result = run_cli(shared.path, keys=["4", "", "", "1", "1", "", "", "", "y", "q"])
    assert not result.typos, result.typos
    overviews = asked(result, "OverviewScreen")
    assert [g["status"] for g in overviews[0]["groups"]] == ["done", "done"]
    assert overviews[1]["groups"][0]["status"] == "done" and overviews[1]["groups"][1]["status"] == "pending"
    assert rest(shared) == ["a.png", "part.jpg"]
    assert summary(result)["failed"] == 0


def test_a_dry_run_with_both_groups_is_carried_out(shared, run_cli):
    result = run_cli(shared.path, keys=["4", "", "", "", "", "y", "q"])
    assert not result.typos, result.typos
    assert summary(result)["visual"] == 2 and summary(result)["failed"] == 0
    assert rest(shared) == ["a.png"]


def test_a_saved_session_keeps_the_similar_group(cropped, run_cli, config_file):
    config_file({"save_sessions": True})
    run_cli(cropped.path, keys=["", "q", "y"])
    result = run_cli(cropped.path, keys=["", "", "", "q"])
    assert "Resuming" in shown(result)
    [decision] = asked(result, "DecisionScreen")
    assert decision["group"]["why"] == "similar" and decision["group"]["images"][1]["place"]
    assert rest(cropped) == ["a.png"]


def test_a_resumed_similar_group_is_left_alone_without_questions(cropped, run_cli):
    run_cli(cropped.path, keys=["", "q", "y"])
    result = run_cli(cropped.path, keys=["3", "3", "", "n", "q"])   # Confirm: always, never
    assert not asked(result, "DecisionScreen")
    assert summary(result)["skipped"] == 1
    assert rest(cropped) == ["a.png", "part.jpg"]


@pytest.fixture
def several(shared):
    """Two more crops of a.png, which are crops of each other too."""
    shared.variant("a.png", "q big.jpg", cut(.05, .05, .8, .8), quality=85)
    shared.variant("a.png", "q small.jpg", cut(.1, .1, .6, .6), quality=85)
    return shared


def names(decision):
    return [i["name"] for i in decision["group"]["images"]]


def test_a_picture_compared_with_the_old_keeper_does_not_join_the_new_one(several, run_cli):
    """A dry run: the first group's other copy is kept, so part.jpg waits; a.png is marked and a
    crop becomes #0; then the first decision changes, and part.jpg is there again."""
    result = run_cli(several.path, keys=["4", "", "t", "1", "1", "", "i0", "t", "1", "1", "", "s", "", "q"])
    decisions = [d for d in asked(result, "DecisionScreen") if d["group"]["why"] == "similar"]
    assert [names(d) for d in decisions] == [
        ["a.png", "q big.jpg", "q small.jpg", "part.jpg"], ["a.png", "q big.jpg", "q small.jpg"],
        ["q big.jpg", "q small.jpg"], ["q big.jpg", "q small.jpg"]]


def test_a_waiting_picture_is_saved_with_the_session(several, run_cli):
    run_cli(several.path, keys=["4", "", "t", "1", "1", "", "q", "y"])
    result = run_cli(several.path, keys=["", "t", "1", "1", "", "s", "", "q"])
    assert "Resuming" in shown(result)
    decisions = [d for d in asked(result, "DecisionScreen") if d["group"]["why"] == "similar"]
    assert "part.jpg" not in names(decisions[0])
    assert "part.jpg" in names(decisions[-1])


def test_a_similar_group_renaming_its_picture_tells_the_skipped_normal_one(cropped, run_cli, config_file):
    config_file({"confirm": "always"})
    (cropped / "a.png").rename(cropped / "part.png")
    (cropped / "part.jpg").rename(cropped / "part (1).jpg")
    cropped.variant("part (1).jpg", "small.jpg", pictures.downscaled, quality=60)
    # skip the normal group, keep the crop in the similar one, then come back to the normal one
    result = run_cli(cropped.path, keys=["", "s", "1", "1", "", "", "q"])
    assert not result.typos, result.typos
    assert rest(cropped) == ["part.jpg"]


# --- --groups --------------------------------------------------------------------
def test_crops_are_looked_for_only_within_a_group(cropped, run_cli, tmp_path):
    def groups(*names):
        path = tmp_path / "groups.json"
        path.write_text(json.dumps({"v": 1, "from": "picktag", "groups": [[str(cropped / n) for n in g] for g in names]}))
        return path
    apart = run_cli("--groups", groups(["a.png", "other 2.png"], ["part.jpg", "other 3.png"]), keys=["", "q"])
    assert not asked(apart, "DecisionScreen")
    together = run_cli("--groups", groups(["a.png", "part.jpg", "other 2.png"]), keys=["", "", "", "q"])
    assert summary(together)["visual"] == 1


def test_without_numpy_crops_are_not_looked_for(cropped, monkeypatch):
    monkeypatch.setattr(crops, "np", None)
    assert not crops.available()
    assert match(cropped, "a.png", "part.jpg") is None
