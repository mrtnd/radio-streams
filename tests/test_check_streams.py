import random
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import check_streams as cs


class UrlExtractionTests(unittest.TestCase):
    def test_extracts_escaped_json_and_entities(self):
        text = r'var u="https:\/\/kexp.streamguys1.com\/kexp160.aac?x=1\u0026y=2";'
        self.assertEqual(
            cs.extract_candidate_urls(text),
            ["https://kexp.streamguys1.com/kexp160.aac?x=1&y=2"],
        )

    def test_extracts_protocol_relative_and_trims_punctuation(self):
        text = 'src="//play.global.audio/energy-90s.aac?dist=x");'
        self.assertEqual(
            cs.extract_candidate_urls(text),
            ["https://play.global.audio/energy-90s.aac?dist=x"],
        )

    def test_rejects_unsafe_urls(self):
        text = (
            "http://example.com/a.mp3 "
            "https://localhost/a.mp3 "
            "https://127.0.0.1/a.mp3 "
            "https://[::1]/a.mp3 "
            "https://user:pw@example.com/a.mp3 "
            "https://example.com:99999/a.mp3 "
            "https://example.com/a.mp3"
        )
        self.assertEqual(cs.extract_candidate_urls(text), ["https://example.com/a.mp3"])

    def test_extract_script_urls_limits_to_same_site(self):
        page = (
            '<script src="/a.js"></script>'
            '<script src="https://cdn.kexp.org/b.js"></script>'
            '<script src="https://evil.example/x.js"></script>'
            '<script src="//kexp.org/c.js"></script>'
            "<script src='http://kexp.org/insecure.js'></script>"
        )
        self.assertEqual(
            cs.extract_script_urls(page, "https://www.kexp.org/"),
            [
                "https://www.kexp.org/a.js",
                "https://cdn.kexp.org/b.js",
                "https://kexp.org/c.js",
            ],
        )

    def test_extract_script_urls_ignores_malformed_src(self):
        page = '<script src="//[bad"></script><script src="http://[bad"></script><script src="/ok.js"></script>'
        self.assertEqual(
            cs.extract_script_urls(page, "https://example.com/"),
            ["https://example.com/ok.js"],
        )

    def test_looks_like_stream(self):
        hosts = {"streamguys1.com", "global.audio"}
        self.assertTrue(cs.looks_like_stream("https://example.com/a.mp3", hosts))
        self.assertFalse(cs.looks_like_stream("https://example.com/a.jpg", hosts))
        self.assertTrue(cs.looks_like_stream("https://play.global.audio/city128", hosts))

    def test_identity_score(self):
        kexp = {"id": "kexp", "name": "KEXP"}
        self.assertGreater(
            cs.identity_score(kexp, "https://kexp.streamguys1.com/kexp160.aac"),
            0,
        )
        self.assertEqual(
            cs.identity_score(kexp, "https://example.com/other.aac"),
            0,
        )
        radio1 = {"id": "radio-1", "name": "Radio 1"}
        exact = cs.identity_score(
            radio1,
            "https://example.com/radio1.aac",
            icy_name="Radio 1",
        )
        sibling = cs.identity_score(
            radio1,
            "https://example.com/radio1rock.aac",
            icy_name="Radio 1 Rock",
        )
        self.assertGreater(exact, sibling)


