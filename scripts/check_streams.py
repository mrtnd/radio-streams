#!/usr/bin/env python3
"""Check that every stream in stations.yml is reachable and still audio.

Streams are fetched with a short GET request (Icecast rejects HEAD), reading
only the response headers. The report is Markdown so CI can post it as an issue
body. By default the script is read-only; if a stream fails, it looks for a
replacement on the station's homepage and its scripts. Pass --write to record
status and last_checked and to apply discovered stream URLs in stations.yml.

Usage:
    python3 scripts/check_streams.py                    # report only
    python3 scripts/check_streams.py --write            # update status, date and URLs
    python3 scripts/check_streams.py --timeout 20       # slower networks
    python3 scripts/check_streams.py --no-discover      # skip URL rediscovery
"""

from __future__ import annotations

import argparse
import datetime as dt
import html
import http.client
import ipaddress
import re
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlsplit, urlunsplit

try:
    import yaml
except ImportError:  # pragma: no cover - depends on environment
    sys.exit("PyYAML is required. Install it with: pip install -r requirements.txt")

ROOT = Path(__file__).resolve().parent.parent
STATIONS_FILE = ROOT / "stations.yml"
USER_AGENT = "radio-streams-check/1.0 (link health check)"
DEFAULT_TIMEOUT = 10

MAX_HOMEPAGE_BYTES = 2 * 1024 * 1024
MAX_SCRIPT_BYTES = 2 * 1024 * 1024
MAX_SCRIPTS = 8
MAX_DISCOVERY_CANDIDATES = 8

AUDIO_EXTENSIONS = (".aac", ".aacp", ".flac", ".m3u", ".m3u8", ".mp3", ".ogg", ".opus", ".pls")
HTML_CONTENT_TYPES = {"text/html", "application/xhtml+xml"}
SCRIPT_CONTENT_TYPES = {
    "application/ecmascript",
    "application/javascript",
    "application/json",
    "application/octet-stream",
    "application/x-javascript",
    "text/javascript",
    "text/plain",
}
MULTI_PART_SUFFIXES = {
    "ac.uk",
    "co.jp",
    "co.nz",
    "co.uk",
    "co.za",
    "com.au",
    "com.br",
    "com.tr",
    "com.ua",
    "net.au",
    "org.au",
    "org.uk",
    "org.ua",
}
GENERIC_NAME_TOKENS = {"am", "audio", "fm", "live", "online", "radio", "station", "stream", "the"}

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

URL_PATTERN = re.compile(
    r"""(?P<url>
        (?<![\w])https://[^\s"'<>\\{}|^`]+
        |
        (?<![\w:/])//[A-Za-z0-9][A-Za-z0-9.-]*\.[A-Za-z]{2,}(?::\d{1,5})?(?:/[^\s"'<>\\{}|^`]*)?
    )""",
    re.IGNORECASE | re.VERBOSE,
)
TRAILING_PUNCTUATION = ".,;:!?)]}*"


@dataclass
class ProbeResult:
    """Outcome of checking one stream URL."""

    ok: bool
    detail: str
    codec: str | None = None
    bitrate_kbps: int | None = None
    icy_name: str = ""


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
            icy_name = str(headers.get("icy-name") or "").strip()
            detail = " · ".join(part for part in (codec, format_bitrate(bitrate)) if part)
            return ProbeResult(
                True,
                detail or "reachable",
                codec=codec,
                bitrate_kbps=bitrate,
                icy_name=icy_name,
            )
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


def is_safe_https_url(url: str) -> bool:
    """Return True for a public HTTPS URL with no credentials or bad port."""
    try:
        parts = urlsplit(url)
        if parts.scheme.casefold() != "https":
            return False
        if parts.username or parts.password:
            return False
        host = (parts.hostname or "").rstrip(".").casefold()
        if not host or host == "localhost" or host.endswith(".localhost"):
            return False
        _ = parts.port
        try:
            ip = ipaddress.ip_address(host)
        except ValueError:
            if "." not in host:
                return False
        else:
            if not ip.is_global:
                return False
        return True
    except ValueError:
        return False


def _compact(value: object) -> str:
    return "".join(ch for ch in str(value).casefold() if ch.isalnum())


def _normalize_host(host: str | None) -> str:
    host = (host or "").rstrip(".").casefold()
    return host[4:] if host.startswith("www.") else host


def same_site(host: str, base_host: str) -> bool:
    """Return True when host is base_host or one of its subdomains."""
    host = _normalize_host(host)
    base_host = _normalize_host(base_host)
    if not host or not base_host:
        return False
    return host == base_host or host.endswith("." + base_host)


class _ScriptSrcParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.sources: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.casefold() != "script":
            return
        for name, value in attrs:
            if name and name.casefold() == "src" and value:
                self.sources.append(value)
                break


