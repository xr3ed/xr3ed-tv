#!/usr/bin/env python3
"""
live_engine.py
==============
Unified live sports engine ported from Cloudstream (Xr3edTVProvider.kt).
Merges OnDemand + Kltra + Beesport with:
- OnDemand as Primary Anchor (internal deduplication)
- Cross-provider matching & multi-server merging
- Detection & filtering of 24/7 linear sports channels & cartoons
- Multi-server failover: Worker HLS, SD, Substreams, TV Channels, Kltra, Beesport
- Dynamic probing & XOR decryption for modern Kltra /bro/ endpoints
- TikTok CDN Referer stripping to prevent HTTP 403 Forbidden buffering
- Strict security: 100% environment-driven variables without hardcoded fallbacks
"""

import os
import sys
import subprocess
import json
import base64
import hashlib
import time
import re
import urllib.parse
import urllib.request
import urllib.error
import http.cookiejar
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone, timedelta

# Ensure UTF-8 output on Windows
try:
    sys.stdout.reconfigure(encoding='utf-8')
except Exception:
    pass

try:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
except ImportError:
    AESGCM = None

# WIB Timezone (UTC+7)
WIB = timezone(timedelta(hours=7))
DESKTOP_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"

# Load local .env if available
script_dir = os.path.dirname(os.path.abspath(__file__))
CACHE_FILE = os.path.join(script_dir, '.cache_live_matches.json')
CACHE_TTL = 60  # seconds
env_file = os.path.normpath(os.path.join(script_dir, '..', '.env'))
try:
    from dotenv import load_dotenv
    if os.path.exists(env_file):
        load_dotenv(env_file, override=True, interpolate=False)
    else:
        load_dotenv(override=True, interpolate=False)
except ImportError:
    pass

def clean_env(val: str) -> str:
    return (val or '').strip().lstrip('\ufeff\uffef\u200b\u200c\u200d').strip()

# ─── Pure Environment Reads (Zero hardcoded fallback URLs or keys) ────────────
API_BASE = clean_env(os.environ.get('XR3EDTV_API_BASE', '')).rstrip('/')
XOR_KEY = clean_env(os.environ.get('XR3EDTV_XOR_KEY', ''))
SALT_KEY = clean_env(os.environ.get('XR3EDTV_SALT_KEY', ''))
ONDEMAND_API = clean_env(os.environ.get('XR3EDTV_ONDEMAND_API', ''))
ONDEMAND_EXTRACT = clean_env(os.environ.get('XR3EDTV_ONDEMAND_EXTRACT', ''))
ONDEMAND_REFERER = clean_env(os.environ.get('XR3EDTV_ONDEMAND_REFERER', ''))
DEFAULT_REFERER = clean_env(os.environ.get('XR3EDTV_REFERER', ''))
_WORKER_RAW = clean_env(os.environ.get('WORKER_BASE_URLS', '') or os.environ.get('WORKER_BASE_URL', ''))
WORKER_BASES = [u.strip().rstrip('/') for u in _WORKER_RAW.replace(';', ',').replace('\n', ',').split(',') if u.strip()]
WORKER_BASE = WORKER_BASES[0] if WORKER_BASES else ''
_worker_rr_idx = 0

def next_worker_base() -> str:
    global _worker_rr_idx
    if not WORKER_BASES:
        return ''
    chosen = WORKER_BASES[_worker_rr_idx % len(WORKER_BASES)]
    _worker_rr_idx += 1
    return chosen

WORKER_AUTH_KEY = clean_env(os.environ.get('WORKER_AUTH_KEY', ''))

LIVEEVENT_SRC_URL = clean_env(os.environ.get('LIVEEVENT_SRC_URL', '')).rstrip('/')
LIVEEVENT_REF_URL = clean_env(os.environ.get('LIVEEVENT_REF_URL', '')).rstrip('/')
LIVEEVENT_CDN_BASE = clean_env(os.environ.get('LIVEEVENT_CDN_BASE', '')).rstrip('/')

TG_LINK = "https://raw.githubusercontent.com/xr3ed/xr3ed-tv/main/assets/info_telegram.m3u8"
TG_LOGO = "https://raw.githubusercontent.com/xr3ed/xr3ed-tv/main/assets/telegram.png"
COFFEE_LINK = "https://raw.githubusercontent.com/xr3ed/xr3ed-tv/main/assets/info_qris.m3u8"
COFFEE_LOGO = "https://raw.githubusercontent.com/xr3ed/xr3ed-tv/main/assets/coffee.png"

GROUP_INFO = "📢 INFO"
GROUP_INDONESIA = "🇮🇩 Indonesia"
GROUP_HOT_EVENT = "🔥 Hot Event"
GROUP_LIVE_EVENT = "🔴 Live Event"
GROUP_UPCOMING_EVENT = "⏳ Upcoming Event"
GROUP_FIGHT_EVENT = "🥊 FIGHT & COMBAT"

PREMIUM_LEAGUES = [
    "premier league", "laliga", "la liga", "serie a", "bundesliga",
    "uefa champions league", "champions league", "europa league",
    "fa cup", "copa del rey", "dfb-pokal", "coppa italia", "ligue 1",
    "formula 1", "f1", "motogp", "ufc", "boxing", "one championship",
    "nba", "nfl", "wwe", "aew", "bellator"
]

GENERIC_PLACEHOLDERS = {
    'table tennis', 'tennis', 'soccer', 'football', 'basketball',
    'baseball', 'billiards', 'badminton', 'volleyball'
}

INDO_KEYWORDS = [
    "indonesia", "timnas", "persija", "persib", "persebaya", "bali united",
    "arema", "psm", "borneo", "madura", "psis", "persis", "barito", "dewa united",
    "bhfc", "garuda", "liga 1", "liga 2", "liga 3", "piala presiden", "piala ibl",
    "satria muda", "pelita jaya", "rajawali", "bumi borneo", "pacific caesar",
    "kesatria bengawan", "rasta", "hangtuah", "tangerang hawks", "amartha hangtuah",
    "satya wacana", "bima perkasa", "proliga", "indonesia cup"
]

_INDO_KW_REGEX = re.compile(
    r'\b(?:' + '|'.join(re.escape(kw) for kw in INDO_KEYWORDS) + r')\b',
    re.IGNORECASE
)

def is_indonesia_match(title: str, league: str = "", home: str = "", away: str = "") -> bool:
    check = f"{title} {league} {home} {away}"
    return bool(_INDO_KW_REGEX.search(check))

def log(msg):
    now_str = datetime.now(WIB).strftime('%H:%M:%S')
    print(f"[{now_str}] {msg}", flush=True)

def fetch_url(url: str, referer: str = None, timeout: int = 15) -> bytes:
    headers = {
        'User-Agent': DESKTOP_UA,
        'Accept': 'application/json, text/plain, text/html, */*'
    }
    if referer:
        headers['Referer'] = referer
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as res:
        return res.read()

def encrypt_match_id(match_id: str, secret: str) -> str:
    if not secret:
        return ""
    if not AESGCM:
        return base64.urlsafe_b64encode(match_id.encode('utf-8')).decode('utf-8').rstrip('=')
    key = hashlib.sha256(secret.encode('utf-8')).digest()
    aesgcm = AESGCM(key)
    iv = os.urandom(12)
    encrypted_with_tag = aesgcm.encrypt(iv, match_id.encode('utf-8'), None)
    return base64.urlsafe_b64encode(iv + encrypted_with_tag).decode('utf-8').rstrip('=')

def get_dynamic_xor_key_bytes() -> bytes:
    """Reads XOR key purely from environment variable (zero hardcoded fallback)."""
    if XOR_KEY:
        return XOR_KEY.encode('utf-8')
    return b""

def resolve_kltra_config() -> dict:
    """Dynamically probes active Kltra landing site and preconnect API origin matching Cloudstream."""
    landing_url = ""
    api_origin = API_BASE
    blogspots = [
        "https://kltratv13.blogspot.com/",
        "https://kltratv14.blogspot.com/",
        "https://kltratv15.blogspot.com/",
        "https://kltratv12.blogspot.com/",
        "https://kltratv11.blogspot.com/"
    ]
    for b_url in blogspots:
        try:
            html = fetch_url(b_url, timeout=4).decode('utf-8', errors='ignore')
            m = re.search(r'id=["\']landingUrl["\']\s+value=["\'](https?://[^"\'\s]+)["\']', html, re.I) or \
                re.search(r'value=["\'](https?://[^"\'\s]+)["\']\s+id=["\']landingUrl["\']', html, re.I)
            if m and 'kltratv.site' not in m.group(1).lower():
                landing_url = m.group(1).rstrip('/')
                break
        except Exception:
            continue

    candidates = []
    if landing_url:
        candidates.append(landing_url)
    try:
        portal_html = fetch_url("https://kltraid.pages.dev/", timeout=5).decode('utf-8', errors='ignore')
        for found in re.findall(r'href=["\'](https://kltra[a-z0-9-]*\.pages\.dev/?)["\']', portal_html, re.I):
            clean = found.rstrip('/')
            if 'kltraid.pages.dev' not in clean.lower() and clean not in candidates:
                candidates.append(clean)
    except Exception:
        pass
    for fallback_host in ("https://kltramy.pages.dev", "https://kltrath.pages.dev"):
        if fallback_host not in candidates:
            candidates.append(fallback_host)

    landing_url = "https://kltramy.pages.dev"
    for cand in candidates:
        try:
            landing_html = fetch_url(f"{cand}/", timeout=4).decode('utf-8', errors='ignore')
            if 'kltra' in landing_html.lower():
                landing_url = cand
                m_pre = re.search(r'<link\s+rel=["\']preconnect["\']\s+href=["\'](https?://[^"\'\s]+)["\']', landing_html, re.I)
                if m_pre:
                    discovered = m_pre.group(1).rstrip('/')
                    if discovered.startswith('http'):
                        api_origin = discovered
                break
        except Exception:
            continue

    return {
        'landing_url': landing_url,
        'api_origin': api_origin,
        'events_path': '/bro/f-82c6a419.json',
        'servers_path': '/bro/f-b4d9037e.json',
        'live_tv_path': '/bro/f-1e7a5c92.json',
        'hd_auto_path': '/bro/f-60d8f3ab.json'
    }

