// Jalur Pribadi (Master Kurikulum AI) + feed kartu ala TikTok.
// Bergantung pada global dari app.js: api, $, $$, escapeHtml, showToast, state, renderDailyTarget.
// Server: app/jalur.py. Kalau endpoint belum ada (API belum di-restart), modul ini diam tanpa mengganggu.
(() => {
  const JALUR_ID = "kurikulum-ai";
  const S = { data: null, feed: null };
  const esc = value => escapeHtml(value);
  const STATUS_NEXT = { belum: "belajar", belajar: "lulus", lulus: "belum" };
  const STATUS_LABEL = { belum: "Belum mulai", belajar: "Sedang dipelajari", lulus: "Lulus" };
  const TYPE_LABEL = { konsep: "Konsep", kuis: "Kuis", tebak_output: "Tebak output", cari_bug: "Cari bug", recall: "Recall", challenge: "Challenge" };

  const statusOf = id => (S.data?.progress || {})[id] || "belum";

  async function load() {
    try {
      S.data = await api(`/api/jalur/${JALUR_ID}`);
    } catch (_) {
      S.data = null;
    }
    renderToday();
    renderView();
  }

  // ---------- bahan bersama ----------
  // Nama pendek fase untuk peta (judul lengkap tetap di daftar fase).
  const SHORT = { f0: "Literasi AI", f1: "Python & web", f2: "Matematika", f3: "ML klasik", f4: "Deep learning",
                  f5: "LLM", f6: "AI engineering", f7: "MLOps", f8: "Spesialisasi", f9: "Capstone" };
  // Fase paralel jalan di jalur bawah peta.
  const LANE_B = new Set(["f2", "f7"]);
  const ICON_EXT = `<svg viewBox="0 0 16 16" width="12" height="12" aria-hidden="true"><path d="M6 3h7v7M13 3 4 12" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/></svg>`;
  const PIXEL_J = `<svg class="jl-j" viewBox="4 0 26 26" aria-hidden="true" shape-rendering="crispEdges">
      <g fill="#b6d888"><path d="M10 20h2v5H7v-2h3z"/><path d="M17 20h2v3h3v2h-5z"/></g>
      <path fill="#c8ef6d" d="M12 1h14v4h-3v11h-1v2h-2v2h-3v1h-7v-1H7v-2H5v-6h4v4h2v1h4v-1h1V5h-4z"/>
      <path fill="#efffb8" d="M12 1h14v1H12zM5 12h4v1H5z"/><path fill="#86ad51" d="M10 20h7v1h-7zm11-9h2v5h-2z"/>
      <path fill="#23311f" d="M13 4h12v7H13z"/><path fill="#fffdf3" d="M14 5h4v5h-4zm6 0h4v5h-4z"/><path fill="#20271f" d="M16 6h2v3h-2zm6 0h2v3h-2z"/>
      <path fill="#99bd63" d="M21 12h7v3h-7zM18 15h5v1h5v3h-6v-1h-4z"/></svg>`;

  function faseStats(fase) {
    const ids = fase.modul.map(m => String(m.id));
    const lulus = ids.filter(id => statusOf(id) === "lulus").length;
    const belajar = ids.filter(id => statusOf(id) === "belajar").length;
    return { ids, lulus, belajar, total: ids.length, pct: ids.length ? lulus / ids.length : 0,
             done: ids.length > 0 && lulus === ids.length };
  }

  // Full map prioritizes legible phase labels. Mini map represents durations.
  function journeyMap(phases, total, currentId, mini = false) {
    const columns = { f0: 1, f1: 2, f2: 2, f3: 3, f4: 4, f5: 5, f6: 6, f7: 6, f8: 7, f9: 8 };
    const segs = phases.map(fase => {
      const st = faseStats(fase);
      const current = fase.id === currentId;
      const cls = ["jl-seg", st.done ? "is-done" : "", current ? "is-now" : "", fase.id === "f9" ? "is-final" : "", LANE_B.has(fase.id) ? "lane-b" : "lane-a"].join(" ");
      const col = mini ? `${fase.minggu.mulai} / ${fase.minggu.selesai + 1}` : String(columns[fase.id]);
      const fill = `<span class="jl-seg-fill" style="width:${Math.round(st.pct * 100)}%"></span>`;
      if (mini) return `<span class="${cls}" style="grid-column:${col}">${fill}</span>`;
      const label = `Fase ${fase.nomor}: ${fase.judul}. ${st.total ? `${st.lulus} dari ${st.total} modul lulus.` : ""}`;

      return `<button type="button" class="${cls}" style="grid-column:${col}" data-jl="phase" data-phase="${esc(fase.id)}" aria-label="${esc(label)}" title="${esc(label)}" ${current ? 'aria-current="step"' : ""}>
          ${fill}<span class="jl-seg-text"><b>${String(fase.nomor).padStart(2, "0")}</b><span>${esc(SHORT[fase.id] || fase.judul)}</span></span></button>`;
    }).join("");
    const tracks = mini ? "" : `<svg class="jl-tracks" viewBox="0 0 800 146" preserveAspectRatio="none" aria-hidden="true">
      <path d="M50 23H750" class="jl-track-main"/>
      <path d="M150 60v16q0 17 17 17h32q14 0 14-14V39q0-16 16-16h20 M550 60v16q0 17 17 17h32q14 0 14-14V39q0-16 16-16h20" class="jl-track-branch"/>
    </svg>`;
    return `<div class="jl-map${mini ? " is-mini" : ""}" style="--weeks:${total}">${tracks}${segs}</div>`;
  }

  // ---------- kartu di Hari ini ----------
  function renderToday() {
    const host = $("#jalurToday");
    if (!host) return;
    host.hidden = !S.data;
    if (!S.data) return;
    const s = S.data.summary;
    const k = S.data.kurikulum;
    const next = s.modul_berikutnya;
    const ready = s.kartu_jatuh_tempo + s.kartu_baru;
    host.innerHTML = `
      <article class="jl-today">
        <div class="jl-today-text">
          <h3>Jalur AI</h3>
          <p>${next ? `Berikutnya modul ${esc(next.id)}, <strong>${esc(next.judul)}</strong>` : "Semua modul sudah lulus."}</p>
        </div>
        <button type="button" class="jl-today-map" data-view="jalur" aria-label="Buka peta Jalur AI. ${s.modul_lulus} dari ${s.modul_total} modul lulus.">
          ${journeyProgress(k.fase, s)}
        </button>
        <div class="jl-today-act">
          <button type="button" class="jl-btn" data-jl="feed" ${ready ? "" : "disabled"}>${ready ? `Mulai feed (${Math.min(ready, s.feed?.sesi_maks_kartu || 20)} kartu)` : "Feed kosong"}</button>
          ${s.streak ? `<span class="jl-today-streak">${s.streak} hari beruntun</span>` : ""}
        </div>
      </article>`;
  }

  // ---------- halaman Jalur AI ----------
  function journeyProgress(phases, summary) {
    const segments = phases.filter(fase => fase.modul.length).map(fase => {
      const { lulus, total, pct } = faseStats(fase);
      const title = `${SHORT[fase.id] || fase.judul}: ${lulus} dari ${total} modul lulus`;
      return `<span class="jl-progress-part" title="${esc(title)}"><i style="width:${pct * 100}%"></i></span>`;
    }).join("");
    return `<span class="jl-progress" role="progressbar" aria-label="Progres Jalur AI" aria-valuemin="0" aria-valuenow="${summary.modul_lulus}" aria-valuemax="${summary.modul_total}" aria-valuetext="${summary.modul_lulus} dari ${summary.modul_total} modul lulus">
      <span class="jl-progress-copy"><b>${summary.modul_lulus}</b><span>/ ${summary.modul_total} modul lulus</span></span>
      <span class="jl-progress-breakdown" aria-hidden="true">${segments}</span>
    </span>`;
  }

  function renderView() {
    const host = $("#jalurView");
    if (!host) return;
    if (!S.data) {
      host.innerHTML = `<div class="empty-state">Jalur AI belum tersedia. Restart API JUL.CO dulu (klik <b>JUL.CO - Restart API.cmd</b>), lalu buka lagi halaman ini.</div>`;
      return;
    }
    const k = S.data.kurikulum;
    const s = S.data.summary;
    const next = s.modul_berikutnya;
    const phases = k.fase;
    const currentPhase = phases.find(fase => fase.id === next?.fase_id);
    const total = k.estimasi?.total_minggu || 125;
    const openPhases = new Set(Array.from(host.querySelectorAll(".jl-fase[open]"), item => item.id));
    const rendered = !!host.querySelector(".jl-fase");
    const nextStatus = next ? statusOf(next.id) : "lulus";
    const ready = s.kartu_jatuh_tempo + s.kartu_baru;
    const batch = Math.min(ready, s.feed?.sesi_maks_kartu || 20);
    const primary = !next ? "" : nextStatus === "belajar"
      ? `<button type="button" class="jl-btn" data-jl="set" data-modul="${esc(next.id)}" data-status="lulus">Tandai lulus</button>`
      : `<button type="button" class="jl-btn" data-jl="set" data-modul="${esc(next.id)}" data-status="belajar">Mulai belajar</button>`;
    host.innerHTML = `
      <h1 class="visually-hidden">Jalur AI</h1>
      <section class="jl-next" aria-labelledby="jlNextTitle">
        ${next ? `
            <h2 id="jlNextTitle">${esc(next.judul)}</h2>
            <p class="jl-where">Modul ${esc(next.id)}${currentPhase ? ` · ${esc(SHORT[currentPhase.id] || currentPhase.judul)}` : ""}</p>
            <div class="jl-actions">
              ${primary}
              ${next.sumber?.url ? `<a class="jl-ghost" href="${esc(next.sumber.url)}" target="_blank" rel="noopener" title="${esc(next.sumber.judul)}">Buka sumber ${ICON_EXT}</a>` : ""}
            </div>
            `
        : `<h2 id="jlNextTitle">Semua modul lulus</h2>`}
      </section>

      <div class="jl-overview">
        <section class="jl-journey" aria-labelledby="jlJourneyTitle">
          <div class="jl-journey-head">
            <h2 id="jlJourneyTitle">Peta jalur</h2>
            ${journeyProgress(phases, s)}
          </div>
          <div class="jl-map-scroll" tabindex="0" role="region" aria-label="Peta fase kurikulum">${journeyMap(phases, total, next?.fase_id)}</div>
          <div class="jl-map-caption"><span>Pilih fase untuk melihat modulnya.</span><span class="jl-map-key"><i></i>Jalur paralel</span></div>
        </section>
        <section class="jl-feedbox" aria-labelledby="jlFeedTitle">
          <h2 id="jlFeedTitle">Feed hari ini</h2>
          <div class="jl-feed-count"><b>${batch}</b><span>kartu siap</span></div>
          <button type="button" class="jl-btn is-wide" data-jl="feed" ${ready ? "" : "disabled"}>${ready ? "Mulai feed" : "Belum ada kartu"}</button>
        </section>
      </div>

      <div class="jl-list-heading"><h2>Buku lapangan</h2><span>${phases.length} fase</span></div>
      <div class="jl-fases">${phases.map(fase => faseCard(fase, rendered ? openPhases.has(`jl-${fase.id}`) : fase.id === next?.fase_id, fase.id === next?.fase_id)).join("")}</div>`;
    // geser peta supaya posisi sekarang kelihatan (penting di layar sempit)
    const scroller = host.querySelector(".jl-map-scroll");
    const here = host.querySelector(".jl-seg.is-now");
    if (scroller && here && scroller.scrollWidth > scroller.clientWidth) {
      scroller.scrollLeft = Math.max(0, here.offsetLeft - 24);
    }
  }

  function faseCard(fase, open, current) {
    const st = faseStats(fase);
    const wajib = (fase.proyek || []).filter(p => p.wajib);
    return `
      <details id="jl-${esc(fase.id)}" class="jl-fase${st.done ? " is-done" : ""}${current ? " is-now" : ""}" ${open ? "open" : ""}>
        <summary>
          <span class="jl-fase-no">${fase.nomor}</span>
          <span class="jl-fase-title"><b>${esc(fase.judul)}</b></span>
          <span class="jl-bar jl-phase-meter" aria-hidden="true"><span style="width:${st.pct * 100}%"></span></span>
          <span class="jl-fase-count">${st.total ? `${st.lulus}/${st.total}` : ""}</span>
          <svg class="jl-chev" viewBox="0 0 16 16" width="14" height="14" aria-hidden="true"><path d="m4 6 4 4 4-4" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/></svg>
        </summary>
        <div class="jl-fase-body">
          <p class="jl-tujuan">${esc(fase.tujuan || "")}</p>
          ${fase.modul.length ? `<ul class="jl-mods">${fase.modul.map(modulRow).join("")}</ul>` : ""}
          ${wajib.length ? `<div class="jl-proj"><b>Proyek wajib</b><ul>${wajib.map(p => `<li>${esc(p.kode ? `Proyek ${p.kode}: ` : "")}${esc(p.judul)}</li>`).join("")}</ul></div>` : ""}
        </div>
      </details>`;
  }

  function modulRow(m) {
    const id = String(m.id);
    const st = statusOf(id);
    const meta = (S.data.modules || []).find(item => item.id === id);
    const cards = (S.data.kartu_per_modul || {})[id] || 0;
    const tahap = m.tahap ? `<ol class="jl-tahap">${m.tahap.map(t => `<li>${esc(t.judul)}</li>`).join("")}<li>${esc(m.proyek?.judul || "Proyek akhir")}</li></ol>` : "";
    return `
      <li class="jl-mod is-${st}">
        <button type="button" class="jl-status" data-jl="status" data-modul="${esc(id)}" title="${STATUS_LABEL[st]}. Klik untuk ubah ke ${STATUS_LABEL[STATUS_NEXT[st]].toLowerCase()}." aria-label="${esc(id)}. ${STATUS_LABEL[st]}. Ubah ke ${STATUS_LABEL[STATUS_NEXT[st]]}"></button>
        <div class="jl-mod-body">
          <div class="jl-mod-head"><span class="jl-modno">${esc(id)}</span>${esc(m.judul)}</div>
          <div class="jl-mod-meta">${esc((m.materi || []).slice(0, 4).join(", "))}${(m.materi || []).length > 4 ? ", dan lainnya" : ""}</div>
          ${tahap}
        </div>
        <div class="jl-mod-side">
          ${st !== "belum" ? `<span class="jl-pill is-${st}">${STATUS_LABEL[st]}</span>` : ""}
          ${cards ? `<span class="jl-cards" title="Kartu feed untuk modul ini">${cards} kartu</span>` : ""}
          ${meta?.sumber?.url ? `<a href="${esc(meta.sumber.url)}" target="_blank" rel="noopener" title="${esc(meta.sumber.judul)}">Sumber ${ICON_EXT}</a>` : ""}
        </div>
      </li>`;
  }

  async function setStatus(modul, next) {
    try {
      const res = await api(`/api/jalur/${JALUR_ID}/modul/${encodeURIComponent(modul)}`, { method: "PUT", body: JSON.stringify({ status: next }) });
      if (next === "belum") delete S.data.progress[modul]; else S.data.progress[modul] = next;
      S.data.summary = res.summary;
      renderView();
      renderToday();
      document.querySelector(`#jalurView [data-modul="${CSS.escape(modul)}"]`)?.focus({ preventScroll: true });
      if (next === "lulus") showToast(`Modul ${modul} lulus`, true);
      if (next === "belajar") showToast(`Modul ${modul} mulai dipelajari`);
    } catch (error) {
      showToast(error.message);
    }
  }

  async function cycleStatus(modul) {
    return setStatus(modul, STATUS_NEXT[statusOf(modul)]);
  }

  // ---------- feed ----------
  function fmtTime(ms) {
    const total = Math.max(0, Math.ceil(ms / 1000));
    return `${Math.floor(total / 60)}:${String(total % 60).padStart(2, "0")}`;
  }

  async function startFeed() {
    let body;
    try {
      body = await api(`/api/jalur/${JALUR_ID}/feed`, { method: "POST" });
    } catch (error) {
      return showToast(error.message);
    }
    const limitMs = (body.feed?.sesi_maks_menit || 15) * 60 * 1000;
    S.feed = { id: body.session_id, cards: body.cards, settings: body.feed, index: 0, results: {}, xp: 0,
               endsAt: Date.now() + limitMs, ended: false, busy: false, lastTouch: Date.now(), lastBeat: Date.now() };
    let root = $("#jlFeed");
    if (!root) {
      root = document.createElement("div");
      root.id = "jlFeed";
      root.className = "jl-feed";
      root.setAttribute("role", "dialog");
      root.setAttribute("aria-modal", "true");
      root.setAttribute("aria-label", "Feed belajar");
      document.body.appendChild(root);
    }
    root.hidden = false;
    document.body.classList.add("jl-feed-open");
    S.feed.timer = window.setInterval(tick, 1000);
    renderFeed();
  }

  function tick() {
    const f = S.feed;
    if (!f) return;
    const el = $("#jlTime");
    const left = f.endsAt - Date.now();
    if (el) el.textContent = fmtTime(left);
    if (left <= 0 && !f.timeUp) {
      f.timeUp = true;
      if (el) el.classList.add("is-up");
    }
    // menit feed ikut terhitung ke Target Harian (aturan sama: tab terlihat + ada interaksi 5 menit terakhir)
    const now = Date.now();
    if (now - f.lastBeat >= 15000) {
      const seconds = Math.min(60, Math.round((now - f.lastBeat) / 1000));
      f.lastBeat = now;
      if (document.visibilityState === "visible" && now - f.lastTouch < 5 * 60 * 1000) {
        api("/api/activity/heartbeat", { method: "POST", body: JSON.stringify({ seconds }) })
          .then(result => {
            if (typeof state !== "undefined" && state.dashboard) {
              state.dashboard.study_seconds_today = result.seconds_today;
              if (typeof renderDailyTarget === "function") renderDailyTarget();
            }
          })
          .catch(() => {});
      }
    }
  }

  function renderFeed(direction = "up") {
    const f = S.feed;
    const root = $("#jlFeed");
    if (!f || !root) return;
    if (f.ended) return renderEnd();
    const card = f.cards[f.index];
    const result = f.results[card.id];
    const segs = f.cards.map((c, i) => `<span class="${i < f.index ? "done" : i === f.index ? "now" : ""}"></span>`).join("");
    root.innerHTML = `
      <div class="jl-feed-top">
        <button type="button" class="jl-x" data-jl="close" aria-label="Tutup feed"><svg viewBox="0 0 16 16" width="14" height="14" aria-hidden="true"><path d="M4 4l8 8M12 4l-8 8" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></svg></button>
        <div class="jl-session-title"><b>Feed belajar</b><span>Kartu ${f.index + 1} dari ${f.cards.length}</span></div>
        <div class="jl-segs" aria-hidden="true">${segs}</div>
        <span class="jl-time ${f.timeUp ? "is-up" : ""}" id="jlTime" title="Sisa waktu sesi">${fmtTime(f.endsAt - Date.now())}</span>
        <span class="jl-xp" id="jlXp">${f.xp} XP${f.pop ? `<em class="jl-pop" aria-hidden="true">+${f.pop}</em>` : ""}</span>
      </div>
      <div class="jl-stage">
        <div class="jl-deck${f.index + 1 < f.cards.length ? "" : " is-last"}" aria-hidden="true"></div>
        <article class="jl-card t-${esc(card.tipe)} in-${direction}">
          <header class="jl-card-head">
            <span class="jl-type">${TYPE_LABEL[card.tipe] || esc(card.tipe)}</span>
            <span class="jl-where">Modul ${esc(card.modul_id)}, ${esc(card.modul_judul || "")}</span>
            ${card.status === "ulang" ? `<span class="jl-badge is-old">diulang</span>` : ""}
          </header>
          <div class="jl-card-body">${cardBody(card, result)}</div>
          <footer class="jl-card-foot">
            ${card.pelajari_lengkap?.url ? `<a href="${esc(card.pelajari_lengkap.url)}" target="_blank" rel="noopener">Pelajari lengkap di ${esc(card.pelajari_lengkap.judul)} ${ICON_EXT}</a>` : "<span></span>"}
          </footer>
        </article>
      </div>
      <div class="jl-feed-bottom">${navButtons(card, result)}</div>
      <p class="jl-keys" aria-hidden="true">${card.opsi && !result ? "Tekan 1–" + card.opsi.length + " untuk menjawab" : "Spasi atau geser ke atas untuk lanjut"}</p>`;
    f.pop = 0;
    const input = $("#jlAnswer", root);
    (input && !result ? input : root.querySelector(".jl-x"))?.focus({ preventScroll: true });
  }

  const codeBlock = (code, lang) => code ? `<pre class="jl-code" data-lang="${esc(lang || "")}"><code>${esc(code)}</code></pre>` : "";

  function cardBody(card, result) {
    if (card.tipe === "konsep") return `<p class="jl-konsep">${esc(card.teks)}</p>`;
    const reveal = result?.reveal || {};
    if (card.tipe === "kuis" || card.tipe === "tebak_output") {
      const opts = card.opsi.map((opt, i) => {
        let cls = "";
        if (result) {
          if (i === reveal.jawaban) cls = "is-right";
          else if (i === result.choice) cls = "is-wrong";
        }
        const inner = card.tipe === "tebak_output" ? `<code>${esc(opt)}</code>` : esc(opt);
        return `<button type="button" class="jl-opt ${cls}" data-jl="choice" data-i="${i}" ${result ? "disabled" : ""}><span>${i + 1}</span>${inner}</button>`;
      }).join("");
      return `<p class="jl-q">${esc(card.soal)}</p>${codeBlock(card.kode, card.bahasa)}<div class="jl-opts">${opts}</div>${result ? feedbackBox(result) : ""}`;
    }
    const prompt = card.soal || card.tugas || "";
    const mono = card.tipe === "challenge";
    const area = result && !result.needs_self_grade
      ? `<div class="jl-your"><span class="eyebrow">Jawabanmu</span><pre>${esc(result.text || "")}</pre></div>`
      : `<textarea id="jlAnswer" class="jl-answer ${mono ? "is-code" : ""}" rows="${mono ? 7 : 4}" placeholder="${mono ? "Tulis kodenya sendiri, tanpa nyontek…" : "Jawab pakai kata-katamu sendiri…"}" ${result?.needs_self_grade ? "disabled" : ""}>${esc(result?.text || "")}</textarea>`;
    return `<p class="jl-q">${esc(prompt)}</p>${codeBlock(card.kode, card.bahasa)}${area}${result ? feedbackBox(result) : ""}`;
  }

  function keyBox(reveal) {
    const parts = [];
    if (reveal.poin_kunci) parts.push(`<ul>${reveal.poin_kunci.map(p => `<li>${esc(p)}</li>`).join("")}</ul>`);
    if (reveal.kunci_jawaban) parts.push(`<p>${esc(reveal.kunci_jawaban)}</p>`);
    if (reveal.contoh_solusi) parts.push(codeBlock(reveal.contoh_solusi));
    return parts.length ? `<div class="jl-key"><span class="eyebrow">Kunci</span>${parts.join("")}</div>` : "";
  }

  function feedbackBox(result) {
    const reveal = result.reveal || {};
    if (result.needs_self_grade) {
      return `<div class="jl-fb is-self"><p>${esc(result.feedback)}</p>${keyBox(reveal)}</div>`;
    }
    const cls = result.correct === true ? "is-right" : result.correct === false ? "is-wrong" : "";
    const head = result.correct === true ? "Benar" : result.correct === false ? "Belum tepat" : "Tercatat";
    const score = result.score != null ? ` · skor ${result.score}` : "";
    const missing = (result.missing || []).length ? `<p class="jl-miss">Yang kurang: ${result.missing.map(esc).join("; ")}</p>` : "";
    const explain = reveal.penjelasan || result.feedback;
    const nextDue = result.next_days ? `<span class="jl-due">muncul lagi ${result.next_days} hari lagi</span>` : "";
    const showKey = ["recall", "cari_bug", "challenge"].includes(result.tipe);
    return `<div class="jl-fb ${cls}"><div class="jl-fb-head"><b>${head}${score}</b><span>+${result.xp} XP</span>${nextDue}</div>
      ${explain ? `<p>${esc(explain)}</p>` : ""}${missing}${showKey ? keyBox(reveal) : ""}</div>`;
  }

  function navButtons(card, result) {
    if (card.tipe === "konsep" && !result) return `<button type="button" class="jl-btn" data-jl="konsep">Paham, lanjut</button>`;
    if (!result) {
      if (["recall", "cari_bug", "challenge"].includes(card.tipe)) {
        return `<button type="button" class="jl-ghost" data-jl="skip">Lewati</button>
                <button type="button" class="jl-ghost" data-jl="peek">Lihat kunci</button>
                <button type="button" class="jl-btn" data-jl="submit">Kirim</button>`;
      }
      return `<button type="button" class="jl-ghost" data-jl="skip">Lewati</button>`;
    }
    if (result.needs_self_grade) {
      return `<button type="button" class="jl-ghost" data-jl="self" data-ok="0">Aku salah</button>
              <button type="button" class="jl-btn" data-jl="self" data-ok="1">Aku benar</button>`;
    }
    return `<button type="button" class="jl-btn" data-jl="next">${S.feed.index + 1 >= S.feed.cards.length || S.feed.timeUp ? "Selesai" : "Kartu berikutnya"}</button>`;
  }

  async function send(card, payload, extra = {}) {
    const f = S.feed;
    if (f.busy) return;
    f.busy = true;
    $$(".jl-feed-bottom button, .jl-opt").forEach(b => { b.disabled = true; });
    try {
      const res = await api(`/api/jalur/feed/${f.id}/answer`, { method: "POST", body: JSON.stringify({ card_id: card.id, ...payload }) });
      f.results[card.id] = { ...res, tipe: card.tipe, ...extra };
      if (!res.needs_self_grade) { f.xp += res.xp || 0; f.pop = res.xp || 0; }
    } catch (error) {
      showToast(error.message);
    } finally {
      f.busy = false;
    }
    if (card.tipe === "konsep" && f.results[card.id]) return next();
    renderFeed("none");
  }

  function next() {
    const f = S.feed;
    if (f.index + 1 >= f.cards.length || f.timeUp) {
      f.ended = true;
      return finish();
    }
    f.index += 1;
    renderFeed("up");
  }

  async function finish() {
    const f = S.feed;
    const answered = Object.values(f.results).filter(r => !r.needs_self_grade).length;
    let res = null;
    if (answered) {
      try { res = await api(`/api/jalur/feed/${f.id}/finish`, { method: "POST" }); } catch (_) {}
    }
    f.summary = res;
    renderEnd();
  }

  function renderEnd() {
    const f = S.feed;
    const root = $("#jlFeed");
    const r = f.summary;
    root.innerHTML = `
      <div class="jl-end">
        <div class="jl-end-hero">${PIXEL_J}<span class="jl-end-xp">+${r ? r.xp : 0}<small>XP</small></span></div>
        <h2>${f.timeUp ? "Waktu sesi habis" : "Sesi selesai"}</h2>
        ${r ? `<dl class="jl-end-stats">
          <div><dt>Dijawab</dt><dd>${r.dijawab}</dd></div>
          <div><dt>Benar</dt><dd>${r.benar}</dd></div>
          <div><dt>Diulang besok</dt><dd>${r.salah}</dd></div>
          <div><dt>Beruntun</dt><dd>${r.summary?.streak || 0} hari</dd></div>
        </dl>` : ""}
        <p class="jl-end-msg">${esc(r?.pesan || f.settings?.pesan_akhir_sesi || "Sekarang buka proyek lu dan ngoding.")}</p>
        <div class="jl-end-actions">
          <button type="button" class="jl-ghost" data-jl="close" data-to="jalur">Lihat peta</button>
          <button type="button" class="jl-btn" data-jl="close">Tutup</button>
        </div>
      </div>`;
    root.querySelector('[data-jl="close"]')?.focus({ preventScroll: true });
  }

  async function closeFeed(to) {
    const f = S.feed;
    if (f) {
      window.clearInterval(f.timer);
      if (!f.ended && Object.keys(f.results).length) {
        try { await api(`/api/jalur/feed/${f.id}/finish`, { method: "POST" }); } catch (_) {}
      }
    }
    S.feed = null;
    const root = $("#jlFeed");
    if (root) { root.hidden = true; root.innerHTML = ""; }
    document.body.classList.remove("jl-feed-open");
    await load();
    if (to && typeof setView === "function") setView(to);
    document.querySelector('.view.active [data-jl="feed"]:enabled')?.focus({ preventScroll: true });
  }

  // ---------- event ----------
  document.addEventListener("click", event => {
    const el = event.target.closest("[data-jl]");
    if (!el) return;
    const action = el.dataset.jl;
    if (action === "feed") return startFeed();
    if (action === "phase") {
      const phase = document.getElementById(`jl-${el.dataset.phase}`);
      if (phase) {
        phase.open = true;
        phase.querySelector("summary").focus({ preventScroll: true });
        phase.scrollIntoView({ block: "start" });
      }
      return;
    }
    if (action === "status") return cycleStatus(el.dataset.modul);
    if (action === "set") return setStatus(el.dataset.modul, el.dataset.status);
    if (!S.feed) return;
    S.feed.lastTouch = Date.now();
    const card = S.feed.cards[S.feed.index];
    if (action === "close") return closeFeed(el.dataset.to);
    if (action === "next") return next();
    if (action === "skip") return next();
    if (action === "konsep") return send(card, {});
    if (action === "choice") return send(card, { choice: Number(el.dataset.i) }, { choice: Number(el.dataset.i) });
    if (action === "submit") {
      const text = ($("#jlAnswer")?.value || "").trim();
      if (!text) return showToast("Tulis jawabanmu dulu.");
      return send(card, { text }, { text });
    }
    if (action === "peek") return peekKey(card, ($("#jlAnswer")?.value || "").trim());
    if (action === "self") {
      const prev = S.feed.results[card.id] || {};
      return send(card, { text: prev.text || "", self_correct: el.dataset.ok === "1" }, { text: prev.text || "" });
    }
  });

  async function peekKey(card, text) {
    // Lihat kunci tanpa AI: jawaban belum dicatat, lalu pengguna menilai sendiri.
    const f = S.feed;
    try {
      const res = await api(`/api/jalur/feed/${f.id}/answer`, { method: "POST", body: JSON.stringify({ card_id: card.id, peek: true }) });
      f.results[card.id] = { ...res, needs_self_grade: true, text, tipe: card.tipe,
        feedback: "Bandingkan jawabanmu dengan kunci, lalu nilai sendiri dengan jujur." };
    } catch (error) {
      showToast(error.message);
    }
    renderFeed("none");
  }

  document.addEventListener("keydown", event => {
    const f = S.feed;
    if (!f || $("#jlFeed")?.hidden) return;
    f.lastTouch = Date.now();
    if (event.key === "Tab") {
      const controls = Array.from(document.querySelectorAll("#jlFeed :is(a[href], button:enabled, textarea:enabled)"));
      const first = controls[0], last = controls[controls.length - 1];
      if (event.shiftKey && document.activeElement === first || !event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        (event.shiftKey ? last : first)?.focus();
      }
      return;
    }
    if (event.key === "Escape") return closeFeed();
    if (event.target.matches("textarea")) return;
    if (["Enter", " "].includes(event.key) && event.target.closest("button, a")) return;
    const card = f.cards[f.index];
    const result = card && f.results[card.id];
    if (f.ended) return;
    if (["ArrowDown", " ", "Enter", "PageDown"].includes(event.key)) {
      event.preventDefault();
      if (card.tipe === "konsep" && !result) return send(card, {});
      if (result && !result.needs_self_grade) return next();
    }
    if (/^[1-9]$/.test(event.key) && card?.opsi && !result) {
      const i = Number(event.key) - 1;
      if (i < card.opsi.length) send(card, { choice: i }, { choice: i });
    }
  });

  // swipe ke atas = lanjut (setelah kartu dijawab)
  let touchY = null;
  document.addEventListener("touchstart", event => {
    if (S.feed && event.target.closest("#jlFeed")) touchY = event.touches[0].clientY;
  }, { passive: true });
  document.addEventListener("touchend", event => {
    if (!S.feed || touchY == null) return;
    const dy = event.changedTouches[0].clientY - touchY;
    touchY = null;
    if (dy > -70 || event.target.closest("textarea, pre")) return;
    const card = S.feed.cards[S.feed.index];
    const result = card && S.feed.results[card.id];
    if (card.tipe === "konsep" && !result) return send(card, {});
    if (result && !result.needs_self_grade) next();
  }, { passive: true });

  function init() {
    load();
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init, { once: true });
  else init();
})();
