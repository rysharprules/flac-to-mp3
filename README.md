# FLAC to MP3

A small Python command-line utility that recursively converts FLAC music files to **320 kbps CBR MP3**, carries across selected tags and album artwork, and removes the original FLAC and unwanted sidecar/image files after successful conversion.

## Features

- Recursively scans the selected directory and its subdirectories.
- Names output files using `01 Artist - Title.mp3`, for example `01 Zedd ft. Bahari - Addicted to a Memory.mp3`.
- Moves featured-artist credits such as `(feat. Bahari)` and `(with Jaren)` from the Title tag into the Artist tag, while preserving other title qualifiers such as `(Acoustic Guitar Version)` and `(Zedd Remix)`.
- Converts FLAC audio to 320 kbps constant-bitrate MP3 using FFmpeg.
- Preserves these tags:
  - Album artwork (embedded in the MP3)
  - Track number, formatted as two digits (01, 02, 10) with no total count
  - Artist
  - Album Artist
  - Title
  - Album
  - Year
  - Genre
- Normalises feat, feat., featuring, ft and ft. to `ft.` in the Artist field. A `with` credit remains `with` (for example, `Cosmic Gate with Jaren`). Parenthesised or trailing credits are moved out of Title. Other parenthesised title qualifiers, including acoustic versions and remixes, are retained.
- Keeps Album Artist separate from Artist.
- Uses embedded FLAC artwork first; if none exists, it looks for an image file in the same album folder. Preferred image names are cover, folder, front, album and artwork.
- Verifies the generated MP3 before publishing it.
- Deletes source FLAC files and unwanted sidecar/image files only if every FLAC conversion succeeds.
- Never overwrites an existing MP3. If an output filename already exists, that conversion is treated as a failure and cleanup is skipped.

## Requirements

- Python 3.10 or newer
- FFmpeg, with ffmpeg available on your system PATH
- Python package: Mutagen

## Installation (Windows)

1. Install Python 3.10 or newer if it is not already installed.
2. Install FFmpeg and add its bin directory to your Windows PATH.
3. Download or clone this repository.
4. Open a terminal in the repository directory and install the Python dependency:

       py -m pip install -r requirements.txt

5. Check that FFmpeg is available:

       ffmpeg -version

## Usage

Pass the directory you want to process as an argument:

    py flac_to_mp3.py "D:\Music\Artist\Album"

The directory is scanned recursively, so you can also point it at your whole music library:

    py flac_to_mp3.py "D:\Music"

Override the genre for every converted track with `-g` or `--genre`:

    py flac_to_mp3.py "D:\\Music\\Cosmic Gate" -g Electronic
    py flac_to_mp3.py "D:\\Music\\Cosmic Gate" --genre Electronic

Without this option, each track keeps its existing genre. The completion summary reports how many converted tracks have embedded cover art and the genre value(s) written.

Paths containing spaces should be enclosed in quotes.

## What gets removed?

After **all** FLAC files have converted and passed verification, the program deletes:

- The original .flac files.
- .cue, .nfo, .info, .m3u and .m3u8 files.
- Image files with .jpg, .jpeg, .png, .webp, .gif, .bmp, .tif and .tiff extensions.

Image files in an album folder can be used as the MP3's embedded artwork before they are removed. Embedded FLAC artwork takes priority over separate image files.

If there are no FLAC files, nothing is deleted. If any conversion fails, no original FLAC files or sidecar/image files are deleted. MP3s that converted successfully are retained, and failed FLAC files remain for investigation.

## Metadata notes

FLAC Vorbis comments and MP3 ID3 tags use different formats. The utility deliberately writes only the fields listed above rather than copying every source tag. Track numbers such as 1/12 are stored as 01. The Artist field is normalised; Album Artist is not changed. Output filenames are built from the track number, Artist (falling back to Album Artist if Artist is missing), and cleaned Title. A trailing feature credit in Title is moved into Artist before both tags and the filename are written. Characters that Windows does not allow in filenames are replaced with underscores.

If a FLAC has multiple Artist values, they are joined using ft. The utility does not look up missing metadata online or invent featured artists.

## License

No license specified yet.
