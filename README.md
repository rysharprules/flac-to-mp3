# Music Library Normaliser

A small Python command-line utility for maintaining music metadata. It automatically detects the contents of each album folder:

- **FLAC albums:** convert tracks to 320 kbps CBR MP3, normalise metadata, embed available artwork, then remove the source FLACs and loose sidecar/artwork files after every conversion in that album succeeds.
- **MP3 albums:** normalise selected ID3 metadata in place and rename each MP3 to match its normalised track number, Artist and Title. Existing embedded artwork is retained; loose album artwork is embedded into tracks that lack it, then loose image files are removed after every track succeeds. The MP3 audio is not re-encoded or deleted.

You can point it at one album folder or an artist folder containing multiple album folders. Each album is processed independently, so an artist folder can contain a mixture of FLAC and MP3 albums.

## Features

- Recursively finds album folders, processing the audio files directly inside each folder as one album.
- Detects FLAC or MP3 per album folder.
- Converts FLAC to 320 kbps constant-bitrate MP3 using FFmpeg.
- Checks existing MP3 tags and updates only managed fields that actually differ; audio data is left untouched.
- Reports each MP3 as **CHANGED** (with the fields and/or filename changed) or **UNCHANGED**, flags tracks with incomplete managed metadata, and prints an album-level completeness audit for all managed tags and artwork.
- Renames normalised MP3s to match the filename convention derived from their tags: `01 Artist - Title.mp3`.
- Names converted files using `01 Artist - Title.mp3`, for example `01 Zedd ft. Bahari - Addicted to a Memory.mp3`.
- Preserves/updates these metadata fields:
  - Album artwork (embedded in the MP3)
  - Track number, formatted as two digits (01, 02, 10) with no total count
  - Artist
  - Album Artist
  - Title
  - Album
  - Year
  - Genre
- Normalises feat, feat., featuring, ft and ft. to `ft.` in Artist. A `with` credit remains `with` (for example, `Cosmic Gate with Jaren`).
- Moves trailing featured-artist credits from Title into Artist while preserving other title qualifiers such as `(Acoustic Guitar Version)` and `(Zedd Remix)`. It avoids adding a feature again when those artists are already listed in Artist.
- Preserves multi-artist credits separated by commas or slashes rather than automatically converting them to `ft.`.
- Keeps Album Artist separate from Artist and uses Album Artist if Artist is missing.
- Supports a genre override across every processed album using `-g` or `--genre`.
- Optionally retrieves missing MP3 metadata from MusicBrainz with `--lookup`, including track order, track titles, track-level artist credits and release year.
- Handles mixed-quality albums: MusicBrainz matching can use existing track numbers, ID3 titles or filenames, and only fills missing metadata (with a conservative upgrade from album artist to a distinct track-level credit). Filename parsing recognises `Title by Artist` naming and avoids splitting on hyphens inside a title. Confident matches are previewed; plausible near-matches are offered individually for approval, with each MusicBrainz track assigned at most once.
- Uses existing album artwork before making any online request: embedded artwork in any track is reused for tracks that lack it, and a loose image in the album folder is used where available. Preferred loose image names are cover, folder, front, album and artwork.
- If a FLAC album has no embedded or loose artwork, searches MusicBrainz for the release, asks you to select the correct edition, and downloads only its front cover from the Cover Art Archive. The downloaded cover is embedded in converted MP3s.
- For MP3 normalisation with `--lookup`, preserves existing embedded artwork and unrelated ID3 frames. If no embedded or loose artwork exists, it reuses the selected MusicBrainz release or asks you to select one, then downloads only its front cover from the Cover Art Archive.
- Online artwork retrieval is a fallback, not a requirement: if no matching release or front cover is available, processing continues and reports missing artwork. Loose image files are removed only after every track in the album has normalised or converted successfully.
- Never overwrites an existing MP3 during FLAC conversion.
- Skips an album folder containing both FLAC and MP3 files rather than guessing what to do.

## Requirements

- Python 3.10 or newer
- Python package: Mutagen
- FFmpeg on your system PATH if you are processing any FLAC albums

## Installation (Windows)

1. Install Python 3.10 or newer if it is not already installed.
2. Install FFmpeg and add its bin directory to your Windows PATH (only needed for FLAC conversion).
3. Download or clone this repository.
4. Open a terminal in the repository directory and install the Python dependency:

       py -m pip install -r requirements.txt

5. Check FFmpeg is available if you plan to convert FLAC:

       ffmpeg -version

## Usage

Run from the current album or artist directory (the current directory is the default):

    py "C:\projects\flac-to-mp3\flac_to_mp3.py"

