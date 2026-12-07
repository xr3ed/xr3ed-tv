#!/usr/bin/env python3
"""
sync_liveevent3.py
===================
Sinkronisasi jadwal & direct stream Live Event 3 (xr3edtv-liveevent3.m3u).
Mendukung Live Sport (1) & Live Sport 2 (SportPlus).
Mencakup match LIVE dan UPCOMING 100% lengkap tanpa filter yang membuang jadwal.
Engine ini generik: seluruh URL target, struktur endpoint, aturan parsing,
dan fungsi decrypt murni dimuat dari environment variable / GitHub Secrets.
"""

import os
import sys
import re
import json
import base64
import hashlib
import urllib.request
import urllib.error
from datetime import datetime, timezone, timedelta
from concurrent.futures import ThreadPoolExecutor, as_completed

try:
    sys.stdout.reconfigure(encoding='utf-8')
except Exception:
    pass

script_dir = os.path.dirname(os.path.abspath(__file__))
if script_dir not in sys.path:
    sys.path.insert(0, script_dir)
from epg_helper import append_info_epg, append_match_epg, finalize_xmltv
env_file = os.path.normpath(os.path.join(script_dir, '..', '.env'))
try:
    from dotenv import load_dotenv
    if os.path.exists(env_file):
        load_dotenv(env_file, override=True, interpolate=False)
    else:
        load_dotenv(override=True, interpolate=False)
except ImportError:
    pass

def log(msg: str):
    print(f"[{datetime.now().strftime('%H:%M:%S')}] {msg}", flush=True)

def clean_env(val: str) -> str:
    return (val or '').strip().lstrip('\ufeff\uffef\u200b\u200c\u200d').strip()

# ─── Load Environment Variables ─────────────────────────────────────────────
BASE_URL = clean_env(os.environ.get('EVENT3_BASE_URL', '')).rstrip('/')
ENDPOINTS_RAW = clean_env(os.environ.get('EVENT3_ENDPOINTS', ''))
PARSER_RULES_RAW = clean_env(os.environ.get('EVENT3_PARSER_RULES', ''))
DECRYPTOR_RAW = clean_env(os.environ.get('EVENT3_DECRYPTOR', ''))
HEADERS_RAW = clean_env(os.environ.get('EVENT3_HEADERS', ''))
OUTPUT_FILE = clean_env(os.environ.get('EVENT3_OUTPUT', '')) or 'xr3edtv-liveevent3.m3u'

if not BASE_URL or not ENDPOINTS_RAW or not PARSER_RULES_RAW or not DECRYPTOR_RAW:
    log("FATAL: Environment variables rahasia belum dikonfigurasi (EVENT3_*).")
    log("Pastikan EVENT3_BASE_URL, EVENT3_ENDPOINTS, EVENT3_PARSER_RULES, dan EVENT3_DECRYPTOR terisi.")
    sys.exit(1)

try:
    ENDPOINTS = json.loads(ENDPOINTS_RAW)
    if not isinstance(ENDPOINTS, list):
        raise ValueError("EVENT3_ENDPOINTS harus berupa JSON array.")
except Exception as e:
    log(f"FATAL: Gagal parsing EVENT3_ENDPOINTS: {e}")
    sys.exit(1)

try:
    RULES = json.loads(PARSER_RULES_RAW)
    if not isinstance(RULES, dict):
        raise ValueError("EVENT3_PARSER_RULES harus berupa JSON object.")
except Exception as e:
    log(f"FATAL: Gagal parsing EVENT3_PARSER_RULES: {e}")
    sys.exit(1)

HTTP_HEADERS = {}
if HEADERS_RAW:
    try:
        HTTP_HEADERS = json.loads(HEADERS_RAW)
    except Exception:
        HTTP_HEADERS = {'User-Agent': 'Mozilla/5.0'}
else:
    HTTP_HEADERS = {'User-Agent': 'Mozilla/5.0'}

# ─── Load Decryptor Function (Dynamic In-Memory) ─────────────────────────────
decrypt_stream = None
try:
    code_text = DECRYPTOR_RAW
    if 'def ' not in code_text and not code_text.strip().startswith('import'):
        try:
            pad = code_text + '=' * (-len(code_text) % 4)
            code_text = base64.b64decode(pad).decode('utf-8')
        except Exception:
            pass

    scope = {}
    exec(code_text, scope)
    decrypt_stream = scope.get('extract_stream') or scope.get('decrypt') or scope.get('decode')
    if not callable(decrypt_stream):
        raise ValueError("Fungsi 'extract_stream', 'decrypt', atau 'decode' tidak ditemukan dalam modul decryptor.")
