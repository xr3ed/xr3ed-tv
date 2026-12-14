#!/usr/bin/env python3
"""
sync_dtv.py
Generator playlist xr3ed-dtv.m3u dan XMLTV EPG xr3ed-dtv.xml untuk repo xr3ed/xr3ed-tv.
Mengambil daftar saluran bersih dari Cloudflare Worker, memvalidasi status saluran
lewat Worker batch probe, membersihkan poster header agar netral, dan mendistribusikan
URL stream secara merata ke Worker sehat.
"""

import base64
import hashlib
import hmac
import io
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

try:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
except ImportError:
    AESGCM = None

try:
    from PIL import Image
except ImportError:
    Image = None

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
    "EVENT": "🔴 Live Event",
    "NASIONAL": "🇮🇩 NASIONAL",
    "SPORTS": "⚽ SPORTS",
    "SPORT+": "🏟️ SPORT+",
    "BLOCKBUSTER": "🎬 BLOCKBUSTER",
    "KIDS": "🧒 KIDS",
    "KNOWLEDGE": "📚 KNOWLEDGE",
    "ENTERTAIMENT": "🎭 ENTERTAINMENT",
    "NEWS": "📰 NEWS",
    "RELIGION": "🕌 RELIGION",
}

SPORT_POSTERS = {
    "football": "football.png",
    "soccer": "football.png",
    "basketball": "basketball.png",
    "tennis": "tennis.png",
    "baseball": "baseball.png",
    "cricket": "cricket.png",
    "motorsport": "motorsport.png",
    "f1": "motorsport.png",
    "motogp": "motorsport.png",
    "rugby": "rugby.png",
    "badminton": "badminton.png",
    "volleyball": "volleyball.png",
    "fighting": "fighting.png",
    "ufc": "fighting.png",
    "boxing": "fighting.png",
    "golf": "golf.png",
    "cycling": "cycling.png",
    "handball": "handball.png",
}


def clean_env(name: str, default: str = "") -> str:
    return (os.environ.get(name, default) or "").strip()


WORKER_URLS = [
    u.strip().rstrip("/")
    for u in clean_env("DTV_WORKER_URLS").split(",")
    if u.strip()
]
WORKER_WEIGHTS_RAW = clean_env("DTV_WORKER_WEIGHTS")
EVENT_WEIGHTS_RAW = clean_env("DTV_EVENT_WEIGHTS")
WORKER_KEY = clean_env("DTV_WORKER_KEY")
OUTPUT_FILE = clean_env("DTV_OUTPUT", "xr3ed-dtv.m3u") or "xr3ed-dtv.m3u"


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
    """Fokuskan stream segmen (/ev & /ev-seg) ke Worker selain slot 1 & 2 (indeks >= 2)."""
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


