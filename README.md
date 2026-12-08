# ⚡ XR3ED-TV (All-In-One IPTV Master Playlist)

Otomatisasi sinkronisasi playlist IPTV terlengkap yang menggabungkan **🔴 Siaran Langsung Olahraga (Live Sports Harian)** dan **📺 Channel TV 24/7 (Nasional & Internasional)** dengan multi-server, failover otomatis, dan dukungan panduan EPG resmi.

---

## 🚀 Fitur Unggulan

- ⚽ **Live Sports Event Terdedikasi (`xr3edtv-liveevent.m3u`)**: Playlist siaran langsung olahraga multi-source dengan failover on-demand dan skor langsung.
- ⚡ **Live Sports Event 2 (`xr3edtv-liveevent2.m3u`)**: Playlist olahraga RBTV+ dengan prioritas kategori Timnas/Klub Indonesia dan Cloudflare edge resolver.
- 🌐 **Live Sports Event 3 (`xr3edtv-liveevent3.m3u`)**: Playlist siaran langsung olahraga direct HLS m3u8 (multi-server tanpa proxy) dengan kategori Indonesia, Live, dan Upcoming.
- 🛰️ **Live TV & Sports Edge (`xr3ed-dtv.m3u`)**: Playlist TV Nasional, Olahraga, Blockbuster, Kids, News, dan Live Event aktif dengan Edge Worker resolver, pemilihan server hidup otomatis, EPG XML lengkap (`xr3ed-dtv.xml`), poster bersih otomatis, serta dukungan `#KODIPROP` (ClearKey & Widevine).
- 🦴 **BoneTV Hybrid Edge (`xr3ed-btv.m3u`)**: Playlist ribuan saluran TV Nasional, Sports, Liga Eropa/Indonesia, Movies, Internasional & Live Event dengan hybrid 5-akun Cloudflare Worker (`302` CDN publik + proxy segmen terenkripsi + proxy lisensi Widevine) serta panduan EPG XML (`xr3ed-btv.xml`).
- 🔴 **Sinkronisasi Otomatis**: GitHub Actions workflow berjalan otomatis setiap 5 menit untuk memperbarui jadwal pertandingan dan token stream live terkini.
- 📺 **TV Nasional & Internasional 24/7**: Channel TV Indonesia (RCTI, Trans, SCTV, Indosiar, TVRI, dll) dengan sistem cadangan `Server 1`, `Server 2`, `Server 3` dan logo resmi beresolusi tinggi.
- ⚡ **Multi-Server & Anti-Duplikat**: Menggabungkan beberapa link sumber per channel ke dalam satu nama channel terstruktur, otomatis membuang duplikat mati.
- 🛡️ **Zero-Leak Secret Engine**: Seluruh logika crawling, endpoint sumber, aturan ekstraksi, dan algoritma decryptor disimpan secara aman di GitHub Secrets.
- 📑 **Panduan Jadwal TV (EPG XML)**: Terintegrasi dengan XMLTV EPG guide resmi.

---

## 🔗 Daftar Playlist M3U (Direct RAW)

Masukkan link RAW di bawah ini langsung ke aplikasi IPTV player favorit kamu (**OTT Navigator, TiviMate, VLC, Kodi, Smart TV, Android Box, iOS / Android**):

### 🌟 1. Master Playlist All-In-One (Live Sports + TV 24/7)
> **Rekomendasi Utama** — Berisi info + siaran langsung olahraga hari ini di bagian atas + seluruh channel TV 24/7 di bawahnya.

```text
https://raw.githubusercontent.com/xr3ed/xr3ed-tv/main/xr3dtv.m3u8
```

---

### ⚽ 2. Dedicated Live Sports Event Playlist (Khusus Olahraga Harian)
> **Khusus Pecinta Bola & Olahraga** — Fokus 100% pada siaran langsung match sepakbola (EPL, Serie A, La Liga, Bundesliga, UCL) dan olahraga dunia tanpa channel TV biasa.

```text
https://raw.githubusercontent.com/xr3ed/xr3ed-tv/main/xr3edtv-liveevent.m3u
```

---

### ⚡ 3. Dedicated Live Sports Event 2 Playlist (RBTV+ Provider)
> **Khusus Olahraga RBTV+ dengan Prioritas Indonesia** — Filter real-time pertandingan live & upcoming dengan 3 kategori: `🇮🇩 Indonesia` di posisi teratas, `🔴 Live Event`, dan `⏳ Upcoming Event`. Dilengkapi Cloudflare resolver dinamis.

```text
https://raw.githubusercontent.com/xr3ed/xr3ed-tv/main/xr3edtv-liveevent2.m3u
```

---

