"""
epg_helper.py
=============
Shared XMLTV EPG generator helpers for xr3ed-tv playlists.
"""

from datetime import datetime, timedelta, timezone
import xml.sax.saxutils as saxutils

WIB = timezone(timedelta(hours=7))


def append_info_epg(
    channels_xml: list[str],
    programmes_xml: list[str],
    now_dt: datetime,
    tg_logo: str,
    coffee_logo: str,
) -> None:
    """Append XMLTV <channel> and 24h <programme> entries for INFO channels."""
    start_str = (now_dt - timedelta(hours=2)).strftime("%Y%m%d%H%M%S +0700")
    stop_str = (now_dt + timedelta(hours=24)).strftime("%Y%m%d%H%M%S +0700")

    info_items = [
        {
            "id": "xr3ed-telegram",
            "name": "📢 Gabung Telegram: t.me/CloudstreamXR",
            "logo": tg_logo,
            "title": "Scan QR • Update Playlist & Diskusi (t.me/CloudstreamXR)",
            "desc": (
                "Putar channel ini untuk scan QR grup Telegram CloudStreamXR.\n"
                "Dapatkan update playlist TV, live sports terbaru, dan info domain aktif."
            ),
        },
        {
            "id": "xr3ed-coffee",
            "name": "☕ Traktir Kopi: lynk.id/xr3ed",
            "logo": coffee_logo,
            "title": "Scan QRIS • Dukung Server xr3ed-tv Tetap Gratis",
            "desc": (
                "Putar channel ini untuk scan QRIS donasi via GoPay, OVO, DANA, ShopeePay, "
                "BCA, atau mobile banking.\nLink alternatif: lynk.id/xr3ed"
            ),
        },
    ]

    for item in info_items:
        cid = saxutils.escape(item["id"])
        cname = saxutils.escape(item["name"])
        ctitle = saxutils.escape(item["title"])
        cdesc = saxutils.escape(item["desc"])
        clogo = saxutils.escape(item["logo"])

        channels_xml.append(f'  <channel id="{cid}">')
        channels_xml.append(f'    <display-name lang="id">{cname}</display-name>')
        channels_xml.append(f'    <display-name>{cname}</display-name>')
        if clogo:
            channels_xml.append(f'    <icon src="{clogo}" />')
        channels_xml.append("  </channel>")

        programmes_xml.append(f'  <programme start="{start_str}" stop="{stop_str}" channel="{cid}">')
        programmes_xml.append(f'    <title lang="id">{ctitle}</title>')
        programmes_xml.append(f'    <title>{ctitle}</title>')
        programmes_xml.append(f'    <desc lang="id">{cdesc}</desc>')
        programmes_xml.append('    <category lang="id">Info</category>')
        if clogo:
            programmes_xml.append(f'    <icon src="{clogo}" />')
        programmes_xml.append("  </programme>")


def _emit_programme(
    programmes_xml: list[str],
    cid_esc: str,
    start_str: str,
    stop_str: str,
    prog_title: str,
    desc_text: str,
    logo_esc: str,
    category: str,
) -> None:
    title_esc = saxutils.escape(prog_title)
    desc_esc = saxutils.escape(desc_text)
    cat_esc = saxutils.escape(category)
    programmes_xml.append(f'  <programme start="{start_str}" stop="{stop_str}" channel="{cid_esc}">')
    programmes_xml.append(f'    <title lang="id">{title_esc}</title>')
    programmes_xml.append(f'    <title>{title_esc}</title>')
    programmes_xml.append(f'    <desc lang="id">{desc_esc}</desc>')
    programmes_xml.append(f'    <category lang="id">{cat_esc}</category>')
    if logo_esc:
        programmes_xml.append(f'    <icon src="{logo_esc}" />')
    programmes_xml.append("  </programme>")


def append_match_epg(
    channels_xml: list[str],
    programmes_xml: list[str],
    seen_ids: set[str],
    tvg_id: str,
    display_name: str,
    logo: str,
    now_dt: datetime,
    ts_ms: int,
    is_live: bool,
    match_title: str,
    league: str,
    sport_name: str = "Sports",
    server_info: str = "Server 1",
) -> None:
    """Append XMLTV <channel> and active/upcoming <programme> entries for a match."""
    if not tvg_id or tvg_id in seen_ids:
        return
    seen_ids.add(tvg_id)

    cid_esc = saxutils.escape(tvg_id)
    dname_esc = saxutils.escape(display_name)
    logo_esc = saxutils.escape(logo or "")

    channels_xml.append(f'  <channel id="{cid_esc}">')
    channels_xml.append(f'    <display-name lang="id">{dname_esc}</display-name>')
    channels_xml.append(f'    <display-name>{dname_esc}</display-name>')
    if logo_esc:
        channels_xml.append(f'    <icon src="{logo_esc}" />')
    channels_xml.append("  </channel>")

    if ts_ms and ts_ms > 0:
        start_dt = datetime.fromtimestamp(ts_ms / 1000, tz=WIB)
        stop_dt = start_dt + timedelta(hours=3, minutes=30)
        if start_dt.date() == now_dt.date():
            kickoff_wib = start_dt.strftime("%H:%M WIB")
        else:
            kickoff_wib = start_dt.strftime("%d/%m %H:%M WIB")
    else:
        start_dt = now_dt - timedelta(minutes=30) if is_live else now_dt
        stop_dt = start_dt + timedelta(hours=3, minutes=30)
        kickoff_wib = "Live" if is_live else "Segera"

    if is_live:
        if start_dt >= now_dt:
            start_dt = now_dt - timedelta(minutes=30)
        if stop_dt <= now_dt:
            stop_dt = now_dt + timedelta(hours=3, minutes=30)

    league_disp = (league or "").strip() or sport_name or "Sports"
    status_text = "SEDANG BERLANGSUNG (LIVE)" if is_live else "AKAN DATANG (UPCOMING)"
    desc_text = (
        f"🏆 Kompetisi: {league_disp} ({sport_name})\n"
        f"⚽ Pertandingan: {match_title}\n"
        f"⚡ Status: {status_text}\n"
        f"⏰ Kickoff: {kickoff_wib}\n"
        f"📡 Jalur: {server_info}"
    )

    start_str = start_dt.strftime("%Y%m%d%H%M%S +0700")
    stop_str = stop_dt.strftime("%Y%m%d%H%M%S +0700")

    # Isi slot saat ini untuk match Upcoming supaya tidak muncul "No EPG teleguide"
    if not is_live and start_dt > now_dt:
        pre_start_str = (now_dt - timedelta(hours=2)).strftime("%Y%m%d%H%M%S +0700")
        _emit_programme(
            programmes_xml,
            cid_esc,
            pre_start_str,
            start_str,
            f"{league_disp} • Kickoff {kickoff_wib}",
            desc_text,
            logo_esc,
            sport_name or "Sports",
        )
        main_title = f"{league_disp} • LIVE {kickoff_wib}"
    elif is_live:
        main_title = f"{league_disp} • LIVE"
    else:
        main_title = f"{league_disp} • {kickoff_wib}"

    _emit_programme(
        programmes_xml,
        cid_esc,
        start_str,
        stop_str,
        main_title,
        desc_text,
        logo_esc,
        sport_name or "Sports",
    )


def finalize_xmltv(channels_xml: list[str], programmes_xml: list[str]) -> str:
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<tv generator-info-name="xr3ed-tv" generator-info-url="https://github.com/xr3ed/xr3ed-tv">',
    ]
    lines.extend(channels_xml)
    lines.extend(programmes_xml)
    lines.append("</tv>")
    return "\n".join(lines)