Or specify a directory explicitly:

    py C:\projects\flac-to-mp3\flac_to_mp3.py "D:\Music\Artist\Album"

Process an entire artist folder containing album subfolders:

    py flac_to_mp3.py "D:\Music\Cosmic Gate"

Override the genre for every processed track:

    py flac_to_mp3.py "D:\Music\Cosmic Gate" -g Electronic
    py flac_to_mp3.py "D:\Music\Cosmic Gate" --genre Electronic

Look up missing metadata for an MP3 album using MusicBrainz, preview the track matches, confirm the selected release, then normalise:

    py flac_to_mp3.py --lookup

The album folder must be named `Artist - Album` (for example, `Twiztid - Freek Show`). Before making any network request, the script checks for missing embedded title, artist, album artist, album, track number or year tags. If all are present, it skips MusicBrainz entirely and continues normalisation. MusicBrainz release candidates are displayed with year, country, format and track count. Select the correct edition, review the proposed track matches, and confirm before any metadata is written. Track matching uses existing track numbers and titles where available, falling back to filenames for title-only files. Filename parsing handles `Title by Artist` conventions without splitting on hyphens inside parenthetical titles. Confident matches are previewed together; lower-confidence candidates are shown as suggestions and require individual approval. A release track cannot be assigned to more than one file. MusicBrainz is not used to set or override Genre; your `-g` / `--genre` value remains authoritative, and without an override the existing genre is preserved. Unmatched tracks are reported and left untouched by the lookup. If lookup is cancelled or fails, the normalisation and artwork cleanup stages do not run. MusicBrainz requests use an identifying User-Agent and are spaced to respect its one-request-per-second limit.

When artwork is missing during FLAC conversion, the script searches MusicBrainz using the album folder name (`Artist - Album`), displays matching editions and asks you to select one. It then requests only the front cover from the Cover Art Archive (500px thumbnail). During MP3 normalisation with `--lookup`, the selected MusicBrainz release is reused for artwork; if metadata was already complete and no release was selected, it performs a separate release selection only when artwork is missing. No image URLs need to be copied manually. Existing embedded or loose artwork takes precedence, and processing continues without downloaded artwork if the archive has no front cover.

Preview what would be processed without changing anything (also works from the current directory):

    py flac_to_mp3.py "D:\Music\Cosmic Gate" --dry-run

Without a genre override, each track keeps its existing genre. Paths containing spaces should be enclosed in quotes.

## Album detection and safety

Each directory containing MP3 or FLAC files directly is treated as an album folder. Files in nested directories are handled as separate album folders.

- A folder containing FLAC files is treated as a conversion job.
- A folder containing MP3 files is treated as an in-place normalisation job.
- A folder containing both FLAC and MP3 files is skipped and reported.
- Folders without MP3 or FLAC files are ignored.
- Each album is processed independently. A failure in one album does not stop other albums from being processed.

For a FLAC album, the original FLACs and loose sidecar/artwork files are removed only after every FLAC in that album has converted and passed verification. If any conversion in that album fails, all its original FLACs and sidecar/artwork files remain; any MP3s that converted successfully are kept.

For an MP3 album, the utility compares the selected ID3 metadata fields with their normalised values and writes tags only when at least one managed field differs. Each track is reported as **CHANGED** (listing the metadata fields and/or filename changed) or **UNCHANGED**. The audio is not re-encoded. Each MP3 is renamed to match its normalised track number, Artist and Title tags. If the intended filename is already occupied by another file, that track is left unchanged and reported as a failure. Existing embedded artwork and unrelated ID3 frames are retained. Where a track has no embedded artwork, a loose album image is embedded first. Loose image files are deleted only after every MP3 in the album has normalised successfully; if any track fails, image cleanup is skipped.

The FLAC cleanup applies only to files directly inside that album folder, not to sibling or nested album folders. Loose image files can be embedded as artwork during FLAC conversion before cleanup.

**Important:** FLAC conversion and cleanup are destructive to the source FLACs after successful conversion. Test on a copied album first. The `--dry-run` option is recommended before processing an artist folder.

## Metadata notes

FLAC Vorbis comments and MP3 ID3 tags use different formats. The utility deliberately manages the fields listed above. Track values such as `1/12` are stored as `01`; the total track count is removed. The Artist field is normalised; Album Artist is not changed. For converted FLACs, output filenames are built from track number, Artist (falling back to Album Artist if Artist is missing), and cleaned Title. Characters that Windows does not allow in filenames are replaced with underscores.

Online lookup is optional and uses MusicBrainz as the primary source. It does not invent featured artists: track-level credits come from the selected MusicBrainz release. If no suitable release or confident track match is available, use manual tagging and run normalisation without `--lookup`.

## License

No license specified yet.
