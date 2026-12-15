#!/usr/bin/env python3
"""Convert a music directory's FLAC files to tagged 320 kbps MP3 files."""

from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
from pathlib import Path

from mutagen.flac import FLAC
from mutagen.id3 import APIC, TALB, TCON, TIT2, TPE1, TPE2, TRCK, TDRC, ID3
from mutagen.mp3 import MP3

AUDIO_BITRATE = "320k"
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".tif", ".tiff"}
SIDECAR_EXTENSIONS = {".cue", ".nfo", ".info", ".m3u", ".m3u8"}
COVER_NAMES = ("cover", "folder", "front", "album", "artwork")


def first_tag(tags, *names):
    for name in names:
        values = tags.get(name)
        if values:
            value = values[0] if isinstance(values, (list, tuple)) else values
            if str(value).strip():
                return str(value).strip()
    return ""


def normalise_artist(value: str) -> str:
    value = re.sub(r"\s*\b(?:featuring|feat\.?|ft\.?)\s*", " ft. ", value, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", value).strip()


def track_number(value: str) -> str:
    match = re.match(r"\s*(\d+)", value or "")
    return f"{int(match.group(1)):02d}" if match else ""


def year_value(value: str) -> str:
    match = re.search(r"\b(\d{4})\b", value or "")
    return match.group(1) if match else ""


def artist_and_title(tags) -> tuple[str, str]:
    """Move a trailing featured-artist credit from Title into Artist."""
    artist_values = tags.get("artist", [])
    if isinstance(artist_values, str):
        artist_values = [artist_values]
    artist = " ft. ".join(str(value).strip() for value in artist_values if str(value).strip())
    album_artist = first_tag(tags, "albumartist", "album artist", "album_artist")
    artist = normalise_artist(artist) or album_artist
    title = first_tag(tags, "title")

    # Remove only the featured-artist parenthetical, preserving later title
    # qualifiers such as (Acoustic Guitar Version) or (Zedd Remix).
    match = re.search(
        r"\s*[\(\[]\s*((?:featuring|feat\.?|ft\.?)|with)\s+([^\)\]]+?)\s*[\)\]]",
        title,
        flags=re.IGNORECASE,
    )
    if match:
        connector = match.group(1).lower()
        featured = match.group(2).strip()
        title = (title[:match.start()] + title[match.end():]).strip()
        if featured and featured.casefold() not in artist.casefold():
            separator = " with " if connector == "with" else " ft. "
            artist = f"{artist}{separator}{featured}" if artist else featured
    else:
        # Also accept an unbracketed feature credit at the very end.
        match = re.search(
            r"\s+((?:featuring|feat\.?|ft\.?)|with)\s+(.+?)\s*$",
            title,
            flags=re.IGNORECASE,
        )
        if match:
            connector = match.group(1).lower()
            featured = match.group(2).strip()
            title = title[:match.start()].rstrip(" -–—")
            if featured and featured.casefold() not in artist.casefold():
                separator = " with " if connector == "with" else " ft. "
                artist = f"{artist}{separator}{featured}" if artist else featured

    return normalise_artist(artist), title


def find_external_cover(directory: Path) -> Path | None:
    candidates = [
        p for p in directory.iterdir()
        if p.is_file() and p.suffix.lower() in IMAGE_EXTENSIONS
    ]
    if not candidates:
        return None

    def rank(path: Path):
        stem = path.stem.lower()
        preferred = next((i for i, name in enumerate(COVER_NAMES) if stem == name), len(COVER_NAMES))
        return preferred, -path.stat().st_size, path.name.lower()

    return sorted(candidates, key=rank)[0]


def get_cover(audio: FLAC, directory: Path):
    if audio.pictures:
        picture = audio.pictures[0]
        return picture.data, picture.mime or "image/jpeg"

    external = find_external_cover(directory)
    if external:
        mime_by_ext = {
            ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
            ".webp": "image/webp", ".gif": "image/gif", ".bmp": "image/bmp",
            ".tif": "image/tiff", ".tiff": "image/tiff",
        }
        return external.read_bytes(), mime_by_ext.get(external.suffix.lower(), "application/octet-stream")
    return None



def safe_filename_component(value: str) -> str:
    """Make a metadata value safe for a Windows filename."""
    value = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", value)
    value = re.sub(r"\s+", " ", value).strip().rstrip(".")
    return value or "Unknown"


def output_filename(audio: FLAC, source: Path) -> str:
    """Build the filename using the convention: 01 Artist - Title.mp3."""
    tags = audio.tags or {}
    track = track_number(first_tag(tags, "tracknumber", "track_number", "track"))
    artist, title = artist_and_title(tags)

    parts = []
    if track:
        parts.append(track)
    if artist:
        parts.append(safe_filename_component(artist))
    if title:
        title_part = safe_filename_component(title)
        if artist:
            parts[-1] = parts[-1] + " - " + title_part
        else:
            parts.append(title_part)
    if not parts:
        return source.stem + ".mp3"
    return " ".join(parts) + ".mp3"

def write_metadata(destination: Path, audio: FLAC, genre_override: str | None = None) -> bool:
    tags = ID3()
    source_tags = audio.tags or {}

    album = first_tag(source_tags, "album")
    album_artist = first_tag(source_tags, "albumartist", "album artist", "album_artist")

    artist, title = artist_and_title(source_tags)

    track = track_number(first_tag(source_tags, "tracknumber", "track_number", "track"))
    year = year_value(first_tag(source_tags, "date", "year", "originaldate", "original_date"))
    genre = genre_override if genre_override is not None else first_tag(source_tags, "genre")

    if title:
        tags.add(TIT2(encoding=3, text=title))
    if album:
        tags.add(TALB(encoding=3, text=album))
    if artist:
        tags.add(TPE1(encoding=3, text=artist))
    if album_artist:
        tags.add(TPE2(encoding=3, text=album_artist))
    if track:
        tags.add(TRCK(encoding=3, text=track))
    if year:
        tags.add(TDRC(encoding=3, text=year))
    if genre:
        tags.add(TCON(encoding=3, text=genre))

    cover = get_cover(audio, destination.parent)
    if cover:
        data, mime = cover
        tags.add(APIC(encoding=3, mime=mime, type=3, desc="Cover", data=data))

    tags.save(destination, v2_version=3)
    return cover is not None


def convert_one(source: Path, ffmpeg: str, genre_override: str | None = None) -> tuple[Path, bool, str]:
    audio = FLAC(source)
    if audio.info.length <= 0:
        raise RuntimeError("FLAC has no readable audio duration")

    destination = source.with_name(output_filename(audio, source))
    if destination.exists():
        raise RuntimeError(f"Output already exists; leaving source untouched: {destination.name}")

    temporary = destination.with_name(destination.stem + ".converting.mp3")
    try:
        command = [
            ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
            "-i", str(source), "-map", "0:a:0", "-vn",
            "-c:a", "libmp3lame", "-b:a", AUDIO_BITRATE,
            "-map_metadata", "-1", str(temporary),
        ]
        result = subprocess.run(command, capture_output=True, text=True)
        if result.returncode != 0:
            raise RuntimeError(result.stderr.strip() or "FFmpeg conversion failed")

        cover_available = write_metadata(temporary, audio, genre_override)
        converted = MP3(temporary, ID3=ID3)
        if not converted.info or converted.info.length <= 0:
            raise RuntimeError("Converted MP3 failed audio verification")
        if not converted.tags:
            raise RuntimeError("Converted MP3 has no ID3 metadata")
        if cover_available and not converted.tags.getall("APIC"):
            raise RuntimeError("Cover art was selected but is missing from the converted MP3")

        temporary.replace(destination)
        source_genre = genre_override if genre_override is not None else first_tag(audio.tags or {}, "genre")
        return destination, cover_available, source_genre or "Not set"
    finally:
        if temporary.exists():
            temporary.unlink()


def cleanup_sidecars(root: Path) -> list[Path]:
    removed = []
    for path in root.rglob("*"):
        if path.is_file() and (
            path.suffix.lower() in SIDECAR_EXTENSIONS
            or path.suffix.lower() in IMAGE_EXTENSIONS
        ):
            path.unlink()
            removed.append(path)
    return removed


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Recursively convert FLAC files to 320 kbps MP3, normalise tags, "
                    "then remove source and sidecar files."
    )
    parser.add_argument("directory", type=Path, help="Directory to process recursively")
    parser.add_argument("-g", "--genre", help="Override the genre tag for every converted track")
    args = parser.parse_args()

    root = args.directory.expanduser().resolve()
    if not root.is_dir():
        parser.error(f"Not a directory: {root}")

    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        print("Error: FFmpeg was not found. Install FFmpeg and add it to PATH.", file=sys.stderr)
        return 2

    sources = sorted(p for p in root.rglob("*") if p.is_file() and p.suffix.lower() == ".flac")
    if not sources:
        print(f"No FLAC files found under: {root}")
        print("No files were removed.")
        return 0

    print(f"Found {len(sources)} FLAC file(s). Encoding at {AUDIO_BITRATE} CBR.")
    converted = []
    failures = []

    for index, source in enumerate(sources, start=1):
        print(f"[{index}/{len(sources)}] {source.relative_to(root)}")
        try:
            output, cover_available, genre = convert_one(source, ffmpeg, args.genre)
            converted.append((source, output, cover_available, genre))
            print(f"  Created: {output.name} | Cover art: {cover_available} | Genre: {genre}")
        except Exception as exc:
            failures.append((source, str(exc)))
            print(f"  FAILED: {exc}", file=sys.stderr)

    if failures:
        print("\nOne or more conversions failed. No FLAC, cue, playlist, info, or image files were deleted.")
        print("Successful MP3 conversions have been kept; failed source FLAC files remain.")
        return 1

    for source, _, _, _ in converted:
        source.unlink()

    removed_sidecars = cleanup_sidecars(root)
    print(f"\nSuccessfully converted and verified {len(converted)} file(s).")
    print(f"Deleted {len(converted)} original FLAC file(s).")
    print(f"Removed {len(removed_sidecars)} sidecar/image file(s).")
    cover_count = sum(1 for _, _, has_cover, _ in converted if has_cover)
    genres = sorted({genre for _, _, _, genre in converted}, key=str.casefold)
    all_have_cover = cover_count == len(converted)
    print(f"Cover art available: {cover_count}/{len(converted)} track(s) (true for all: {all_have_cover}).")
    print("Genre: " + "; ".join(genres))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