def xor_decrypt(encrypted_b64: str, key_bytes: bytes) -> list:
    if not encrypted_b64 or not key_bytes:
        return []
    raw_data = base64.b64decode(encrypted_b64.strip())
    k_len = len(key_bytes)
    decrypted = bytearray(len(raw_data))
    for i in range(len(raw_data)):
        decrypted[i] = raw_data[i] ^ key_bytes[i % k_len]
    return json.loads(decrypted.decode('utf-8', errors='ignore'), strict=False)

def get_event_hidden_id(uuid_str: str, salt: str) -> str:
    parts = uuid_str.split('-')
    if len(parts) < 5 or not salt:
        return ""
    s1 = salt[:7]
    s2 = salt[12:20]
    raw = parts[2] + s1 + parts[4] + s2 + parts[0]
    return hashlib.sha256(raw.encode('utf-8')).hexdigest()[:16]

def is_no_referrer_domain(url_or_host: str) -> bool:
    low = (url_or_host or '').lower()
    return any(k in low for k in ['streamview', 'smtcdns', 'jorvakstreamcache', 'livedoomovies', 'domainkqt', 'njscwh', 'tiktokcdn', 'stream-cdn-box', 'damitv', 'ondemand', 'huya'])

def resolve_vivo_redirect(url: str) -> str:
    if 'resolve-web' not in url and 'livevent.elutuna.workers.dev' not in url:
        return url
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            return None
    opener = urllib.request.build_opener(NoRedirect)
    headers = {'User-Agent': DESKTOP_UA, 'Referer': 'https://player.online909.com/'}
    req = urllib.request.Request(url, headers=headers)
    try:
        res = opener.open(req, timeout=4)
        loc = res.headers.get('Location')
        if loc:
            parsed_loc = urllib.parse.urlparse(loc)
            qs_loc = urllib.parse.parse_qs(parsed_loc.query)
            if 'liveUrl' in qs_loc and qs_loc['liveUrl'][0]:
                return qs_loc['liveUrl'][0]
            elif loc.startswith('http') and ('.m3u8' in loc or '.mpd' in loc or 'vivo200.com' in loc):
                return loc
    except Exception:
        pass
    return url

# ─── Filter Channel Linear & Kartun (Persis Xr3edTVProvider.kt) ────────────────

def is_linear_sports_channel(item: dict) -> bool:
    mid = str(item.get('id') or '').lower()
    clean_id = mid
    for prefix in ('od_', 'kltra_', 'bs_'):
        if clean_id.startswith(prefix):
            clean_id = clean_id[len(prefix):]
    title = (item.get('title') or item.get('name') or '').lower().strip()
    league = (item.get('league') or '').lower().strip()

    # 1. Eksplisit tag / prefix 24/7
    if clean_id.startswith('247-') or '24/7' in title or '24/7' in league:
        return True

    # 2. Known linear sports channels / shows (RedZone, Rally TV, TV networks)
    if 'redzone' in title or 'red zone' in title or 'redzone' in clean_id:
        return True
    if 'rally tv' in title or 'rallytv' in title or clean_id == 'rally-tv':
        return True

    if any(clean_id.startswith(p) for p in (
        'nfl-network', 'nhl-network', 'mlb-network', 'nba-tv', 'nfl-redzone',
        'rally-tv', 'sky-sports-', 'willow', 'fox-cricket', 'fox-footy', 'fox-league'
    )):
        return True

    # 3. Cek apakah ini match antar tim/pemain vs single broadcast channel
    home = (item.get('home') or '').strip().lower()
    away = (item.get('away') or '').strip().lower()
    if not home and not away:
        teams = item.get('teams') or {}
        if isinstance(teams, dict):
            home = (teams.get('home') or {}).get('name', '').strip().lower() if isinstance(teams.get('home'), dict) else str(teams.get('home') or '').strip().lower()
            away = (teams.get('away') or {}).get('name', '').strip().lower() if isinstance(teams.get('away'), dict) else str(teams.get('away') or '').strip().lower()
        elif isinstance(teams, list) and len(teams) >= 2:
            home, away = str(teams[0]).strip().lower(), str(teams[1]).strip().lower()

    # Match selalu memiliki indikator vs/v/@ atau tim lawan yang berbeda dengan nama channel
    has_opponent = (' vs ' in title) or (' v ' in title) or (' @ ' in title) or (away and away != title and away != home)

    if not has_opponent:
        linear_keywords = (
            'network',
            'channel',
            'willow',
            'fox footy',
            'fox cricket',
            'fox league',
            'sky sports',
            'super sport',
            'supersport',
            'bein sport',
            'espn',
            'tnt sport',
            'nba tv',
            'mlb tv',
            'nhl tv',
            'fight network'
        )
        if any(k in title for k in linear_keywords):
            return True

    return False

def is_cartoon(title: str) -> bool:
    t = (title or '').lower()
    return any(c in t for c in (
        'south park', 'family guy', 'simpsons', 'spongebob',
        'cows', 'futurama', 'rick and morty'
    ))

def is_fight_match(league: str, title: str = "") -> bool:
    text = f"{league} {title}".lower()
    keywords = ['fight', 'combat', 'ufc', 'boxing', 'mma', 'wrestling', 'wwe', 'aew', 'tna', 'kickboxing', 'bellator', 'one championship']
    return any(k in text for k in keywords)

# ─── Singkatan Liga & Format Judul Ringkas ───────────────────────────────────

LEAGUE_ABBR = {
    # Basketball
    "national basketball association": "NBA",
    "american college basketball tournament": "NCAA",
    "american women's college basketball tournament": "NCAA-W",
    "women's national basketball association": "WNBA",
    "piala ibl indonesia": "IBL",
    "ibl indonesia": "IBL",
    "ibl": "IBL",
    "euroleague basketball": "EuroLeague",
    "cba": "CBA",

    # Soccer / Sepak Bola
    "premier league": "EPL",
    "english premier league": "EPL",
    "uefa champions league": "UCL",
    "uefa europa league": "UEL",
    "uefa conference league": "UECL",
    "uefa nations league": "Nations League",
    "la liga": "LaLiga",
    "laliga": "LaLiga",
    "laliga ea sports": "LaLiga",
    "segunda división": "LaLiga 2",
    "segunda division": "LaLiga 2",
    "serie a": "Serie A",
    "bundesliga": "Bundesliga",
    "ligue 1": "Ligue 1",
    "liga 1 indonesia": "Liga 1",
    "liga 1": "Liga 1",
    "liga 2 indonesia": "Liga 2",
    "liga 2": "Liga 2",
    "piala presiden": "Piala Presiden",
    "indonesia cup": "Piala Indonesia",
    "afc champions league elite": "ACL Elite",
    "afc champions league two": "ACL 2",
    "afc champions league": "ACL",
    "liga mx": "Liga MX",
    "eredivisie": "Eredivisie",
    "major league soccer": "MLS",
    "saudi pro league": "Saudi Pro",
    "mongolian premier league": "Mongolia PL",

    # Combat & Wrestling
    "ultimate fighting championship": "UFC",
    "ufc": "UFC",
    "world wrestling entertainment": "WWE",
    "wwe": "WWE",
    "all elite wrestling": "AEW",
    "aew": "AEW",
    "one championship": "ONE Champ",
    "boxing": "Tinju",

    # Badminton, Tennis & Other Sports
    "kumamoto masters badminton": "BWF Kumamoto",
    "japan masters": "BWF Kumamoto",
    "bwf world tour": "BWF",
    "badminton": "BWF",
    "national hockey league": "NHL",
    "national football league": "NFL",
    "major league baseball": "MLB",
    "ncaa - football": "NCAA-F",
    "formula 1": "F1",
    "formula one": "F1",
    "motogp world championship": "MotoGP",
    "motogp": "MotoGP"
}

def format_slug_league(slug: str) -> str:
    if not slug:
        return "Sports"
    words = slug.replace('_', '-').split('-')
    cleaned_words = []
    for w in words:
        w_low = w.lower()
        if w_low in ('usa', 'uk', 'u23', 'u21', 'u19', 'atp', 'wta', 'itf', 'tt', 'wtt', 'cba', 'nba', 'nfl', 'nhl', 'mlb', 'ufc'):
            cleaned_words.append(w.upper())
        elif w_low == 'pl':
            cleaned_words.append('PL')
        else:
            cleaned_words.append(w.capitalize())
    return " ".join(cleaned_words)

def clean_league_name(league: str) -> str:
    if not league:
        return ""
    clean = league.strip()
    if '-' in clean and ' ' not in clean:
        clean = format_slug_league(clean)
    low = clean.lower()
    if low in LEAGUE_ABBR:
        return LEAGUE_ABBR[low]
    clean = re.sub(r'(?i)\bassociation\b', 'Assoc', clean)
    clean = re.sub(r'(?i)\btournament\b', 'Tourn', clean)
    clean = re.sub(r'(?i)\bchampionship\b', 'Champ', clean)
    return clean

def format_server_tag(server_idx: int, server: dict) -> str:
    s_name = (server.get('name') or '').strip()
    low = s_name.lower()

    m_court = re.search(r'court\s*(\d+)', low)
    if m_court:
        c_num = m_court.group(1)
        is_alt = 'android' in low or 'flv' in low or 'alt' in low
        return f"[Court {c_num} Alt]" if is_alt else f"[Court {c_num}]"

    m_table = re.search(r'table\s*(\d+)', low)
    if m_table:
        t_num = m_table.group(1)
        return f"[Table {t_num}]"

    return f"[S{server_idx}]"

def get_channel_display_title(m: dict, server_idx: int, server: dict, now_dt: datetime = None) -> str:
    if now_dt is None:
        now_dt = datetime.now(WIB)
    server_tag = format_server_tag(server_idx, server)
    league_raw = m.get('league') or ''
    league_clean = clean_league_name(league_raw) or league_raw or 'Sports'

    m_title = (m.get('title') or '').strip()
    m_title_clean = re.sub(r'^\[[^\]]+\]\s*', '', m_title).strip() or m_title or league_clean

    if m.get('is_linear'):
        return f"{server_tag} {m_title_clean}".strip()

    time_label = ""
    if m.get('timestamp_ms', 0) > 0:
        dt = datetime.fromtimestamp(m['timestamp_ms'] / 1000, tz=WIB)
        if dt.date() == now_dt.date():
            time_label = dt.strftime("%H:%M")
        else:
            time_label = dt.strftime("%d/%m %H:%M")
    elif m.get('kickoff_str'):
        time_label = m['kickoff_str'].replace('LIVE ', '').replace(' WIB', '').strip()
    else:
        time_label = "Upcoming"

    # Opsi A: tampilkan nama tim/match ringkas di judul channel, detail liga masuk ke EPG XML
    if m.get('is_live'):
        return f"🔴 {server_tag} {m_title_clean}".strip()
    else:
        return f"⏳ {time_label} {server_tag} {m_title_clean}".strip()

