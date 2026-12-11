const wait = milliseconds => new Promise(resolve => window.setTimeout(resolve, milliseconds));

const api = async (path, options = {}) => {
  const method = String(options.method || "GET").toUpperCase();
  const maxAttempts = method === "GET" ? 4 : 1;
  let lastError = null;

  for (let attempt = 0; attempt < maxAttempts; attempt += 1) {
    try {
      const response = await fetch(path, {
        headers: options.body instanceof FormData ? {} : { "Content-Type": "application/json", ...(options.headers || {}) },
        ...options,
      });
      if (!response.ok) {
        let message = `Terjadi masalah (${response.status})`;
        try { message = (await response.json()).detail || message; } catch (_) {}
        const error = new Error(message);
        error.retryable = [502, 503, 504].includes(response.status);
        throw error;
      }
      return await response.json();
    } catch (error) {
      lastError = error;
      const retryable = error.retryable !== false;
      if (!retryable || attempt === maxAttempts - 1) break;
      await wait(450 * (2 ** attempt));
    }
  }

  throw lastError || new Error("Server belum siap");
};

const state = {
  health: null,
  profile: null,
  dashboard: null,
  subjects: [],
  topics: [],
  due: [],
  assistantHistory: [],
  assistantFile: null,
  assistantBusy: false,
  lastAssistantMessageId: null,
  desktopStatus: null,
  desktopApp: "desktop",
  desktopQuality: "maximum",
  desktopBusy: false,
  desktopPlan: null,
  desktopHistory: [],
  desktopJob: null,
  desktopJobTimer: null,
  videoStatus: null,
  videoJob: null,
  videoProject: null,
  videoJobTimer: null,
  currentView: "dashboard",
  subjectFilter: "all",
  topicLevel: "all",
  topicGrade: "all",
  currentTopic: null,
  currentQuestion: null,
  learningRoom: null,
  learningCheckpoint: null,
  learningSubchapterIndex: 0,
  learningVideoCache: {},
  currentNoteId: null,
  sessionId: null,
  attemptId: null,
  hintLevel: 0,
  imageFile: null,
  mode: "practice",
  profilePhotoFile: null,
  profilePhotoPreviewUrl: null,
  profilePhotoZoom: 1,
  profilePhotoPositionX: 0,
  profilePhotoPositionY: 0,
  profilePhotoEditorOpen: false,
  dataLoading: true,
  dataError: null,
};

let dataRecoveryTimer = null;

