# Changelog

All notable changes to keepbest are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/).

## [Unreleased]

## [1.4.1] — 2027-01-01

### Changed

- **What decided for a file stands out again when pictures are shown:** its better values are bold, as in the table.
- **A missing edge no longer outweighs the quality:** when two pictures show the same but for a narrow edge, the one
  with more detail or less compression is recommended, not the one that shows one per cent more.
- **Going on from the groups overview takes no scrolling:** the button is at the top now and stays in sight.

### Fixed

- **A picture that shows more than the recommended one is seen whole beside it.** What only it shows was cut off, so
  the two could look the same.
- **A group in a wide window stays where it is:** the page could be scrolled a little further, which moved the
  group's number out of sight. What doesn't fit beside the pictures now scrolls by itself.

## [1.4.0] — 2027-01-01

### Added

- **A notification when a run is finished or needs you:** switch on **Notification** on the start screen, and your
  browser tells you while you do something else. For that, keepbest's page now keeps the same address from one
  start to the next.

### Changed

- **Groups with pictures fit the window:** each picture is seen whole, as large as the window allows. In a wide
  window the pictures use all its width, with the buttons, the zoom and the largest difference beside them; in a
  narrower one these follow below.
- **The groups overview and the video player use the whole width**, and the player fits the window's height.
- With pictures shown, their cards also give the bits per pixel, so the table of details below them is gone. It
  is there as before while pictures are off.
- **You see what keepbest is doing:** each step says what it is for, which file it is at, how far it is and about how
  long it still takes. Files that are read whole count by their size, so a big video no longer looks like a
  standstill. Steps that said nothing before, such as reading the folders, show up, too.
- **The groups overview tells apart what is left for you:** groups settled without asking have a mark and a filter
  of their own, and no longer count as open.

### Fixed

- **"Group 3 of 18" counts only the groups you are asked about.** It used to count all of them, also those settled
  without asking. The same goes for remuxed videos. A dry run's log says how many of each there are.
- **A group opens at its start:** the page used to scroll to the buttons at its end, which moved the pictures out
  of the window. The groups overview and remuxed videos open at their start, too.

## [1.3.1] — 2027-01-01

### Added

- **Ask less in the middle of a run:** when *Confirm* is set to every group and there are too many, a group's
  screen and the groups overview can switch to borderline groups only, or stop asking. A real run first says how
  many files that removes without asking. Groups you have already seen stay yours to decide.

### Changed

- **The German is easier to read:** plainer sentences instead of word-for-word translations, the same words as in
  media-optimizer and lyrembed, and „du“ instead of „Sie“.

### Fixed

- **Stopping a run frees the processor at once.** keepbest used to finish every picture it had already begun or
  queued: with big JPEG XL or PNG files on a NAS, all processor cores stayed busy long after *Stop run*.

## [1.3.0] — 2027-01-01

### Added

- **keepbest speaks German:** the page and the terminal follow the system's language. `language` in the config
  file chooses English or German instead. In server mode the first browser decides.
- **A `Dockerfile` for server mode**: build keepbest's container image yourself, alone or together with
  media-optimizer. See *In a container* in `docs/SERVER.md`.
- **Server mode can clean up the trash by itself:** with `--trash-days 30`, files that have been in the
  trash for more than 30 days are deleted for good. Without the option nothing is, as before. The Trash
  view says whether it is on.
- **Server mode can use the NAS's own recycle bin:** with `--recycle-bin`, files go to the folder `#recycle`
  of their share on a UGREEN NAS instead of a trash folder the NAS doesn't know, also those of a media-optimizer
  started from keepbest. See `docs/SERVER.md`.
- **Look at clear matches before they are removed:** when keepbest found groups it would clean up without
  asking, it now says how many and waits. **Continue** goes on as before, and **Groups overview** shows
  them all, where each can be opened, decided differently or skipped. Dry runs and `--auto` don't ask.
- **Cropped copies are found**, at any size, and copies changed a little too much to count as identical. You
  are asked about each, the picture that shows more is recommended, and the page lays the crop over the
  place it shows. The setting **Cropped copies** switches it off. It needs numpy, which is installed along.

### Changed