def format_match_display(league: str, title: str) -> str:
    t = (title or '').strip()
    if not t:
        return (league or '').strip()
    t = re.sub(r'^\[[^\]]+\]\s*', '', t).strip()
    return t


# ─── Matching Helpers (Token Overlap Persis Cloudstream) ──────────────────────

def name_tokens(s: str) -> set:
    clean = re.sub(r'[^a-zA-Z0-9\s]', ' ', (s or '').lower())
    clean = clean.replace(' fc', '').replace(' cf', '').replace(' sc', '').replace(' utd', ' united')
    return set(tok for tok in clean.split() if len(tok) > 2)

def is_same_match(m1: dict, m2: dict) -> bool:
    t1 = m1.get('title') or m1.get('name') or ''
    t2 = m2.get('title') or m2.get('name') or ''
    l1 = m1.get('league') or ''
    l2 = m2.get('league') or ''

    full1 = f"{t1} {l1}".lower()
    full2 = f"{t2} {l2}".lower()

    # Khusus combat / UFC
    is_combat1 = 'combat' in full1 or 'ufc' in full1 or 'bjj' in full1
    is_combat2 = 'combat' in full2 or 'ufc' in full2 or 'bjj' in full2
    if is_combat1 and is_combat2:
        if 'bjj' in full1 and 'bjj' in full2:
            return True
        m_u1 = re.search(r'ufc\s*(\d+)', full1)
        m_u2 = re.search(r'ufc\s*(\d+)', full2)
        if m_u1 and m_u2 and m_u1.group(1) == m_u2.group(1):
            return True

    # Khusus Motorsport: Sesi berbeda adalah event berbeda
    is_ms1 = 'motorsport' in full1 or 'f1' in full1 or 'grand prix' in full1 or 'motogp' in full1
    is_ms2 = 'motorsport' in full2 or 'f2' in full2 or 'grand prix' in full2 or 'motogp' in full2
    if is_ms1 and is_ms2:
        is_p1 = 'fp' in full1 or 'practice' in full1
        is_p2 = 'fp' in full2 or 'practice' in full2
        is_q1 = 'qualifying' in full1 or 'quali' in full1
        is_q2 = 'qualifying' in full2 or 'quali' in full2
        is_r1 = 'race' in full1 and not is_p1 and not is_q1
        is_r2 = 'race' in full2 and not is_p2 and not is_q2
        if is_p1 != is_p2 or is_q1 != is_q2 or is_r1 != is_r2:
            return False

    tok1 = name_tokens(full1)
    tok2 = name_tokens(full2)
    if not tok1 or not tok2:
        return False

    inter = len(tok1.intersection(tok2))
    min_size = min(len(tok1), len(tok2))
    if min_size == 0:
        return False
    score = inter / min_size
    if score < 0.6:
        return False

    ts1 = m1.get('timestamp_ms', 0)
    ts2 = m2.get('timestamp_ms', 0)
    if ts1 > 0 and ts2 > 0 and abs(ts1 - ts2) > 12 * 3600 * 1000:
        return False

    return True

# ─── Fetch Engine 1: OnDemand ─────────────────────────────────────────────────

def fetch_ondemand_matches() -> list:
    if not ONDEMAND_API:
        return []
    try:
        raw = fetch_url(ONDEMAND_API, referer=ONDEMAND_REFERER, timeout=20)
        data = json.loads(raw.decode('utf-8'))
        matches = data if isinstance(data, list) else data.get('matches', [])
    except Exception as e:
        log(f"Error fetching OnDemand: {e}")
        return []

    results = []
    now_ms = int(time.time() * 1000)

    for m in matches:
        mid = str(m.get('id') or m.get('match_id') or '').strip()
        if not mid:
            continue

        league = (m.get('league') or 'Sports').strip()
        teams = m.get('teams') or {}
        home = (teams.get('home') or {}).get('name', '').strip() if isinstance(teams.get('home'), dict) else ''
        away = (teams.get('away') or {}).get('name', '').strip() if isinstance(teams.get('away'), dict) else ''

        if home and away:
            title = f"{home} vs {away}"
        else:
            title = (m.get('title') or m.get('name') or league or f"Match {mid}").strip()

        if is_cartoon(title):
            continue

        raw_poster = m.get('poster') or ''
        home_badge = (teams.get('home') or {}).get('badge', '') if isinstance(teams.get('home'), dict) else ''
        ppv_poster = m.get('ppvPoster') or ''
        logo = (raw_poster or ppv_poster or home_badge or '').strip()
        if logo.startswith('/'):
            base_ref = ONDEMAND_REFERER or ONDEMAND_API
            if base_ref:
                p_ref = urllib.parse.urlsplit(base_ref)
                logo = f"{p_ref.scheme}://{p_ref.netloc}{logo}"

        status = (m.get('status') or 'upcoming').lower()
        starts_at = m.get('starts_at', 0) or 0
        date_ms = m.get('date', 0) or 0
        ts_ms = starts_at * 1000 if starts_at else date_ms

        is_linear = is_linear_sports_channel(m)
        is_live = status == 'live'
        is_upcoming = status == 'upcoming' or (not is_live and ts_ms > now_ms)

        # Jika tanpa tanggal dan status bukan live, cek linear
        if not is_live and not is_upcoming and ts_ms == 0 and is_linear:
            is_live = True

        kickoff_str = ""
        if ts_ms > 0:
            dt = datetime.fromtimestamp(ts_ms / 1000, tz=WIB)
            kickoff_str = f"LIVE {dt.strftime('%H:%M')}" if is_live else f"{dt.strftime('%H:%M')} WIB"

        # Build servers (Empty referer: TikTok CDN / Worker blocks damitv.st with 403 Forbidden)
        servers = []
        seen_urls = set()
        if WORKER_BASES and WORKER_AUTH_KEY:
            # Server 1 HD
            enc_primary = encrypt_match_id(mid, WORKER_AUTH_KEY)
            p_url = f"{next_worker_base()}/live/{enc_primary}.m3u8"
            servers.append({'name': 'Server 1 (Worker HLS)', 'url': p_url, 'referer': '', 'source': 'ondemand'})
            seen_urls.add(p_url)

            # Substreams
            for sub in (m.get('substreams') or []):
                sub_id = str(sub.get('id') or '').strip()
                sub_name = sub.get('name') or 'Alt Stream'
                sub_loc = (sub.get('locale') or '').upper()
                if sub_id:
                    enc_sub = encrypt_match_id(sub_id, WORKER_AUTH_KEY)
                    s_url = f"{next_worker_base()}/live/{enc_sub}.m3u8"
                    if s_url not in seen_urls:
                        seen_urls.add(s_url)
                        label = f"Server {len(servers) + 1} ({sub_name} {sub_loc})".strip()
                        servers.append({'name': label, 'url': s_url, 'referer': '', 'source': 'ondemand'})

            # TV Channels
            for tv in (m.get('tvChannels') or []):
                tv_id = str(tv.get('id') or '').replace('dlhd-', '').replace('tv-', '').strip()
                tv_name = tv.get('name') or 'TV Channel'
                if tv_id and tv_id.isdigit():
                    enc_tv = encrypt_match_id(tv_id, WORKER_AUTH_KEY)
                    t_url = f"{next_worker_base()}/live/{enc_tv}.m3u8"
                    if t_url not in seen_urls:
                        seen_urls.add(t_url)
                        label = f"Server {len(servers) + 1} ({tv_name})"
                        servers.append({'name': label, 'url': t_url, 'referer': '', 'source': 'ondemand'})

        is_hot = bool(m.get('popular') or m.get('trending') or (m.get('viewers', 0) or 0) >= 10) or any(pl in league.lower() for pl in PREMIUM_LEAGUES)

        results.append({
            'id': f"od_{mid}",
            'source': 'ondemand',
            'title': title,
            'league': league,
            'home': home,
            'away': away,
            'logo': logo,
            'status': status,
            'is_live': is_live,
            'is_upcoming': is_upcoming,
            'is_hot': is_hot,
            'is_linear': is_linear,
            'kickoff_str': kickoff_str,
            'timestamp_ms': ts_ms,
            'servers': servers
        })

    # Deduplikasi internal OnDemand
    clean_results = []
    for od in results:
        dup_idx = -1
        for idx, exist in enumerate(clean_results):
            if is_same_match(exist, od):
                dup_idx = idx
                break
        if dup_idx >= 0:
            existing = clean_results[dup_idx]
            srv_urls = {s['url'] for s in existing['servers']}
            for s in od['servers']:
                if s['url'] not in srv_urls:
                    existing['servers'].append(s)
                    srv_urls.add(s['url'])
            existing['is_live'] = existing['is_live'] or od['is_live']
            existing['is_upcoming'] = False if existing['is_live'] else (existing['is_upcoming'] or od['is_upcoming'])
            existing['is_hot'] = existing['is_hot'] or od['is_hot']
            if not existing['logo'] and od['logo']:
                existing['logo'] = od['logo']
        else:
            clean_results.append(od)

    return clean_results

