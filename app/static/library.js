/* JUL.CO Library — mode NotebookLM tanpa video. Sumber dokumen, chat berkutip, artefak belajar. */
(() => {
  const $ = (id) => document.getElementById(id);
  const babTitle = (title) => {
    const text = String(title || "");
    return text.includes(" — Bab ") ? text.split(" — Bab ").pop() : text.split(" — ").pop();
  };
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));

  // Pembaca buku di dalam JUL.CO: dua halaman kiri-kanan seperti buku asli (PDF.js lokal, tanpa unduhan).
  const reader = { lib: null, doc: null, file: "", page: 1, pages: 0, zoom: 1, spread: true,
                   task: null, seq: 0, openId: 0, drag: null, wheelFrame: 0, wheelScale: 1 };
  try { reader.spread = localStorage.getItem("julco:reader:spread") !== "1"; } catch (err) { /* mode privat */ }
  const zoomLevels = [0.4, 0.5, 0.75, 1, 1.25, 1.5, 2, 2.5, 3, 4];

  async function pdfLib() {
    if (!reader.lib) {
      reader.lib = await import("/static/vendor/pdfjs/pdf.min.mjs");
      reader.lib.GlobalWorkerOptions.workerSrc = "/static/vendor/pdfjs/pdf.worker.min.mjs";
    }
    return reader.lib;
  }

  const lastPageKey = (file) => `julco:reader:${file}`;
  const useSpread = () => reader.spread && window.innerWidth >= 900;

  function readerStatus(text) {
    const status = $("libReaderStatus");
    if (!status) return;
    status.textContent = text || "";
    status.hidden = !text;
  }

  // Halaman 1 berdiri sendiri (sampul), sisanya berpasangan genap-ganjil seperti buku cetak.
  function spreadStart(page) {
    const target = Math.min(Math.max(1, Number(page) || 1), reader.pages || 1);
    if (!useSpread() || target === 1) return target;
    return target % 2 === 0 ? target : target - 1;
  }

  function spreadPages(start) {
    if (!useSpread() || start === 1) return [start];
    return start + 1 <= reader.pages ? [start, start + 1] : [start];
  }

  function buildReader() {
    let shell = $("libReader");
    if (shell) return shell;
    shell = document.createElement("div");
    shell.id = "libReader";
    shell.className = "lib-reader";
    shell.innerHTML = `
      <div class="lib-reader-shell">
        <header>
          <strong id="libReaderTitle"></strong>
          <div class="lib-reader-nav">
            <div class="reader-controls" role="group" aria-label="Navigasi halaman">
              <button id="libReaderPrev" type="button" aria-label="Halaman sebelumnya">‹</button>
              <input id="libReaderPageInput" type="number" min="1" inputmode="numeric" aria-label="Lompat ke halaman">
              <span class="reader-total">/ <span id="libReaderTotal">…</span></span>
              <button id="libReaderNext" type="button" aria-label="Halaman berikutnya">›</button>
            </div>
            <div class="reader-controls" role="group" aria-label="Ukuran halaman">
              <button id="libReaderZoomOut" type="button" aria-label="Perkecil">−</button>
              <output id="libReaderZoom">100%</output>
              <button id="libReaderZoomIn" type="button" aria-label="Perbesar">+</button>
            </div>
            <div class="reader-layout">
              <button id="libReaderFit" type="button">Muat layar</button>
              <button id="libReaderSpreadToggle" type="button">2 halaman</button>
            </div>
          </div>
          <button id="libReaderClose" type="button" aria-label="Tutup buku" title="Tutup buku">×</button>
        </header>
        <div class="lib-reader-stage" id="libReaderStage">
          <div class="lib-reader-status" id="libReaderStatus">Memuat buku…</div>
          <div class="lib-reader-spread" id="libReaderSpread"></div>
        </div>
      </div>`;
    document.body.appendChild(shell);
    $("libReaderClose").addEventListener("click", closeReader);
    shell.addEventListener("click", (ev) => { if (ev.target === shell) closeReader(); });
    $("libReaderPrev").addEventListener("click", () => turn(-1));
    $("libReaderNext").addEventListener("click", () => turn(1));
    $("libReaderPageInput").addEventListener("change", (ev) => goToPage(Number(ev.target.value)));
    $("libReaderZoomIn").addEventListener("click", () => stepZoom(1));
    $("libReaderZoomOut").addEventListener("click", () => stepZoom(-1));
    $("libReaderFit").addEventListener("click", () => setZoom(1));
    $("libReaderSpreadToggle").addEventListener("click", () => {
      reader.spread = !reader.spread;
      try { localStorage.setItem("julco:reader:spread", reader.spread ? "2" : "1"); } catch (err) { /* mode privat */ }
      updateSpreadLabel();
      goToPage(reader.page);
    });
    updateSpreadLabel();
    const stage = $("libReaderStage");
    let wheelX, wheelY;
    let wheelAt = 0;
    let wheelSum = 0;
    let wheelIdle = 0;
    stage.addEventListener("wheel", (ev) => {
      if (ev.ctrlKey) {
        ev.preventDefault();
        const pixels = ev.deltaY * (ev.deltaMode === 1 ? 16 : ev.deltaMode === 2 ? stage.clientHeight : 1);
        reader.wheelScale *= Math.exp(-pixels * .002);
        wheelX = ev.clientX;
        wheelY = ev.clientY;
        if (!reader.wheelFrame) reader.wheelFrame = requestAnimationFrame(() => {
          setZoom(reader.zoom * reader.wheelScale, wheelX, wheelY);
          reader.wheelFrame = 0;
          reader.wheelScale = 1;
        });
        return;
      }
      if (ev.deltaX && stage.scrollWidth > stage.clientWidth) return;
      if (ev.shiftKey && stage.scrollWidth > stage.clientWidth) {
        ev.preventDefault();
        stage.scrollBy({ left: ev.deltaY * (ev.deltaMode === 1 ? 16 : ev.deltaMode === 2 ? stage.clientWidth : 1), behavior: "instant" });
        return;
      }
      if (stage.scrollHeight - stage.clientHeight > 4) return;  // sedang di-zoom: biarkan menggulir isi halaman
      ev.preventDefault();
      const now = Date.now();
      if (now - wheelIdle > 400) wheelSum = 0;   // gulir baru: mulai hitung dari nol
      wheelIdle = now;
      wheelSum += ev.deltaY;
      if (Math.abs(wheelSum) < 150 || now - wheelAt < 650) return;  // butuh dorongan jelas, bukan sentuhan kecil
      wheelAt = now;
      const arah = wheelSum > 0 ? 1 : -1;
      wheelSum = 0;
      turn(arah);
    }, { passive: false });
    stage.addEventListener("pointerdown", (ev) => {
      if (ev.pointerType !== "mouse" || ev.button !== 0 || ev.target.closest("button, input")) return;
      const bisaGeser = stage.scrollWidth - stage.clientWidth > 4 || stage.scrollHeight - stage.clientHeight > 4;
      if (!bisaGeser) return;
      reader.drag = { x: ev.clientX, y: ev.clientY, left: stage.scrollLeft, top: stage.scrollTop, frame: 0 };
      stage.setPointerCapture(ev.pointerId);
      stage.classList.add("dragging");
    });
    function paintDrag() {
      const drag = reader.drag;
      stage.scrollTo({ left: drag.left, top: drag.top, behavior: "instant" });
      drag.frame = 0;
    }
    stage.addEventListener("pointermove", ev => {
      const drag = reader.drag;
      if (!drag) return;
      drag.left += drag.x - ev.clientX;
      drag.top += drag.y - ev.clientY;
      drag.x = ev.clientX;
      drag.y = ev.clientY;
      if (!drag.frame) drag.frame = requestAnimationFrame(paintDrag);
    });
    const stopDrag = ev => {
      if (!reader.drag) return;
      cancelAnimationFrame(reader.drag.frame);
      paintDrag();
      reader.drag = null;
      stage.classList.remove("dragging");
      if (stage.hasPointerCapture(ev.pointerId)) stage.releasePointerCapture(ev.pointerId);
    };
    stage.addEventListener("lostpointercapture", stopDrag);
    stage.addEventListener("pointerup", stopDrag);
    stage.addEventListener("pointercancel", stopDrag);
    stage.addEventListener("dblclick", (ev) => {
      const canvas = ev.target.closest("canvas");
      if (!canvas) return;
      const box = canvas.getBoundingClientRect();
      const muat = (stage.clientWidth - 36) / box.width;      // perbesar sampai halaman ini memenuhi lebar layar
      const target = Math.abs(reader.zoom - 1) > 0.01 ? 1 : Math.max(1.5, reader.zoom * muat);
      setZoom(target, ev.clientX, ev.clientY);
    });
    let resizeTimer = 0;
    window.addEventListener("resize", () => {
      if (!shell.classList.contains("open")) return;
      clearTimeout(resizeTimer);
      resizeTimer = setTimeout(() => goToPage(reader.page), 220);
    });
    document.addEventListener("keydown", (ev) => {
      if (!shell.classList.contains("open")) return;
      if (ev.target.tagName === "INPUT" && ev.key !== "Escape") return;
      const step = { ArrowRight: 1, PageDown: 1, ArrowLeft: -1, PageUp: -1 }[ev.key];
      if (step) { ev.preventDefault(); turn(step); }
      else if (ev.key === "Escape") closeReader();
      else if (ev.key === "Home") goToPage(1);
      else if (ev.key === "End") goToPage(reader.pages);
      else if (ev.key === "+" || ev.key === "=") { ev.preventDefault(); stepZoom(1); }
      else if (ev.key === "-" || ev.key === "_") { ev.preventDefault(); stepZoom(-1); }
      else if (ev.key === "0") { ev.preventDefault(); setZoom(1); }
    });
    return shell;
  }

  function updateSpreadLabel() {
    const button = $("libReaderSpreadToggle");
    if (!button) return;
    button.textContent = useSpread() ? "2 halaman" : "1 halaman";
    button.title = useSpread() ? "Sekarang dua halaman — klik untuk satu halaman" : "Sekarang satu halaman — klik untuk dua halaman";
  }

  function closeReader() {
    const shell = $("libReader");
    if (shell) shell.classList.remove("open");
    reader.openId++;
    cancelAnimationFrame(reader.wheelFrame);
    reader.wheelFrame = 0;
    reader.wheelScale = 1;
    reader.seq++;
    reader.task?.cancel();
    document.body.style.overflow = "";
  }

  function updateZoomLabel() {
    const label = $("libReaderZoom");
    label.textContent = `${Math.round(reader.zoom * 100)}%`;
    $("libReaderZoomOut").disabled = !reader.doc || reader.zoom <= zoomLevels[0];
    $("libReaderZoomIn").disabled = !reader.doc || reader.zoom >= zoomLevels.at(-1);
  }

  function stepZoom(direction) {
    const next = direction > 0 ? zoomLevels.find(value => value > reader.zoom + .0001)
      : zoomLevels.findLast(value => value < reader.zoom - .0001);
    if (next !== undefined) setZoom(next);
  }

  function setZoom(value, x, y) {
    const next = Math.max(zoomLevels[0], Math.min(zoomLevels.at(-1), value));
    if (!reader.doc || next === reader.zoom) return;
    const stage = $("libReaderStage");
    const bounds = stage.getBoundingClientRect();
    x ??= bounds.left + stage.clientWidth / 2;
    y ??= bounds.top + stage.clientHeight / 2;
    const canvases = [...$("libReaderSpread").children];
    const anchor = canvases.find(canvas => canvas.getBoundingClientRect().right >= x) || canvases.at(-1);
    const before = anchor?.getBoundingClientRect();
    reader.zoom = next;
    updateZoomLabel();
    for (const canvas of canvases) sizePage(canvas, next);
    if (anchor && before.width && before.height) {
      const after = anchor.getBoundingClientRect();
      stage.scrollBy({
        left: after.left - x + (x - before.left) * after.width / before.width,
        top: after.top - y + (y - before.top) * after.height / before.height,
        behavior: "instant"
      });
    }
  }

  function sizePage(canvas, zoom) {
    canvas.style.width = Math.floor(canvas.dataset.fitWidth * zoom) + "px";
    canvas.style.height = Math.floor(canvas.dataset.fitHeight * zoom) + "px";
  }

  function turn(direction) {
    const step = useSpread() ? (reader.page === 1 && direction > 0 ? 1 : 2) : 1;
    goToPage(reader.page + direction * step);
  }

  function goToPage(page) {
    const target = spreadStart(page);
    reader.page = target;
    $("libReaderPageInput").value = target;
    try { localStorage.setItem(lastPageKey(reader.file), String(target)); } catch (err) { /* mode privat */ }
    renderPage();
  }

  async function renderPage() {
    if (!reader.doc) return;
    // Permintaan halaman baru membatalkan render yang masih jalan,
    // supaya klik tidak pernah terbuang saat render sebelumnya belum selesai.
    const seq = ++reader.seq;
    if (reader.task) {
      try { reader.task.cancel(); } catch (err) { /* sudah selesai */ }
      reader.task = null;
    }
    const drawn = reader.page;
    const stage = $("libReaderStage");
    const holder = $("libReaderSpread");
    // Halaman lama dibiarkan tampil selama yang baru digambar: tidak ada kedip kosong.
    if (!holder.childElementCount) readerStatus("Memuat buku…");
    try {
      const numbers = spreadPages(drawn);
      const pages = await Promise.all(numbers.map(number => reader.doc.getPage(number)));
      if (seq !== reader.seq) return;
      const units = pages.map(page => page.getViewport({ scale: 1 }));
      const gap = pages.length > 1 ? 12 : 0;
      const fit = Math.min((stage.offsetWidth - 36 - gap) / units.reduce((sum, v) => sum + v.width, 0),
        (stage.offsetHeight - 36) / Math.max(...units.map(v => v.height)));
      if (fit <= 0) return;
      // Keep one sharp bitmap per visible page. Zoom and pan only change its presentation.
      const pixelBudget = 8000000 / pages.length;
      const sampling = Math.min(4, 2.5 * (window.devicePixelRatio || 1));
      $("libReaderPrev").disabled = drawn <= 1;
      $("libReaderNext").disabled = numbers.at(-1) >= reader.pages;
      updateSpreadLabel();
      updateZoomLabel();
      const canvases = [];
      const tasks = pages.map((page, index) => {
        const unit = units[index];
        const scale = Math.min(fit * sampling, Math.sqrt(pixelBudget / (unit.width * unit.height)));
        const viewport = page.getViewport({ scale });
        const canvas = document.createElement("canvas");
        canvas.width = Math.ceil(viewport.width);
        canvas.height = Math.ceil(viewport.height);
        canvas.dataset.fitWidth = units[index].width * fit;
        canvas.dataset.fitHeight = units[index].height * fit;
        sizePage(canvas, reader.zoom);
        canvases.push(canvas);  // digambar di luar layar, baru ditukar setelah jadi
        return page.render({
          canvasContext: canvas.getContext("2d", { alpha: false }),
          viewport,
        });
      });
      // Halaman kiri & kanan digambar bersamaan; satu pembatalan menghentikan keduanya.
      reader.task = { cancel: () => tasks.forEach((task) => { try { task.cancel(); } catch (err) { /* selesai */ } }) };
      try {
        await Promise.all(tasks.map((task) => task.promise));
      } catch (err) {
        if (seq !== reader.seq || (err && err.name === "RenderingCancelledException")) return;
        throw err;
      }
      if (seq !== reader.seq) return;
      // A zoom gesture can finish while PDF.js is still drawing the next page.
      for (const canvas of canvases) sizePage(canvas, reader.zoom);
      holder.replaceChildren(...canvases);
      readerStatus("");
      stage.scrollTo({ top: 0, left: 0, behavior: "instant" });
    } catch (err) {
      if (seq === reader.seq) readerStatus("Halaman ini gagal dibuka.");
    } finally {
      if (seq === reader.seq) reader.task = null;
    }
  }

  async function openReader(file, page, title) {
    const shell = buildReader();
    const openId = ++reader.openId;
    shell.classList.add("open");
    document.body.style.overflow = "hidden";  // yang tergulir isi buku, bukan halaman di belakangnya
    $("libReaderTitle").textContent = title || "Buku";
    if (!reader.doc || reader.file !== file) {
      reader.seq++;
      reader.task?.cancel();
      $("libReaderSpread").replaceChildren();
      reader.doc = null;
      reader.zoom = 1;
      updateZoomLabel();
      readerStatus("Memuat buku…");
      $("libReaderTotal").textContent = "…";
      try {
        const lib = await pdfLib();
        const task = lib.getDocument({ url: `/api/library/books/file/${encodeURIComponent(file)}`, disableAutoFetch: true });
        const doc = await task.promise;
        if (openId !== reader.openId) { await doc.destroy(); return; }
        reader.doc = doc;
        reader.file = file;
        reader.pages = reader.doc.numPages;
        $("libReaderTotal").textContent = reader.pages;
        $("libReaderPageInput").max = reader.pages;
      } catch (err) {
        if (openId !== reader.openId) return;
        readerStatus("Buku gagal dibuka. Coba tutup lalu buka lagi.");
        return;
      }
    }
    let target = Number(page) || 0;
    if (!target) {
      try { target = Number(localStorage.getItem(lastPageKey(file))) || 1; } catch (err) { target = 1; }
    }
    goToPage(target);
  }

  // Kutipan halaman dari tutor / tab Sumber ikut membuka pembaca, bukan mengunduh berkas.
  window.julcoOpenReader = openReader;
  document.addEventListener("click", (ev) => {
    const link = ev.target.closest('a[href*="/api/library/books/file/"]');
    if (!link) return;
    ev.preventDefault();
    const url = new URL(link.getAttribute("href"), location.origin);
    const file = decodeURIComponent(url.pathname.split("/").pop());
    const page = Number((url.hash.match(/page=(\d+)/) || [])[1] || 0);
    openReader(file, page, link.dataset.title || link.textContent.trim() || file);
  });

  const bookFilter = { level: "all", subject: "all" };
  // The catalog API uses display names, while the curriculum uses slugs.
  const bookSubjects = new Map([
    ["Matematika", "math"], ["Fisika", "physics"], ["Kimia", "chemistry"],
    ["IPA", "ipa"], ["IPA / IPAS", "ipa"], ["Bahasa Indonesia", "bahasa_indonesia"],
    ["Bahasa Inggris", "bahasa_inggris"],
  ]);
  const bookColor = name => subjectColor(bookSubjects.get(name) || name);

  const levelBucket = (value = "") => {
    const v = String(value).toUpperCase();
    return v.startsWith("SD") ? "SD" : v.startsWith("SMP") ? "SMP" : "SMA";
  };

  function buildBookFilters(books) {
    const holder = $("libFilters");
    if (!holder) return;
    endShelfReaction();
    if (books.length < 2) { holder.innerHTML = ""; return; }
    const levels = ["SD", "SMP", "SMA"].filter((l) => books.some((b) => levelBucket(b.level) === l));
    const subjects = [...new Set(books.map((b) => b.subject).filter(Boolean))];
    if (!levels.includes(bookFilter.level)) bookFilter.level = "all";
    if (!subjects.includes(bookFilter.subject)) bookFilter.subject = "all";
    const levelLabel = value => value === "all" ? "Semua" : value;
    const levelButtons = ["all", ...levels].map(value =>
      `<button type="button" data-level-choice="${esc(value)}" aria-pressed="${value === bookFilter.level}">${esc(levelLabel(value))}</button>`
    ).join("");
    const subjectLabel = value => value === "all" ? "Semua" : value;
    const subjectOptions = ["all", ...subjects].map(value =>
      `<button type="button" data-subject-choice="${esc(value)}" aria-pressed="${value === bookFilter.subject}" style="--dot:${bookColor(value)}">${esc(subjectLabel(value))}</button>`
    ).join("");
    holder.innerHTML = `
      <div class="lib-toolbar">
        <div class="lib-stage-field">
          <div class="lib-stage-row">
            <button type="button" id="libLevelToggle" aria-expanded="false" aria-controls="libLevelChoices" aria-label="Filter jenjang: ${esc(levelLabel(bookFilter.level))}">Jenjang</button>
            <div id="libLevelChoices" role="group" aria-label="Pilihan jenjang" hidden>${levelButtons}</div>
          </div>
        </div>
        <details id="libSubjectPicker">
          <summary aria-label="Mata pelajaran: ${esc(subjectLabel(bookFilter.subject))}">Mata pelajaran
            <svg class="shelf-mascot${shelfHasSat ? " is-seated" : ""}" viewBox="0 0 26 26" aria-hidden="true" focusable="false" shape-rendering="crispEdges">
              <g class="shelf-book">
                <g class="shelf-foot-left">
                  <path fill="var(--pet-leg, #cadfac)" d="M8 14h2v10H8z"/>
                  <path fill="var(--pet-shoe, #f4bd89)" d="M7 22h4v1h1v3H6v-3h1z"/>
                  <path fill="var(--pet-sole, #a76d4f)" d="M6 25h6v1H6z"/>
                </g>
                <g class="shelf-foot-right">
                  <path fill="var(--pet-leg, #cadfac)" d="M16 14h2v10h-2z"/>
                  <path fill="var(--pet-shoe, #f4bd89)" d="M15 22h4v1h1v3h-6v-3h1z"/>
                  <path fill="var(--pet-sole, #a76d4f)" d="M14 25h6v1h-6z"/>
                </g>
                <g class="shelf-book-body">
                  <path fill="var(--pet-paper, #e7f4d1)" d="M3 3h7V2h3v1h3V2h7v11h-8v2h-4v-2H3z"/>
                  <path fill="var(--preview-color, #b7d980)" d="M2 5h7v1h3v1h2V6h3V5h7v10h-8v1h-2v1h-2v-1h-2v-1H2z"/>
                  <path fill="var(--pet-spine, #729a62)" d="M2 5h2v8h6v1h2v2h-2v-1H2zm11 2h1v9h-1z"/>
                  <path fill="var(--pet-bookmark, #f4ac78)" d="M18 1h3v5l-1-1-2 1z"/>
                  <path class="shelf-book-eyes" fill="var(--pet-eye, #243628)" d="M6 8h2v3H6zm12 0h2v3h-2z"/>
                </g>
              </g>
            </svg>
          </summary>
          <div class="lib-subject-options" role="group" aria-label="Pilihan mata pelajaran">${subjectOptions}</div>
        </details>
      </div>
      <p id="libNoMatch" class="lib-nomatch" hidden>Belum ada buku untuk kombinasi ini. Coba pilih jenjang atau pelajaran lain.</p>`;

    applyBookFilters();
  }

  function applyBookFilters() {
    const holder = $("libFilters");
    previewShelfBook(null);
    let shown = 0;
    document.querySelectorAll("#libSources .lib-book").forEach((card) => {
      const ok = (bookFilter.level === "all" || card.dataset.level === bookFilter.level)
        && (bookFilter.subject === "all" || card.dataset.subject === bookFilter.subject);
      card.hidden = !ok;
      if (ok) shown += 1;
    });
    if (!holder) return;
    const none = $("libNoMatch");
    if (none) none.hidden = shown > 0;
  }

  function previewShelfBook(card) {
    const mascot = $("libFilters").querySelector(".shelf-mascot");
    if (!mascot) return;
    mascot.classList.toggle("subject-tinted", Boolean(card));
    mascot.style.setProperty("--preview-color", card?.style.getPropertyValue("--subject") || "");
  }

  const bookShelf = $("libSources");
  bookShelf.addEventListener("pointerover", event => {
    if (event.pointerType === "touch") return;
    const card = event.target.closest(".lib-book");
    if (card && !card.contains(event.relatedTarget)) previewShelfBook(card);
  });
  bookShelf.addEventListener("pointerout", event => {
    if (event.pointerType !== "touch" && !event.relatedTarget?.closest?.(".lib-book")) previewShelfBook(null);
  });
  bookShelf.addEventListener("focusin", event => previewShelfBook(event.target.closest(".lib-book")));
  bookShelf.addEventListener("focusout", event => {
    if (!event.relatedTarget?.closest?.(".lib-book")) previewShelfBook(null);
  });

  async function loadSources() {
    const box = $("libSources");
    const size = $("libShelfSize");
    try {
      const res = await fetch("/api/library/books");
      const data = await res.json();
      const books = data.books || [];
      const others = data.others || [];
      const subjects = new Set(books.map(book => book.subject).filter(Boolean));
      size.textContent = [books.length && `${books.length} buku`, subjects.size && `${subjects.size} mata pelajaran`,
        others.length && `${others.length} dokumen lain`].filter(Boolean).join(" · ");
      size.hidden = !size.textContent;
      if (!books.length && !others.length) {
        box.className = "empty-state";
        box.textContent = "Belum ada sumber. Upload PDF/DOCX/PPTX/HTML/TXT/MD.";
        return;
      }
      box.className = "";
      const bookCards = books.map((b) => `
        <article class="lib-book" style="--subject:${bookColor(b.subject)}" data-book="${esc(b.file)}" data-level="${levelBucket(b.level)}" data-subject="${esc(b.subject || "")}">
          <div class="lib-book-head">
            <span class="lib-book-cover">
              ${b.cover ? `<img src="${esc(b.cover)}" alt="Cover ${esc(b.title)}" loading="lazy">` : `<span class="lib-book-nocover">PDF</span>`}
            </span>
            <span class="lib-book-meta">
              <span class="lib-book-badges"><b>PDF</b>${b.level ? `<i>${esc(b.level)}</i>` : ""}</span>
              <strong>${esc(b.title)}</strong>
            </span>
          </div>
          <div class="lib-book-actions">
            <button class="lib-read" type="button" data-file="${esc(b.file)}" data-page="1" data-title="${esc(b.title)}">Baca buku</button>
            <button class="lib-book-chevron" type="button" aria-haspopup="dialog" aria-controls="libContents">Daftar isi</button>
          </div>
          <template class="lib-book-contents">
            ${(b.babs || []).map((x) => {
              const title = babTitle(x.title);
              const meta = x.page_start ? `Hal. ${x.page_start}${x.page_end && x.page_end !== x.page_start ? "–" + x.page_end : ""}` : `${x.chunk_count} bagian`;
              return b.pdf_ready
                ? `<button type="button" class="lib-src lib-chapter" data-file="${esc(b.file)}" data-page="${x.page_start || x.pdf_page || 1}" data-title="${esc(title)}"><span class="lib-src-info"><strong>${esc(title)}</strong><span class="meta">${meta}</span></span><span class="lib-src-go" aria-hidden="true">→</span></button>`
                : `<div class="lib-src"><div class="lib-src-info"><strong>${esc(title)}</strong><div class="meta">${meta}</div></div></div>`;
            }).join("") || "<p>Daftar isi belum tersedia.</p>"}
          </template>
        </article>`).join("");
      const otherCards = others.map((s) => `
        <div class="lib-src">
          <div class="lib-src-info"><strong>${esc(s.title)}</strong><div class="meta">${esc(s.mime_type)} · ${s.chunk_count} bagian · ${Number(s.char_count).toLocaleString()} karakter</div></div>
          <button class="lib-del" data-id="${s.id}" title="Hapus sumber">✕</button>
        </div>`).join("");
      box.innerHTML = (bookCards ? `<div class="lib-book-grid">${bookCards}</div>` : "") + (otherCards ? `<p class="lib-others-label">Dokumen lain</p>${otherCards}` : "");
      buildBookFilters(books);
    } catch (e) {
      size.hidden = true;
      box.textContent = "Gagal memuat sumber.";
    }
  }

  $("libUploadBtn").addEventListener("click", () => $("libFile").click());
  $("libFile").addEventListener("change", async (ev) => {
    const file = ev.target.files[0];
    if (!file) return;
    const status = $("freeUploadStatus");
    const button = $("libUploadBtn");
    button.disabled = true;
    status.classList.remove("error");
    status.textContent = `Mengunggah dan mengindeks "${file.name}"…`;
    const fd = new FormData();
    fd.append("file", file);
    try {
      const res = await fetch("/api/library/sources", { method: "POST", body: fd });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Unggahan gagal");
      status.textContent = `"${data.source.title}" sudah tersedia di tab Buku dan bisa ditanyakan ke tutor.`;
      loadSources();
    } catch (e) {
      status.classList.add("error");
      status.textContent = "Gagal mengunggah dokumen: " + e.message;
    } finally {
      button.disabled = false;
      ev.target.value = "";
    }
  });

  const contentsDialog = $("libContents");
  contentsDialog.querySelector(".modal-close").addEventListener("click", () => contentsDialog.close());
  contentsDialog.addEventListener("click", event => {
    if (event.target === contentsDialog) contentsDialog.close();
  });

  document.addEventListener("click", async (ev) => {
    const chapter = ev.target.closest(".lib-chapter");
    if (chapter) {
      if (contentsDialog.open) contentsDialog.close();
      openReader(chapter.dataset.file, chapter.dataset.page || "1", chapter.dataset.title || "Buku");
      return;
    }
    const read = ev.target.closest(".lib-read");
    if (read) {
      openReader(read.dataset.file, read.dataset.page || "1", read.dataset.title || "Buku");
      return;
    }
    const contentsButton = ev.target.closest(".lib-book-chevron");
    if (contentsButton) {
      const card = contentsButton.closest(".lib-book");
      $("libContentsBook").textContent = card.querySelector(".lib-book-meta strong").textContent;
      const cover = $("libContentsCover");
      const source = card.querySelector(".lib-book-cover img");
      cover.hidden = !source;
      if (source) cover.src = source.src;
      else cover.removeAttribute("src");
      $("libContentsSubject").textContent = card.dataset.subject;
      contentsDialog.style.setProperty("--book-accent", card.style.getPropertyValue("--subject"));
      const list = $("libContentsList");
      list.replaceChildren(card.querySelector("template.lib-book-contents").content.cloneNode(true));
      contentsDialog.showModal();
      list.scrollTop = 0;
      return;
    }
    const del = ev.target.closest(".lib-del");
    if (del) {
      if (!confirm("Hapus dokumen ini dari sumber belajar? Tindakan ini tidak bisa dibatalkan.")) return;
      try { await fetch(`/api/library/sources/${del.dataset.id}`, { method: "DELETE" }); } catch (e) {}
      loadSources();
    }
    const gen = ev.target.closest("[data-gen]");
    if (gen) runGenerate(gen.dataset.gen);
  });

  const shelfReaction = $("shelfReaction");
  let reactionTimer;
  let shelfHasSat = false;
  let previousFilter = null;
  let alternatingPresses = 0;
  let fallingBook = null;

  function endShelfReaction() {
    clearTimeout(reactionTimer);
    fallingBook?.getAnimations().forEach(animation => animation.cancel());
    fallingBook?.remove();
    fallingBook = null;
    previousFilter = null;
    alternatingPresses = 0;
    shelfReaction.hidden = true;
    shelfReaction.firstElementChild.replaceChildren();
    $("libFilters").querySelector(".in-flight")?.classList.remove("in-flight");
  }

  async function pressShelfFilter(filter) {
    if (fallingBook || !shelfReaction.hidden) return;
    alternatingPresses = filter === previousFilter ? 1 : alternatingPresses + 1;
    previousFilter = filter;
    if (alternatingPresses < 3) return;

    const mascot = $("libFilters").querySelector(".shelf-mascot");
    const start = mascot.getBoundingClientRect();
    const button = filter.getBoundingClientRect();
    const direction = button.left + button.width / 2 < start.left ? -1 : 1;
    const left = Math.max(12, Math.min(innerWidth - start.width - 12,
      button.left + button.width / 2 + direction * 28 - start.width / 2));
    const dx = left - start.left;
    const dy = Math.min(button.bottom + 8, innerHeight - start.height - 12) - start.top;
    const actor = mascot.cloneNode(true);
    actor.setAttribute("class", "shelf-falling-book");
    Object.assign(actor.style, { left: start.left + "px", top: start.top + "px" });
    document.body.append(actor);
    fallingBook = actor;
    shelfHasSat = true;
    mascot.classList.add("is-seated", "in-flight");

    const reduced = matchMedia("(prefers-reduced-motion: reduce)").matches;
    const pose = (x, y, angle) => `translate(${x}px, ${y}px) rotate(${angle * direction}deg)`;
    const landed = pose(dx, dy, 79);
    const frames = reduced ? [{ transform: landed }, { transform: landed }] : [
      { transform: pose(0, 0, 0), offset: 0, easing: "ease-out" },
      { transform: pose(dx * .48, -Math.min(52, Math.max(8, start.top - 18)), 25), offset: .34, easing: "ease-in" },
      { transform: pose(dx, dy, 86), offset: .70, easing: "ease-out" },
      { transform: landed, offset: .79 },
      { transform: landed, offset: 1 }
    ];
    const flight = actor.animate(frames, { duration: reduced ? 350 : 1350, fill: "forwards" });
    try { await flight.finished; } catch (error) {
      if (error.name === "AbortError") return;
      throw error;
    }
    if (fallingBook !== actor) return;
    actor.remove();
    const portrait = mascot.cloneNode(true);
    portrait.setAttribute("class", "shelf-reaction-book");
    shelfReaction.firstElementChild.replaceChildren(portrait);
    shelfReaction.hidden = false;
    reactionTimer = setTimeout(endShelfReaction, 2600);
  }

  $("libFilters").addEventListener("animationend", event => {
    if (event.animationName === "shelf-sit") {
      shelfHasSat = true;
      event.target.closest(".shelf-mascot").classList.add("is-seated");
    }
  });
  shelfReaction.addEventListener("pointerdown", event => {
    event.preventDefault();
    endShelfReaction();
  });
  document.addEventListener("keydown", event => {
    if (!shelfReaction.hidden) endShelfReaction();
  }, true);
  new MutationObserver(() => {
    if (!$("view-library").classList.contains("active")) endShelfReaction();
  }).observe($("view-library"), { attributes: true, attributeFilter: ["class"] });

  function setLevelChoicesOpen(open) {
    const toggle = $("libLevelToggle");
    toggle.setAttribute("aria-expanded", String(open));
    $("libLevelChoices").hidden = !open;
    if (open) $("libLevelChoices").querySelector('[aria-pressed="true"]')?.focus();
    else toggle.focus();
  }

  $("libFilters").addEventListener("click", event => {
    if (event.target.closest("#libLevelToggle")) {
      setLevelChoicesOpen($("libLevelChoices").hidden);
      pressShelfFilter($("libLevelToggle"));
      return;
    }
    const choice = event.target.closest("[data-level-choice]");
    if (!choice) return;
    bookFilter.level = choice.dataset.levelChoice;
    $("libLevelToggle").setAttribute("aria-label", `Filter jenjang: ${choice.textContent}`);
    for (const button of $("libLevelChoices").children) button.setAttribute("aria-pressed", String(button === choice));
    applyBookFilters();
    setLevelChoicesOpen(false);
  });

  $("libFilters").addEventListener("keydown", event => {
    if (event.key === "Escape" && event.target.closest(".lib-stage-row") && !$("libLevelChoices").hidden) {
      event.preventDefault();
      setLevelChoicesOpen(false);
    }
  });

  function closeSubjectPicker(picker) {
    picker.open = false;
    picker.querySelector("summary").focus();
  }

  $("libFilters").addEventListener("click", event => {
    if (event.target.closest("#libSubjectPicker summary")) {
      pressShelfFilter(event.target.closest("summary"));
      return;
    }
    const choice = event.target.closest("[data-subject-choice]");
    if (!choice) return;
    bookFilter.subject = choice.dataset.subjectChoice;
    $("libSubjectPicker").querySelector("summary").setAttribute("aria-label", `Mata pelajaran: ${choice.textContent}`);
    for (const option of choice.parentElement.children) option.setAttribute("aria-pressed", String(option === choice));
    applyBookFilters();
    closeSubjectPicker($("libSubjectPicker"));
  });

  $("libFilters").addEventListener("keydown", event => {
    const picker = event.target.closest("#libSubjectPicker");
    if (!picker) return;
    if (event.key === "Escape" && picker.open) {
      event.preventDefault();
      closeSubjectPicker(picker);
    } else if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      if (!picker.open) pressShelfFilter(picker.querySelector("summary"));
      picker.open = true;
      const options = [...picker.querySelectorAll("[data-subject-choice]")];
      const index = options.indexOf(document.activeElement);
      const next = index === -1 ? picker.querySelector('[aria-pressed="true"]') :
        options[(index + (event.key === "ArrowDown" ? 1 : -1) + options.length) % options.length];
      next.focus();
    }
  });

  document.addEventListener("pointerdown", event => {
    if (shelfReaction.contains(event.target)) return;
    const picker = $("libSubjectPicker");
    if (picker?.open && !picker.contains(event.target)) picker.open = false;
  });
  $("libFilters").addEventListener("focusout", event => {
    const picker = event.target.closest("#libSubjectPicker");
    if (picker?.open && event.relatedTarget && !picker.contains(event.relatedTarget)) picker.open = false;
  });

  $("libAskBtn").addEventListener("click", ask);
  $("libQuestion").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); ask(); }
  });

  async function ask() {
    const question = $("libQuestion").value.trim();
    if (!question) return;
    $("libAnswer").textContent = "Mencari bagian relevan & menjawab…";
    $("libCitations").textContent = "";
    try {
      const res = await fetch("/api/library/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ question }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Gagal");
      $("libAnswer").textContent = data.answer;
      renderCitations(data.citations, data.provider);
    } catch (e) {
      $("libAnswer").textContent = "Error: " + e.message;
    }
  }

  async function runGenerate(kind) {
    const question = $("libQuestion").value.trim();
    $("libAnswer").textContent = "Menyusun artefak dari sumber… (bisa ~30-60 detik)";
    $("libCitations").textContent = "";
    try {
      const res = await fetch("/api/library/generate", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ kind, question: question || undefined }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Gagal");
      $("libAnswer").innerHTML = renderGen(data);
      renderCitations(data.citations, data.provider);
    } catch (e) {
      $("libAnswer").textContent = "Error: " + e.message;
    }
  }

  function renderCitations(cits, provider) {
    if (!cits || !cits.length) {
      $("libCitations").textContent = provider && provider !== "none" ? `Diproses: ${provider}` : "";
      return;
    }
    $("libCitations").innerHTML =
      "<b>Kutipan:</b><br>" +
      cits.map((c) => `[${c.n}] ${esc(c.source_title)}${c.page_start ? ` · hal. ${c.page_start}` : ""} — "${esc(c.snippet)}…"`).join("<br>") +
      (provider ? `<br><small>Diproses: ${esc(provider)}</small>` : "");
  }

  function renderGen(data) {
    const c = data.content || {};
    let html = `<h3>${esc(c.title || data.label || data.kind)}</h3>`;
    if (c.summary) html += `<p>${esc(c.summary)}</p>`;
    if (c.key_concepts && c.key_concepts.length) {
      html += "<h4>Konsep kunci</h4><ul>" + c.key_concepts.map((k) => `<li><b>${esc(k.concept)}</b> — ${esc(k.explanation)}</li>`).join("") + "</ul>";
    }
    if (c.study_steps && c.study_steps.length) {
      html += "<h4>Langkah belajar</h4><ol>" + c.study_steps.map((s) => `<li>${esc(s)}</li>`).join("") + "</ol>";
    }
    if (c.review_questions && c.review_questions.length) {
      html += "<h4>Soal ulasan</h4><ol>" + c.review_questions.map((q) => `<li><b>${esc(q.question)}</b><br>${esc(q.answer)}</li>`).join("") + "</ol>";
    }
    if (c.questions && data.kind === "faq") {
      html += "<ul>" + c.questions.map((q) => `<li><b>${esc(q.q)}</b><br>${esc(q.a)}</li>`).join("") + "</ul>";
    }
    if (c.questions && data.kind === "quiz") {
      html += "<ol>" + c.questions.map((q) => {
        const opts = (q.options || []).map((o, oi) => `<li>${oi === q.answer_index ? "✔ " : ""}${esc(o)}</li>`).join("");
        return `<li><b>${esc(q.question)}</b><ul>${opts}</ul><small>${esc(q.explanation || "")}</small></li>`;
      }).join("") + "</ol>";
    }
    if (c.key_points && c.key_points.length) {
      html += "<h4>Poin penting</h4><ul>" + c.key_points.map((p) => `<li>${esc(p)}</li>`).join("") + "</ul>";
    }
    if (c.takeaways && c.takeaways.length) {
      html += "<h4>Kesimpulan</h4><ul>" + c.takeaways.map((p) => `<li>${esc(p)}</li>`).join("") + "</ul>";
    }
    if (c.events && c.events.length) {
      html += "<h4>Garis waktu</h4><ul>" + c.events.map((e) => `<li><b>${esc(e.when)}</b> — ${esc(e.what)}${e.source_n ? ` [${e.source_n}]` : ""}</li>`).join("") + "</ul>";
    }
    if (!html.includes("<h4>") && !html.includes("<ul>") && !html.includes("<ol>")) {
      html += `<p>${esc(JSON.stringify(c))}</p>`;
    }
    return html;
  }

  loadSources();
})();