except Exception as e:
    log(f"FATAL: Gagal inisialisasi modul decryptor: {e}")
    sys.exit(1)

WIB = timezone(timedelta(hours=7))

GROUP_INFO = "📢 INFO"
GROUP_INDO = "🇮🇩 Indonesia"
GROUP_LIVE = "🔴 Live Event"
GROUP_UPCOMING = "⏳ Upcoming Event"

TG_LINK = "https://raw.githubusercontent.com/xr3ed/xr3ed-tv/main/assets/info_telegram.m3u8"
TG_LOGO = "https://raw.githubusercontent.com/xr3ed/xr3ed-tv/main/assets/telegram.png"
COFFEE_LINK = "https://raw.githubusercontent.com/xr3ed/xr3ed-tv/main/assets/info_qris.m3u8"
COFFEE_LOGO = "https://raw.githubusercontent.com/xr3ed/xr3ed-tv/main/assets/coffee.png"

SPORT_ICONS = {
    'soccer': 'football.png',
    'football': 'football.png',
    'basketball': 'basketball.png',
    'tennis': 'tennis.png',
    'badminton': 'badminton.png',
    'baseball': 'baseball.png',
    'volleyball': 'volleyball.png',
    'table tennis': 'sports.png',
    'handball': 'handball.png',
    'boxing': 'fighting.png',
    'mma': 'fighting.png',
    'fighting': 'fighting.png',
    'rugby': 'rugby.png',
    'american football': 'american_football.png',
    'motorsport': 'motorsport.png',
    'f1': 'motorsport.png',
    'futsal': 'football.png',
    'cycling': 'cycling.png',
    'golf': 'golf.png',
    'cricket': 'cricket.png',
}

def get_sport_icon(category_name: str) -> str:
    cat_lower = (category_name or '').lower()
    for k, v in SPORT_ICONS.items():
        if k in cat_lower:
            return f"https://raw.githubusercontent.com/xr3ed/xr3ed-tv/main/assets/sports/{v}"
    return "https://raw.githubusercontent.com/xr3ed/xr3ed-tv/main/assets/sports/sports.png"

def fetch_json_data(endpoint: str):
    if endpoint.startswith('http://') or endpoint.startswith('https://'):
        url = endpoint
    else:
        url = f"{BASE_URL}/{endpoint.lstrip('/')}"
    try:
        req = urllib.request.Request(url, headers=HTTP_HEADERS)
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode('utf-8'))
            return (endpoint, data)
    except Exception as e:
        log(f"Gagal mengambil {endpoint}: {e}")
        return (endpoint, None)

def clean_title_for_norm(title: str) -> str:
    # Hapus tag status depan: [S1], LIVE, [LIVE], ⏳ ... WIB, ⏳ Upcoming, 🔴 dll.
    t = re.sub(r'^([🔴⏳]\s*)?(\[S\d+\]|LIVE|\[LIVE\]|\d{1,2}/\d{1,2}\s+\d{1,2}:\d{2}\s*WIB|\d{1,2}:\d{2}\s*WIB|Upcoming)?\s*', '', title)
    # Hapus tag server belakang jika ada: [Server 1]
    t = re.sub(r'\s*\[Server\s+\d+\]', '', t)
    # Hapus tag turnamen depan: [Turnamen]
    t = re.sub(r'^\[[^\]]+\]\s*', '', t)
    # Hapus bullet separator
    t = t.split('•')[0].strip()
    t = t.lower().replace('—', 'vs').replace('-', ' ')
    t = re.sub(r'\b(fc|cf|sc|fk)\b', '', t)
    return " ".join(t.split())