- **Server mode: *Stop run* instead of *Quit*.** It ends the run that is going, saves the groups found and
  leads back to the settings. keepbest itself keeps running, also after a run: it no longer restarts
  each time.
- **Server mode:** the setting *Viewer* and *Open images in viewer* are gone. The apps would have opened on
  the server.
- **Pictures sent by picktag** (`--groups`): copies in different folders are asked about, even identical ones,
  as they may be there on purpose. For pictures, *Not a duplicate* is remembered; videos and animations can be
  skipped. Only files of the same group are compared, also for identical files and videos.

### Fixed

- **Changing a setting or the folder choice is instant**, also with tens of thousands of files. Before,
  each click took a second or more.
- The settings and the folder list stay on the page while keepbest works out their next state. They
  sometimes vanished and came back a moment later.
- **Two answers to one question at nearly the same moment**, such as from two tabs: the first counts. Before, the
  second could replace it.
- **A NAS's recycle bin (`#recycle`) is no longer scanned.** Files deleted there counted as copies, and one
  of them could be the copy that was kept.

## [1.2.3] — 2026-12-27

### Changed

- **Videos that hold the same picture and sound but play differently** are asked about: turned, with
  the sound earlier or later, or starting with another sound track. The details of each file say
  which. Before, keepbest kept the older one, which could be the one before the correction. With
  `--auto`, or **Confirm** set to *never*, such videos are left alone.
- `--auto` with subfolders starts faster in large folders: it looks for the files once, not twice.

### Fixed

- **Holding Enter** on the page decides one group. Before, the key's repetitions decided one group
  after the other, without showing them.
- Enter on a link or on *Details*, reached with Tab, opens it. Before, it answered the question
  instead and could remove files.
- **Server mode:** keys pressed in the Trash view no longer answer the question hidden behind it,
  such as Enter starting the scan.
- **Server mode:** a folder typed in quotes could lead outside `--root`, if keepbest was started from a
  folder inside it.
- **Server mode:** stopped just as it starts, keepbest ends without an error message.
- A config file that isn't UTF-8, and a path such as `~name/Pictures` without a user of that name, are
  reported instead of ending keepbest with an error.
- **Black-and-white scans, GIFs and PNGs with a colour palette** match their copies more reliably, and
  their previews are smoother.
- **A picture that takes too much memory or crashes the picture library** is skipped and named. Before,
  it ended the whole run.
- **Pictures of up to 300 megapixels** are compared. Before, those with more than 179 were skipped,
  such as photos from phones with 200 megapixels.
- **A folder mounted in two places** inside the scanned folder is read once. Before, its files counted
  as copies of themselves, and removing the copy would have removed the only file.
- **White pictures on a transparent background**, such as icons and logos, no longer count as
  duplicates of each other. keepbest compared them on white, where they all look the same, and could
  remove different ones without a question.
- **File and folder names with digits like `²` or `①`** no longer end keepbest with an error when it
  looks for pictures.
- **A picture you change while keepbest asks about it** is left alone. Before, keepbest removed the
  new version, although it had compared the old one. If the picture to keep has changed, nothing of
  the group is removed.
- **TypeScript files** (`.ts`, `.mts`) are no longer taken for MPEG-TS videos, which have the same
  endings. Identical ones in two folders of a project were removed as duplicates.
- **Choosing another picture to keep** no longer ends keepbest with an error when the group also holds
  a file with several pictures (a camera's MPO photo or a TIFF with pages). That file stays, and the
  choice applies to the others.
- **The log and picktag's journal hold every removed file**, also when the output can't be shown, as
  with `keepbest --auto | head`. Such a file was listed as failed in the log and missing in the
  journal. When the output is closed, the run now stops with a message.
- A keepbest that was killed no longer blocks its folder when another program gets its process number.

## [1.2.2] — 2026-12-13

### Fixed

- **Quit now stops a run while it works**: during the analysis, while files are hashed or compared,
  and between two groups. Before, it only worked at a question, and the process had to be ended.
  Groups already found are saved. Stopped before that, the next run starts over, and the summary
  says so.
- *Quit* also stops a media-optimizer started from keepbest's page.
- **Carrying out a dry run, stopped halfway:** decisions about files that had already been renamed were
  lost. The saved dry run now keeps exactly what is left to do.
- A file that couldn't be removed at first no longer counts as failed once its group is resolved
  another way.
- A group that couldn't be removed without asking now opens when you pick it in the list of groups,
  so you can choose another file to keep. Before, keepbest tried it again without showing it.
- The README's commands for Fedora Silverblue and Bluefin now run `pipx ensurepath`, so the later
  `pipx` commands are found, and say that they are for Fedora-based images.

## [1.2.1] — 2026-12-12

### Fixed

- **A run never ended when a file couldn't be removed** (the trash refused it, or its folder is
  read-only) and no question had been asked, always so with `--auto`: keepbest tried the group
  again and again and filled the log. Each group is tried once now and stays open for a later run.
