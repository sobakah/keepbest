# keepbest – notes for Claude Code

keepbest finds duplicate pictures and videos in a folder and removes the redundant copies, keeping
the best one. It asks only on its page in the browser (`web.py` and `static/`, Preact and htm);
`--auto` runs in the terminal without questions. Python 3.9+ with Pillow, send2trash, numpy
(`crops.py`) and jeepney (D-Bus); optional `pillow-jxl-plugin`, and ffmpeg for videos. User docs: `README.md` and
`docs/`; there is no design document.

## The program family

<!-- This section is the same in all seven repositories. Change it in all of them or none. -->

Seven programs by the same owner, each in its own repository `sobakah/<name>` with its own CLAUDE.md:
picktag's is private, the others are public. Other sessions work in the other repositories: change one only when the owner asks.

| Program | What it does | Works with |
|---|---|---|
| picktag | Tags and searches pictures, videos and documents (GTK 4, libadwaita) | reads keepbest's and media-optimizer's file journals; starts keepbest for *Find Duplicates* |
| keepbest | Finds duplicate pictures and videos and keeps the best copy (page in the browser) | hands its tab to media-optimizer; writes a file journal; D-Bus service for picktag |
| media-optimizer | Converts pictures, GIFs and videos to smaller formats (page in the browser) | started from keepbest; writes a file journal |
| cdport | Rips CDs, tags them and adds covers and lyrics (page in the browser) | starts lyrembed; D-Bus service for Jewelcase |
| lyrembed | Finds lyrics, embeds them in music files, romanizes them (page in the browser) | started from cdport; D-Bus service for Jewelcase |
| Jewelcase | A GNOME music player for an album library, with Spotify (GTK 4, libadwaita) | uses cdport and lyrembed; changes music files only when permitted (its pull from a NAS) |
| Jewelcase Mobile | Jewelcase's idea on Android: Spotify playlists played from your own files, synced lyrics (Compose, Material 3) | code copied from Jewelcase; changes music files only when permitted (its pull from a NAS) |