### 🌐 4. Dedicated Live Sports Event 3 Playlist (Alternative Provider)
> **Direct HLS Stream Multi-Kategori** — Siaran langsung olahraga harian direct m3u8 (multi-server tanpa proxy) dengan kategori: `📢 INFO`, `🇮🇩 Indonesia`, `🔴 Live Event`, dan `⏳ Upcoming Event`.

```text
https://raw.githubusercontent.com/xr3ed/xr3ed-tv/main/xr3edtv-liveevent3.m3u
```

---

### 📺 5. 24/7 Channels Only Playlist (Murni TV Linear)
> Berisi seluruh siaran TV 24/7 (Nasional, Olahraga 24/7, Film HBO, Kartun, Berita, Religi, Mancanegara, Musik).

```text
https://raw.githubusercontent.com/xr3ed/xr3ed-tv/main/nasional.m3u
```

---

### 🛰️ 6. Live TV & Sports Edge Playlist (TV 24/7 + Live Event + EPG)
> **Edge Resolver Terdistribusi** — Berisi saluran TV Nasional, Sports, Sport+, Blockbuster, Kids, Knowledge, News, Religion, serta Live Event yang sedang berlangsung dengan seleksi server hidup otomatis (`HLS` non-DRM, `ClearKey`, & `Widevine`) dan panduan jadwal EPG (`xr3ed-dtv.xml`).

```text
https://raw.githubusercontent.com/xr3ed/xr3ed-tv/main/xr3ed-dtv.m3u
```

---

### 🦴 7. BoneTV Hybrid Edge Playlist (TV 24/7 + Liga & Live Event + EPG)
> **Hybrid 5-Akun Edge Resolver** — Ribuan saluran TV Nasional, Liga Eropa & Indonesia, Sports, Movies, Internasional, dan Live Event aktif dengan dukungan ClearKey & Widevine proxy serta EPG (`xr3ed-btv.xml`).

```text
https://raw.githubusercontent.com/xr3ed/xr3ed-tv/main/xr3ed-btv.m3u
```

---

## 📂 Struktur Kategori Playlist

### 🌟 A. Master Playlist All-In-One (`xr3dtv.m3u8`)
```
📂 [xr3dtv.m3u8]
 ├── 📢 INFO (Telegram: t.me/CloudstreamXR & Lynk.id: lynk.id/xr3ed)
 ├── 🔥 Hot Event (Big Matches LIVE)
 ├── 🔴 Live Event (Semua Olahraga LIVE: Bola, F1, UFC, Tenis, Badminton)
 ├── ⏳ Upcoming Event (Top 10 Match Terdekat Mendatang)
 ├── 🥊 FIGHT & COMBAT (Hanya jika ada match LIVE: UFC, Boxing, MMA, WWE)
 ├── 🇮🇩 NASIONAL (Channel TV Indonesia, Multi-Server 1, 2, 3)
 ├── ⚽ SPORTS (Channel TV 24/7: beIN Sports, SPOTV, Fight Sports, dll)
 ├── 🏆 LIGA CHAMPION (Arena Sport & Digi Sport)
 ├── ⚽ LIGA INGGRIS (Fubo Sports)
 ├── ⚽ LIGA SPANYOL (LaLiga Feeds)
 ├── ⚽ LIGA ITALIA (Serie A Feeds)
 ├── ⚽ LIGA JERMAN (Bundesliga Feeds)
 ├── 🏎️ OTOMOTIF (Cars.TV, Canal Motor, Choppertown)
 ├── 🎬 MOVIES & ENTERTAINMENT (HBO Pack, Cinemax, HITS, tvN)
 ├── 👫 KIDS & ANIME (Animax, DreamWorks, Cartoonito, Anime 24/7)
 ├── 📚 DOCUMENTARY & KNOWLEDGE (BBC Earth, History, Love Nature)
 ├── 🛰 NEWS & BUSINESS (CNBC, CNN, FOX News, IDX)
 ├── ☪️ ISLAM (Al Quran, TVMU, Al Iman, TV9)
 ├── ✝️ KRISTEN (EWTN, GMS, LIFE, Reformed 21)
 ├── 🇲🇾 MALAYSIA (RTM & Drama Hebat)
 ├── 🇰🇷 KOREA (tvN, tvN Movies, ONE HD, Arirang)
 ├── 🇨🇳 CHINA (CCTV & Dragon TV)
 └── 🎵 MUSIC (Radio & Video Musik)
```

### ⚽ B. Playlist Live Event (`xr3edtv-liveevent.m3u`)
```
📂 [xr3edtv-liveevent.m3u]
 ├── 📢 INFO (Telegram: t.me/CloudstreamXR & Lynk.id: lynk.id/xr3ed)
 ├── 🔥 Hot Event (Big Matches pilihan yang SEDANG LIVE saat ini)
 ├── 🔴 Live Event (Semua pertandingan live broadcast On The Air)
 └── ⏳ Upcoming Event (10 pertandingan mendatang terdekat dengan jadwal WIB)
```