def extract_script_urls(html_text: str, base_url: str) -> list[str]:
    """Extract same-site HTTPS script URLs from an HTML page."""
    parser = _ScriptSrcParser()
    try:
        parser.feed(html_text)
        parser.close()
    except Exception:
        return []
    base_host = urlsplit(base_url).hostname or ""
    urls: list[str] = []
    seen: set[str] = set()
    for raw in parser.sources:
        raw = raw.strip()
        if not raw:
            continue
        try:
            resolved = urljoin(base_url, raw)
        except ValueError:
            continue
        if not is_safe_https_url(resolved):
            continue
        parts = urlsplit(resolved)
        if not same_site(parts.hostname or "", base_host):
            continue
        clean = urlunsplit(("https", parts.netloc, parts.path, parts.query, ""))
        if clean in seen:
            continue
        seen.add(clean)
        urls.append(clean)
        if len(urls) >= MAX_SCRIPTS:
            break
    return urls


def extract_candidate_urls(text: str) -> list[str]:
    """Find absolute and protocol-relative HTTPS URLs in HTML or JavaScript."""
    prepared = text.replace("\\/", "/")
    prepared = re.sub(r"\\u002[fF]", "/", prepared)
    prepared = re.sub(r"\\u0026", "&", prepared)
    prepared = html.unescape(prepared)
    urls: list[str] = []
    seen: set[str] = set()
    for match in URL_PATTERN.finditer(prepared):
        raw = match.group("url").rstrip(TRAILING_PUNCTUATION)
        if not raw:
            continue
        if raw.startswith("//"):
            raw = "https:" + raw
        if not is_safe_https_url(raw):
            continue
        parts = urlsplit(raw)
        clean = urlunsplit((parts.scheme.casefold(), parts.netloc, parts.path, parts.query, ""))
        if clean in seen:
            continue
        seen.add(clean)
        urls.append(clean)
    return urls


def _base_domain(host: str) -> str:
    host = _normalize_host(host)
    if not host:
        return ""
    labels = host.split(".")
    if len(labels) >= 3 and ".".join(labels[-2:]) in MULTI_PART_SUFFIXES:
        return ".".join(labels[-3:])
    return ".".join(labels[-2:]) if len(labels) >= 2 else host


def looks_like_stream(url: str, stream_hosts: set[str]) -> bool:
    """Filter page URLs down to likely stream endpoints."""
    parts = urlsplit(url)
    if parts.path.casefold().endswith(AUDIO_EXTENSIONS):
        return True
    return _base_domain(parts.hostname or "") in stream_hosts


def identity_score(station: dict, url: str, icy_name: str = "") -> int:
    """Score how strongly a candidate URL looks like this station's stream."""
    values = (str(station.get("name") or ""), str(station.get("id") or ""))
    compact_keys: set[str] = set()
    tokens: set[str] = set()
    for value in values:
        key = _compact(value)
        if len(key) >= 3:
            compact_keys.add(key)
        for token in re.findall(r"[^\W_]+", value.casefold()):
            if len(token) >= 2 and token not in GENERIC_NAME_TOKENS:
                tokens.add(token)

    hay_url = _compact(url)
    hay_icy = _compact(icy_name)
    score = 0
    if any(key in hay_url for key in compact_keys):
        score += 20
    if hay_icy:
        if any(key == hay_icy for key in compact_keys):
            score += 40
        elif any(key in hay_icy for key in compact_keys):
            score += 15
    for token in tokens:
        if token in hay_url:
            score += 5
        if hay_icy and token in hay_icy:
            score += 5
    return score


def _fetch_text(
    url: str,
    timeout: int,
    max_bytes: int,
    content_types: set[str],
    lenient_js: bool = False,
) -> tuple[str, str] | None:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            final_url = str(response.geturl() or url)
            if not final_url.casefold().startswith("https://"):
                return None
            content_type = response.headers.get_content_type()
            if content_type not in content_types:
                if not (
                    lenient_js
                    and content_type in {"", "text/html"}
                    and urlsplit(url).path.casefold().endswith(".js")
                ):
                    return None
            data = response.read(max_bytes + 1)
            if not data:
                return None
            charset = response.headers.get_content_charset() or "utf-8"
            try:
                text = data[:max_bytes].decode(charset, errors="replace")
            except LookupError:
                text = data[:max_bytes].decode("utf-8", errors="replace")
            return text, final_url
    except (
        urllib.error.HTTPError,
        urllib.error.URLError,
        http.client.HTTPException,
        TimeoutError,
        OSError,
        ValueError,
    ):
        return None


