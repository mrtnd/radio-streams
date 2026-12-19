#!/usr/bin/env python3
"""Render the README station table, stream links and M3U playlists from stations.yml.

stations.yml is the single source of truth. Never edit the generated files by
hand; edit the YAML and rerun this script.

Usage:
    python3 scripts/build_docs.py            # write README section and playlists
    python3 scripts/build_docs.py --dry-run  # show what would change, write nothing
    python3 scripts/build_docs.py --check    # exit 1 if generated files are stale
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

try:
    import yaml
except ImportError:  # pragma: no cover - depends on environment
    sys.exit("PyYAML is required. Install it with: pip install -r requirements.txt")

ROOT = Path(__file__).resolve().parent.parent
STATIONS_FILE = ROOT / "stations.yml"
PLAYLIST_DIR = ROOT / "playlists"
GENRE_DIR = PLAYLIST_DIR / "genre"
STREAM_LINKS_FILE = ROOT / "stream-links.md"

BEGIN_MARKER = "<!-- BEGIN GENERATED: stations -->"
END_MARKER = "<!-- END GENERATED: stations -->"
GENRES_BEGIN_MARKER = "<!-- BEGIN GENERATED: genre-playlists -->"
GENRES_END_MARKER = "<!-- END GENERATED: genre-playlists -->"

REQUIRED_FIELDS = (
    "id",
    "name",
    "url",
    "codec",
    "bitrate_kbps",
    "genre",
    "country",
    "language",
    "status",
    "last_checked",
)

STATUS_MARKERS = {"working": "✅", "dead": "❌", "unknown": "❔"}
MIN_QUALITY_KBPS = 128
ALLOWED_LANGUAGES = {"english", "bulgarian"}

# VLC on iOS caches playlist titles keyed by the exact stream URL. Titles parsed
# from an older playlist format therefore survive re-imports (even in another
# format such as PLS, which reuses the same URLs). Appending this query makes
# every playlist entry a distinct URL, so titles are parsed fresh. All stream
# servers in stations.yml were verified to ignore the extra query parameter;
# bump the version whenever playlist titles change in a breaking way.
PLAYLIST_URL_QUERY = "radio-streams=2"

README_FILES = (("en", ROOT / "README.md"), ("bg", ROOT / "README.bg.md"))

COUNTRY_NAMES_BG = {
    "Bulgaria": "България",
    "United Kingdom": "Великобритания",
    "United States": "САЩ",
}

GENRE_NAMES_BG = {
    "Pop": "Поп",
    "Top 40": "Топ 40",
    "Classic Hits": "Класически хитове",
    "Rock": "Рок",
    "Hot AC": "Хот AC",
    "Folklore": "Фолклор",
    "Pop-Folk": "Попфолк",
    "International": "Интернационална",
    "Eclectic": "Еклектика",
    "Indie": "Инди",
    "Ambient/Chill": "Амбиент/чил",
    "Freeform": "Свободен формат",
    "Indie/Rock": "Инди/рок",
    "News/Talk": "Новини/talk",
    "Bulgarian Pop": "Българска поп",
    "Culture/Classical": "Култура/класика",
    "Electronic": "Електронна",
    "Christian": "Християнско",
    "Christmas": "Коледно",
    "R&B": "Ритъм енд блус",
}

TRANSLATIONS = {
    "en": {
        "station_headers": (
            "Station",
            "Country",
            "Genre",
            "Codec",
            "Bitrate",
            "Status",
            "Stream URL",
            "Notes",
        ),
        "genre_headers": ("Genre", "Stations", "M3U", "PLS"),
        "group_bulgarian": "Bulgarian stations",
        "group_international": "International stations",
        "verified": "> Last verified **{date}**. All {total} streams reachable.",
        "verified_dead": "> Last verified **{date}**. ⚠️ Reported down: {names}.",
        "unverified": "> ⚠️ Streams have not been verified yet.",
        "copy": "copy",
    },
    "bg": {
        "station_headers": (
            "Станция",
            "Държава",
            "Жанр",
            "Кодек",
            "Битрейт",
            "Статус",
            "URL на потока",
            "Бележки",
        ),
        "genre_headers": ("Жанр", "Станции", "M3U", "PLS"),
        "group_bulgarian": "Български станции",
        "group_international": "Международни станции",
        "verified": "> Последна проверка **{date}**. Всички потоци са достъпни ({total}).",
        "verified_dead": "> Последна проверка **{date}**. ⚠️ Недостъпни: {names}.",
        "unverified": "> ⚠️ Потоците още не са проверявани.",
        "copy": "копирай",
    },
}


def load_stations() -> list[dict]:
    """Load and validate stations.yml, returning the station list."""
    with STATIONS_FILE.open(encoding="utf-8") as handle:
        data = yaml.safe_load(handle)

    if not isinstance(data, dict) or not isinstance(data.get("stations"), list):
        fail(f"{STATIONS_FILE.name} must contain a top-level 'stations' list")

    stations = data["stations"]
    errors = validate_stations(stations)
    if errors:
        fail("Invalid stations.yml:\n  " + "\n  ".join(errors))

    return stations


def validate_stations(stations: list[dict]) -> list[str]:
    """Return a list of human-readable validation errors (empty when valid)."""
    errors: list[str] = []
    seen_ids: set[str] = set()

    for index, station in enumerate(stations, start=1):
        if not isinstance(station, dict):
            errors.append(f"entry #{index}: must be a mapping of fields")
            continue
        label = station.get("id") or f"entry #{index}"
        for field in REQUIRED_FIELDS:
            if station.get(field) in (None, ""):
                errors.append(f"{label}: missing required field '{field}'")
        if station.get("id") in seen_ids:
            errors.append(f"{label}: duplicate id")
        seen_ids.add(station.get("id"))
        if not str(station.get("url", "")).startswith("https://"):
            errors.append(f"{label}: url must use https://")
        if station.get("status") not in STATUS_MARKERS:
            errors.append(f"{label}: status must be one of {', '.join(STATUS_MARKERS)}")
        language = station.get("language")
        if language and str(language).casefold() not in ALLOWED_LANGUAGES:
            errors.append(f"{label}: language must be English or Bulgarian")
        if "featured" in station and not isinstance(station["featured"], bool):
            errors.append(f"{label}: featured must be true or false")
        bitrate = station.get("bitrate_kbps")
        if not isinstance(bitrate, int) or bitrate <= 0:
            errors.append(f"{label}: bitrate_kbps must be a positive integer")

    return errors


def escape_cell(value: object) -> str:
    """Make arbitrary text safe for a Markdown table cell."""
    return str(value).replace("|", "\\|").replace("\n", " ").strip()


def localised(lang: str, value: object, names: dict[str, str]) -> str:
    """Translate a label when a Bulgarian name exists, else keep the original."""
    text = str(value)
    return names.get(text, text) if lang == "bg" else text


def render_station_row(station: dict, lang: str = "en") -> str:
    homepage = station.get("homepage")
    name = escape_cell(station["name"])
    if station.get("featured"):
        name = f"⭐ {name}"
    station_cell = f"[{name}]({homepage})" if homepage else name
    notes = ""
    if station.get("notes"):
        notes = str(station["notes"])
        if lang == "bg":
            notes = str(station.get("notes_bg") or station["notes"])
    notes = escape_cell(notes) if notes else "—"
    status = STATUS_MARKERS[station["status"]]
    country = localised(lang, station["country"], COUNTRY_NAMES_BG)
    genre = localised(lang, station["genre"], GENRE_NAMES_BG)
    # GitHub only renders copy buttons on fenced code blocks, never inside
    # table cells. Put a copy link before the URL instead; long-press it on
    # mobile to copy the stream URL.
    copy_label = TRANSLATIONS[lang]["copy"]
    url_cell = f"[{copy_label}]({station['url']}) · `{station['url']}`"
    return (
        f"| {station_cell} | {escape_cell(country)} "
        f"| {escape_cell(genre)} "
        f"| {escape_cell(station['codec'])} | {station['bitrate_kbps']} kbps "
        f"| {status} | {url_cell} | {notes} |"
    )


def render_verification_line(stations: list[dict], lang: str = "en") -> str:
    """Summarise health and the most recent verification date."""
    strings = TRANSLATIONS[lang]
    checked = sorted(str(s["last_checked"]) for s in stations if s.get("last_checked"))
    if not checked:
        return strings["unverified"]

    dead = [s["name"] for s in stations if s["status"] == "dead"]
    if dead:
        return strings["verified_dead"].format(date=checked[-1], names=", ".join(dead))
    return strings["verified"].format(date=checked[-1], total=len(stations))


def station_sort_key(station: dict) -> tuple:
    """Sort stations alphabetically by name."""
    return (str(station["name"]).casefold(),)


def render_stations_section(stations: list[dict], lang: str = "en") -> str:
    strings = TRANSLATIONS[lang]
    headers = strings["station_headers"]
    bulgarian = [s for s in stations if s["country"] == "Bulgaria"]
    international = [s for s in stations if s["country"] != "Bulgaria"]
    lines = [render_verification_line(stations, lang)]

    for label, group in (
        (strings["group_bulgarian"], bulgarian),
        (strings["group_international"], international),
    ):
        if not group:
            continue
        lines.extend(["", f"### {label}", ""])
        lines.append("| " + " | ".join(headers) + " |")
        lines.append("| " + " | ".join("---" for _ in headers) + " |")
        lines.extend(
            render_station_row(station, lang)
            for station in sorted(group, key=station_sort_key)
        )

    return "\n".join(lines) + "\n"


def replace_generated_section(
    text: str, begin: str, end: str, section: str, source: str
) -> str:
    """Swap the content between a pair of generated-section markers."""
    start = text.find(begin)
    finish = text.find(end)
    if start == -1 or finish == -1 or finish < start:
        fail(f"{source} is missing the marker {begin}")

    return f"{text[: start + len(begin)]}\n\n{section}\n{text[finish:]}"


def playlist_title(station: dict) -> str:
    """Return a title that survives every playlist parser.

    VLC splits EXTINF titles on commas and ' - ', so keep titles to the bare
    station name. Bitrate and codec live in the README table instead.
    """
    title = str(station["name"]).replace(",", "·")
    return title.replace(" - ", " · ")


def playlist_url(station: dict) -> str:
    """Return the stream URL as written into playlists (see PLAYLIST_URL_QUERY)."""
    url = str(station["url"])
    separator = "&" if "?" in url else "?"
    return f"{url}{separator}{PLAYLIST_URL_QUERY}"


def render_playlist(
    stations: list[dict], min_bitrate: int = 0, featured_only: bool = False
) -> str:
    """Render a plain M3U playlist (maximum player compatibility)."""
    lines = ["#EXTM3U"]
    for station in select_stations(stations, min_bitrate, featured_only):
        lines.append(f"#EXTINF:-1,{playlist_title(station)}")
        lines.append(playlist_url(station))
    return "\n".join(lines) + "\n"


def render_pls(
    stations: list[dict], min_bitrate: int = 0, featured_only: bool = False
) -> str:
    """Render a PLS playlist; titles are explicit fields, so no parsing quirks."""
    selected = select_stations(stations, min_bitrate, featured_only)
    lines = ["[playlist]", f"NumberOfEntries={len(selected)}"]
    for index, station in enumerate(selected, start=1):
        lines.append(f"File{index}={playlist_url(station)}")
        lines.append(f"Title{index}={playlist_title(station)}")
        lines.append(f"Length{index}=-1")
    lines.append("Version=2")
    return "\n".join(lines) + "\n"


def select_stations(
    stations: list[dict], min_bitrate: int, featured_only: bool
) -> list[dict]:
    selected = []
    for station in sorted(stations, key=station_sort_key):
        if station["bitrate_kbps"] < min_bitrate or station["status"] == "dead":
            continue
        if featured_only and not station.get("featured"):
            continue
        selected.append(station)
    return selected


def genre_slug(genre: str) -> str:
    """Return a filename-safe slug for a genre label."""
    slug = re.sub(r"[^a-z0-9]+", "-", str(genre).casefold()).strip("-")
    return slug or "other"


def group_by_genre(stations: list[dict]) -> dict[str, tuple[str, list[dict]]]:
    """Group stations by genre slug; fail on distinct genres sharing a slug."""
    groups: dict[str, tuple[str, list[dict]]] = {}
    for station in stations:
        slug = genre_slug(station["genre"])
        existing = groups.get(slug)
        if existing and existing[0].casefold() != str(station["genre"]).casefold():
            fail(
                f"genres '{existing[0]}' and '{station['genre']}' "
                f"share the slug '{slug}'"
            )
        groups.setdefault(slug, (str(station["genre"]), []))[1].append(station)
    return groups


def render_genre_section(stations: list[dict], lang: str = "en") -> str:
    groups = group_by_genre(stations)
    headers = TRANSLATIONS[lang]["genre_headers"]
    lines = [
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join("---" for _ in headers) + " |",
    ]
    for slug, (genre, members) in sorted(
        groups.items(), key=lambda item: item[1][0].casefold()
    ):
        label = localised(lang, genre, GENRE_NAMES_BG)
        lines.append(
            f"| {escape_cell(label)} | {len(members)} "
            f"| [M3U](playlists/genre/{slug}.m3u) "
            f"| [PLS](playlists/genre/{slug}.pls) |"
        )
    return "\n".join(lines) + "\n"


def render_readme(path: Path, lang: str, stations: list[dict]) -> str:
    """Fill both generated sections of one README file."""
    text = path.read_text(encoding="utf-8")
    text = replace_generated_section(
        text,
        GENRES_BEGIN_MARKER,
        GENRES_END_MARKER,
        render_genre_section(stations, lang),
        path.name,
    )
    return replace_generated_section(
        text,
        BEGIN_MARKER,
        END_MARKER,
        render_stations_section(stations, lang),
        path.name,
    )


def render_stream_links(stations: list[dict]) -> str:
    """Render a vertical page with one copyable code block per stream URL.

    A wide Markdown table scrolls sideways on phones, which makes selecting a
    single URL awkward. GitHub renders each fenced block with a copy button, so
    this page needs no horizontal scrolling.
    """
    groups: dict[str, list[dict]] = {}
    for station in sorted(stations, key=station_sort_key):
        if station["status"] == "dead":
            continue
        groups.setdefault(str(station["country"]), []).append(station)

    lines = [
        "# Stream links",
        "",
        "Copy a single stream URL into VLC or another player. Each URL has its own",
        "block with a copy button, so there is no wide table to scroll sideways.",
        "",
        "Generated from [`stations.yml`](stations.yml); do not edit by hand.",
        "",
    ]
    for country in sorted(groups, key=str.casefold):
        lines.append(f"## {country}")
        lines.append("")
        for station in groups[country]:
            name = str(station["name"])
            if station.get("featured"):
                name = f"⭐ {name}"
            details = (
                f"{station['genre']} · {station['codec']} "
                f"{station['bitrate_kbps']} kbps"
            )
            lines.append(f"**{name}** — {details}")
            lines.append("")
            lines.append("```")
            lines.append(str(station["url"]))
            lines.append("```")
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def collect_outputs(stations: list[dict]) -> dict[Path, str]:
    """Return the desired content of every generated file."""
    outputs: dict[Path, str] = {
        path: render_readme(path, lang, stations) for lang, path in README_FILES
    }
    outputs[STREAM_LINKS_FILE] = render_stream_links(stations)

    bulgarian = [station for station in stations if station["country"] == "Bulgaria"]
    outputs.update(
        {
            PLAYLIST_DIR / "all.m3u": render_playlist(stations),
            PLAYLIST_DIR / "high-quality.m3u": render_playlist(
                stations, min_bitrate=MIN_QUALITY_KBPS
            ),
            PLAYLIST_DIR / "featured.m3u": render_playlist(
                stations, featured_only=True
            ),
            PLAYLIST_DIR / "all.pls": render_pls(stations),
            PLAYLIST_DIR / "high-quality.pls": render_pls(
                stations, min_bitrate=MIN_QUALITY_KBPS
            ),
            PLAYLIST_DIR / "featured.pls": render_pls(stations, featured_only=True),
            PLAYLIST_DIR / "bulgarian.m3u": render_playlist(bulgarian),
            PLAYLIST_DIR / "bulgarian.pls": render_pls(bulgarian),
        }
    )
    for slug, (_, members) in group_by_genre(stations).items():
        outputs[GENRE_DIR / f"{slug}.m3u"] = render_playlist(members)
        outputs[GENRE_DIR / f"{slug}.pls"] = render_pls(members)
    return outputs


def find_stale_files(outputs: dict[Path, str]) -> list[Path]:
    """Return output files whose content differs from what is on disk."""
    stale: list[Path] = []
    for path, content in outputs.items():
        if not path.exists() or path.read_text(encoding="utf-8") != content:
            stale.append(path)
    return stale


def find_orphaned_playlists(outputs: dict[Path, str]) -> list[Path]:
    """Return genre playlists on disk that no longer correspond to a genre."""
    if not GENRE_DIR.exists():
        return []
    return sorted(
        path
        for path in GENRE_DIR.iterdir()
        if path.is_file() and path.suffix in {".m3u", ".pls"} and path not in outputs
    )


def write_outputs(outputs: dict[Path, str]) -> None:
    for path, content in outputs.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        print(f"wrote {path.relative_to(ROOT)}")


def remove_files(paths: list[Path]) -> None:
    for path in paths:
        path.unlink()
        print(f"removed {path.relative_to(ROOT)}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="fail if generated files are out of date")
    mode.add_argument("--dry-run", action="store_true", help="report changes without writing")
    args = parser.parse_args()

    outputs = collect_outputs(load_stations())
    stale = find_stale_files(outputs)
    orphans = find_orphaned_playlists(outputs)

    if args.check:
        if stale or orphans:
            for path in stale:
                print(f"out of date: {path.relative_to(ROOT)}", file=sys.stderr)
            for path in orphans:
                print(f"orphaned: {path.relative_to(ROOT)}", file=sys.stderr)
            print("Run: python3 scripts/build_docs.py", file=sys.stderr)
            return 1
        print("Generated docs are up to date.")
        return 0

    if args.dry_run:
        if not stale and not orphans:
            print("Nothing to update.")
            return 0
        for path in stale:
            print(f"would update: {path.relative_to(ROOT)}")
        for path in orphans:
            print(f"would remove: {path.relative_to(ROOT)}")
        return 0

    if not stale and not orphans:
        print("Nothing to update.")
        return 0
    write_outputs({path: outputs[path] for path in stale})
    remove_files(orphans)
    return 0


def fail(message: str) -> None:
    print(f"error: {message}", file=sys.stderr)
    raise SystemExit(2)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except yaml.YAMLError as exc:
        fail(f"could not parse {STATIONS_FILE.name}: {exc}")
    except FileNotFoundError as exc:
        fail(f"missing file: {exc.filename}")