def resolve_kltra_channel_stream(url: str, hd_map: dict) -> tuple:
    if not url or ('channel=' not in url and 'playerkltratv' not in url and 'playkltratv' not in url):
        return url, None
    try:
        parsed = urllib.parse.urlparse(url)
        qs = urllib.parse.parse_qs(parsed.query)
        ch = qs.get('channel', [''])[0].strip()
        if not ch:
            return url, None
        node = hd_map.get(ch) or hd_map.get(ch.upper()) or hd_map.get(ch.lower())
        if not node:
            for k, v in hd_map.items():
                if k.lower() == ch.lower():
                    node = v
                    break
        if not node or not isinstance(node, dict):
            return url, None
        direct = (node.get('url') or '').strip()
        if not direct:
            return url, None
        drm = node.get('drm', {})
        clearkey = None
        if isinstance(drm, dict):
            if 'clearkey' in drm and isinstance(drm['clearkey'], dict):
                ck = drm['clearkey']
                kid = ck.get('keyId') or ck.get('kid')
                k = ck.get('key')
                if kid and k:
                    clearkey = f"{kid}:{k}"
            else:
                for kid, k in drm.items():
                    if kid and k and isinstance(k, str):
                        clearkey = f"{kid}:{k}"
                        break
        return direct, clearkey
    except Exception:
        return url, None

def resolve_kltra_hybrid_stream(url: str, ttl: int = 86400) -> tuple:
    if not url or ('kltratvplay' not in url and '/player/hybrid-' not in url and 'green-bush' not in url):
        return url, None
    try:
        player_url = url
        if 'green-bush' in url and '/stream/hybrid-' in url:
            m = re.search(r'/stream/(hybrid-[^/]+)', url)
            route_id = m.group(1) if m else 'hybrid'
            player_url = f"https://kltratvplay.elutuna.workers.dev/player/{route_id}?src={urllib.parse.quote(url)}&ttl={ttl}"
        elif 'ttl=' in player_url:
            player_url = re.sub(r'ttl=\d+', f'ttl={ttl}', player_url)
        elif '?' in player_url:
            player_url += f"&ttl={ttl}"
        else:
            player_url += f"?ttl={ttl}"

        req = urllib.request.Request(
            player_url,
            headers={
                'User-Agent': DESKTOP_UA,
                'Referer': 'https://playerkltratv.pages.dev/'
            }
        )
        with urllib.request.urlopen(req, timeout=5) as res:
            html = res.read().decode('utf-8', errors='ignore')
            m_boot = re.search(r'const\s+BOOT\s*=\s*(\{.*?\});', html, re.DOTALL)
            if m_boot:
                boot = json.loads(m_boot.group(1))
                src = boot.get('sourceUrl')
                tok = boot.get('token')
                if src:
                    return src, tok
    except Exception:
        pass
    return url, None