def discover_stream_url(
    station: dict,
    timeout: int,
    occupied_urls: set[str],
    stream_hosts: set[str],
) -> tuple[str, ProbeResult] | None:
    """Look for a working replacement stream URL on the station's site."""
    homepage = str(station.get("homepage") or "")
    if not is_safe_https_url(homepage):
        return None
    page = _fetch_text(homepage, timeout, MAX_HOMEPAGE_BYTES, HTML_CONTENT_TYPES)
    if page is None:
        return None
    page_text, final_homepage = page
    documents = [page_text]
    for script_url in extract_script_urls(page_text, final_homepage):
        script = _fetch_text(
            script_url,
            timeout,
            MAX_SCRIPT_BYTES,
            SCRIPT_CONTENT_TYPES,
            lenient_js=True,
        )
        if script is not None:
            documents.append(script[0])

    current_url = str(station.get("url") or "")
    seen = {current_url}
    candidates: list[tuple[int, str]] = []
    for text in documents:
        for url in extract_candidate_urls(text):
            if url in seen or url in occupied_urls:
                continue
            if not looks_like_stream(url, stream_hosts):
                continue
            seen.add(url)
            candidates.append((identity_score(station, url), url))

    candidates.sort(key=lambda item: (-item[0], item[1]))
    matches: list[tuple[int, int, str, ProbeResult]] = []
    for _pre_score, url in candidates[:MAX_DISCOVERY_CANDIDATES]:
        result = probe(url, timeout)
        if not result.ok:
            continue
        score = identity_score(station, url, result.icy_name)
        if score <= 0:
            continue
        matches.append((score, result.bitrate_kbps or 0, url, result))

    if not matches:
        return None
    matches.sort(key=lambda item: (-item[0], -item[1], item[2]))
    if len(matches) > 1 and matches[0][:2] == matches[1][:2]:
        return None
    return matches[0][2], matches[0][3]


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


@dataclass
class StationCheck:
    station: dict
    result: ProbeResult
    warnings: list[str]
    discovered_url: str | None = None
    discovered_result: ProbeResult | None = None


def _stream_hosts(stations: list[dict]) -> set[str]:
    hosts: set[str] = set()
    for station in stations:
        host = urlsplit(str(station.get("url", ""))).hostname or ""
        base = _base_domain(host)
        if base:
            hosts.add(base)
    return hosts


def check_stations(
    stations: list[dict], timeout: int, discover: bool = True
) -> list[StationCheck]:
    occupied_urls = {str(station.get("url", "")) for station in stations}
    stream_hosts = _stream_hosts(stations)
    rows: list[StationCheck] = []
    for station in stations:
        result = probe(station["url"], timeout)
        row = StationCheck(station, result, describe_mismatches(station, result))
        if discover and not result.ok:
            found = discover_stream_url(station, timeout, occupied_urls, stream_hosts)
            if found is not None:
                row.discovered_url, row.discovered_result = found
        rows.append(row)
    return rows


def apply_discoveries(rows: list[StationCheck], today: str) -> None:
    """Update stations in place when a failed check found a replacement URL."""
    for row in rows:
        if row.result.ok or not row.discovered_url or row.discovered_result is None:
            continue
        station = row.station
        old_url = station["url"]
        new_result = row.discovered_result
        station["url"] = row.discovered_url
        if new_result.codec:
            station["codec"] = new_result.codec
        if new_result.bitrate_kbps:
            station["bitrate_kbps"] = new_result.bitrate_kbps
        station["status"] = "working"
        station["last_checked"] = today
        detail = f"updated {old_url} -> {row.discovered_url}"
        if new_result.detail:
            detail += f" ({new_result.detail})"
        row.result = ProbeResult(
            True,
            detail,
            codec=new_result.codec,
            bitrate_kbps=new_result.bitrate_kbps,
            icy_name=new_result.icy_name,
        )
        row.warnings = describe_mismatches(station, row.result)
        row.discovered_url = None
        row.discovered_result = None


def render_report(rows: list[StationCheck], today: str) -> str:
    lines = [
        f"# Stream check — {today}",
        "",
        "| Station | Result | Details |",
        "| --- | --- | --- |",
    ]
    for row in rows:
        result = row.result
        mark = "✅" if result.ok else "❌"
        details = [result.detail, *row.warnings]
        if row.discovered_url and row.discovered_result is not None:
            details.append(
                f"run with --write to update to {row.discovered_url} "
                f"({row.discovered_result.detail})"
            )
        name = str(row.station["name"]).replace("|", "\\|")
        lines.append(f"| {name} | {mark} | {'; '.join(details)} |")

    working = sum(1 for row in rows if row.result.ok)
    lines.extend(["", f"**{working}/{len(rows)} streams reachable.**"])
    return "\n".join(lines) + "\n"


def record_results(rows: list[StationCheck], today: str) -> None:
    """Persist status and last_checked back to stations.yml."""
    for row in rows:
        row.station["status"] = "working" if row.result.ok else "dead"
        row.station["last_checked"] = today

    stations = [row.station for row in rows]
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
    parser.add_argument(
        "--write", action="store_true", help="record status, date and discovered URLs"
    )
    parser.add_argument(
        "--no-discover", action="store_true", help="do not look for moved stream URLs"
    )
    parser.add_argument(
        "--timeout", type=int, default=DEFAULT_TIMEOUT, help="per-stream timeout in seconds"
    )
    args = parser.parse_args()
    if args.timeout <= 0:
        parser.error("--timeout must be a positive number of seconds")

    stations = load_stations()
    rows = check_stations(stations, args.timeout, discover=not args.no_discover)
    today = dt.date.today().isoformat()

    if args.write:
        apply_discoveries(rows, today)
    print(render_report(rows, today), end="")

    if args.write:
        record_results(rows, today)

    return 0 if all(row.result.ok for row in rows) else 1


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
