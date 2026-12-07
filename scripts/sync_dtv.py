#!/usr/bin/env python3
"""
sync_dtv.py
Generator playlist xr3ed-dtv.m3u untuk repo xr3ed/xr3ed-tv.
Mengambil daftar saluran bersih dari Cloudflare Worker dan mendistribusikan URL
secara merata ke 5 Worker. Tanpa logika protokol sumber maupun hardcoded secret.
"""

import json
import os
import sys
import urllib.parse
import urllib.request
from pathlib import Path


def clean_env(name: str, default: str = "") -> str:
    return (os.environ.get(name, default) or "").strip()


WORKER_URLS = [
    u.strip().rstrip("/")
    for u in clean_env("DTV_WORKER_URLS").split(",")
    if u.strip()
]
WORKER_KEY = clean_env("DTV_WORKER_KEY")
OUTPUT_FILE = clean_env("DTV_OUTPUT", "xr3ed-dtv.m3u") or "xr3ed-dtv.m3u"


def fetch_catalog() -> dict:
    if not WORKER_URLS or not WORKER_KEY:
        raise RuntimeError("DTV_WORKER_URLS atau DTV_WORKER_KEY belum diset.")

    last_err = None
    for base in WORKER_URLS:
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
                    return data
        except Exception as exc:
            last_err = exc
    raise RuntimeError(f"Semua Worker gagal merespons /catalog: {last_err}")


def render_m3u(data: dict) -> str:
    channels = data.get("channels", [])
    categories = data.get("categories", [])
    cat_rank = {c: i for i, c in enumerate(categories)}

    channels.sort(
        key=lambda c: (
            cat_rank.get(c.get("group", ""), 999),
            0 if c.get("isLiveEvent") else 1,
            c.get("order", 0),
        )
    )

    lines = ["#EXTM3U"]
    n_workers = len(WORKER_URLS)

    for idx, ch in enumerate(channels):
        worker_base = WORKER_URLS[idx % n_workers]
        ch_id = ch["id"]
        name = (ch.get("name") or ch_id).replace("\n", " ").strip()
        group = (ch.get("group") or "General").replace('"', "'").strip()
        logo = (ch.get("logo") or "").replace('"', "").strip()
        tvg_id = (ch.get("tvgId") or "").replace('"', "").strip()
        mode = ch.get("mode", "s")
        ext = ch.get("ext", "m3u8")

        attrs = [f'group-title="{group}"']
        if tvg_id:
            attrs.append(f'tvg-id="{tvg_id}"')
        if logo:
            attrs.append(f'tvg-logo="{logo}"')

        lines.append(f'#EXTINF:-1 {" ".join(attrs)},{name}')

        drm = ch.get("drm")
        if isinstance(drm, dict):
            drm_type = drm.get("type")
            if ext == "mpd":
                lines.append("#KODIPROP:inputstream.adaptive.manifest_type=mpd")
            if drm_type == "clearkey" and drm.get("key"):
                lines.append("#KODIPROP:inputstream.adaptive.license_type=org.w3.clearkey")
                lines.append(f'#KODIPROP:inputstream.adaptive.license_key={drm["key"]}')
            elif drm_type == "widevine" and drm.get("licToken"):
                lic_url = f'{worker_base}/lic?t={urllib.parse.quote(drm["licToken"], safe="")}'
                lines.append("#KODIPROP:inputstream.adaptive.license_type=com.widevine.alpha")
                lines.append(f"#KODIPROP:inputstream.adaptive.license_key={lic_url}")

        stream_url = f"{worker_base}/{mode}/{urllib.parse.quote(ch_id, safe='')}.{ext}"
        lines.append(stream_url)

    return "\n".join(lines) + "\n"


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

    data = fetch_catalog()
    m3u_text = render_m3u(data)
    out_path = Path(OUTPUT_FILE)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(m3u_text, encoding="utf-8")
    print(f"Sukses menulis {len(data.get('channels', []))} channel ke {OUTPUT_FILE}")


if __name__ == "__main__":
    main()