def stream_quality_score(url: str) -> int:
    u = (url or '').lower()
    score = 0
    # Prioritaskan CDN paling stabil, cepat, dan lancar (Tencent / Wangsu / China Sports CDN)
    if any(k in u for k in ['pulltx.cqsycw.com', 'pullws-ac.yiom1.com', 'pulltx.', 'pullws.']):
        score += 100
    elif any(k in u for k in ['klmysrmyy.com', 'yiom1.com', 'cqsycw.com']):
        score += 90
    elif 'vivo155.com' in u:
        score += 60
    elif 'sportvideodata.com' in u:
        score += 30
    elif u.startswith('http') and not any(k in u for k in ['?match=', '?upcoming=', 'api.onsport']):
        score += 20
    else:
        score = -100

    # Prioritaskan kualitas video tertinggi (HD / 1080p / high-bitrate p1)
    if any(k in u for k in ['1080', 'fhd', 'p1.m3u8']):
        score += 25
    elif any(k in u for k in ['720', 'hd', 'p2.m3u8']):
        score += 15
    elif 'p4.m3u8' in u:
        score += 10
    elif any(k in u for k in ['sd', 'p7.m3u8', 'p8.m3u8', 'p9.m3u8']):
        score += 5

    return score

def load_existing_playlist_streams(filepath: str) -> dict:
    if not os.path.exists(filepath):
        return {}
    streams_by_match = {}
    try:
        with open(filepath, 'r', encoding='utf-8', errors='ignore') as f:
            lines = [l.strip() for l in f if l.strip()]
        
        curr_match = None
        for line in lines:
            if line.startswith('#EXTINF'):
                parts = line.split(',', 1)
                if len(parts) > 1:
                    curr_match = clean_title_for_norm(parts[1])
            elif line.startswith('http') and curr_match:
                url_clean = line.split('|')[0].strip()
                if ('sportvideodata' in url_clean or 'vivo155' in url_clean or '.m3u8' in url_clean) and 'api.onsport365' not in url_clean:
                    if curr_match not in streams_by_match:
                        streams_by_match[curr_match] = []
                    if url_clean not in streams_by_match[curr_match]:
                        streams_by_match[curr_match].append(url_clean)
                curr_match = None
    except Exception as e:
        log(f"Gagal membaca cache playlist sebelumnya: {e}")
    return streams_by_match

