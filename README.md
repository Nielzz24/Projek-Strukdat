# SmartSpend AI

Aplikasi web Streamlit untuk mencatat dan menganalisis pengeluaran pribadi sesuai
proposal proyek.

## Fitur

- Input transaksi manual dengan konversi mata uang ke IDR melalui ExchangeRate-API.
- Undo transaksi terakhir menggunakan stack LIFO.
- Import transaksi CSV/XLSX, serta pencarian, filter tanggal/kategori, dan sorting.
- Dashboard total pengeluaran, kategori terboros, donut chart, tren harian, dan top 3.
- AI Coach lokal untuk ringkasan, pola pengeluaran, saran hemat, dan tanya-jawab
  transaksi tanpa API key; Google Gemini API (`gemini-3.5-flash-lite`) tersedia opsional.
- Sinkronisasi catatan keuangan ke Google Sheets dan grafik kategori serta arus
  kas bulanan, jika dikonfigurasi.
- Ekspor riwayat, rekap kategori, dan hasil analisis ke Excel dan PDF.

Akun dan riwayat pemasukan/pengeluaran disimpan otomatis di SQLite lokal
`smartspend.db`, dipisahkan berdasarkan akun. Tidak perlu memasang MySQL,
mengatur kata sandi database, atau menguji koneksi. Kata sandi akun disimpan
dalam bentuk hash PBKDF2-SHA256 bersalt, bukan teks biasa. Data keuangan pada
file lokal belum dienkripsi; jaga file database dan gunakan komputer tepercaya.

## Menjalankan aplikasi

