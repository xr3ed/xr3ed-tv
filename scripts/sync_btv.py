#!/usr/bin/env python3
"""
sync_btv.py
Generator playlist xr3ed-btv.m3u dan XMLTV EPG xr3ed-btv.xml untuk repo xr3ed/xr3ed-tv.
Mengambil katalog terdekripsi dari btv-resolver-worker (5 akun hybrid pool),
memvalidasi saluran 24/7 prioritas lewat /probe-batch sambil mempertahankan seluruh
kategori Live Event & Liga secara utuh, dan mendistribusikan URL stream (/s & /ev + /lic).
"""

import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
import xml.sax.saxutils as saxutils
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from epg_helper import append_info_epg, append_match_epg, finalize_xmltv

WIB = timezone(timedelta(hours=7))
RAW_BASE = "https://raw.githubusercontent.com/xr3ed/xr3ed-tv/main"

GROUP_INFO = "📢 INFO"
TG_LINK = f"{RAW_BASE}/assets/info_telegram.m3u8"
TG_LOGO = f"{RAW_BASE}/assets/telegram.png"
COFFEE_LINK = f"{RAW_BASE}/assets/info_qris.m3u8"
COFFEE_LOGO = f"{RAW_BASE}/assets/coffee.png"

CATEGORY_LABELS = {
    "EVENT HOT": "🔥 EVENT HOT",
    "🔴LIVE EVENT NOW 1🔴": "🔴 LIVE EVENT NOW 1",
    "🔴LIVE EVENT NOW 2🔴": "🔴 LIVE EVENT NOW 2",
    "🟡LIVE EVENT RBTV🟡": "🟡 LIVE EVENT RBTV",
    "🔵LIVE EVENT JALA🔵": "🔵 LIVE EVENT JALA",
    "🟢LIVE EVENT APP & 90s🟢": "🟢 LIVE EVENT APP & 90s",
    "🟢LIVE EVENT KOI & GLTV🔵": "🟢 LIVE EVENT KOI & GLTV",
    "🔴LIVE EVENT | XOILACZ🔴": "🔴 LIVE EVENT XOILACZ",
    "🔔JADWAL LIVE (UPCOMING)": "🔔 JADWAL LIVE (UPCOMING)",
    "🔥LIVE EVENT | FIGHT🥊": "🥊 LIVE EVENT FIGHT",
    "LIVE EVENT | BULUTANGKIS 🏸": "🏸 LIVE EVENT BULUTANGKIS",
    "LIVE EVENT | VOLI 🏐": "🏐 LIVE EVENT VOLI",
    "LIVE EVENT | NBA-MLB-NFL": "🏀 LIVE EVENT NBA-MLB-NFL",
    "LIVE EVENT | TENNIS 🎾": "🎾 LIVE EVENT TENNIS",
    "🇮🇩BRI SUPER LEAGUE | BONE TV": "🇮🇩 BRI SUPER LEAGUE",
    "🇮🇩CHAMPIONSHIP LIGA 2 INDONESIA | BONE TV": "🇮🇩 LIGA 2 INDONESIA",
    "🟢AFC U20 Asian Cup | BONE TV🟢": "🟢 AFC U20 ASIAN CUP",
    "CHANNEL |  MOTOGP & F1": "🏎️ MOTOGP & F1",
    "LIGA CHAMPION🏆": "🏆 LIGA CHAMPION",
    "🏴󠁧󠁢󠁥󠁮󠁧󠁿LIGA INGGRIS": "🏴󠁧󠁢󠁥󠁮󠁧󠁿 LIGA INGGRIS",
    "🇪🇸LIGA SPANYOL": "🇪🇸 LIGA SPANYOL",
    "🇮🇹LIGA ITALIA": "🇮🇹 LIGA ITALIA",
    "🇩🇪LIGA JERMAN": "🇩🇪 LIGA JERMAN",
    "🇳🇱LIGA BELANDA EREDIVISIE": "🇳🇱 LIGA BELANDA",
    "INDONESIA TV": "🇮🇩 NASIONAL",
    "DENS TV": "📺 DENS TV",
    "DUNGU TV": "📡 DTV FEED",
    "VIP - SPORTS ⭐": "⭐ VIP SPORTS",
    "BEIN SPORTS TV": "🏆 BEIN SPORTS",
    "SKY SPORTS TV": "📡 SKY SPORTS",
    "SPORTS BONE TV 2 🔵": "⚽ SPORTS 2",
    "SPORTS BONE TV 3 🔵": "🏟️ SPORTS 3",
    "MOVIES 🇮🇩": "🎬 MOVIES",
    "HBO GROUP": "🎭 HBO GROUP",
    "🇺🇸 USA TV | MOVIES": "🇺🇸 USA MOVIES",
    "MALAYSIA": "🇲🇾 MALAYSIA",
    "ASTRO TV": "📡 ASTRO TV",
    "MALAYSIA 2 BACKUP": "🇲🇾 MALAYSIA BACKUP",
    "🇺🇸 USA TV": "🇺🇸 USA TV",
    "🏴󠁧󠁢󠁥󠁮󠁧󠁿UK GENERAL-NEWS-SKY CINEMA | BONE TV 🇮🇩": "🇬🇧 UK TV",
    "🏴󠁧󠁢󠁥󠁮󠁧󠁿UK DOCUMENTARY & LIFESTYLE | BONE TV 🇮🇩": "🇬🇧 UK DOCUMENTARY",
    "🇹🇭 THAILAND TV | BONE 🇮🇩": "🇹🇭 THAILAND",
    "🇵🇹 PORTUGAL TV | BONE TV 🇮🇩": "🇵🇹 PORTUGAL",
    "🇮🇳 🇧🇩 INDIA - BANGLA TV": "🇮🇳 INDIA - BANGLA",
    "🇸🇦 ARABIC TV (TIMUR TENGAH) 👳‍♀️": "🇸🇦 ARABIC TV",
}

