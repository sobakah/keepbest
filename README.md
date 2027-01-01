<p align="center"><img src="keepbest/static/icon.svg" width="112" alt=""></p>

# keepbest

Finds duplicate pictures and videos in a folder and removes the redundant copies, keeping the best one.

You decide on a page in your browser that only your own computer can open. Pictures that merely look similar (an edited version, the next frame of a burst) are left alone. Files go to the trash, and a dry run shows everything before anything happens.

## Features

**What it finds**

- **Identical files**, whatever their names and folders.
- **Remuxed videos**: the same video in another container, such as `clip.mp4` and `clip.mkv`.
- **Visually identical pictures**: the same picture in another format, quality or size.
- **Cropped copies**: pictures that show a part of another one, at any size.

**Deciding**

- Clear matches are handled by themselves. You are asked about borderline ones and about every crop.
- Pictures side by side or flipping in one place, each seen whole in the window, with zoom, and a jump to the square that differs most.
- Each group says why a file is recommended: resolution, lossless format, less compression and so on.
- Pairs you mark as not duplicates are never shown together again.

**Being careful**

- Every removed file was compared with the one that is kept.
- Progress is saved, so you can stop at any time and go on later.
- Every change is logged with its full path.

JPEG, PNG, GIF, WebP, AVIF, BMP and TIFF work at once, JPEG XL with a plugin.

## Install

