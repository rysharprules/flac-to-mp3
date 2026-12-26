"""MusicBrainz release lookup and conservative MP3 metadata enrichment."""

from __future__ import annotations

import difflib
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from mutagen.id3 import TALB, TPE1, TPE2, TIT2, TRCK, TDRC, ID3
from mutagen.mp3 import MP3

API = "https://musicbrainz.org/ws/2"
USER_AGENT = "MusicLibraryNormaliser/1.0 (https://github.com/rysharprules/flac-to-mp3)"


def folder_identity(folder: Path) -> tuple[str, str]:
    """Infer Artist - Album from the folder name."""
    if " - " not in folder.name:
        raise ValueError("Album folder must be named 'Artist - Album' for MusicBrainz lookup.")
    artist, album = folder.name.split(" - ", 1)
    if not artist.strip() or not album.strip():
        raise ValueError("Could not infer both artist and album from folder name.")
    return artist.strip(), album.strip()


def request_json(url: str) -> dict:
    """Fetch JSON, retrying transient rate-limit and server/network failures."""
    max_attempts = 4
    retryable_statuses = {429, 500, 502, 503, 504}

    for attempt in range(1, max_attempts + 1):
        request = urllib.request.Request(
            url,
            headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as error:
            if error.code not in retryable_statuses or attempt == max_attempts:
                raise
            retry_after = error.headers.get("Retry-After")
            try:
                delay = max(0.0, float(retry_after)) if retry_after else float(2 ** (attempt - 1))
            except ValueError:
                delay = float(2 ** (attempt - 1))
            print(
                f"MusicBrainz returned HTTP {error.code}; "
                f"retrying in {delay:g}s (attempt {attempt + 1}/{max_attempts})."
            )
            time.sleep(delay)
        except (urllib.error.URLError, TimeoutError) as error:
            if attempt == max_attempts:
                raise
            delay = float(2 ** (attempt - 1))
            print(
                f"MusicBrainz request failed ({error}); "
                f"retrying in {delay:g}s (attempt {attempt + 1}/{max_attempts})."
            )
            time.sleep(delay)

    raise RuntimeError("MusicBrainz request failed after all retry attempts.")


def artist_credit(credits) -> str:
    if not credits:
        return ""
    result = ""
    for item in credits:
        name = item.get("name") or item.get("artist", {}).get("name", "")
        result += name
        result += item.get("joinphrase", "")
    # MusicBrainz join phrases explicitly distinguish featuring from shared credits.
    result = re.sub(r"\s+(?:featuring|feat\.?)\s+", " ft. ", result, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", result).strip()


def search_releases(artist: str, album: str) -> list[dict]:
    query = f'artist:"{artist}" AND release:"{album}"'
    url = f"{API}/release?{urllib.parse.urlencode({'query': query, 'fmt': 'json', 'limit': 10})}"
    data = request_json(url)
    return data.get("releases", [])


def release_details(release_id: str) -> dict:
    url = f"{API}/release/{release_id}?{urllib.parse.urlencode({'inc': 'recordings+artist-credits', 'fmt': 'json'})}"
    return request_json(url)


def select_release_for_artwork(folder: Path) -> dict | None:
    """Find and let the user select the exact release when artwork is needed."""
    artist, album = folder_identity(folder)
    print(f"\\nSearching MusicBrainz for artwork release: {artist} - {album}")
    releases = search_releases(artist, album)
    if not releases:
        print("No MusicBrainz releases found; album artwork cannot be retrieved automatically.")
        return None
    return choose_release(folder, releases)


def download_front_cover(release_id: str) -> tuple[bytes, str] | None:
    """Download only the Cover Art Archive front cover for a MusicBrainz release."""
    url = f"https://coverartarchive.org/release/{release_id}/front-500"
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            data = response.read()
            mime = response.headers.get_content_type()
            if not mime.startswith("image/") or not data:
                print("Cover Art Archive did not return a usable image.")
                return None
            return data, mime
    except urllib.error.HTTPError as error:
        if error.code == 404:
            print("No front cover is available in the Cover Art Archive for this release.")
            return None
        raise


def clean_title(value: str) -> str:
    value = re.sub(r"^\s*\d{1,3}(?:[-.]\d+)?\s+", "", value)
    value = re.sub(r"\s+", " ", value).strip()
    return re.sub(r"[\W_]+", "", value.casefold(), flags=re.UNICODE)


def clean_upload_suffixes(value: str) -> str:
    """Remove repeated YouTube channel, upload, and feature annotations."""
    # Filenames may stack annotations in different orders, e.g.
    # "Full Bag (ft. Guest) [Official Video]". Strip from the end repeatedly
    # so both the upload label and the feature credit are removed.
    for _ in range(5):
        original = value
        value = re.sub(
            r"\s*(?:[|｜¦]\s*|\s+\?\s+|\s+-\s+)BVTV\s+Music\s*$",
            "",
            value,
            flags=re.IGNORECASE,
        ).strip()
        value = re.sub(
            r"\s*[\(\[]\s*(?:official\s+)?"
            r"(?:music\s+video|video|lyric\s+video|audio(?:\s+only)?|visuali[sz]er)"
            r"\s*[\)\]]\s*$",
            "",
            value,
            flags=re.IGNORECASE,
        ).strip()
        value = re.sub(
            r"\s*[\[\(]\s*chapter\s+\d+\s*[\]\)]\s*$",
            "",
            value,
            flags=re.IGNORECASE,
        ).strip()
        value = re.sub(
            r"\s*[\(\[]\s*(?:feat(?:uring)?\.?|ft\.?)\s+[^)\]]*[\)\]]\s*$",
            "",
            value,
            flags=re.IGNORECASE,
        ).strip()
        value = re.sub(
            r"\s+(?:feat(?:uring)?\.?|ft\.?)\s+.+$",
            "",
            value,
            flags=re.IGNORECASE,
        ).strip()
        if value == original:
            break

    quoted = re.match(r"""^\s*(?:"(.*)"|'(.*)'|“(.*)”|‘(.*)’)\s*$""", value)
    if quoted:
        value = next(group for group in quoted.groups() if group is not None).strip()
    return value


def looks_like_multi_track_title(value: str) -> bool:
    """Flag filenames explicitly describing multiple numbered parts/tracks."""
    return bool(re.search(
        r"\b(?:pts?|parts?)\.?\s*\d+\s*(?:&|and|to|[-–])\s*(?:parts?\s*)?\d+\b",
        value,
        flags=re.IGNORECASE,
    ))

def read_file_identity(path: Path, album_artist: str = "") -> dict:
    audio = MP3(path, ID3=ID3)
    tags = audio.tags or ID3()
    def frame(frame_id: str) -> str:
        item = tags.get(frame_id)
        if not item:
            return ""
        values = getattr(item, "text", [])
        return str(values[0]).strip() if values else ""
    filename_title = path.stem
    filename_title = re.sub(r"^\s*\d{1,3}(?:[-.]\d+)?\s+", "", filename_title)

    # Remove a leading artist credit, including collaborations such as
    # "TheFatRat x RIELL - Title" and "TheFatRat & Cecilia Gault - Title".
    # Only do this when the first segment actually contains the album artist.
    if " - " in filename_title and album_artist:
        prefix, remainder = filename_title.split(" - ", 1)
        if clean_title(album_artist) in clean_title(prefix):
            filename_title = remainder.strip()

    filename_title = clean_upload_suffixes(filename_title)
    multi_track_hint = looks_like_multi_track_title(filename_title)

    # Remove a trailing artist credit when the filename is "Title - Artist(s)".
    # This is deliberately conditional on the album artist being present.
    if " - " in filename_title and album_artist:
        title_part, credit_part = filename_title.rsplit(" - ", 1)
        if clean_title(album_artist) in clean_title(credit_part):
            filename_title = title_part.strip()

    # Feature annotations are removed by clean_upload_suffixes so they
    # are handled consistently whether bracketed or plain text.

    # Some libraries use "Title by Artist" filenames. Remove that trailing
    # credit only when it plausibly names this album artist.
    credit = re.search(r"\s+by\s+(.+)$", filename_title, flags=re.IGNORECASE)
    if credit:
        credited = credit.group(1).strip()
        if album_artist and clean_title(album_artist) in clean_title(credited):
            filename_title = filename_title[:credit.start()].strip()
    title = frame("TIT2") or filename_title
    return {
        "path": path,
        "tags": tags,
        "title": title,
        "multi_track_hint": multi_track_hint,
        "track": re.match(r"\s*(\d+)", frame("TRCK")).group(1) if re.match(r"\s*(\d+)", frame("TRCK")) else "",
        "artist": frame("TPE1"),
        "album": frame("TALB"),
        "album_artist": frame("TPE2"),
        "date": frame("TDRC"),
    }


def flatten_tracks(release: dict) -> list[dict]:
    result = []
    album_artist = artist_credit(release.get("artist-credit", []))
    release_date = release.get("date", "")[:4]
    for medium_index, medium in enumerate(release.get("media", []), start=1):
        for track in medium.get("tracks", []):
            recording = track.get("recording", {})
            credit = artist_credit(track.get("artist-credit") or recording.get("artist-credit", [])) or album_artist
            result.append({
                "disc": medium_index,
                "number": str(track.get("position") or track.get("number") or ""),
                "title": track.get("title") or recording.get("title", ""),
                "artist": credit,
                "album": release.get("title", ""),
                "album_artist": album_artist,
                "year": release_date,
            })
    return result


def choose_release(folder: Path, releases: list[dict]) -> dict | None:
    print(f"\nMusicBrainz matches for {folder.name}:")
    for index, release in enumerate(releases, start=1):
        artist = artist_credit(release.get("artist-credit", []))
        date = release.get("date") or "year unknown"
        country = release.get("country") or "country unknown"
        media = release.get("media", [])
        track_count = sum(int(item.get("track-count") or 0) for item in media)
        fmt = ", ".join(sorted({item.get("format", "") for item in media if item.get("format")})) or "format unknown"
        print(f"  {index}. {artist} - {release.get('title', '')} ({date}; {country}; {fmt}; {track_count} tracks)")
    while True:
        answer = input("Select release number, or 0 to cancel: ").strip()
        if answer == "0":
            return None
        if answer.isdigit() and 1 <= int(answer) <= len(releases):
            return releases[int(answer) - 1]
        print("Please enter one of the listed numbers, or 0 to cancel.")


def match_tracks(files: list[dict], tracks: list[dict]) -> tuple[list[tuple[dict, dict, str]], list[tuple[dict, dict, float]], list[dict]]:
    """Return confident matches, reviewable suggestions, and unmatched files."""
    matches = []
    suggestions = []
    unmatched = []
    used = set()
    for file_info in files:
        # A filename such as "Locomotive Pts. 1 & 2" may refer to multiple
        # separate album tracks. Never force it onto one fuzzy match.
        if file_info.get("multi_track_hint") or looks_like_multi_track_title(file_info["title"]):
            unmatched.append(file_info)
            continue
        file_title = clean_title(file_info["title"])
        file_number = file_info["track"]
        ranked = []
        for index, track in enumerate(tracks):
            if index in used:
                continue
            title_score = difflib.SequenceMatcher(None, file_title, clean_title(track["title"])).ratio()
            number_match = bool(file_number and file_number == track["number"])
            score = title_score + (0.15 if number_match else 0)
            ranked.append((score, title_score, index, track, number_match))
        ranked.sort(reverse=True, key=lambda item: item[0])
        if not ranked:
            unmatched.append(file_info)
            continue
        best = ranked[0]
        second_score = ranked[1][0] if len(ranked) > 1 else 0
        if best[1] == 1.0 and (best[0] - second_score >= 0.01 or len(ranked) == 1):
            used.add(best[2])
            matches.append((file_info, best[3], "exact title"))
        elif best[1] >= 0.92 and best[0] - second_score >= 0.08:
            used.add(best[2])
            matches.append((file_info, best[3], "close title"))
        elif not file_info["title"] and best[4]:
            used.add(best[2])
            matches.append((file_info, best[3], "track number"))
        elif best[1] >= 0.55 and best[0] - second_score >= 0.04:
            suggestions.append((file_info, best[3], best[1]))
        else:
            unmatched.append(file_info)
    return matches, suggestions, unmatched


def apply_release_metadata(matches: list[tuple[dict, dict, str]]) -> tuple[int, list[Path]]:
    changed = 0
    processed = []
    for info, track, _confidence in matches:
        tags = info["tags"]
        updates = {
            "TIT2": (TIT2, track["title"]),
            "TALB": (TALB, track["album"]),
            "TPE2": (TPE2, track["album_artist"]),
            "TRCK": (TRCK, track["number"]),
            "TDRC": (TDRC, track["year"]),
        }
        # Fill empty fields. If the existing Artist is only the album artist,
        # upgrade it when MusicBrainz supplies a distinct track-level credit.
        current_artist = str(tags.get("TPE1").text[0]).strip() if tags.get("TPE1") and tags.get("TPE1").text else ""
        if not current_artist or (
            current_artist.casefold() == track["album_artist"].casefold()
            and track["artist"].casefold() != track["album_artist"].casefold()
        ):
            updates["TPE1"] = (TPE1, track["artist"])
        track_changed = False
        for frame_id, (frame_type, value) in updates.items():
            if not value:
                continue
            current = tags.get(frame_id)
            current_value = str(current.text[0]).strip() if current and current.text else ""
            if not current_value:
                tags.add(frame_type(encoding=3, text=value))
                track_changed = True
            elif frame_id == "TPE1" and current_value != value and (
                current_value.casefold() == track["album_artist"].casefold()
            ):
                tags.delall(frame_id)
                tags.add(frame_type(encoding=3, text=value))
                track_changed = True
        if track_changed:
            tags.save(info["path"], v2_version=3)
            changed += 1
        processed.append(info["path"])
    return changed, processed


def lookup_album(folder: Path, mp3_paths: list[Path]) -> tuple[bool, str | None]:
    # Only contact MusicBrainz when managed ID3 fields are genuinely absent.
    # A filename supplies a title candidate, but is not an embedded title tag.
    artist, album = folder_identity(folder)
    files = [read_file_identity(path, artist) for path in mp3_paths]
    required = ("TIT2", "TPE1", "TPE2", "TALB", "TRCK", "TDRC")
    missing = []
    for info in files:
        absent = []
        for frame_id in required:
            frame = info["tags"].get(frame_id)
            if not frame or not getattr(frame, "text", []) or not str(frame.text[0]).strip():
                absent.append(frame_id)
        if absent:
            missing.append((info, absent))
    if not missing:
        print("\nAll MP3 tracks already have title, artist, album artist, album, track number and year.")
        print("Skipping MusicBrainz lookup; no API request made.")
        return True, None

    print(f"\nMusicBrainz lookup needed: {len(missing)} of {len(files)} track(s) have missing metadata.")
    for info, absent in missing:
        print(f"  MISSING {', '.join(absent)}: {info['path'].name}")

    print(f"\nSearching MusicBrainz for: {artist} - {album}")
    releases = search_releases(artist, album)
    if not releases:
        print("No MusicBrainz releases found. Use manual tagging for this album.")
        return False, None
    selected = choose_release(folder, releases)
    if selected is None:
        print("Lookup cancelled; no files changed.")
        return False, None

    # Respect MusicBrainz' one-request-per-second limit.
    time.sleep(1.1)
    details = release_details(selected["id"])
    tracks = flatten_tracks(details)
    if not tracks:
        print("The selected release has no usable tracklist. No files changed.")
        return False, None

    matches, suggestions, unmatched = match_tracks(files, tracks)
    print(f"\nTrack matching preview: {len(matches)} confident match(es), {len(suggestions)} suggestion(s), {len(unmatched)} unmatched.")
    for info, track, confidence in matches:
        print(f"  {track['number']:>2}. {track['title']} | {track['artist']} <- {info['path'].name} [{confidence}]")
    accepted_suggestions = []
    reserved_tracks = {track["number"] + "|" + clean_title(track["title"]) for _, track, _ in matches}
    for info, track, score in suggestions:
        key = track["number"] + "|" + clean_title(track["title"])
        if key in reserved_tracks:
            unmatched.append(info)
            continue
        print(f"  SUGGESTED: {track['number']:>2}. {track['title']} | {track['artist']} <- {info['path'].name} [similarity {score:.0%}]")
        answer = input("    Accept this match? [y/N]: ").strip().casefold()
        if answer in {"y", "yes"}:
            accepted_suggestions.append((info, track, "user-approved suggestion"))
            reserved_tracks.add(key)
        else:
            unmatched.append(info)
    for info in unmatched:
        reason = "possible multiple-track title; manual review required" if (
            info.get("multi_track_hint") or looks_like_multi_track_title(info["title"])
        ) else f"candidate title: {info['title']}"
        print(f"  UNMATCHED: {info['path'].name} ({reason})")
    if len(matches) + len(accepted_suggestions) < len(mp3_paths):
        print("Unmatched files will not receive MusicBrainz metadata; normalisation can still process them.")
    if matches or accepted_suggestions:
        answer = input("\nApply missing metadata to confident and approved matches? [y/N]: ").strip().casefold()
        if answer not in {"y", "yes"}:
            print("Lookup preview declined; no files changed.")
            return False, None

    matches.extend(accepted_suggestions)
    changed, _ = apply_release_metadata(matches)
    print(f"MusicBrainz filled missing metadata on {changed} track(s).")
    return True, selected["id"]
