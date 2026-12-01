# vswap-worker

Pekerja GPU serverless (RunPod) untuk fitur **Remix**: mengganti orang di video sampel dengan foto pelanggan,
memakai [OpenJutsu](https://github.com/D3voz/openjutsu) (MiniMax H3) di ComfyUI.

- `Dockerfile` — ComfyUI + plugin OpenJutsu (versi dikunci).
- `start.sh` — saat GPU menyala: unduh model dari Hugging Face, nyalakan ComfyUI, jalankan handler.
- `handler.py` — menerima pekerjaan (link video, foto, link unggah hasil), menjalankan resep, mengunggah hasil.
- `boot.sh` — versi tanpa image (dipakai sebelum paket ini ada).

Paket dibuat otomatis oleh GitHub Actions ke `ghcr.io/junjovanlee/vswap-worker:latest`.
Tidak berisi kunci atau data pelanggan.