You need Python 3.9 or newer, git and [pipx](https://pipx.pypa.io/).

```bash
pipx install git+https://github.com/sobakah/keepbest.git
keepbest --install      # Linux: app menu entry, and D-Bus service for other programs
```

The page tells you about new versions and installs them when you choose to.

- For remuxed videos, you also need ffmpeg (on Fedora `ffmpeg-free` is enough).
- For JPEG XL: `pipx inject keepbest pillow-jxl-plugin`. If there's no ready-made package for your Python yet, pip builds it, which needs a C++ compiler and cmake.
- If your terminal doesn't find `keepbest`, run `pipx ensurepath` once and open a new one.
- To install a certain release, add it to the address: `…/keepbest.git@1.2.0`. Updates keep it pinned.
- To remove it: `keepbest --uninstall`, then `pipx uninstall keepbest`.

To run it from a checkout instead, use `pip install -e .` in a virtual environment, or start `./run.py`.

### Fedora Silverblue, Bluefin and other image-based systems

keepbest runs on the host. The image has Python, git and ffmpeg; only pipx is missing, and it installs itself without changing the image:

```bash
curl -LO https://github.com/pypa/pipx/releases/latest/download/pipx.pyz
python3 pipx.pyz install pipx && rm pipx.pyz
~/.local/bin/pipx ensurepath
~/.local/bin/pipx install git+https://github.com/sobakah/keepbest.git
```

Open a new terminal afterwards, so that `pipx` and `keepbest` are found.

**JPEG XL**: the image has no compiler. If `pipx inject` fails because of that, build the plugin once in a toolbox. The commands are for Fedora-based images; on others, use a toolbox or distrobox with the host's release and its package manager:

```bash
toolbox create --distro fedora --release "$(rpm -E %fedora)" keepbest-build
toolbox run --container keepbest-build sh -c 'sudo dnf install -y gcc-c++ cmake python3-pip && python3 -m pip wheel --no-deps --wheel-dir ~/.local/share/keepbest-wheels pillow-jxl-plugin'
pipx inject keepbest pillow-jxl-plugin --pip-args="--only-binary=pillow-jxl-plugin --find-links=$HOME/.local/share/keepbest-wheels"
toolbox rm --force keepbest-build
```

- A toolbox you already have works too, if it has the host's Fedora release. Put its name after `--container`.
- Keep the folder `keepbest-wheels`: pipx needs it again when it reinstalls keepbest.
- After an upgrade to a Fedora with a newer Python, build the plugin again and run `pipx reinstall keepbest`.

keepbest also runs inside a toolbox or distrobox. Install media-optimizer in the same place, as keepbest starts it.

## Use the page

```bash
keepbest ~/Pictures
```

1. Check the settings. For a first look, set **Delete mode** to *dry run*.
2. Press **Start scan**.
3. keepbest says how many clear groups it found. **Continue** cleans them up without further questions, and **Groups overview** lets you look at them first.
4. Decide on the borderline groups. The recommended file is framed, and Enter keeps it. If there are too many questions, **From now on, …** below a group makes keepbest ask less for the rest of the run.
5. After a dry run, **Carry it out** does exactly what it showed.

For each group you can also:

- keep another file, with its **Keep** button or its number.
- skip it. It's shown again next time.
- mark a file with **Not a duplicate**. Dry runs save these marks too.
- open the pictures in an app made for comparing: [Image Compare](https://github.com/gimletlove/imagecompare) or [Identity](https://apps.gnome.org/Identity/).

Buttons have keyboard shortcuts: the bold letter in their label, and the tooltip names it too.

**Languages**: keepbest is in English and German and follows the system's language. The config file can [choose one](docs/CONFIGURATION.md#the-language).

**Over SSH**, keepbest prints the page's address and how to forward its port.

**Stopping**: *Quit* stops keepbest at any time, closing the page at its next question. Open the same folder again to go on. Once the groups are found they are saved; stopped before that, the analysis starts over. Settings that decided the groups are locked then, until you choose **Start over**.

**Dry runs** change no pictures. A finished one is saved, and you can look at it again, change decisions and carry it out later. Files that changed in the meantime are left alone. Started with `--dry-run`, keepbest can't remove anything: start it again without the option to carry the dry run out.

**After a decision**, a copy that was kept as `photo (1).jpg` is renamed to `photo.jpg`, if that was its name in the group.

## Settings

The start screen has the settings for a run:

| Setting | What it does |
|---|---|
| Stages | Everything, only identical copies, or only the visual comparison |
| Strictness | How much two pictures may differ |
| Confirm | Ask about borderline groups only, about every group, or never |
| Delete mode | The trash, a dry run, or permanent |
| Viewer | The app that opens a group's pictures |
| Rename (1) | Removes copy numbers from kept files |
| Videos, Subfolders, Folders | What is scanned |
| Cropped copies | Ask about them, or don't look for them |
| Notification | Your browser tells you when a run is finished or needs you while you do something else |

To change the defaults, see [docs/CONFIGURATION.md](docs/CONFIGURATION.md). It also says where keepbest keeps its files. How pictures are compared, which copy is kept and how to adjust that is in [docs/COMPARING.md](docs/COMPARING.md).

## From a script

```bash
keepbest ~/Pictures -r --auto --dry-run     # says what it would do
keepbest ~/Pictures -r --auto               # removes the copies
```

`--auto` never asks anything, so it decides borderline groups too. It deletes permanently only with `--permanent`, whatever the config says. `-r` includes subfolders, and `keepbest --help` lists every option. The exit codes are in [docs/INTERFACES.md](docs/INTERFACES.md#exit-codes).

## With other programs

- [media-optimizer](https://github.com/sobakah/media-optimizer) converts pictures and videos to smaller formats. If it's installed, keepbest offers it at the end of a run, for the same folders.
- [picktag](https://github.com/sobakah/picktag) sends pictures with the same tags to keepbest to compare. Copies in different folders may be there on purpose, so keepbest asks about those. picktag moves the tags of a removed copy to the kept file.

How a program of your own can start keepbest or follow its changes is described in [docs/INTERFACES.md](docs/INTERFACES.md).

## Server mode

keepbest can run on a NAS that holds your pictures, so you can open its page from your other devices at home. It's always behind a login. [docs/SERVER.md](docs/SERVER.md) explains how to set it up, also in a container.

## Limits

- An enlarged copy counts as the better one, because its resolution is higher.
- A very small watermark on a very large picture can be missed. [Adjusting the comparison](docs/COMPARING.md#adjusting-the-comparison) helps.
- A video that was converted again isn't recognised as a copy.
- Pictures with more than 300 megapixels are skipped, and named.
- Cropped copies that show less than about a third of the picture, or that were edited too, can be missed.
- Thousands of similar-looking pictures can need several GB of memory.
- The home folder itself and system folders are refused, and so is a folder another keepbest is working on. Hidden folders are skipped.
- macOS and Windows are untested.

## License

MIT, see [LICENSE](LICENSE).
