"""Configuration loading: defaults + user overrides + warnings."""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path
from typing import Any

from . import i18n
from .i18n import mark, tr

__version__ = "1.4.1"
NAME = "keepbest"
OLD_NAME = "img_dedupe"           # the old name; its folders are moved over (migrate.py)
PROJECT_URL = "https://github.com/sobakah/keepbest"

DEFAULT_CONFIG: dict[str, Any] = {
    "delete_mode": "trash",       # 'trash', 'permanent', 'dry_run'
    "viewer": "auto",             # 'auto' (the system's viewer), 'identity', 'imagecompare'
    "confirm": "uncertain",       # 'uncertain' (ask for borderline groups), 'always', 'never'
    "strictness": "normal",       # 'strict', 'normal', 'loose' (see STRICTNESS_PRESETS)
    "max_pixel_diff": None,       # number overrides the strictness preset
    "uncertain_ratio": 0.8,       # groups above this fraction of the limit count as borderline
    "compare_size": 512,          # max resolution of the pixel comparison
    "max_aspect_diff": 0.02,      # images whose aspect ratios differ more are never duplicates
    "hash_size": 8,               # dhash grid; hash has 2*size*size bits (128 by default)
    "hash_max_distance": 28,      # candidate filter only (out of 128 bits); lenient on purpose
    "color": "auto",              # 'auto', 'always', 'never'
    "language": i18n.SYSTEM,      # 'system' or a language there are translations for ('en', 'de')
    "include_videos": True,       # also find identical and remuxed copies of videos
    "similar_copies": True,       # also find cropped copies (always asked about; needs numpy)
    "prefer_jxl": False,          # keep a JPEG XL copy instead of a lossless original (PNG, TIFF, ...)
    "rename_numbered": True,      # strip "(1)" from a kept copy when the group shows it is a copy number
    "save_sessions": True,        # save review progress so it can be resumed (not with --auto)
    "log_file": None,             # null = project folder or state dir (docs/CONFIGURATION.md), false = off, or a path
    "journal_file": None,         # null = journal.jsonl in the state dir, false = off, or a path
    "check_for_updates": True,    # look for a newer keepbest at every start (git asks GitHub)
    "format_ranks": {
        "JXL": 6, "WEBP": 5, "AVIF": 4, "PNG": 3, "TIFF": 3,
        "JPEG": 2, "GIF": 1, "BMP": 0
    },
}

# Other names for formats in "format_ranks": files are ranked by the format Pillow
# reports, which is JPEG for .jpg files. MPO (camera JPEGs with a second picture)
# ranks like JPEG unless it has a rank of its own.
FORMAT_ALIASES = {"JPG": "JPEG", "TIF": "TIFF"}
KNOWN_FORMATS = set(DEFAULT_CONFIG["format_ranks"]) | {"MPO"}

VALID_CHOICES = {
    "delete_mode": ("trash", "permanent", "dry_run"),
    "viewer": ("auto", "identity", "imagecompare"),
    "confirm": ("uncertain", "always", "never"),
    "strictness": ("strict", "normal", "loose"),
    "color": ("auto", "always", "never"),
    "language": (i18n.SYSTEM, *i18n.languages()),
}
# "browser_page" chose between the page and terminal screens, which keepbest no longer has.
DEPRECATED_KEYS = {"threshold", "hash_algo", "browser_page"}
# Choices that were removed: the value falls back to the default with this reason.
REMOVED_CHOICES = {("viewer", "kitty"): mark("keepbest shows pictures on its page"),
                   ("viewer", "timg"): "keepbest shows pictures on its page"}

# Numeric settings: (type, minimum, maximum). Invalid values fall back to the default,
# instead of silently breaking the comparison later on.
NUMERIC_RANGES = {
    "max_pixel_diff": (int, 0, 255),
    "uncertain_ratio": (float, 0.0, 1.0),
    "compare_size": (int, 64, 4096),
    "max_aspect_diff": (float, 0.0, 1.0),
    "hash_size": (int, 4, 32),
    "hash_max_distance": (int, 0, 2048),
}


def _number_ok(key: str, value) -> bool:
    kind, low, high = NUMERIC_RANGES[key]
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    if kind is int and not float(value).is_integer():
        return False
    return low <= value <= high


def project_dir() -> Path | None:
    """The project folder when running from a source checkout (git clone,
    ``run.py``, ``python -m keepbest`` or ``pip install -e .``), else None.

    A regular install lives in site-packages, which is no place for a user's
    config or log file.
    """
    root = Path(__file__).resolve().parent.parent
    return root if (root / "pyproject.toml").is_file() else None


def expand(path: str | Path) -> Path:
    """*path* with "~" as the home folder. A "~name" no user has is a name like any other."""
    try:
        return Path(path).expanduser()
    except RuntimeError:
        return Path(path)


def config_home() -> Path:
    xdg = os.environ.get("XDG_CONFIG_HOME")
    return Path(xdg) if xdg else Path.home() / ".config"