Gunakan Python 3.10 atau lebih baru:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
streamlit run SmartSpend.py
```

Setelah aplikasi terbuka, pilih **Daftar akun** untuk membuat akun SmartSpend.
Pada penggunaan berikutnya, masuk dengan username dan kata sandi akun tersebut.
Ini tidak memerlukan akun MySQL.

## Menggunakan Gemini

Untuk penggunaan lokal, aplikasi membaca key dari `tests/.env` terlebih dahulu,
lalu environment variable `GEMINI_API_KEY`. Contoh isi `tests/.env`:

```env
GEMINI_API_KEY=KEY_ANDA
```

Untuk deployment, simpan key sebagai Streamlit secret:

```toml
GEMINI_API_KEY = "KEY_ANDA"
```

Buat key melalui [Google AI Studio](https://aistudio.google.com/app/apikey).
Jangan menaruh key di source code atau commit file secrets; file `.env` dan
`.streamlit/secrets.toml` diabaikan Git. Tanpa key, AI Coach tetap menyediakan
mode lokal berbasis aturan.

## Struktur halaman

`SmartSpend.py` menjadi entry point, menangani database, logic bersama, dan
navigasi. Tampilan beserta helper fitur tiap halaman berada di file terpisah:

1. `halaman_1_autentikasi.py` — masuk dan daftar akun.
2. `halaman_2_ringkasan.py` — rekap kategori, metrik, dan grafik ringkasan.
3. `halaman_3_pengeluaran.py` — catat, impor/validasi file, filter, sorting,
   dan undo pengeluaran.
4. `halaman_4_pemasukan.py` — catat dan lihat riwayat pemasukan.
5. `halaman_5_ai_laporan.py` — analisis lokal/Gemini, tanya-jawab, dan helper
   ekspor laporan Excel/PDF.

Jalankan aplikasi seperti biasa dengan `streamlit run SmartSpend.py`.

## Sinkronisasi Google Sheets (opsional)

Sinkronisasi mencakup catatan pemasukan dan pengeluaran dari semua akun, termasuk
username, tanggal, nominal, mata uang, kategori, dan deskripsi. Kata sandi dan
data autentikasi tidak dikirim. Data keuangan akan disimpan di Google sesuai
pengaturan akses spreadsheet; bagikan spreadsheet hanya kepada pihak tepercaya.
Gunakan spreadsheet khusus: setiap sinkronisasi mengganti isi tab **Transaksi**
dan **Dashboard** agar sesuai dengan database aplikasi.

1. Buat spreadsheet Google dan aktifkan Google Sheets API pada Google Cloud
   project.
2. Buat service account dan unduh file kredensial JSON. Bagikan spreadsheet
   kepada alamat email service account dengan izin **Editor**.
3. Sebelum menjalankan Streamlit, atur ID spreadsheet dan lokasi file kredensial
   pada PowerShell:

   ```powershell
   $env:SMARTSPEND_GOOGLE_SHEETS_ID = "ID_SPREADSHEET"
   $env:SMARTSPEND_GOOGLE_SERVICE_ACCOUNT_FILE = "C:\secure\service-account.json"
   python -m pip install -r requirements.txt
   python -m streamlit run SmartSpend.py
   ```

   ID spreadsheet adalah bagian URL di antara `/d/` dan `/edit`.
4. Masuk ke aplikasi. Tab **Transaksi** dan **Dashboard** akan dibuat otomatis.
   Data lama disinkronkan saat masuk; catatan baru atau yang dibatalkan akan
   memperbarui spreadsheet dan grafik kategori serta pemasukan/pengeluaran
   bulanan.

Simpan file kredensial di luar folder proyek dan jangan commit atau bagikan file
tersebut. Jika sinkronisasi gagal, catatan tetap tersimpan di database lokal dan
pesan kesalahan ditampilkan di sidebar. Sinkronisasi berikutnya akan mencoba
mengirim ulang seluruh snapshot data.

## Panduan navigasi

Gunakan menu di sisi kiri:

1. **Ringkasan** menampilkan jumlah pemasukan, pengeluaran, sisa dari catatan,
   serta grafik. Angka ini bukan saldo rekening bank.
2. **Pengeluaran** untuk mencatat belanja, membatalkan catatan terakhir,
   mengimpor CSV/XLSX, dan mencari atau menyaring riwayat.
3. **Pemasukan** untuk mencatat gaji, beasiswa, freelance, atau sumber lain.
4. **AI & Laporan** untuk meminta analisis/saran dan mengunduh laporan Excel
   atau PDF.

Untuk mulai, catat pemasukan dan pengeluaran terlebih dahulu; Ringkasan dan AI
akan menggunakan catatan tersebut. Fitur impor dan pencarian lanjutan tersedia
di bagian yang bisa dibuka pada halaman **Pengeluaran**.

## MySQL opsional

Untuk memakai MySQL sebagai backend, siapkan skema menggunakan
`mysql_schema.sql`, konfigurasikan variabel `SMARTSPEND_MYSQL_*`, lalu pilih
engine MySQL sebelum menjalankan aplikasi:

```powershell
$env:SMARTSPEND_DB_ENGINE = "mysql"
$env:SMARTSPEND_MYSQL_HOST = "localhost"
$env:SMARTSPEND_MYSQL_PORT = "3306"
$env:SMARTSPEND_MYSQL_DATABASE = "smartspend"
$env:SMARTSPEND_MYSQL_USER = "smartspend_app"
$env:SMARTSPEND_MYSQL_PASSWORD = "KATA_SANDI_KUAT"
```

MySQL adalah opsi lanjutan, bukan syarat untuk membuka aplikasi. Jika memilih
engine MySQL, seluruh kredensial harus benar dan tersedia melalui environment.
Untuk kembali ke mode lokal tanpa MySQL, hapus variabel tersebut atau jalankan:

```powershell
$env:SMARTSPEND_DB_ENGINE = "sqlite"
streamlit run SmartSpend.py
```

Migrasi SQLite ke MySQL hanya dijalankan saat engine MySQL dipilih. File sumber
tidak dihapus atau diubah; simpan cadangan sampai data tujuan diperiksa.

Mode lokal AI Coach langsung bisa dipakai tanpa API key dan menggunakan data
keuangan akun aktif. Mode lokal menggunakan analisis berbasis aturan, bukan
model bahasa generatif. Kurs ExchangeRate-API memerlukan internet.
Untuk memakai jawaban generatif Gemini, atur `GEMINI_API_KEY` sebelum menjalankan
Streamlit. Saat memilih Gemini, ringkasan nominal dan kategori pemasukan serta
pengeluaran dikirim ke Google; deskripsi transaksi tidak disertakan.

```powershell
$env:GEMINI_API_KEY = "API_KEY_ANDA"
streamlit run SmartSpend.py
```

Jangan masukkan API key ke source code atau commit ke Git.

## Format import CSV/XLSX

Kolom tanggal dan nominal wajib. Kolom lain bersifat opsional:

| Kolom yang dikenali | Contoh |
| --- | --- |
| `tanggal` / `date` | `2026-11-24` |
| `nominal` / `amount` | `150000` |
| `mata uang` / `currency` | `IDR`, `USD` |
| `kategori` / `category` | `Makanan` |
| `deskripsi` / `description` | `Makan siang` |

Transaksi impor dalam mata uang selain IDR juga dikonversi menggunakan kurs
terbaru sebelum ditambahkan. Jika ada baris tidak valid atau kurs gagal diambil,
seluruh proses impor dibatalkan agar data tidak masuk sebagian.

## Akun dan data lokal

1. Jalankan aplikasi, lalu pilih **Daftar akun** untuk membuat username dan kata
   sandi (minimal 8 karakter).
2. Masuk dengan akun tersebut. Pemasukan dan pengeluaran akan tersimpan di
   `smartspend.db` dan dimuat kembali saat masuk berikutnya.
3. Halaman **Pemasukan** mencatat gaji, beasiswa, freelance, dan sumber lainnya.
   Dashboard merangkum pemasukan, pengeluaran, saldo catatan, serta arus kas.
4. Jaga cadangan file `smartspend.db`; menghapus file tersebut menghapus semua
   akun dan catatan. File database diabaikan Git melalui `.gitignore`.

Lokasi database lokal dapat diubah dengan environment variable
`SMARTSPEND_DB_PATH`. Lokasi sumber migrasi ke MySQL dapat diubah dengan
`SMARTSPEND_LEGACY_SQLITE_PATH`.