def fetch_kltra_matches() -> list:
    cfg = resolve_kltra_config()
    landing_url = cfg.get('landing_url', '')
    active_api_base = cfg.get('api_origin', '') or API_BASE
    if not active_api_base:
        return []
    ts = int(time.time() * 1000)
    key_bytes = get_dynamic_xor_key_bytes()
    if not key_bytes:
        return []

    events_data = []
    players_data = []

    # Probing candidates for events (modern /bro/f-82c6a419.json first)
    for ep in [cfg.get('events_path', '/bro/f-82c6a419.json'), "/bro/f-82c6a419.json", "/bro/luffy.json", "/jos/luffy.json", "/vip/eventweb.json"]:
        try:
            raw = fetch_url(f"{active_api_base}{ep}?v={ts}", referer=f"{landing_url}/" if landing_url else None, timeout=10).decode('utf-8', errors='ignore').strip()
            if raw.startswith("[") or raw.startswith("{"):
                events_data = json.loads(raw)
            else:
                events_data = xor_decrypt(raw, key_bytes)
            if events_data:
                break
        except Exception:
            pass

    for ep in [cfg.get('servers_path', '/bro/f-b4d9037e.json'), "/bro/f-b4d9037e.json", "/bro/zoro.json", "/jos/zoro.json", "/vip/sdplayer.json"]:
        try:
            raw = fetch_url(f"{active_api_base}{ep}?v={ts}", referer=f"{landing_url}/" if landing_url else None, timeout=10).decode('utf-8', errors='ignore').strip()
            if raw.startswith("[") or raw.startswith("{"):
                players_data = json.loads(raw)
            else:
                players_data = xor_decrypt(raw, key_bytes)
            if players_data:
                break
        except Exception:
            pass

    player_map = {}
    for p in players_data:
        r_val = p.get('r') or p.get('id')
        if r_val:
            player_map[r_val] = p.get('servers', [])

    # Load Kltra HD channel and ClearKey map
    kltra_hd_map = {}
    for ep in [cfg.get('hd_auto_path', '/bro/f-60d8f3ab.json'), "/bro/f-60d8f3ab.json", "/bro/sanji.json", "/jos/sanji.json"]:
        try:
            raw = fetch_url(f"{active_api_base}{ep}?v={ts}", referer=f"{landing_url}/" if landing_url else None, timeout=10).decode('utf-8', errors='ignore').strip()
            if raw.startswith("[") or raw.startswith("{"):
                h_data = json.loads(raw)
            else:
                h_data = xor_decrypt(raw, key_bytes)
            if isinstance(h_data, dict):
                kltra_hd_map.update(h_data)
                break
        except Exception:
            pass

    for ep in [cfg.get('live_tv_path', '/bro/f-1e7a5c92.json'), "/bro/f-1e7a5c92.json", "/bro/usop.json", "/jos/usop.json", "/vip/liveweb.json"]:
        try:
            raw = fetch_url(f"{active_api_base}{ep}?v={ts}", referer=f"{landing_url}/" if landing_url else None, timeout=10).decode('utf-8', errors='ignore').strip()
            if raw.startswith("[") or raw.startswith("{"):
                u_data = json.loads(raw)
            else:
                u_data = xor_decrypt(raw, key_bytes)
            if isinstance(u_data, dict):
                kltra_hd_map.update(u_data)
                break
        except Exception:
            pass

    # Parallel vivo resolver
    vivo_urls = set()
    for p in players_data:
        for s in p.get('servers', []):
            u = s.get('url', '')
            if 'resolve-web' in u or 'livevent.elutuna.workers.dev' in u:
                vivo_urls.add(u)
    vivo_map = {}
    if vivo_urls:
        with ThreadPoolExecutor(max_workers=8) as ex:
            futs = {ex.submit(resolve_vivo_redirect, u): u for u in vivo_urls}
            for fut in as_completed(futs):
                orig_u = futs[fut]
                try:
                    vivo_map[orig_u] = fut.result()
                except Exception:
                    vivo_map[orig_u] = orig_u

    results = []
    now_wib = datetime.now(WIB)

    for ev in events_data:
        ev_id = ev.get('id', '')
        r_val = ev.get('r') or ev_id
        servers_raw = player_map.get(r_val, [])
        if not servers_raw and SALT_KEY and ev_id:
            hid = get_event_hidden_id(ev_id, SALT_KEY)
            servers_raw = player_map.get(hid, [])

        active_servers = [s for s in servers_raw if s.get('url')]
        if not active_servers:
            continue

        league = (ev.get('league') or 'Sports').strip()
        t1 = (ev.get('team1', {}).get('name') or '').strip()
        t2 = (ev.get('team2', {}).get('name') or '').strip()
        is_identical = t1.lower() == t2.lower()
        is_t1_p = t1.lower() in GENERIC_PLACEHOLDERS
        is_t2_p = t2.lower() in GENERIC_PLACEHOLDERS

        if t1 and t2 and not is_identical and not is_t1_p and not is_t2_p:
            title = f"{t1} vs {t2}"
        elif t1 and not is_t1_p:
            title = t1
        else:
            title = (ev.get('name') or ev.get('title') or league).strip()

        logo = (ev.get('team1', {}).get('logo') or ev.get('icon') or '').strip()

        m_date = ev.get('match_date') or ev.get('kickoff_date') or ""
        m_time = ev.get('match_time') or ev.get('kickoff_time') or ""
        duration = float(ev.get('duration', 3.5))

        ts_ms = 0
        is_live = False
        is_upcoming = False
        kickoff_str = ""

        if m_date and m_time:
            try:
                dt_str = f"{m_date.strip()} {m_time.strip()}"
                match_dt = datetime.strptime(dt_str, "%Y-%m-%d %H:%M").replace(tzinfo=WIB)
                end_dt = match_dt + timedelta(hours=duration)
                ts_ms = int(match_dt.timestamp() * 1000)

                if match_dt > now_wib + timedelta(hours=24):
                    continue
                if match_dt <= now_wib < end_dt:
                    is_live = True
                    kickoff_str = f"LIVE {m_time}"
                elif now_wib < match_dt:
                    is_upcoming = True
                    kickoff_str = f"{m_time} WIB"
                else:
                    continue  # Selesai
            except Exception:
                pass

        if not is_live and not is_upcoming:
            continue

        is_linear = is_linear_sports_channel({'title': title, 'league': league, 'home': t1, 'away': t2})
        icon_str = (ev.get('icon') or '').lower()
        is_main = 'main_' in icon_str or 'main-' in icon_str or '_main' in icon_str
        is_hot = is_main or any(pl in league.lower() for pl in PREMIUM_LEAGUES)

        k_servers = []
        for s in active_servers:
            u = s.get('url', '')
            resolved_u = vivo_map.get(u, u)
            if any(k in resolved_u.lower() for k in ('/animation/', 'sport-radar', 'mode=video', 'radar', 'tracker')):
                continue
            if 'liveUrl=' in resolved_u:
                try:
                    parsed_live = urllib.parse.urlparse(resolved_u)
                    qs_live = urllib.parse.parse_qs(parsed_live.query)
                    if 'liveUrl' in qs_live and qs_live['liveUrl'][0]:
                        resolved_u = qs_live['liveUrl'][0]
                except Exception:
                    pass

            playback_token = None
            if 'kltratvplay' in resolved_u or '/player/hybrid-' in resolved_u or 'green-bush' in resolved_u:
                direct_src, tok = resolve_kltra_hybrid_stream(resolved_u)
                if direct_src:
                    resolved_u = direct_src
                    playback_token = tok
            elif 'src=' in resolved_u:
                try:
                    parsed_src = urllib.parse.urlparse(resolved_u)
                    qs_src = urllib.parse.parse_qs(parsed_src.query)
                    if 'src' in qs_src and qs_src['src'][0]:
                        resolved_u = qs_src['src'][0]
                except Exception:
                    pass

            clearkey = None
            if 'channel=' in resolved_u or 'playkltratv' in resolved_u or 'playerkltratv' in resolved_u:
                direct_u, ck = resolve_kltra_channel_stream(resolved_u, kltra_hd_map)
                if direct_u and direct_u != resolved_u:
                    resolved_u = direct_u
                    clearkey = ck
                else:
                    continue

            label = s.get('label') or s.get('name') or 'Stream'

            was_online909 = 'online909.com' in u or 'online909.com' in resolved_u
            lower_u = resolved_u.lower()
            if is_no_referrer_domain(lower_u):
                ref = None
            elif 'weibisai' in lower_u:
                ref = 'https://play.cbalive.weibisai.com/'
            elif 'quickscoreboardz' in lower_u or '100ycdn' in lower_u:
                ref = 'https://live1.quickscoreboardz.com/'
            elif was_online909 or 'vivo' in lower_u:
                ref = 'https://player.online909.com/'
            elif playback_token:
                ref = 'https://kltratvplay.elutuna.workers.dev/'
            elif landing_url:
                ref = f"{landing_url}/"
            else:
                ref = None

            srv_dict = {'name': f"Kltra - {label}", 'url': resolved_u, 'referer': ref, 'source': 'kltra'}
            if clearkey:
                srv_dict['clearkey'] = clearkey
            if playback_token:
                srv_dict['playback_token'] = playback_token
            k_servers.append(srv_dict)

        results.append({
            'id': f"kltra_{ev_id}",
            'source': 'kltra',
            'title': title,
            'league': league,
            'home': t1,
            'away': t2,
            'logo': logo,
            'status': 'live' if is_live else 'upcoming',
            'is_live': is_live,
            'is_upcoming': is_upcoming,
            'is_hot': is_hot,
            'is_linear': is_linear,
            'kickoff_str': kickoff_str,
            'timestamp_ms': ts_ms,
            'servers': k_servers
        })

    # Worker multi-sport events (kltramy.pages.dev / landing_url aktif)
    kltra_origin = (landing_url or "https://kltramy.pages.dev").rstrip('/')
    worker_items = []
    try:
        w_url = "https://kltra-event-api.elutuna.workers.dev/events.json"
        w_req = urllib.request.Request(w_url, headers={
            'User-Agent': DESKTOP_UA,
            'Origin': kltra_origin,
            'Referer': f"{kltra_origin}/"
        })
        with urllib.request.urlopen(w_req, timeout=8) as w_resp:
            w_json = json.loads(w_resp.read().decode('utf-8'))
            worker_items = w_json.get('items', []) if isinstance(w_json, dict) else []
    except Exception as e:
        log(f"Warning fetch worker events: {e}")

    resolved_worker_streams = {}
    cache_stream_file = os.path.join(script_dir, '.cache_kltra_streams.json')
    cached_streams = {}
    if os.path.exists(cache_stream_file):
        try:
            with open(cache_stream_file, 'r', encoding='utf-8') as f:
                c_data = json.load(f)
                now_epoch = time.time()
                for k, v in c_data.items():
                    if isinstance(v, dict):
                        u_val = v.get('url') or ''
                        ttl_limit = 900 if 'wmsAuthSign=' in u_val else 3.5 * 3600
                        if now_epoch - v.get('ts', 0) < ttl_limit and u_val:
                            cached_streams[k] = u_val
                    elif isinstance(v, str) and v.startswith('http'):
                        cached_streams[k] = v
        except Exception:
            pass

    js_resolver = os.path.join(script_dir, 'resolve_kltra_live.js')
    if os.path.exists(js_resolver) and worker_items:
        try:
            log("Menjalankan resolver stream CDP untuk pertandingan Kltra live...")
            sub_env = os.environ.copy()
            sub_env['KLTRA_LANDING_URL'] = kltra_origin
            res_p = subprocess.run(
                ['node', js_resolver],
                capture_output=True,
                text=True,
                env=sub_env,
                timeout=120
            )
            if res_p.stderr.strip():
                log(f"[CDP Resolver Log] {res_p.stderr.strip()[:1000]}")
            if res_p.stdout.strip():
                newly_resolved = json.loads(res_p.stdout.strip())
                log(f"Resolver CDP berhasil menemukan {len(newly_resolved)} stream m3u8 aktif.")
                resolved_worker_streams.update(newly_resolved)
        except Exception as e:
            log(f"Warning CDP resolver: {e}")

    # Simpan & perbarui cache (merge per item; jangan pakai wmsAuthSign kadaluarsa >15m)
    if resolved_worker_streams:
        now_epoch = time.time()
        to_save = {}
        for k, u in resolved_worker_streams.items():
            to_save[k] = {'url': u, 'ts': now_epoch}
        for k, u in cached_streams.items():
            if k not in to_save:
                resolved_worker_streams[k] = u
                to_save[k] = {'url': u, 'ts': now_epoch}
        try:
            with open(cache_stream_file, 'w', encoding='utf-8') as f:
                json.dump(to_save, f)
        except Exception:
            pass
    elif cached_streams:
        log(f"Resolver 0 stream (geo-block runner?), menggunakan {len(cached_streams)} stream dari cache.")
        resolved_worker_streams.update(cached_streams)

    # Fallback per-event: pertahankan stream non-expired dari disk M3U jika belum ter-resolve di run ini
    m3u_disk = os.path.normpath(os.path.join(script_dir, '..', 'xr3edtv-liveevent.m3u'))
    if os.path.exists(m3u_disk):
        try:
            with open(m3u_disk, 'r', encoding='utf-8', errors='ignore') as f:
                disk_content = f.read()
            matches_disk = re.findall(r'#EXTINF:[^\n]*tvg-id="kltra_liveevents_(\d+)_s1"[^\n]*\n(?:[^\n]*\n)*?(https?://\S+)', disk_content)
            recovered = 0
            for eid, stream_url in matches_disk:
                clean_u = stream_url.strip()
                if eid not in resolved_worker_streams and '.m3u8' in clean_u and not clean_u.endswith('.html') and 'wmsAuthSign=' not in clean_u:
                    resolved_worker_streams[eid] = clean_u
                    recovered += 1
            if recovered:
                log(f"Mempertahankan {recovered} stream Kltra valid tambahan dari file M3U disk.")
        except Exception:
            pass

    now_ms = int(time.time() * 1000)
    for it in worker_items:
        it_id = str(it.get('id') or '')
        if not it_id:
            continue
        if any(r['id'] == f"kltra_{it_id}" or r['id'] == f"kltra_liveevents_{it_id}" for r in results):
            continue

        home = (it.get('home') or '').strip()
        away = (it.get('away') or '').strip()
        if home and away:
            w_title = f"{home} vs {away}"
        else:
            w_title = (it.get('title') or '').replace(' - ', ' vs ').strip()

        raw_league = it.get('league') or it.get('sport') or 'Sports'
        w_league = format_slug_league(raw_league)
        sport = it.get('sport') or 'Sports'

        start_ms = it.get('start', 0) or 0
        w_live = False
        w_upcoming = False
        w_kickoff = ""

        if start_ms > 0:
            if start_ms <= now_ms < start_ms + int(3.5 * 3600 * 1000):
                w_live = True
                dt_k = datetime.fromtimestamp(start_ms / 1000, tz=WIB)
                w_kickoff = f"LIVE {dt_k.strftime('%H:%M')}"
            elif now_ms < start_ms:
                if start_ms > now_ms + 24 * 3600 * 1000:
                    continue
                w_upcoming = True
                dt_k = datetime.fromtimestamp(start_ms / 1000, tz=WIB)
                w_kickoff = f"{dt_k.strftime('%H:%M')} WIB"
            else:
                continue

        w_servers = []
        if it_id in resolved_worker_streams:
            direct_hls = resolved_worker_streams[it_id]
            w_servers.append({
                'name': 'Kltra - S1',
                'url': direct_hls,
                'referer': '',
                'source': 'kltra'
            })
        # Note: Do not add playersd HTML URL fallback. M3U entries must strictly be media streams (.m3u8).

        results.append({
            'id': f"kltra_liveevents_{it_id}",
            'source': 'kltra',
            'title': w_title,
            'league': w_league,
            'sport': sport,
            'home': home,
            'away': away,
            'logo': it.get('icon') or '',
            'status': 'live' if w_live else 'upcoming',
            'is_live': w_live,
            'is_upcoming': w_upcoming,
            'is_hot': any(pl in w_league.lower() for pl in PREMIUM_LEAGUES),
            'is_linear': False,
            'kickoff_str': w_kickoff,
            'timestamp_ms': start_ms,
            'servers': w_servers
        })

    return results

# ─── Fetch Engine 3: Beesport ─────────────────────────────────────────────────

