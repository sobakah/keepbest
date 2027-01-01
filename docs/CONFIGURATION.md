# Configuration and files

## The config file

keepbest reads `~/.config/keepbest/config.json`. Copy [config.example.json](../config.example.json) there and keep the keys you want to change. Missing keys use the defaults, and wrong values are reported at the start. `--config FILE` uses another file.

The start screen's choices apply to the current run only. They aren't written to the file.

**Notification** is the exception: your browser remembers it, together with its permission. If several keepbests run at once, only the first has the address the browser knows, and the others ask anew.

| Key | Default | Meaning |
|---|---|---|
| `delete_mode` | `trash` | `trash`, `dry_run` or `permanent`. `--auto` deletes permanently only with `--permanent` |
| `confirm` | `uncertain` | Ask about `uncertain` (borderline) groups, `always` or `never` |
| `strictness` | `normal` | `strict`, `normal` or `loose` |
| `viewer` | `auto` | `auto` (the system's), `imagecompare` or `identity` |
| `include_videos` | `true` | Also compare videos |
| `similar_copies` | `true` | Also look for [cropped copies](COMPARING.md#cropped-copies) |
| `prefer_jxl` | `false` | Keep a JPEG XL copy instead of a lossless original of the same size |
| `format_ranks` | see the example | Preferred formats when choosing the copy to keep; the highest number wins |
| `rename_numbered` | `true` | Remove "(1)" from kept copies |
| `save_sessions` | `true` | Save progress |
| `check_for_updates` | `true` | Look for a new version at every start |
| `log_file` | `null` | `null` (default place), `false` (no log) or a path |
| `journal_file` | `null` | The same for the [journal](INTERFACES.md#the-file-journal) |
| `color` | `auto` | Colours in the terminal: `auto`, `always` or `never` |
| `language` | `system` | `system`, `en` (English) or `de` (German): see [below](#the-language) |

The remaining keys adjust the visual comparison. They are in [How keepbest compares](COMPARING.md#adjusting-the-comparison).

## The language

With `system`, the page and the terminal follow the system's language. Where the system doesn't name one, as on Windows, the page follows the browser. In [server mode](SERVER.md) the browser comes first. Any other language becomes English.

`--help`, the log and what other programs read are always in English.

## Permanent deletion

With `delete_mode` `permanent`, keepbest asks once before a run starts, because identical copies and clear matches are then deleted without further questions. Each decision you make yourself is asked about again, and Enter means no.

## Viewers

`v` opens all pictures of a group in the chosen app. If it isn't installed, keepbest says so and uses the system's viewer.

```bash
flatpak install flathub io.github.gimletlove.imagecompare       # imagecompare
flatpak install flathub org.gnome.gitlab.YaLTeR.Identity        # identity
```

## Where files are kept

All of these are in the state folder, `~/.local/state/keepbest/`:

| File | What it is |
|---|---|
| `keepbest.log` | Every removed and renamed file, and every attempt that failed |
| `journal.jsonl` | The same for [other programs](INTERFACES.md#the-file-journal) |
| `sessions/` | Saved progress and dry runs |
| `update.log` | pipx's output from the last update |
| `service/` | The output of runs started over D-Bus |

- "Not duplicates" marks are in the scanned folder, in `.keepbest_ignore.json`.
- `XDG_CONFIG_HOME` and `XDG_STATE_HOME` are respected. On Windows, the state folder is `%LOCALAPPDATA%\keepbest`.
- In a checkout, the config file, the log and `sessions/` are in the project folder.

## The log

One line per change: what happened, the file, the file kept instead, and why. Dry runs aren't logged.

```
2026-09-23 20:39:37 | TRASHED  | /pics/photo.jpg | kept /pics/photo (1).jpg | visual match (worst diff 5/20), automatic
2026-09-23 20:39:37 | RENAMED  | /pics/photo (1).jpg | new name /pics/photo.jpg
```

To bring a file back, look up its path here and restore it from the trash.