The file journal format is specified in picktag's `docs/JOURNAL_SPEC.md`. The programs with a page
share its look (libadwaita's design language): `static/base.css` and `static/icons.js` are
lyrembed's, copied unchanged into cdport, keepbest and media-optimizer; change them in lyrembed and
copy them back. Setup details of the owner's machine are in `CLAUDE.local.md` (not in git).

On image-based systems (Fedora Silverblue, Bluefin) the programs run on the host where the image
has what they need (pipx from its zipapp, or layered with `rpm-ostree`); cdport runs in a toolbox,
where cyanrip can be built, and Jewelcase comes as a Flatpak bundle on its releases. In a toolbox
or distrobox, what the host starts (app-menu entry, D-Bus service) enters the container, and what
a program opens in other apps (browser, Flatpaks, file manager) leaves it: `container.py`,
lyrembed's, copied unchanged into cdport, keepbest and media-optimizer; picktag's
`core/desktop.py`. The suites of the four make no container unless a test asks (an autouse
fixture), so they run alike in a toolbox. Each desktop program's README has a section *Fedora
Silverblue, Bluefin and other image-based systems* under its installation.

### Working rules

- **Commits**: commit finished work once its tests pass, locally, on the default branch;
  experiments stay uncommitted. **Push, tags and releases only when the owner says so**; a request
  to release includes commit, tag and push. Pushed history is never rewritten; a mistake in a
  release is fixed with a new version.
- **Commit messages**: English; a subject of at most 72 characters saying what changed; a body
  wrapped at 72 saying why and what was verified. Written directly, no draft files.
  How commits are cut, and how long a body is: [docs/COMMITS.md](docs/COMMITS.md); read it before
  committing.
- **Before pushing**, check the diff for personal data: the owner's name, home paths, file and
  folder names or contents from the owner's libraries, details of the owner's machine. Those
  belong in `CLAUDE.local.md`.
- **Verify, don't assert.** Run the code before saying something works; say what was tested and
  what wasn't. Outside reviews have been wrong before: check each claim.
- **Every bug fix comes with a test that fails without it.**
- **Tests never touch the owner's data** (libraries, music, settings, journals, the trash), the
  network or real hardware; they use temporary folders and generated media.
- **Ask first** before installing system packages, deleting or overwriting the owner's files, or
  changing a default the owner chose.
- Stop processes by PID, never with `pkill -f`. Commands for the owner to paste are written for
  fish; examples in the docs use bash.

### Versions and releases

- Versions have three parts and tags no `v` (`1.2.0`). New features raise the minor version. A
  release of a few changes that fix bugs is a patch, also when a fix changes behaviour. The
  version lives in one place (see Releasing below).
- Every user-visible change goes under `## [Unreleased]` at the top of `CHANGELOG.md` when it is
  committed. Don't propose a release after every change: say what is waiting and suggest one when
  a feature or a few fixes have gathered.
- A release: the version raised, `## [Unreleased]` becomes `## [X.Y.Z] — YYYY-MM-DD`, the full test
  suite passes, one commit `<program> X.Y.Z: <what it brings>`, an annotated tag
  `git tag -a X.Y.Z -m "<program> X.Y.Z"`, push of the branch and the tag, then a GitHub release
  titled `<program> X.Y.Z` whose notes are that version's CHANGELOG section.
- Installed copies look for newer releases by their tags, so a tag above the current version must
  never exist. Pre-releases below 1.0.0 on GitHub are an archive; they are not mentioned in the
  repository.

### Documentation

- `README.md` is for people using the program: what it does, installing, using it, settings,
  working with the other programs, limits. Current state only.
- `CHANGELOG.md` follows Keep a Changelog, newest first: `### Added`, `### Changed`, `### Fixed`,
  bullets in the user's terms (a bold lead-in for the important ones), no internal reasons, no
  commit hashes.
- `CLAUDE.md` is for Claude sessions: the same section order in every repository. Keep a reason
  only where it stops a session from undoing a decision.
- Update README and CHANGELOG in the commit that changes the behaviour.
- Before changing or reworking a document, read [docs/DOCUMENTATION.md](docs/DOCUMENTATION.md):
  what belongs where, length, how to check each claim against the program.

### Wording

British spelling (colour, behaviour, analyse); names of code, GTK, GNOME and Android stay as they
are. Program names are written as above (lower case, except Jewelcase and Jewelcase Mobile).
Terms used in all seven:

| Use | Not |
|---|---|
| folder | directory (except in code and option names) |
| the page (the program's page in the browser) | web UI, frontend, site |
| settings | options, preferences (except GNOME's *Preferences* window in the GTK apps) |
| dry run (`--dry-run`) | simulation, test run |
| the trash; *move to the trash* | recycle bin, wastebin |
| the owner (in CLAUDE.md) | the user, the maintainer, a name |
| you (in README) | the user |
| Enter, Esc, Ctrl+C | ENTER, Return, ^C |

## Layout

```
run.py              Launcher for checkouts (explains a missing package folder)
keepbest/           The package; all imports inside are relative
  cli.py            Arguments, start-up, server mode's start
  app.py            Start screen, folder list, sessions, end menu, --groups
  core_logic.py     The three stages, review loop, deletion, resume
  image_utils.py    Normalising, hashing, pixel comparison, keeper ranking
  crops.py          Finds pictures that show a part of another one (numpy)
  video.py          ffprobe, stream hashes
  session.py        Log, saved sessions, "not duplicates" marks
  config.py         Defaults, validation, NAME, version
  journal.py        The file journal
  front.py          Questions and messages (see Conventions); terminal.py, ui.py, web.py show them
  handoff.py        Runs media-optimizer from the end menu
  dbus_service.py   The D-Bus interface (--dbus) and its service file
  selfupdate.py     A newer keepbest: release tags via git, the pipx command, the restart
  running.py        The folder lock: one JSON file per process; does nothing on Windows
  trashview.py      Server mode's Trash view and the NAS's recycle bin (the same file in media-optimizer)
  i18n.py, static/i18n.js   Languages: tr() and trn(); the texts are in translations/de.po
  container.py, servermode.py, i18n.py, static/i18n.js   lyrembed's, unchanged
  viewer.py, desktop.py, migrate.py   Comparison apps, app-menu entry, the old name's folders
  static/           The page
tools/translations.py   Keeps translations/*.po in step with the source and checks them
Dockerfile          Server mode's image (docs/SERVER.md), on media-optimizer's with BASE; nas-services builds
                    the NAS's from both. .dockerignore lets only the listed files in
docs/               COMPARING, CONFIGURATION, INTERFACES, SERVER (for users), DOCUMENTATION (how to write),
                    COMMITS (how to write commits)
tests/              See Testing
```

- The name lives in `NAME` in `config.py`, the old one (img_dedupe) in `OLD_NAME`: use them in new
  code. `migrate.py` moves the old config and state folders at every start and never overwrites
  new ones. Keep it.

## Commands

```bash
python3 -m pytest -q                  # about 2.5 minutes
python3 -m pytest -q -k video         # a subset
python3 -m pyflakes keepbest tests run.py tools
python3 tools/translations.py         # new and changed texts into translations/*.po, to translate there
python3 tools/translations.py --compare   # German that differs from media-optimizer's and lyrembed's
./run.py ~/Pictures --dry-run         # run from the checkout
```

The Python running the tests needs Pillow, send2trash and pytest, in a venv with
`pip install -e ".[dev]"` (`.[dev,jxl]` for the JXL tests). Without them the CLI tests fail with
misleading assertions like `(0, 0) == (1, 0)`. The tests use their own HOME, so a user site isn't
found.

## Rules that must not break

**Deleting**

- Nothing is deleted without being compared with the file that is **kept**, never via chains.
- Don't change the default delete mode (trash), Enter's meaning or the package folder's name without
  asking.
- Enter keeps the recommended file. In `permanent` mode, `confirm_permanent` asks once before a
  run, and each decision asks `[y/N]` (default no). Declining after another keeper was chosen
  restores the group as found.
- `is_protected` refuses the home folder, every folder above it, the root folder and
  `SYSTEM_FOLDERS` in every mode, symlinks resolved (Fedora Atomic: `/home -> /var/home`).
- **`--auto` deletes permanently only with `--permanent`**: it decides borderline groups without
  asking, so `delete_mode` from the config alone becomes `trash` there.
- **`--dry-run` on the command line always wins** (`config["_cli_dry_run"]`): nothing is deleted or
  renamed, no real session resumed, nothing carried out. `run_scan` raises if a real mode slips
  through.
- Before resuming or carrying out, every file is checked against the disk (size and mtime); changed
  or missing files are left alone.
- When nothing of a group could be removed, there is no rename, and in a real run the group stays
  open. `review_groups` tries it only once without asking (`tried`), or the run never ends;
  reached again (overview, back), it gets its decision screen.
- Copy numbers "(n)" are removed only when another file of the group shares the base name
  (`Holiday (12).jpg` stays), never over an existing file.

**Which files belong together**

- Keeper ranking: resolution → lossless over lossy or unknown → `format_ranks` → no copy number →
  bits per pixel → oldest. JPEG XL is "unknown", because Pillow can't tell; `prefer_jxl` ranks it
  like lossless.
- A real run with Confirm *uncertain* asks once before the first clear group (`_look_first`). A group shown
  on its screen (`asked`) or opened from the overview is never decided without asking afterwards,
  also not after `LESS` (Confirm changed during the run, which a real run agrees on first: `_agree_less`).
- Choosing another keeper (`regroup_around`) compares every other picture with it afresh. Those
  above the limit leave the group and stay on disk.
- Files with several pictures (`frames` > 1: MPO, multi-page TIFF) are never removed for another:
  `find_groups` and `regroup_around` leave them out. Animations take part only in stage 1.
- **Marks separate pairs, not groups**: a member marked against the keeper is compared with the
  rest again. `i0` marks #0 against the others and regroups them. Dry runs save marks too (the
  owner's choice: a mark is a judgement, not a change to a picture).
- **Greyscale with more than 8 bits is never scaled per file**: `pixel_difference` brings both
  pictures to one scale. Scaled each on its own, a brighter version would match. `_to_8_bit` is
  only for the fingerprint.
- Pictures are compared flattened onto white, and their transparency as a fourth channel
  (`_shapes_count`), or white icons all match. Colours hidden under transparent pixels never count.
- `find_groups` settles clusters in threads: results must not depend on timing. `stop` ends every
  thread at its next comparison.

- **Cropped copies (`find_similar`) are always asked about**, and not looked for when nobody is asked. Their
  limit is `crops.MARGIN` above the normal one, also in `tighten_groups`. `regroup_around` uses
  `crops.match`, which sees either picture as the part.
- Of two that show the same but for a narrow edge, the better picture is #0 (`better_part`), not the one that shows more.
- `place` is a picture's frame in #0's, so it changes with the keeper. `spot` is always in #0's frame.
- A picture can be kept by a normal group and be in a similar one: no other groups overlap. The normal one is
  decided first, `_settle_shared` takes out what it removed, and undoing it reopens the similar one.

**Videos (stage 2)**

- Nothing is decoded. All tracks are hashed by content (`stream_hashes`), AAC through `aac_adtstoasc`, or MPEG-TS
  remuxes don't match.
- Resolved automatically only when all tracks are identical and in the same order. Without
  questions, also when one copy covers the others (`covering_copy`). `tracks_reordered` is asked,
  and so are copies that play differently (`plays_alike`: rotation, sound offset, default sound).
- Only a crash of ffmpeg lets the second pass without tracks run, never an interrupt
  (`video._INTERRUPTED`). Interrupts stop ffmpeg at once, and it is never retried.
- Skipped remux groups stay in `exact_groups` and are left alone when a dry run is carried out.

**Dry runs and sessions**

- **A saved dry run is never carried out by Enter**: on the start screen Enter opens it, `a`
  carries it out. Right after a dry run Enter does, and `carry_out_dry_run` asks `[y/N]` in every
  mode. There is no "review again for real": it trashed files with each decision.
- Dry runs can change a decided group (`undo_decision`, then the new answer as `preset`). `_resolve`
  stores the group before the decision and what it added to the totals. Real runs store no undo.
- Stage 1 renames are mapped into later groups. In a dry run, `ctx.planned` (renames) and
  `ctx.dropping` (files removed) make stages 2 and 3 rank and count like a real run;
  `replay_dry_run` rebuilds both on resume.
- A carry-out stopped early saves what is left (`remaining_dry_run`), by what each file became
  (`ctx.became`, called at every removal and rename): a kept file can have the name of a removed one.
- A dry run resumes as a dry run. Settings that decided a session's groups are locked; a stricter
  strictness works without a scan (`tighten_groups`), a looser one can't.

**Folders**

- The main folder is left out only with its own key `m` (or `--exclude .`). An excluded folder loses
  only its own files; folders below it switch along only after a `[Y/n]`. media-optimizer uses the
  same model.
- Overlapping folders are refused (`running.claim`), by the page and with `--auto`.

**The page and its server**

- **The flow runs in the main thread**, because `handoff` sets signal handlers; the server runs in
  threads.
- A closed page stops the flow at its next question with `web.Cancelled`, a `KeyboardInterrupt`, so
  progress is saved. Work in progress is never cut off.
- **Quit stops running work too**, by `front.check_stop()` raising `Cancelled`, never by a signal,
  which could hit between removing a file and recording it. New long work calls it (a counter's
  `advance` does; waiting for threads or processes goes through `_result`). Files are never
  changed inside a `progress`. Worker processes are told to end (`_Workers.stop`), never killed: one
  killed while it returns a result leaves keepbest waiting for ever.
- Ctrl+C or SIGTERM in the terminal ends keepbest after `INTERRUPT_GRACE`, also when the tab stays
  open.
- Answers are screen keys, checked against `screen_keys()`.
- **The page keeps its port** (`web.PORT`), because browsers store the notification permission and the switch by
  address. Where it is taken, the system picks one. A closed page stops asking, or it would load the next keepbest.
- **Files and previews are reachable only by the random ids** `file_id` hands out. An id is given only
  while the file is on disk; a real run's log has ids for kept files only.
- Previews come from the comparison's own `_normalize`, so 16-bit, CMYK and JPEG XL pictures look as
  they are compared.
- `spot` (the square that differs most) moves along with the scores in `regroup_around` and
  `_check_decided`.
- **Updates** install only at `UPDATE_SCREENS` or the folder question: a new version under a running
  one would mix imports and `static/`. `Restart` then keeps pid, port and token: picktag waits on
  the pid, the tab on the address. A pinned release is
  installed anew, so injected packages go in again with their own pip options. An install pinned with `pipx pin` is left alone.
- git never prompts, and the check never delays a start.

**media-optimizer** (`handoff.py`)

- It runs as a child process with `--return-url`, the folder choice in `MO_SUBFOLDERS` and
  `MO_EXCLUDE_FOLDERS`, and `--results FILE` (format `v` 1). It is offered only on the page.
- The child gets SIGINT and SIGHUP directly; keepbest ignores them with Python handlers, not
  SIG_IGN, which the child would inherit. SIGTERM is passed on.
- Ctrl+C is recognised by `stopped_from_terminal`, not by the exit code: a run stopped on
  media-optimizer's page ends with 130 too.
- The page follows only addresses on this computer. While it is away (`WebFront.away`), keepbest's
  page doesn't count as gone.
- The pipe isn't read to its end once the child exited: a stray grandchild would block it.

**Server mode** (`web.serve_network`; for users: `docs/SERVER.md`)

- **Without `--listen` nothing changes.**
- Every request is checked in this order: `Host`, then the proxy's key (static files included) or
  the login's cookie, then `Origin` on POSTs.
- Folder answers and `list_folders` stay inside the root. `_DESKTOP_ONLY` is refused, not only
  hidden.
- One flow per process, from the first visit; no closed page cancels it. It never ends by itself:
  `exit_script` and **Stop run** raise `BackToStart`, which `app.run` turns into the start screen.
  Only an error ends it, with **Start again** (the container starts a new one).
- `start_afresh` drops the events and file ids of the run before, or they pile up for weeks.
- `web.page_url` is the address the browser used, media-optimizer's way back.
- The hand-over follows only `_SERVER_HANDOFF` lines naming `optimizer_host`. The Trash view changes
  files only where `_update_ready()` holds.
- `--trash-days` (`trashview.AutoEmpty`) is the only thing that empties the trash, and off by default.
  It runs at any time, as a run never reads the trash. Both programs' servers can share one trash: a
  clean-up lists and deletes under a lock. An option, not a setting: the page must not be able to start it.
- `--recycle-bin`: UGOS's format is copied from files found in its `#recycle`; whether UGOS lists and restores
  ours is unchecked. Between two bind mounts nothing can be renamed: `_move` copies (reflink), syncs, then
  removes. Hard links go to the usual trash, as the notes on the file would show on its other names.
- `_serve_network` installs Python's SIGINT handler: started in a script's background, SIGINT
  arrives ignored.

**`--groups`** (picktag's *Find Duplicates*; format in `docs/INTERFACES.md`)

- The files' common folder is the target, for names and the lock. It is never walked: it can be
  `/`.
- Copies in different folders are asked about (`ask`): the owner keeps some on purpose. Stage 1 leaves them to
  the next stages, where a mark remembers them, and asks itself only where none compares them (`_asked_later`). Without questions they are removed as before. picktag relies on
  it: it looks for `GroupsAsk` in `GetInfo`, or "copies in different folders" in `--help`.
- Every pair within a group is compared, without the fingerprint. The check at 16×16 first
  (`coarse_apart`) must never drop a pair the full comparison would keep.
- Paths have their folder part resolved, as `--exclude`, the lock and D-Bus compare real paths.
  `USER_PLACES` and the home folder are exempt from the system folders (`/run/media`, `/var/home`).
- Marks are shared by all runs (`GROUPS_IGNORE_FILE`): `_save` merges what is on disk under a lock.
- Only a change on the page is remembered in `groups_excluded.json`; `--exclude` is for one run.
- A real run's renames go into the groups of the later stages.

**The file journal is a contract with picktag** (`docs/JOURNAL_SPEC.md` there)

- Changing the meaning of a field or event needs `"v": 2` and a matching change in picktag. Adding
  fields is fine.
- An event is written only after its action succeeded, never in a dry run, not even `run_start`.
  It is written before the result is shown, as showing it can fail (a closed pipe).
  Size and mtime are taken before the removal.
- `execute_deletion` and `rename_kept` are the only places that change media files. A new one needs
  an event too. (Server mode's **Restore** writes none.)
- Names that aren't UTF-8 are written as `\udcXX` (`ensure_ascii=True`). `run_start` and `run_end`
  go around each `run_scan`.
- Append under `flock`, never truncate. An error warns once and never stops a run.

**D-Bus** (`dbus_service.py`; the loop and the service file are lyrembed's, copied)

- **A call never deletes or decides anything**: it only opens the page. No call takes `--auto`,
  `--permanent`, `--config` or free arguments. Refused folders are refused before anything starts.
- **The page's address and token never go over the bus or into a log**: a Flatpak shares the host's
  127.0.0.1, and the token opens the whole API.
- Paths are `ay`, one trailing NUL allowed (GLib's).
- What a run prints goes to a log in `service/`, with the token blanked (`redacted`).
- `Stop` is SIGINT to the run's process group, so it reaches a media-optimizer too. `Finished` waits
  for the run's browser replies.

## Conventions

- **Output and questions go through `front.py`**, never `print` or `input`: `front.info`,
  `front.show(kind, …)` and `front.ask(screen)`. `terminal.py` only shows messages and raises
  `NeedsPage` if asked anything. `cli.py` prints its start-up errors with `ui`.
- A new screen needs a dataclass in `front.py`, data in `web.screen_data` and a view in `app.js`. A
  new kind of message needs an entry in `terminal._MESSAGES` and `web.message_data`.
- Texts are worded for the page: no "press x". Key badges only for Enter and the numbers; other keys
  are a bold letter in the label.
- **Every text a person reads is a whole English sentence in `tr()` or `trn()`**, with `{names}`, in Python and
  on the page. Constants read before a language is chosen go in `mark()`, and through `tr()` where used.
- **A commit that adds or changes a text also has its German.** `tools/translations.py` names what is missing,
  and the suite fails while anything is.
- **German says "du"**, in short sentences that aren't translated word for word. media-optimizer and lyrembed use
  the same words, listed at the head of `de.po`. After a change, `tools/translations.py --compare` names texts
  another of the three translates differently; correct it there too, if the owner agrees.
- **Code never compares translated words**: messages and questions carry fields for that (`step`, `canCancel`).
- English stay `--help`, set-up errors, D-Bus, `RUNNING_LINE`, `--groups`' errors, the action log and the journal.
- The flow's texts are made once for all pages, so the first visit's language becomes everybody's
  (`_Handler._visit`). A thread started for a request before that needs `i18n.bound`.
- `trashview.py` works without an `i18n.py`, as media-optimizer has none.
- A held key answers one question only: `Question` ignores repeats.
- Pictures stay off until switched on. Forms stay shown until their next state arrives: `_ask` doesn't tell
  the page of the moment without a question, and only new work ends `held`.
- The start screen and the folder list compute with `FolderIndex`'s counts per folder, never per file.
  View buttons lose the focus after a click, so Enter always reaches the flow.
- The page's look is lyrembed's (its CLAUDE.md has the rules): `static/base.css`, `static/icons.js`
  and `static/vendor/` are copied unchanged. Only the green accent and what only this page has go
  in `style.css`. `icon.svg` is unreadable below about 64 px: small places use `logo.svg`.
- **A picture is never larger than the window shows at once.** `arrange` in `app.js` picks the columns and the height
  from the room that is left; what belongs to the group stands beside the pictures from 1200 px, below them under that.
  From 1200 px the group is as high as the window: its two columns scroll, never the page.
- Groups, the overview and remuxed videos (`VIEWS`) use the whole width and open at their start, everything else is a
  column and opens at the page's end. Not the forms: each click on one is a new question, and the page would jump.
- **Long work says what it is at**: `progress` gets a sentence on what it is for (`about`), and `now(name)` before each
  file. Files read whole are counted in bytes (`size`), or one big video looks like a standstill.
- **A screen counts the groups asked about** (`place`), the log and the overview every group: the overview's keys are
  those numbers.
- What shows after the server stopped is in the page from the start (`hidden`).
- Config: a new key goes into `DEFAULT_CONFIG`, is validated in `config.py`, and appears in
  `config.example.json` and `docs/CONFIGURATION.md` (or `docs/COMPARING.md`). A value that no
  longer exists goes into `REMOVED_CHOICES`.
- Options are documented by `--help`. The README names only those most people want.
- The pixel limits were measured: re-encodes and resizes score up to 15, real edits 28 or more.

## Testing

- `tests/conftest.py` isolates every test: own HOME, XDG folders, trash and `KEEPBEST_STATE_DIR`, no
  container, no session bus, an update repository that doesn't exist, English. Tests about German set `LANG`.
- **`run_cli(folder, *args, keys=[...])`** runs the real CLI and answers its page over the API, one
  key per question. A key the question doesn't offer lands in `.typos`. When keys run out, the page
  closes (exit 130).
- `library` builds picture folders, `tests/pictures.py` the pictures (the same every time),
  `make_video` and `remux` videos, `fake_command` programs on PATH.
- `asked`, `shown` and `summary` read a run's questions, messages and final numbers.
- In `tests/pictures.py`, re-encodes score at most 16 and edits at least 32; the limit is 20.
- `KEEPBEST_STATE_DIR` matters for manual runs too: a checkout writes its log and sessions into the
  project folder.
- Tests that reach `handoff` on the page go through the real CLI (`cli_page`).
- Video tests skip without ffmpeg, those with H.264 without libx264 (Fedora's `ffmpeg-free`), two
  without `pillow-jxl-plugin`, and one without an importable `media_optimizer`.
- **To check that a refactoring left the terminal output alone**: `KEEPBEST_RECORD=DIR` saves every
  run's output. Record the suite on the old code (a `git worktree` with the current `conftest.py`)
  and on the new one, then `diff -r`.
  With `KEEPBEST_RECORD_COLOR=always`, about 10 tests fail on both sides.
- `tests/test_keys.py` presses keys on the page in a headless Chrome or Chromium
  (`tests/browser.py`, no package needed); it skips without one.
- The rest of the page is covered by API tests. Clicking through it is a manual check with Playwright in a venv
  outside the repository, generated pictures only: light and dark, and 390 px wide. The page's CSP
  blocks `wait_for_function`; wait with locators. A full-page screenshot shows the sticky header where
  the page was scrolled to.

## Releasing

The version lives only in `__version__` in `keepbest/config.py` (`pyproject.toml` reads it). Then
follow the release steps in the shared block above. Without a higher version, neither `pipx
upgrade` nor the update check sees a change.

### The image on the NAS

keepbest also runs as a container on the owner's NAS (server mode), from the image `media-tools`
(shared with media-optimizer). It is built by the `nas-services` repository, beside this one (its
CLAUDE.md and `images/`), and the NAS doesn't update it by itself. So a release isn't finished
with the GitHub release; after it:

```bash
cd ../nas-services
images/build.sh media-tools   # from the highest release tags of the local checkouts
podman run --rm localhost/media-tools keepbest --version   # must print the new version
images/push.sh media-tools    # to the NAS's registry
```

Then tell the owner that the project `nas-services` needs a *Redeploy* in the NAS's Docker app:
that step is the owner's. If the push fails (NAS off, login expired), say so; don't work around
it. Never push an image built from an unreleased `main`, and never to a public registry: it holds
ffmpeg, whose licence asks for its source with it. A release that changes server mode's options, environment variables, ports or
volumes also needs a change in `nas-services` (`deploy/compose.yaml`): name it to the owner instead
of changing that repository.

## Gotchas

- Printing a file name that isn't valid UTF-8 crashes on Python before 3.15 (check with
  `PYTHONUTF8=0 LC_ALL=en_US.UTF-8`).
- Pillow's "Truncated File Read" warning for damaged EXIF names no file.
- MPEG-4 Part 2 (DivX, Xvid) inside MPEG-TS can't be read by ffmpeg. Such files are left alone.

## Open items

- **Small fixes:** don't group 0-byte files; warn on `--exclude` without `-r`; a friendlier goodbye
  than "Program terminated."; the summary label "Visually identical images" (with `_SUMMARY_FIELDS`
  in `tests/conftest.py`); pytest should stop early when Pillow or send2trash are missing, and
  "Missing required packages" should name the Python used; `--auto` should print excluded folders.
- **Performance:** the candidate search compares all pairs (about 90 s for 50,000 pictures): numpy or
  a BK-tree. All candidate thumbnails are held in memory (768 KB each): clusters in batches.
- **Ideas (the owner decides):** folders never deleted from (`--prefer DIR`, rated most valuable);
  HEIC and RAW; marks tied to content instead of paths; listing files with damaged EXIF; clearing
  out old logs and sessions; a command in the docs that fetches `config.example.json` for pipx
  users.