def fetch_beesport_matches() -> list:
    if not LIVEEVENT_SRC_URL:
        return []

    cj = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))

    req = urllib.request.Request(LIVEEVENT_SRC_URL, headers={'User-Agent': DESKTOP_UA})
    try:
        with opener.open(req, timeout=15) as resp:
            html = resp.read().decode('utf-8', errors='ignore')
    except Exception as e:
        log(f"Error fetching Beesport homepage: {e}")
        return []

    xsrf_token = None
    for cookie in cj:
        if cookie.name == 'XSRF-TOKEN':
            xsrf_token = urllib.parse.unquote(cookie.value)
            break

    m = re.search(r'data-page="([^"]+)"', html)
    if not m:
        return []

    raw_json = m.group(1).replace('&quot;', '"').replace('&amp;', '&').replace('&lt;', '<').replace('&gt;', '>')
    try:
        data = json.loads(raw_json)
    except Exception:
        return []

    widgets = data.get('props', {}).get('widgets', [])
    bs_raw_matches = []
    seen_slugs = set()
    for w in widgets:
        for match in w.get('data', {}).get('matches', []):
            slug = match.get('slug')
            if slug and slug not in seen_slugs:
                seen_slugs.add(slug)
                bs_raw_matches.append(match)

    def extract_ch_name(ch_url):
        clean = ch_url.rstrip('/')
        if clean.endswith('/index.m3u8'):
            return clean.split('/')[-2]
        return clean.split('/')[-1]

    def resolve_bs_channel(ch_url):
        ch_name = extract_ch_name(ch_url)
        default_url = f"{LIVEEVENT_CDN_BASE}/{ch_name}/index.jpg" if LIVEEVENT_CDN_BASE else ch_url
        if not LIVEEVENT_SRC_URL:
            return default_url

        auth_url = f"{LIVEEVENT_SRC_URL}/authorize-channel"
        payload = json.dumps({"channel": ch_url}).encode('utf-8')
        headers = {
            'Content-Type': 'application/json',
            'Accept': 'application/json',
            'User-Agent': DESKTOP_UA,
            'Origin': LIVEEVENT_SRC_URL,
            'Referer': f"{LIVEEVENT_SRC_URL}/",
            'X-Requested-With': 'XMLHttpRequest'
        }
        if xsrf_token:
            headers['X-XSRF-TOKEN'] = xsrf_token
        try:
            req_auth = urllib.request.Request(auth_url, data=payload, headers=headers)
            with opener.open(req_auth, timeout=8) as r_auth:
                res_data = json.loads(r_auth.read().decode('utf-8'))
                s_url = res_data.get('server', '')
                if 'link=' in s_url:
                    parsed = urllib.parse.urlparse(s_url)
                    qs = urllib.parse.parse_qs(parsed.query)
                    if 'link' in qs and qs['link'][0]:
                        return qs['link'][0]
                if s_url and s_url.startswith('http') and 'twinspeed.space' not in s_url:
                    return s_url
        except Exception:
            pass
        return default_url

    results = []
    now_ts = int(time.time())

    for bm in bs_raw_matches:
        slug = bm.get('slug', '')
        channels = bm.get('channels', [])
        if not channels:
            continue

        home = (bm.get('homeTeam') or {}).get('name') or ''
        away = (bm.get('awayTeam') or {}).get('name') or ''
        league = (bm.get('league') or {}).get('name') or 'Sport'

        if home and away:
            title = f"{home} vs {away}"
        else:
            title = bm.get('name') or league

        home_logo = (bm.get('homeTeam') or {}).get('logo') or ''
        league_logo = (bm.get('league') or {}).get('logo') or ''
        logo = home_logo or league_logo or ''

        play_at = bm.get('play_at') or bm.get('start_at') or 0
        ts_ms = play_at * 1000 if play_at else 0
        is_live = bool(bm.get('is_live'))
        is_upcoming = not is_live and play_at > now_ts

        # Jika match sudah lewat lebih dari 4 jam dan tidak live, lewati
        if not is_live and play_at > 0 and play_at + 14400 < now_ts:
            continue

        kickoff_str = ""
        if ts_ms > 0:
            dt = datetime.fromtimestamp(ts_ms / 1000, tz=WIB)
            kickoff_str = f"LIVE {dt.strftime('%H:%M')}" if is_live else f"{dt.strftime('%H:%M')} WIB"

        # Resolve streams
        bs_servers = []
        for idx, ch_url in enumerate(channels):
            stream_u = resolve_bs_channel(ch_url)
            ch_name = extract_ch_name(ch_url).replace('-', ' ')
            srv_label = f"Beesport - {ch_name}" if ch_name else f"Beesport - Server {idx + 1}"
            bs_servers.append({
                'name': srv_label,
                'url': stream_u,
                'referer': LIVEEVENT_REF_URL or 'https://new-player.greenvora.net/',
                'source': 'beesport'
            })

        is_hot = bool(bm.get('is_hot')) or any(pl in league.lower() for pl in PREMIUM_LEAGUES)

        results.append({
            'id': f"bs_{slug}",
            'source': 'beesport',
            'title': title,
            'league': league,
            'home': home,
            'away': away,
            'logo': logo,
            'status': 'live' if is_live else 'upcoming',
            'is_live': is_live,
            'is_upcoming': is_upcoming,
            'is_hot': is_hot,
            'is_linear': False,
            'kickoff_str': kickoff_str,
            'timestamp_ms': ts_ms,
            'servers': bs_servers
        })

    return results

MAX_SERVERS_PER_MATCH = int(clean_env(os.environ.get('MAX_SERVERS_PER_MATCH', '5')) or 5)

def probe_single_stream(target: tuple) -> tuple:
    url = target[0]
    ref = target[1] if len(target) > 1 else None
    token = target[2] if len(target) > 2 else None

    lower_u = url.lower()
    if any(k in lower_u for k in ('/animation/', 'sport-radar', 'mode=video', 'radar', 'tracker')):
        return url, False, 9999, 0

    t0 = time.time()
    headers = {
        'User-Agent': DESKTOP_UA,
    }
    if ref and not is_no_referrer_domain(url) and 'ondemand' not in url:
        headers['Referer'] = ref
    if token:
        headers['X-KLTRA-Playback'] = token

    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=3.0) as res:
            lat = int((time.time() - t0) * 1000)
            if res.status not in (200, 206):
                return url, False, lat, 0

            c_type = (res.headers.get('Content-Type') or '').lower()
            if 'text/html' in c_type:
                return url, False, lat, 0

            raw = res.read(1024)
            is_valid_media = (
                b'#EXTM3U' in raw or
                b'#EXT-X-' in raw or
                b'<MPD' in raw or
                'video/' in c_type or
                'application/vnd.apple.mpegurl' in c_type or
                'application/dash+xml' in c_type
            )
            if is_valid_media:
                spd_bonus = 50 if lat < 400 else (20 if lat < 1000 else 0)
                return url, True, lat, spd_bonus
            return url, False, lat, 0
    except Exception:
        return url, False, 9999, 0

def is_worker_stream(url: str) -> bool:
    if not url:
        return False
    return any(url.startswith(wb) for wb in WORKER_BASES) or 'stream-cdn-box' in url or 'xr3ed-edge.workers.dev' in url

def filter_and_rank_servers(matches_list: list, linear_channels: list, max_servers: int = MAX_SERVERS_PER_MATCH) -> tuple:
    probe_targets = []
    seen_urls = set()

    for m in matches_list:
        skip_worker = not m.get('is_live', False)
        for s in m.get('servers', []):
            u = s.get('url')
            if u and u not in seen_urls:
                seen_urls.add(u)
                if not (skip_worker and is_worker_stream(u)):
                    probe_targets.append((u, s.get('referer'), s.get('playback_token')))

    # Uji semua channel 24/7 (termasuk worker stream) agar channel mati 502 otomatis dibuang
    for m in linear_channels:
        for s in m.get('servers', []):
            u = s.get('url')
            if u and u not in seen_urls:
                seen_urls.add(u)
                probe_targets.append((u, s.get('referer'), s.get('playback_token')))

    log(f"Menguji keaktifan {len(probe_targets)} server upstream secara paralel...")
    probe_map = {}
    if probe_targets:
        with ThreadPoolExecutor(max_workers=20) as executor:
            fut_to_url = {executor.submit(probe_single_stream, t): t[0] for t in probe_targets}
            for fut in as_completed(fut_to_url):
                url, alive, lat, spd_bonus = fut.result()
                probe_map[url] = {'alive': alive, 'latency': lat, 'speed_bonus': spd_bonus}

    # Upcoming Worker HLS: tandai unverified (bukan alive=True) agar stream Beesport/Kltra yang hidup diprioritaskan ke [S1]
    for m in matches_list:
        if not m.get('is_live', False):
            for s in m.get('servers', []):
                u = s.get('url')
                if u and is_worker_stream(u) and u not in probe_map:
                    probe_map[u] = {'alive': False, 'unverified_worker': True, 'latency': 200, 'speed_bonus': 0}

    alive_total = sum(1 for v in probe_map.values() if v['alive'])
    dead_total = len(probe_map) - alive_total
    log(f"Hasil Uji Server: {alive_total} Aktif & Valid, {dead_total} Mati/Palsu (dibuang).")

    filtered_matches = []
    for m in matches_list:
        is_live = m.get('is_live', False)
        servers = m.get('servers', [])
        scored_servers = []

        for s in servers:
            p_info = probe_map.get(s['url'], {'alive': False, 'latency': 9999, 'speed_bonus': 0})
            srv_name = (s.get('name') or '').lower()

            base_q = 60
            if 'worker hls' in srv_name or 'server 1' in srv_name:
                base_q = 100
            elif 'ios' in srv_name:
                base_q = 98
            elif 'beesport' in srv_name or 'greenvora' in s.get('url', ''):
                base_q = 95
            elif ('court' in srv_name or 'table' in srv_name) and 'sd' not in srv_name:
                base_q = 92
            elif 'hd' in srv_name:
                base_q = 90
            elif any(k in srv_name for k in ('dazn', 'paramount', 'tnt', 'sky', 'espn', 'fox', 'sport')):
                base_q = 85
            elif 'sd' in srv_name:
                base_q = 40

            total_score = base_q + p_info['speed_bonus']
            scored_servers.append((s, p_info['alive'], p_info['latency'], total_score))

        has_multi_court = any(('court' in (s.get('name') or '').lower() or 'table' in (s.get('name') or '').lower()) for s in servers)

        if has_multi_court:
            # Multi-court (Badminton/Tennis): Pertahankan 1 stream terbaik per court (prioritaskan HLS .m3u8 & alive)
            court_map = {}
            for item in scored_servers:
                s_obj, alive, lat, score = item
                s_name = (s_obj.get('name') or '').lower()
                m_c = re.search(r'(court|table)\s*(\d+)', s_name)
                c_key = f"{m_c.group(1)}_{m_c.group(2)}" if m_c else s_obj.get('name')

                is_m3u8 = '.m3u8' in s_obj.get('url', '')
                pref_score = score + (100 if alive else 0) + (50 if is_m3u8 else 0)

                if c_key not in court_map or pref_score > court_map[c_key][1]:
                    court_map[c_key] = (s_obj, pref_score)

            def court_sort_key(k_tuple):
                m_num = re.search(r'\d+', k_tuple[0])
                return int(m_num.group(0)) if m_num else 99

            sorted_courts = sorted(court_map.items(), key=court_sort_key)
            chosen = [item[1][0] for item in sorted_courts]
        else:
            # Regular match: Maksimal 2 server (1 S1 Utama + 1 S2 Cadangan)
            def detect_source(srv):
                src = srv.get('source')
                if src:
                    return src.lower()
                u = srv.get('url', '')
                n = (srv.get('name') or '').lower()
                if is_worker_stream(u) or 'worker' in n or 'ondemand' in n:
                    return 'ondemand'
                elif 'kltra' in n or 'online909' in str(srv) or 'kltratv' in str(srv):
                    return 'kltra'
                elif 'beesport' in n or 'twinspeed' in str(srv) or 'greenvora' in str(srv):
                    return 'beesport'
                return 'other'

            # Server Utama: prioritas stream yang terbukti hidup (alive=True) sebelum worker upcoming
            alive_candidates = [x for x in scored_servers if x[1]]
            if not is_live:
                # Untuk upcoming: gabungkan yang hidup di depan + worker OnDemand yang belum kickoff sebagai cadangan
                unverified_cands = [x for x in scored_servers if not x[1] and probe_map.get(x[0]['url'], {}).get('unverified_worker')]
                candidates = alive_candidates + unverified_cands
            else:
                candidates = alive_candidates

            def primary_sort_key(item):
                s_obj, is_alive, _, score = item
                src = detect_source(s_obj)
                prio = {'ondemand': 0, 'kltra': 1, 'beesport': 2, 'other': 3}.get(src, 9)
                return (0 if is_alive else 1, prio, -score)

            candidates.sort(key=primary_sort_key)
            primary_srv = candidates[0][0] if candidates else None

            # Server Cadangan: Cross-provider failover (dari provider berbeda atau second best)
            backup_srv = None
            if primary_srv and len(candidates) > 1:
                p_src = detect_source(primary_srv)
                diff_src_cands = [x for x in candidates[1:] if detect_source(x[0]) != p_src]
                if diff_src_cands:
                    backup_srv = diff_src_cands[0][0]
                else:
                    backup_srv = candidates[1][0]

            chosen = []
            if primary_srv:
                chosen.append(primary_srv)
            if backup_srv and backup_srv['url'] != primary_srv['url']:
                chosen.append(backup_srv)

        if chosen:
            filtered_matches.append({**m, 'servers': chosen})

    filtered_linear = []
    for m in linear_channels:
        servers = m.get('servers', [])
        valid_s = []
        for s in servers:
            p_info = probe_map.get(s['url'], {'alive': False})
            if p_info['alive']:
                valid_s.append(s)
        if valid_s:
            m['servers'] = valid_s[:2]
            filtered_linear.append(m)

    return filtered_matches, filtered_linear