def fetch_raw_catalog_direct() -> dict | None:
    """Fallback langsung V2 init -> challenge -> decrypt dari runner (non-CF IP) jika Bridge/CF terkena 429/403."""
    if AESGCM is None:
        return None
    base_url = clean_env("DOPAMINE_BASE_URL").rstrip("/")
    init_path = clean_env("DOPAMINE_INIT_PATH")
    sync_path = clean_env("DOPAMINE_SYNC_PATH")
    ua = clean_env("DOPAMINE_USER_AGENT")
    app_ver = clean_env("DOPAMINE_APP_VERSION", "1.0.9") or "1.0.9"
    v2_secret = clean_env("DOPAMINE_V2_SECRET")
    suffix = clean_env("DOPAMINE_CHALLENGE_SUFFIX")
    if not (base_url and init_path and sync_path and ua and v2_secret and suffix):
        return None

    device_id = hashlib.sha256(f"xr3ed-dtv-sync:{v2_secret}".encode("utf-8")).hexdigest()[:16]

    def v2_headers(ts_ms: int, extra: dict | None = None) -> dict[str, str]:
        sig = hashlib.sha256(f"{device_id}:{ts_ms}:{v2_secret}".encode("utf-8")).hexdigest()
        h = {
            "User-Agent": ua,
            "Accept": "application/json",
            "X-Device-Id": device_id,
            "X-Device-Model": "Xiaomi MiBox S",
            "X-Device-Type": "TV Box",
            "X-Device-Android": "Android 12 (API 31)",
            "X-App-Version": app_ver,
            "X-Device-Exposure": "",
            "X-App-Timestamp": str(ts_ms),
            "X-App-Signature-V2": sig,
            "X-App-Capabilities": "",
        }
        if extra:
            h.update(extra)
        return h

    req_init = urllib.request.Request(f"{base_url}{init_path}", data=b"", headers=v2_headers(int(time.time() * 1000)), method="POST")
    with urllib.request.urlopen(req_init, timeout=20) as r1:
        init_json = json.loads(r1.read().decode("utf-8"))
    if not init_json.get("success") or not init_json.get("sid") or not init_json.get("nonce"):
        raise RuntimeError(init_json.get("message") or "Direct V2 init failed")

    sid = str(init_json["sid"])
    nonce = str(init_json["nonce"])
    proof = hmac.new(
        v2_secret.encode("utf-8"),
        f"{sid}:{nonce}:{device_id}:{suffix}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()

    req_sync = urllib.request.Request(
        f"{base_url}{sync_path}",
        data=b"",
        headers=v2_headers(int(time.time() * 1000), {"X-Session-Id": sid, "X-Challenge-Proof": proof}),
        method="POST",
    )
    with urllib.request.urlopen(req_sync, timeout=20) as r2:
        sync_json = json.loads(r2.read().decode("utf-8"))
    if not sync_json.get("success"):
        raise RuntimeError(sync_json.get("message") or "Direct V2 sync failed")

    aes_key = hashlib.sha256(f"{v2_secret}:{nonce}:{device_id}:{sid}".encode("utf-8")).digest()
    iv = base64.b64decode(sync_json["iv"])
    ct = base64.b64decode(sync_json["d"])
    tag = base64.b64decode(sync_json["tag"])
    plain = AESGCM(aes_key).decrypt(iv, ct + tag, None)
    return json.loads(plain.decode("utf-8"))


def seed_catalog_to_workers(workers: list[str], raw_catalog: dict) -> None:
    payload = json.dumps({"catalog": raw_catalog}).encode("utf-8")
    ordered = sorted(workers, key=lambda u: 0 if "-w6." in u else 1)
    for base in ordered:
        req = urllib.request.Request(
            f"{base}/catalog-seed",
            data=payload,
            headers={
                "X-Worker-Key": WORKER_KEY,
                "Content-Type": "application/json",
                "User-Agent": "xr3ed-tv-sync/1.0",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                if resp.status == 200:
                    print(f"Seeded catalog ke worker {base}", flush=True)
        except Exception:
            pass


def load_existing_linear_fallback() -> dict | None:
    """Fallback darurat dari xr3ed-dtv.m3u yang sudah ada agar saluran 24/7 tetap hidup & ter-rotasi."""
    m3u_path = REPO_ROOT / OUTPUT_FILE
    if not m3u_path.exists():
        return None
    text = m3u_path.read_text(encoding="utf-8", errors="ignore")
    lines = [ln.strip() for ln in text.splitlines()]
    rev_cats = {v: k for k, v in CATEGORY_LABELS.items()}
    channels = []
    seen_ids = set()
    meta: dict[str, str] = {}
    for ln in lines:
        if ln.startswith("#EXTINF:"):
            meta = {}
            for attr in ("tvg-id", "tvg-name", "tvg-logo", "group-title"):
                m = re.search(rf'{attr}="([^"]*)"', ln)
                if m:
                    meta[attr] = m.group(1)
        elif ln.startswith("http") and "/s/" in ln:
            m_id = re.search(r"/s/([^./?]+)\.(m3u8|mpd|ts)", ln)
            if not m_id:
                continue
            ch_id = urllib.parse.unquote(m_id.group(1))
            if ch_id in seen_ids or ch_id.startswith("event_"):
                continue
            seen_ids.add(ch_id)
            grp_disp = meta.get("group-title", "NASIONAL")
            grp_raw = rev_cats.get(grp_disp, grp_disp)
            channels.append({
                "id": ch_id,
                "name": meta.get("tvg-name", ch_id),
                "group": grp_raw,
                "logo": meta.get("tvg-logo", ""),
                "tvgId": meta.get("tvg-id", ""),
                "order": len(channels) + 1,
                "isLiveEvent": False,
                "isUpcomingEvent": False,
                "mode": "s",
                "ext": m_id.group(2),
            })
    if not channels:
        return None
    cats = []
    for c in channels:
        if c["group"] not in cats:
            cats.append(c["group"])
    print(f"Memakai fallback daftar saluran 24/7 dari {OUTPUT_FILE}: {len(channels)} saluran", flush=True)
    return {"ok": True, "isFallback": True, "categories": cats, "channels": channels}


def fetch_catalog(workers: list[str]) -> tuple[dict, str]:
    if not workers or not WORKER_KEY:
        raise RuntimeError("DTV_WORKER_URLS atau DTV_WORKER_KEY belum diset.")

    # Prioritaskan Coordinator (w6) lebih dulu agar memanfaatkan KV cache jika ada
    ordered = sorted(workers, key=lambda u: (0 if "-w6." in u else 1))
    last_err = None
    for base in ordered:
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

    try:
        raw_direct = fetch_raw_catalog_direct()
        if raw_direct and raw_direct.get("channels"):
            print(f"Direct V2 sync berhasil ({len(raw_direct['channels'])} saluran), menyinkronkan ke Worker...", flush=True)
            seed_catalog_to_workers(ordered, raw_direct)
            for base in ordered:
                req = urllib.request.Request(
                    f"{base}/catalog",
                    headers={"X-Worker-Key": WORKER_KEY, "User-Agent": "xr3ed-tv-sync/1.0"},
                    method="GET",
                )
                try:
                    with urllib.request.urlopen(req, timeout=25) as resp:
                        data = json.loads(resp.read().decode("utf-8"))
                        if data.get("ok") and data.get("channels"):
                            return data, base
                except Exception as exc2:
                    last_err = exc2
    except Exception as de:
        print(f"Direct V2 fallback gagal: {de}", flush=True)
        last_err = de

    fallback_data = load_existing_linear_fallback()
    if fallback_data:
        return fallback_data, ordered[0]

    raise RuntimeError(f"Semua Worker gagal merespons /catalog: {last_err}")


def probe_and_filter_channels(channels: list[dict], workers: list[str], drop_dead: bool = True) -> list[dict]:
    probe_targets = [c for c in channels if not c.get("isUpcomingEvent")]
    if not probe_targets or not workers:
        return channels

    batches: list[tuple[int, list[str]]] = []
    batch_size = 12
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
        if ch.get("isUpcomingEvent"):
            filtered.append(ch)
            continue
        res = probe_map.get(ch["id"])
        if res is None:
            # Fail-open jika batch mengalami error jaringan sementara
            filtered.append(ch)
            continue
        if not res.get("alive"):
            if drop_dead:
                removed += 1
                continue
            filtered.append(ch)
            continue

        updated = dict(ch)
        updated["mode"] = res.get("mode", ch.get("mode", "s"))
        updated["ext"] = res.get("ext", ch.get("ext", "m3u8"))
        updated["drm"] = res.get("drm")
        updated["headers"] = res.get("headers") or {}
        filtered.append(updated)

    print(f"Probe selesai: {len(filtered)} aktif, {removed} saluran mati disaring.", flush=True)
    return filtered


def _color_dist(c1: tuple[int, int, int], c2: tuple[int, int, int]) -> int:
    return abs(c1[0] - c2[0]) + abs(c1[1] - c2[1]) + abs(c1[2] - c2[2])


def strip_top_banner_to_square(img_bytes: bytes) -> bytes:
    if Image is None:
        return img_bytes

    im = Image.open(io.BytesIO(img_bytes)).convert("RGBA")
    w, h = im.size
    rgb = im.convert("RGB")
    corner = rgb.getpixel((2, 2))
    cut_y = 0

    if sum(corner) < 180:
        for y in range(int(h * 0.12), int(h * 0.45)):
            diff_count = 0
            samples = 0
            for x in range(0, w, max(1, w // 25)):
                if _color_dist(rgb.getpixel((x, y)), corner) > 80:
                    diff_count += 1
                samples += 1
            if samples > 0 and (diff_count / samples) >= 0.70:
                cut_y = min(h - 20, y + 5)
                break

    if cut_y > 0:
        im = im.crop((0, cut_y, w, h))

    crgb = im.convert("RGB")
    bg_px = crgb.getpixel((min(5, im.width - 1), min(5, im.height - 1)))
    mask = Image.new("L", im.size, 0)
    for yy in range(im.height):
        for xx in range(im.width):
            if _color_dist(crgb.getpixel((xx, yy)), bg_px) > 28:
                mask.putpixel((xx, yy), 255)
    bbox = mask.getbbox()
    if bbox:
        im = im.crop(bbox)

    canvas = Image.new("RGBA", (500, 500), (255, 255, 255, 255))
    max_dim = 400
    scale = min(max_dim / max(1, im.width), max_dim / max(1, im.height))
    nw = max(1, int(im.width * scale))
    nh = max(1, int(im.height * scale))
    resized = im.resize((nw, nh), Image.Resampling.LANCZOS)
    canvas.paste(resized, ((500 - nw) // 2, (500 - nh) // 2), resized)

    out_buf = io.BytesIO()
    canvas.convert("RGB").save(out_buf, format="PNG", optimize=True)
    return out_buf.getvalue()


def fallback_sport_poster(ch: dict) -> str:
    text = f"{ch.get('sport', '')} {ch.get('league', '')} {ch.get('name', '')}".lower()
    for kw, filename in SPORT_POSTERS.items():
        if kw in text:
            return f"{RAW_BASE}/assets/sports/{filename}"
    return f"{RAW_BASE}/assets/sports/sports.png"


def resolve_channel_poster(ch: dict, worker_base: str) -> str:
    logo_token = (ch.get("logoToken") or "").strip()
    logo_hash = (ch.get("logoHash") or "").strip()
    if logo_token and logo_hash:
        poster_rel = Path("assets") / "posters" / f"dtv_{logo_hash}.png"
        poster_abs = REPO_ROOT / poster_rel
        if not poster_abs.exists() or poster_abs.stat().st_size < 500:
            try:
                img_url = f"{worker_base}/img?t={urllib.parse.quote(logo_token, safe='')}"
                req = urllib.request.Request(img_url, headers={"User-Agent": "xr3ed-tv-sync/1.0"})
                with urllib.request.urlopen(req, timeout=15) as resp:
                    raw = resp.read()
                cleaned = strip_top_banner_to_square(raw)
                poster_abs.parent.mkdir(parents=True, exist_ok=True)
                poster_abs.write_bytes(cleaned)
            except Exception:
                return fallback_sport_poster(ch)
        if poster_abs.exists() and poster_abs.stat().st_size >= 500:
            return f"{RAW_BASE}/assets/posters/dtv_{logo_hash}.png"
        return fallback_sport_poster(ch)

    logo = (ch.get("logo") or "").replace('"', "").strip()
    if logo:
        return logo
    if ch.get("isLiveEvent") or (ch.get("group") or "").upper() == "EVENT":
        return fallback_sport_poster(ch)
    return f"{RAW_BASE}/assets/sports/sports.png"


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


def format_short_kickoff(ts_ms: int, schedule_fallback: str, now_dt: datetime) -> str:
    if ts_ms and ts_ms > 0:
        dt = datetime.fromtimestamp(ts_ms / 1000, tz=WIB)
        if dt.date() == now_dt.date():
            return dt.strftime("%H:%M")
        return dt.strftime("%d/%m %H:%M")
    if schedule_fallback:
        return schedule_fallback.split("WIB")[0].strip() or "Upcoming"
    return "Upcoming"


def render_playlist_and_epg(
    data: dict,
    worker_base: str,
    active_workers: list[str],
    weighted_pool: list[str],
    event_pool: list[str] | None = None,
) -> tuple[str, str]:
    is_fallback = bool(data.get("isFallback"))
    raw_channels = probe_and_filter_channels(
        list(data.get("channels", [])),
        active_workers,
        drop_dead=not is_fallback,
    )
    categories = list(data.get("categories", []))
    cat_rank = {c: i for i, c in enumerate(categories)}

    live_events = []
    upcoming_events = []
    linear_channels = []
    for c in raw_channels:
        g_up = (c.get("group") or "").upper()
        if g_up == "EVENT" or c.get("isLiveEvent") or c.get("isUpcomingEvent"):
            if c.get("isLiveEvent"):
                live_events.append(c)
            else:
                upcoming_events.append(c)
        else:
            linear_channels.append(c)

    live_events.sort(key=lambda c: c.get("order", 0))
    upcoming_events.sort(key=lambda c: (int(c.get("timestampMs") or 99_999_999_999_999), c.get("order", 0)))
    upcoming_events = upcoming_events[:10]
    linear_channels.sort(key=lambda c: (cat_rank.get(c.get("group", ""), 999), c.get("order", 0)))

    channels = live_events + upcoming_events + linear_channels

    now_dt = datetime.now(WIB)
    epg_file = os.path.splitext(OUTPUT_FILE)[0] + ".xml"
    epg_url = f"{RAW_BASE}/{epg_file}"

    epg_channels: list[str] = []
    epg_programmes: list[str] = []
    epg_seen_ids: set[str] = {"xr3ed-telegram", "xr3ed-coffee"}
    append_info_epg(epg_channels, epg_programmes, now_dt, TG_LOGO, COFFEE_LOGO)

    def resolve_group_label(c: dict) -> str:
        g_raw = (c.get("group") or "General").strip()
        if g_raw.upper() == "EVENT" or c.get("isLiveEvent") or c.get("isUpcomingEvent"):
            return "🔴 Live Event" if c.get("isLiveEvent") else "⏳ Upcoming Event"
        return CATEGORY_LABELS.get(g_raw.upper(), g_raw)

    active_cats_display = [GROUP_INFO]
    seen_cats_disp = {GROUP_INFO}
    for c in channels:
        g_disp = resolve_group_label(c)
        if g_disp not in seen_cats_disp:
            seen_cats_disp.add(g_disp)
            active_cats_display.append(g_disp)

    lines = [
        f'#EXTM3U url-tvg="{epg_url}" x-tvg-url="{epg_url}"',
        f"# XR3ED-DTV PLAYLIST — Updated: {now_dt.strftime('%Y-%m-%d %H:%M')} WIB",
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
        g_raw = (ch.get("group") or "General").strip()
        g_disp = resolve_group_label(ch).replace('"', "'")
        is_live = bool(ch.get("isLiveEvent"))
        is_event = g_raw.upper() == "EVENT" or is_live or bool(ch.get("isUpcomingEvent"))
        mode = ch.get("mode", "s")
        target_pool = seg_pool if (mode == "ev" or is_event) else pool
        worker_url = target_pool[(ch_hash + rotate_slot + idx) % len(target_pool)]
        ts_ms = int(ch.get("timestampMs") or 0)

        if is_event and is_live:
            display_name = f"🔴 [LIVE] {raw_name}"
        elif is_event:
            short_time = format_short_kickoff(ts_ms, str(ch.get("schedule") or ""), now_dt)
            display_name = f"⏳ {short_time} {raw_name}"
        else:
            display_name = raw_name

        poster_url = resolve_channel_poster(ch, worker_base)

        raw_tvg = (ch.get("tvgId") or "").replace('"', "").strip()
        tvg_id = raw_tvg if (raw_tvg and raw_tvg not in used_tvg_ids) else f"dtv-{ch_id}"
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
                match_title=ch.get("matchTitle") or raw_name,
                league=ch.get("league") or "Live Sports",
                sport_name=ch.get("sport") or "Sports",
                server_info="Edge Auto-Failover",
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
        f"Worker sehat: {len(active_workers)}/{len(WORKER_URLS)} | pool={len(weighted_pool)} | seg_pool={len(event_pool)}",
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