CATEGORY_ORDER = list(CATEGORY_LABELS.keys())
CATEGORY_ORDER_INDEX = {k: i for i, k in enumerate(CATEGORY_ORDER)}

# Probe hanya kategori TV 24/7 utama agar live event yang belum kickoff tidak terhapus
PRIORITY_PROBE_GROUPS = {
    "INDONESIA TV",
    "DENS TV",
    "VIP - SPORTS ⭐",
    "BEIN SPORTS TV",
    "SKY SPORTS TV",
    "CHANNEL |  MOTOGP & F1",
    "MOVIES 🇮🇩",
    "HBO GROUP",
    "MALAYSIA",
    "ASTRO TV",
}

SPORT_POSTERS = {
    "football": "football.png",
    "soccer": "football.png",
    "liga": "football.png",
    "league": "football.png",
    "basketball": "basketball.png",
    "fiba": "basketball.png",
    "nba": "basketball.png",
    "tennis": "tennis.png",
    "baseball": "baseball.png",
    "mlb": "baseball.png",
    "cricket": "cricket.png",
    "motorsport": "motorsport.png",
    "f1": "motorsport.png",
    "motogp": "motorsport.png",
    "rugby": "rugby.png",
    "badminton": "badminton.png",
    "bwf": "badminton.png",
    "bulutangkis": "badminton.png",
    "volleyball": "volleyball.png",
    "voli": "volleyball.png",
    "fighting": "fighting.png",
    "ufc": "fighting.png",
    "boxing": "fighting.png",
    "muay": "fighting.png",
    "golf": "golf.png",
    "cycling": "cycling.png",
    "handball": "handball.png",
}

STATUS_BRACKET_RE = re.compile(
    r"^\s*(?:🔴\s*)?\[(?:🔴\s*LIVE|⏰\s*UPCOMING|⏳\s*UPCOMING|LIVE)[^\]]*\]\s*(?:⏰\s*\d{1,2}:\d{2}\s*WIB\s*)?(?:\d{1,2}:\d{2}\s*WIB(?:\s+\d{1,2}/\d{1,2})?\s*-\s*)?",
    re.IGNORECASE,
)
LEAGUE_BRACKET_RE = re.compile(r"^\s*\[([^\]]+)\]\s*(.+)$")
TRAILING_TAG_RE = re.compile(r"\s*\[(?:RBTV|App|90S|GL|ODI|SEA|LNS|Zhubo|HOST[^\]]*)\]\s*$", re.IGNORECASE)
UPCOMING_TIME_RE = re.compile(r"(?:\[⏰\s*UPCOMING\s*([^\]]+)\]|⏰\s*(\d{1,2}:\d{2})\s*WIB|(\d{1,2}:\d{2})\s*WIB)", re.IGNORECASE)


