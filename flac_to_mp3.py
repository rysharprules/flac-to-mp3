#!/usr/bin/env python3
"""Convert FLAC albums and normalise existing MP3 album metadata."""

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

from musicbrainz_lookup import download_front_cover, lookup_album, select_release_for_artwork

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


def artist_already_credits(artist: str, featured: str) -> bool:
    """Return True when every artist named in a title credit is already in Artist."""
    def names(value: str) -> set[str]:
        value = re.sub(r"\b(?:featuring|feat\.?|ft\.?|with)\b", ",", value, flags=re.IGNORECASE)
        return {
            re.sub(r"\s+", " ", name).strip(" .")
            for name in re.split(r"[,/&]+|\s+and\s+", value, flags=re.IGNORECASE)
            if name.strip(" .")
        }

    existing = {name.casefold() for name in names(artist)}
    credited = {name.casefold() for name in names(featured)}
    return bool(credited) and credited.issubset(existing)


def artist_and_title(tags) -> tuple[str, str]:
    """Move a trailing featured-artist credit from Title into Artist."""
    artist_values = tags.get("artist", [])
    if isinstance(artist_values, str):
        artist_values = [artist_values]
    artist = ", ".join(str(value).strip() for value in artist_values if str(value).strip())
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
        if featured and not artist_already_credits(artist, featured):
            separator = " with " if connector == "with" else " ft. "
            artist = f"{artist}{separator}{featured}" if artist else featured
    else:
        # Also accept an unbracketed feature credit at the very end.
        match = re.search(
            r"\s+(featuring|feat\.?|ft\.?)\s+(.+?)\s*$",
            title,
            flags=re.IGNORECASE,
        )
        if match:
            connector = match.group(1).lower()
            featured = match.group(2).strip()
            title = title[:match.start()].rstrip(" -–—")
            if featured and not artist_already_credits(artist, featured):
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


def get_cover(audio: FLAC, directory: Path, fallback_cover: tuple[bytes, str] | None = None):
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
    return fallback_cover



def safe_filename_component(value: str) -> str:
    """Make a metadata value safe for a Windows filename."""
    value = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", value)
    value = re.sub(r"\s+", " ", value).strip().rstrip(".")
    return value or "Unknown"


def output_filename_from_values(values, source: Path) -> str:
    """Build the consistent filename: 01 Artist - Title.mp3."""
    track = track_number(first_tag(values, "tracknumber", "track_number", "track"))
    artist, title = artist_and_title(values)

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


def output_filename(audio: FLAC, source: Path) -> str:
    return output_filename_from_values(audio.tags or {}, source)

def write_metadata(destination: Path, audio: FLAC, genre_override: str | None = None, fallback_cover: tuple[bytes, str] | None = None) -> bool:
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

    cover = get_cover(audio, destination.parent, fallback_cover)
    if cover:
        data, mime = cover
        tags.add(APIC(encoding=3, mime=mime, type=3, desc="Cover", data=data))

    tags.save(destination, v2_version=3)
    return cover is not None


def convert_one(source: Path, ffmpeg: str, genre_override: str | None = None, fallback_cover: tuple[bytes, str] | None = None) -> tuple[Path, bool, str]:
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

        cover_available = write_metadata(temporary, audio, genre_override, fallback_cover)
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



def id3_text(tags: ID3, frame_id: str, separator: str = " ") -> str:
    frame = tags.get(frame_id)
    if not frame:
        return ""
    values = getattr(frame, "text", [])
    if isinstance(values, str):
        values = [values]
    return separator.join(str(value).strip() for value in values if str(value).strip())