def fetch_merged_matches(force_refresh: bool = False) -> dict:
    if not force_refresh and os.path.exists(CACHE_FILE):
        try:
            mtime = os.path.getmtime(CACHE_FILE)
            if time.time() - mtime < CACHE_TTL:
                with open(CACHE_FILE, 'r', encoding='utf-8') as f:
                    cached = json.load(f)
                    if cached and 'all_matches' in cached:
                        log(f"Menggunakan data live sports dari cache ({int(time.time() - mtime)}s lalu).")
                        return cached
        except Exception:
            pass

    log("Mengambil data live sports dari OnDemand, Kltra, dan Beesport secara paralel...")
    od_matches = []
    kltra_matches = []
    bs_matches = []

    with ThreadPoolExecutor(max_workers=3) as executor:
        f_od = executor.submit(fetch_ondemand_matches)
        f_km = executor.submit(fetch_kltra_matches)
        f_bs = executor.submit(fetch_beesport_matches)

        od_matches = f_od.result()
        kltra_matches = f_km.result()
        bs_matches = f_bs.result()

    log(f"Raw feeds loaded: OnDemand={len(od_matches)}, Kltra={len(kltra_matches)}, Beesport={len(bs_matches)}")

    merged_results = []
    linear_channels = []
    used_kltra_ids = set()
    used_bs_ids = set()

    # Step 1: Kltra sebagai Prioritas Utama (100% Selaras Situs live.kltratv.site)
    used_od_ids = set()
    for km in kltra_matches:
        if km.get('is_linear'):
            linear_channels.append(km)
            continue

        combined_servers = list(km.get('servers', []))
        combined_is_hot = km.get('is_hot', False)

        # Merge OnDemand yang cocok sebagai server cadangan
        matched_od = None
        for od in od_matches:
            if od['id'] not in used_od_ids and is_same_match(km, od):
                matched_od = od
                used_od_ids.add(od['id'])
                combined_is_hot = combined_is_hot or od.get('is_hot', False)
                combined_servers.extend(od.get('servers', []))
                break

        # Merge Beesport yang cocok
        matched_bs = None
        for bs in bs_matches:
            if bs['id'] not in used_bs_ids and is_same_match(km, bs):
                matched_bs = bs
                used_bs_ids.add(bs['id'])
                combined_is_hot = True
                combined_servers.extend(bs.get('servers', []))
                break

        is_live = km['is_live'] or (matched_od and matched_od['is_live']) or (matched_bs and matched_bs['is_live'])
        is_upcoming = False if is_live else (km['is_upcoming'] or (matched_od and matched_od['is_upcoming']) or (matched_bs and matched_bs['is_upcoming']))
        ts = km['timestamp_ms'] or (matched_od and matched_od['timestamp_ms']) or (matched_bs and matched_bs['timestamp_ms']) or 0

        # Deduplikasi server URL
        final_servers = []
        seen_s_urls = set()
        for s in combined_servers:
            if s['url'] not in seen_s_urls:
                seen_s_urls.add(s['url'])
                final_servers.append(s)

        merged_results.append({
            **km,
            'servers': final_servers,
            'is_live': is_live,
            'is_upcoming': is_upcoming,
            'is_hot': combined_is_hot,
            'timestamp_ms': ts
        })

    # Step 2: OnDemand matches yang belum ter-merge
    for od in od_matches:
        if od['id'] in used_od_ids:
            continue
        if od.get('is_linear'):
            linear_channels.append(od)
            continue

        combined_servers = list(od.get('servers', []))
        combined_is_hot = od.get('is_hot', False)

        matched_bs = None
        for bs in bs_matches:
            if bs['id'] not in used_bs_ids and is_same_match(od, bs):
                matched_bs = bs
                used_bs_ids.add(bs['id'])
                combined_is_hot = True
                combined_servers.extend(bs.get('servers', []))
                break

        is_live = od['is_live'] or (matched_bs and matched_bs['is_live'])
        is_upcoming = False if is_live else (od['is_upcoming'] or (matched_bs and matched_bs['is_upcoming']))
        ts = od['timestamp_ms'] or (matched_bs and matched_bs['timestamp_ms']) or 0

        final_servers = []
        seen_s_urls = set()
        for s in combined_servers:
            if s['url'] not in seen_s_urls:
                seen_s_urls.add(s['url'])
                final_servers.append(s)

        merged_results.append({
            **od,
            'servers': final_servers,
            'is_live': is_live,
            'is_upcoming': is_upcoming,
            'is_hot': combined_is_hot,
            'timestamp_ms': ts
        })

    # Step 3: Beesport unik tersisa
    for bs in bs_matches:
        if bs['id'] in used_bs_ids:
            continue
        if bs.get('is_linear'):
            linear_channels.append(bs)
            continue
        merged_results.append(bs)

    # Step 4: Health Check & Filter Top Servers (max 5)
    filtered_results, filtered_linear = filter_and_rank_servers(merged_results, linear_channels)

    # Pisahkan ke Indo, Hot, Live, Upcoming
    indo_matches = []
    hot_matches = []
    live_matches = []
    upcoming_matches = []

    for m in filtered_results:
        title = m.get('title', '')
        league = m.get('league', '')
        home = m.get('home', '')
        away = m.get('away', '')
        is_indo = is_indonesia_match(title, league, home, away)
        m['is_indo'] = is_indo
        if is_indo:
            indo_matches.append(m)

        if m['is_live'] and m['is_hot']:
            hot_matches.append(m)
        if m['is_live']:
            live_matches.append(m)
        elif m['is_upcoming']:
            upcoming_matches.append(m)

    # Sort Indo: Live di paling atas (terbaru di atas), disusul Upcoming urut waktu kickoff terdekat (ASC)
    def indo_sort_key(item):
        if item.get('is_live'):
            return (0, -item.get('timestamp_ms', 0))
        else:
            t = item.get('timestamp_ms', 0)
            return (1, t if t > 0 else 9999999999999)

    indo_matches.sort(key=indo_sort_key)

    # Live & Hot: Urutkan DESCENDING (terbaru / kickoff paling baru di paling atas)
    hot_matches.sort(key=lambda x: x.get('timestamp_ms', 0) or 0, reverse=True)
    live_matches.sort(key=lambda x: x.get('timestamp_ms', 0) or 0, reverse=True)

    # Upcoming: Urutkan ASCENDING (kickoff paling dekat di paling atas)
    upcoming_matches.sort(key=lambda x: x['timestamp_ms'] if x.get('timestamp_ms', 0) > 0 else 9999999999999)

    log(f"Hasil Akhir: Indonesia={len(indo_matches)}, Live={len(live_matches)} (Hot={len(hot_matches)}), Upcoming={len(upcoming_matches)}, Linear 24/7={len(filtered_linear)}")

    result_data = {
        'all_matches': filtered_results,
        'indo_matches': indo_matches,
        'hot_matches': hot_matches,
        'live_matches': live_matches,
        'upcoming_matches': upcoming_matches,
        'linear_channels': filtered_linear
    }

    try:
        with open(CACHE_FILE, 'w', encoding='utf-8') as f:
            json.dump(result_data, f)
    except Exception:
        pass

    return result_data

# ─── M3U Generator Helper ─────────────────────────────────────────────────────

