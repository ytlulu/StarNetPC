# StarNett (StarDevNett) — Android + Windows

Berbagi data seluler antar perangkat. **HP sumber** membuka SOCKS5 + WiFi Direct;
**HP penerima** atau **PC Windows** menyambung dan memakai kuota HP sumber.

```
android/              proyek AIDE (buka langsung di AIDE PRO, tanpa build.gradle)
windows/              aplikasi Windows (Python) + installer.iss
ci/android-gradle/    proyek Gradle khusus CI (menunjuk ke android/, tidak mengganggu AIDE)
.github/workflows/    android.yml -> APK   |   windows.yml -> Setup.exe
```

Satu repo, dua output. Push ke GitHub → tab **Actions**:

| Workflow | Hasil (artifact / Releases) |
|---|---|
| Build Android APK | `StarDevNett-Android.apk` |
| Build Windows Installer | `StarDevNett-Setup.exe` (installer, sudah termasuk adb) |

Push tag `v1.2` (dst.) untuk menaruh keduanya di halaman **Releases**.

## Fitur baru (v1.5) — fokus speed, latensi minim, support

- **Mode Hemat / Seimbang / Speed dihapus.** Semua perangkat selalu jalan di performa penuh: tanpa batas kecepatan,
  buffer maksimal, wake lock + WiFi lock latensi rendah (Android) aktif otomatis. Tidak ada lagi auto-stop baterai.
- **Windows serba otomatis.** Kolom IP manual dan pilihan WiFi Direct/USB dihapus. Aplikasi mencari HP sumber sendiri:
  HP terakhir yang berhasil → WiFi Direct (192.168.49.1) / gateway → kabel USB (adb). Tinggal tekan **SAMBUNG**.
- **Pool koneksi (TCP lebih cepat).** Windows dan HP penerima menyiapkan beberapa koneksi ke HP sumber yang sudah
  lewat TCP connect + login, jadi tiap koneksi baru hemat 1 round-trip. Pool hanya aktif saat ada lalu lintas,
  dan koneksi yang menganggur dibuang sebelum 15 detik (batas server HP).
- **UDP di Windows (SOCKS5 UDP ASSOCIATE).** Proxy lokal `127.0.0.1:<port>` sekarang menerima UDP ASSOCIATE dan
  meneruskannya ke relay UDP di HP sumber. Hanya lewat **WiFi Direct**: kabel USB (adb forward) cuma TCP, jadi
  aplikasi diberi tahu "tidak didukung". Aplikasi harus mendukung SOCKS5 UDP; UDP seluruh sistem butuh driver TUN (belum ada).
- **WiFi tidak muncul di HP lama (Android 11 -> Android 9).** HP sumber sekarang mengunci grup WiFi Direct ke
  **2.4 GHz**. Tombol "Pita WiFi" di kartu bagikan berputar: 2.4 GHz (bawaan) → 5 GHz (lebih cepat, HP penerima harus mendukung) → Otomatis.
- **Mode WPS di HP penerima.** Tombol **SAMBUNG LEWAT WPS** mencari HP sumber lewat WiFi Direct dan menyambung
  tanpa nama/password WiFi, lalu menyalakan VPN. Terima undangan yang muncul di HP sumber.
- **HP sumber wajib pakai data seluler.** WiFi boleh menyala (untuk WiFi Direct) tapi tidak boleh tersambung ke
  WiFi mana pun: bagikan ditolak bila HP masih tersambung WiFi, dan berhenti otomatis bila tersambung saat berjalan.
  Koneksi keluar (TCP, UDP, DNS, ping) selalu diikat ke jaringan seluler dan tidak pernah jatuh ke WiFi.
- **Tombol Pengaturan (HP Android).** Mengatur: pita WiFi bagikan (2.4 / 5 GHz / Otomatis); aturan HP sumber bila WiFi
  biasa tersambung (Ketat / Normal / Hanya peringatan); aturan HP penerima mode WPS (Putus otomatis / Hanya peringatan /
  Biarkan). Bawaan: Ketat dan Putus otomatis. Mode WPS kini memutus WiFi biasa sebelum menyambung dan menjaganya
  selama sesi, lalu mengaktifkan lagi WiFi yang tadi diputus saat selesai.
- **PC (Windows): tombol Pengaturan.** Jaga WiFi PC (Otomatis: sambung ke hotspot HP sumber lewat `netsh` dan putus
  WiFi lain / Hanya peringatan / Mati), nama + password hotspot HP, sambung ulang otomatis bila koneksi ke HP putus
  (relay lokal tidak ikut mati), dan sambung otomatis saat aplikasi dibuka.
- **Windows: satu hasil build, berupa installer.** `StarDevNett-Setup.exe` memasang aplikasi (Start Menu, ikon Desktop,
  muncul di Settings > Apps untuk uninstall) dan sudah menyertakan adb.
