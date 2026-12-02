# JUL.CO — versi web (uji coba)

Versi publik JUL.CO untuk uji pengguna. Tutor AI memakai **API DeepSeek** (tanpa model lokal/Ollama),
validator hitungan (SymPy, Pint, ChemPy, RDKit) berjalan di server.

## Pengaturan (Render → Environment)
| Variabel | Isi |
|---|---|
| `DEEPSEEK_API_KEY` | API key DeepSeek (rahasia, diisi di dashboard, **jangan** ditulis di kode) |
| `PUBLIC_MODE` | `true` — mematikan fitur laptop, menolak hapus data, membatasi kuota AI |
| `AI_LIMIT_PER_VISITOR` | batas pertanyaan AI per pengunjung per hari (default 30) |
| `AI_LIMIT_TOTAL` | batas total pertanyaan AI per hari (default 600 ≈ Rp12 ribu biaya API) |

Pemakaian hari ini: `/api/public-usage`.

## Catatan
- PDF buku tidak disimpan di server; tombol baca buku membuka PDF resmi SIBI.
- Data di hosting gratis bisa ter-reset saat server restart. Semua penguji memakai satu profil bersama.
- Embedding vektor dihapus dari database versi web; pencarian kutipan buku memakai kata kunci.