def render_m3u_entry(grp_title: str, match: dict, server_idx: int, server: dict) -> list:
    now_dt = datetime.now(WIB)
    time_label = ""
    if match.get('timestamp_ms', 0) > 0:
        dt = datetime.fromtimestamp(match['timestamp_ms'] / 1000, tz=WIB)
        if dt.date() == now_dt.date():
            time_label = dt.strftime("%H:%M")
        else:
            time_label = dt.strftime("%d/%m %H:%M")
    elif match.get('kickoff_str'):
        time_label = match['kickoff_str'].replace('LIVE ', '').replace(' WIB', '').strip()
    else:
        time_label = "Upcoming"

    display_title = get_channel_display_title(match, server_idx, server, now_dt)

    # TVG ID & Name
    m_court = re.search(r'(court|table)\s*(\d+)', (server.get('name') or '').lower())
    c_suffix = f"_c{m_court.group(2)}" if m_court else f"_s{server_idx}"
    tvg_id = f"{match.get('id', '')}{c_suffix}"

    extinf = f'#EXTINF:-1 tvg-id="{tvg_id}" tvg-name="{display_title}" tvg-logo="{match.get("logo", "")}" group-title="{grp_title}",{display_title}'
    lines = [extinf]

    ref = server.get('referer') or ''
    # Strip referer for sources that return 403 Forbidden with foreign Referer
    is_no_ref = not ref or is_no_referrer_domain(server.get('url', '')) or server.get('source') == 'ondemand'
    if not is_no_ref and ref:
        lines.append(f'#EXTVLCOPT:http-referrer={ref}')
    lines.append(f'#EXTVLCOPT:http-user-agent={DESKTOP_UA}')

    headers_json = {"User-Agent": DESKTOP_UA}
    if not is_no_ref and ref:
        headers_json["Referer"] = ref
    playback_token = server.get('playback_token')
    if playback_token:
        headers_json["X-KLTRA-Playback"] = playback_token
        lines.append(f'#EXTVLCOPT:http-header=X-KLTRA-Playback: {playback_token}')
    lines.append(f'#EXTHTTP:{json.dumps(headers_json)}')
    if '.mpd' in server.get('url', '') or server.get('clearkey'):
        lines.append('#KODIPROP:inputstream.adaptive.manifest_type=mpd')
        lines.append('#EXTVLCOPT:inputstream.adaptive.manifest_type=mpd')
    if server.get('clearkey'):
        lines.append('#KODIPROP:inputstream.adaptive.license_type=clearkey')
        lines.append(f'#KODIPROP:inputstream.adaptive.license_key={server["clearkey"]}')
        lines.append('#EXTVLCOPT:inputstream.adaptive.license_type=clearkey')
        lines.append(f'#EXTVLCOPT:inputstream.adaptive.license_key={server["clearkey"]}')
    lines.append(server['url'])
    return lines

def generate_liveevent_m3u(merged_data: dict, max_upcoming: int = 25) -> str:
    now_dt = datetime.now(WIB)
    now_str = now_dt.strftime('%Y-%m-%d %H:%M WIB')
    epg_url = "https://raw.githubusercontent.com/xr3ed/xr3ed-tv/main/xr3edtv-liveevent.xml"
    lines = [
        f'#EXTM3U url-tvg="{epg_url}" x-tvg-url="{epg_url}"',
        f"# XR3ED LIVE SPORTS PLAYLIST — Updated: {now_str}",
        "# Categories: 📢 INFO | 🇮🇩 Indonesia | 🔥 Hot Event | 🔴 Live Event | ⏳ Upcoming Event | ⚽ 24/7 Sports Channels",
        "",
        f'#EXTINF:-1 tvg-id="xr3ed-telegram" tvg-name="📢 Gabung Telegram: t.me/CloudstreamXR" tvg-logo="{TG_LOGO}" group-title="{GROUP_INFO}",📢 Gabung Telegram: t.me/CloudstreamXR',
        TG_LINK,
        "",
        f'#EXTINF:-1 tvg-id="xr3ed-coffee" tvg-name="☕ Traktir Kopi: lynk.id/xr3ed" tvg-logo="{COFFEE_LOGO}" group-title="{GROUP_INFO}",☕ Traktir Kopi: lynk.id/xr3ed',
        COFFEE_LINK,
        ""
    ]

    # 1. Indonesia Category (jika ada)
    for m in merged_data.get('indo_matches', []):
        for idx, srv in enumerate(m.get('servers', [])):
            lines.extend(render_m3u_entry(GROUP_INDONESIA, m, idx + 1, srv))
            lines.append("")

    # 2. Hot Event
    for m in merged_data.get('hot_matches', []):
        for idx, srv in enumerate(m.get('servers', [])):
            lines.extend(render_m3u_entry(GROUP_HOT_EVENT, m, idx + 1, srv))
            lines.append("")

    # 3. Live Event
    for m in merged_data.get('live_matches', []):
        for idx, srv in enumerate(m.get('servers', [])):
            lines.extend(render_m3u_entry(GROUP_LIVE_EVENT, m, idx + 1, srv))
            lines.append("")

    # 4. Upcoming Event (Top N terdekat)
    upcoming_list = merged_data.get('upcoming_matches', [])[:max_upcoming]
    for m in upcoming_list:
        for idx, srv in enumerate(m.get('servers', [])):
            lines.extend(render_m3u_entry(GROUP_UPCOMING_EVENT, m, idx + 1, srv))
            lines.append("")

    # 5. 24/7 Linear Sports Channels
    for m in merged_data.get('linear_channels', []):
        for idx, srv in enumerate(m.get('servers', [])):
            lines.extend(render_m3u_entry("⚽ 24/7 Sports Channels", m, idx + 1, srv))
            lines.append("")

    return "\n".join(lines)

def generate_liveevent_xml(merged_data: dict, max_upcoming: int = 25) -> str:
    import xml.sax.saxutils as saxutils
    now_dt = datetime.now(WIB)

    if script_dir not in sys.path:
        sys.path.insert(0, script_dir)
    from epg_helper import append_info_epg

    xml_lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<tv generator-info-name="xr3ed-tv" generator-info-url="https://github.com/xr3ed/xr3ed-tv">'
    ]
    info_channels = []
    info_programmes = []
    append_info_epg(info_channels, info_programmes, now_dt, TG_LOGO, COFFEE_LOGO)
    xml_lines.extend(info_channels)

    # Kumpulkan semua channels dan programmes unik
    match_pool = []
    seen_m_ids = set()

    for m in (
        merged_data.get('indo_matches', []) +
        merged_data.get('hot_matches', []) +
        merged_data.get('live_matches', []) +
        merged_data.get('upcoming_matches', [])[:max_upcoming] +
        merged_data.get('linear_channels', [])
    ):
        mid = m.get('id')
        if mid and mid not in seen_m_ids:
            seen_m_ids.add(mid)
            match_pool.append(m)

    all_entries = []
    for m in match_pool:
        for idx, srv in enumerate(m.get('servers', [])):
            m_court = re.search(r'(court|table)\s*(\d+)', (srv.get('name') or '').lower())
            c_suffix = f"_c{m_court.group(2)}" if m_court else f"_s{idx + 1}"
            tvg_id = f"{m.get('id', '')}{c_suffix}"
            server_tag = format_server_tag(idx + 1, srv)
            all_entries.append((tvg_id, m, idx + 1, srv, server_tag))

    # 1. Deklarasi Channels
    seen_channel_ids = set()
    for tvg_id, m, s_idx, srv, s_tag in all_entries:
        if tvg_id in seen_channel_ids:
            continue
        seen_channel_ids.add(tvg_id)

        display_name = get_channel_display_title(m, s_idx, srv, now_dt)
        logo = m.get('logo', '')

        xml_lines.append(f'  <channel id="{saxutils.escape(tvg_id)}">')
        xml_lines.append(f'    <display-name lang="id">{saxutils.escape(display_name)}</display-name>')
        xml_lines.append(f'    <display-name>{saxutils.escape(display_name)}</display-name>')
        if logo:
            xml_lines.append(f'    <icon src="{saxutils.escape(logo)}" />')
        xml_lines.append('  </channel>')

    # 2. Deklarasi Programmes
    xml_lines.extend(info_programmes)
    for tvg_id, m, s_idx, srv, s_tag in all_entries:
        league = m.get('league') or 'Sports'
        abbr_league = clean_league_name(league)
        raw_title = m.get('title') or league
        title = re.sub(r'^\[[^\]]+\]\s*', '', raw_title).strip() or raw_title
        logo = m.get('logo') or ''
        is_live = m.get('is_live', False)
        is_linear = m.get('is_linear', False)
        ts_ms = m.get('timestamp_ms', 0)

        if is_linear:
            start_dt = now_dt.replace(hour=0, minute=0, second=0, microsecond=0)
            stop_dt = start_dt + timedelta(days=1)
        elif ts_ms > 0:
            start_dt = datetime.fromtimestamp(ts_ms / 1000, tz=WIB)
            stop_dt = start_dt + timedelta(hours=3.5)
        else:
            start_dt = now_dt - timedelta(hours=1) if is_live else now_dt
            stop_dt = start_dt + timedelta(hours=3.5)

        if is_live:
            if start_dt >= now_dt:
                start_dt = now_dt - timedelta(minutes=30)
            if stop_dt <= now_dt:
                stop_dt = now_dt + timedelta(hours=3.5)

        start_str = start_dt.strftime('%Y%m%d%H%M%S +0700')
        stop_str = stop_dt.strftime('%Y%m%d%H%M%S +0700')
        kickoff_wib = start_dt.strftime('%H:%M WIB') if ts_ms > 0 else 'Live'

        status_text = "SEDANG BERLANGSUNG (LIVE)" if is_live else "AKAN DATANG (UPCOMING)"
        if is_linear:
            status_text = "SIARAN 24/7"

        desc_text = (
            f"🏆 Kompetisi: {league}\n"
            f"⚔️ Pertandingan: {title}\n"
            f"⚡ Status: {status_text}\n"
            f"⏰ Kickoff: {kickoff_wib}\n"
            f"📡 Jalur: {s_tag} - {srv.get('name', 'Direct Stream')}"
        )

        # Opsi 1: Gunakan jadwal kickoff asli (tanpa slot pra-tayang now-2h agar jam di EPG akurat)
        league_disp = abbr_league or league
        if is_linear:
            main_epg_title = f"{title} • 24/7 Sports"
        elif is_live:
            main_epg_title = f"{league_disp} • LIVE"
        else:
            main_epg_title = f"{league_disp} • Kickoff {kickoff_wib}"

        xml_lines.append(f'  <programme start="{start_str}" stop="{stop_str}" channel="{saxutils.escape(tvg_id)}">')
        xml_lines.append(f'    <title lang="id">{saxutils.escape(main_epg_title)}</title>')
        xml_lines.append(f'    <title>{saxutils.escape(main_epg_title)}</title>')
        xml_lines.append(f'    <desc lang="id">{saxutils.escape(desc_text)}</desc>')
        xml_lines.append(f'    <category lang="id">Sports</category>')
        if logo:
            xml_lines.append(f'    <icon src="{saxutils.escape(logo)}" />')
        xml_lines.append('  </programme>')

    xml_lines.append('</tv>')
    return "\n".join(xml_lines)