### ⚡ C. Playlist Live Event 2 (RBTV+) (`xr3edtv-liveevent2.m3u`)
```
📂 [xr3edtv-liveevent2.m3u]
 ├── 📢 INFO (Telegram: t.me/CloudstreamXR & Lynk.id: lynk.id/xr3ed)
 ├── 🇮🇩 Indonesia (Semua match Indonesia: Live & Upcoming)
 ├── 🔴 Live Event (Match internasional yang SEDANG LIVE)
 └── ⏳ Upcoming Event (Match mendatang terdekat)
```

### 🌐 D. Playlist Live Event 3 (Alternative Direct) (`xr3edtv-liveevent3.m3u`)
```
📂 [xr3edtv-liveevent3.m3u]
 ├── 📢 INFO (Telegram: t.me/CloudstreamXR & Lynk.id: lynk.id/xr3ed)
 ├── 🇮🇩 Indonesia (Match Indonesia: Timnas & Klub)
 ├── 🔴 Live Event (Semua cabang olahraga yang SEDANG LIVE)
 └── ⏳ Upcoming Event (Jadwal match mendatang berurutan waktu WIB)
```

### 📺 E. Playlist 24/7 Channels (`nasional.m3u`)
```
📂 [nasional.m3u]
 ├── 📢 INFO (Telegram: t.me/CloudstreamXR & Lynk.id: lynk.id/xr3ed)
 ├── 🇮🇩 NASIONAL (98 TV Nasional Indonesia)
 ├── ⚽ SPORTS (beIN Sports, SPOTV 24/7)
 └── ... (Kategori Hiburan, Film, Kartun, Berita, Religi, Mancanegara, Musik)
```

### 🛰️ F. Playlist Live TV & Sports Edge (`xr3ed-dtv.m3u`)
```
📂 [xr3ed-dtv.m3u]
 ├── 📢 INFO (Telegram: t.me/CloudstreamXR & Lynk.id: lynk.id/xr3ed)
 ├── 🔴 Live Event (Pertandingan olahraga yang SEDANG LIVE saat ini)
 ├── ⏳ Upcoming Event (Hingga 10 jadwal pertandingan terdekat mendatang)
 ├── 🇮🇩 NASIONAL (Channel TV Nasional Indonesia)
 ├── ⚽ SPORTS (beIN Sports, SPOTV, Sportstars, Soccer, Fight & Golf)
 ├── 🏟️ SPORT+ (beIN+, TNT Sports, TSN, F1 TV, MotoGP, Fox Sports, FanCode, Fubo)
 ├── 🎬 BLOCKBUSTER (HBO, Cinemax, tvN, Hits, Miramax, Movies)
 ├── 🧒 KIDS (Nickelodeon, Nick Jr, DreamWorks, Cartoon Network, Cartoonito)
 ├── 📚 KNOWLEDGE (BBC Earth, History, Discovery/Documentary)
 ├── 📰 NEWS (Berita Nasional & Internasional)
 └── 🕌 RELIGION (Saluran Religi)
```

---

## 🛠️ Panduan Pasang di Player

### 📱 OTT Navigator (Android / Google TV):
1. Buka **Settings** ➔ **Provider** ➔ **Add Provider** ➔ **M3U Playlist**.
2. Masukkan salah satu URL Playlist RAW di atas.
3. Centang opsi **Auto reload** (agar match baru otomatis terupdate).

### 📺 TiviMate (Android TV / Firestick):
1. Masuk ke **Settings** ➔ **Playlists** ➔ **Add Playlist** ➔ **M3U Playlist**.
2. Masukkan salah satu URL Playlist RAW di atas.
3. Simpan dan aktifkan update interval berkala.

---

## ⚡ Otomasi CI/CD
- **Sinkronisasi Multi-Playlist** (`.github/workflows/update_playlist.yml`): Berjalan otomatis tiap 5 menit (`*/5 * * * *`) untuk Master (`xr3dtv.m3u8`), 24/7 (`nasional.m3u`), Live Event 1 (`xr3edtv-liveevent.m3u`), Live Event 2 (`xr3edtv-liveevent2.m3u`), Live Event 3 (`xr3edtv-liveevent3.m3u`), Live TV & Sports Edge (`xr3ed-dtv.m3u`), dan BoneTV Hybrid (`xr3ed-btv.m3u`).
- **GitHub Secrets & Edge Worker Protection**: Seluruh kredensial, endpoint sumber, dan logika dekripsi diamankan menggunakan GitHub Secrets dan Cloudflare Worker terproteksi. Skrip runner di repositori publik bersifat agnostik dan bebas dari bocoran data upstream.