const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];
const clamp = (value, min = 0, max = 1) => Math.min(max, Math.max(min, Number(value) || 0));
const percent = value => `${Math.round(clamp(value) * 100)}%`;
const escapeHtml = value => String(value ?? "").replace(/[&<>'"]/g, char => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", "'": "&#39;", '"': "&quot;" })[char]);
const curriculumLevels = [
  { id: "SD", index: "01", title: "Sekolah Dasar", description: "Bangun fondasi bilangan, operasi, bentuk, data, dan cara berpikir ilmiah." },
  { id: "SMP", index: "02", title: "Sekolah Menengah Pertama", description: "Hubungkan konsep dasar dengan aljabar, pengukuran, materi, dan eksperimen." },
  { id: "SMA", index: "03", title: "Sekolah Menengah Atas", description: "Dalami matematika, fisika, dan kimia untuk penalaran tingkat lanjut." },
];
const curriculumGrades = [
  ...[1, 2, 3, 4, 5, 6].map(grade => ({ grade, level: "SD" })),
  ...[7, 8, 9].map(grade => ({ grade, level: "SMP" })),
  ...[10, 11, 12].map(grade => ({ grade, level: "SMA" })),
];

// Jenjang dihitung dari kelas (1–6 SD, 7–9 SMP, 10–12 SMA). Label buku seperti "SMP/MTS", "SMA/SMK", atau "SMK"
// tidak cocok dengan pilihan SD/SMP/SMA, sehingga dulu babnya tidak pernah tampil di Kurikulum.
function topicBelongsToLevel(topic, level) {
  const grade = Number(topic.grade || 0);
  const label = String(topic.level || "").toUpperCase();
  const own = grade > 0 ? levelForGrade(grade) : /SMA|SMK/.test(label) ? "SMA" : /SMP|MTS/.test(label) ? "SMP" : /SD/.test(label) ? "SD" : label;
  return own === String(level || "").toUpperCase();
}

function topicBelongsToGrade(topic, grade) {
  return Number(topic.grade || 0) === Number(grade || 0);
}

function levelForGrade(grade) {
  const value = Number(grade);
  return value <= 6 ? "SD" : value <= 9 ? "SMP" : "SMA";
}

function renderNoteMarkdown(markdown) {
  const inline = value => escapeHtml(value)
    .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
    .replace(/`(.+?)`/g, "<code>$1</code>");
  const output = [];
  let list = null;
  const closeList = () => {
    if (list) output.push(`</${list}>`);
    list = null;
  };
  String(markdown || "").split(/\r?\n/).forEach(rawLine => {
    const line = rawLine.trim();
    if (!line) { closeList(); return; }
    const heading = line.match(/^(#{1,3})\s+(.+)$/);
    if (heading) {
      closeList();
      const level = heading[1].length;
      output.push(`<h${level}>${inline(heading[2])}</h${level}>`);
      return;
    }
    if (line.startsWith("> ")) {
      closeList(); output.push(`<blockquote>${inline(line.slice(2))}</blockquote>`); return;
    }
    const unordered = line.match(/^-\s+(.+)$/);
    const ordered = line.match(/^\d+\.\s+(.+)$/);
    if (unordered || ordered) {
      const wanted = unordered ? "ul" : "ol";
      if (list !== wanted) { closeList(); list = wanted; output.push(`<${list}>`); }
      output.push(`<li>${inline((unordered || ordered)[1])}</li>`);
      return;
    }
    closeList(); output.push(`<p>${inline(line)}</p>`);
  });
  closeList();
  return output.join("");
}

function showCompleteNote(result) {
  if (!result?.note) return;
  state.currentNoteId = result.note.id;
  $("#noteTitle").textContent = result.note.title;
  $("#noteContent").innerHTML = renderNoteMarkdown(result.note.content);
  $("#noteDownload").href = result.download_url || "#";
  $("#noteDialog").showModal();
}

function downloadNoteOutput() {
  if (!state.currentNoteId) return showToast("Catatan belum tersedia.");
  const format = $("#noteExportFormat").value;
  window.location.href = `/api/notes/${state.currentNoteId}/export?format=${encodeURIComponent(format)}`;
}

function showToast(message, celebrate = false) {
  const toast = $("#toast");
  toast.textContent = message;
  if (celebrate) {
    const check = document.createElement("span");
    check.className = "toast-check";
    check.setAttribute("aria-hidden", "true");
    check.textContent = "✓";
    toast.prepend(check);
  }
  toast.classList.add("show");
  clearTimeout(showToast.timer);
  showToast.timer = setTimeout(() => toast.classList.remove("show"), 3200);
}

function profileInitials(name) {
  const parts = String(name || "Bro").trim().split(/\s+/).filter(Boolean);
  return (parts.length > 1 ? `${parts[0][0]}${parts.at(-1)[0]}` : parts[0]?.slice(0, 2) || "BR").toUpperCase();
}

function renderProfileImage(element, profile, previewUrl = null, zoom = 1, positionX = 0, positionY = 0) {
  if (!element) return;
  element.replaceChildren();
  const imageUrl = previewUrl || profile?.avatar_url;
  if (!imageUrl) {
    element.textContent = profileInitials(profile?.display_name);
    return;
  }
  const image = document.createElement("img");
  image.src = imageUrl;
  image.alt = "";
  image.style.transform = `translate(${clamp(positionX, -100, 100)}%, ${clamp(positionY, -100, 100)}%) scale(${clamp(zoom, .5, 4)})`;
  image.addEventListener("error", () => {
    element.replaceChildren();
    element.textContent = profileInitials(profile?.display_name);
  }, { once: true });
  element.append(image);
}

function renderProfileIdentity() {
  if (!state.profile) return;
  $("#profileName").textContent = state.profile.display_name;
  $("#accountName").textContent = state.profile.display_name;
  $("#profileGoal").textContent = state.profile.daily_goal_minutes;
  $("#profileNameInput").value = state.profile.display_name;
  $("#profileGoalInput").value = state.profile.daily_goal_minutes;
  renderProfileImage($("#profileAvatar"), state.profile, null, state.profile.avatar_zoom || 1, state.profile.avatar_position_x || 0, state.profile.avatar_position_y || 0);
  renderProfileImage($("#appAvatar"), state.profile, null, state.profile.avatar_zoom || 1, state.profile.avatar_position_x || 0, state.profile.avatar_position_y || 0);
  renderDailyTarget();
  renderProfileImage($("#profilePhotoPreview"), state.profile, state.profilePhotoPreviewUrl, state.profilePhotoZoom, state.profilePhotoPositionX, state.profilePhotoPositionY);
  $("#profilePhotoRemove").classList.toggle("hidden", !state.profile.avatar_url || Boolean(state.profilePhotoFile));
  updateProfileCropEditor();
}

function profilePhotoSource() {
  return state.profilePhotoPreviewUrl || state.profile?.avatar_url || "";
}

function updateProfileCropEditor() {
  const editor = $("#profilePhotoCropEditor");
  const image = $("#profilePhotoCropImage");
  const source = profilePhotoSource();
  editor.classList.toggle("hidden", !state.profilePhotoEditorOpen || !source);
  if (!source) {
    image.removeAttribute("src");
    return;
  }
  if (image.src !== new URL(source, location.href).href) image.src = source;
  image.style.transform = `translate(${clamp(state.profilePhotoPositionX, -100, 100)}%, ${clamp(state.profilePhotoPositionY, -100, 100)}%) scale(${clamp(state.profilePhotoZoom, .5, 4)})`;
}

function adjustProfilePhotoZoom(delta) {
  state.profilePhotoZoom = clamp(state.profilePhotoZoom + delta, .5, 4);
  updateProfileCropEditor();
  renderProfileImage($("#profilePhotoPreview"), state.profile, state.profilePhotoPreviewUrl, state.profilePhotoZoom, state.profilePhotoPositionX, state.profilePhotoPositionY);
}

function resetProfilePhotoDraft() {
  state.profilePhotoFile = null;
  if (state.profilePhotoPreviewUrl) URL.revokeObjectURL(state.profilePhotoPreviewUrl);
  state.profilePhotoPreviewUrl = null;
  state.profilePhotoZoom = Number(state.profile?.avatar_zoom || 1);
  state.profilePhotoPositionX = Number(state.profile?.avatar_position_x || 0);
  state.profilePhotoPositionY = Number(state.profile?.avatar_position_y || 0);
  state.profilePhotoEditorOpen = false;
  $("#profilePhotoInput").value = "";
}

function setView(name) {
  state.currentView = name;
  $$(".view").forEach(view => view.classList.toggle("active", view.id === `view-${name}`));
  const navTarget = { "free-study": "library", learn: "curriculum", practice: "curriculum" }[name] || name;
  $$(".nav-item").forEach(item => {
    const current = item.dataset.view === navTarget;
    item.classList.toggle("active", current);
    if (current) item.setAttribute("aria-current", "page");
    else item.removeAttribute("aria-current");
  });
  $$(".seg-tab").forEach(tab => tab.classList.toggle("active", tab.dataset.view === name));
  $(".sidebar").classList.remove("open");
  $("#assistantToggle").classList.toggle("hidden", name === "desktop");
  if (name === "desktop") closeAssistant();
  window.scrollTo({ top: 0, behavior: "smooth" });
  history.replaceState(null, "", `#${name}`);
  updateAssistantContext();
}

// One palette for lesson covers, curriculum chapters, book labels and diagnostics.
const subjectPalette = new Map([
  ["math", "#bdace8"],
  ["physics", "#86b8e6"],
  ["chemistry", "#72c8bc"],
  ["ipa", "#a6c985"],
  ["bahasa_indonesia", "#e8b877"],
  ["bahasa_inggris", "#eaa297"],
]);

function subjectColor(slug, fallback) {
  return subjectPalette.get(slug) || (/^#[a-f0-9]{6}$/i.test(fallback) ? fallback : "#c7d2be");
}


async function loadAll() {
  state.dataLoading = true;
  state.dataError = null;
  renderTopics();
  try {
    [state.health, state.profile, state.dashboard, state.subjects, state.topics, state.due, state.assistantHistory, state.desktopStatus, state.videoStatus] = await Promise.all([
      api("/api/health"), api("/api/profile"), api("/api/dashboard"), api("/api/subjects"), api("/api/topics"), api("/api/reviews/due"),
      api("/api/assistant/history"), api("/api/desktop/status").catch(() => null), api("/api/video/status"),
    ]);
    state.dataLoading = false;
    if (dataRecoveryTimer) window.clearTimeout(dataRecoveryTimer);
    dataRecoveryTimer = null;
    renderApp();
    if (initialHash === "learn" && state.dashboard.learning_checkpoint) {
      await openLearning(Number(state.dashboard.learning_checkpoint.topic_id));
    } else if (initialHash === "practice" && state.dashboard.active_session) {
      await resumePractice(Number(state.dashboard.active_session.id));
    }
  } catch (error) {
    state.dataLoading = false;
    state.dataError = error.message;
    showToast(error.message);
    $("#nextSessionContent").classList.remove("skeleton-block");
    $("#nextSessionContent").innerHTML = `<h2>Server belum siap</h2><p>${escapeHtml(error.message)}</p>`;
    renderTopics();
    if (!dataRecoveryTimer) {
      dataRecoveryTimer = window.setTimeout(() => {
        dataRecoveryTimer = null;
        loadAll();
      }, 3000);
    }
  }
}

function renderApp() {
  const now = new Intl.DateTimeFormat("id-ID", { weekday: "long", day: "numeric", month: "long" }).format(new Date());
  $("#todayLabel").textContent = now;
  renderProfileIdentity();
  const validatorCount = Object.values(state.health.validators || {}).filter(item => item.enabled).length;
  const providerLabel = state.health.ai_provider === "ollama"
    ? `Qwen lokal (${state.health.ai_model})`
    : state.health.ai_provider === "deepseek"
      ? "DeepSeek cloud fallback"
      : state.health.ai_provider === "minimax"
        ? "MiniMax M3 cloud fallback"
        : "AI";
  const apiProvider = { ollama: "Ollama", deepseek: "DeepSeek", minimax: "MiniMax" }[state.health.ai_provider] || "AI";
  $("#aiStatus").textContent = state.health.ai_enabled ? apiProvider : "AI offline";
  $("#systemPill").title = state.health.ai_enabled
    ? `${providerLabel} + ${validatorCount} validator aktif`
    : `${validatorCount} validator aktif. AI offline.`;
  renderLibraryStatus(state.health);
  $("#aiDot").classList.toggle("online", state.health.ai_enabled);
  renderDashboard();
  renderSubjects();
  renderFilters();
  renderTopics();
  renderReviews();
  renderProgress();
  renderAssistant();
  renderDesktopAgent();
}

const DESKTOP_HISTORY_KEY = "julco.desktop.plans.v1";

function loadDesktopHistory() {
  try {
    const parsed = JSON.parse(localStorage.getItem(DESKTOP_HISTORY_KEY) || "[]");
    state.desktopHistory = Array.isArray(parsed) ? parsed.slice(0, 12) : [];
  } catch (_) {
    state.desktopHistory = [];
  }
}

function saveDesktopHistory(plan) {
  state.desktopHistory = [plan, ...state.desktopHistory.filter(item => item.plan_id !== plan.plan_id)].slice(0, 12);
  localStorage.setItem(DESKTOP_HISTORY_KEY, JSON.stringify(state.desktopHistory));
  renderDesktopHistory();
}

function desktopProviderLabel(provider = {}) {
  if (provider.name === "minimax") return "MINIMAX M3 · OFFICE";
  if (provider.name === "deepseek") return "DEEPSEEK V4 PRO";
  if (provider.name === "ollama") return `${provider.model || "Qwen"} · lokal`;
  return String(provider.model || "AI ROUTER").toUpperCase();
}

function selectDesktopApp(app) {
  state.desktopApp = app;
  $$("[data-desktop-app]").forEach(button => {
    const active = button.dataset.desktopApp === app;
    button.classList.toggle("active", active);
    button.setAttribute("aria-checked", String(active));
  });
  const selected = document.querySelector(`[data-desktop-app="${CSS.escape(app)}"] strong`)?.textContent || "Seluruh Desktop";
  const quality = document.querySelector('input[name="desktopQuality"]:checked')?.value || "maximum";
  const qualityLabel = quality === "maximum" ? "Maksimal" : quality === "balanced" ? "Seimbang" : "Cepat";
  const selectedLabel = $("#desktopSelectedApp");
  if (selectedLabel) selectedLabel.textContent = `${selected} · ${qualityLabel}`;
  if (app === "video") {
    const studio = $("#videoStudio");
    if (studio) studio.open = true;
  }
}

function renderDesktopAgent() {
  const status = state.desktopStatus;
  if (!status) return;
  const local = status.local_ai || {};
  $("#desktopModeLabel").textContent = status.mode === "execute" ? "Siap bekerja" : status.mode === "plan_only" ? "Siap menyusun" : "Offline";
  $("#desktopModeCopy").textContent = status.boundary;
  $("#desktopBoundary").textContent = `${status.scope || "Seluruh aplikasi Windows menjadi target setelah executor tersambung."} ${status.boundary}`;
  $("#desktopRuntime").textContent = local.model_available ? `${local.model} · siap` : local.service_online ? "Ollama online · model belum tersedia" : "Ollama offline";
  $("#desktopRuntimeDot").classList.toggle("online", Boolean(local.model_available));
  $("#desktopOfficeModel").textContent = status.models?.minimax_office_vision || "MiniMax M3";
  $("#desktopAuditModel").textContent = status.models?.deepseek_pro || "DeepSeek V4 Pro";
  $("#desktopExecutorState").textContent = status.executor_connected ? "Aktif" : "Belum tersambung";
  $("#desktopEmergencyStop").disabled = true;
  const videoReady = Boolean(state.videoStatus?.ready);
  $("#videoReadyBadge").textContent = videoReady ? "Siap · adaptif 1080p" : "Tool video belum lengkap";
  $("#videoReadyBadge").classList.toggle("ready", videoReady);
  $("#videoProjectSubmit").disabled = !videoReady;
  loadDesktopHistory();
  renderDesktopHistory();
  selectDesktopApp(state.desktopApp);
}

function fillDesktopList(selector, values, emptyLabel) {
  const list = $(selector);
  list.replaceChildren();
  const items = Array.isArray(values) && values.length ? values : [emptyLabel];
  items.forEach(value => {
    const item = document.createElement("li");
    item.textContent = value;
    list.appendChild(item);
  });
}

function renderDesktopPlan(plan, scroll = true) {
  if (!plan) return;
  state.desktopPlan = plan;
  $("#desktopPlanTitle").textContent = plan.title || "Rencana tugas";
  $("#desktopPlanSummary").textContent = plan.summary || "Rencana sudah disusun dan menunggu review.";
  const risk = String(plan.risk_level || "low").toLowerCase();
  const riskBadge = $("#desktopRiskBadge");
  riskBadge.textContent = `RISIKO ${risk === "high" ? "TINGGI" : risk === "medium" ? "SEDANG" : "RENDAH"}`;
  riskBadge.dataset.risk = risk;
  const reviewLabel = plan._review?.reviewer ? ` + ${String(plan._review.reviewer).toUpperCase()}` : "";
  $("#desktopProviderBadge").textContent = `${desktopProviderLabel(plan._provider || {})}${reviewLabel}`;
  fillDesktopList("#desktopPlanSteps", plan.steps, "Belum ada langkah.");
  fillDesktopList("#desktopPlanPermissions", plan.permissions, "Tidak ada izin sensitif yang terdeteksi pada tahap rencana.");
  fillDesktopList("#desktopPlanDeliverables", plan.deliverables, "Hasil akhir belum ditentukan.");
  const actions = Array.isArray(plan.execution_actions) ? plan.execution_actions : [];
  $("#desktopActionCount").textContent = `${actions.length} aksi`;
  $("#desktopExecutionActions").innerHTML = actions.length
    ? actions.map(action => `<li><strong>${escapeHtml(action.label || action.type)}</strong> <small>${escapeHtml(action.type || "")}${action.requires_confirmation ? " · perlu persetujuan" : ""}</small></li>`).join("")
    : "<li>Blueprint aksi belum tersedia.</li>";
  const contract = plan.task_contract || {};
  const families = Array.isArray(contract.families) ? contract.families.join(" → ") : String(plan.target_app || "desktop");
  const reviewers = Array.isArray(contract.reviewers) ? contract.reviewers.join(" + ") : "validasi output";
  $("#desktopExecutionPolicy").textContent = `Alur: ${families} · operator Qwen · reviewer ${reviewers}`;
  const validationErrors = Array.isArray(plan.execution_validation?.errors) ? plan.execution_validation.errors : [];
  $("#desktopExecutionError").textContent = [plan.execution_error, ...validationErrors].filter(Boolean).join(" ");
  $("#desktopEstimate").textContent = `Estimasi ${Number(plan.estimated_minutes || 0)} menit · ${String(plan.target_app || state.desktopApp).toUpperCase()} · ${String(plan.quality_mode || "maximum").toUpperCase()}`;
  const execute = $("#desktopExecuteButton");
  execute.disabled = !plan.can_execute;
  execute.textContent = plan.can_execute ? "Jalankan di Windows" : state.desktopStatus?.executor_connected ? "Blueprint belum siap" : "Executor belum aktif";
  $("#desktopPlanResult").classList.remove("hidden");
  if (scroll) $("#desktopPlanResult").scrollIntoView({ behavior: "smooth", block: "start" });
}

function renderDesktopHistory() {
  const container = $("#desktopHistory");
  if (!container) return;
  if (!state.desktopHistory.length) {
    container.innerHTML = `<div class="empty-state">Belum ada rencana desktop.</div>`;
    $("#desktopClearHistory").disabled = true;
    return;
  }
  $("#desktopClearHistory").disabled = false;
  container.innerHTML = state.desktopHistory.map(plan => {
    const created = plan.created_at ? new Date(plan.created_at).toLocaleString("id-ID", { dateStyle: "medium", timeStyle: "short" }) : "Baru saja";
    return `<button type="button" class="desktop-history-item" data-desktop-history="${escapeHtml(plan.plan_id || "")}">
      <span class="desktop-history-app">${escapeHtml(String(plan.target_app || "AI").slice(0, 2).toUpperCase())}</span>
      <span><strong>${escapeHtml(plan.title || "Rencana tugas")}</strong><small>${escapeHtml(created)} · ${escapeHtml(desktopProviderLabel(plan._provider || {}))}</small></span>
      <i>→</i>
    </button>`;
  }).join("");
}

async function requestDesktopPlan() {
  if (state.desktopBusy) return;
  const instruction = $("#desktopInstruction").value.trim();
  if (instruction.length < 3) return showToast("Jelaskan dulu hasil yang kamu mau.");
  state.desktopBusy = true;
  const button = $("#desktopPlanSubmit");
  button.disabled = true;
  button.querySelector("span").textContent = "Menyusun rencana kerja…";
  try {
    state.desktopQuality = document.querySelector('input[name="desktopQuality"]:checked')?.value || "maximum";
    const plan = await api("/api/desktop/plan", {
      method: "POST",
      body: JSON.stringify({
        instruction,
        target_app: state.desktopApp,
        workspace_hint: $("#desktopWorkspace").value.trim() || null,
        quality_mode: state.desktopQuality,
      }),
    });
    renderDesktopPlan(plan);
    saveDesktopHistory(plan);
    showToast("Rencana aman sudah siap direview.");
  } catch (error) {
    showToast(error.message);
  } finally {
    state.desktopBusy = false;
    button.disabled = false;
    button.querySelector("span").textContent = "Tinjau rencana kerja";
  }
}

function renderJobEvents(selector, events = []) {
  $(selector).innerHTML = events.slice(-24).reverse().map(event => `<p class="${escapeHtml(event.level || "info")}">${escapeHtml(event.message || "")}</p>`).join("");
}

async function pollDesktopJob(jobId) {
  if (state.desktopJobTimer) window.clearTimeout(state.desktopJobTimer);
  try {
    const job = await api(`/api/desktop/jobs/${encodeURIComponent(jobId)}`);
    state.desktopJob = job;
    $("#desktopEmergencyStop").disabled = !["queued", "running"].includes(job.status);
    $("#desktopJobPanel").classList.remove("hidden");
    $("#desktopJobTitle").textContent = job.title || "Menjalankan tugas";
    const progress = Math.round(clamp(job.progress) * 100);
    $("#desktopJobPercent").textContent = `${progress}%`;
    $("#desktopJobProgress").style.width = `${progress}%`;
    renderJobEvents("#desktopJobEvents", job.events || []);
    if (["queued", "running"].includes(job.status)) {
      state.desktopJobTimer = window.setTimeout(() => pollDesktopJob(jobId), 1800);
    } else {
      showToast(job.status === "completed" ? "Pekerjaan desktop selesai dan siap diperiksa." : `Pekerjaan berhenti: ${job.error || job.status}`);
    }
  } catch (error) {
    showToast(error.message);
  }
}

async function executeDesktopPlan() {
  const plan = state.desktopPlan;
  if (!plan?.can_execute || !Array.isArray(plan.execution_actions) || !plan.execution_actions.length) return;
  const sensitive = plan.execution_actions.filter(action => action.requires_confirmation);
  if (sensitive.length) {
    const labels = sensitive.map(action => `• ${action.label}`).join("\n");
    if (!window.confirm(`Aksi berikut membutuhkan persetujuan:\n\n${labels}\n\nLanjutkan?`)) return;
  }
  const button = $("#desktopExecuteButton");
  button.disabled = true;
  button.textContent = "Mengirim ke Windows…";
  try {
    const job = await api("/api/desktop/execute", {
      method: "POST",
      body: JSON.stringify({
        plan_id: plan.plan_id,
        title: plan.title,
        workspace_hint: plan.workspace_hint || null,
        actions: plan.execution_actions,
        approved_action_ids: sensitive.map(action => action.id),
      }),
    });
    state.desktopJob = job;
    await pollDesktopJob(job.job_id);
  } catch (error) {
    showToast(error.message);
  } finally {
    button.disabled = !plan.can_execute;
    button.textContent = "Jalankan di Windows";
  }
}

async function emergencyStopDesktop() {
  if (!window.confirm("Hentikan pekerjaan Desktop Agent yang sedang berjalan?")) return;
  try {
    await api("/api/desktop/emergency-stop", {
      method: "POST",
      body: JSON.stringify({ job_id: state.desktopJob?.job_id || state.videoJob?.job_id || null }),
    });
    showToast("Stop darurat sudah dikirim.");
  } catch (error) { showToast(error.message); }
}

function renderVideoJob(job) {
  state.videoJob = job;
  $("#desktopEmergencyStop").disabled = !["queued", "running"].includes(job.status);
  $("#videoJobPanel").classList.remove("hidden");
  const progress = Math.round(clamp(job.progress) * 100);
  $("#videoJobPercent").textContent = `${progress}%`;
  $("#videoJobProgress").style.width = `${progress}%`;
  const plan = job.plan || {};
  const adaptiveLabel = [plan.content_type, plan.output_aspect].filter(Boolean).join(" · ");
  $("#videoJobPhase").textContent = job.status === "completed" ? `Paket upload siap${adaptiveLabel ? ` · ${adaptiveLabel}` : ""}` : job.status === "failed" ? "Proses berhenti" : `Sedang mengedit dan memeriksa hasil${adaptiveLabel ? ` · ${adaptiveLabel}` : ""}`;
  renderJobEvents("#videoJobEvents", job.events || []);
  const projectId = job.project_id || state.videoProject?.project_id;
  $("#videoArtifacts").innerHTML = job.status === "completed"
    ? (job.artifacts || []).map(name => `<a href="/api/video/artifacts/${encodeURIComponent(projectId)}/${encodeURIComponent(name)}" download>${escapeHtml(name)}</a>`).join("")
    : "";
}

async function pollVideoJob(jobId) {
  if (state.videoJobTimer) window.clearTimeout(state.videoJobTimer);
  try {
    const job = await api(`/api/desktop/jobs/${encodeURIComponent(jobId)}`);
    renderVideoJob(job);
    if (["queued", "running"].includes(job.status)) {
      state.videoJobTimer = window.setTimeout(() => pollVideoJob(jobId), 3000);
    } else {
      showToast(job.status === "completed" ? "Video adaptif 1080p dan paket upload sudah siap." : `Pipeline video berhenti: ${job.error || job.status}`);
    }
  } catch (error) {
    showToast(error.message);
  }
}

async function createVideoProject(event) {
  event.preventDefault();
  const file = $("#videoSourceInput").files[0];
  if (!file) return showToast("Pilih footage terlebih dahulu.");
  const form = new FormData();
  form.append("file", file);
  form.append("style", $("#videoStyle").value);
  form.append("content_type", $("#videoContentType").value);
  form.append("aspect_ratio", $("#videoAspectRatio").value);
  form.append("target_minutes", $("#videoTargetMinutes").value);
  form.append("instruction", $("#videoInstruction").value.trim());
  const button = $("#videoProjectSubmit");
  button.disabled = true;
  button.querySelector("span").textContent = "Mengunggah footage…";
  try {
    const result = await api("/api/video/projects", { method: "POST", body: form });
    state.videoProject = result.project;
    renderVideoJob(result.job);
    showToast("Footage diterima. Pipeline video mulai bekerja.");
    await pollVideoJob(result.job.job_id);
  } catch (error) {
    showToast(error.message);
  } finally {
    button.disabled = !state.videoStatus?.ready;
    button.querySelector("span").textContent = "Mulai edit otomatis";
  }
}

function renderDashboard() {
  $("#streakStat").textContent = state.dashboard.streak_days;
  $("#masteryStat").textContent = percent(state.dashboard.average_mastery);
  $("#attemptStat").textContent = state.dashboard.attempts;
  $("#navDueCount").textContent = state.dashboard.due_count;
  $("#navDueCount").hidden = !Number(state.dashboard.due_count);
  const dueTotal = Number(state.dashboard.due_count) || 0;
  const bellDot = $("#appBellDot");
  if (bellDot) bellDot.hidden = !dueTotal;
  $("#appBell")?.setAttribute("aria-label", dueTotal ? `${dueTotal} materi perlu diulang. Buka Progres` : "Buka Progres");
  renderDailyTarget();
  $("#dueBadge").textContent = state.dashboard.due_count;
  $("#dueBadge").classList.toggle("is-zero", !Number(state.dashboard.due_count));

  const activeSession = state.dashboard.active_session;
  const lastSession = state.dashboard.last_session;
  const learningCheckpoint = state.dashboard.learning_checkpoint;
  const learningIsCurrent = learningCheckpoint?.updated_at && (
    !activeSession?.started_at || new Date(learningCheckpoint.updated_at) > new Date(activeSession.started_at)
  );
  const savedProgress = learningIsCurrent ? learningCheckpoint : activeSession || lastSession;
  const firstTopic = [...state.topics].filter(item => item.curriculum_role === "core").sort((a, b) => a.grade - b.grade || a.order_index - b.order_index)[0];
  const recommendation = savedProgress || state.due[0] || firstTopic || state.dashboard.next_topic;
  const hasStarted = Boolean(savedProgress || state.due.length || state.dashboard.started_topics);
  const headline = $("#dashboardHeadline");
  if (headline) {
    headline.textContent = hasStarted ? "Belajar hari ini" : "Mulai belajar";
  }
  const focus = $("#nextSessionContent");
  $("#nextSessionLabel").textContent = learningIsCurrent ? "Lanjutkan materi" : activeSession ? "Lanjutkan latihan" : lastSession ? "Terakhir dibuka" : "Sesi berikutnya";
  focus.classList.remove("skeleton-block");
  if (!recommendation) {
    delete $("#focusArt").dataset.subject;
    renderSceneContent($("#focusArt"), "");
    focus.closest(".focus-card").style.removeProperty("--subject");
    focus.innerHTML = `<h2>Kurikulum belum tersedia</h2><p>Tambahkan topik untuk memulai.</p>`;
  } else {
    const topic = state.topics.find(item => item.id === recommendation.topic_id) || recommendation;
    focus.closest(".focus-card").style.setProperty("--subject", subjectColor(topic.subject_slug, topic.color));
    $("#focusArt").dataset.subject = topic.subject_slug;
    renderSceneContent($("#focusArt"), topic.subject_slug === "math" ? "" : subjectScene(topic.subject_slug));
    const dueRecommendation = !savedProgress && state.due[0];
    const reason = learningIsCurrent ? ""
      : activeSession
        ? "Lanjut tepat dari latihan terakhir yang masih aktif."
        : lastSession
          ? "Buka kembali materinya sebelum memulai latihan baru."
          : dueRecommendation
            ? "Waktunya menguatkan ingatan sebelum lanjut."
            : "Mulai dari bab pertama kurikulum resmi.";
    const primaryAction = learningIsCurrent
      ? `data-open-learning="${topic.id}"`
      : activeSession
        ? `data-resume-session="${activeSession.id}"`
        : dueRecommendation
          ? `data-start-topic="${topic.id}" data-mode="review"`
          : `data-open-learning="${topic.id}"`;
    const primaryLabel = learningIsCurrent ? "Lanjutkan belajar" : activeSession ? "Lanjutkan latihan" : lastSession ? "Buka materinya" : dueRecommendation ? "Mulai review" : "Mulai belajar";
    $("#nextSessionLabel").textContent = [topic.subject_name, topic.grade ? `Kelas ${topic.grade}` : topic.level].filter(Boolean).join("  ·  ");
    focus.innerHTML = `
      <h2>${escapeHtml(topic.short_title || topic.title)}</h2>
      ${reason ? `<p>${escapeHtml(reason)}</p>` : ""}
      <div class="focus-actions">
        <button class="primary-button" ${primaryAction}>${primaryLabel} <span>→</span></button>
      </div>`;
  }

  const duePreview = $("#duePreview");
  if (!state.due.length) {
    duePreview.className = "empty-state";
    duePreview.textContent = state.dashboard.attempts ? "Tidak ada materi yang perlu diulang hari ini." : "Selesaikan latihan pertama untuk membuat jadwal review.";
  } else {
    duePreview.className = "";
    duePreview.innerHTML = state.due.slice(0, 4).map(item => `
      <div class="due-item" data-start-topic="${item.topic_id}" data-mode="review" style="--subject:${subjectColor(item.subject_slug, item.color)}">
        <i></i><div><strong>${escapeHtml(item.title)}</strong><small>${escapeHtml(item.subject_name)} · jatuh tempo</small></div><span>→</span>
      </div>`).join("");
  }
}

function renderLibraryStatus(health) {
  const pill = document.getElementById("libAiStatus");
  if (!pill) return;
  const models = health.ai_models || {};
  const validators = health.validators || {};
  const validatorNames = Object.keys(validators).filter((key) => validators[key] && validators[key].enabled);
  const local = [models.local, models.local_reasoning, models.local_ocr, models.local_video].filter(Boolean);
  const cloud = [models.deepseek_flash, models.deepseek_pro, models.minimax_office_vision].filter(Boolean);
  const parts = [];
  if (local.length) parts.push(local.map(formatModelName).join(" · "));
  if (cloud.length) parts.push(cloud.map(formatModelName).join(" · "));
  if (validatorNames.length) parts.push(validatorNames.map((name) => name[0].toUpperCase() + name.slice(1)).join(" + "));
  pill.textContent = parts.join(" · ") || "AI offline";
}

function formatModelName(id) {
  if (!id) return "";
  return String(id).replace(/^openbmb\//, "").replace(/^qwen3\.5:9b$/, "Qwen 9B").replace(/^deepseek-r1:8b$/, "R1 8B").replace(/^deepseek-v4-flash$/, "DS flash").replace(/^deepseek-v4-pro$/, "DS pro").replace(/^minimax-vision$/, "MiniMax M3").replace(/^glm-ocr$/, "GLM-OCR").replace(/^MiniMax-M3$/, "MiniMax M3");
}

function subjectMeta(subject) {
  const core = state.topics.filter(topic => topic.subject_slug === subject.slug && topic.curriculum_role === "core");
  if (!core.length) return "";
  const grades = core.map(topic => Number(topic.grade)).filter(Boolean);
  const range = grades.length ? ` · Kelas ${Math.min(...grades)}–${Math.max(...grades)}` : "";
  return `<p class="subject-meta">${core.length} bab${range}</p>`;
}

// Ilustrasi geometris per pelajaran. Digambar sendiri untuk JUL.CO; warna utama mengikuti warna pelajaran (currentColor).
const SUBJECT_ART = {
  math: `<path d="M18 122A84 84 0 0 1 102 38v84z" fill="currentColor"/><path d="M102 122h48l-48-62z" fill="#eef1e8"/><circle cx="66" cy="88" r="15" fill="#2b312c"/><rect x="108" y="16" width="36" height="36" rx="9" fill="#2b312c"/><path d="M126 25v18M117 34h18" stroke="#eef1e8" stroke-width="4" stroke-linecap="round"/><g fill="#eef1e8" opacity=".5"><circle cx="26" cy="22" r="3"/><circle cx="42" cy="22" r="3"/><circle cx="58" cy="22" r="3"/><circle cx="26" cy="38" r="3"/><circle cx="42" cy="38" r="3"/><circle cx="26" cy="54" r="3"/></g>`,
  physics: `<g fill="none" stroke="#eef1e8" stroke-width="3" opacity=".55"><ellipse cx="80" cy="70" rx="66" ry="24"/><ellipse cx="80" cy="70" rx="66" ry="24" transform="rotate(60 80 70)"/><ellipse cx="80" cy="70" rx="66" ry="24" transform="rotate(-60 80 70)"/></g><circle cx="80" cy="70" r="17" fill="currentColor"/><circle cx="146" cy="70" r="7" fill="#eef1e8"/><circle cx="47" cy="13" r="6" fill="currentColor"/><circle cx="47" cy="127" r="6" fill="#2b312c" stroke="#eef1e8" stroke-width="2.5"/>`,
  chemistry: `<path d="M66 22h28v34l30 52a10 10 0 0 1-9 15H45a10 10 0 0 1-9-15l30-52z" fill="#2b312c" stroke="#eef1e8" stroke-width="3" stroke-linejoin="round"/><path d="M47 92h66l9 16a6 6 0 0 1-6 9H44a6 6 0 0 1-6-9z" fill="currentColor"/><rect x="60" y="15" width="40" height="9" rx="4.5" fill="#eef1e8"/><circle cx="74" cy="78" r="4" fill="currentColor"/><circle cx="87" cy="66" r="3" fill="currentColor"/><path d="M132 44l13 7.5v15L132 74l-13-7.5v-15z" fill="none" stroke="#eef1e8" stroke-width="3" stroke-linejoin="round"/><circle cx="132" cy="22" r="6" fill="currentColor"/>`,
  ipa: `<circle cx="120" cy="34" r="19" fill="#eef1e8"/><path d="M26 116C26 64 58 34 108 34c0 52-30 84-82 82z" fill="currentColor"/><path d="M32 110C56 86 78 64 102 42" stroke="#2b312c" stroke-width="3.5" fill="none" stroke-linecap="round"/><path d="M126 76c10 14 16 22 16 31a16 16 0 0 1-32 0c0-9 6-17 16-31z" fill="#2b312c" stroke="#eef1e8" stroke-width="3" stroke-linejoin="round"/>`,
  bahasa_indonesia: `<path d="M20 48c21-8 39-6 58 4v72c-19-10-37-12-58-4z" fill="#eef1e8"/><path d="M140 48c-21-8-39-6-58 4v72c19-10 37-12 58-4z" fill="currentColor"/><path d="M31 67c12-3 24-2 36 3M31 83c12-3 24-2 36 3M31 99c12-3 24-2 36 3" stroke="#2b312c" stroke-width="3" fill="none" stroke-linecap="round"/><path d="M98 10h38a8 8 0 0 1 8 8v12a8 8 0 0 1-8 8h-20l-10 9v-9h-8a8 8 0 0 1-8-8V18a8 8 0 0 1 8-8z" fill="#2b312c" stroke="#eef1e8" stroke-width="3" stroke-linejoin="round"/>`,
  bahasa_inggris: `<rect x="16" y="22" width="88" height="64" rx="17" fill="currentColor"/><path d="M38 84l-5 22 24-22z" fill="currentColor"/><text x="60" y="68" text-anchor="middle" font-size="36" font-weight="800" fill="#12130f">Aa</text><rect x="82" y="64" width="62" height="46" rx="14" fill="#eef1e8"/><path d="M124 108l7 16-21-16z" fill="#eef1e8"/><g fill="#2b312c"><circle cx="100" cy="87" r="4.5"/><circle cx="113" cy="87" r="4.5"/><circle cx="126" cy="87" r="4.5"/></g>`,
};
const SUBJECT_ART_FALLBACK = `<circle cx="98" cy="72" r="46" fill="currentColor"/><rect x="22" y="54" width="62" height="62" rx="15" fill="#eef1e8"/><circle cx="58" cy="38" r="15" fill="#2b312c" stroke="#eef1e8" stroke-width="3"/>`;
function subjectArt(slug) {
  return `<svg class="subject-art" viewBox="0 0 160 140" aria-hidden="true">${SUBJECT_ART[slug] || SUBJECT_ART_FALLBACK}</svg>`;
}

function renderSessionArt(id, topic) {
  const art = document.getElementById(id);
  art.closest(".view").style.setProperty("--subject", subjectColor(topic.subject_slug, topic.color));
  art.innerHTML = subjectArt(topic.subject_slug);
}

// Shared illustrations for the subject picker and recommended lessons.
const subjectScenes = {
  math: `<svg class="subject-scene compass-scene" viewBox="0 0 176 152" aria-hidden="true" focusable="false">
    <g transform="rotate(-90 88 78)">
      <circle class="compass-line" cx="88" cy="78" r="39" fill="none" stroke="#dacaef" stroke-width="2.4" pathLength="100" stroke-dasharray="100 100"/>
    </g>
    <g transform="rotate(-90 88 78)">
      <g class="compass-tool" stroke="#24222f" stroke-linejoin="round">
        <path d="M106 37L89 74l-1 4 4-4 20-34z" fill="#e5e0d9" stroke-width="1.3"/>
        <path d="M110 37l19 35-2 6-5-6-17-32z" fill="#b8a4dd" stroke-width="1.5"/>
        <path d="m122 70 7 2-2 6z" fill="#f0c891" stroke-width=".8"/>
        <path d="m126 75 2 .4-1 3z" fill="#282634"/>
        <path d="m98 58 20 0" fill="none" stroke="#ccc3da" stroke-width="2.5"/>
        <rect x="104" y="23" width="7" height="14" rx="3" fill="#f4eace" stroke-width="1.4"/>
        <circle cx="108" cy="38" r="7" fill="#c2a8eb" stroke-width="2"/>
        <circle cx="108" cy="38" r="2.1" fill="#40394c" stroke="none"/>
      </g>
    </g>
    <circle cx="88" cy="78" r="2" fill="#fff4db"/>
  </svg>`,
  ipa: `<svg class="subject-scene sprout-scene" viewBox="0 0 176 152" aria-hidden="true" focusable="false">
    <circle cx="133" cy="19" r="13" fill="#f1d690"/>
    <path d="M25 100c24-7 46-1 65-3 21-2 40-5 61 1l-7 23c-1 5-6 8-11 8H42c-5 0-9-2-11-8z" fill="#564539"/>
    <path d="M26 101c23-7 46-1 65-3 19-2 39-5 59 0" fill="none" stroke="#beaa76" stroke-width="3" stroke-linecap="round"/>
    <g fill="#a38a66"><circle cx="45" cy="111" r="2"/><circle cx="58" cy="119" r="1.5"/><circle cx="120" cy="118" r="2"/><circle cx="135" cy="107" r="1.5"/></g>
    <path class="sprout-root" d="M87 101q-4 8 1 13t-3 10m2-13-7 4m8 1 5 3" fill="none" stroke="#d2ba8b" stroke-width="1.6" stroke-linecap="round"/>
    <ellipse cx="86" cy="100" rx="8" ry="4.2" transform="rotate(-18 86 100)" fill="#d0a06b"/>
    <g class="sprout-stem">
      <path d="M86 99c0-17-5-29 2-49" fill="none" stroke="#bad396" stroke-width="4.2" stroke-linecap="round"/>
      <g class="sprout-leaf-left">
        <path d="M85 76C65 79 53 67 49 52c19-1 37 6 36 24Z" fill="#86b581"/>
        <path d="M55 56q15 8 30 20" fill="none" stroke="#425d47" stroke-width="1.8"/>
      </g>
      <g class="sprout-leaf-right">
        <path d="M86 62c-1-19 13-32 32-37 1 19-10 35-32 37Z" fill="#c4da93"/>
        <path d="M87 60q14-14 24-27" fill="none" stroke="#648359" stroke-width="1.8"/>
      </g>
    </g>
  </svg>`,
  physics: `<svg class="subject-scene pendulum-scene" viewBox="0 0 176 152" aria-hidden="true" focusable="false">
    <path d="M43 125h88" stroke="#1f2c33" stroke-width="5" stroke-linecap="round"/>
    <path d="M53 120V25h48" stroke="#90a9b4" stroke-width="5" fill="none" stroke-linejoin="round"/>
    <path d="m54 41 16-16" stroke="#90a9b4" stroke-width="3"/>
    <rect x="43" y="118" width="70" height="6" rx="3" fill="#b5c6c9"/>
    <path d="M61 97a72 72 0 0 0 67 0" stroke="#91b4c9" stroke-dasharray="2 5" fill="none"/>
    <g class="pendulum-arm">
      <path d="M95 27v72" stroke="#e8ece3" stroke-width="2.5"/>
      <circle cx="95" cy="100" r="11" fill="#89bde6" stroke="#293945" stroke-width="2"/>
      <circle cx="92" cy="96" r="3" fill="#deedf1"/>
    </g>
    <circle cx="95" cy="27" r="4.5" fill="#e5cea1"/>
  </svg>`,
  chemistry: `<svg class="subject-scene flask-scene" viewBox="0 0 176 152" aria-hidden="true" focusable="false">
    <ellipse cx="88" cy="124" rx="43" ry="4" fill="#24332f"/>
    <path d="M77 56h22v19l23 39q4 8-6 8H60q-10 0-6-8l23-39Z" fill="#334c4a" stroke="#dfebe2" stroke-width="3" stroke-linejoin="round"/>
    <path d="M69 91q10-3 20 0t18 0l13 23q2 5-5 5H61q-7 0-4-5Z" fill="#72c8bc"/>
    <path d="M72 56h32" stroke="#e0e9dc" stroke-width="4" stroke-linecap="round"/>
    <g transform="rotate(32 90 30)">
      <path d="M85 21h9v19l-4.5 7-4.5-7Z" fill="#aacac3" stroke="#e0e9dc" stroke-width="1.5"/>
      <rect x="82" y="11" width="15" height="16" rx="6" fill="#78aa9d"/>
    </g>
    <path class="flask-drop" d="M82 44q-7 9 0 9t0-9Z" fill="#b1ebd8"/>
    <g fill="none" stroke="#dbf5de" stroke-width="1.8">
      <circle class="flask-bubble first" cx="79" cy="102" r="3.3"/>
      <circle class="flask-bubble second" cx="94" cy="108" r="2.8"/>
      <circle class="flask-bubble third" cx="86" cy="98" r="2"/>
    </g>
    <path d="M103 101h7m-6 6h8" stroke="#3b706b" stroke-width="1.5"/>
  </svg>`,
  bahasa_indonesia: `<svg class="subject-scene writing-scene" viewBox="0 0 176 152" aria-hidden="true" focusable="false">
    <g transform="rotate(-6 86 78)">
      <rect x="29" y="35" width="115" height="91" rx="7" fill="#735744"/>
      <rect x="28" y="30" width="115" height="91" rx="6" fill="#f2dfb9"/>
      <path d="M43 31v89" stroke="#d29983" stroke-width="1.5"/>
      <path d="M31 58h109M31 80h109M31 102h109" fill="none" stroke="#ccb995" stroke-width="1.1"/>
      <g fill="#a98b69"><circle cx="35" cy="48" r="2.2"/><circle cx="35" cy="73" r="2.2"/><circle cx="35" cy="97" r="2.2"/></g>
      <text x="55" y="78" fill="#4e4033" font-size="27" font-weight="700" font-family="var(--display)">Aku</text>
      <path class="writing-line" d="M56 85q24-2 48 0" fill="none" stroke="#b16847" stroke-width="2.8" stroke-linecap="round" pathLength="100" stroke-dasharray="100 100"/>
      <g class="writing-pencil">
        <path d="m104 85 2-12 25-37 9 6-26 37z" fill="#e5aa55" stroke="#594535" stroke-width="1.5" stroke-linejoin="round"/>
        <path d="m106 73 8 6-10 6z" fill="#eed8ac"/><path d="m105 80 4 2-5 3z" fill="#624837"/>
        <path d="m131 36 3-4q2-2 4 0l4 3q2 2 0 4l-2 3z" fill="#ce8a78"/>
        <path d="m130 38 8 6" stroke="#eeead6" stroke-width="3"/>
      </g>
    </g>
  </svg>`,
  bahasa_inggris: `<svg class="subject-scene greeting-scene" viewBox="0 0 176 152" aria-hidden="true" focusable="false">
    <g class="greeting-first">
      <path d="M27 29h79q9 0 9 10v27q0 10-10 10H60L42 88l2-12H28q-10 0-10-10V39q0-10 9-10Z" fill="#eaa297"/>
      <text x="66" y="60" fill="#442f33" font-family="var(--display)" text-anchor="middle" font-size="23" font-weight="750">Hello!</text>
    </g>
    <g class="greeting-reply">
      <path d="M89 80h55q10 0 10 10v18q0 10-10 10h-5l2 12-18-12H89q-10 0-10-10V90q0-10 10-10Z" fill="#f1dfbd"/>
      <text x="116" y="106" fill="#514136" font-family="var(--display)" text-anchor="middle" font-size="22" font-weight="750">Hi!</text>
    </g>
  </svg>`,
};

function playSubjectScene(scene) {
  if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
  if (scene.getAnimations({ subtree: true }).some(animation => animation.playState === "running")) return;
  scene.classList.remove("is-playing");
  scene.getBoundingClientRect();
  scene.classList.add("is-playing");
}

const sceneObserver = new IntersectionObserver(entries => {
  for (const entry of entries) {
    if (!entry.isIntersecting) continue;
    playSubjectScene(entry.target);
    sceneObserver.unobserve(entry.target);
  }
}, { threshold: 0.55 });

function subjectScene(slug) {
  return subjectScenes[slug] || subjectArt(slug);
}

function renderSceneContent(host, html) {
  for (const scene of host.querySelectorAll(".subject-scene")) sceneObserver.unobserve(scene);
  host.innerHTML = html;
  for (const scene of host.querySelectorAll(".subject-scene")) sceneObserver.observe(scene);
}

function replayCardScene(event) {
  if (event.type === "pointerover" && event.pointerType !== "mouse") return;
  const card = event.target.closest?.(".focus-card, .cur-hero, .subject-card, .mastery-subject");
  if (!card || card.contains(event.relatedTarget)) return;
  const scene = card.querySelector(".subject-scene");
  if (scene) playSubjectScene(scene);
}

document.addEventListener("pointerover", replayCardScene);
document.addEventListener("focusin", replayCardScene);

function renderSubjects() {
  const html = state.subjects.map(subject => `
    <article class="subject-card" role="button" tabindex="0" data-subject="${subject.slug}" style="--subject:${subjectColor(subject.slug, subject.color)}">
      <div class="subject-copy">
        <h3>${escapeHtml(subject.name)}</h3>
        ${subjectMeta(subject)}
        <div class="subject-progress"><div><i style="width:${percent(subject.mastery)}"></i></div><span>${percent(subject.mastery)}</span></div>
      </div>
      <div class="subject-print" aria-hidden="true">${subjectScene(subject.slug)}</div>
    </article>`).join("");
  renderSceneContent($("#subjectGrid"), html);
}

function renderFilters() {
  // Kurikulum sekarang satu layar dengan chip filter; breadcrumb bertingkat lama tidak dipakai lagi.
  const legacyPath = $("#subjectFilters");
  if (legacyPath) legacyPath.innerHTML = "";
}

// ---------- Kurikulum (mengikuti mockup): hero, pill filter, kartu bab ----------
const CUR_ICONS = {
  hash: '<path d="M5 9h14M5 15h14M10 4 8 20M16 4l-2 16"/>',
  operasi: '<path d="M6 4.5v6M3 7.5h6"/><path d="M14 7.5h7"/><path d="m4 15.5 5 5M9 15.5l-5 5"/><path d="M14 18h7"/><circle cx="17.5" cy="15.4" r=".7"/><circle cx="17.5" cy="20.6" r=".7"/>',
  pie: '<circle cx="12" cy="12" r="9"/><path d="M12 12V3M12 12l6.4 6.4"/>',
  ruler: '<rect x="2.5" y="8" width="19" height="8" rx="1.6"/><path d="M6.5 8v3M10 8v4.5M13.5 8v3M17 8v4.5"/>',
  shapes: '<path d="M7 3 2.5 11h9z"/><rect x="13" y="12.5" width="8.5" height="8.5" rx="1.6"/><circle cx="7" cy="17" r="4"/>',
  bars: '<path d="M3.5 20.5h17M7 20.5v-7M12 20.5V6M17 20.5v-10"/>',
  sigma: '<path d="M18 5H7l6 7-6 7h11"/>',
  bolt: '<path d="M13 2 4.5 13.5H11L10 22l8.5-11.5H12z"/>',
  flask: '<path d="M9 3h6M10 3v6l-5.2 9a2 2 0 0 0 1.7 3h11a2 2 0 0 0 1.7-3L14 9V3"/><path d="M7.5 15h9"/>',
  wave: '<path d="M2 12c2.5-6 4.5-6 7 0s4.5 6 7 0c1.4-3 2.9-4.4 6-3"/>',
  leaf: '<path d="M5 19c0-8 5-14 15-14 0 10-6 15-14 15"/><path d="M5 19c3-6 6-8 10-10"/>',
  globe: '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3c3 3 3 15 0 18M12 3c-3 3-3 15 0 18"/>',
  thermo: '<path d="M10 14.5V5a2 2 0 0 1 4 0v9.5a4 4 0 1 1-4 0z"/>',
  book: '<path d="M4 19.5V5a2 2 0 0 1 2-2h14v16H6a2 2 0 0 0-2 2z"/><path d="M4 19.5A2 2 0 0 0 6 21.5h14"/>',
  chat: '<path d="M21 12a8 8 0 0 1-11.7 7L4 20.5 5.4 16A8 8 0 1 1 21 12z"/><path d="M8.5 11h7M8.5 14h4"/>',
  atom: '<circle cx="12" cy="12" r="1.6"/><ellipse cx="12" cy="12" rx="9.5" ry="3.8"/><ellipse cx="12" cy="12" rx="9.5" ry="3.8" transform="rotate(60 12 12)"/><ellipse cx="12" cy="12" rx="9.5" ry="3.8" transform="rotate(120 12 12)"/>',
  drop: '<path d="M12 3s6 6.5 6 11a6 6 0 0 1-12 0c0-4.5 6-11 6-11z"/>',
};

function curIcon(key) {
  return `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${CUR_ICONS[key] || CUR_ICONS.book}</svg>`;
}

// Ikon dipilih dari kata kunci judul bab, dengan ikon bawaan per pelajaran sebagai cadangan.
function topicIconKey(topic) {
  const title = String(topic.title || "").toLowerCase();
  const has = pattern => pattern.test(title);
  switch (topic.subject_slug) {
    case "math":
      if (has(/integral|matriks|polinomial|limit|turunan|diferensial|logika|fungsi|kombinatorika|vektor|barisan|deret/)) return "sigma";
      if (has(/pecahan|persen|perbandingan|\brasio\b|skala|proporsi|peluang|probabilitas/)) return "pie";
      if (has(/ukur|panjang|berat|waktu|satuan|luas|keliling|volume|debit|jarak|kecepatan/)) return "ruler";
      if (has(/bangun|bentuk(?!\s+aljabar)|geometri|segi|sudut|lingkaran|kubus|balok|prisma|limas|tabung|kerucut|bola|transformasi|simetri|kongruen|sebangun|pythagoras|trigonometri|dimensi/)) return "shapes";
      if (has(/data|tabel|diagram|statistik|grafik|rata-rata|median|modus/)) return "bars";
      if (has(/penjumlahan|pengurangan|perkalian|pembagian|operasi|kalimat matematika|persamaan|pertidaksamaan|aljabar|variabel/)) return "operasi";
      return "hash";
    case "ipa":
      if (has(/cahaya|optik|bunyi|gelombang|lensa|cermin|bayangan|spektrum/)) return "wave";
      if (has(/suhu|kalor|panas|pemuaian/)) return "thermo";
      if (has(/gaya|gerak|energi|listrik|magnet|tekanan|usaha|pesawat/)) return "bolt";
      if (has(/atom|materi|zat|kimia|larutan|asam|basa|reaksi|unsur|senyawa/)) return "flask";
      if (has(/bumi|tata surya|cuaca|iklim|bulan|matahari|bintang|planet|batuan|gempa|gunung|atmosfer/)) return "globe";
      return "leaf";
    case "physics":
      if (has(/relativitas|atom|inti|kuantum/)) return "atom";
      if (has(/fluida/)) return "drop";
      if (has(/gelombang|bunyi|cahaya|optik/)) return "wave";
      if (has(/suhu|kalor|termodinamika/)) return "thermo";
      return "bolt";
    case "chemistry": return "flask";
    case "bahasa_inggris": return "chat";
    default: return "book";
  }
}

// Nomor "Bab N" = urutan bab di dalam bukunya (kelas + pelajaran + judul buku).
let curriculumNumbers = new Map();
function chapterNumbers(topics) {
  const books = new Map();
  topics.forEach(topic => {
    const key = `${topic.grade}|${topic.subject_slug}|${topic.chapter || ""}`;
    if (!books.has(key)) books.set(key, []);
    books.get(key).push(topic);
  });
  const numbers = new Map();
  books.forEach(items => items
    .sort((a, b) => (a.order_index ?? 0) - (b.order_index ?? 0))
    .forEach((topic, index) => numbers.set(topic.id, index + 1)));
  return numbers;
}

// Progres bab = subbab yang sudah selesai di ruang belajar (checkpoint). Bab tanpa subbab memakai mastery.
function topicProgress(topic) {
  const learning = topic.learning || {};
  const total = Number(learning.total) || (topic.subchapters?.length || 0);
  const done = Math.min(Number(learning.completed) || 0, total);
  const value = total ? done / total : clamp(topic.mastery);
  const finished = total ? done >= total : value >= .8;
  const started = value > 0 || Number(topic.attempt_count) > 0 || Number(learning.subchapter_index) > 0 || Boolean(learning.stage && learning.stage !== "learn");
  return {
    total, done, value, finished, started,
    pct: Math.round(value * 100),
    key: finished ? "done" : started ? "going" : "new",
    label: finished ? "Selesai" : started ? "Sedang dipelajari" : "Belum dimulai",
  };
}

function chapterImage(topic, cover = false) {
  if (!topic.slug) return "";
  const vector = topic.title?.trim().toLowerCase() === "vektor";
  const title = topic.short_title || topic.title;
  const example = chapterExamples[topic.slug];
  const alt = vector
    ? (topic.subject_slug === "physics" ? "Gaya 5 N dengan komponen 4 N ke kanan dan 3 N ke atas." : "Vektor dari titik asal ke (3, 2), tiga satuan ke kanan dan dua satuan ke atas.")
    : example?.[0] || `Ilustrasi bab ${title} dari buku ${topic.chapter || topic.subject_name}.`;
  const mascot = typeof chapterMascots !== "undefined" && chapterMascots.has(topic.slug);
  const src = mascot ? `/static/brand/mascot/${encodeURIComponent(topic.slug)}.webp?v=12` : `/static/brand/chapters/${encodeURIComponent(topic.slug)}.webp?v=3`;
  return `<img class="cur-book-art${vector ? " is-vector" : ""}${mascot ? " is-mascot" : ""}" src="${src}" width="740" height="400" loading="${cover ? "eager" : "lazy"}" decoding="async" alt="${cover ? "" : escapeHtml(alt)}">`;
}

document.addEventListener("error", event => {
  const image = event.target;
  if (image instanceof HTMLImageElement && image.classList.contains("cur-book-art")) {
    image.closest(".cur-plate")?.setAttribute("hidden", "");
    image.remove();
  }
}, true);

function chapterIllustration(topic) {
  const image = chapterImage(topic);
  if (!image) return "";
  const example = chapterExamples[topic.slug];
  const mascot = typeof chapterMascots !== "undefined" && chapterMascots.has(topic.slug);
  return `<figure class="cur-plate${mascot ? " is-mascot" : example ? " has-example" : ""}">${image}</figure>`;
}

function chapterEntry(topic, current) {
  const progress = topicProgress(topic);
  const number = curriculumNumbers.get(topic.id);
  const subchapters = topic.subchapters || [];
  const completed = new Set(topic.learning?.completed_indexes || []);
  const mastery = Math.round(clamp(topic.mastery) * 100);
  const rows = subchapters.map((item, index) => {
    const done = completed.has(index);
    const bookmark = !done && topic.learning?.opened && topic.learning.subchapter_index === index;
    const page = item.page_start;
    const pages = page ? `hlm. ${page}${item.page_end && item.page_end !== page ? `–${item.page_end}` : ""}` : "";
    return `<li ${bookmark ? 'aria-current="step"' : ""}>
      <span class="cur-step-no">${done ? '<span aria-label="Selesai">✓</span>' : String(index + 1).padStart(2,"0")}</span>
      <span class="cur-step-title">${escapeHtml(item.title || item)}${bookmark ? '<small>Terakhir dibuka</small>' : ""}</span>
      ${pages ? `<span class="cur-step-pages">${escapeHtml(pages)}</span>` : ""}
    </li>`;
  }).join("");
  return `<details class="cur-entry" id="cur-chapter-${topic.id}" ${current ? "open" : ""}>
    <summary>
      <span class="cur-entry-no${current ? " is-current" : ""}" aria-label="Bab ${number}">${number}</span>
      <strong>${escapeHtml(topic.short_title || topic.title)}</strong>
      <span class="cur-entry-progress" aria-label="${progress.label}, ${progress.pct}% selesai">
        <span class="cur-track" aria-hidden="true"><i style="width:${progress.pct}%"></i></span>${progress.pct}%
      </span>
    </summary>
    <div class="cur-entry-body">
      ${chapterIllustration(topic)}
      <div class="cur-entry-content">
        <div class="cur-entry-meta"><p>${subchapters.length ? `${subchapters.length} subbab` : "Materi bab"}</p><span>${progress.label}</span></div>
        ${rows ? `<ol class="cur-step-list">${rows}</ol>` : ""}
        <div class="cur-entry-foot">
          <button type="button" class="cur-entry-open" data-open-learning="${topic.id}">${progress.finished ? "Ulangi" : progress.started ? "Lanjutkan" : "Pelajari"} bab <span aria-hidden="true">→</span></button>
          ${mastery ? `<small>Penguasaan latihan ${mastery}%</small>` : ""}${window.JulPlacement?.tag(topic.id) || ""}
        </div>
      </div>
    </div>
  </details>`;
}

function chapterJourney(topics, currentId) {
  const first = topics[0];
  const completed = topics.filter(topic => topicProgress(topic).finished).length;
  const nodes = topics.map(topic => {
    const number = curriculumNumbers.get(topic.id);
    const progress = topicProgress(topic);
    const title = escapeHtml(topic.short_title || topic.title);
    return `<li><button type="button" data-cur-chapter="${topic.id}" aria-controls="cur-chapter-${topic.id}"
      ${topic.id === currentId ? 'aria-current="step"' : ""} class="${progress.finished ? "is-done" : ""}"
      aria-label="Bab ${number}. ${title}. ${progress.label}. Lihat isi bab.">
      <b>${String(number).padStart(2,"0")}</b><span>${title}</span>
    </button></li>`;
  }).join("");
  return `<header class="cur-journey-head"><h2 id="curJourneyTitle">Peta bab</h2>
    <span class="cur-tally"><strong>${completed}</strong> / ${topics.length} bab selesai</span></header>
    <div class="cur-route-scroll"><ol class="cur-route">${nodes}</ol></div>
    <p class="cur-route-source">${escapeHtml(first.chapter || first.subject_name)}</p>`;
}

function subjectOrderOf(slug) {
  const index = state.subjects.findIndex(item => item.slug === slug);
  return index < 0 ? 99 : index;
}

function renderTopicSections(topics, currentId = null) {
  const journey = $("#curJourney");
  journey.hidden = !topics.length;
  if (!topics.length) { journey.replaceChildren(); return ""; }
  const sorted = [...topics].sort((a, b) =>
    a.grade - b.grade || subjectOrderOf(a.subject_slug) - subjectOrderOf(b.subject_slug) || (a.order_index ?? 0) - (b.order_index ?? 0));
  const groups = new Map();
  sorted.forEach(topic => {
    const key = `${topic.grade}|${topic.subject_slug}|${topic.chapter || ""}`;
    if (!groups.has(key)) groups.set(key, { title: topic.chapter || `${topic.subject_name} Kelas ${topic.grade}`, color: subjectColor(topic.subject_slug, topic.color), items: [] });
    groups.get(key).items.push(topic);
  });
  const books = [...groups.values()];
  const activeBook = books.find(book => book.items.some(topic => topic.id === currentId)) || books[0];
  journey.innerHTML = chapterJourney(activeBook.items, currentId);
  return `<header class="cur-list-head"><h2>Daftar bab</h2><span>${topics.length} bab</span></header>` + books.map(group => `
    <section class="cur-book">
      ${books.length > 1 ? `<h3 class="cur-book-title">${escapeHtml(group.title)}</h3>` : ""}
      ${group.items.map(topic => chapterEntry(topic, topic.id === currentId)).join("")}
    </section>`).join("");
}

function curriculumHero(scoped) {
  if (!scoped.length) return { html: "", id: null };
  const ordered = [...scoped].sort((a, b) =>
    a.grade - b.grade || subjectOrderOf(a.subject_slug) - subjectOrderOf(b.subject_slug) || (a.order_index ?? 0) - (b.order_index ?? 0));
  const progress = new Map(ordered.map(topic => [topic.id, topicProgress(topic)]));
  const ongoing = ordered
    .filter(topic => progress.get(topic.id).started && !progress.get(topic.id).finished)
    .sort((a, b) => String(b.learning?.updated_at || "").localeCompare(String(a.learning?.updated_at || "")));
  // Bab yang lulus tes diagnostik dilewati saat memilih bab berikutnya (tetap bisa dibuka dari daftar).
  const topic = ongoing[0]
    || ordered.find(item => !progress.get(item.id).finished && !window.JulPlacement?.skipped(item.id))
    || ordered.find(item => !progress.get(item.id).finished) || ordered[0];
  const info = progress.get(topic.id);
  const number = curriculumNumbers.get(topic.id);
  const verb = info.finished ? "Ulangi" : info.started ? "Lanjutkan" : "Mulai";
  const title = topic.short_title || topic.title;
  return {
    id: topic.id,
    html: `
      <section class="cur-hero subject-theme" style="--subject:${subjectColor(topic.subject_slug, topic.color)}" aria-labelledby="curHeroTitle">
        <div class="cur-hero-medal" aria-hidden="true">${chapterImage(topic, true)}</div>
        <div class="cur-hero-copy">
          <h2 id="curHeroTitle">${escapeHtml(title)}</h2>
          <p class="cur-hero-context">${[number && `Bab ${number}`, topic.subject_name, topic.grade && `Kelas ${topic.grade}`].filter(Boolean).map(escapeHtml).join(" · ")}</p>
        </div>
        <div class="cur-hero-act">
          <button type="button" class="cur-cta" data-open-learning="${topic.id}">${verb} belajar</button>
          <button type="button" class="cur-hero-index" data-cur-chapter="${topic.id}" aria-controls="cur-chapter-${topic.id}">Lihat isi bab <span aria-hidden="true">↓</span></button>
        </div>
      </section>`,
  };
}

function curriculumEmpty() {
  return `<div class="empty-state cur-empty"><strong>Belum ada bab untuk pilihan ini</strong><p>Coba jenjang atau pelajaran lain.</p><button type="button" class="cur-clear" data-cur-reset>Tampilkan semua bab</button></div>`;
}

function setSelectOptions(select, options, value) {
  if (!select) return;
  const signature = options.map(option => `${option.value}\u0000${option.label}`).join("\u0001");
  if (select.dataset.signature !== signature) {
    select.innerHTML = options.map(option => `<option value="${escapeHtml(option.value)}">${escapeHtml(option.label)}</option>`).join("");
    select.dataset.signature = signature;
  }
  if (select.value !== String(value)) select.value = String(value);
  select._ddRefresh?.();
}

// Dropdown kustom ala referensi (menggantikan popup <select> bawaan browser). <select> asli tetap jadi sumber nilai:
// memilih opsi mengirim event "change" yang sama, jadi logika filter tidak berubah. Tanpa JS, <select> tetap bisa dipakai.
const CUR_DD_CHECK = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m5 12.5 4.5 4.5L19 7.5"/></svg>';
const curDropdowns = [];

function enhanceDropdown(select) {
  const pill = select?.closest(".cur-pill");
  if (!pill || select._ddRefresh) return;
  const caption = pill.querySelector(".cur-pill-k");
  const button = document.createElement("button");
  button.type = "button";
  button.className = "cur-dd-btn";
  button.setAttribute("aria-haspopup", "listbox");
  button.setAttribute("aria-expanded", "false");
  const current = document.createElement("span");
  current.className = "cur-dd-v";
  if (caption) button.append(caption);
  button.append(current);
  const menu = document.createElement("div");
  menu.className = "cur-dd-menu";
  menu.id = `${select.id}Menu`;
  menu.hidden = true;
  menu.tabIndex = -1;
  menu.setAttribute("role", "listbox");
  menu.setAttribute("aria-label", select.getAttribute("aria-label") || "Pilihan");
  button.setAttribute("aria-controls", menu.id);
  pill.prepend(button);
  pill.append(menu);
  pill.classList.add("is-dd");
  select.tabIndex = -1;
  select.setAttribute("aria-hidden", "true");

  let active = -1;
  let typed = "";
  let typedTimer = 0;
  const isOpen = () => !menu.hidden;
  const items = () => [...menu.children];

  function refresh() {
    const chosen = select.value;
    current.textContent = select.selectedOptions[0]?.textContent || "";
    menu.innerHTML = [...select.options].map((option, index) => {
      const selected = option.value === chosen;
      return `<div class="cur-dd-opt" role="option" id="${menu.id}-${index}" data-index="${index}" aria-selected="${selected}"><span>${escapeHtml(option.textContent)}</span>${selected ? CUR_DD_CHECK : ""}</div>`;
    }).join("");
  }
  function setActive(index, scroll = true) {
    const list = items();
    if (!list.length) return;
    active = Math.max(0, Math.min(list.length - 1, index));
    list.forEach((node, position) => node.classList.toggle("is-active", position === active));
    menu.setAttribute("aria-activedescendant", list[active].id);
    if (scroll) list[active].scrollIntoView({ block: "nearest" });
  }
  function onOutside(event) {
    if (!pill.contains(event.target)) close(false);
  }
  function close(returnFocus) {
    if (!isOpen()) return;
    menu.hidden = true;
    menu.classList.remove("is-right");
    pill.classList.remove("is-open");
    button.setAttribute("aria-expanded", "false");
    document.removeEventListener("pointerdown", onOutside, true);
    if (returnFocus) button.focus();
  }
  const api = { close, refresh };
  function open() {
    curDropdowns.forEach(other => other !== api && other.close(false));
    refresh();
    menu.hidden = false;
    pill.classList.add("is-open");
    button.setAttribute("aria-expanded", "true");
    if (menu.getBoundingClientRect().right > document.documentElement.clientWidth - 8) menu.classList.add("is-right");
    setActive([...select.options].findIndex(option => option.value === select.value));
    menu.focus({ preventScroll: true });
    document.addEventListener("pointerdown", onOutside, true);
  }
  function choose(index) {
    const option = select.options[index];
    close(true);
    if (!option || option.value === select.value) return;
    select.value = option.value;
    select.dispatchEvent(new Event("change", { bubbles: true }));
    refresh();
  }

  button.addEventListener("click", () => (isOpen() ? close(false) : open()));
  button.addEventListener("keydown", event => {
    if (event.key !== "ArrowDown" && event.key !== "ArrowUp") return;
    event.preventDefault();
    if (!isOpen()) open();
  });
  menu.addEventListener("click", event => {
    const node = event.target.closest(".cur-dd-opt");
    if (node) choose(Number(node.dataset.index));
  });
  menu.addEventListener("pointermove", event => {
    const node = event.target.closest(".cur-dd-opt");
    if (node && Number(node.dataset.index) !== active) setActive(Number(node.dataset.index), false);
  });
  menu.addEventListener("keydown", event => {
    switch (event.key) {
      case "ArrowDown": setActive(active + 1); break;
      case "ArrowUp": setActive(active - 1); break;
      case "Home": setActive(0); break;
      case "End": setActive(items().length - 1); break;
      case "Enter": case " ": choose(active); break;
      case "Escape": event.stopPropagation(); close(true); break;
      case "Tab": close(false); return;
      default: {
        if (event.key.length !== 1 || event.ctrlKey || event.metaKey || event.altKey) return;
        typed += event.key.toLowerCase();
        clearTimeout(typedTimer);
        typedTimer = setTimeout(() => { typed = ""; }, 600);
        const names = [...select.options].map(option => option.textContent.trim().toLowerCase());
        const from = typed.length === 1 ? active + 1 : active;
        const hit = [...names.slice(from), ...names.slice(0, from)].findIndex(name => name.startsWith(typed));
        if (hit >= 0) setActive((from + hit) % names.length);
      }
    }
    event.preventDefault();
  });

  curDropdowns.push(api);
  select._ddRefresh = refresh;
  refresh();
}

function syncCurriculumBar(curriculumTopics, subjectsInScope) {
  const hasGrade = grade => curriculumTopics.some(topic => topicBelongsToGrade(topic, grade));
  setSelectOptions($("#curLevelSel"), [
    { value: "all", label: "Semua" },
    ...curriculumLevels.filter(level => curriculumTopics.some(topic => topicBelongsToLevel(topic, level.id))).map(level => ({ value: level.id, label: level.id })),
  ], state.topicLevel);
  setSelectOptions($("#curGradeSel"), [
    { value: "all", label: "Semua" },
    ...curriculumGrades.filter(item => (state.topicLevel === "all" || item.level === state.topicLevel) && hasGrade(item.grade))
      .map(item => ({ value: String(item.grade), label: String(item.grade) })),
  ], String(state.topicGrade));
  setSelectOptions($("#curSubjectSel"), [
    { value: "all", label: "Semua" },
    ...subjectsInScope.map(({ subject }) => ({ value: subject.slug, label: subject.name })),
  ], state.subjectFilter);
}

function curriculumSubtitle(scoped) {
  const gradeLevel = state.topicLevel !== "all" ? state.topicLevel : (state.topicGrade !== "all" ? levelForGrade(state.topicGrade) : "");
  const head = state.topicGrade !== "all" ? `Kelas ${state.topicGrade} ${gradeLevel}`
    : state.topicLevel !== "all" ? `Jenjang ${state.topicLevel}` : "Semua jenjang";
  const books = [...new Set(scoped.map(topic => topic.chapter).filter(Boolean))];
  const subjects = [...new Set(scoped.map(topic => topic.subject_name))];
  let tail = "";
  if (state.subjectFilter !== "all") tail = books.length === 1 ? books[0] : (subjects[0] || "");
  else tail = subjects.length > 3 ? `${subjects.length} pelajaran` : subjects.join(", ");
  return tail ? `${head}: ${tail}` : head;
}

function renderTopics() {
  const count = $("#curriculumCount");
  const map = $("#topicMap");
  const hero = $("#curHero");
  if (!count || !map) return;
  const setHero = html => { if (hero) renderSceneContent(hero, html); };
  const syncPlacement = () => window.JulPlacement?.render();

  if (state.dataLoading) {
    count.textContent = "Memuat kurikulum…";
    setHero("");
    $("#curJourney").hidden = true;
    map.innerHTML = `<div class="empty-state">Menghubungkan ulang data belajar…</div>`;
    syncPlacement();
    return;
  }
  if (state.dataError) {
    count.textContent = "Kurikulum belum tersambung";
    setHero("");
    $("#curJourney").hidden = true;
    map.innerHTML = `<div class="empty-state">Data kamu tidak hilang. JUL.CO sedang mencoba menyambungkan server kembali.<br><small>${escapeHtml(state.dataError)}</small></div>`;
    syncPlacement();
    return;
  }

  const declaredCore = state.topics.filter(topic => topic.curriculum_role === "core");
  const curriculumTopics = declaredCore.length ? declaredCore : state.topics;
  curriculumNumbers = chapterNumbers(curriculumTopics);

  // Pertama kali dibuka: langsung mendarat di kelas & pelajaran tempat terakhir belajar.
  if (!state.curriculumScopeReady && curriculumTopics.length) {
    state.curriculumScopeReady = true;
    if (state.topicLevel === "all" && state.topicGrade === "all" && state.subjectFilter === "all") {
      const saved = state.dashboard || {};
      const savedId = saved.learning_checkpoint?.topic_id || saved.active_session?.topic_id || saved.last_session?.topic_id;
      const base = curriculumTopics.find(topic => topic.id === savedId)
        || [...curriculumTopics].sort((a, b) => a.grade - b.grade || (a.order_index ?? 0) - (b.order_index ?? 0))[0];
      if (base) {
        state.topicGrade = String(base.grade);
        state.topicLevel = levelForGrade(base.grade);
        state.subjectFilter = base.subject_slug;
      }
    }
  }

  const inLevel = topic => state.topicLevel === "all" || topicBelongsToLevel(topic, state.topicLevel);
  const inGrade = topic => state.topicGrade === "all" || topicBelongsToGrade(topic, state.topicGrade);
  const scope = curriculumTopics.filter(topic => inLevel(topic) && inGrade(topic));
  const subjectsInScope = state.subjects
    .map(subject => ({ subject, total: scope.filter(topic => topic.subject_slug === subject.slug).length }))
    .filter(item => item.total);
  if (state.subjectFilter !== "all" && !subjectsInScope.some(item => item.subject.slug === state.subjectFilter)) state.subjectFilter = "all";
  const scoped = scope.filter(topic => state.subjectFilter === "all" || topic.subject_slug === state.subjectFilter);
  const selectedSubject = state.subjects.find(subject => subject.slug === state.subjectFilter);
  $("#curBar").style.setProperty("--filter-accent", selectedSubject ? subjectColor(selectedSubject.slug, selectedSubject.color) : "#c4cfc4");
  syncCurriculumBar(curriculumTopics, subjectsInScope);

  const lead = curriculumHero(scoped);
  setHero(lead.html);
  const subtitle = curriculumSubtitle(scoped);
  count.textContent = `${scoped.length} bab · ${subtitle}`;
  map.innerHTML = renderTopicSections(scoped, lead.id) || curriculumEmpty();
  syncPlacement();
}

// Kartu "Target Harian": menit belajar aktif hari ini (dihitung heartbeat) terhadap target di profil.
function renderDailyTarget() {
  const goal = Math.max(1, Number(state.profile?.daily_goal_minutes) || 35);
  const seconds = Math.max(0, Number(state.dashboard?.study_seconds_today) || 0);
  const minutes = Math.floor(seconds / 60);
  const fraction = clamp(seconds / (goal * 60));
  const started = seconds > 0;
  const done = fraction >= 1;
  const card = $("#dailyCard");
  if (card) {
    card.style.setProperty("--daily-completion", `${fraction * 100}%`);
    card.title = `Target harian: ${minutes} dari ${goal} menit`;
    card.classList.toggle("is-started", started);
    card.classList.toggle("is-done", done);
  }
  const mins = $("#dailyMinutes");
  if (mins) mins.textContent = minutes;
  const arc = $("#dailyArc");
  if (arc) arc.setAttribute("stroke-dasharray", `${(fraction * 100).toFixed(1)} 100`);
  const ring = $("#dailyRing");
  if (ring) {
    ring.classList.toggle("is-done", done);
    ring.setAttribute("aria-label", `Target harian: ${minutes} dari ${goal} menit belajar aktif hari ini`);
  }
}

function updateAssistantContext() {
  const context = state.currentView === "desktop"
    ? "Desktop Agent memakai panel terpisah dan memori desktop"
    : state.currentTopic ? `${state.currentTopic.subject_name} · ${state.currentTopic.title}` : "dashboard dan seluruh progres";
  const element = $("#assistantContext");
  if (element) element.textContent = `Konteks: ${context}`;
}

function addAssistantMessage(role, content, sources = [], messageId = null, provider = null) {
  const container = $("#assistantMessages");
  const item = document.createElement("div");
  item.className = `assistant-message ${role}`;
  const copy = document.createElement("div");
  copy.className = "assistant-message-copy";
  copy.textContent = content;
  item.appendChild(copy);
  if (role === "assistant" && provider?.model && ["ollama", "deepseek", "minimax", "runtime-router"].includes(provider.name)) {
    const modelBadge = document.createElement("small");
    modelBadge.className = "assistant-model-badge";
    if (provider.name === "runtime-router") {
      modelBadge.textContent = "Status sistem lama · bukan respons model";
    } else {
      const prefix = provider.name === "ollama" ? "Lokal · " : provider.name === "minimax" ? "Cloud · " : "Cloud · ";
      const modelName = provider.model.replace("deepseek-", "DeepSeek ").replaceAll("-", " ");
      modelBadge.textContent = `${prefix}${modelName}${provider.thinking ? " · Thinking" : ""}`;
    }
    item.appendChild(modelBadge);
  }
  if (Array.isArray(sources) && sources.length) {
    const sourceList = document.createElement("div");
    sourceList.className = "assistant-source-list";
    const label = document.createElement("small");
    label.textContent = "Sumber yang diperiksa";
    sourceList.appendChild(label);
    sources.forEach(source => {
      if (!source?.url) return;
      const link = document.createElement("a");
      link.href = source.url;
      link.target = "_blank";
      link.rel = "noopener";
      link.textContent = `${source.title || source.domain || "Sumber resmi"} ↗`;
      sourceList.appendChild(link);
    });
    item.appendChild(sourceList);
  }
  container.appendChild(item);
  container.scrollTop = container.scrollHeight;
  if (role === "assistant" && messageId) {
    state.lastAssistantMessageId = messageId;
    const exportButton = $("#assistantExport");
    if (exportButton) exportButton.disabled = false;
  }
}

function renderAssistant() {
  if (window.JulTutor) {
    window.JulTutor.refreshHistory();
    return;
  }
  const enabled = Boolean(state.health?.ai_enabled);
  const validatorNames = Object.values(state.health?.validators || {}).filter(item => item.enabled).map(item => item.name);
  const models = state.health?.ai_models || {};
  const specialists = state.health?.local_ai?.specialists || {};
  const brain = state.health?.ai_provider === "ollama"
    ? `Qwen lokal ${state.health?.ai_model || ""}`
    : state.health?.ai_provider === "deepseek"
      ? "DeepSeek cloud fallback"
      : state.health?.ai_provider === "minimax"
        ? "MiniMax M3 cloud fallback"
        : "AI";
  const runtimeParts = [`${brain} online`];
  if (specialists.reasoning) runtimeParts.push(`reasoning ${models.local_reasoning || "DeepSeek lokal"}`);
  if (specialists.ocr) runtimeParts.push(`OCR ${models.local_ocr || "lokal"}`);
  if (specialists.video) runtimeParts.push(`vision/video ${models.local_video || "lokal"}`);
  if (state.health?.vision_provider?.includes("minimax")) runtimeParts.push("MiniMax M3 cadangan");
  if (validatorNames.length) runtimeParts.push(validatorNames.join(" + "));
  $("#assistantStatus").textContent = enabled
    ? runtimeParts.slice(0, 1).join(" · ")
    : `AI offline`;
  $("#assistantDot").classList.toggle("online", enabled);
  $("#refreshQuestionButton").disabled = !enabled;
  $("#assistantMessages").innerHTML = "";
  if (state.assistantHistory.length) {
    state.assistantHistory.forEach(item => addAssistantMessage(
      item.role,
      item.content,
      item.metadata?.sources || [],
      item.id,
      item.metadata?.provider || null,
    ));
  } else if (enabled) {
    addAssistantMessage("assistant", "Halo. Mau belajar apa? Kamu bisa tanya isi bab, minta soal latihan, atau minta penjelasan ulang.");
  } else {
    addAssistantMessage("system", "Tutor belum tersambung. Pastikan Ollama sudah menyala, lalu muat ulang halaman.");
  }
  updateAssistantContext();
}

function openAssistant() {
  $("#assistantPanel").classList.add("open");
  $("#assistantToggle").setAttribute("aria-expanded", "true");
}

function closeAssistant() {
  collapseTutorIdeas();
  if ($("#assistantPanel").contains(document.activeElement)) $("#assistantToggle").focus();
  $("#assistantPanel").classList.remove("open");
  $("#assistantToggle").setAttribute("aria-expanded", "false");
}

function formatFileSize(bytes) {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function renderAssistantAttachment() {
  const preview = $("#assistantAttachmentPreview");
  preview.innerHTML = "";
  preview.classList.toggle("hidden", !state.assistantFile);
  if (!state.assistantFile) return;
  const icon = document.createElement("span");
  icon.className = "assistant-attachment-icon";
  const extension = state.assistantFile.name.split(".").pop()?.toUpperCase() || "FILE";
  icon.textContent = ["JPG", "JPEG", "PNG", "WEBP"].includes(extension) ? "IMG" : extension;
  const copy = document.createElement("div");
  const name = document.createElement("strong");
  name.textContent = state.assistantFile.name;
  const detail = document.createElement("small");
  detail.textContent = formatFileSize(state.assistantFile.size);
  copy.append(name, detail);
  const remove = document.createElement("button");
  remove.type = "button";
  remove.setAttribute("aria-label", "Hapus lampiran");
  remove.textContent = "×";
  remove.addEventListener("click", () => {
    state.assistantFile = null;
    $("#assistantFileInput").value = "";
    renderAssistantAttachment();
  });
  preview.append(icon, copy, remove);
}

function setAssistantLoading(active) {
  state.assistantBusy = active;
  const container = $("#assistantMessages");
  const button = $("#assistantSend");
  $$("[data-assistant-prompt]").forEach(item => { item.disabled = active; });
  button.disabled = active;
  button.classList.toggle("loading", active);
  button.textContent = active ? "Menunggu jawaban…" : "Kirim";

  const existing = $("#assistantLoading");
  if (!active) {
    existing?.remove();
    return;
  }
  if (existing) return;

  const item = document.createElement("div");
  item.id = "assistantLoading";
  item.className = "assistant-message assistant assistant-loading";
  item.setAttribute("role", "status");
  item.setAttribute("aria-live", "polite");

  const spinner = document.createElement("span");
  spinner.className = "assistant-loading-spinner";
  spinner.setAttribute("aria-hidden", "true");
  const label = document.createElement("span");
  label.textContent = "Tutor sedang menulis jawaban";
  const dots = document.createElement("span");
  dots.className = "assistant-loading-dots";
  dots.setAttribute("aria-hidden", "true");
  dots.append(document.createElement("i"), document.createElement("i"), document.createElement("i"));
  item.append(spinner, label, dots);
  container.appendChild(item);
  container.scrollTop = container.scrollHeight;
}

function startAssistantStreamBubble() {
  const container = $("#assistantMessages");
  const item = document.createElement("div");
  item.className = "assistant-message assistant";
  const copy = document.createElement("div");
  copy.className = "assistant-message-copy";
  item.appendChild(copy);
  container.appendChild(item);
  container.scrollTop = container.scrollHeight;
  return {
    append(text) {
      copy.textContent += text;
      container.scrollTop = container.scrollHeight;
    },
    remove() {
      item.remove();
    },
  };
}

// Jawaban ditampilkan selagi model menulis; hasil akhirnya sama dengan endpoint biasa.
async function streamAssistantReply(body) {
  const response = await fetch("/api/assistant/messages/stream", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!response.ok || !response.body) throw new Error("Streaming tidak tersedia.");
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let bubble = null;
  let final = null;
  let failure = "";
  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const parts = buffer.split("\n\n");
      buffer = parts.pop() || "";
      for (const part of parts) {
        const line = part.split("\n").find(row => row.startsWith("data:"));
        if (!line) continue;
        let payload;
        try {
          payload = JSON.parse(line.slice(5).trim());
        } catch (err) {
          continue;
        }
        if (payload.delta) {
          if (!bubble) {
            setAssistantLoading(false);
            bubble = startAssistantStreamBubble();
          }
          bubble.append(payload.delta);
        } else if (payload.done) {
          final = payload.done;
        } else if (payload.error) {
          failure = payload.error;
        }
      }
    }
  } finally {
    bubble?.remove();
  }
  if (failure) throw new Error(failure);
  if (!final) throw new Error("Aliran jawaban terputus.");
  return final;
}

async function sendAssistantPrompt(message) {
  if (window.JulTutor) return window.JulTutor.send(message);
  const text = String(message || "").trim();
  const attachedFile = state.assistantFile;
  if (!text && !attachedFile) return;
  if (state.assistantBusy) return showToast("AI masih menyusun jawaban sebelumnya.");
  openAssistant();
  const displayText = `${text || "Analisis lampiran ini."}${attachedFile ? `\n\n📎 ${attachedFile.name}` : ""}`;
  addAssistantMessage("user", displayText);
  $("#assistantInput").value = "";
  setAssistantLoading(true);
  try {
    let result;
    if (attachedFile) {
      const form = new FormData();
      form.append("file", attachedFile);
      form.append("message", text);
      if (state.currentTopic?.id) form.append("topic_id", state.currentTopic.id);
      if (state.currentQuestion?.id) form.append("question_id", state.currentQuestion.id);
      if (state.sessionId) form.append("session_id", state.sessionId);
      result = await api("/api/assistant/messages/file", { method: "POST", body: form });
    } else {
      const body = {
        message: text,
        topic_id: state.currentTopic?.id || null,
        question_id: state.currentQuestion?.id || null,
        session_id: state.sessionId,
      };
      try {
        result = await streamAssistantReply(body);
      } catch (streamError) {
        // Kalau aliran gagal (proxy/jaringan), jawaban tetap diambil lewat jalur biasa.
        result = await api("/api/assistant/messages", { method: "POST", body: JSON.stringify(body) });
      }
    }
    addAssistantMessage(
      "assistant",
      result.message.content,
      result.sources || result.message.metadata?.sources || [],
      result.message.id,
      result.provider || result.message.metadata?.provider || null,
    );
    state.assistantFile = null;
    $("#assistantFileInput").value = "";
    renderAssistantAttachment();
    if (result.question) {
      state.currentQuestion = result.question;
      resetQuestionUI();
      setView("practice");
      showToast("AI sudah memasang soal baru.");
    }
    if (result.note) showCompleteNote(result.note);
  } catch (error) {
    addAssistantMessage("system", error.message);
  } finally {
    setAssistantLoading(false);
  }
}

function downloadAssistantOutput() {
  if (window.JulTutor && window.JulTutor.exportLatest()) return;
  if (!state.lastAssistantMessageId) return showToast("Belum ada jawaban AI untuk diunduh.");
  const format = $("#assistantExportFormat").value;
  window.location.href = `/api/assistant/messages/${state.lastAssistantMessageId}/export?format=${encodeURIComponent(format)}`;
}

function renderReviews() {
  const container = $("#reviewList");
  if (!container) return;
  container.innerHTML = state.due.length ? state.due.map(item => `
    <article class="review-card" style="--topic-color:${subjectColor(item.subject_slug, item.color)}">
      <div class="review-score">${percent(item.mastery)}</div>
      <div><h3>${escapeHtml(item.title)}</h3><p>${escapeHtml(item.subject_name)} · ${escapeHtml(item.chapter)} · ${item.attempts} percobaan</p></div>
      <button class="primary-button" data-start-topic="${item.topic_id}" data-mode="review">Review →</button>
    </article>`).join("") : `<div class="panel empty-state">Belum ada review yang jatuh tempo. Setelah latihan, sistem otomatis menentukan kapan materi harus muncul lagi.</div>`;
}

function renderProgress() {
  if (!Array.isArray(state.topics) || !Array.isArray(state.dashboard?.top_errors)) return;
  const started = state.topics.filter(topic => topic.attempt_count > 0).sort((a, b) => b.mastery - a.mastery).slice(0, 8);
  $("#masteryBars").innerHTML = started.length ? started.map(topic => `
    <div class="mastery-row"><header><span>${escapeHtml(topic.title)}</span><span class="mastery-pct">${percent(topic.mastery)}</span></header><div class="bar"><i style="width:${percent(topic.mastery)};background:${subjectColor(topic.subject_slug, topic.color)}"></i></div></div>`).join("") : `
    <div class="empty-state mastery-empty">
      <span class="empty-glyph">📚</span>
      <strong>Belum ada hasil latihan.</strong>
      <p>Pilih bab di <button class="link-button" data-jump="curriculum">Kurikulum</button> untuk mulai latihan.</p>
    </div>`;

  const errors = state.dashboard.top_errors;
  const maxError = Math.max(1, ...errors.map(item => item.count));
  $("#errorChart").innerHTML = errors.length ? errors.map(item => `
    <div class="error-row"><span>${escapeHtml(errorLabel(item.error_type))}</span><div class="bar"><i style="width:${Math.round(item.count / maxError * 100)}%;background:var(--lime)"></i></div><b>${item.count}</b></div>`).join("") : `
    <div class="empty-state">
      <span class="empty-glyph">✨</span>
      <strong>Belum ada pola kesalahan.</strong>
      <p>Sistem akan menandai jenis soal yang paling sering keliru setelah beberapa latihan.</p>
    </div>`;

  $("#recentActivity").innerHTML = state.dashboard.recent_attempts.length ? state.dashboard.recent_attempts.map(item => `
    <div class="activity-row"><div><strong>${escapeHtml(item.topic_title)}</strong><small>${escapeHtml(item.subject_name)} · ${new Date(item.created_at).toLocaleDateString("id-ID")}</small></div><span class="activity-score" style="color:${item.score >= .8 ? "var(--lime)" : "var(--amber)"}">${percent(item.score)}</span></div>`).join("") : `
    <div class="empty-state">
      <span class="empty-glyph">📝</span>
      <strong>Belum ada latihan.</strong>
      <p>Aktivitas pertamamu akan muncul di sini begitu kamu mulai latihan.</p>
    </div>`;
}

function errorLabel(value) {
  return ({ calculation: "Hitungan", concept: "Konsep", unit: "Satuan", sign: "Tanda", formula: "Rumus", incomplete: "Belum selesai", handwriting_unclear: "Tulisan" })[value] || value;
}

async function persistLearningCheckpoint(stage = "learn") {
  if (!state.currentTopic || !state.learningRoom) return null;
  const checkpoint = await api(`/api/topics/${state.currentTopic.id}/learning/checkpoint`, {
    method: "PUT",
    body: JSON.stringify({
      subchapter_index: state.learningSubchapterIndex,
      stage,
      completed_subchapters: state.learningCheckpoint?.completed_subchapters || [],
    }),
  });
  state.learningCheckpoint = checkpoint;
  state.dashboard.learning_checkpoint = checkpoint;
  renderDashboard();
  return checkpoint;
}

function currentLearningSubchapter() {
  return state.learningRoom?.subchapters?.[state.learningSubchapterIndex] || null;
}

function learningVideoKey(topicId = state.currentTopic?.id, index = state.learningSubchapterIndex) {
  return `${topicId || "none"}:${index}`;
}

function formatSubscribers(count) {
  const value = Number(count) || 0;
  if (!value) return "";
  const short = (number, unit) => `${number.toLocaleString("id-ID", { maximumFractionDigits: 1 })} ${unit} subscriber`;
  if (value >= 1e6) return short(value / 1e6, "jt");
  if (value >= 1e3) return short(value / 1e3, "rb");
  return `${value} subscriber`;
}

function renderLearningVideos(payload = null) {
  const lesson = currentLearningSubchapter();
  if (!lesson) return;
  const fallback = lesson.video || {};
  const recommendations = payload?.recommendations?.length ? payload.recommendations : [fallback];
  const video = recommendations[0] || fallback;
  const mode = payload?.mode || (video.verified ? "curated" : "guided_search");
  $("#lessonVideoTitle").textContent = video.title || "Video materi terkait";
  const subscribers = formatSubscribers(video.subscriber_count);
  $("#lessonVideoMeta").textContent = [video.channel || "YouTube", subscribers, video.language].filter(Boolean).join(" · ");
  $("#lessonVideoTrust").textContent = mode === "loading"
    ? "Mencari video yang cocok…"
    : mode === "ai_ranked"
      ? "Video aktif di YouTube · dipilih sesuai subbab"
      : mode === "youtube_ranked"
        ? "Video aktif di YouTube · diurutkan dari judul dan deskripsi"
        : mode === "ai_verified"
          ? "Tautan video sudah diperiksa"
      : video.verified
        ? "Video pilihan"
        : "Pencarian YouTube sesuai kelas dan subbab";
  if (video.trusted_channel && mode !== "loading") {
    $("#lessonVideoTrust").textContent = `Channel pilihan JUL.CO · ${video.channel || "YouTube"}`;
  }
  $("#lessonVideoTrust").classList.toggle("search", !["ai_ranked", "youtube_ranked", "ai_verified"].includes(mode) && !video.verified && !video.trusted_channel);
  $("#lessonVideoLink").href = video.url || "https://www.youtube.com/";
  $("#lessonVideoLink").textContent = video.verified ? "Buka video di YouTube ↗" : "Buka pencarian YouTube ↗";
  $("#lessonVideoFrame").innerHTML = video.embed_url
    ? `<iframe src="${escapeHtml(video.embed_url)}" title="${escapeHtml(video.title)}" loading="lazy" allow="accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture" allowfullscreen></iframe>`
    : `<div class="lesson-video-placeholder"><div><span>▶</span><strong>${mode === "loading" ? "Mencari video…" : "Video berbahasa Indonesia"}</strong><small>${escapeHtml(payload?.message || video.reason || "Hasil disesuaikan dengan pelajaran, kelas, bab, dan subbab aktif.")}</small></div></div>`;
  $("#lessonVideoChoices").innerHTML = recommendations.map((item, index) => `
    <a class="lesson-video-choice" href="${escapeHtml(item.url || "https://www.youtube.com/")}" target="_blank" rel="noopener">
      <strong>${index + 1}. ${escapeHtml(item.title || "Video pembelajaran")}</strong>
      <span>${escapeHtml(item.channel || "YouTube")}${item.trusted_channel ? " · channel pilihan" : ""}${formatSubscribers(item.subscriber_count) ? ` · ${formatSubscribers(item.subscriber_count)}` : ""} · ${escapeHtml(item.level_fit || item.language || "")}</span>
      <small>${escapeHtml(item.reason || "Sesuai materi aktif.")}</small>
    </a>
  `).join("");
}

async function loadLearningVideos() {
  const topicId = state.currentTopic?.id;
  const index = state.learningSubchapterIndex;
  if (!topicId || !currentLearningSubchapter()) return;
  const key = learningVideoKey(topicId, index);
  if (state.learningVideoCache[key]) {
    renderLearningVideos(state.learningVideoCache[key]);
    return;
  }
  renderLearningVideos({ mode: "loading", recommendations: [currentLearningSubchapter().video || {}] });
  try {
    const result = await api(`/api/topics/${topicId}/learning/videos?subchapter_index=${index}`);
    state.learningVideoCache[key] = result;
    if (learningVideoKey() === key) renderLearningVideos(result);
  } catch (error) {
    if (learningVideoKey() === key) {
      renderLearningVideos({
        mode: "guided_search",
        recommendations: [currentLearningSubchapter().video || {}],
        message: "Pencarian video sedang tidak tersedia. Pencarian YouTube tetap bisa dibuka.",
      });
    }
  }
}

function renderLearningRoom() {
  const room = state.learningRoom;
  const topic = state.currentTopic;
  if (!room || !topic) return;
  const subchapters = room.subchapters || [];
  const completed = state.learningCheckpoint?.completed_subchapters || [];
  const lesson = currentLearningSubchapter();
  if (!lesson) return;

  const art = $("#learningArt");
  $("#view-learn").style.setProperty("--subject", subjectColor(topic.subject_slug, topic.color));
  if (art.dataset.subject !== topic.subject_slug || !art.firstElementChild) {
    renderSceneContent(art, subjectScene(topic.subject_slug));
    art.dataset.subject = topic.subject_slug;
  }
  $("#learningSubject").textContent = topic.subject_name;
  $("#learningLevel").textContent = topic.level;
  $("#learningTopic").textContent = topic.title;
  $("#learningOverview").textContent = room.overview || "";
  $("#learningOverview").hidden = !room.overview;
  $("#lessonRoadmap").innerHTML = subchapters.map((item, index) => {
    const isComplete = completed.includes(index);
    const active = index === state.learningSubchapterIndex;
    const title = escapeHtml(item.label || item.title);
    const status = isComplete ? "Sudah dipahami" : active ? "Sedang dipelajari" : "Belum dimulai";
    return `<button type="button" class="lesson-roadmap-item${active ? " active" : ""}${isComplete ? " complete" : ""}" data-learning-subchapter="${index}"
      ${active ? 'aria-current="step"' : ""} aria-label="Subbab ${index + 1}. ${title}. ${status}">
      <span class="lesson-roadmap-number" aria-hidden="true">${index + 1}</span>
      <span class="lesson-roadmap-copy">${title}</span>
    </button>`;
  }).join("");

  const isComplete = completed.includes(state.learningSubchapterIndex);
  $("#lessonIndex").textContent = `Subbab ${state.learningSubchapterIndex + 1} dari ${subchapters.length}`;
  $("#outlinePosition").textContent = `${state.learningSubchapterIndex + 1} / ${subchapters.length}`;
  $("#lessonTitle").textContent = lesson.label || lesson.title;
  $("#lessonObjective").textContent = lesson.objective;
  // Tujuan yang cuma mengulang judul subbab tidak menambah informasi: sembunyikan barisnya.
  const sameText = (x, y) => String(x || "").trim().toLowerCase().replace(/[.\s]+$/, "") === String(y || "").trim().toLowerCase().replace(/[.\s]+$/, "");
  const objectiveRow = $("#lessonObjective").closest(".lesson-objective");
  if (objectiveRow) objectiveRow.hidden = !lesson.objective || sameText(lesson.objective, lesson.title);
  $("#lessonExplanation").textContent = lesson.explanation || "";
  $("#lessonExplanationBlock").hidden = !lesson.explanation;
  $("#lessonStatus").textContent = isComplete ? "Sudah dipahami" : "Sedang dipelajari";
  $("#lessonStatus").classList.toggle("complete", isComplete);
  $("#lessonStatus").style.display = "none";
  const finalSubchapterComplete = isComplete && state.learningSubchapterIndex === subchapters.length - 1;
  $("#lessonComplete").innerHTML = finalSubchapterComplete ? `Semua subbab dipahami <span>✓</span>` : isComplete ? `Lanjut ke subbab berikutnya <span>→</span>` : `Tandai sudah paham <span>✓</span>`;
  $("#lessonComplete").disabled = finalSubchapterComplete;
  $("#lessonPrevious").disabled = state.learningSubchapterIndex === 0;

  const supports = [
    ...(room.formulas || []).slice(0, 2).map(item => ({
      title: item.name,
      value: item.expression,
      description: item.description,
    })),
    ...(room.common_mistakes || []).slice(0, 2).map((item, index) => ({
      title: index ? "Kesalahan lain" : "Waspadai kesalahan ini",
      value: "",
      description: item,
    })),
  ].slice(0, 3);
  $("#lessonFormulaBlock").innerHTML = supports.length ? supports.map(item => `
    <div class="lesson-support-item"><strong>${escapeHtml(item.title)}</strong>${item.value ? `<code>${escapeHtml(item.value)}</code>` : ""}<p>${escapeHtml(item.description)}</p></div>
  `).join("") : "";
  $("#lessonFormulaBlock").hidden = !supports.length;

  renderLearningVideos(state.learningVideoCache[learningVideoKey()] || null);
}

async function openLearning(topicId) {
  try {
    const result = await api(`/api/topics/${topicId}/learning`);
    state.currentTopic = result.topic;
    state.learningRoom = result.room;
    state.learningCheckpoint = result.checkpoint;
    state.learningSubchapterIndex = Math.round(clamp(
      result.checkpoint?.subchapter_index || 0,
      0,
      Math.max(0, result.room.subchapters.length - 1),
    ));
    renderLearningRoom();
    await persistLearningCheckpoint("learn");
    setView("learn");
    void loadLearningVideos();
  } catch (error) { showToast(error.message); }
}

async function selectLearningSubchapter(index) {
  if (!state.learningRoom) return;
  state.learningSubchapterIndex = Math.round(clamp(index, 0, state.learningRoom.subchapters.length - 1));
  await persistLearningCheckpoint("learn");
  renderLearningRoom();
  void loadLearningVideos();
  window.scrollTo({ top: 0, behavior: "smooth" });
}

async function completeLearningSubchapter() {
  const completed = new Set(state.learningCheckpoint?.completed_subchapters || []);
  const completedIndex = state.learningSubchapterIndex;
  const newlyCompleted = !completed.has(completedIndex);
  completed.add(completedIndex);
  state.learningCheckpoint.completed_subchapters = [...completed];
  const hasNext = state.learningSubchapterIndex < state.learningRoom.subchapters.length - 1;
  if (hasNext) state.learningSubchapterIndex += 1;
  await persistLearningCheckpoint(hasNext ? "learn" : "complete");
  renderLearningRoom();
  if (newlyCompleted) {
    const row = document.querySelector(`[data-learning-subchapter="${completedIndex}"]`);
    row?.classList.add("just-completed");
  }
  showToast(hasNext ? "Subbab dipahami. Lanjut ke bagian berikutnya." : "Semua subbab sudah dipelajari. Kamu siap latihan.", newlyCompleted);
}

function discussCurrentSubchapter() {
  const lesson = currentLearningSubchapter();
  if (!lesson) return;
  openAssistant();
  $("#assistantInput").value = `Saya sedang belajar subbab “${lesson.title}” dengan tujuan “${lesson.objective}”. Ajak saya diskusi dari konsep paling dasar, pakai contoh sederhana, dan jangan langsung memberi soal atau jawaban akhir.`;
  $("#assistantInput").focus();
}

async function startCurrentLessonPractice() {
  const lesson = currentLearningSubchapter();
  if (!lesson || !state.currentTopic) return;
  const button = $("#startLessonPractice");
  const original = button.innerHTML;
  button.disabled = true;
  button.textContent = "Menyiapkan latihan subbab…";
  try {
    await persistLearningCheckpoint("practice");
    let focusedQuestion = null;
    if (state.health.ai_enabled) {
      try {
        focusedQuestion = await api(`/api/topics/${state.currentTopic.id}/questions/generate`, {
          method: "POST",
          body: JSON.stringify({ mode: "fresh", focus: `${lesson.title}. Tujuan: ${lesson.objective}` }),
        });
      } catch (_) {
        showToast("AI belum bisa membuat variasi baru. Soal terverifikasi yang tersedia tetap dipakai.");
      }
    }
    await startPractice(state.currentTopic.id, "practice", focusedQuestion);
  } catch (error) {
    showToast(error.message);
  } finally {
    button.disabled = false;
    button.innerHTML = original;
  }
}

function enterPractice(topic, resources, session, question, mode) {
  state.currentTopic = topic;
  state.currentQuestion = question;
  state.sessionId = session.id;
  state.attemptId = null;
  state.hintLevel = 0;
  state.imageFile = null;
  state.mode = mode;

  renderSessionArt("practiceArt", topic);
  $("#practiceSubject").textContent = topic.subject_name;
  $("#practiceLevel").textContent = topic.level;
  $("#practiceMode").textContent = mode === "review" ? "Review" : "Latihan";
  $("#practiceTopic").textContent = topic.title;
  $("#practiceMasteryLabel").textContent = `Penguasaan ${percent(topic.mastery)}`;
  $("#practiceMasteryBar").style.width = percent(topic.mastery);
  const selectedLesson = mode === "practice" && state.learningRoom && state.currentTopic?.id === topic.id ? currentLearningSubchapter() : null;
  $("#objectiveList").innerHTML = selectedLesson
    ? `<li><strong>${escapeHtml(selectedLesson.title)}</strong><br><small>${escapeHtml(selectedLesson.objective)}</small></li>`
    : topic.objectives.map(item => `<li>${escapeHtml(item)}</li>`).join("");
  $("#resourceLinks").innerHTML = resources.resources.map(resource => resource.url ? `<a class="resource-link" href="${escapeHtml(resource.url)}" target="_blank" rel="noopener"><span>${escapeHtml(resource.label)}</span><span>↗</span></a>` : `<div class="resource-link"><span>${escapeHtml(resource.label)}</span><span>✓</span></div>`).join("");
  $("#practiceBackButton").textContent = mode === "practice" && state.learningRoom ? "← Kembali ke materi" : "← Kembali ke peta";
  resetQuestionUI();
  setView("practice");
}

async function startPractice(topicId, mode = "practice", questionOverride = null) {
  try {
    const [topic, resources, session] = await Promise.all([
      api(`/api/topics/${topicId}`),
      api(`/api/topics/${topicId}/resources`),
      api("/api/sessions", { method: "POST", body: JSON.stringify({ topic_id: Number(topicId), mode }) }),
    ]);
    enterPractice(topic, resources, session, questionOverride || session.question, mode);
  } catch (error) { showToast(error.message); }
}

async function resumePractice(sessionId) {
  try {
    const session = await api(`/api/sessions/${sessionId}/resume`);
    const [topic, resources] = await Promise.all([
      api(`/api/topics/${session.topic_id}`),
      api(`/api/topics/${session.topic_id}/resources`),
    ]);
    enterPractice(topic, resources, session, session.question, session.mode || "practice");
  } catch (error) { showToast(error.message); }
}

function resetQuestionUI() {
  const question = state.currentQuestion;
  let generationMeta = question.generation_meta || {};
  if (typeof generationMeta === "string") {
    try { generationMeta = JSON.parse(generationMeta); } catch (_) { generationMeta = {}; }
  }
  const sourceChecked = Boolean(generationMeta.research?.used);
  const origin = question.origin === "ai" ? ` · AI DINAMIS${sourceChecked ? " · SOURCE CHECKED" : ""}` : "";
  $("#questionNumber").textContent = `SOAL #${question.id} · TINGKAT ${question.difficulty}${origin}`;
  $("#questionPrompt").textContent = question.prompt;
  const sources = Array.isArray(generationMeta.sources) ? generationMeta.sources : [];
  const evidence = generationMeta.evidence || {};
  const sourceBox = $("#questionSources");
  sourceBox.innerHTML = "";
  sourceBox.classList.toggle("hidden", !sources.length && !evidence.label);
  if (sources.length) {
    const label = document.createElement("span");
    label.textContent = "AI memeriksa: ";
    sourceBox.appendChild(label);
    sources.slice(0, 3).forEach((source, index) => {
      if (!source?.url) return;
      if (index) sourceBox.appendChild(document.createTextNode(" · "));
      const link = document.createElement("a");
      link.href = source.url;
      link.target = "_blank";
      link.rel = "noopener";
      link.textContent = source.title || source.domain || "sumber resmi";
      sourceBox.appendChild(link);
    });
  }
  if (evidence.label) {
    const badge = document.createElement("strong");
    badge.className = `verification-pill ${evidence.status || "needs_review"}`;
    badge.textContent = evidence.label;
    sourceBox.appendChild(badge);
  }
  $("#answerInput").value = "";
  $("#answerInput").disabled = false;
  $("#imageInput").value = "";
  $("#imagePreview").classList.add("hidden");
  $("#imagePreview").innerHTML = "";
  $("#feedbackCard").classList.add("hidden");
  $("#hintContent").classList.add("hidden");
  $("#nextButton").classList.add("hidden");
  $("#hintButton").classList.remove("hidden");
  state.imageFile = null;
  state.attemptId = null;
  state.hintLevel = 0;
}

async function generateAdaptiveQuestion(mode = "fresh") {
  if (!state.currentTopic) return showToast("Pilih topik dulu.");
  if (!state.health.ai_enabled) {
    openAssistant();
    return showToast("AI Assistant masih offline. Aktifkan API key untuk membuat soal dinamis.");
  }
  const button = $("#refreshQuestionButton");
  button.disabled = true;
  button.textContent = "AI menyusun…";
  try {
    state.currentQuestion = await api(`/api/topics/${state.currentTopic.id}/questions/generate`, {
      method: "POST",
      body: JSON.stringify({
        mode,
        avoid_question_id: state.currentQuestion?.id || null,
        difficulty: null,
      }),
    });
    resetQuestionUI();
    showToast(mode === "remix" ? "AI membuat variasi baru pada konsep yang sama." : "AI membuat soal adaptif baru.");
    window.scrollTo({ top: 0, behavior: "smooth" });
  } catch (error) { showToast(error.message); }
  finally {
    button.disabled = false;
    button.textContent = "↻ AI buat variasi baru";
  }
}

async function submitAnswer(event) {
  event.preventDefault();
  if (!state.currentQuestion) return;
  const answer = $("#answerInput").value.trim();
  if (!answer && !state.imageFile) return showToast("Tulis jawaban atau upload foto dulu.");
  const button = $("#submitAnswer");
  button.disabled = true;
  button.textContent = "Sedang mengoreksi…";
  try {
    let result;
    if (state.imageFile) {
      const form = new FormData();
      form.append("question_id", state.currentQuestion.id);
      form.append("session_id", state.sessionId);
      form.append("answer", answer);
      form.append("file", state.imageFile);
      result = await api("/api/attempts/image", { method: "POST", body: form });
    } else {
      result = await api("/api/attempts", { method: "POST", body: JSON.stringify({ question_id: state.currentQuestion.id, session_id: state.sessionId, answer, source: "web" }) });
    }
    state.attemptId = result.attempt.id;
    state.currentTopic.mastery = result.attempt.mastery;
    renderFeedback(result);
  } catch (error) { showToast(error.message); }
  finally {
    button.disabled = false;
    button.innerHTML = `Koreksi jawaban <span>→</span>`;
  }
}

function renderFeedback(result) {
  const correct = result.analysis.correct;
  const blocked = result.analysis.mode === "blocked";
  const card = $("#feedbackCard");
  card.classList.remove("hidden");
  card.classList.toggle("correct", correct);
  card.classList.toggle("blocked", blocked);
  $("#feedbackIcon").textContent = correct ? "✓" : blocked ? "?" : "!";
  $("#feedbackStatus").textContent = blocked ? "Penilaian dihentikan" : correct ? "Jawaban benar" : `Periksa lagi · ${errorLabel(result.analysis.error_type)}`;
  $("#feedbackTitle").textContent = blocked ? "Foto belum cukup jelas untuk dinilai." : correct ? "Benar. Sekarang jelaskan alasannya." : "Ada bagian yang perlu kamu perbaiki.";
  $("#feedbackText").textContent = result.analysis.feedback;
  $("#errorLocation").textContent = result.analysis.error_location;
  $("#errorLocation").classList.toggle("hidden", correct);
  const verification = result.analysis.verification || { status: "needs_review", label: "Perlu diperiksa" };
  const badges = $("#verificationBadges");
  badges.innerHTML = "";
  const badge = document.createElement("span");
  badge.className = `verification-pill ${verification.status || "needs_review"}`;
  badge.textContent = verification.label || "Perlu diperiksa";
  badge.title = Array.isArray(verification.checks) ? verification.checks.join(" · ") : "";
  badges.appendChild(badge);
  $("#hintButton").classList.toggle("hidden", correct || blocked);
  $("#retryButton").classList.toggle("hidden", !blocked && correct);
  $("#nextButton").classList.toggle("hidden", blocked || !correct);
  $("#nextButton").textContent = "Soal berikutnya →";
  $("#practiceMasteryLabel").textContent = `Penguasaan ${percent(result.attempt.mastery)}`;
  $("#practiceMasteryBar").style.width = percent(result.attempt.mastery);
  card.scrollIntoView({ behavior: "smooth", block: "center" });
}

async function revealHint() {
  if (!state.attemptId) return;
  const button = $("#hintButton");
  button.disabled = true;
  try {
    const result = await api("/api/hints", { method: "POST", body: JSON.stringify({ attempt_id: state.attemptId }) });
    state.hintLevel = result.level;
    const content = $("#hintContent");
    content.classList.remove("hidden");
    content.innerHTML = `<strong>Hint level ${result.level}${result.is_full_solution ? " · solusi lengkap" : ""}</strong><br>${escapeHtml(result.hint)}`;
    button.textContent = result.can_request_more ? `Buka hint level ${result.level + 1}` : "Semua hint sudah dibuka";
    button.disabled = !result.can_request_more;
  } catch (error) { showToast(error.message); button.disabled = false; }
}

async function nextQuestion() {
  try {
    if (state.health.ai_enabled) {
      await generateAdaptiveQuestion("fresh");
    } else {
      state.currentQuestion = await api(`/api/topics/${state.currentTopic.id}/next-question`);
      resetQuestionUI();
      window.scrollTo({ top: 0, behavior: "smooth" });
    }
  } catch (error) { showToast(error.message); }
}

async function runTeachback() {
  const explanation = $("#teachbackInput").value.trim();
  if (!state.currentTopic || explanation.length < 3) return showToast("Jelaskan dulu dengan bahasamu sendiri.");
  const button = $("#teachbackButton");
  button.disabled = true;
  button.textContent = "Sedang menilai…";
  try {
    const result = await api("/api/teachback", { method: "POST", body: JSON.stringify({ topic_id: state.currentTopic.id, explanation }) });
    const output = $("#teachbackResult");
    output.classList.remove("hidden");
    output.innerHTML = `<strong>Skor pemahaman ${percent(result.analysis.score)}</strong><br>${escapeHtml(result.analysis.feedback)}<br><br><span style="color:var(--lime)">Pertanyaan lanjut:</span> ${escapeHtml(result.analysis.follow_up_question)}`;
  } catch (error) { showToast(error.message); }
  finally { button.disabled = false; button.textContent = "Nilai pemahaman"; }
}

function startVoice() {
  const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!Recognition) return showToast("Browser ini belum mendukung speech-to-text. Kamu masih bisa mengetik penjelasannya.");
  const recognition = new Recognition();
  recognition.lang = "id-ID";
  recognition.interimResults = true;
  const button = $("#voiceButton");
  button.textContent = "● Mendengarkan…";
  recognition.onresult = event => {
    $("#teachbackInput").value = [...event.results].map(result => result[0].transcript).join(" ");
  };
  recognition.onerror = () => showToast("Rekaman suara tidak terbaca.");
  recognition.onend = () => { button.textContent = "● Rekam penjelasan"; };
  recognition.start();
}

async function exportPack() {
  if (!state.currentTopic) return;
  const button = $("#exportButton");
  const label = button.querySelector("strong");
  button.disabled = true;
  label.textContent = "Menyusun catatan…";
  try {
    const result = await api(`/api/topics/${state.currentTopic.id}/export`, { method: "POST" });
    showCompleteNote(result);
    showToast("Catatan final sudah jadi dan tersimpan.");
  } catch (error) { showToast(error.message); }
  finally { button.disabled = false; label.textContent = "Buat catatan lengkap"; }
}

async function finishSession() {
  if (!state.sessionId) return;
  const button = $("#finishSessionButton");
  button.disabled = true;
  try {
    const result = await api(`/api/sessions/${state.sessionId}/finish-and-export`, { method: "POST" });
    showToast("Sesi selesai. Catatan lengkap dan progres sudah disimpan.");
    await refreshData();
    setView("dashboard");
    showCompleteNote(result);
  } catch (error) { showToast(error.message); }
  finally { button.disabled = false; }
}

async function refreshData() {
  [state.dashboard, state.subjects, state.topics, state.due] = await Promise.all([
    api("/api/dashboard"), api("/api/subjects"), api("/api/topics"), api("/api/reviews/due"),
  ]);
  renderDashboard(); renderSubjects(); renderFilters(); renderTopics(); renderReviews(); renderProgress();
}

document.addEventListener("keydown", event => {
  if ((event.key === "Enter" || event.key === " ") && event.target.matches?.(".topic-card, .subject-card, .cur-card")) {
    event.preventDefault();
    event.target.click();
  }
});

document.addEventListener("click", async event => {
  const nav = event.target.closest("[data-view]");
  if (nav) return setView(nav.dataset.view);
  const jump = event.target.closest("[data-jump]");
  if (jump) return setView(jump.dataset.jump);
  const subject = event.target.closest(".subject-card[data-subject]");
  if (subject) {
    // Klik kartu subjek: langsung buka halaman belajar topik lanjutan/pertama
    // subjek itu — bukan lempar ke peta kurikulum.
    const slug = subject.dataset.subject;
    const subjectTopics = state.topics.filter(item => item.subject_slug === slug && item.curriculum_role === "core");
    const started = subjectTopics.filter(item => item.mastery > 0);
    const target = (started.length
      ? [...started].sort((a, b) => a.mastery - b.mastery)[0]
      : [...subjectTopics].sort((a, b) => a.grade - b.grade || a.order_index - b.order_index)[0]);
    if (target) {
      await openLearning(target.id);
    }
    return;
  }
  const chapterLink = event.target.closest("[data-cur-chapter]");
  if (chapterLink) {
    const chapter = document.getElementById(`cur-chapter-${chapterLink.dataset.curChapter}`);
    if (chapter) {
      chapter.open = true;
      chapter.querySelector("summary").focus({ preventScroll: true });
      chapter.scrollIntoView({ block: "start" });
    }
    return;
  }
  const curriculumHome = event.target.closest("[data-curriculum-home]");
  if (curriculumHome) {
    state.topicLevel = "all";
    state.topicGrade = "all";
    state.subjectFilter = "all";
    renderFilters(); renderTopics(); return;
  }
  const curriculumSubjects = event.target.closest("[data-curriculum-subjects]");
  if (curriculumSubjects) {
    state.subjectFilter = "all";
    renderFilters(); renderTopics(); return;
  }
  const curriculumGrades = event.target.closest("[data-curriculum-grades]");
  if (curriculumGrades) {
    state.topicGrade = "all";
    state.subjectFilter = "all";
    renderFilters(); renderTopics(); return;
  }
  const curriculumLevel = event.target.closest("[data-curriculum-level]");
  if (curriculumLevel) {
    state.topicLevel = curriculumLevel.dataset.curriculumLevel;
    state.topicGrade = "all";
    renderFilters(); renderTopics(); return;
  }
  const curriculumGrade = event.target.closest("[data-curriculum-grade]");
  if (curriculumGrade) {
    state.topicGrade = curriculumGrade.dataset.curriculumGrade;
    state.topicLevel = levelForGrade(state.topicGrade);
    renderFilters(); renderTopics(); return;
  }
  const curriculumSubject = event.target.closest("[data-curriculum-subject]");
  if (curriculumSubject) {
    state.subjectFilter = curriculumSubject.dataset.curriculumSubject;
    renderFilters(); renderTopics(); return;
  }
  const curReset = event.target.closest("[data-cur-reset]");
  if (curReset) {
    state.topicLevel = "all";
    state.topicGrade = "all";
    state.subjectFilter = "all";
    renderTopics(); return;
  }
  const learningTopic = event.target.closest("[data-open-learning]");
  if (learningTopic) {
    const original = learningTopic.innerHTML;
    if (learningTopic.tagName === "BUTTON") {
      learningTopic.disabled = true;
      learningTopic.textContent = "Membuka materi…";
    }
    await openLearning(Number(learningTopic.dataset.openLearning));
    if (learningTopic.tagName === "BUTTON") {
      learningTopic.disabled = false;
      learningTopic.innerHTML = original;
    }
    return;
  }
  const learningSubchapter = event.target.closest("[data-learning-subchapter]");
  if (learningSubchapter) return selectLearningSubchapter(Number(learningSubchapter.dataset.learningSubchapter));
  const resume = event.target.closest("[data-resume-session]");
  if (resume) {
    const original = resume.innerHTML;
    resume.disabled = true;
    resume.textContent = "Membuka proses…";
    await resumePractice(Number(resume.dataset.resumeSession));
    resume.disabled = false;
    resume.innerHTML = original;
    return;
  }
  const start = event.target.closest("[data-start-topic]");
  if (start) {
    const original = start.innerHTML;
    start.disabled = true;
    const topicId = Number(start.dataset.startTopic);
    const currentSession = state.dashboard.active_session;
    const isCurrentTopic = currentSession && Number(currentSession.topic_id) === topicId;
    start.textContent = isCurrentTopic ? "Membuka proses…" : "Menyiapkan sesi…";
    if (isCurrentTopic) {
      await resumePractice(Number(currentSession.id));
    } else {
      await startPractice(topicId, start.dataset.mode || "practice");
    }
    start.disabled = false;
    start.innerHTML = original;
    return;
  }
  const assistantPrompt = event.target.closest("[data-assistant-prompt]");
  if (assistantPrompt) return sendAssistantPrompt(assistantPrompt.dataset.assistantPrompt);
  const desktopApp = event.target.closest("[data-desktop-app]");
  if (desktopApp) return selectDesktopApp(desktopApp.dataset.desktopApp);
  const desktopExample = event.target.closest("[data-desktop-example]");
  if (desktopExample) {
    $("#desktopInstruction").value = desktopExample.dataset.desktopExample;
    if (desktopExample.textContent.includes("Excel")) selectDesktopApp("excel");
    if (desktopExample.textContent.includes("slide")) selectDesktopApp("powerpoint");
    $("#desktopInstruction").focus();
    return;
  }
  const desktopHistory = event.target.closest("[data-desktop-history]");
  if (desktopHistory) {
    const plan = state.desktopHistory.find(item => item.plan_id === desktopHistory.dataset.desktopHistory);
    if (plan) renderDesktopPlan(plan);
    return;
  }
});

$("#answerForm").addEventListener("submit", submitAnswer);
$("#hintButton").addEventListener("click", revealHint);
$("#retryButton").addEventListener("click", () => { $("#feedbackCard").classList.add("hidden"); $("#answerInput").focus(); });
$("#nextButton").addEventListener("click", nextQuestion);
$("#refreshQuestionButton").addEventListener("click", () => generateAdaptiveQuestion("remix"));
$("#teachbackButton").addEventListener("click", runTeachback);
$("#voiceButton").addEventListener("click", startVoice);
$("#exportButton").addEventListener("click", exportPack);
$("#noteExport").addEventListener("click", downloadNoteOutput);
$("#finishSessionButton").addEventListener("click", finishSession);
$("#lessonPrevious").addEventListener("click", () => selectLearningSubchapter(state.learningSubchapterIndex - 1));
$("#lessonDiscuss").addEventListener("click", discussCurrentSubchapter);
$("#lessonComplete").addEventListener("click", () => completeLearningSubchapter().catch(error => showToast(error.message)));
$("#startLessonPractice").addEventListener("click", startCurrentLessonPractice);
$("#practiceBackButton").addEventListener("click", async () => {
  if (state.mode === "practice" && state.learningRoom && state.currentTopic) {
    await persistLearningCheckpoint("learn");
    renderLearningRoom();
    setView("learn");
  } else {
    setView(state.mode === "review" ? "progress" : "curriculum");
  }
});
$("#profileButton").addEventListener("click", () => {
  resetProfilePhotoDraft();
  renderProfileIdentity();
  $("#profileDialog").showModal();
});
$("[data-close-profile]").addEventListener("click", () => {
  resetProfilePhotoDraft();
  $("#profileDialog").close();
});
$$('[data-close-note]').forEach(button => button.addEventListener("click", () => $("#noteDialog").close()));
$("#mobileMenu").addEventListener("click", () => $(".sidebar").classList.toggle("open"));
$("#assistantToggle").addEventListener("click", () => $("#assistantPanel").classList.contains("open") ? closeAssistant() : openAssistant());
$("#assistantClose").addEventListener("click", closeAssistant);
$("#assistantWide").addEventListener("click", () => {
  const panel = $("#assistantPanel");
  const wide = panel.classList.toggle("wide");
  const button = $("#assistantWide");
  button.setAttribute("aria-pressed", String(wide));
  button.setAttribute("aria-label", wide ? "Kembalikan lebar AI Assistant" : "Lebarkan AI Assistant");
  button.title = wide ? "Mode normal" : "Mode lebar";
  button.textContent = wide ? "⤡" : "⤢";
});
$("#assistantToolsToggle").addEventListener("click", () => {
  const tools = $("#assistantTools");
  const collapsed = tools.classList.toggle("is-collapsed");
  $("#assistantToolsToggle").setAttribute("aria-expanded", String(!collapsed));
});
function collapseTutorIdeas() {
  $("#assistantTools").classList.add("is-collapsed");
  $("#assistantToolsToggle").setAttribute("aria-expanded", "false");
}
document.addEventListener("click", event => {
  if (!event.target.closest("#assistantTools") || event.target.closest("[data-assistant-prompt]")) collapseTutorIdeas();
});
$("#assistantPanel").addEventListener("keydown", event => {
  if (event.key !== "Escape") return;
  if (!$("#assistantTools").classList.contains("is-collapsed")) {
    collapseTutorIdeas();
    $("#assistantToolsToggle").focus();
  } else closeAssistant();
});
$("#assistantExport").addEventListener("click", downloadAssistantOutput);
$("#assistantFileInput").addEventListener("change", event => {
  const file = event.target.files[0] || null;
  if (!file) {
    state.assistantFile = null;
    return renderAssistantAttachment();
  }
  const extension = `.${file.name.split(".").pop()?.toLowerCase() || ""}`;
  const allowed = [".jpg", ".jpeg", ".png", ".webp", ".pdf", ".docx", ".pptx", ".html", ".htm"];
  const image = [".jpg", ".jpeg", ".png", ".webp"].includes(extension);
  const limit = image ? 12 * 1024 * 1024 : 20 * 1024 * 1024;
  if (!allowed.includes(extension)) {
    event.target.value = "";
    return showToast("Gunakan JPG, PNG, WEBP, PDF, DOCX, PPTX, atau HTML.");
  }
  if (file.size > limit) {
    event.target.value = "";
    return showToast(image ? "Gambar maksimal 12 MB." : "Dokumen maksimal 20 MB.");
  }
  state.assistantFile = file;
  renderAssistantAttachment();
});
$("#assistantForm").addEventListener("submit", event => {
  event.preventDefault();
  sendAssistantPrompt($("#assistantInput").value);
});
$("#desktopPlanForm").addEventListener("submit", event => {
  event.preventDefault();
  requestDesktopPlan();
});
$$('input[name="desktopQuality"]').forEach(input => input.addEventListener("change", () => selectDesktopApp(state.desktopApp)));
$("#desktopExecuteButton").addEventListener("click", executeDesktopPlan);
$("#desktopEmergencyStop").addEventListener("click", emergencyStopDesktop);
$("#videoProjectForm").addEventListener("submit", createVideoProject);
$("#videoSourceInput").addEventListener("change", event => {
  const file = event.target.files[0];
  $("#videoFileName").textContent = file ? `${file.name} · ${formatFileSize(file.size)}` : "MP4, MOV, MKV, AVI, MTS, WEBM, atau M4V";
});
$("#desktopClearHistory").addEventListener("click", () => {
  if (!state.desktopHistory.length) return;
  if (!window.confirm("Hapus riwayat rencana Desktop Agent yang tersimpan di browser ini?")) return;
  localStorage.removeItem(DESKTOP_HISTORY_KEY);
  state.desktopHistory = [];
  state.desktopPlan = null;
  $("#desktopPlanResult").classList.add("hidden");
  renderDesktopHistory();
  showToast("Riwayat lokal Desktop Agent dihapus.");
});

// Filter pill: jenjang → kelas → pelajaran. Pilihan yang masih berlaku di cakupan baru dipertahankan.
function firstGradeOfLevel(level) {
  return curriculumGrades.find(item => item.level === level
    && state.topics.some(topic => topic.curriculum_role === "core" && topicBelongsToGrade(topic, item.grade)))?.grade;
}
document.addEventListener("change", event => {
  const select = event.target.closest?.("[data-cur-select]");
  if (!select) return;
  const value = select.value;
  if (select.dataset.curSelect === "level") {
    state.topicLevel = value;
    state.topicGrade = value === "all" ? "all" : String(firstGradeOfLevel(value) ?? "all");
  } else if (select.dataset.curSelect === "grade") {
    state.topicGrade = value;
    if (value !== "all") state.topicLevel = levelForGrade(value);
  } else {
    state.subjectFilter = value;
  }
  renderTopics();
});
["#curLevelSel", "#curGradeSel", "#curSubjectSel"].forEach(selector => enhanceDropdown($(selector)));
$("#dailyCard").addEventListener("click", () => {
  $("#profileButton").click();
  $("#profileGoalInput").focus();
});
$("#accountName").addEventListener("click", () => $("#profileButton").click());
$("#appAvatar")?.addEventListener("click", () => $("#profileButton").click());

// Menit belajar aktif → kartu Target Harian. Hanya terhitung saat tab terlihat, ada interaksi
// dalam 5 menit terakhir, dan yang terbuka adalah ruang belajar / latihan / belajar bebas.
const STUDY_VIEWS = new Set(["learn", "practice", "free-study"]);
const HEARTBEAT_MS = 15000;
const IDLE_LIMIT_MS = 5 * 60 * 1000;
let lastInteractionAt = Date.now();
let lastHeartbeatAt = Date.now();
["pointerdown", "keydown", "wheel", "touchstart", "scroll"].forEach(name =>
  window.addEventListener(name, () => { lastInteractionAt = Date.now(); }, { passive: true, capture: true }));
window.setInterval(async () => {
  const now = Date.now();
  const elapsed = Math.min(60, Math.round((now - lastHeartbeatAt) / 1000));
  lastHeartbeatAt = now;
  if (elapsed < 1 || document.visibilityState !== "visible") return;
  if (!STUDY_VIEWS.has(state.currentView) || now - lastInteractionAt > IDLE_LIMIT_MS) return;
  try {
    const result = await api("/api/activity/heartbeat", { method: "POST", body: JSON.stringify({ seconds: elapsed }) });
    if (state.dashboard) {
      state.dashboard.study_seconds_today = result.seconds_today;
      renderDailyTarget();
    }
  } catch (_) { /* pencatatan menit bersifat best-effort */ }
}, HEARTBEAT_MS);
$("#topicLevelFilter")?.addEventListener("change", event => {
  const value = event.target.value;
  if (value === "all") {
    state.topicLevel = "all";
    state.topicGrade = "all";
  } else if (value.startsWith("level-")) {
    state.topicLevel = value.replace("level-", "");
    state.topicGrade = "all";
  } else {
    state.topicGrade = value;
    state.topicLevel = levelForGrade(value);
  }
  state.subjectFilter = "all";
  renderFilters();
  renderTopics();
});
$("#imageInput").addEventListener("change", event => {
  state.imageFile = event.target.files[0] || null;
  const preview = $("#imagePreview");
  if (!state.imageFile) return preview.classList.add("hidden");
  preview.innerHTML = `<img src="${URL.createObjectURL(state.imageFile)}" alt="Pratinjau foto jawaban">`;
  preview.classList.remove("hidden");
});
$("#profilePhotoInput").addEventListener("change", event => {
  const file = event.target.files[0] || null;
  if (!file) return;
  if (!["image/jpeg", "image/png", "image/webp"].includes(file.type)) {
    event.target.value = "";
    return showToast("Gunakan foto JPG, PNG, atau WEBP.");
  }
  if (file.size > 5 * 1024 * 1024) {
    event.target.value = "";
    return showToast("Ukuran foto profil maksimal 5 MB.");
  }
  if (state.profilePhotoPreviewUrl) URL.revokeObjectURL(state.profilePhotoPreviewUrl);
  state.profilePhotoFile = file;
  state.profilePhotoPreviewUrl = URL.createObjectURL(file);
  state.profilePhotoZoom = 1;
  state.profilePhotoPositionX = 0;
  state.profilePhotoPositionY = 0;
  state.profilePhotoEditorOpen = true;
  renderProfileIdentity();
});
$("#profilePhotoEdit").addEventListener("click", () => {
  if (!profilePhotoSource()) return $("#profilePhotoInput").click();
  state.profilePhotoEditorOpen = true;
  updateProfileCropEditor();
});
$("#profilePhotoEditDone").addEventListener("click", () => {
  state.profilePhotoEditorOpen = false;
  updateProfileCropEditor();
});
$("#profilePhotoZoomOut").addEventListener("click", () => adjustProfilePhotoZoom(-.1));
$("#profilePhotoZoomIn").addEventListener("click", () => adjustProfilePhotoZoom(.1));
$("#profilePhotoCenter").addEventListener("click", () => {
  state.profilePhotoZoom = 1;
  state.profilePhotoPositionX = 0;
  state.profilePhotoPositionY = 0;
  updateProfileCropEditor();
  renderProfileImage($("#profilePhotoPreview"), state.profile, state.profilePhotoPreviewUrl, 1, 0, 0);
});
let profileCropDrag = null;
$("#profilePhotoCropArea").addEventListener("pointerdown", event => {
  if (!profilePhotoSource()) return;
  profileCropDrag = { x: event.clientX, y: event.clientY, positionX: state.profilePhotoPositionX, positionY: state.profilePhotoPositionY };
  event.currentTarget.setPointerCapture(event.pointerId);
  event.currentTarget.classList.add("dragging");
});
$("#profilePhotoCropArea").addEventListener("pointermove", event => {
  if (!profileCropDrag) return;
  const rect = event.currentTarget.getBoundingClientRect();
  state.profilePhotoPositionX = clamp(profileCropDrag.positionX + ((event.clientX - profileCropDrag.x) / rect.width * 100), -100, 100);
  state.profilePhotoPositionY = clamp(profileCropDrag.positionY + ((event.clientY - profileCropDrag.y) / rect.height * 100), -100, 100);
  updateProfileCropEditor();
  renderProfileImage($("#profilePhotoPreview"), state.profile, state.profilePhotoPreviewUrl, state.profilePhotoZoom, state.profilePhotoPositionX, state.profilePhotoPositionY);
});
const stopProfileCropDrag = event => {
  profileCropDrag = null;
  event.currentTarget.classList.remove("dragging");
};
$("#profilePhotoCropArea").addEventListener("pointerup", stopProfileCropDrag);
$("#profilePhotoCropArea").addEventListener("pointercancel", stopProfileCropDrag);
$("#profilePhotoCropArea").addEventListener("wheel", event => {
  event.preventDefault();
  adjustProfilePhotoZoom(event.deltaY < 0 ? .08 : -.08);
}, { passive: false });
$("#profilePhotoRemove").addEventListener("click", async () => {
  const button = $("#profilePhotoRemove");
  button.disabled = true;
  try {
    state.profile = await api("/api/profile/photo", { method: "DELETE" });
    resetProfilePhotoDraft();
    renderProfileIdentity();
    showToast("Foto profil dihapus.");
  } catch (error) { showToast(error.message); }
  finally { button.disabled = false; }
});
$("#profileForm").addEventListener("submit", async event => {
  event.preventDefault();
  const button = $("#profileSaveButton");
  button.disabled = true;
  try {
    state.profile = await api("/api/profile", { method: "PATCH", body: JSON.stringify({ display_name: $("#profileNameInput").value, daily_goal_minutes: Number($("#profileGoalInput").value), avatar_zoom: state.profilePhotoZoom, avatar_position_x: state.profilePhotoPositionX, avatar_position_y: state.profilePhotoPositionY }) });
    if (state.profilePhotoFile) {
      const form = new FormData();
      form.append("file", state.profilePhotoFile);
      state.profile = await api("/api/profile/photo", { method: "POST", body: form });
    }
    resetProfilePhotoDraft();
    renderProfileIdentity();
    $("#profileDialog").close();
    showToast("Profil belajar disimpan.");
  } catch (error) { showToast(error.message); }
  finally { button.disabled = false; }
});

const nav = document.querySelector(".sidebar .nav")?.cloneNode(true);
if (nav && !document.querySelector(".jl-mobile-nav")) {
  nav.classList.add("jl-mobile-nav");
  nav.querySelector("#navDueCount")?.remove();
  document.querySelector(".mobile-header")?.append(nav);
}

const routableViews = ["dashboard", "curriculum", "library", "progress", "jalur"];
const compactOutline = window.matchMedia("(max-width: 900px)");
function sizeLessonOutline() {
  $("#lessonOutline").open = !compactOutline.matches;
}
sizeLessonOutline();
compactOutline.addEventListener("change", sizeLessonOutline);
const initialHash = location.hash.replace("#", "");
if (routableViews.includes(initialHash)) setView(initialHash);
window.addEventListener("hashchange", () => {
  const next = location.hash.replace("#", "");
  if (routableViews.includes(next) && next !== state.currentView) setView(next);
});
loadAll();