def normalise_mp3(source: Path, genre_override: str | None = None, fallback_cover: tuple[bytes, str] | None = None) -> tuple[bool, str, str, list[str]]:
    """Normalise selected ID3 fields and rename the MP3 to match its tags."""
    audio = MP3(source, ID3=ID3)
    if not audio.info or audio.info.length <= 0:
        raise RuntimeError("MP3 has no readable audio duration")

    if audio.tags is None:
        audio.add_tags()
    tags = audio.tags

    source_values = {
        "artist": id3_text(tags, "TPE1", ", "),
        "albumartist": id3_text(tags, "TPE2"),
        "title": id3_text(tags, "TIT2"),
        "album": id3_text(tags, "TALB"),
        "tracknumber": id3_text(tags, "TRCK"),
        "date": id3_text(tags, "TDRC"),
        "genre": id3_text(tags, "TCON"),
    }
    artist, title = artist_and_title(source_values)
    track = track_number(source_values["tracknumber"])
    year = year_value(source_values["date"])
    genre = genre_override if genre_override is not None else source_values["genre"]

    # Determine the final name before modifying anything, so collisions are safe.
    normalised_values = dict(source_values)
    normalised_values["artist"] = artist
    normalised_values["title"] = title
    normalised_values["tracknumber"] = track
    target = source.with_name(output_filename_from_values(normalised_values, source))
    same_file = target.exists() and target.samefile(source)
    if target.exists() and not same_file:
        raise RuntimeError(f"Target filename already exists; leaving file unchanged: {target.name}")

    # Compare desired values with the existing tags first. Only write ID3 data
    # when a managed field actually differs; preserve APIC and unrelated frames.
    desired_frames = {
        "TIT2": title,
        "TALB": source_values["album"],
        "TPE1": artist,
        "TPE2": source_values["albumartist"],
        "TRCK": track,
        "TDRC": year,
        "TCON": genre,
    }
    changed_fields = []
    field_names = {
        "TIT2": "Title", "TALB": "Album", "TPE1": "Artist",
        "TPE2": "Album Artist", "TRCK": "Track", "TDRC": "Year",
        "TCON": "Genre",
    }
    for frame_id, desired in desired_frames.items():
        current = id3_text(tags, frame_id)
        if current != desired:
            changed_fields.append(field_names[frame_id])

    # If the album has loose artwork, embed it in tracks that do not
    # already contain APIC art before the album-level image cleanup.
    if not tags.getall("APIC"):
        external_cover = find_external_cover(source.parent)
        if external_cover:
            mime_by_ext = {
                ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
                ".webp": "image/webp", ".gif": "image/gif", ".bmp": "image/bmp",
                ".tif": "image/tiff", ".tiff": "image/tiff",
            }
            tags.add(APIC(
                encoding=3,
                mime=mime_by_ext.get(external_cover.suffix.lower(), "application/octet-stream"),
                type=3,
                desc="Cover",
                data=external_cover.read_bytes(),
            ))
            changed_fields.append("Artwork")
        elif fallback_cover:
            data, mime = fallback_cover
            tags.add(APIC(encoding=3, mime=mime, type=3, desc="Cover", data=data))
            changed_fields.append("Artwork")

    if changed_fields:
        frame_types = {
            "TIT2": TIT2, "TALB": TALB, "TPE1": TPE1, "TPE2": TPE2,
            "TRCK": TRCK, "TDRC": TDRC, "TCON": TCON,
        }
        for frame_id, desired in desired_frames.items():
            tags.delall(frame_id)
            if desired:
                tags.add(frame_types[frame_id](encoding=3, text=desired))
        tags.save(source, v2_version=3)
        verified = MP3(source, ID3=ID3)
        if not verified.tags:
            raise RuntimeError("MP3 metadata could not be verified after saving")
    else:
        verified = audio

    if target != source:
        if same_file:
            # Windows treats case-only filename changes as the same path.
            temporary_name = source.with_name(source.name + ".renaming")
            source.rename(temporary_name)
            try:
                temporary_name.rename(target)
            except Exception:
                temporary_name.rename(source)
                raise
        else:
            source.rename(target)

    return bool(verified.tags and verified.tags.getall("APIC")), genre or "Not set", target.name, changed_fields


