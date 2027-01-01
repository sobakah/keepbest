# How keepbest compares

For people who want to know why two files were grouped, or want to adjust it.

keepbest works in three stages. **Stages** on the start screen, or `--stages`, chooses which ones run.

## Stage 1: identical files

Files with exactly the same content, pictures and videos alike. Only files of the same size are read.

## Stage 2: remuxed videos

Videos with the same codec, resolution and length are read in full and their video streams compared. Nothing is decoded. A video converted to another codec, size or quality is not a duplicate.

The other tracks (sound, subtitles, data) are compared too:

| Tracks | What happens |
|---|---|
| All identical, in the same order | Handled like identical files |
| One copy holds every track of the others, in their order | You are asked, and that copy is recommended |
| All there, but the files play differently: turned, with the sound earlier or later, or starting with another sound track | You are asked: one of them may be corrected |
| The same tracks in another order | You are asked: a player would start with another language |
| Each copy has something the others lack | You are asked, and the copy with the most tracks is recommended |

Without questions (`--auto`, or **Confirm** set to *never*), only the first two are handled. The others are left alone, so no track and no correction is lost.

## Stage 3: visually identical pictures

1. A quick fingerprint finds pairs that might match.
2. Both pictures are made the same size, at most 512 pixels, and cut into squares of 8×8 pixels.
3. The score is the difference in the square that differs most, from 0 (identical) to 255.

One changed spot, such as a date stamp, is therefore enough to keep two pictures apart. Every picture is compared with the one that is kept, never with another copy in between.

Some files are special:

- Pictures whose shape differs by more than 2% are only compared as [cropped copies](#cropped-copies).
- Animated pictures take part only in stage 1.
- Files that hold several pictures (MPO from some cameras, TIFF with several pages) are compared by their first one. They may be kept, but are never removed for another file.
- Of transparent pictures, the shape counts too: two white icons on a transparent background are different pictures. A transparent picture still matches its copy on white, such as a JPEG, unless nothing of it can be seen there.
- Greyscale pictures with 16 bits are compared on one brightness scale. A dark one matches its 8-bit copy, but not a brighter version of itself.

### Cropped copies

After that, keepbest looks for pictures that show a part of another one. It compares parts of different shapes and sizes of every picture with all the others, moves the best ones until they fit, and scores the pixels as above.

- You are always asked about them, and the picture that shows more is recommended. The page says how much of it the crop shows.
- If only a narrow edge is missing (up to a tenth of the picture), the better picture is recommended: clearly more pixels for the same part, a lossless or preferred format, or clearly less compression. If they are alike in all of these, it's the one that shows more.
- With `--auto`, or **Confirm** set to *never*, they aren't looked for.
- Crops down to about a third of the picture's area are found.
- The score may exceed the limit by 12. This also finds copies that were sharpened or compressed too much to count as identical.
- Pictures with transparency, 16-bit greyscale and files with several pictures are left out, and so are pictures that show hardly anything, such as plain sky: they would fit in many places.
- A picture can be in a normal group and in one of these. The normal one comes first.

Looking takes a few seconds for some thousand pictures, and minutes for tens of thousands. The setting **Cropped copies**, or `similar_copies` in the config file, switches it off.

## Which copy is kept

The first difference decides:

1. the higher resolution
2. lossless over lossy or unknown
3. the preferred format: JPEG XL, WebP, AVIF, PNG and TIFF, JPEG, GIF, BMP
4. a name without a copy number such as "(1)"
5. less compression
6. the older file

For identical files, only the copy number and the age count.

keepbest can't tell whether a JPEG XL file is lossless. A lossless original of the same size is therefore kept instead. If your JPEG XL files are lossless, set `prefer_jxl` to `true`. TIFF counts as lossless unless it is JPEG- or WebP-compressed.

**Copy numbers**: `photo (1).jpg` becomes `photo.jpg` only if another file of the group had that base name and the name is free. `Holiday (12).jpg` in a numbered series keeps its name.

## "Not duplicates"

A mark separates two pictures, not a whole group: the others are still compared with each other. It stops applying when one of the two files changes.

Marks are in `.keepbest_ignore.json` in the scanned folder. `--no-ignore` shows marked pairs again for one run, and deleting the file forgets them all.

## Adjusting the comparison

Try any change with a dry run first. These keys go into the [config file](CONFIGURATION.md):

| Key | Default | Higher | Lower |
|---|---|---|---|
| `max_pixel_diff` | from `strictness` | Finds heavily compressed copies; small edits may slip through | Safer; heavily compressed copies stay |
| `uncertain_ratio` | 0.8 | Fewer questions (1: none) | More questions (0: always) |
| `compare_size` | 512 | Notices smaller watermarks; slower | Faster; small differences blur away |
| `max_aspect_diff` | 0.02 | Slightly cropped copies count as the same picture | Below 0.01, small resized copies can be missed |
| `hash_max_distance` | 28 | More pairs are compared; slower, never less accurate | Faster; real copies can be missed |

- `strictness` sets the highest score that still counts as the same picture: `strict` 12, `normal` 20, `loose` 28. A number in `max_pixel_diff` replaces it.
- `uncertain_ratio` is the share of that limit above which a match is borderline: with `normal`, above 16.
- `hash_size` belongs to the fingerprint. Leave it at 8.

| Problem | Try |
|---|---|
| Different pictures are grouped | `strictness` `strict`, or `compare_size` 768 |
| Obvious copies are missed | `strictness` `loose`, or `hash_max_distance` 36 |
| Too many questions | `uncertain_ratio` 0.9 |
