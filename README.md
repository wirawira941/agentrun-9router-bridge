# Bridge AgentRun -> 9Router

Menghubungkan **AgentRun** sebagai provider di **9Router**.

Kenapa perlu bridge: 9Router hanya menerima upstream OpenAI-compatible
(`GET /v1/models` + `POST /v1/chat/completions`), sedangkan AgentRun
API-nya berbasis run (`POST /v2/agents/{agent_id}/runs` lalu polling
`GET /v2/runs/{run_id}`). Bridge ini menerjemahkan dua arah:

```
Pi / agentty -> 9Router (localhost:20128) -> bridge (localhost:20200) -> api.agentrun.ai
```

- `GET /v1/models` -> daftar agent AgentRun milik API key kamu, tiap agent = 1 "model"
- `POST /v1/chat/completions` -> messages digabung jadi `input.content`,
  run dimulai (cap biaya per run, default $1.00), di-poll sampai selesai,
  `result.final_answer` dikembalikan sebagai jawaban chat
- Mode `stream: true` didukung (SSE, jawaban dikirim 1 chunk setelah run
  selesai, lalu `[DONE]` — AgentRun sendiri async, jadi bukan token streaming)
- Error dari AgentRun diteruskan sebagai error JSON gaya OpenAI

Murni Python stdlib, tanpa dependensi. Jalan di Termux / Linux.

## Sudah dites (2026-12-03, dari VM Muse lawan AgentRun asli)

- `GET /v1/models` -> `w6ddef43eb4-muse-api-test` muncul sebagai model
- Chat non-stream: "berapa 17 + 25?" -> "17 + 25 = **42**", usage token terisi
- Chat stream: chunk role -> chunk isi -> finish `stop` + usage -> `[DONE]`,
  koneksi menutup bersih
- Error upstream (503 retryable dari AgentRun) diteruskan rapi sebagai 502

## 1. Siapkan di Termux

```bash
pkg install python
# salin folder ini ke HP, lalu:
cd agentrun-9router-bridge
cat > .env << 'EOF'
AGENTRUN_API_KEY=isi-key-agentrun-kamu
AGENTRUN_AGENT_ID=w6ddef43eb4-asisten-codex
EOF
bash start-termux.sh
```

Bridge dengar di `http://127.0.0.1:20200/v1`. Biarkan Termux session ini
jalan (pakai `termux-wake-lock` bila perlu), buka session lain untuk 9Router.

Cek cepat:

```bash
curl http://127.0.0.1:20200/v1/models
curl -X POST http://127.0.0.1:20200/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{"model":"w6ddef43eb4-asisten-codex","messages":[{"role":"user","content":"Halo, jawab singkat."}]}'
```

## 2. Daftarkan di dashboard 9Router

1. Buka dashboard 9Router (`http://localhost:20128` atau `9r.oncloudy.my.id`)
2. **Providers -> Add OpenAI Compatible**
3. Isi: Name `AgentRun`, Prefix `agentrun`, Base URL `http://127.0.0.1:20200/v1`,
   API Type = Chat Completions -> **Create**
4. Klik kartu AgentRun -> **Add API Key**: API key isi bebas (bridge default
   tidak memeriksa key masuk; lihat `BRIDGE_API_KEY` di bawah bila mau dikunci),
   Default Model `w6ddef43eb4-asisten-codex`
5. Save. Dari client mana pun yang menunjuk ke 9Router, modelnya jadi
   `agentrun/w6ddef43eb4-asisten-codex`

## 3. Pengaturan (environment variable)

| Variable | Default | Fungsi |
|---|---|---|
| `AGENTRUN_API_KEY` | (wajib) | API key AgentRun kamu |
| `AGENTRUN_AGENT_ID` | - | Agent default bila model yang diminta tidak cocok |
| `AGENTRUN_MAX_COST_USD` | `1.00` | Plafon biaya per run. Di bawah $1 ditolak AgentRun untuk effort low. Ini plafon, bukan biaya aktual (run tes kecil ~$0.03-0.10) |
| `AGENTRUN_EFFORT` | `low` | `low` / `medium` / `high` |
| `AGENTRUN_TIMEOUT_S` | `600` | Batas tunggu 1 run |
| `BRIDGE_HOST` / `BRIDGE_PORT` | `127.0.0.1` / `20200` | Alamat dengar bridge |
| `BRIDGE_API_KEY` | - | Bila diisi, request masuk wajib `Authorization: Bearer <nilai ini>`. Pakai nilai yang sama di koneksi 9Router |

## Catatan penting

- **Agent default sekarang `w6ddef43eb4-asisten-codex`** (harness Codex,
  TANPA tools). Alasannya biaya: harness Codex mengarah ke model OpenAI, jadi
  tokennya dibayar dari kredit sponsor OpenAI, bukan dari saldo cash; dan
  tanpa tools tidak ada tagihan tool sama sekali. Konsekuensinya agent ini
  tidak bisa browsing — untuk riset web, ganti `AGENTRUN_AGENT_ID` ke
  `w6ddef43eb4-riset-rilis-codex` (punya web_search/web_fetch; token tetap
  sponsor, tool web-nya kena cash kecil sekitar $0.006–0.019 per run).
  Agent berharness pi modelnya keluarga Claude, yang tidak punya sponsor
  di akun ini.

- **Model = agent.** Ganti perilaku "model" dengan mengganti instruksi
  agent-nya di AgentRun, atau buat agent baru lewat API/console lalu pakai
  ID-nya sebagai nama model.
- **Agent console != agent API key.** Agent "Chatgpt" yang terlihat di
  console web tidak terlihat oleh API key (404). Agent yang dibuat lewat
  API (seperti `w6ddef43eb4-muse-api-test`) yang bisa dipakai bridge.
- **Riwayat chat tidak disimpan bridge.** Tiap request, seluruh messages
  di request itu dikirim ulang sebagai satu prompt. Klien (Pi/agentty)
  memang mengirim ulang riwayatnya, jadi percakapan tetap nyambung.
- **Biaya:** tiap chat = 1 run AgentRun berbayar dari saldo/sponsor kamu.
  Untuk ngobrol ringan ini boros dibanding provider model biasa; bridge
  ini paling cocok untuk tugas agentic (riset, browsing, kerja multi-langkah),
  bukan chat token-by-token.
- Bridge mengikat `127.0.0.1` secara default — jangan ganti ke `0.0.0.0`
  tanpa mengisi `BRIDGE_API_KEY`.
