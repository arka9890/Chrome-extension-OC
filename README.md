# OpenCode untuk Chrome (ala Gemini)

Ekstensi Chrome Manifest V3: klik ikonnya, panel samping (side panel) terbuka seperti
sidebar Gemini di website Google — tapi diisi model dari core OpenCode kamu sendiri
lewat server lokal.

## Cara pakai

1. **Pasang ekstensinya**: buka `chrome://extensions` → nyalakan **Developer mode**
   → **Load unpacked** → pilih folder `opencode-chrome-extension/` ini.

2. **Sekali saja — pasang helper lokalnya** (supaya tombol Mulai/Berhenti bisa
   menyalakan server tanpa terminal):

   ```bash
   python3 native-host/install.py
   ```

   Di Windows jalankan dari folder yang sama dengan yang di-Load unpacked:
   `python native-host/install.py`, lalu restart Chrome sekali (installer
   mendaftarkan host native messaging via registry HKCU).

   Catat Extension ID yang dicetak installer; harus sama dengan ID di kartu
   ekstensi pada `chrome://extensions`. Kalau foldernya dipindah, jalankan
   ulang dengan ID yang benar: `python3 native-host/install.py <id>`.

3. **Klik ikon OpenCode** di toolbar Chrome → panel samping terbuka. Kalau server
   belum jalan, klik **▶ Mulai server** di bawah judul — selesai, chat seperti biasa.
   **■ Berhenti** mematikannya lagi. (Tanpa helper, server tetap bisa dijalankan
   manual lewat terminal: `opencode serve --port 4096`.)

## Fitur

- Panel samping ala Gemini: klik ikon langsung membuka/minutup panel.
- Model dari OpenCode kamu sendiri (bukan Google). Pilih model lewat roda gigi ⚙
  (daftar diambil dari `GET /config/providers`), atau ketik manual `provider/model`.
- Setiap pesan otomatis melampirkan isi halaman/tab aktif terbaru (+ teks yang
  kamu seleksi) sebagai konteks pertanyaan, beserta screenshot viewport tab
  aktif — tombol **＋** untuk melampirkan manual/memaksa konteks terbaru.
  Model harus mendukung input gambar agar bisa "melihat" tampilannya. Konteks
  hanya dikirim ke server OpenCode lokalmu di `127.0.0.1`.
- **Kendali tab dengan konfirmasi**: dengan konteks terlampir, model boleh
  mengusulkan satu aksi (`click`/`fill`/`scroll`/`navigate` pada selector dari
  daftar elemen interaktif) lewat blok `````tab-action`````; panel menampilkan
  kartu izin dan hanya menjalankannya di tab aktif bila kamu klik **Jalankan**.
  Setelah aksi berjalan, panel mengirim konteks terbaru ke model untuk
  kelanjutannya — aksi berikutnya tetap perlu izinmu lagi.
- **＋ Baru** mulai sesi chat baru; sesi tersimpan & berlanjut saat panel dibuka lagi.
- URL server bisa diganti di ⚙ (default `http://127.0.0.1:4096`), mendukung API v1
  (`/session`) maupun v2 (`/api/session`, didahulukan).
- Server v2 selalu memakai Basic auth: username `opencode`. Passwordnya tidak
  perlu diketik: bila server dinyalakan dari tombol **▶ Mulai server**, helper
  lokal membuatkan password acak, menyimpannya di
  `~/.config/opencode-chrome-extension.env` (0600), dan memberikannya ke panel
  otomatis. Field password di ⚙ hanya perlu diisi bila server sudah jalan dari
  terminal dengan `OPENCODE_SERVER_PASSWORD`-nya sendiri. (OpenCode versi
  terminal/Arka tidak terasa pakai password karena mereka tidak lewat
  HTTP server ini.)
- Alur v2 yang dipakai: `POST /api/session` → `POST .../prompt` (async) →
  `POST /api/experimental/session/:id/wait` → `GET .../message`. Model dipilih
  lewat `POST .../model`. Server lama (v1, `/session/:id/message`) tetap dicoba
  sebagai cadangan. Daftar model dibaca dari `GET /api/model` bila tersedia,
  selain itu ketik manual `provider/model`.

## Catatan

- Server harus jalan di mesin yang sama dengan Chrome (localhost:4096).
- Ekstensi ini tidak mengirim data ke pihak ketiga selain server OpenCode lokal kamu.
