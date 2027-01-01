"""Finds pictures that show a part of another one (a crop, at any size).

The fingerprint of stage 3 describes a whole picture, so a crop has another one.
Here every picture is cut into windows of the usual shapes and sizes, and each
window is compared with every whole picture (search). The best windows are moved
and scaled until they fit (refine), and only then the pixels decide (match), as
in image_utils. Needs numpy: in plain Python the search takes 30 to 50 times as long.
"""

from __future__ import annotations

import math
from pathlib import Path

from PIL import Image, ImageChops, ImageStat

from .image_utils import (SEARCH_SIDE as SIDE, Thumbnail, _high_bit, _normalize, _square_side, aspect_ratio_close,
                          better_part, comparison_thumbnail, deciding_criterion, difference_spot, score_image,
                          search_thumbnail)

try:
    import numpy as np
except ImportError:   # the search is left out, the page says so
    np = None

CELLS = 8             # a window is described by the brightness steps between CELLS + 1 parts each way
STEP = .15            # how far apart windows of a size are, as a share of their size
SCALE = .87           # each size of window to the next larger one
SHAPES = .2           # how far apart (log of width / height) the windows' shapes are ...
SHAPE = .14           # ... and how far from its window's a picture's may be
WIDEST = .7           # the most a window's shape differs from the picture's: half the height, all the width
SMALLEST = .3         # the smallest window's share of the picture
MAYBE = .65           # likeness (1: the same) from which a window is looked at more closely ...
HOPEFUL = .75         # ... which it must reach after the first moves ...
ALIKE = .92           # ... and once it fits: other pictures stay below 0.9
CANDIDATES = 8        # windows looked at more closely, for each picture
TEXTURE = 6.0         # a picture with less in it than this (sky, a plain colour) fits nearly anywhere
MARGIN = 12           # similar pictures are always asked about: what their score may exceed the limit by
SAME_PART = .9        # a part with this share of the other picture shows the same: better_part decides
CHUNK = 128           # pictures looked at together ...
COLUMNS = 2048        # ... and how many others they are compared with at once: this bounds the memory


def available() -> bool:
    return np is not None


def _stack(smalls: list[bytes]):
    return np.frombuffer(b"".join(smalls), np.uint8).reshape(-1, SIDE, SIDE)


def _textured(pics):
    """Which pictures hold more than one colour or an even gradient."""
    line = np.linspace(-1, 1, SIDE, dtype=np.float32)
    norm = float((line ** 2).sum()) * SIDE
    result = np.empty(len(pics), bool)
    for s in range(0, len(pics), CHUNK * 8):
        p = pics[s:s + CHUNK * 8].astype(np.float32)
        p -= p.mean((1, 2), keepdims=True)
        p -= ((p * line).sum((1, 2)) / norm)[:, None, None] * line
        p -= ((p * line[:, None]).sum((1, 2)) / norm)[:, None, None] * line[:, None]
        result[s:s + len(p)] = p.std((1, 2)) >= TEXTURE
    return result


def _shares() -> list[tuple[float, float]]:
    """The windows' width and height as shares of the picture, in even steps of shape and size."""
    result = []
    steps = int(WIDEST / SHAPES + .5)
    for shape in (i * SHAPES for i in range(-steps, steps + 1)):
        size = math.exp(-abs(shape) / 2)
        while size ** 2 >= SMALLEST:
            result.append((min(1, size * math.exp(shape / 2)), min(1, size * math.exp(-shape / 2))))
            size *= SCALE
    return result


def _windows() -> list:
    """For each of _shares, its windows as (left, top, width, height)."""
    result = []
    for w, h in _shares():
        nx, ny = (1 if s > .999 else max(2, round((1 - s) / (s * STEP)) + 1) for s in (w, h))
        result.append(np.array([((1 - w) * i / max(nx - 1, 1), (1 - h) * j / max(ny - 1, 1), w, h)
                                for i in range(nx) for j in range(ny)], np.float32))
    return result


def _weights(start, length):
    """How much each pixel of a line counts for each of a window's CELLS + 1 parts."""
    edges = (start[:, None] + length[:, None] * np.arange(CELLS + 2) / (CELLS + 1)) * SIDE
    pixel = np.arange(SIDE)
    w = np.clip(np.minimum(edges[:, 1:, None], pixel + 1) - np.maximum(edges[:, :-1, None], pixel), 0, None)
    return (w / np.maximum(w.sum(2, keepdims=True), 1e-6)).astype(np.float32)