def clean_env(name: str, default: str = "") -> str:
    return (os.environ.get(name, default) or "").strip()


WORKER_URLS = [
    u.strip().rstrip("/")
    for u in clean_env("BTV_WORKER_URLS").split(",")
    if u.strip()
]
WORKER_WEIGHTS_RAW = clean_env("BTV_WORKER_WEIGHTS")
EVENT_WEIGHTS_RAW = clean_env("BTV_EVENT_WEIGHTS")
WORKER_KEY = clean_env("BTV_WORKER_KEY")
OUTPUT_FILE = clean_env("BTV_OUTPUT", "xr3ed-btv.m3u") or "xr3ed-btv.m3u"
PROBE_ALL = clean_env("BTV_PROBE_ALL", "0") == "1"


def parse_weights(raw: str, min_val: int = 0) -> list[int]:
    parsed: list[int] = []
    if not raw:
        return parsed
    for tok in raw.split(","):
        tok = tok.strip()
        if not tok:
            continue
        try:
            parsed.append(max(min_val, int(tok)))
        except ValueError:
            parsed.append(max(min_val, 1))
    return parsed


def check_healthy_workers(urls: list[str]) -> list[tuple[int, str, int]]:
    weights_parsed = parse_weights(WORKER_WEIGHTS_RAW, min_val=1)
    if len(urls) <= 1:
        return [(i, u, weights_parsed[i] if i < len(weights_parsed) else 1) for i, u in enumerate(urls)]

    def probe_one(item: tuple[int, str]) -> tuple[int, str, bool]:
        idx, base = item
        req = urllib.request.Request(
            f"{base}/health",
            headers={"User-Agent": "xr3ed-tv-sync/1.0"},
            method="GET",
        )
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                return idx, base, bool(resp.status == 200 and data.get("ok") and data.get("configured"))
        except Exception:
            return idx, base, False

    healthy: list[tuple[int, str, int]] = []
    with ThreadPoolExecutor(max_workers=min(8, len(urls))) as ex:
        for idx, base, ok in ex.map(probe_one, enumerate(urls)):
            if ok:
                w = weights_parsed[idx] if idx < len(weights_parsed) else 1
                healthy.append((idx, base, w))
    if not healthy:
        for idx, base in enumerate(urls):
            w = weights_parsed[idx] if idx < len(weights_parsed) else 1
            healthy.append((idx, base, w))
    healthy.sort(key=lambda x: (-x[2], x[0]))
    return healthy


def build_weighted_pool(healthy_workers: list[tuple[str, int]]) -> list[str]:
    if not healthy_workers:
        return []
    max_w = max(w for _, w in healthy_workers)
    pool: list[str] = []
    for rnd in range(max_w):
        for base, w in healthy_workers:
            if rnd < w:
                pool.append(base)
    return pool


def build_event_pool(
    healthy_indexed: list[tuple[int, str, int]],
    total_urls: int,
    fallback_pool: list[str],
) -> list[str]:
    """Fokuskan stream proxy segmen (/ev & /ev-seg) ke Worker slot 3-5 (indeks >= 2)."""
    ev_weights = parse_weights(EVENT_WEIGHTS_RAW, min_val=0)
    dedicated: list[tuple[str, int]] = []
    for idx, base, w in healthy_indexed:
        if ev_weights:
            ew = ev_weights[idx] if idx < len(ev_weights) else 1
        elif total_urls > 2:
            ew = w if idx >= 2 else 0
        else:
            ew = w
        if ew > 0:
            dedicated.append((base, ew))
    return build_weighted_pool(dedicated) or fallback_pool


