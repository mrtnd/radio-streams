# Bulgarian radio streams

Small, verified collection of **direct** stream URLs for Bulgarian radio
stations. Every entry is checked automatically each week, so the list stays
usable instead of rotting into dead links.

- Copy a URL straight into a player — no player pages, ads, or JavaScript.
- Quality metadata (codec, bitrate, genre) is listed per station.
- No expiring tokens, no geo-playlist wrappers, HTTPS wherever available.

## Stations

<!-- BEGIN GENERATED: stations -->

> Last verified **2026-12-13**. All 13 streams reachable.

| Station | Genre | Codec | Bitrate | Status | Stream URL | Notes |
| --- | --- | --- | --- | --- | --- | --- |
| [Avtoradio](https://avtoradio.bg) | Top 40 | AAC | 128 kbps | ✅ | `https://playerservices.streamtheworld.com/api/livestream-redirect/AVTORADIOAAC_H.aac` | — |
| [Energy 90s](https://radioenergy.bg) | Pop | AAC | 48 kbps | ✅ | `https://play.global.audio/energy-90s.aac` | Low quality source (48 kbps); the only sub-128 kbps stream here. |
| [Magic FM](https://magic.bg) | Pop | MP3 | 128 kbps | ✅ | `https://nova-radio.neterra.tv/magicfm` | — |
| [Magic Party](https://novaradiogroup.bg) | Pop | MP3 | 128 kbps | ✅ | `https://nova-radio.neterra.tv/magicparty` | No standalone website. |
| [Radio 1](https://radio1.bg) | Classic Hits | AAC | 128 kbps | ✅ | `https://playerservices.streamtheworld.com/api/livestream-redirect/RADIO_1AAC_H.aac` | — |
| [Radio 1 Rock](https://radio1rock.bg) | Rock | AAC | 128 kbps | ✅ | `https://playerservices.streamtheworld.com/api/livestream-redirect/RADIO_1_ROCKAAC_H.aac` | — |
| [Radio City](https://city.bg) | Pop | MP3 | 128 kbps | ✅ | `https://play.global.audio/city128` | — |
| [Radio Energy](https://radioenergy.bg) | Hot AC | AAC | 128 kbps | ✅ | `https://playerservices.streamtheworld.com/api/livestream-redirect/RADIO_ENERGYAAC_H.aac` | Formerly branded NRJ. |
| [Radio Veronika](https://radioveronika.bg) | International | AAC | 128 kbps | ✅ | `https://playerservices.streamtheworld.com/api/livestream-redirect/RADIO_VERONIKAAAC_H.aac` | — |
| [Radio Vitosha](https://radiovitosha.com) | Pop | MP3 | 128 kbps | ✅ | `https://nova-radio.neterra.tv/vitosha` | — |
| [The Voice](https://thevoice.bg) | Pop | MP3 | 128 kbps | ✅ | `https://nova-radio.neterra.tv/thevoice` | — |
| [Veselina](https://radioveselina.bg) | Pop-Folk | MP3 | 128 kbps | ✅ | `https://nova-radio.neterra.tv/veselina` | — |
| [Veselina Folk](https://novaradiogroup.bg) | Folklore | MP3 | 128 kbps | ✅ | `https://nova-radio.neterra.tv/veselinafolk` | No standalone website. |

<!-- END GENERATED: stations -->

`Status` reflects the last automated check: ✅ working, ❌ reported down,
❔ not checked yet. Streams may still be region-limited; see
[Stream URL types](#stream-url-types).

## Playlists

Import these into VLC, mpv, or a mobile player to get every station at once.

- [`playlists/all.m3u`](playlists/all.m3u) — all streams.
- [`playlists/high-quality.m3u`](playlists/high-quality.m3u) — 128 kbps and above.

## How to listen

**VLC** — *Media → Open Network Stream…* and paste a URL, or open a playlist
file directly.

**mpv**

```sh
mpv https://play.global.audio/city128
```

**ffmpeg** — record 10 minutes without re-encoding:

```sh
ffmpeg -i https://play.global.audio/city128 -t 600 -c copy radio-city.mp3
```

**Mobile** — VLC, Transistor (Android), or any app that accepts a stream URL
or an M3U playlist.

## Stream URL types

Different broadcasters expose streams differently, which matters when a link
stops working:

| Type | Example host | Notes |
| --- | --- | --- |
| Icecast/Shoutcast direct | `play.global.audio`, `nova-radio.neterra.tv` | Stable; responds with `icy-*` headers. Neterra streams may be region-limited. |
| StreamTheWorld redirect | `playerservices.streamtheworld.com` | Returns a `302` to a rotating CDN host. Always store the redirect URL, never the resolved host. |

All stream URLs in this repo are direct stream endpoints, not web player pages.
They are intended for personal listening and not for redistribution.

## Formats and quality

- **MP3 / AAC** — both are lossy and widely supported. AAC generally sounds
  better at the same bitrate; MP3 is more universally compatible.
- **128 kbps** is the practical quality floor for stereo music radio and is
  the threshold used by `high-quality.m3u`.
- Streams below 128 kbps are still listed but flagged in the `Notes` column so
  the quality trade-off is explicit.

## Verifying streams

```sh
pip install -r requirements.txt
python3 scripts/check_streams.py            # read-only report
python3 scripts/check_streams.py --write    # also record status + date
```

A scheduled GitHub Action runs the checker every Monday and opens (or comments
on) an issue when a stream goes down. Dead entries stay in the list with a ❌
until someone replaces or removes them.

## Contributing

1. Find a **direct** stream URL — the URL a player uses, not a station website
   or embed page. HTTPS is required; expiring tokens and DRM are not accepted.
2. Add the station to [`stations.yml`](stations.yml).
3. Run `python3 scripts/build_docs.py` to regenerate the README table and
   playlists.
4. Open a pull request.

`stations.yml` is the only file you should edit by hand; the README table and
`playlists/` are generated from it.

| Field | Required | Description |
| --- | --- | --- |
| `id` | yes | Lowercase slug, unique, stable. |
| `name` | yes | Display name. |
| `url` | yes | Direct HTTPS stream URL. |
| `codec` | yes | `MP3`, `AAC`, `OGG`, `FLAC`, or `HLS`. |
| `bitrate_kbps` | yes | Nominal bitrate as a number. |
| `genre` | yes | Short genre label. |
| `country` | yes | Country name. |
| `language` | yes | Primary spoken language. |
| `homepage` | no | Station website. |
| `notes` | no | Caveats such as region limits or low bitrate. |
| `status` | yes | `working`, `dead`, or `unknown`; set by the checker. |
| `last_checked` | yes | ISO date, set by the checker. |

Prefer streams at 128 kbps or higher, and verify a new stream plays before
submitting.

## Repository layout

```
stations.yml            source of truth (edit this)
README.md               generated station table + docs
playlists/              generated M3U playlists
scripts/build_docs.py   regenerates README table and playlists
scripts/check_streams.py validates streams and updates status
.github/workflows/      CI and weekly stream checks
```

## Disclaimer

This repository only links to publicly available streams. All audio content is
owned by and © the respective broadcasters; nothing is hosted or re-streamed
here. Link availability and regional restrictions are controlled by the
broadcasters.

## License

The list, metadata, and documentation are released under
[CC0 1.0](LICENSE). Stream content itself is not covered by this license.