- **JPEG XL on Fedora Silverblue, Bluefin and other image-based systems:** the README's commands
  for building the plugin failed when pipx wasn't in `~/.local/bin` (layered with `rpm-ostree`, or
  from Homebrew) or the toolbox didn't have the default name. They now use a toolbox with its own
  name and the host's Fedora release, and add the plugin with the host's pipx.
- The JPEG XL hint on an image-based system points to these commands, instead of advising to
  install keepbest itself in a toolbox.
- *Update* on an install pinned to a release forgot the pip options of injected packages, such as
  the folder a plugin built in a toolbox comes from.

## [1.2.0] — 2026-12-02

### Added

- **Server mode** (`--listen ADDRESS:PORT`): the page for the other devices at home, for example
  from a container on a NAS that holds your pictures. Always behind a login (a reverse proxy's or
  keepbest's own password), only inside `--root`; closing the tab cancels nothing, and
  media-optimizer after a run runs as a server too (`--optimizer-host`). A **Trash** view brings
  back what was moved to the trash there, or deletes it for good, also from shares mounted
  below `--root` (each has its own trash).

## [1.1.0] — 2026-11-19

### Added

- **A D-Bus interface** (`io.github.sobakah.keepbest`), so a program inside a Flatpak, such as
  picktag, can start keepbest: its page on a folder, on the folders with copies one after the
  other, or on groups of files to compare. Every call only opens the page; you decide there what
  is removed. `--install-dbus-service` lets the session bus start keepbest when a program calls
  it, `--remove-dbus-service` undoes that.
- **`--install`** writes the app menu entry and the D-Bus service in one go, **`--uninstall`**
  removes both again (before `pipx uninstall keepbest`).

### Fixed

- **Find Duplicates (`--groups`) left out every file on a removable drive**, and on Fedora
  Silverblue and other image-based systems every file in the home folder: they were taken for
  system files.
- **A `--groups` run removed less than its dry run showed** when the kept file lost its copy
  number in the first stage: the renamed file was no longer compared with the group's other
  pictures.
- After carrying out a dry run, keepbest ended with exit code 0 even when files could not be
  removed; it is 1 now.
- `--exclude` with `--groups` was remembered for later runs; it applies to that run only.
- With `--groups`, an absolute `--exclude` in a folder reached through a symlink was ignored as
  "not inside".
- Two `--groups` runs at the same time could lose each other's "not duplicates" marks.
- In a toolbox or distrobox on a host without Flatpak, a Flatpak comparison app was reported as
  not installed instead of Flatpak as missing.

## [1.0.2] — 2026-11-14

### Added

- **Fedora Silverblue, Bluefin and other image-based systems:** keepbest runs on the host with
  pipx, or in a toolbox or distrobox, whose app menu entry starts it in the container; from
  there the page, the viewers and the file manager are the host's. The README has a section for
  these systems, also on building the JPEG XL plugin there.
- In a container, a media-optimizer installed only on the host is reported as such.

### Fixed

- The JPEG XL hint no longer offers `dnf` on an image-based system.

## [1.0.1] — 2026-11-11

### Added

- **`--permanent`** deletes permanently instead of moving files to the trash, for that run.

### Changed

- **`--auto` deletes permanently only with `--permanent`.** With `delete_mode` `permanent` in the
  config file alone, an `--auto` run moves files to the trash and says so: it asks nothing, not even
  for borderline groups, so a config meant for the page no longer deletes for good in a script.

## [1.0.0] — 2026-11-11

The first release. keepbest finds duplicate pictures and videos in a folder and removes the
redundant copies, keeping the best one. You choose the settings and decide on borderline groups on
a page in your browser; `--auto` runs in the terminal without questions.

### Features

- **Three stages.** Identical files (SHA-256, whatever their names and folders); remuxed videos (the
  same video stream in another container, with every other track – audio, subtitles, further video
  streams, data – compared by content and in order); visually identical pictures (the same picture
  in another format, quality or size, found by comparing pixels).
- **Keeps the best copy:** the highest resolution, lossless over lossy, your preferred format, a
  name without a copy number like "(1)", the less compressed file, the oldest. Each group says which
  of these made its file the recommended one, and a copy number is removed from the kept file when
  a copy shows it is one.
- **Cautious.** Edited versions, watermarks, crops and the next frame of a burst are left alone;
  every removed picture is compared with the one that is kept. Files with several pictures (MPO,
  multi-page TIFF) are only ever kept. 16-bit greyscale pictures are compared on one brightness
  scale.
- **Safe by default.** Files go to the trash; `--dry-run` never deletes or renames anything;
  permanent mode asks before it starts and at every decision; the home folder, the folders above it
  and system folders are refused; every change is logged with the file kept instead and the reason.
- **A page to decide on.** A start screen with every setting and a folder tree to choose
  subfolders; each group with its pictures side by side or flipping between them, one zoom for all
  and the most different spot outlined; remuxed videos playable; an overview of all groups; a
  *Keep* button, *Open* and *Show in folder* for every file. Without a graphical session keepbest
  prints the page's address.
- **You decide what is borderline:** keep another file (the others are compared with it afresh),
  skip a group, or mark pictures as not duplicates; the marks stay with the folder.
- **Dry runs you can come back to.** A finished dry run is saved: open it again to look at its
  groups and change decisions, or carry out exactly what it showed, without scanning again. It
  always asks first.
- **Interruptible.** Progress is saved as you go, so a review can be resumed; closing the page or
  Ctrl+C stops at the next question, and files are checked against the disk before anything goes on.
- **picktag's *Find Duplicates*** (`--groups FILE`): only the files of each group are compared,
  every pair by its pixels, with folders to leave out.
- **media-optimizer afterwards.** After a run that removed files, media-optimizer can run on the
  same folders: its page takes over the tab and leads back, and its numbers are shown next to
  keepbest's, with the space both freed together.
- **A file journal** (`journal.jsonl`) tells programs like picktag which file was removed for which
  kept one and which was renamed.
- **Keeps itself up to date.** At every start keepbest looks for a newer release; installed with
  pipx, *Update* on the page installs it and keepbest starts again in the same tab.
- **One keepbest per folder**, and an app-menu entry (`--install-desktop-entry`, Linux) with *Open
  with keepbest* for folders.
- **Installing:** `pipx install git+https://github.com/sobakah/keepbest.git`; with JPEG XL support
  `pipx install "keepbest[jxl] @ git+https://github.com/sobakah/keepbest.git"`. Needs Python 3.9 or
  newer, and ffmpeg for remuxed videos.

[Unreleased]: https://github.com/sobakah/keepbest/compare/1.4.1...HEAD
[1.4.1]: https://github.com/sobakah/keepbest/compare/1.4.0...1.4.1
[1.4.0]: https://github.com/sobakah/keepbest/compare/1.3.1...1.4.0
[1.3.1]: https://github.com/sobakah/keepbest/compare/1.3.0...1.3.1
[1.3.0]: https://github.com/sobakah/keepbest/compare/1.2.3...1.3.0
[1.2.3]: https://github.com/sobakah/keepbest/compare/1.2.2...1.2.3
[1.2.2]: https://github.com/sobakah/keepbest/compare/1.2.1...1.2.2
[1.2.1]: https://github.com/sobakah/keepbest/compare/1.2.0...1.2.1
[1.2.0]: https://github.com/sobakah/keepbest/compare/1.1.0...1.2.0
[1.1.0]: https://github.com/sobakah/keepbest/compare/1.0.2...1.1.0
[1.0.2]: https://github.com/sobakah/keepbest/compare/1.0.1...1.0.2
[1.0.1]: https://github.com/sobakah/keepbest/compare/1.0.0...1.0.1
[1.0.0]: https://github.com/sobakah/keepbest/releases/tag/1.0.0