def config_search_paths() -> list[Path]:
    # The old folder comes last: only used if moving it to the new name failed.
    paths = [config_home() / NAME / "config.json", config_home() / OLD_NAME / "config.json"]
    project = project_dir()
    if project is not None:
        paths.insert(0, project / "config.json")
    return paths


def _merge(user_config: dict, path: Path, warnings: list[str]) -> dict:
    config = copy.deepcopy(DEFAULT_CONFIG)
    for key, value in user_config.items():
        if key in DEPRECATED_KEYS:
            warnings.append(tr("'{key}' in {file} is no longer used and is ignored.", key=key, file=path.name))
        elif key not in DEFAULT_CONFIG:
            warnings.append(tr("Unknown key '{key}' in {file} ignored.", key=key, file=path.name))
        elif isinstance(value, str) and (key, value) in REMOVED_CHOICES:
            warnings.append(tr("'{key}': {value} is no longer available ({reason}), using {default}.", key=key,
                               value=repr(value), reason=tr(REMOVED_CHOICES[key, value]), default=repr(DEFAULT_CONFIG[key])))
        elif key in VALID_CHOICES and value not in VALID_CHOICES[key]:
            warnings.append(tr("Invalid value {value} for '{key}', using {default}. Choices: {choices}.", key=key,
                               value=repr(value), default=repr(DEFAULT_CONFIG[key]), choices=", ".join(VALID_CHOICES[key])))
        elif key in NUMERIC_RANGES and not (key == "max_pixel_diff" and value is None) and not _number_ok(key, value):
            kind, low, high = NUMERIC_RANGES[key]
            values = {"key": key, "low": low, "high": high, "default": repr(DEFAULT_CONFIG[key])}
            warnings.append(tr("'{key}' must be a whole number from {low} to {high}, using {default}.", **values)
                            if kind is int else
                            tr("'{key}' must be a number from {low} to {high}, using {default}.", **values))
        elif key in ("rename_numbered", "save_sessions", "include_videos", "similar_copies", "prefer_jxl", "check_for_updates") \
                and not isinstance(value, bool):
            warnings.append(tr("'{key}' must be true or false, using {default}.", key=key, default=repr(DEFAULT_CONFIG[key])))
        elif key in ("log_file", "journal_file") and not (value is None or value is False or isinstance(value, str)):
            warnings.append(tr("'{key}' must be null, false or a path, using the default location.", key=key))
        elif isinstance(DEFAULT_CONFIG[key], dict):
            if isinstance(value, dict):
                config[key].update(_format_ranks(value, path, warnings))  # partial: the other defaults stay
            else:
                warnings.append(tr("'{key}' must be an object, using defaults.", key=key))
        else:
            config[key] = value
    return config


def _format_ranks(ranks: dict, path: Path, warnings: list[str]) -> dict:
    """User format ranks with upper-case names ("jpg" -> "JPEG"); unknown formats are reported."""
    result = {}
    for name, rank in ranks.items():
        fmt = str(name).strip().upper()
        fmt = FORMAT_ALIASES.get(fmt, fmt)
        if fmt in KNOWN_FORMATS:
            result[fmt] = rank
        else:
            warnings.append(tr("Unknown format '{name}' in 'format_ranks' of {file} ignored. Known: {formats}.",
                               name=name, file=path.name, formats=", ".join(sorted(KNOWN_FORMATS))))
    return result


def _rank_ok(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def load_config(explicit_path: Path | None = None) -> tuple[dict, list[str]]:
    """Return ``(config, warnings)``. Defaults are always present."""
    warnings: list[str] = []
    paths = [explicit_path] if explicit_path else config_search_paths()

    for path in paths:
        if path is None or not path.is_file():
            continue
        try:
            with open(path, "r", encoding="utf-8") as handle:
                loaded = json.load(handle)
        except (OSError, ValueError) as exc:  # no JSON, or not UTF-8
            warnings.append(tr("Configuration file '{path}' is invalid, using defaults: {error}", path=path, error=exc))
            continue
        if not isinstance(loaded, dict):
            warnings.append(tr("Configuration file '{path}' is not a JSON object, using defaults.", path=path))
            continue
        config = _merge(loaded, path, warnings)
        bits = 2 * int(config["hash_size"]) ** 2
        if config["hash_max_distance"] > bits:
            warnings.append(tr("'hash_max_distance' can't exceed {bits} (2 x hash_size^2), using {value}.",
                               bits=bits, value=min(28, bits)))
            config["hash_max_distance"] = min(28, bits)
        for key in ("hash_size", "hash_max_distance", "compare_size"):
            config[key] = int(config[key])
        if config["max_pixel_diff"] is not None:
            config["max_pixel_diff"] = int(config["max_pixel_diff"])
        if not all(_rank_ok(v) for v in config["format_ranks"].values()):
            warnings.append(tr("'format_ranks' values must be numbers, using the defaults."))
            config["format_ranks"] = copy.deepcopy(DEFAULT_CONFIG["format_ranks"])
        config["_source"] = str(path)
        return config, warnings

    config = copy.deepcopy(DEFAULT_CONFIG)
    config["_source"] = "built-in defaults"
    return config, warnings
