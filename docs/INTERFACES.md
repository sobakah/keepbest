# Interfaces for other programs

Four ways for a program to work with keepbest:

| Way | For |
|---|---|
| [The command line](#the-command-line) | opening the page on a folder, or removing copies without questions |
| [A groups file](#a-groups-file) | comparing only files your program found together |
| [D-Bus](#d-bus) | opening the page, also from inside a Flatpak |
| [The file journal](#the-file-journal) | following which files were removed or renamed |

## The command line

```bash
keepbest FOLDER -r --no-browser
```

- keepbest prints the line `keepbest is running at URL`. Open that address in the browser. It holds a secret that opens everything the page can do, so don't store it or pass it on.
- The process ends when the page is closed, so wait for it.
- `--auto` works without a page and never asks anything.
- `--exclude DIR` leaves out a subfolder with everything in it, `--exclude .` only the main folder's own files. It can be given more than once.

### Exit codes

| Code | Meaning |
|---|---|
| 0 | Done, or *Quit* on a screen that offers it |
| 1 | Some files could not be removed, or the run ended early because of an error, such as a closed output |
| 2 | An unusable folder, config or option, or with `--auto` or `--groups` a folder another keepbest works on |
| 130 | Stopped with Ctrl+C, with *Quit* while keepbest works, or by closing the page |

Without `--auto`, keepbest asks for another folder when one can't be used.

## A groups file

`keepbest --groups FILE` compares only files within the same group. picktag's *Find Duplicates* uses it.

```json
{"v": 1, "from": "picktag", "groups": [["/abs/a.jpg", "/abs/b.png"], ["/abs/c.jpg", "/abs/d.jpg"]]}
```

- Paths are absolute. A byte that isn't UTF-8 is written as `\udcXX`, as Python's `os.fsdecode` gives it.
- `from` is the name the page shows.
- Links, hidden files, files in a recycle bin (`#recycle`), other kinds of files and files in system folders are left out, and then groups with fewer than two files.
- Every pair in a group is compared by its pixels, without the fingerprint that [normally](COMPARING.md#stage-3-visually-identical-pictures) chooses the pairs. Copies it would miss are found too.
- Stages 1 and 2 also compare only files within a group.
- Copies in different folders are asked about, even identical ones, as they may be there on purpose. Stage 1 asks about those no later stage compares, such as animations. Copies in the same folder are handled as usual. With `--auto`, or **Confirm** set to *never*, nothing is asked and both are removed.

What's different on the page:

- There is no folder to change, and progress isn't saved.
- **Choose folders** leaves out folders, and keepbest remembers that for the next groups. `--exclude` does the same for one run.
- "Not duplicates" marks are kept in the state folder, not in a picture folder.

## D-Bus

```bash
keepbest --install-dbus-service      # or --install, with the app menu entry
```

The session bus then starts keepbest when a program calls it. Run the command again when keepbest is installed somewhere else. `--remove-dbus-service` undoes it. A Flatpak needs `--talk-name=io.github.sobakah.keepbest`.

Bus name `io.github.sobakah.keepbest`, object `/io/github/sobakah/keepbest`, interface `io.github.sobakah.keepbest1`. Paths are byte strings (`ay`), because file names needn't be UTF-8.

| Call | What it does |
|---|---|
| `GetInfo() → a{sv}` | `Version`, `InterfaceVersion` (1), `GroupsFormat` (1), `GroupsAsk` (whether copies in different folders are asked about: false with **Confirm** set to *never*), `JournalFile` (empty when it's off), `DeleteMode` |
| `OpenPage(ay folder) → (s run, b opened)` | Opens the page on a folder in the default browser (empty: the page asks for one). A page already open there is shown again. `opened` is false when no browser could be started |
| `RemoveCopies(a(ayaay) scans, a{sv} options) → (s run, b opened)` | One page after the other: each scan is a folder with its subfolders, and the folders to leave out, relative to it (`.`: its own files). Closing a page at a question ends the rest. Option `DryRun` (`b`) |
| `CompareGroups(aaay groups, a{sv} options) → (s run, b opened)` | As [a groups file](#a-groups-file). Options `DryRun` (`b`) and `From` (`s`) |
| `ShowPage(s run) → b` | Opens a run's page again |
| `Runs() → a(ssay)` | What is running: run, kind (`page`, `copies` or `groups`), folder |
| `Stop(s run)` | As Ctrl+C: progress is saved |
| signal `Finished(s run, i exit_code, s log)` | A run ended, with the file that holds its output. For `RemoveCopies`, the code is the last error's |

```bash
gdbus call --session -d io.github.sobakah.keepbest -o /io/github/sobakah/keepbest \
  -m io.github.sobakah.keepbest1.OpenPage "b'$HOME/Pictures/Holiday'"
```

- Every call only opens the page. Nothing is removed until you start the run there.
- No call runs a command or chooses permanent deletion, and the page's address is never handed over.
- Folders that keepbest refuses, or that another keepbest works on, are refused at once.
- A sandboxed program should be allowed to read only `journal.jsonl` and `service/` in the state folder: `running/` holds the pages' addresses.
- A page nobody opens ends after ten minutes. The service ends after a minute without calls or runs, and the bus starts it again.

## The file journal

keepbest writes every removed or renamed file to `~/.local/state/keepbest/journal.jsonl`, one JSON object per line. A program that stores data by path can move a removed copy's data to the kept file, and follow renames.

media-optimizer writes the same format. It's specified in picktag's [JOURNAL_SPEC.md](https://github.com/sobakah/picktag/blob/master/docs/JOURNAL_SPEC.md).

- keepbest writes the events `run_start`, `removed`, `renamed` and `run_end`.
- Read the events in order: a kept file may be renamed or removed by a later one.
- Dry runs and failed actions write nothing.
- keepbest only ever appends to the file. Delete it when no program needs it any more.
- `journal_file` in the [config](CONFIGURATION.md#the-config-file) turns it off or moves it.