def fetch_catalog(workers: list[str]) -> tuple[dict, str]:
    if not workers or not WORKER_KEY:
        raise RuntimeError("BTV_WORKER_URLS atau BTV_WORKER_KEY belum diset.")

    last_err = None
    for base in workers:
        req = urllib.request.Request(
            f"{base}/catalog",
            headers={
                "X-Worker-Key": WORKER_KEY,
                "User-Agent": "xr3ed-tv-sync/1.0",
            },
            method="GET",
        )
        try:
            with urllib.request.urlopen(req, timeout=25) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                if data.get("ok") and data.get("channels"):
                    return data, base
        except Exception as exc:
            last_err = exc
    raise RuntimeError(f"Semua Worker gagal merespons /catalog: {last_err}")


def should_probe_channel(ch: dict) -> bool:
    if ch.get("isEvent") or ch.get("isLiveEvent") or ch.get("isUpcomingEvent"):
        return False
    if PROBE_ALL:
        return True
    return (ch.get("group") or "").strip() in PRIORITY_PROBE_GROUPS


def probe_and_filter_channels(channels: list[dict], workers: list[str]) -> list[dict]:
    probe_targets = [c for c in channels if should_probe_channel(c)]
    if not probe_targets or not workers:
        return channels

    batches: list[tuple[int, list[str]]] = []
    batch_size = 8
    for i in range(0, len(probe_targets), batch_size):
        batches.append((i // batch_size, [c["id"] for c in probe_targets[i:i + batch_size]]))

    probe_map: dict[str, dict] = {}

    def run_batch(item: tuple[int, list[str]]) -> list[dict]:
        b_idx, ids = item
        base = workers[b_idx % len(workers)]
        payload = json.dumps({"ids": ids}).encode("utf-8")
        req = urllib.request.Request(
            f"{base}/probe-batch",
            data=payload,
            headers={
                "X-Worker-Key": WORKER_KEY,
                "Content-Type": "application/json",
                "User-Agent": "xr3ed-tv-sync/1.0",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                return data.get("results", []) if data.get("ok") else []
        except Exception:
            return []

    with ThreadPoolExecutor(max_workers=min(5, len(batches))) as ex:
        futures = [ex.submit(run_batch, b) for b in batches]
        for fut in as_completed(futures):
            for entry in fut.result():
                cid = entry.get("id")
                if cid:
                    probe_map[cid] = entry

    filtered = []
    removed = 0
    for ch in channels:
        if not should_probe_channel(ch):
            filtered.append(ch)
            continue
        res = probe_map.get(ch["id"])
        if res is None:
            filtered.append(ch)
            continue
        if not res.get("alive"):
            removed += 1
            continue

        updated = dict(ch)
        updated["mode"] = res.get("mode", ch.get("mode", "s"))
        updated["ext"] = res.get("ext", ch.get("ext", "m3u8"))
        updated["drm"] = res.get("drm")
        updated["headers"] = res.get("headers") or {}
        filtered.append(updated)

    print(f"Probe BoneTV selesai: {len(filtered)} aktif, {removed} saluran 24/7 mati disaring.", flush=True)
    return filtered


def clean_channel_parts(raw_name: str, is_scheduled_match: bool = False) -> tuple[str, str]:
    text = STATUS_BRACKET_RE.sub("", (raw_name or "").strip())
    text = TRAILING_TAG_RE.sub("", text).strip()
    league = ""
    m = LEAGUE_BRACKET_RE.match(text)
    if m:
        league = m.group(1).strip()
        inner = m.group(2).strip()
        if inner:
            if is_scheduled_match or " vs " in inner.lower():
                text = inner
            elif league:
                text = f"{league} • {inner}"
    return text or (raw_name or "").strip(), league


def fallback_sport_poster(ch: dict, league: str) -> str:
    text = f"{league} {ch.get('group', '')} {ch.get('name', '')}".lower()
    for kw, filename in SPORT_POSTERS.items():
        if kw in text:
            return f"{RAW_BASE}/assets/sports/{filename}"
    return f"{RAW_BASE}/assets/sports/sports.png"


def safe_encode_url(raw_url: str) -> str:
    try:
        parsed = urllib.parse.urlsplit(raw_url.strip())
        path = urllib.parse.quote(urllib.parse.unquote(parsed.path), safe="/:@-._~!$&'()*+,;=")
        return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, path, parsed.query, parsed.fragment))
    except Exception:
        return raw_url.strip().replace(" ", "%20")


def resolve_channel_poster(ch: dict, worker_base: str, league: str) -> str:
    logo_token = (ch.get("logoToken") or "").strip()
    if logo_token:
        return f"{worker_base}/img?t={urllib.parse.quote(logo_token, safe='')}"
    logo = (ch.get("logo") or "").replace('"', "").strip()
    if logo and "offline.png" not in logo.lower():
        return safe_encode_url(logo)
    if ch.get("isEvent") or ch.get("isLiveEvent"):
        return fallback_sport_poster(ch, league)
    return f"{RAW_BASE}/assets/sports/sports.png"


def format_short_kickoff(start_sec: int, raw_name: str, now_dt: datetime) -> str:
    if start_sec and start_sec > 0:
        dt = datetime.fromtimestamp(start_sec, tz=WIB)
        if dt.date() == now_dt.date():
            return dt.strftime("%H:%M")
        return dt.strftime("%d/%m %H:%M")
    m = UPCOMING_TIME_RE.search(raw_name or "")
    if m:
        val = (m.group(1) or m.group(2) or m.group(3) or "").split("WIB")[0].strip()
        if val:
            return val
    return "Upcoming"


def append_linear_epg(
    channels_xml: list[str],
    programmes_xml: list[str],
    seen_ids: set[str],
    tvg_id: str,
    display_name: str,
    logo: str,
    group_label: str,
    now_dt: datetime,
) -> None:
    if not tvg_id or tvg_id in seen_ids:
        return
    seen_ids.add(tvg_id)

    cid_esc = saxutils.escape(tvg_id)
    name_esc = saxutils.escape(display_name)
    logo_esc = saxutils.escape(logo or "")
    cat_esc = saxutils.escape(group_label)

    channels_xml.append(f'  <channel id="{cid_esc}">')
    channels_xml.append(f'    <display-name lang="id">{name_esc}</display-name>')
    channels_xml.append(f'    <display-name>{name_esc}</display-name>')
    if logo_esc:
        channels_xml.append(f'    <icon src="{logo_esc}" />')
    channels_xml.append("  </channel>")

    start_str = (now_dt - timedelta(hours=2)).strftime("%Y%m%d%H%M%S +0700")
    stop_str = (now_dt + timedelta(hours=24)).strftime("%Y%m%d%H%M%S +0700")
    prog_title = saxutils.escape(f"{display_name} • Live 24/7")
    desc_text = saxutils.escape(f"📺 Saluran: {display_name}\n📂 Kategori: {group_label}\n⚡ Status: Siaran Langsung 24/7")

    programmes_xml.append(f'  <programme start="{start_str}" stop="{stop_str}" channel="{cid_esc}">')
    programmes_xml.append(f'    <title lang="id">{prog_title}</title>')
    programmes_xml.append(f'    <title>{prog_title}</title>')
    programmes_xml.append(f'    <desc lang="id">{desc_text}</desc>')
    programmes_xml.append(f'    <category lang="id">{cat_esc}</category>')
    if logo_esc:
        programmes_xml.append(f'    <icon src="{logo_esc}" />')
    programmes_xml.append("  </programme>")


def resolve_group_label(c: dict) -> str:
    g_raw = (c.get("group") or "Lainnya").strip()
    if g_raw in CATEGORY_LABELS:
        return CATEGORY_LABELS[g_raw]
    cleaned = g_raw.replace("| BONE TV 🇮🇩", "").replace("| BONE TV", "").replace("| BONE 🇮🇩", "").strip()
    return cleaned or g_raw


def render_playlist_and_epg(
    data: dict,
    worker_base: str,
    active_workers: list[str],
    weighted_pool: list[str],
    event_pool: list[str],
) -> tuple[str, str]:
    raw_channels = probe_and_filter_channels(list(data.get("channels", [])), active_workers)
    categories = list(data.get("categories", []))
    raw_cat_rank = {c: i for i, c in enumerate(categories)}

    def group_sort_key(ch: dict) -> tuple:
        g_raw = (ch.get("group") or "Lainnya").strip()
        curated_idx = CATEGORY_ORDER_INDEX.get(g_raw)
        if curated_idx is not None:
            cat_pos = (0, curated_idx)
        elif "LIVE" in g_raw.upper() or "EVENT" in g_raw.upper():
            cat_pos = (1, raw_cat_rank.get(g_raw, 999))
        else:
            cat_pos = (2, raw_cat_rank.get(g_raw, 999))
        is_live_rank = 0 if ch.get("isLiveEvent") else 1
        start_sec = int(ch.get("startEpochSec") or 0)
        start_rank = start_sec if start_sec > 0 else 9_999_999_999
        return (cat_pos, is_live_rank, start_rank, int(ch.get("order") or 0))

    channels = sorted(raw_channels, key=group_sort_key)

    now_dt = datetime.now(WIB)
    epg_file = os.path.splitext(OUTPUT_FILE)[0] + ".xml"
    epg_url = f"{RAW_BASE}/{epg_file}"

    epg_channels: list[str] = []
    epg_programmes: list[str] = []
    epg_seen_ids: set[str] = {"xr3ed-telegram", "xr3ed-coffee"}
    append_info_epg(epg_channels, epg_programmes, now_dt, TG_LOGO, COFFEE_LOGO)

    active_cats_display = [GROUP_INFO]
    seen_cats_disp = {GROUP_INFO}
    for c in channels:
        g_disp = resolve_group_label(c)
        if g_disp not in seen_cats_disp:
            seen_cats_disp.add(g_disp)
            active_cats_display.append(g_disp)

    lines = [
        f'#EXTM3U url-tvg="{epg_url}" x-tvg-url="{epg_url}"',
        f"# XR3ED-BTV PLAYLIST — Updated: {now_dt.strftime('%Y-%m-%d %H:%M')} WIB",
        f"# Categories: {' | '.join(active_cats_display)}",
        "",
        f'#EXTINF:-1 tvg-id="xr3ed-telegram" tvg-name="📢 Gabung Telegram: t.me/CloudstreamXR" tvg-logo="{TG_LOGO}" group-title="{GROUP_INFO}",📢 Gabung Telegram: t.me/CloudstreamXR',
        TG_LINK,
        "",
        f'#EXTINF:-1 tvg-id="xr3ed-coffee" tvg-name="☕ Traktir Kopi: lynk.id/xr3ed" tvg-logo="{COFFEE_LOGO}" group-title="{GROUP_INFO}",☕ Traktir Kopi: lynk.id/xr3ed',
        COFFEE_LINK,
        "",
    ]

    pool = weighted_pool or active_workers
    seg_pool = event_pool or pool
    rotate_slot = int(time.time() // 300)
    used_tvg_ids: set[str] = {"xr3ed-telegram", "xr3ed-coffee"}

    for idx, ch in enumerate(channels):
        ch_id = ch["id"]
        ch_hash = sum(ord(c) for c in str(ch_id))
        raw_name = (ch.get("name") or ch_id).replace("\n", " ").strip()
        g_disp = resolve_group_label(ch).replace('"', "'")
        is_live = bool(ch.get("isLiveEvent"))
        is_upcoming = bool(ch.get("isUpcomingEvent"))
        is_event = bool(ch.get("isEvent") or is_live or is_upcoming)
        clean_name, league = clean_channel_parts(raw_name, is_scheduled_match=is_event)
        mode = ch.get("mode", "s")

        target_pool = seg_pool if mode == "ev" else pool
        worker_url = target_pool[(ch_hash + rotate_slot + idx) % len(target_pool)]
        start_sec = int(ch.get("startEpochSec") or 0)
        ts_ms = start_sec * 1000 if start_sec > 0 else 0

        if is_event and is_live:
            display_name = f"🔴 [LIVE] {clean_name}"
        elif is_event and is_upcoming:
            short_time = format_short_kickoff(start_sec, raw_name, now_dt)
            display_name = f"⏳ {short_time} {clean_name}"
        else:
            display_name = clean_name

        poster_url = resolve_channel_poster(ch, worker_base, league)

        raw_tvg = (ch.get("tvgId") or "").replace('"', "").strip()
        tvg_id = raw_tvg if (raw_tvg and raw_tvg not in used_tvg_ids) else f"btv-{ch_id}"
        used_tvg_ids.add(tvg_id)

        ext = ch.get("ext", "m3u8")

        if is_event:
            append_match_epg(
                epg_channels,
                epg_programmes,
                epg_seen_ids,
                tvg_id=tvg_id,
                display_name=display_name,
                logo=poster_url,
                now_dt=now_dt,
                ts_ms=ts_ms,
                is_live=is_live,
                match_title=clean_name,
                league=league or g_disp,
                sport_name="Sports",
                server_info=ch.get("dataSource") or "Hybrid Edge",
            )
        else:
            append_linear_epg(
                epg_channels,
                epg_programmes,
                epg_seen_ids,
                tvg_id=tvg_id,
                display_name=display_name,
                logo=poster_url,
                group_label=g_disp,
                now_dt=now_dt,
            )

        safe_name_attr = display_name.replace('"', "'")
        lines.append(
            f'#EXTINF:-1 tvg-id="{tvg_id}" tvg-name="{safe_name_attr}" tvg-logo="{poster_url}" group-title="{g_disp}",{display_name}'
        )

        headers = ch.get("headers") or {}
        if mode == "s" and isinstance(headers, dict):
            ref_val = (headers.get("Referer") or "").strip()
            ua_val = (headers.get("User-Agent") or "").strip()
            if ref_val:
                lines.append(f"#EXTVLCOPT:http-referrer={ref_val}")
            if ua_val:
                lines.append(f"#EXTVLCOPT:http-user-agent={ua_val}")

        drm = ch.get("drm")
        if isinstance(drm, dict):
            drm_type = drm.get("type")
            if ext == "mpd":
                lines.append("#KODIPROP:inputstream.adaptive.manifest_type=mpd")
            if drm_type == "clearkey" and drm.get("key"):
                lines.append("#KODIPROP:inputstream.adaptive.license_type=org.w3.clearkey")
                lines.append(f'#KODIPROP:inputstream.adaptive.license_key={drm["key"]}')
            elif drm_type == "widevine" and drm.get("licToken"):
                lic_url = f'{worker_url}/lic?t={urllib.parse.quote(drm["licToken"], safe="")}'
                lines.append("#KODIPROP:inputstream.adaptive.license_type=com.widevine.alpha")
                lines.append(f"#KODIPROP:inputstream.adaptive.license_key={lic_url}")

        stream_url = f"{worker_url}/{mode}/{urllib.parse.quote(ch_id, safe='')}.{ext}"
        lines.append(stream_url)
        lines.append("")

    return "\n".join(lines), finalize_xmltv(epg_channels, epg_programmes)


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

    healthy_indexed = check_healthy_workers(WORKER_URLS)
    active_workers = [base for _, base, _ in healthy_indexed]
    weighted_pool = build_weighted_pool([(base, w) for _, base, w in healthy_indexed])
    event_pool = build_event_pool(healthy_indexed, len(WORKER_URLS), weighted_pool or active_workers)
    print(
        f"Worker sehat BTV: {len(active_workers)}/{len(WORKER_URLS)} | pool={len(weighted_pool)} | ev_pool={len(event_pool)}",
        flush=True,
    )
    data, worker_base = fetch_catalog(active_workers)
    m3u_text, xml_text = render_playlist_and_epg(data, worker_base, active_workers, weighted_pool, event_pool)

    out_path = REPO_ROOT / OUTPUT_FILE
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(m3u_text, encoding="utf-8")

    epg_path = REPO_ROOT / (os.path.splitext(OUTPUT_FILE)[0] + ".xml")
    epg_path.write_text(xml_text, encoding="utf-8")

    print(f"Sukses menulis {len(data.get('channels', []))} kandidat -> {out_path} dan {epg_path}")


if __name__ == "__main__":
    main()