def _describe(parts):
    """The brightness steps between the parts of windows, of length 1: their product is
    how alike two windows are, whatever the brightness and contrast."""
    across = parts[..., :-1, 1:] - parts[..., :-1, :-1]
    down = parts[..., 1:, :-1] - parts[..., :-1, :-1]
    v = np.concatenate([across.reshape(*across.shape[:-2], -1), down.reshape(*down.shape[:-2], -1)], -1)
    v = np.sign(v) * np.sqrt(np.abs(v))
    return v / (np.linalg.norm(v, axis=-1, keepdims=True) + 1e-3)


def _describe_windows(pics, boxes):
    """The same windows in every picture: (pictures, windows, steps)."""
    n, k = len(pics), len(boxes)
    wy, wx = _weights(boxes[:, 1], boxes[:, 3]), _weights(boxes[:, 0], boxes[:, 2])
    rows = pics.astype(np.float32).transpose(1, 0, 2).reshape(SIDE, -1)
    parts = (wy.reshape(-1, SIDE) @ rows).reshape(k, (CELLS + 1) * n, SIDE)
    parts = np.matmul(parts, wx.transpose(0, 2, 1)).reshape(k, CELLS + 1, n, CELLS + 1)
    return _describe(parts.transpose(2, 0, 1, 3))


def _describe_whole(pics):
    full = np.array([[0, 0, 1, 1]], np.float32)
    return np.concatenate([_describe_windows(pics[s:s + CHUNK], full)[:, 0] for s in range(0, len(pics), CHUNK)])


