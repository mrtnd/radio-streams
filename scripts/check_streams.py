#!/usr/bin/env python3
"""Check that every stream in stations.yml is reachable and still audio.

Streams are fetched with a short GET request (Icecast rejects HEAD), reading
only the response headers. The report is Markdown so CI can post it as an issue
body. By default the script is read-only; pass --write to record status and
last_checked in stations.yml.

Usage:
    python3 scripts/check_streams.py                    # report only
    python3 scripts/check_streams.py --write            # update status + date
    python3 scripts/check_streams.py --timeout 20       # slower networks
"""

from __future__ import annotations

import argparse
import datetime as dt
import re
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

try:
    import yaml
except ImportError:  # pragma: no cover - depends on environment
    sys.exit("PyYAML is required. Install it with: pip install -r requirements.txt")

ROOT = Path(__file__).resolve().parent.parent
STATIONS_FILE = ROOT / "stations.yml"
USER_AGENT = "radio-streams-check/1.0 (link health check)"
DEFAULT_TIMEOUT = 10

AUDIO_CONTENT_TYPES = {
    "audio/mpeg": "MP3",
    "audio/mp3": "MP3",
    "audio/aac": "AAC",
    "audio/aacp": "AAC",
    "audio/x-aac": "AAC",
    "audio/ogg": "OGG",
    "audio/flac": "FLAC",
    "application/ogg": "OGG",
    "application/vnd.apple.mpegurl": "HLS",
    "audio/x-mpegurl": "HLS",
}


@dataclass
class ProbeResult:
    """Outcome of checking one stream URL."""

    ok: bool
    detail: str
    codec: str | None = None
    bitrate_kbps: int | None = None


def load_stations() -> list[dict]:
    with STATIONS_FILE.open(encoding="utf-8") as handle:
        data = yaml.safe_load(handle)
    stations = data.get("stations") if isinstance(data, dict) else None
    if not isinstance(stations, list):
        fail(f"{STATIONS_FILE.name} must contain a top-level 'stations' list")

    for index, station in enumerate(stations, start=1):
        if not isinstance(station, dict) or not station.get("name") or not station.get("url"):
            fail(f"{STATIONS_FILE.name}: entry #{index} must have 'name' and 'url'")
        if not str(station["url"]).startswith("https://"):
            fail(f"{STATIONS_FILE.name}: entry #{index} url must use https://")

    return stations


def probe(url: str, timeout: int) -> ProbeResult:
    """Request the stream and classify it from the response headers."""
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            headers = response.headers
            content_type = headers.get_content_type()
            icy_name = headers.get("icy-name")
            is_audio = (
                content_type.startswith("audio/")
                or content_type in AUDIO_CONTENT_TYPES
                or bool(icy_name)
            )
            if not is_audio:
                return ProbeResult(False, f"not an audio stream ({content_type})")

            codec = AUDIO_CONTENT_TYPES.get(content_type)
            bitrate = parse_bitrate(headers.get("icy-br"))
            detail = " · ".join(part for part in (codec, format_bitrate(bitrate)) if part)
            return ProbeResult(True, detail or "reachable", codec=codec, bitrate_kbps=bitrate)
    except urllib.error.HTTPError as exc:
        return ProbeResult(False, f"HTTP {exc.code}")
    except TimeoutError:
        return ProbeResult(False, f"timed out after {timeout}s")
    except urllib.error.URLError as exc:
        return ProbeResult(False, f"connection failed ({exc.reason})")
    except OSError as exc:
        return ProbeResult(False, f"connection failed ({exc})")


def parse_bitrate(value: str | None) -> int | None:
    """Extract the first integer from an icy-br header (may be duplicated)."""
    match = re.search(r"\d+", value or "")
    return int(match.group()) if match else None


def format_bitrate(bitrate: int | None) -> str:
    return f"{bitrate} kbps" if bitrate else ""


def describe_mismatches(station: dict, result: ProbeResult) -> list[str]:
    """Report differences between stations.yml metadata and what the server says."""
    warnings: list[str] = []
    if result.codec and station.get("codec") and result.codec != station["codec"]:
        warnings.append(f"codec is {result.codec}, metadata says {station['codec']}")
    if (
        result.bitrate_kbps
        and station.get("bitrate_kbps")
        and result.bitrate_kbps != station["bitrate_kbps"]
    ):
        warnings.append(
            f"bitrate is {result.bitrate_kbps} kbps, metadata says {station['bitrate_kbps']}"
        )
    return warnings


def check_stations(stations: list[dict], timeout: int) -> list[tuple[dict, ProbeResult, list[str]]]:
    results = []
    for station in stations:
        result = probe(station["url"], timeout)
        results.append((station, result, describe_mismatches(station, result)))
    return results


def render_report(rows: list[tuple[dict, ProbeResult, list[str]]], today: str) -> str:
    lines = [
        f"# Stream check — {today}",
        "",
        "| Station | Result | Details |",
        "| --- | --- | --- |",
    ]
    for station, result, warnings in rows:
        mark = "✅" if result.ok else "❌"
        details = [result.detail, *warnings]
        name = station["name"].replace("|", "\\|")
        lines.append(f"| {name} | {mark} | {'; '.join(details)} |")

    working = sum(1 for _, result, _ in rows if result.ok)
    lines.extend(["", f"**{working}/{len(rows)} streams reachable.**"])
    return "\n".join(lines) + "\n"


def record_results(stations: list[dict], rows: list[tuple[dict, ProbeResult, list[str]]], today: str) -> None:
    """Persist status and last_checked back to stations.yml."""
    for station, result, _ in rows:
        station["status"] = "working" if result.ok else "dead"
        station["last_checked"] = today

    content = yaml.safe_dump(
        {"stations": stations},
        sort_keys=False,
        allow_unicode=True,
        default_flow_style=False,
        width=1000,
    )
    temp_path = STATIONS_FILE.with_name(STATIONS_FILE.name + ".tmp")
    temp_path.write_text(content, encoding="utf-8")
    temp_path.replace(STATIONS_FILE)
    print(f"updated {STATIONS_FILE.relative_to(ROOT)}")


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--write", action="store_true", help="record status in stations.yml")
    parser.add_argument(
        "--timeout", type=int, default=DEFAULT_TIMEOUT, help="per-stream timeout in seconds"
    )
    args = parser.parse_args()
    if args.timeout <= 0:
        parser.error("--timeout must be a positive number of seconds")

    stations = load_stations()
    rows = check_stations(stations, args.timeout)
    today = dt.date.today().isoformat()

    print(render_report(rows, today), end="")

    if args.write:
        record_results(stations, rows, today)

    return 0 if all(result.ok for _, result, _ in rows) else 1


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
