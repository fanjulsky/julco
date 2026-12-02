// Tes diagnostik & penempatan bab (belajar berbasis penguasaan).
// Bergantung pada global dari app.js: state, api, $, escapeHtml, showToast, renderTopics, levelForGrade.
// Server: app/placement.py. Kalau endpoint belum tersedia (API belum di-restart), modul ini diam tanpa mengganggu.
(() => {
  const store = { available: false, subjects: [], placements: {}, run: null, choice: null, busy: false, opener: null, armed: null };

  const subjectInfo = slug => store.subjects.find(item => item.slug === slug) || null;
  const of = topicId => store.placements[String(topicId)] || null;
  const skipped = topicId => of(topicId)?.status === "mastered";
  const dateLabel = iso => {
    if (!iso) return "";
    const date = new Date(`${iso}T00:00:00`);
    return Number.isNaN(date.getTime()) ? iso : date.toLocaleDateString("id-ID", { day: "numeric", month: "short" });
  };
  const ICON = `<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="5"/><circle cx="12" cy="12" r="1.2" fill="currentColor"/></svg>`;

  function tag(topicId) {
    const place = of(topicId);
    if (!place || place.status !== "mastered") return "";
    if (place.due) return `<span class="cur-tag is-retest" title="Lulus tes diagnostik. Saatnya uji ulang untuk memastikan masih ingat.">Uji ulang hari ini</span>`;
    if (place.confirmed) return `<span class="cur-tag is-skip" title="Lulus tes diagnostik dan semua uji ulang.">Dikuasai</span>`;
    return `<span class="cur-tag is-skip" title="Lulus tes diagnostik. Uji ulang ${escapeHtml(dateLabel(place.retest_due))}.">Boleh dilewati</span>`;
  }

  async function sync() {
    try {
      const data = await api("/api/placement/status");
      store.available = true;
      store.subjects = data.subjects || [];
      store.placements = data.placements || {};
    } catch (_) {
      store.available = false;
      store.subjects = [];
      store.placements = {};
    }
    renderLibrary();
    if (typeof renderTopics === "function") renderTopics();
  }

  function renderLibrary() {
    const host = $("#libraryPlacement");
    host.hidden = !store.available || !store.subjects.length;
    const content = store.subjects.map(placementStrip).join("");
    host.innerHTML = content;
  }

  function placementStrip(info) {
    const slug = info.slug;
    const name = escapeHtml(info.name);
    const diag = (info.active || []).find(run => run.kind === "diagnostic");
    const retest = (info.active || []).find(run => run.kind === "retest");
    const last = info.last;
    let title, sub, primary, extra = "";
    if (diag) {
      title = `Tes diagnostik ${name} belum selesai`;
      sub = `${diag.answered} soal sudah dijawab. Lanjutkan dari soal terakhir.`;
      primary = `<button type="button" class="pl-btn" data-pl="start" data-kind="diagnostic">Lanjutkan tes</button>`;
    } else if (!last) {
      title = `Tes diagnostik ${name}`;
      sub = "Sekitar 15–25 soal pilihan ganda. Bab yang sudah kamu kuasai ditandai boleh dilewati.";
      primary = `<button type="button" class="pl-btn" data-pl="start" data-kind="diagnostic">Mulai tes</button>`;
    } else {
      const reach = last.passed_through ? `Lulus sampai Kelas ${last.passed_through}` : `Mulai dari Kelas ${last.frontier_grade ?? 1}`;
      title = `${name} · ${reach} · ${info.mastered} bab boleh dilewati`;
      if (retest) {
        sub = "Uji ulang belum selesai.";
        primary = `<button type="button" class="pl-btn" data-pl="start" data-kind="retest">Lanjutkan uji ulang</button>`;
      } else if (info.due > 0) {
        sub = `${info.due} bab perlu uji ulang hari ini, 2 soal per bab.`;
        primary = `<button type="button" class="pl-btn" data-pl="start" data-kind="retest">Uji ulang ${info.due} bab</button>`;
      } else {
        sub = info.next_due ? `Uji ulang berikutnya ${escapeHtml(dateLabel(info.next_due))}.` : "Semua bab yang dilewati sudah terkonfirmasi.";
        primary = "";
      }
      const armed = store.armed === slug;
      extra = `<button type="button" class="pl-link" data-pl="start" data-kind="diagnostic" data-restart="1">Tes ulang</button>
        <button type="button" class="pl-link${armed ? " is-armed" : ""}" data-pl="reset">${armed ? "Yakin hapus hasil?" : "Hapus hasil"}</button>`;
    }
    return `
      <section data-pl-subject="${escapeHtml(slug)}" style="--subject:${subjectColor(slug)}" class="subject-theme pl-strip${last && !diag ? " is-done" : ""}" aria-label="Tes diagnostik ${name}">
        <span class="pl-strip-ico">${ICON}</span>
        <div class="pl-strip-copy"><strong>${title}</strong><span>${sub}</span></div>
        <div class="pl-strip-act">${extra}${primary}</div>
      </section>`;
  }

  // ---------- Progres: peta penguasaan per pelajaran ----------
  function renderProgressMap() {
    const view = $("#view-progress");
    if (!view || !Array.isArray(state.topics) || typeof topicProgress !== "function") return;
    let host = $("#plProgress");
    if (!host) {
      host = document.createElement("section");
      host.id = "plProgress";
      host.className = "pl-map";
      host.setAttribute("aria-labelledby", "plMapTitle");
      const anchor = $(".topline", view);
      if (anchor) anchor.insertAdjacentElement("afterend", host); else view.prepend(host);
    }
    const core = state.topics.filter(topic => topic.curriculum_role === "core");
    const totals = { done: 0, going: 0, chapters: 0 };
    const rows = (state.subjects || []).map(subject => {
      const topics = core.filter(topic => topic.subject_slug === subject.slug);
      if (!topics.length) return "";
      let done = 0, going = 0, skip = 0;
      topics.forEach(topic => {
        const progress = topicProgress(topic);
        if (progress.finished) done += 1;
        else if (skipped(topic.id)) skip += 1;
        else if (progress.started) going += 1;
      });
      const total = topics.length;
      totals.done += done;
      totals.going += going;
      totals.chapters += total;
      const width = value => `${(value / total * 100).toFixed(2)}%`;
      const info = subjectInfo(subject.slug);
      const note = !info ? "" : info.last
        ? (info.last.passed_through ? `Lulus tes sampai Kelas ${info.last.passed_through}.` : "Tes diagnostik selesai.")
        : "Belum tes diagnostik.";
      return `
        <li class="mastery-subject" style="--subject:${subjectColor(subject.slug, subject.color)}">
          <div class="mastery-heading">
            <div><h3>${escapeHtml(subject.name)}</h3><span>${total} bab</span></div>
            <span class="mastery-art" aria-hidden="true">${subjectScene(subject.slug)}</span>
          </div>
          <div class="pl-map-bar" aria-hidden="true">
            <i class="is-done" style="width:${width(done)}"></i><i class="is-skip" style="width:${width(skip)}"></i><i class="is-going" style="width:${width(going)}"></i>
          </div>
          <dl class="mastery-counts">
            <div><dt>Selesai</dt><dd>${done}</dd></div>
            <div><dt>Boleh dilewati</dt><dd>${skip}</dd></div>
            <div><dt>Dipelajari</dt><dd>${going}</dd></div>
          </dl>
          ${note ? `<small class="mastery-note">${escapeHtml(note)}</small>` : ""}
        </li>`;
    }).filter(Boolean);
    host.hidden = !rows.length;
    renderSceneContent(host, rows.length ? `<header class="mastery-overview">
      <h2 id="plMapTitle">Peta penguasaan</h2>
      <p class="mastery-total"><strong>${totals.done}</strong> / ${totals.chapters} bab selesai</p>
      <p class="mastery-ongoing">${totals.going} bab sedang dipelajari</p>
    </header><ul>${rows.join("")}</ul>` : "");

  }

  // ---------- lembar tes ----------
  function sheet() {
    let overlay = $("#plOverlay");
    if (!overlay) {
      overlay = document.createElement("div");
      overlay.id = "plOverlay";
      overlay.className = "pl-overlay";
      overlay.hidden = true;
      overlay.innerHTML = `<div class="pl-sheet" role="dialog" aria-modal="true" aria-labelledby="plTitle" tabindex="-1"></div>`;
      document.body.appendChild(overlay);
    }
    return overlay;
  }

  function openSheet() {
    const overlay = sheet();
    if (overlay.hidden) store.opener = document.activeElement;
    overlay.hidden = false;
    document.body.classList.add("pl-open");
  }

  function closeSheet() {
    const overlay = sheet();
    overlay.hidden = true;
    document.body.classList.remove("pl-open");
    store.run = null;
    store.choice = null;
    if (store.opener?.isConnected) store.opener.focus();
    store.opener = null;
  }

  function questionView(run) {
    const question = run.question;
    const kind = run.kind === "retest" ? "Uji ulang" : "Tes diagnostik";
    const left = Number(run.progress?.remaining_max) || 0;
    const options = question.options.map((text, index) => `
      <button type="button" class="pl-option${store.choice === index ? " is-picked" : ""}" role="radio" aria-checked="${store.choice === index}" data-pl-choice="${index}">
        <b aria-hidden="true">${"ABCD"[index] || index + 1}</b><span>${escapeHtml(text)}</span>
      </button>`).join("");
    return `
      <header class="pl-head">
        <div><span class="pl-eyebrow">${kind} · ${escapeHtml(run.subject_name)}</span><h2 id="plTitle" tabindex="-1">Soal ${run.answered + 1}</h2></div>
        <button type="button" class="pl-ghost" data-pl="pause">Jeda</button>
      </header>
      <div class="pl-meta"><span class="pl-chip">Kelas ${escapeHtml(String(question.grade))}</span><span>Paling banyak sekitar ${left} soal lagi</span></div>
      <p class="pl-prompt" id="plPrompt">${escapeHtml(question.prompt)}</p>
      <div class="pl-options" role="radiogroup" aria-labelledby="plPrompt">${options}</div>
      <footer class="pl-foot">
        <button type="button" class="pl-ghost" data-pl="unknown"${store.busy ? " disabled" : ""}>Tidak tahu</button>
        <button type="button" class="pl-btn" data-pl="submit"${store.choice === null || store.busy ? " disabled" : ""}>Jawab</button>
      </footer>
      <p class="pl-hint">Jangan menebak. Pilih “Tidak tahu” supaya hasil tesnya sesuai kemampuanmu.</p>`;
  }

  function reviewBlock(wrong) {
    if (!wrong?.length) return "";
    return `
      <details class="pl-review">
        <summary>Pembahasan ${wrong.length} soal yang belum tepat</summary>
        <ol>${wrong.map(item => `
          <li>
            <p>${escapeHtml(item.prompt)}</p>
            <small>Kelas ${escapeHtml(String(item.grade))} · ${escapeHtml(item.topic)}</small>
            <dl><dt>Jawabanmu</dt><dd>${item.yours === null || item.yours === undefined ? "Tidak tahu" : escapeHtml(item.yours)}</dd>
            <dt>Jawaban benar</dt><dd class="is-right">${escapeHtml(item.correct)}</dd></dl>
            ${item.explanation ? `<p class="pl-why">${escapeHtml(item.explanation)}</p>` : ""}
          </li>`).join("")}</ol>
      </details>`;
  }

  function resultView(run) {
    const result = run.result || {};
    const name = escapeHtml(run.subject_name);
    if (run.kind === "retest") {
      const kept = (result.kept || []).map(item => `<li><b>${escapeHtml(item.title)}</b><span>${item.next_due ? `uji ulang berikutnya ${escapeHtml(dateLabel(item.next_due))}` : "terkonfirmasi dikuasai"}</span></li>`).join("");
      const dropped = (result.dropped || []).map(item => `<li><b>${escapeHtml(item.title)}</b><span>kembali ke daftar belajar</span></li>`).join("");
      return `
        <header class="pl-head"><div><span class="pl-eyebrow">Hasil uji ulang · ${name}</span>
          <h2 id="plTitle" tabindex="-1">${(result.dropped || []).length ? `${result.dropped.length} bab perlu dipelajari lagi` : "Semua bab masih kamu kuasai"}</h2></div></header>
        <p class="pl-lead">${result.right ?? 0} dari ${result.questions ?? 0} jawaban benar.</p>
        ${kept ? `<h3 class="pl-sub">Tetap boleh dilewati</h3><ul class="pl-list is-kept">${kept}</ul>` : ""}
        ${dropped ? `<h3 class="pl-sub">Kembali ke daftar belajar</h3><ul class="pl-list is-dropped">${dropped}</ul>` : ""}
        ${reviewBlock(result.wrong)}
        <footer class="pl-foot"><span></span><button type="button" class="pl-btn" data-pl="done">Lihat kurikulum</button></footer>`;
    }
    const through = result.passed_through;
    const frontier = result.frontier_grade;
    const headline = frontier === null || frontier === undefined
      ? "Kamu lulus semua kelas yang diuji"
      : through ? `Kamu lulus sampai Kelas ${through}` : `Mulai dari Kelas ${frontier}`;
    const lead = frontier === null || frontier === undefined
      ? `${result.skipped} bab ditandai boleh dilewati.`
      : through
        ? `${result.skipped} bab ditandai boleh dilewati. Mulai belajar dari Kelas ${frontier}.`
        : "Belum ada bab yang dilewati. Fondasinya dibangun dari sini.";
    const rounds = (result.rounds || []).map(round =>
      `<span class="pl-round${round.passed ? " is-pass" : ""}">Kelas ${round.grade} <b>${round.right}/${round.asked}</b></span>`).join("");
    return `
      <header class="pl-head"><div><span class="pl-eyebrow">Hasil tes diagnostik · ${name}</span><h2 id="plTitle" tabindex="-1">${headline}</h2></div></header>
      <p class="pl-lead">${lead}</p>
      <div class="pl-stats">
        <div><b>${result.right ?? 0}/${result.questions ?? 0}</b><span>jawaban benar</span></div>
        <div><b>${result.skipped ?? 0}</b><span>bab boleh dilewati</span></div>
        <div><b>${result.learn ?? 0}</b><span>bab Kelas ${frontier ?? "-"} perlu dipelajari</span></div>
      </div>
      ${rounds ? `<div class="pl-rounds" aria-label="Hasil per kelas yang diuji">${rounds}</div>` : ""}
      <p class="pl-note">Bab yang dilewati diuji ulang bertahap dalam 14 hari ke depan, 2 soal per bab. Kalau ada yang salah, bab itu kembali ke daftar belajar.</p>
      ${reviewBlock(result.wrong)}
      <footer class="pl-foot"><span></span><button type="button" class="pl-btn" data-pl="done">Lihat kurikulum</button></footer>`;
  }

  function renderRun({ focus = true } = {}) {
    const run = store.run;
    if (!run) return;
    const box = $(".pl-sheet", sheet());
    box.classList.add("subject-theme");
    box.style.setProperty("--subject", subjectColor(run.subject));
    if (run.status === "active" && run.question) box.innerHTML = questionView(run);
    else if (run.status === "done") box.innerHTML = resultView(run);
    else { closeSheet(); return; }
    box.scrollTop = 0;
    if (focus) $("#plTitle", box)?.focus();
  }

  async function start(kind, restart = false, subject = "") {
    const slug = subject || state.subjectFilter;
    if (store.busy || !slug || slug === "all") return;
    store.busy = true;
    try {
      store.run = await api("/api/placement/runs", { method: "POST", body: JSON.stringify({ subject: slug, kind, restart }) });
      store.choice = null;
      store.busy = false;
      openSheet();
      renderRun();
    } catch (error) {
      showToast(error.message);
    } finally {
      store.busy = false;
    }
  }

  async function answer(choice) {
    const run = store.run;
    if (store.busy || !run?.question) return;
    store.busy = true;
    renderRun({ focus: false });
    try {
      store.run = await api(`/api/placement/runs/${run.id}/answer`, { method: "POST", body: JSON.stringify({ key: run.question.key, choice }) });
      store.choice = null;
      if (store.run.status === "done") sync();
    } catch (error) {
      showToast(error.message);
    } finally {
      store.busy = false;
      renderRun();
    }
  }

  function pick(index) {
    if (store.busy || !store.run?.question || index < 0 || index >= store.run.question.options.length) return;
    store.choice = index;
    renderRun({ focus: false });
    $(`[data-pl-choice="${index}"]`, sheet())?.focus();
  }

  function finish() {
    const run = store.run;
    const frontier = run?.kind === "diagnostic" ? run.result?.frontier_grade : null;
    closeSheet();
    if (frontier !== null && frontier !== undefined && typeof levelForGrade === "function") {
      state.topicGrade = String(frontier);
      state.topicLevel = levelForGrade(frontier);
    }
    if (run?.subject) state.subjectFilter = run.subject;
    setView("curriculum");
    sync();
  }

  async function reset(slug) {
    if (store.armed !== slug) {
      store.armed = slug;
      renderLibrary();
      $(`[data-pl-subject="${CSS.escape(slug)}"] [data-pl="reset"]`)?.focus();
      setTimeout(() => { if (store.armed === slug) { store.armed = null; renderLibrary(); } }, 5000);
      return;
    }
    store.armed = null;
    try {
      await api(`/api/placement/subjects/${encodeURIComponent(slug)}`, { method: "DELETE" });
      showToast("Hasil tes dihapus. Semua bab kembali seperti semula.");
    } catch (error) {
      showToast(error.message);
    }
    sync();
  }

  document.addEventListener("click", event => {
    const choice = event.target.closest?.("[data-pl-choice]");
    if (choice) { pick(Number(choice.dataset.plChoice)); return; }
    const button = event.target.closest?.("[data-pl]");
    if (!button) {
      if (event.target.id === "plOverlay" && store.run?.status === "active") { closeSheet(); sync(); }
      return;
    }
    const action = button.dataset.pl;
    const subject = button.closest("[data-pl-subject]")?.dataset.plSubject;
    if (action === "start") start(button.dataset.kind || "diagnostic", button.dataset.restart === "1", subject);
    else if (action === "submit") { if (store.choice !== null) answer(store.choice); }
    else if (action === "unknown") answer(null);
    else if (action === "pause") { closeSheet(); sync(); }
    else if (action === "done") finish();
    else if (action === "reset" && subject) reset(subject);
  });

  document.addEventListener("keydown", event => {
    const overlay = $("#plOverlay");
    if (!overlay || overlay.hidden) return;
    if (event.key === "Escape") {
      event.preventDefault();
      if (store.run?.status === "done") finish(); else { closeSheet(); sync(); }
      return;
    }
    if (event.key === "Tab") {  // fokus tetap di dalam lembar tes
      const items = [...overlay.querySelectorAll("button:not([disabled]), summary, [tabindex='0']")];
      if (!items.length) return;
      const first = items[0], last = items[items.length - 1];
      if (event.shiftKey && (document.activeElement === first || !overlay.contains(document.activeElement))) { event.preventDefault(); last.focus(); }
      else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
      return;
    }
    if (store.run?.status !== "active" || event.ctrlKey || event.metaKey || event.altKey) return;
    const index = "1234".indexOf(event.key) >= 0 ? "1234".indexOf(event.key) : "abcd".indexOf(event.key.toLowerCase());
    if (index >= 0 && event.key.length === 1) { event.preventDefault(); pick(index); }
    else if (event.key === "ArrowDown" || event.key === "ArrowRight" || event.key === "ArrowUp" || event.key === "ArrowLeft") {
      const total = store.run.question?.options.length || 0;
      if (!total || !event.target.closest?.(".pl-options")) return;
      event.preventDefault();
      const step = event.key === "ArrowDown" || event.key === "ArrowRight" ? 1 : -1;
      pick(((store.choice ?? (step > 0 ? -1 : 0)) + step + total) % total);
    } else if (event.key === "Enter" && store.choice !== null) {
      if (event.target.closest?.("[data-pl]")) return;  // tombol Jawab/Jeda/Tidak tahu menangani kliknya sendiri
      const focused = event.target.closest?.("[data-pl-choice]");
      if (focused && Number(focused.dataset.plChoice) !== store.choice) return;  // Enter di pilihan lain = pilih dulu
      event.preventDefault();
      answer(store.choice);
    }
  });

  window.JulPlacement = { of, skipped, tag, render: renderProgressMap, sync };
  sync();
})();