class DiscoveryTests(unittest.TestCase):
    def test_discovery_picks_highest_quality_match(self):
        station = {
            "id": "kexp",
            "name": "KEXP",
            "url": "https://kexp-mp3-128.streamguys1.com/kexp128.mp3",
            "homepage": "https://kexp.org",
        }
        page = '<script src="/static/main.js"></script>'
        script = (
            r'var low="https:\/\/kexp.streamguys1.com\/kexp64.aac";'
            'var high="https://kexp.streamguys1.com/kexp160.aac";'
        )

        def fake_fetch(url, *_args, **_kwargs):
            if url == "https://kexp.org":
                return page, "https://kexp.org/"
            if url == "https://kexp.org/static/main.js":
                return script, url
            return None

        def fake_probe(url, _timeout):
            if url.endswith("kexp160.aac"):
                return cs.ProbeResult(True, "AAC · 162 kbps", "AAC", 162)
            if url.endswith("kexp64.aac"):
                return cs.ProbeResult(True, "AAC · 65 kbps", "AAC", 65)
            return cs.ProbeResult(False, "HTTP 502")

        with (
            mock.patch.object(cs, "_fetch_text", side_effect=fake_fetch),
            mock.patch.object(cs, "probe", side_effect=fake_probe),
        ):
            found = cs.discover_stream_url(
                station,
                timeout=1,
                occupied_urls={station["url"]},
                stream_hosts={"streamguys1.com"},
            )
        self.assertIsNotNone(found)
        assert found is not None
        self.assertEqual(
            found[0], "https://kexp.streamguys1.com/kexp160.aac"
        )
        self.assertEqual(found[1].bitrate_kbps, 162)

    def test_discovery_rejects_ambiguous_matches(self):
        station = {
            "id": "example",
            "name": "Example Radio",
            "url": "https://old.example.com/stream.mp3",
            "homepage": "https://example.com",
        }
        page = (
            '<audio src="https://example.com/example-a.aac"></audio>'
            '<audio src="https://example.com/example-b.aac"></audio>'
        )

        def fake_fetch(url, *_args, **_kwargs):
            if url == "https://example.com":
                return page, url
            return None

        def fake_probe(url, _timeout):
            return cs.ProbeResult(True, "AAC · 128 kbps", "AAC", 128)

        with (
            mock.patch.object(cs, "_fetch_text", side_effect=fake_fetch),
            mock.patch.object(cs, "probe", side_effect=fake_probe),
        ):
            found = cs.discover_stream_url(
                station,
                timeout=1,
                occupied_urls={station["url"]},
                stream_hosts=set(),
            )
        self.assertIsNone(found)

    def test_apply_discoveries_updates_station_metadata(self):
        station = {
            "id": "kexp",
            "name": "KEXP",
            "url": "https://old.example/kexp.mp3",
            "codec": "MP3",
            "bitrate_kbps": 128,
            "status": "dead",
            "last_checked": "2026-12-01",
        }
        row = cs.StationCheck(
            station,
            cs.ProbeResult(False, "HTTP 502"),
            [],
            discovered_url="https://new.example/kexp160.aac",
            discovered_result=cs.ProbeResult(True, "AAC · 162 kbps", "AAC", 162),
        )
        cs.apply_discoveries([row], "2026-12-19")
        self.assertEqual(station["url"], "https://new.example/kexp160.aac")
        self.assertEqual(station["codec"], "AAC")
        self.assertEqual(station["bitrate_kbps"], 162)
        self.assertEqual(station["status"], "working")
        self.assertEqual(station["last_checked"], "2026-12-19")
        self.assertTrue(row.result.ok)
        self.assertIn("updated", row.result.detail)
        self.assertEqual(row.warnings, [])


class FuzzTests(unittest.TestCase):
    def test_url_parsers_never_crash_on_fuzzy_input(self):
        rng = random.Random(20261219)
        pieces = [
            "https://",
            "http://",
            "HTTPS://",
            "//",
            "\\/",
            "https:\\/\\/",
            "example.com",
            "kexp.streamguys1.com",
            "kexp160.aac",
            ".mp3",
            "?a=1",
            "&amp;",
            "&lt;",
            "\"",
            "'",
            "<",
            ">",
            " ",
            "\n",
            "\x00",
            "ж",
            "[",
            "]",
            "<script src=",
            "</script>",
        ]
        alphabet = pieces + list("abc/.:?&='\"<> \t\n0123456789")
        for _ in range(1000):
            if rng.random() < 0.5:
                text = "".join(rng.choice(pieces) for _ in range(rng.randint(0, 80)))
            else:
                text = "".join(rng.choice(alphabet) for _ in range(rng.randint(0, 120)))
            for url in cs.extract_candidate_urls(text):
                self.assertTrue(cs.is_safe_https_url(url), url)
            for url in cs.extract_script_urls(text, "https://example.com/"):
                self.assertTrue(cs.is_safe_https_url(url), url)


if __name__ == "__main__":
    unittest.main()