- **PC: tampilan sama dengan HP.** Latar foto, kartu membulat, tombol aksen emas, kartu Download/Upload, Koneksi,
  Total data, dan Ping seperti di app HP. PC hanya **penerima** (tidak ada mode sumber). Login SOCKS (port/user/password)
  dipindah ke Pengaturan > Lanjutan; kartu Proxy lokal tetap sama.
- **PC: SAMBUNG LEWAT WPS (eksperimental).** Memakai WiFi Direct Windows (WinRT lewat PowerShell) untuk menyambung ke HP
  sumber tanpa nama/password WiFi. Belum teruji di perangkat nyata; bila gagal, pesan galat asli Windows muncul di Log.
  Cadangannya: Jaga WiFi otomatis (nama + password hotspot di Pengaturan) dan colok kabel USB.
- **adb ikut terbungkus di dalam aplikasi.** Installer `StarDevNett-Setup.exe` memasang semuanya; tidak perlu menaruh adb
  manual. Kalau adb entah kenapa hilang, aplikasi mengunduhnya sendiri sebagai cadangan terakhir.
- Versi 1.5 (Android) / 1.6 (Windows).

## Fitur v1.4

- **Ping (ms)**: HP sumber = latensi internet lewat seluler; HP penerima & Windows = latensi ke HP sumber
  + latensi internet lewat HP sumber, plus jitter. Hijau < 80 ms, kuning < 160 ms, merah di atasnya.
- **Notifikasi hidup (Android)**: ↓/↑ per detik, ms, total data; HP sumber juga menampilkan nama perangkat yang tersambung.
- Nama diganti: **StarNett** (nama WiFi Direct bawaan `DIRECT-SS-StarNett`; nama package internal tetap
  `com.yt.sockshare` supaya APK baru bisa menimpa yang lama).
- Windows otomatis memakai password lama jika HP sumber masih versi lama.

## Fitur v1.3: UDP

Sebelumnya semua UDP (kecuali DNS) dibuang, jadi **voice Discord** ("RTC Connecting" terus), game online,
panggilan WhatsApp/Meet, dan QUIC tidak bisa lewat. Sekarang HP sumber mendukung **SOCKS5 UDP ASSOCIATE**
dan mode CONNECT di HP penerima meneruskan UDP lewat situ. **HP sumber dan HP penerima harus sama-sama
v1.3** (HP sumber lama menolak UDP). Windows: proxy sistem hanya untuk TCP; UDP di PC belum didukung.

## Fitur v1.2

- Kecepatan **download / upload per detik** + **total download / upload** sesi (Android & Windows)
- Windows: grafik kecepatan 30 detik terakhir, jumlah koneksi aktif
- Windows: **installer** — adb sudah ikut terpasang di `platform-tools\`, tidak perlu file lain
- DNS cache 30 detik + alamat IPv4 dicoba dulu di HP sumber
- Handshake SOCKS5 di-pipeline (lebih cepat tiap buka koneksi lewat WiFi Direct), buffer lebih besar,
  pengiriman paket TUN diblok per 16×MSS (Android mode CONNECT)

## Pakai di Windows

1. Install `StarDevNett-Setup.exe` (tanpa admin; dipasang per-user).
2. HP: **MULAI BAGIKAN**.
3. PC: sambung WiFi ke `DIRECT-SS-<nama>` **atau** colok USB (USB debugging aktif) → buka StarDevNett →
   **SAMBUNG** (HP sumber dicari otomatis).

Port 1080 · user `yt` · password `starnett` (password lama `sockshare` tetap diterima HP sumber) adalah bawaan app HP; bisa diubah di jendela.
Proxy sistem Windows diatur otomatis dan dikembalikan saat putus/tutup.
Aplikasi yang tidak ikut proxy sistem: set manual SOCKS5 `127.0.0.1:10808` (tanpa login).

## Tanda tangan APK (supaya APK baru bisa menimpa yang lama)

Tanpa pengaturan ini, tiap build memakai kunci baru → APK baru harus meng-uninstall yang lama dulu.
Sekali saja, buat keystore (Termux / PC):

```
keytool -genkeypair -keystore starnett.keystore -alias starnett -keyalg RSA -keysize 2048 -validity 10000
base64 -w0 starnett.keystore      # hasilnya ditempel ke secret pertama
```

Di GitHub: **Settings → Secrets and variables → Actions → New repository secret**:

- `ANDROID_KEYSTORE_BASE64` — isi base64 di atas
- `ANDROID_KEYSTORE_PASSWORD` — password keystore
- `ANDROID_KEY_ALIAS` — `starnett`

Simpan file `starnett.keystore` baik-baik (jangan di-commit).

## Catatan

- `android/bin/` dan `android/gen/` tidak ikut repo; AIDE membuatnya sendiri saat build.
- Upload dari browser HP kadang melewatkan folder berawalan titik: kalau `.github/` tidak ikut,
  buat manual lewat *Add file → Create new file* dengan nama `.github/workflows/android.yml` dan
  `.github/workflows/windows.yml`, lalu tempel isinya.
- SmartScreen Windows bisa memperingatkan untuk installer baru: *More info → Run anyway*.