def album_directories(root: Path) -> list[Path]:
    """Return directories containing audio files directly, not nested album files."""
    directories = [root]
    directories.extend(path for path in root.rglob("*") if path.is_dir())
    supported = []
    for directory in directories:
        if any(
            path.is_file() and path.suffix.lower() in {".flac", ".mp3"}
            for path in directory.iterdir()
        ):
            supported.append(directory)
    return supported


def cleanup_images(album: Path) -> list[Path]:
    """Remove loose artwork from this album folder only."""
    removed = []
    for path in album.iterdir():
        if path.is_file() and path.suffix.lower() in IMAGE_EXTENSIONS:
            path.unlink()
            removed.append(path)
    return removed


def cleanup_sidecars(album: Path) -> list[Path]:
    """Remove sidecars and loose artwork from this album folder only."""
    removed = []
    for path in album.iterdir():
        if path.is_file() and (
            path.suffix.lower() in SIDECAR_EXTENSIONS
            or path.suffix.lower() in IMAGE_EXTENSIONS
        ):
            path.unlink()
            removed.append(path)
    return removed


def process_album(
    album: Path,
    root: Path,
    ffmpeg: str | None,
    genre_override: str | None,
    dry_run: bool,
    lookup: bool = False,
) -> dict:
    flacs = sorted(p for p in album.iterdir() if p.is_file() and p.suffix.lower() == ".flac")
    mp3s = sorted(p for p in album.iterdir() if p.is_file() and p.suffix.lower() == ".mp3")
    relative = album.relative_to(root) if album != root else Path(".")

    if flacs and mp3s:
        print(f"  SKIPPED {relative}: contains both FLAC and MP3 files.")
        return {"status": "skipped", "album": relative, "reason": "mixed FLAC/MP3"}
    if not flacs and not mp3s:
        return {"status": "skipped", "album": relative, "reason": "no supported audio"}

    mode = "convert FLAC" if flacs else "normalise MP3"
    tracks = flacs if flacs else mp3s
    print(f"\n{relative} — {mode} ({len(tracks)} track(s))")

    if dry_run:
        for track in tracks:
            print(f"  WOULD PROCESS: {track.name}")
        if flacs:
            print("  WOULD remove original FLACs and album sidecars/artwork after all conversions succeed.")
        else:
            print("  WOULD embed available loose artwork where needed, then remove loose image files after all tracks succeed.")
        return {"status": "dry-run", "album": relative, "count": len(tracks)}

    if flacs:
        if not ffmpeg:
            return {"status": "failed", "album": relative, "reason": "FFmpeg not found"}

        # Only search MusicBrainz when no FLAC contains embedded artwork and
        # the album folder has no loose image to use as its front cover.
        fallback_cover = None
        for path in flacs:
            pictures = FLAC(path).pictures
            if pictures:
                picture = pictures[0]
                fallback_cover = (picture.data, picture.mime or "image/jpeg")
                break
        has_loose_cover = find_external_cover(album) is not None
        if fallback_cover is None and not has_loose_cover:
            try:
                selected_release = select_release_for_artwork(album)
                if selected_release:
                    fallback_cover = download_front_cover(selected_release["id"])
            except Exception as exc:
                print(f"  Artwork lookup unavailable: {exc}")
                print("  Continuing conversion without downloaded artwork.")

        converted = []
        failures = []
        for source in flacs:
            try:
                output, cover, genre = convert_one(source, ffmpeg, genre_override, fallback_cover)
                converted.append((source, output, cover, genre))
                print(f"  Created: {output.name} | Cover art: {cover} | Genre: {genre}")
            except Exception as exc:
                failures.append((source, str(exc)))
                print(f"  FAILED: {source.name}: {exc}", file=sys.stderr)

        if failures:
            print("  Album cleanup skipped; all original FLACs and sidecars/artwork remain.")
            return {"status": "failed", "album": relative, "reason": f"{len(failures)} conversion(s) failed"}

        for source, _, _, _ in converted:
            source.unlink()
        removed = cleanup_sidecars(album)
        cover_count = sum(1 for _, _, cover, _ in converted if cover)
        genres = sorted({genre for _, _, _, genre in converted}, key=str.casefold)
        print(f"  SUCCESS: {len(converted)} converted; removed {len(removed)} sidecar/image file(s).")
        print(f"  Cover art: {cover_count}/{len(converted)} track(s). Genre: {'; '.join(genres)}")
        return {"status": "converted", "album": relative, "count": len(converted),
                "cover_count": cover_count, "genres": genres}

    selected_release_id = None
    if lookup:
        try:
            lookup_applied, selected_release_id = lookup_album(album, mp3s)
        except Exception as exc:
            print(f"  MusicBrainz lookup failed: {exc}", file=sys.stderr)
            return {"status": "failed", "album": relative, "reason": f"MusicBrainz lookup failed: {exc}"}
        if not lookup_applied:
            print("  Lookup was not applied. No normalisation or cleanup performed.")
            return {"status": "lookup-cancelled", "album": relative}

    fallback_cover = None
    if lookup:
        for path in mp3s:
            audio = MP3(path, ID3=ID3)
            pictures = audio.tags.getall("APIC") if audio.tags else []
            if pictures:
                fallback_cover = (pictures[0].data, pictures[0].mime or "image/jpeg")
                break
        has_loose_cover = find_external_cover(album) is not None
        if fallback_cover is None and not has_loose_cover:
            try:
                if not selected_release_id:
                    selected_release = select_release_for_artwork(album)
                    selected_release_id = selected_release["id"] if selected_release else None
                if selected_release_id:
                    fallback_cover = download_front_cover(selected_release_id)
            except Exception as exc:
                print(f"  Artwork lookup unavailable: {exc}")
                print("  Continuing normalisation without downloaded artwork.")

    failures = []
    cover_count = 0
    changed_count = 0
    unchanged_count = 0
    genres = set()
    completeness = {"Title": 0, "Artist": 0, "Album Artist": 0, "Album": 0, "Track": 0, "Year": 0, "Genre": 0, "Artwork": 0}
    for source in mp3s:
        try:
            cover, genre, final_name, changed_fields = normalise_mp3(source, genre_override, fallback_cover)
            cover_count += int(cover)
            genres.add(genre)
            final_path = source.with_name(final_name)
            verified = MP3(final_path, ID3=ID3)
            verified_tags = verified.tags or ID3()
            required_frames = {
                "Title": "TIT2", "Artist": "TPE1", "Album Artist": "TPE2",
                "Album": "TALB", "Track": "TRCK", "Year": "TDRC", "Genre": "TCON",
            }
            missing_fields = [
                label for label, frame_id in required_frames.items()
                if not id3_text(verified_tags, frame_id)
            ]
            for label, frame_id in required_frames.items():
                if id3_text(verified_tags, frame_id):
                    completeness[label] += 1
            if verified_tags.getall("APIC"):
                completeness["Artwork"] += 1
            changes = list(changed_fields)
            if final_name != source.name:
                changes.append(f"Filename -> {final_name}")
            if changes:
                changed_count += 1
                print(f"  CHANGED: {source.name} | {', '.join(changes)}")
            else:
                unchanged_count += 1
                print(f"  UNCHANGED: {source.name}")
            if missing_fields:
                print(f"    METADATA INCOMPLETE: missing {', '.join(missing_fields)}")
        except Exception as exc:
            failures.append((source, str(exc)))
            print(f"  FAILED: {source.name}: {exc}", file=sys.stderr)

    if failures:
        print("  Album artwork cleanup skipped because one or more tracks failed.")
        return {"status": "failed", "album": relative, "reason": f"{len(failures)} MP3 normalisation(s) failed"}
    removed_images = cleanup_images(album)
    genre_list = sorted(genres, key=str.casefold)
    print(f"  SUCCESS: {changed_count} changed; {unchanged_count} already normalised; audio unchanged.")
    print(f"  Removed {len(removed_images)} loose artwork image file(s).")
    print(f"  Cover art: {cover_count}/{len(mp3s)} track(s). Genre: {'; '.join(genre_list)}")
    print("  Metadata completeness: " + "; ".join(
        f"{field} {count}/{len(mp3s)}" for field, count in completeness.items()
    ))
    complete_count = sum(
        1 for path in album.iterdir()
        if path.is_file() and path.suffix.lower() == ".mp3"
        and (lambda tags: all(id3_text(tags, frame) for frame in ("TIT2", "TPE1", "TPE2", "TALB", "TRCK", "TDRC", "TCON")) and bool(tags.getall("APIC")))(
            (MP3(path, ID3=ID3).tags or ID3())
        )
    )
    print(f"  Fully normalised: {complete_count}/{len(mp3s)} track(s) have all managed tags and artwork.")
    return {"status": "normalised", "album": relative, "count": len(mp3s),
            "changed_count": changed_count, "unchanged_count": unchanged_count,
            "cover_count": cover_count, "complete_count": complete_count, "genres": genre_list}