def parse_all_matches():
    log(f"Mengambil data dari {len(ENDPOINTS)} endpoint...")
    all_responses = []
    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = [pool.submit(fetch_json_data, ep) for ep in ENDPOINTS]
        for fut in as_completed(futures):
            res = fut.result()
            if res and res[1] is not None:
                all_responses.append(res)

    log(f"Total endpoint berhasil dimuat: {len(all_responses)}")

    name_k = RULES.get('name_key', 'name')
    cat_k = RULES.get('category_key', 'category')
    tourn_k = RULES.get('tournament_key', 'playing')
    time_k = RULES.get('time_key', 'time')
    ts_k = RULES.get('timestamp_key', 'timestamp')
    streams_k = RULES.get('streams_key', 'streams')
    url_k = RULES.get('url_key', 'url')
    stream_name_k = RULES.get('stream_name_key', 'name')
    indo_keywords = [k.lower() for k in RULES.get('indonesia_keywords', [])]
    detail_api_base = clean_env(str(RULES.get('detail_api_base', '')))
    live_streams_k = clean_env(str(RULES.get('live_streams_key', 'ls')))

    # Kumpulkan ID match SportPlus yang berstatus live untuk diambil stream aktifnya
    live_sp_ids = set()
    for endpoint, data in all_responses:
        if isinstance(data, dict) and 'items' in data:
            for it in data.get('items', []):
                if isinstance(it, dict) and str(it.get('status', '')).lower() == 'live' and it.get('id'):
                    live_sp_ids.add(it.get('id'))

    detail_cache = {}
    if detail_api_base and live_sp_ids:
        log(f"Mengambil stream detail untuk {len(live_sp_ids)} pertandingan live SportPlus...")
        err_samples = []
        def fetch_detail_stream(m_id):
            u = f"{detail_api_base}{m_id}"
            try:
                headers = dict(HTTP_HEADERS)
                site_ref = clean_env(str(RULES.get('site_referer', '')))
                client_ip = clean_env(str(RULES.get('client_ip', '')))
                headers['Referer'] = site_ref if site_ref else f"{BASE_URL}/"
                if client_ip:
                    headers['X-Forwarded-For'] = client_ip
                    headers['X-Real-IP'] = client_ip
                    headers['Client-IP'] = client_ip
                    headers['True-Client-IP'] = client_ip
                req = urllib.request.Request(u, headers=headers)
                with urllib.request.urlopen(req, timeout=6) as r:
                    d = json.loads(r.read().decode('utf-8'))
                    item_data = d.get('item')
                    if not item_data and len(err_samples) < 3:
                        err_samples.append(f"{m_id}: no item (resp keys: {list(d.keys())})")
                    ls = item_data.get(live_streams_k, []) if isinstance(item_data, dict) else []
                    if item_data and not ls and len(err_samples) < 3:
                        err_samples.append(f"{m_id}: no ls (item keys: {list(item_data.keys())[:6]})")
                    return (m_id, ls if isinstance(ls, list) else [])
            except Exception as e:
                if len(err_samples) < 3:
                    err_samples.append(f"{m_id}: {e}")
                return (m_id, [])

        with ThreadPoolExecutor(max_workers=16) as pool:
            for m_id, ls in pool.map(fetch_detail_stream, list(live_sp_ids)):
                if ls:
                    detail_cache[m_id] = ls
        log(f"Stream live aktif SportPlus terhubung: {len(detail_cache)} / {len(live_sp_ids)}")
        if err_samples:
            log(f"Sample error detail: {', '.join(err_samples)}")

    now_ts = int(datetime.now(timezone.utc).timestamp())
    parsed_matches = {}
    existing_cached_streams = load_existing_playlist_streams(OUTPUT_FILE)

    for endpoint, data in all_responses:
        # Cek apakah SportPlus format (dict dengan 'items') atau Legacy (list)
        if isinstance(data, dict) and 'items' in data:
            items = data.get('items', [])
            tourn_map = data.get('resolve', {}).get('mapTournaments', {})
            sport_label = endpoint.split('sport_id=')[-1].split('&')[0].capitalize() if 'sport_id=' in endpoint else 'Sports'

            for item in items:
                if not isinstance(item, dict):
                    continue
                raw_name = clean_env(str(item.get('name', '')))
                if not raw_name:
                    h = item.get('home', {}).get('name', '')
                    a = item.get('away', {}).get('name', '')
                    raw_name = f"{h} vs {a}" if h and a else ''
                if not raw_name:
                    continue

                t_norm = raw_name.lower().replace('—', 'vs').replace('-', ' ')
                t_norm = re.sub(r'\b(fc|cf|sc|fk)\b', '', t_norm)
                norm_key = " ".join(t_norm.split())

                t_id = item.get('tournament_id')
                tournament = tourn_map.get(str(t_id), {}).get('name', '') or tourn_map.get(t_id, {}).get('name', '')
                if tournament:
                    tournament = re.sub(r'\s*\d{1,2}:\d{2}$', '', tournament).strip()

                status = str(item.get('status', '')).lower()
                if status in ['closed', 'ended', 'finished', 'cancelled']:
                    continue
                is_live = (status == 'live')

                start_iso = item.get('start', '')
                ts = 0
                time_str = ''
                if start_iso:
                    clean_iso = start_iso
                    if len(clean_iso) >= 5 and clean_iso[-5] in ['+', '-'] and ':' not in clean_iso[-5:]:
                        clean_iso = clean_iso[:-2] + ':' + clean_iso[-2:]
                    elif clean_iso.endswith('Z'):
                        clean_iso = clean_iso[:-1] + '+00:00'
                    try:
                        dt = datetime.fromisoformat(clean_iso)
                        ts = int(dt.timestamp())
                        dt_wib = dt.astimezone(WIB)
                        time_str = dt_wib.strftime('%H:%M WIB')
                    except Exception:
                        pass

                # Cek stream jika ada di detail_cache atau di item
                valid_streams = []
                match_id = item.get('id')
                if match_id and match_id in detail_cache:
                    for s_idx, s_url in enumerate(detail_cache[match_id]):
                        if s_url and isinstance(s_url, str) and s_url.startswith('http'):
                            valid_streams.append({'name': f'Stream {s_idx+1}', 'url': s_url})
                # Do NOT reuse unverified stale cached streams (causes 404 buffering)

                raw_streams = item.get(streams_k, [])
                if isinstance(raw_streams, list):
                    for s in raw_streams:
                        u = s.get(url_k, '') if isinstance(s, dict) else (s if isinstance(s, str) else '')
                        direct_url = decrypt_stream(u)
                        if direct_url and direct_url.startswith('http'):
                            valid_streams.append({'name': 'Stream', 'url': direct_url})

                if not valid_streams:
                    # Upcoming match atau match tanpa stream aktif
                    fallback_stream = f"{BASE_URL}/?match={norm_key.replace(' ', '-')}" if BASE_URL else ""
                    valid_streams.append({'name': 'Match Info', 'url': fallback_stream or (f"{detail_api_base}{match_id}" if detail_api_base and match_id else "")})

                check_text = f"{raw_name} {tournament}".lower()
                is_indo = any(kw in check_text for kw in indo_keywords)
                logo = get_sport_icon(sport_label)

                if norm_key in parsed_matches:
                    existing = parsed_matches[norm_key]
                    exist_urls = {x['url'] for x in existing['streams']}
                    for vs in valid_streams:
                        if vs['url'] not in exist_urls:
                            existing['streams'].append(vs)
                            exist_urls.add(vs['url'])
                else:
                    parsed_matches[norm_key] = {
                        'name': raw_name,
                        'category': sport_label,
                        'tournament': tournament,
                        'time_str': time_str,
                        'timestamp': ts,
                        'is_live': is_live,
                        'is_indo': is_indo,
                        'logo': logo,
                        'streams': valid_streams
                    }

        elif isinstance(data, list):
            # Format Legacy multi-JSON
            for item in data:
                if not isinstance(item, dict):
                    continue

                raw_name = clean_env(str(item.get(name_k, '')))
                if not raw_name:
                    continue

                t_norm = raw_name.lower().replace('—', 'vs').replace('-', ' ')
                t_norm = re.sub(r'\b(fc|cf|sc|fk)\b', '', t_norm)
                norm_key = " ".join(t_norm.split())
                category = clean_env(str(item.get(cat_k, ''))) or 'Sports'
                tournament = clean_env(str(item.get(tourn_k, '')))
                if tournament:
                    tournament = re.sub(r'\s*\d{1,2}:\d{2}$', '', tournament).strip()
                time_str = clean_env(str(item.get(time_k, '')))
                ts_val = item.get(ts_k, 0)
                try:
                    ts = int(ts_val) if ts_val else 0
                    if ts > 1e11:
                        ts = ts // 1000
                except Exception:
                    ts = 0

                raw_streams = item.get(streams_k, [])
                valid_streams = []
                if isinstance(raw_streams, list):
                    for s in raw_streams:
                        if isinstance(s, dict):
                            u = s.get(url_k, '')
                            label = s.get(stream_name_k, 'Stream')
                        elif isinstance(s, str):
                            u = s
                            label = 'Stream'
                        else:
                            continue

                        direct_url = decrypt_stream(u)
                        if direct_url and direct_url.startswith('http'):
                            valid_streams.append({'name': label, 'url': direct_url})

                is_live = False
                time_lower = time_str.lower()
                if any(x in time_lower for x in ['finish', 'ended', 'closed', 'ft', 'postp', 'cancel']):
                    continue
                if 'progress' in time_lower or 'live' in time_lower or "'" in time_lower or 'ht' in time_lower or 'quarter' in time_lower:
                    is_live = True
                elif ts > 0:
                    if (now_ts >= ts) and (now_ts <= ts + 3 * 3600) and valid_streams:
                        is_live = True
                    elif ts < (now_ts - 3 * 3600):
                        continue

                if not valid_streams:
                    # Upcoming match tanpa stream: sertakan link halaman target
                    page_ref = item.get('page', '')
                    fallback_stream = f"{BASE_URL}/{page_ref}" if page_ref else f"{BASE_URL}/?upcoming={norm_key.replace(' ', '-')}"
                    valid_streams.append({'name': 'Match Info', 'url': fallback_stream})

                check_text = f"{raw_name} {tournament}".lower()
                is_indo = any(kw in check_text for kw in indo_keywords)

                logo = clean_env(str(item.get('image', '')))
                if not logo or not logo.startswith('http') or 'fav.png' in logo:
                    logo = get_sport_icon(category)

                if norm_key in parsed_matches:
                    existing = parsed_matches[norm_key]
                    exist_urls = {x['url'] for x in existing['streams']}
                    for vs in valid_streams:
                        if vs['url'] not in exist_urls:
                            existing['streams'].append(vs)
                            exist_urls.add(vs['url'])
                else:
                    parsed_matches[norm_key] = {
                        'name': raw_name,
                        'category': category,
                        'tournament': tournament,
                        'time_str': time_str,
                        'timestamp': ts,
                        'is_live': is_live,
                        'is_indo': is_indo,
                        'logo': logo,
                        'streams': valid_streams
                    }

    return list(parsed_matches.values())