def search_steps(count: int) -> int:
    """How often search calls *advance*."""
    return len(_shares()) * -(-count // CHUNK)


def search(smalls: list[bytes], shapes: list[float], wanted=None, advance=lambda: None) -> list[tuple]:
    """Windows that may show the whole of another picture, as (the picture with the
    window, the other one, likeness, window). *shapes*: width / height of each picture;
    *wanted*(a, b): whether a pair counts at all."""
    pics, log_shape = _stack(smalls), np.log(np.array(shapes))
    textured, whole = _textured(pics), _describe_whole(pics)
    order = np.argsort(log_shape, kind="stable")      # by shape: a window fits only a stretch of them
    sorted_shape, sorted_whole = log_shape[order], whole[order]
    best = {}
    for boxes in _windows():
        shape = log_shape + np.log(boxes[0, 2] / boxes[0, 3])      # of these windows in each picture
        for s in range(0, len(pics), CHUNK):
            advance()
            rows = order[s:s + CHUNK]
            low = np.searchsorted(sorted_shape, shape[rows].min() - SHAPE)
            high = np.searchsorted(sorted_shape, shape[rows].max() + SHAPE)
            if high <= low:
                continue
            steps = _describe_windows(pics[rows], boxes)
            steps = steps.reshape(-1, steps.shape[-1])
            for start in range(low, high, COLUMNS):
                others = slice(start, min(start + COLUMNS, high))
                likeness = steps @ sorted_whole[others].T
                at = np.flatnonzero(likeness > MAYBE)
                window, column = np.divmod(at, likeness.shape[1])
                row, box = np.divmod(window, len(boxes))
                a, b = rows[row], order[others][column]
                fits = (a != b) & textured[b] & (np.abs(shape[a] - log_shape[b]) < SHAPE)
                for i, j, value, k in zip(a[fits].tolist(), b[fits].tolist(), likeness.ravel()[at][fits].tolist(),
                                          box[fits].tolist()):
                    if ((i, j) not in best or best[i, j][0] < value) and (wanted is None or wanted(i, j)):
                        best[i, j] = (value, tuple(boxes[k].tolist()))
    of = {}
    for (i, j), (value, box) in best.items():
        of.setdefault(j, []).append((i, j, value, box))
    return [c for j in sorted(of) for c in sorted(of[j], key=lambda c: (-c[2], c[0]))[:CANDIDATES]]


_MOVES = [(x, y, z) for x in (-1, 0, 1) for y in (-1, 0, 1) for z in (-1, 0, 1)]


def refine(smalls: list[bytes], shapes: list[float], found: list[tuple], advance=lambda amount: None) -> list[tuple]:
    """search's windows moved and scaled until they fit best, in the other picture's
    shape; those that reach ALIKE. *advance* is told how many it goes on with."""
    result = []
    moves = np.array(_MOVES, np.float32)
    for s in range(0, len(found), CHUNK):
        part = found[s:s + CHUNK]
        advance(len(part))
        pics = _stack([smalls[f[0]] for f in part]).astype(np.float32)
        whole = _describe_whole(_stack([smalls[f[1]] for f in part]))
        box = np.array([f[3] for f in part], np.float64)
        # a window's width / height, both as shares of the picture it is in
        ratio = np.array([shapes[f[1]] / shapes[f[0]] for f in part])
        x, y = box[:, 0] + box[:, 2] / 2, box[:, 1] + box[:, 3] / 2
        height = np.sqrt(box[:, 2] * box[:, 3] / ratio)
        step, rows, likeness = .08, np.arange(len(part)), None
        for round_ in range(5):
            if round_ == 1:      # most windows that only looked alike are far off by now
                good = np.flatnonzero(likeness.max(1) >= HOPEFUL)
                if not len(good):
                    break
                part = [part[i] for i in good]
                pics, whole, ratio, rows = pics[good], whole[good], ratio[good], np.arange(len(good))
                x, y, height = x[good], y[good], height[good]
            for _ in range(2):
                h = np.minimum(height[:, None] * (1 + moves[:, 2] * step), np.minimum(1, 1 / ratio)[:, None])
                w = h * ratio[:, None]
                left = np.clip(x[:, None] + moves[:, 0] * step * height[:, None] - w / 2, 0, 1 - w)
                top = np.clip(y[:, None] + moves[:, 1] * step * height[:, None] - h / 2, 0, 1 - h)
                tries = np.stack([left, top, w, h], -1)
                flat = tries.reshape(-1, 4)
                size = (len(part), len(moves), CELLS + 1, SIDE)
                wy = _weights(flat[:, 1], flat[:, 3]).reshape(size)
                wx = _weights(flat[:, 0], flat[:, 2]).reshape(size)
                parts = np.matmul(np.matmul(wy, pics[:, None]), wx.transpose(0, 1, 3, 2))
                likeness = np.einsum("mkd,md->mk", _describe(parts), whole)
                chosen = likeness.argmax(1)
                box = tries[rows, chosen]
                x, y, height = box[:, 0] + box[:, 2] / 2, box[:, 1] + box[:, 3] / 2, box[:, 3]
            step /= 2
        else:
            good = np.flatnonzero(likeness.max(1) >= ALIKE)
        for f, value, b in [(part[i], float(likeness[i].max()), box[i].tolist()) for i in good]:
            result.append((f[0], f[1], value, tuple(b)))
    return result


# --- the pixels ----------------------------------------------------------------
def _cut(picture: Image.Image, box, side: int) -> Image.Image:
    """The window *box* of a picture as a side x side square."""
    w, h = picture.size
    left, top = max(0.0, box[0] * w), max(0.0, box[1] * h)
    return picture.resize((side, side), Image.LANCZOS, reducing_gap=3.0,
                          box=(left, top, min(w, left + box[2] * w), min(h, top + box[3] * h)))


def _settle(outer: Image.Image, inner: Image.Image, box):
    """Move and scale *box* in *outer* to where it shows *inner*, to a part of a pixel."""
    outer, inner = outer.convert("L"), inner.convert("L")
    ratio = box[2] / box[3]

    def difference(x, y, h, side, big, goal):
        w = h * ratio
        if h > 1 or w > 1:
            return 256.0, None
        tried = (min(max(x - w / 2, 0), 1 - w), min(max(y - h / 2, 0), 1 - h), w, h)
        return ImageStat.Stat(ImageChops.difference(_cut(big, tried, side), goal)).mean[0], tried

    x, y, h = box[0] + box[2] / 2, box[1] + box[3] / 2, min(box[3], 1, 1 / ratio)
    best = None
    for side in (64, 128, 256):
        if side > 64 and side > 2 * min(inner.size):
            break
        # the outer picture so small that its window is about *side* pixels wide
        scale = min(1, 1.5 * side / min(box[2] * outer.width, box[3] * outer.height))
        big = outer.resize((max(1, round(outer.width * scale)), max(1, round(outer.height * scale))), Image.LANCZOS,
                           reducing_gap=3.0) if scale < 1 else outer
        goal = inner.resize((side, side), Image.LANCZOS, reducing_gap=3.0)
        best = difference(x, y, h, side, big, goal)
        for step in (1.0, 0.5, 0.25):
            for _ in range(8):
                by = step * h / side
                tries = [(x + dx * by * ratio, y + dy * by, h + dh * by)
                         for dx, dy, dh in ((1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 2), (0, 0, -2))]
                value, found = min((difference(*t, side, big, goal)[0], t) for t in tries)
                if value >= best[0]:
                    break
                x, y, h = found
                best = difference(x, y, h, side, big, goal)
    return best[1]


def _whole(path: Path, side: int):
    """A picture, its longest side at most *side*; None for those only compared as a
    whole: transparent ones and greyscale with more than 8 bits."""
    with Image.open(path) as img:
        if _high_bit(img):
            return None
        norm, alpha = _normalize(img, side)
    return None if alpha is not None else norm


def compare_window(outer: Path, inner: Path, box, size: int) -> tuple[int, tuple, tuple] | None:
    """The pixels of the window *box* of *outer* against the whole of *inner*:
    (score, spot in the window, the window as it fits best)."""
    big = _whole(outer, min(4096, int(size * 2 / min(box[2], box[3]))))
    part = _whole(inner, size * 2)
    if big is None or part is None:
        return None
    box = _settle(big, part, box)
    if box is None:
        return None
    side = min(_square_side(part.width, part.height, size),
               _square_side(int(box[2] * big.width), int(box[3] * big.height), size))
    one = Thumbnail(side, _cut(big, box, side).tobytes())
    other = Thumbnail(side, part.resize((side, side), Image.LANCZOS, reducing_gap=3.0).tobytes())
    score, spot = difference_spot(one, other)
    return score, spot, box


def _as_whole(a: Path, b: Path, size: int) -> tuple[int, tuple, None]:
    return (*difference_spot(comparison_thumbnail(a, size), comparison_thumbnail(b, size)), None)


def compare(task: tuple, size: int, limit: int, max_aspect_diff: float) -> tuple | None:
    """For a worker process. *task*: the two pictures' image dicts and the window of the
    first one that may be the second. Returns (score, spot, place) for the first one as the
    group's #0, or None when they differ. *spot* is in #0's frame, *place* the second one's
    (left, top, width, height) there; None: the same part, only the pixels differ."""
    outer, inner, box = task
    try:
        if aspect_ratio_close(outer, inner, max_aspect_diff) and min(box[2:]) > .9:
            result = _as_whole(outer["path"], inner["path"], size)
            if result[0] <= limit:
                return result
        found = compare_window(outer["path"], inner["path"], box, size)
    except Exception:   # unreadable by now: not compared, so never removed
        return None
    if found is None or found[0] > limit:
        return None
    score, (left, top, part), (x, y, w, h) = found
    return score, tuple(round(v, 5) for v in (x + left * w, y + top * h, part * max(w, h))), \
        tuple(round(v, 5) for v in (x, y, w, h))


def part_is_better(keeper: dict, other: dict, place: tuple | None) -> bool:
    """Whether *other*, at *place* in *keeper*'s frame, is the one to keep."""
    if place is None:
        return score_image(other) > score_image(keeper)
    share = place[2] * place[3]
    return share >= SAME_PART and better_part(keeper, other, share)[0]


def beaten(keeper: dict, other: dict, place: tuple | None) -> str | None:
    """In what *other* ranks below the kept picture, if it does (deciding_criterion)."""
    if place is None:
        return deciding_criterion(keeper, other)
    share = place[2] * place[3]
    if min(share, 1 / share) < SAME_PART:
        return "part" if share < 1 else None
    try:
        part_wins, criterion = (better_part(keeper, other, share) if share < 1 else better_part(other, keeper, 1 / share))
    except (KeyError, TypeError):   # a session from an older version
        return None
    return criterion if part_wins == (share >= 1) else None


def turned(result: tuple) -> tuple:
    """compare's result seen from the other picture: the one that was #0 is beside it now."""
    score, spot, place = result
    if place is None:
        return result
    (left, top, part), (x, y, w, h) = spot, place
    return score, tuple(round(v, 5) for v in ((left - x) / w, (top - y) / h, part / max(w, h))), \
        tuple(round(v, 5) for v in (-x / w, -y / h, 1 / w, 1 / h))


def match(keeper: dict, other: dict, size: int, limit: int, max_aspect_diff: float) -> tuple | None:
    """compare for two pictures alone, whichever shows more: (score, spot, place) of
    *other* beside *keeper*. Used when another picture of a group is to be kept."""
    try:
        whole = [_whole(m["path"], 256) for m in (keeper, other)]
        if aspect_ratio_close(keeper, other, max_aspect_diff):
            result = _as_whole(keeper["path"], other["path"], size)
            if result[0] <= limit:
                return result
    except Exception:
        return None
    if None in whole or not available():
        return None
    smalls, shapes = [search_thumbnail(w) for w in whole], [m["width"] / m["height"] for m in (keeper, other)]
    pair, best = (keeper, other), None
    for a, b, _, box in refine(smalls, shapes, search(smalls, shapes)):
        result = compare((pair[a], pair[b], box), size, limit, max_aspect_diff)
        if result is None or best is not None and best[0] <= result[0]:
            continue
        best = turned(result) if a == 1 else result   # the keeper can be the part
    return best