def configure_console() -> None:
    """Prevent unsupported terminal characters from aborting file processing."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure:
            reconfigure(errors="replace")


def main() -> int:
    configure_console()
    parser = argparse.ArgumentParser(
        description="Convert FLAC albums and normalise MP3 metadata and filenames."
    )
    parser.add_argument("directory", nargs="?", type=Path, default=Path.cwd(), help="Album or artist directory (defaults to the current directory)")
    parser.add_argument("-g", "--genre", help="Override the genre tag for every processed track")
    parser.add_argument("--dry-run", action="store_true", help="Preview album detection and planned actions without changing files")
    parser.add_argument("--lookup", action="store_true", help="Look up missing MP3 metadata from MusicBrainz, preview matches, then normalise")
    args = parser.parse_args()

    root = args.directory.expanduser().resolve()
    if not root.is_dir():
        parser.error(f"Not a directory: {root}")

    albums = album_directories(root)
    if not albums:
        print(f"No MP3 or FLAC files found under: {root}")
        print("No files were changed.")
        return 0

    needs_ffmpeg = any(
        any(p.is_file() and p.suffix.lower() == ".flac" for p in album.iterdir())
        for album in albums
    )
    ffmpeg = shutil.which("ffmpeg") if needs_ffmpeg and not args.dry_run else None
    if needs_ffmpeg and not args.dry_run and not ffmpeg:
        print("Error: FFmpeg was not found. Install FFmpeg and add it to PATH.", file=sys.stderr)
        return 2

    print(f"Found {len(albums)} album folder(s) under: {root}")
    if args.genre is not None:
        print(f"Genre override: {args.genre}")
    if args.dry_run:
        print("DRY RUN — no files will be modified or deleted.")
    if args.lookup:
        print("MusicBrainz lookup enabled for MP3 album folders.")

    results = []
    for album in albums:
        results.append(process_album(album, root, ffmpeg, args.genre, args.dry_run, args.lookup))

    converted = sum(r.get("count", 0) for r in results if r["status"] == "converted")
    normalised = sum(r.get("count", 0) for r in results if r["status"] == "normalised")
    mp3_changed = sum(r.get("changed_count", 0) for r in results)
    mp3_unchanged = sum(r.get("unchanged_count", 0) for r in results)
    failed = sum(1 for r in results if r["status"] == "failed")
    skipped = sum(1 for r in results if r["status"] == "skipped")
    print("\n" + "=" * 60)
    if args.dry_run:
        planned = sum(1 for r in results if r["status"] == "dry-run")
        print(f"Dry run complete: {planned} album(s) would be processed; {skipped} skipped.")
    else:
        print(f"Complete: {converted} FLAC track(s) converted; {mp3_changed} MP3 track(s) changed; {mp3_unchanged} already normalised.")
        print(f"MP3 tracks processed: {normalised} | Failed albums: {failed} | Skipped albums: {skipped}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