def generate_m3u_and_epg(matches: list, epg_filename: str = 'xr3edtv-liveevent3.xml') -> tuple[str, str]:
    now_dt = datetime.now(WIB)
    now_wib = now_dt.strftime('%Y-%m-%d %H:%M')
    epg_url = f"https://raw.githubusercontent.com/xr3ed/xr3ed-tv/main/{epg_filename}?t={int(now_dt.timestamp())}"

    epg_channels = []
    epg_programmes = []
    epg_seen_ids = set()
    append_info_epg(epg_channels, epg_programmes, now_dt, TG_LOGO, COFFEE_LOGO)

    lines = [
        f'#EXTM3U url-tvg="{epg_url}" x-tvg-url="{epg_url}"',
        f"# XR3ED LIVE SPORTS PLAYLIST (LIVE EVENT 3) — Updated: {now_wib} WIB",
        "# Categories: 📢 INFO | 🇮🇩 Indonesia | 🔴 Live Event | ⏳ Upcoming Event",
        "",
        f'#EXTINF:-1 tvg-id="xr3ed-telegram" tvg-name="📢 Gabung Telegram: t.me/CloudstreamXR" tvg-logo="{TG_LOGO}" group-title="{GROUP_INFO}",📢 Gabung Telegram: t.me/CloudstreamXR',
        TG_LINK,
        "",
        f'#EXTINF:-1 tvg-id="xr3ed-coffee" tvg-name="☕ Traktir Kopi: lynk.id/xr3ed" tvg-logo="{COFFEE_LOGO}" group-title="{GROUP_INFO}",☕ Traktir Kopi: lynk.id/xr3ed',
        COFFEE_LINK,
        ""
    ]

    indo_matches = []
    live_matches = []
    upcoming_matches = []

    for m in matches:
        if m['is_indo']:
            indo_matches.append(m)
        elif m['is_live']:
            live_matches.append(m)
        else:
            upcoming_matches.append(m)

    # Sort indo: live first, then upcoming by timestamp ASC
    indo_matches.sort(key=lambda x: (0 if x['is_live'] else 1, x['timestamp'] if x['timestamp'] > 0 else 9999999999))
    # Sort upcoming by timestamp
    upcoming_matches.sort(key=lambda x: x['timestamp'] if x['timestamp'] > 0 else 9999999999)

    ua_header = HTTP_HEADERS.get('User-Agent', 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36')
    referer_header = HTTP_HEADERS.get('Referer', 'https://player.787200.com/')

    def add_match_entries(m_list, group_title, prefix_status):
        now_dt = datetime.now(WIB)
        for m in m_list:
            match_name = m['name']
            tournament = m['tournament']
            logo = m['logo']

            is_match_live = (prefix_status == 'LIVE' or m['is_live'])

            # Tentukan label waktu untuk upcoming (Opsi A: ringkas di judul, detail di EPG)
            short_time = ""
            if not is_match_live:
                if m['timestamp'] > 0:
                    match_dt = datetime.fromtimestamp(m['timestamp'], tz=WIB)
                    if match_dt.date() == now_dt.date():
                        short_time = match_dt.strftime('%H:%M')
                    else:
                        short_time = match_dt.strftime('%d/%m %H:%M')
                elif m['time_str']:
                    short_time = m['time_str'].replace('WIB', '').strip()
                else:
                    short_time = "Upcoming"

            # Urutkan stream berdasarkan skor kualitas & kestabilan CDN tertinggi
            seen_urls = set()
            sorted_streams = []
            for s in sorted(m['streams'], key=lambda x: stream_quality_score(x.get('url', '')), reverse=True):
                u_str = s.get('url', '').strip()
                if stream_quality_score(u_str) < 0:
                    continue
                if u_str and u_str not in seen_urls:
                    seen_urls.add(u_str)
                    sorted_streams.append(s)

            if not sorted_streams:
                continue

            # Batasi server: Jika live ambil max 3 server terbaik (Server 1 paling bening/lancar, S2 & S3 cadangan)
            # Jika upcoming: ambil 1 link info
            if is_match_live:
                streams_to_write = sorted_streams[:3]
            else:
                streams_to_write = sorted_streams[:1]

            total_streams = len(streams_to_write)
            tvg_id = f"event3-{hashlib.md5(match_name.encode('utf-8')).hexdigest()[:10]}"
            epg_display_title = f"🔴 [S1] {match_name}" if is_match_live else f"⏳ {short_time} [S1] {match_name}"
            append_match_epg(
                epg_channels,
                epg_programmes,
                epg_seen_ids,
                tvg_id=tvg_id,
                display_name=epg_display_title,
                logo=logo,
                now_dt=now_dt,
                ts_ms=(m['timestamp'] * 1000) if m['timestamp'] > 0 else 0,
                is_live=is_match_live,
                match_title=match_name,
                league=(tournament or '').strip() or 'Live Sports',
                sport_name='Sports',
                server_info=f"{total_streams} Server" if total_streams > 1 else "Server 1",
            )

            for idx, stream in enumerate(streams_to_write):
                server_num = idx + 1
                if is_match_live:
                    entry_title = f"🔴 [S{server_num}] {match_name}"
                else:
                    entry_title = f"⏳ {short_time} [S{server_num}] {match_name}"

                stream_url = stream['url']
                # Tentukan referer yang tepat (vivo155 -> player.787200.com, sportvideodata -> site_referer)
                site_ref = clean_env(str(RULES.get('site_referer', '')))
                if "vivo155.com" in stream_url or "787200.com" in stream_url:
                    ref = "https://player.787200.com/"
                elif "sportvideodata.com" in stream_url or "onsport365" in stream_url:
                    ref = site_ref if site_ref else f"{BASE_URL}/"
                else:
                    ref = referer_header

                lines.append(f'#EXTINF:-1 tvg-id="{tvg_id}" tvg-name="{entry_title}" tvg-logo="{logo}" group-title="{group_title}",{entry_title}')
                lines.append(f'#EXTVLCOPT:http-referrer={ref}')
                lines.append(f'#EXTVLCOPT:http-user-agent={ua_header}')
                lines.append(f'#EXTHTTP:{{"User-Agent": "{ua_header}", "Referer": "{ref}"}}')
                lines.append(f'{stream_url}|Referer={ref}&User-Agent={ua_header}')
                lines.append("")

    if indo_matches:
        add_match_entries(indo_matches, GROUP_INDO, 'INDO')
    if live_matches:
        add_match_entries(live_matches, GROUP_LIVE, 'LIVE')
    if upcoming_matches:
        add_match_entries(upcoming_matches, GROUP_UPCOMING, 'UPCOMING')

    return "\n".join(lines), finalize_xmltv(epg_channels, epg_programmes)

def main():
    log("=== Sinkronisasi Live Event 3 Dimulai ===")
    matches = parse_all_matches()
    log(f"Pertandingan tervalidasi: {len(matches)}")

    epg_file = os.path.splitext(OUTPUT_FILE)[0] + '.xml'
    m3u_content, epg_content = generate_m3u_and_epg(matches, epg_file)

    if os.path.basename(script_dir) == 'scripts':
        out_path = os.path.normpath(os.path.join(script_dir, '..', OUTPUT_FILE))
        epg_path = os.path.normpath(os.path.join(script_dir, '..', epg_file))
    else:
        out_path = os.path.normpath(os.path.join(script_dir, OUTPUT_FILE))
        epg_path = os.path.normpath(os.path.join(script_dir, epg_file))

    with open(out_path, 'w', encoding='utf-8', newline='\n') as f:
        f.write(m3u_content)
    with open(epg_path, 'w', encoding='utf-8', newline='\n') as f:
        f.write(epg_content)

    total_streams = max(0, sum(1 for l in m3u_content.splitlines() if l.startswith(('http://', 'https://'))) - 2)
    size_kb = os.path.getsize(out_path) / 1024
    log(f"Playlist berhasil disimpan ke: {out_path} ({size_kb:.1f} KB, {total_streams} streams) dan EPG ke: {epg_path}")
    log("=== Sinkronisasi Live Event 3 Selesai ===")

if __name__ == '__main__':
    main()
