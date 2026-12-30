(function () {
  "use strict";

  const BASE_STAGES = ["contacted", "qualified", "proposal", "negotiation", "won", "lost"];
  const DEMO_NOTE =
    "Met Rakesh at Acme Traders. He's interested in the ₹15,000 annual plan, wants the proposal by Thursday, and his partner will join the next call. He mentioned he's also talking to Competitor X.";

  const ENGINE_LABELS = {
    deepseek: "DeepSeek",
    openai: "OpenAI",
    groq: "Groq",
    openrouter: "OpenRouter",
    together: "Together",
    fireworks: "Fireworks",
    ollama: "Ollama",
    fallback: "LLM API",
    local: "Local rules",
  };

  const state = {
    rep: "",
    user: null,
    workspace: null,
    role: null,
    profile: { product_name: "GroundVoice", crm_label: "CRM" },
    health: null,
    stats: null,
    activeScreen: "home",

    // Settings sheet state
    settings: {
      open: false,
      fullProfile: null,
      templateSlug: null,
      templates: [],
      members: [],
      googleStatus: null,
      csvFile: null,
      csvPreview: null,
      csvBusy: false,
    },

    // Onboarding wizard state
    onboarding: {
      open: false,
      step: 1,
      fullProfile: null,
      selectedProfile: null,
      selectedSlug: null,
      templates: [],
    },

    // Home & Sample CRM state
    dashboard: null,
    homeMeetingFilter: "all",
    homeKpiView: null, // null | "meetings" | "due"
    homeKpiMeetingFilter: "all",
    crmData: null,
    crmTab: "captures",
    crmSearch: "",
    meetingModalMode: "existing",

    // Log tab state (legacy)
    currentPlan: null,
    selectedCustomerId: null,
    planStartedAt: null,
    mediaRecorder: null,
    audioChunks: [],
    recordStartTs: null,
    recordTimerId: null,
    speechRecognition: null,
    isDictating: false,
    dictationPrefix: "",

    // AI Agent (Coach) tab state
    coachSession: null,
    coachBusy: false,
    coachSyncBusy: false,
    coachLastSyncedId: null,
    coachOpenAccordion: null,
    coachSearchSeq: 0,
    coachRenderedSessionId: null,
    coachRenderedMsgCount: 0,
    coachVoice: {
      active: false,
      phase: "idle", // idle | connecting | listening | thinking | speaking | muted
      muted: false,
      liveMode: false,
      ws: null,
      wsReady: false,
      wsClosingIntentionally: false,
      notesOpen: false,
      notesOpenAccordion: null,
      callStartedAt: null,
      callTimerId: null,
      lastRepCaption: "",
      lastCoachCaption: "",
      stream: null,
      mediaRecorder: null,
      audioCtx: null,
      micSource: null,
      micAnalyser: null,
      workletNode: null,
      workletUrl: null,
      scriptNode: null,
      silentGain: null,
      pcmBuffer: [],
      pcmBufferedSamples: 0,
      analyser: null,
      playbackAudioCtx: null,
      playbackSource: null,
      playbackAnalyser: null,
      waveRafId: null,
      waveFallback: false,
      vadTimerId: null,
      maxTimerId: null,
      resumeTimerId: null,
      audioEl: null,
      preloadedAudio: null,
      abortController: null,
      turnToken: 0,
      callToken: 0,
      bargeInPending: false,
      bargeInTimerId: null,
      bargeInBaseWords: 0,
      lastPartialAt: 0,
      lastPartialWordCount: 0,
    },

    // Pipeline tab state
    deals: [],
    tierFilter: "all",
    activeDealDetail: null,
    showAllDetailNotes: false,

    // Toast timer
    toastTimerId: null,
  };

  const el = (id) => document.getElementById(id);

  // --- Formatting & Helpers ---
  function escapeHtml(val) {
    if (val === null || val === undefined) return "";
    return String(val)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function productName() {
    return (state.profile && state.profile.product_name) || "GroundVoice";
  }

  function crmLabel() {
    return (state.profile && state.profile.crm_label) || "CRM";
  }

  function currentRepName() {
    return (state.user && state.user.name) || state.rep || "";
  }

  function applyBrandLabels() {
    const crm = crmLabel();
    const prod = productName();
    document.querySelectorAll('[data-brand="crm"]').forEach((node) => {
      node.textContent = crm;
    });
    document.querySelectorAll('[data-brand="product"]').forEach((node) => {
      node.textContent = prod;
    });
    const detailCrmBtn = el("btn-detail-open-crm");
    if (detailCrmBtn) {
      detailCrmBtn.textContent = `Open in ${crm}`;
    }
    if (state.dashboard) {
      renderHomeKpis(state.dashboard.kpis);
      if (state.homeKpiView) {
        renderHomeKpiDetail();
      }
    }
    if (state.crmData) {
      renderCrmView();
    }
  }

  function engineDisplayName(engine) {
    return ENGINE_LABELS[engine] || engine || "Local rules";
  }

  function enrichDisplayName(enrich) {
    if (!enrich || enrich === "none") return "none";
    if (enrich === "apollo") return "Apollo";
    if (enrich === "mock-apollo") return "Apollo (demo)";
    return enrich;
  }

  function formatIndustry(ind) {
    if (!ind) return "";
    return String(ind).replace(/_/g, " ");
  }

  function formatInr(amount) {
    if (amount === null || amount === undefined || amount === "") return "";
    const num = Number(amount);
    if (Number.isNaN(num)) return String(amount);
    return "INR " + num.toLocaleString("en-IN");
  }

  function formatShortDate(iso) {
    if (!iso) return "";
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return iso;
    return d.toLocaleDateString("en-IN", { day: "numeric", month: "short" });
  }

  function formatBookedDateTime(iso) {
    if (!iso) return "";
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return iso;
    const datePart = d.toLocaleDateString("en-IN", { day: "numeric", month: "short" });
    const hh = String(d.getHours()).padStart(2, "0");
    const mm = String(d.getMinutes()).padStart(2, "0");
    return `${datePart}, ${hh}:${mm}`;
  }

  function defaultScheduleDateTime() {
    const d = new Date();
    d.setDate(d.getDate() + 1);
    const yyyy = d.getFullYear();
    const mm = String(d.getMonth() + 1).padStart(2, "0");
    const dd = String(d.getDate()).padStart(2, "0");
    return `${yyyy}-${mm}-${dd}T11:00`;
  }

  function initialOf(name) {
    const clean = (name || "").trim();
    return clean ? clean.charAt(0).toUpperCase() : "?";
  }

  function chanceTone(pct) {
    if (pct >= 65) return "high";
    if (pct >= 35) return "mid";
    return "low";
  }

  function chancePillTone(pct) {
    if (pct >= 65) return "accent";
    if (pct >= 35) return "warn";
    return "danger";
  }

  function chanceLabel(tier, pct) {
    if (tier === "A") return "Likely to convert";
    if (tier === "B") return "Possible";
    if (tier === "C") return "Needs work";
    if (pct >= 65) return "Likely to convert";
    if (pct >= 35) return "Possible";
    return "Needs work";
  }

  function chevronRightSvg() {
    return `<svg class="row-chevron" viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="9 18 15 12 9 6"></polyline></svg>`;
  }

  function chevronDownSvg() {
    return `<svg class="accordion-chevron" viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="6 9 12 15 18 9"></polyline></svg>`;
  }

  function showToast(msg, isError) {
    const node = el("toast-live");
    if (!node || !msg) return;
    clearTimeout(state.toastTimerId);
    node.textContent = msg;
    node.classList.toggle("error", Boolean(isError));
    node.classList.remove("hidden");
    state.toastTimerId = setTimeout(() => {
      node.classList.add("hidden");
    }, 3000);
  }

  async function apiJson(url, options) {
    const resp = await fetch(url, options);
    if (resp.status === 401) {
      window.location.replace("/login");
      const err = new Error("Not authenticated");
      err.status = 401;
      throw err;
    }
    let data = null;
    try {
      data = await resp.json();
    } catch (_e) {
      data = null;
    }
    if (!resp.ok) {
      const detail = (data && (data.detail || data.error)) || `Request failed (${resp.status})`;
      const err = new Error(detail);
      err.status = resp.status;
      throw err;
    }
    return data;
  }

  // --- Shared Components ---
  function renderWinChanceHtml({ probability, tier, movement, rescoreId }) {
    const pct = Math.round(Number(probability || 0) * 100);
    const tone = chanceTone(pct);
    const label = chanceLabel(tier, pct);
    const mvPts = Math.round(Number(movement || 0) * 100);

    let deltaHtml = "";
    if (mvPts > 0) {
      deltaHtml = `<span class="win-delta up">▲ ${mvPts} pts</span>`;
    } else if (mvPts < 0) {
      deltaHtml = `<span class="win-delta down">▼ ${Math.abs(mvPts)} pts</span>`;
    }

    const rescoreHtml = rescoreId
      ? `<button id="${escapeHtml(rescoreId)}" class="text-link muted-link" type="button">Re-score</button>`
      : "";

    return `
      <div class="win-block">
        <div class="win-top">
          <div class="win-pct-group">
            <span class="win-pct">${pct}%</span>
            ${deltaHtml}
          </div>
          <div class="win-right">
            <span class="win-label">${escapeHtml(label)}</span>
            ${rescoreHtml}
          </div>
        </div>
        <div class="win-bar-track" role="progressbar" aria-valuenow="${pct}" aria-valuemin="0" aria-valuemax="100" aria-label="Win chance ${pct}%">
          <div class="win-bar-fill ${tone}" style="width:${pct}%"></div>
        </div>
      </div>
    `;
  }

  function renderDriversRowsHtml(drivers) {
    if (!drivers || !drivers.length) {
      return `<div class="caption">No scoring signals available yet.</div>`;
    }
    return drivers
      .slice(0, 3)
      .map((d) => {
        const pct = Math.round(Number(d.impact || 0) * 100);
        const sign = pct >= 0 ? "+" : "";
        const cls = pct >= 0 ? "pos" : "neg";
        return `
          <div class="kv-row">
            <span class="kv-label">${escapeHtml(d.label)}</span>
            <span class="kv-val ${cls}">${sign}${pct}%</span>
          </div>
        `;
      })
      .join("");
  }

  // --- Rep Popover, Auth Boot & Health/Stats ---
  function syncRepUi() {
    const name = (state.user && state.user.name) || state.rep || "";
    const initNode = el("rep-initial");
    const headerNameNode = el("header-user-name");
    const inpNode = el("rep-name-input");
    const metaNode = el("popover-account-meta");
    if (initNode) initNode.textContent = name ? initialOf(name) : "";
    if (headerNameNode) headerNameNode.textContent = name;
    if (inpNode && inpNode.value !== name) inpNode.value = name;
    if (metaNode) {
      const parts = [];
      if (state.workspace && state.workspace.name) parts.push(state.workspace.name);
      if (state.role) parts.push(state.role);
      metaNode.textContent = parts.join(" · ");
    }
  }

  async function loadMe() {
    const resp = await fetch("/api/me");
    if (resp.status === 401) {
      window.location.replace("/login");
      return null;
    }
    if (!resp.ok) {
      window.location.replace("/login");
      return null;
    }
    const me = await resp.json();
    state.user = me.user || null;
    state.workspace = me.workspace || null;
    state.role = me.role || null;
    const rawProf = (me && me.profile) || {};
    state.profile = {
      product_name: (rawProf.product_name && String(rawProf.product_name).trim()) || "GroundVoice",
      crm_label: (rawProf.crm_label && String(rawProf.crm_label).trim()) || "CRM",
    };
    state.rep = (me.user && me.user.name) || "";
    syncRepUi();
    applyBrandLabels();
    renderHomeGreeting();
    return me;
  }

  async function signOut() {
    try {
      await fetch("/api/auth/logout", { method: "POST" });
    } catch (_err) {
      // redirect even on network hiccup
    }
    window.location.replace("/login");
  }

  function toggleRepPopover(forceState) {
    const pop = el("rep-popover");
    const btn = el("btn-rep-chip");
    if (!pop || !btn) return;
    const willOpen = typeof forceState === "boolean" ? forceState : pop.classList.contains("hidden");
    pop.classList.toggle("hidden", !willOpen);
    btn.setAttribute("aria-expanded", String(willOpen));
  }

  async function loadHealthAndStats() {
    try {
      const [health, stats] = await Promise.all([
        apiJson("/api/health"),
        apiJson("/api/stats"),
      ]);
      state.health = health;
      state.stats = stats;
      renderPopoverEngineInfo(health);
      renderPipelineStats(stats);
    } catch (_err) {
      const info = el("popover-engine-info");
      if (info) info.textContent = "AI: Local rules";
    }
  }

  function renderPopoverEngineInfo(health) {
    const info = el("popover-engine-info");
    if (!info || !health) return;
    const llmEngine = (health.engines && health.engines.llm) || "local";
    const enrichEngine = (health.engines && health.engines.enrich) || "mock-apollo";
    const llmLabel = engineDisplayName(llmEngine);
    const enrichLabel = enrichDisplayName(enrichEngine);
    info.textContent = `AI: ${llmLabel} · enrichment: ${enrichLabel}`;
  }

  function renderPipelineStats(stats) {
    const node = el("pipeline-stats");
    if (!node || !stats) return;
    const deals = Number(stats.deals_touched || 0);
    const notes = Number(stats.notes_created || 0);
    const mins = Math.round(Number(stats.minutes_saved || 0));
    node.textContent = `${deals} ${deals === 1 ? "deal" : "deals"} · ${notes} ${notes === 1 ? "note" : "notes"} · ${mins} min saved`;
  }

  async function refreshStatsSilent() {
    try {
      const stats = await apiJson("/api/stats");
      state.stats = stats;
      renderPipelineStats(stats);
    } catch (_e) {
      // ignore background refresh error
    }
    if (state.activeScreen === "home") {
      loadDashboard();
    } else if (state.activeScreen === "crm") {
      loadCrmOverview();
    }
  }

  function syncBodyDockClasses() {
    const coachView = el("coach-session-view");
    const coachDockVisible =
      state.activeScreen === "coach" &&
      Boolean(coachView && !coachView.classList.contains("hidden"));
    document.body.classList.toggle("has-coach-dock", coachDockVisible);
    document.body.classList.remove("has-review-footer");
  }

  // --- Tab Navigation ---
  function switchScreen(screenName) {
    stopCoachVoice();
    const target = screenName === "note" ? "coach" : screenName;
    state.activeScreen = target;
    toggleRepPopover(false);
    closeSettingsSheet();
    closeScheduleSheet();
    closeMeetingModal();
    closeProspectModal();

    const isHome = target === "home";
    const isCoach = target === "coach";
    const isPipeline = target === "pipeline";
    const isCrm = target === "crm";

    const homeEl = el("screen-home");
    const coachEl = el("screen-coach");
    const pipeEl = el("screen-pipeline");
    const crmEl = el("screen-crm");

    if (homeEl) homeEl.classList.toggle("hidden", !isHome);
    if (coachEl) coachEl.classList.toggle("hidden", !isCoach);
    if (pipeEl) pipeEl.classList.toggle("hidden", !isPipeline);
    if (crmEl) crmEl.classList.toggle("hidden", !isCrm);

    const tabs = [
      ["nav-home", isHome],
      ["nav-coach", isCoach],
      ["nav-pipeline", isPipeline],
      ["nav-crm", isCrm],
    ];
    tabs.forEach(([id, active]) => {
      const btn = el(id);
      if (!btn) return;
      btn.classList.toggle("active", active);
      if (active) {
        btn.setAttribute("aria-current", "page");
      } else {
        btn.removeAttribute("aria-current");
      }
    });

    if (isHome) {
      showHomeOverview();
      loadDashboard();
    } else if (isPipeline) {
      el("deal-detail-view").classList.add("hidden");
      el("pipeline-list-view").classList.remove("hidden");
      loadDealsAndStats();
    } else if (isCoach) {
      if (!el("coach-picker-view").classList.contains("hidden")) {
        loadCoachRecentSessions();
      }
    } else if (isCrm) {
      loadCrmOverview();
    }
    syncBodyDockClasses();
  }

  // ===========================================================================
  // TAB 1: COACH
  // ===========================================================================
  async function runCoachCustomerSearch(q) {
    const box = el("coach-customer-results");
    const lbl = el("coach-customers-label");
    if (!box) return;
    const seq = ++state.coachSearchSeq;
    const query = (q || "").trim();
    if (lbl) lbl.textContent = query ? "Matches" : "Recent";

    try {
      const list = await apiJson(`/api/customers?q=${encodeURIComponent(query)}`);
      if (seq !== state.coachSearchSeq) return;
      if (!list || !list.length) {
        box.innerHTML = query
          ? `<div class="list-empty">No matching customers. Try another search or start a conversation above.</div>`
          : `<div class="empty-state-inline"><p class="empty-state-msg">No clients yet — start a conversation above and mention any prospect.</p></div>`;
        return;
      }
      box.innerHTML = list
        .slice(0, 5)
        .map((c) => {
          const subParts = [c.company, formatIndustry(c.industry)].filter(Boolean);
          return `
            <button type="button" class="list-row-btn coach-cust-pick" data-cid="${c.id}">
              <span class="avatar-circle" aria-hidden="true">${escapeHtml(initialOf(c.name))}</span>
              <span class="row-body">
                <span class="row-title" style="display:block;">${escapeHtml(c.name)}</span>
                <span class="row-sub" style="display:block;">${escapeHtml(subParts.join(" · ") || "Customer")}</span>
              </span>
              ${chevronRightSvg()}
            </button>
          `;
        })
        .join("");

      box.querySelectorAll(".coach-cust-pick").forEach((btn) => {
        btn.addEventListener("click", () => {
          startCoachSession(Number(btn.dataset.cid));
        });
      });
    } catch (err) {
      if (seq !== state.coachSearchSeq) return;
      box.innerHTML = `<div class="list-empty">${escapeHtml(err.message)}</div>`;
    }
  }

  async function loadCoachRecentSessions() {
    const wrap = el("coach-recent-wrap");
    const box = el("coach-recent-sessions");
    if (!wrap || !box) return;
    try {
      const sessions = await apiJson("/api/coach");
      if (!sessions || !sessions.length) {
        wrap.classList.add("hidden");
        return;
      }
      wrap.classList.remove("hidden");
      box.innerHTML = sessions
        .slice(0, 5)
        .map((s) => {
          const title = s.customer_name || "Blank chat";
          const snippet = s.last_message || (s.company ? s.company : "Tap to continue");
          return `
            <button type="button" class="list-row-btn coach-session-pick" data-sid="${escapeHtml(s.id)}">
              <span class="row-body">
                <span class="row-title" style="display:block;">${escapeHtml(title)}</span>
                <span class="row-sub" style="display:block;">${escapeHtml(snippet)}</span>
              </span>
              ${chevronRightSvg()}
            </button>
          `;
        })
        .join("");

      box.querySelectorAll(".coach-session-pick").forEach((btn) => {
        btn.addEventListener("click", () => openCoachSession(btn.dataset.sid));
      });
    } catch (_err) {
      wrap.classList.add("hidden");
    }
  }

  function showCoachPicker(prefillQuery) {
    stopCoachVoice();
    state.coachSession = null;
    state.coachOpenAccordion = null;
    state.coachRenderedSessionId = null;
    state.coachRenderedMsgCount = 0;
    el("coach-session-view").classList.add("hidden");
    el("coach-loading").classList.add("hidden");
    el("coach-picker-view").classList.remove("hidden");
    const inp = el("coach-customer-search");
    if (inp && typeof prefillQuery === "string") {
      inp.value = prefillQuery;
    }
    runCoachCustomerSearch(inp ? inp.value : "");
    loadCoachRecentSessions();
    syncBodyDockClasses();
    window.scrollTo({ top: 0, behavior: "instant" });
  }

  async function openCoachSession(sessionId) {
    stopCoachVoice();
    el("coach-picker-view").classList.add("hidden");
    el("coach-session-view").classList.add("hidden");
    el("coach-loading").classList.remove("hidden");
    try {
      const session = await apiJson(`/api/coach/${encodeURIComponent(sessionId)}`);
      state.coachSession = session;
      state.coachOpenAccordion = null;
      renderCoachSession(session);
    } catch (err) {
      el("coach-loading").classList.add("hidden");
      el("coach-picker-view").classList.remove("hidden");
      showToast(err.message || "Could not load session.", true);
    }
  }

  async function startCoachSession(customerId) {
    stopCoachVoice();
    el("coach-picker-view").classList.add("hidden");
    el("coach-session-view").classList.add("hidden");
    el("coach-loading").classList.remove("hidden");

    const payload = { rep: currentRepName() };
    if (customerId !== null && customerId !== undefined) {
      payload.customer_id = customerId;
    }

    try {
      const session = await apiJson("/api/coach/start", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      state.coachSession = session;
      state.coachOpenAccordion = null;
      renderCoachSession(session);
    } catch (err) {
      el("coach-loading").classList.add("hidden");
      el("coach-picker-view").classList.remove("hidden");
      showToast(err.message || "Could not start coach session.", true);
    }
  }

  function buildDealGapsList(slots) {
    const s = slots || {};
    const items = [
      {
        label: "Decision maker",
        filled: s.decision_maker !== null && s.decision_maker !== undefined,
        val: s.decision_maker === true ? "✓ Confirmed" : s.decision_maker === false ? "✓ Not engaged" : "Missing",
      },
      {
        label: "Budget",
        filled: Boolean(s.budget || s.amount),
        val: s.amount ? `✓ ${formatInr(s.amount)}` : s.budget ? `✓ ${s.budget}` : "Missing",
      },
      {
        label: "Timeline",
        filled: Boolean(s.timeline),
        val: s.timeline ? `✓ ${s.timeline}` : "Missing",
      },
      {
        label: "Competitor",
        filled: Boolean(s.competitor),
        val: s.competitor ? `✓ ${s.competitor}` : "Missing",
      },
      {
        label: "Pain point",
        filled: Boolean(s.pain),
        val: s.pain ? `✓ ${s.pain}` : "Missing",
      },
      {
        label: "Next step",
        filled: Boolean(s.next_step),
        val: s.next_step ? `✓ ${s.next_step}` : "Missing",
      },
    ];
    const filledCount = items.filter((it) => it.filled).length;
    const html = items
      .map(
        (it) => `
        <div class="kv-row">
          <span class="kv-label ${it.filled ? "confirmed" : ""}">${escapeHtml(it.label)}</span>
          <span class="kv-val ${it.filled ? "confirmed" : ""}">${escapeHtml(it.val)}</span>
        </div>
      `
      )
      .join("");
    return { filledCount, html };
  }

  function renderCoachInsightsAccordions(session, opts) {
    const idPrefix = (opts && opts.idPrefix) || "coach-acc";
    const listId = (opts && opts.listId) || "coach-accordions";
    const openKey = opts && "openKey" in opts ? opts.openKey : state.coachOpenAccordion;

    const slots = session.slots || {};
    const conv = session.conversion || { probability: 0.5, tier: "B", drivers: [], movement: 0 };
    const gaps = buildDealGapsList(slots);
    const bestTimes = session.best_time || [];
    const firstWindow = bestTimes.length ? bestTimes[0].window : "";
    const notesObj = session.notes || {};
    const proofs = session.proof || [];

    const bestTimeBody = bestTimes.length
      ? bestTimes
          .map(
            (w) => `
            <div class="timing-row">
              <div class="timing-window">${escapeHtml(w.window)}</div>
              <div class="timing-why">${escapeHtml(w.why)}</div>
            </div>
          `
          )
          .join("")
      : `<div class="caption">No call windows available yet.</div>`;

    const openingHtml = notesObj.opening_line
      ? `<div class="say-block"><div class="say-label">Opening line</div><p class="say-opening">${escapeHtml(notesObj.opening_line)}</p></div>`
      : "";

    const tpList = notesObj.talking_points || [];
    const talkingPointsHtml = tpList.length
      ? `<div class="say-block"><div class="say-label">Talking points</div><ul class="say-list">${tpList
          .slice(0, 5)
          .map((t) => `<li>${escapeHtml(t)}</li>`)
          .join("")}</ul></div>`
      : "";

    const proofHtml = proofs.length
      ? `<div class="say-block"><div class="say-label">Proof point</div>${proofs
          .slice(0, 1)
          .map(
            (p) => `
            <div class="proof-block">
              <div class="proof-head">${escapeHtml(p.company)}${p.industry ? " · " + escapeHtml(formatIndustry(p.industry)) : ""}</div>
              <div class="proof-desc">${escapeHtml(p.benefit || "")}</div>
            </div>
          `
          )
          .join("")}</div>`
      : "";

    const whatToSayBody =
      openingHtml || talkingPointsHtml || proofHtml
        ? `${openingHtml}${talkingPointsHtml}${proofHtml}`
        : `<div class="caption">Talking points will appear as you chat.</div>`;

    const rows = [
      { key: "gaps", title: "Deal gaps", summary: `${gaps.filledCount}/6`, body: gaps.html },
      { key: "time", title: "Best time to call", summary: firstWindow, body: bestTimeBody },
      { key: "say", title: "What to say", summary: "", body: whatToSayBody },
      { key: "score", title: "Why this score", summary: "", body: renderDriversRowsHtml(conv.drivers) },
    ];

    return `
      <div class="accordion-list" id="${escapeHtml(listId)}">
        ${rows
          .map((r) => {
            const isOpen = openKey === r.key;
            return `
              <div class="accordion-item ${isOpen ? "open" : ""}" data-acc-key="${r.key}">
                <button
                  type="button"
                  class="accordion-trigger"
                  aria-expanded="${isOpen ? "true" : "false"}"
                  aria-controls="${escapeHtml(idPrefix)}-panel-${r.key}"
                >
                  <span class="accordion-title">${escapeHtml(r.title)}</span>
                  <span class="accordion-right">
                    ${r.summary ? `<span class="accordion-summary">${escapeHtml(r.summary)}</span>` : ""}
                    ${chevronDownSvg()}
                  </span>
                </button>
                <div id="${escapeHtml(idPrefix)}-panel-${r.key}" class="accordion-panel ${isOpen ? "" : "hidden"}">
                  ${r.body}
                </div>
              </div>
            `;
          })
          .join("")}
      </div>
    `;
  }

  function bindSingleOpenAccordions(rootEl, getOpenKey, setOpenKey) {
    if (!rootEl) return;
    rootEl.querySelectorAll(".accordion-item").forEach((item) => {
      const trigger = item.querySelector(".accordion-trigger");
      if (!trigger) return;
      trigger.addEventListener("click", () => {
        const key = item.dataset.accKey;
        const nextOpen = getOpenKey() === key ? null : key;
        setOpenKey(nextOpen);
        rootEl.querySelectorAll(".accordion-item").forEach((other) => {
          const openNow = other.dataset.accKey === nextOpen;
          other.classList.toggle("open", openNow);
          const t = other.querySelector(".accordion-trigger");
          const p = other.querySelector(".accordion-panel");
          if (t) t.setAttribute("aria-expanded", String(openNow));
          if (p) p.classList.toggle("hidden", !openNow);
        });
      });
    });
  }

  function formatMessageTime(iso) {
    const d = iso ? new Date(iso) : new Date();
    const valid = Number.isNaN(d.getTime()) ? new Date() : d;
    const hh = String(valid.getHours()).padStart(2, "0");
    const mm = String(valid.getMinutes()).padStart(2, "0");
    return `${hh}:${mm}`;
  }

  function prefersReducedMotion() {
    return Boolean(
      window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches
    );
  }

  function scrollChatThreadToBottom(instant) {
    const thread = el("coach-chat-thread");
    if (!thread || !thread.lastElementChild) return;
    const behavior = instant || prefersReducedMotion() ? "auto" : "smooth";
    try {
      thread.lastElementChild.scrollIntoView({ behavior, block: "nearest" });
    } catch (_e) {
      thread.lastElementChild.scrollIntoView();
    }
  }

  function renderCoachMessagesHtml(messages, animateFromIndex) {
    const list = messages || [];
    const groups = [];
    list.forEach((m, idx) => {
      const role = m.role === "rep" ? "rep" : "coach";
      const last = groups[groups.length - 1];
      if (last && last.role === role) {
        last.items.push({ msg: m, idx });
      } else {
        groups.push({ role, items: [{ msg: m, idx }] });
      }
    });

    const groupsHtml = groups
      .map((g) => {
        const isRep = g.role === "rep";
        const senderHtml = isRep
          ? ""
          : `<div class="chat-sender-row"><span class="coach-avatar-dot" aria-hidden="true"></span><span class="chat-sender-label">AI Agent</span></div>`;
        const bubblesHtml = g.items
          .map(({ msg, idx }) => {
            const isNew = typeof animateFromIndex === "number" && idx >= animateFromIndex;
            return `<div class="chat-bubble ${g.role}${isNew ? " bubble-enter" : ""}">${escapeHtml(msg.content)}</div>`;
          })
          .join("");
        const lastMsg = g.items[g.items.length - 1].msg;
        const tsHtml = `<div class="chat-timestamp">${escapeHtml(formatMessageTime(lastMsg.created_at))}</div>`;
        return `<div class="chat-group ${g.role}">${senderHtml}${bubblesHtml}${tsHtml}</div>`;
      })
      .join("");

    const idleHintHtml =
      list.length <= 1
        ? `<div id="coach-idle-hint" class="chat-idle-hint">Tap Call to talk, or type below · Say “sync to CRM” anytime</div>`
        : "";

    return groupsHtml + idleHintHtml;
  }

  function appendCoachThinkingBubble() {
    const thread = el("coach-chat-thread");
    if (!thread) return;
    const hint = el("coach-idle-hint");
    if (hint) hint.remove();
    const existing = el("coach-typing-bubble");
    if (existing) existing.remove();

    const group = document.createElement("div");
    group.id = "coach-typing-bubble";
    group.className = "chat-group coach bubble-enter";
    group.setAttribute("aria-label", "AI Agent is thinking");
    group.innerHTML = `
      <div class="chat-sender-row">
        <span class="coach-avatar-dot" aria-hidden="true"></span>
        <span class="chat-sender-label">AI Agent</span>
      </div>
      <div class="chat-bubble coach typing">
        <span class="typing-dots" aria-hidden="true">
          <span></span><span></span><span></span>
        </span>
      </div>
    `;
    thread.appendChild(group);
    scrollChatThreadToBottom();
  }

  function removeCoachThinkingBubble() {
    const existing = el("coach-typing-bubble");
    if (existing) existing.remove();
  }

  function voiceMicSvg() {
    return `<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="9" y="2" width="6" height="12" rx="3"></rect><path d="M5 10a7 7 0 0 0 14 0"></path><line x1="12" y1="17" x2="12" y2="22"></line><line x1="8" y1="22" x2="16" y2="22"></line></svg>`;
  }

  function callMicSvg() {
    return `<svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="9" y="2" width="6" height="12" rx="3"></rect><path d="M5 10a7 7 0 0 0 14 0"></path><line x1="12" y1="17" x2="12" y2="22"></line><line x1="8" y1="22" x2="16" y2="22"></line></svg>`;
  }

  function callMicOffSvg() {
    return `<svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><line x1="1" y1="1" x2="23" y2="23"></line><path d="M9 9v3a3 3 0 0 0 5.12 2.12M15 9.34V4a3 3 0 0 0-5.94-.6"></path><path d="M17 16.95A7 7 0 0 1 5 12v-2m14 0v2a7 7 0 0 1-.11 1.23"></path><line x1="12" y1="19" x2="12" y2="23"></line><line x1="8" y1="23" x2="16" y2="23"></line></svg>`;
  }

  const CALL_WAVE_BAR_COUNT = 28;

  function ensureCallWaveformBars() {
    const wf = el("call-waveform");
    if (!wf || wf.children.length === CALL_WAVE_BAR_COUNT) return;
    let html = "";
    for (let i = 0; i < CALL_WAVE_BAR_COUNT; i += 1) {
      html += `<span class="call-wave-bar"></span>`;
    }
    wf.innerHTML = html;
  }

  function formatCallDuration(ms) {
    const totalSecs = Math.max(0, Math.floor((ms || 0) / 1000));
    const mm = String(Math.floor(totalSecs / 60)).padStart(2, "0");
    const ss = String(totalSecs % 60).padStart(2, "0");
    return `${mm}:${ss}`;
  }

  function getCallElapsedFormatted() {
    const cv = state.coachVoice;
    if (!cv.callStartedAt) return "00:00";
    return formatCallDuration(Date.now() - cv.callStartedAt);
  }

  function updateCallTimerDisplay() {
    const node = el("call-timer");
    if (node) node.textContent = getCallElapsedFormatted();
  }

  function startCallTimer() {
    const cv = state.coachVoice;
    stopCallTimer();
    cv.callStartedAt = Date.now();
    updateCallTimerDisplay();
    cv.callTimerId = setInterval(updateCallTimerDisplay, 500);
  }

  function stopCallTimer() {
    const cv = state.coachVoice;
    if (cv.callTimerId) {
      clearInterval(cv.callTimerId);
      cv.callTimerId = null;
    }
    cv.callStartedAt = null;
  }

  function setCallOrbLevel(level) {
    const stage = document.querySelector("#coach-call .call-orb-stage");
    if (stage) {
      stage.style.setProperty("--orb-level", Math.max(0, Math.min(1, level)).toFixed(3));
    }
  }

  function stopWaveformLoop() {
    const cv = state.coachVoice;
    if (cv.waveRafId) {
      cancelAnimationFrame(cv.waveRafId);
      cv.waveRafId = null;
    }
    setCallOrbLevel(0);
    const wf = el("call-waveform");
    if (wf) {
      wf.classList.remove("is-fallback");
      wf.querySelectorAll(".call-wave-bar").forEach((bar) => {
        bar.style.transform = "scaleY(0.125)";
      });
    }
  }

  function startWaveformLoop() {
    const cv = state.coachVoice;
    if (cv.waveRafId) {
      cancelAnimationFrame(cv.waveRafId);
      cv.waveRafId = null;
    }
    if (!cv.active) return;
    ensureCallWaveformBars();

    const reduced = prefersReducedMotion();
    let floatBuf = null;
    let byteBuf = null;
    let freqBuf = null;
    const BAR_COUNT = CALL_WAVE_BAR_COUNT;
    const MIN_SCALE = 4 / 32;

    function tick(now) {
      if (!cv.active) {
        cv.waveRafId = null;
        return;
      }
      const wf = el("call-waveform");
      if (wf) {
        const bars = wf.children;
        const analyser = cv.analyser;

        if (reduced || cv.phase === "muted") {
          wf.classList.remove("is-fallback");
          setCallOrbLevel(0);
          const scale = cv.phase === "muted" ? MIN_SCALE : 0.22;
          for (let i = 0; i < bars.length; i += 1) {
            bars[i].style.transform = `scaleY(${scale.toFixed(3)})`;
          }
        } else if (cv.phase === "thinking" || cv.phase === "connecting") {
          wf.classList.remove("is-fallback");
          setCallOrbLevel(0);
          const t = now * 0.004;
          for (let i = 0; i < bars.length; i += 1) {
            const centerDist = Math.abs((i - (BAR_COUNT - 1) / 2) / ((BAR_COUNT - 1) / 2));
            const env = 1 - centerDist * 0.55;
            const wave = 0.5 + 0.5 * Math.sin(t + i * 0.42);
            const scale = MIN_SCALE + env * wave * 0.16;
            bars[i].style.transform = `scaleY(${scale.toFixed(3)})`;
          }
        } else if (analyser) {
          wf.classList.remove("is-fallback");
          const fftSize = analyser.fftSize || 256;
          if (!floatBuf || floatBuf.length !== fftSize) {
            floatBuf = new Float32Array(fftSize);
            byteBuf = new Uint8Array(fftSize);
          }
          const freqCount = analyser.frequencyBinCount || 128;
          if (!freqBuf || freqBuf.length !== freqCount) {
            freqBuf = new Uint8Array(freqCount);
          }
          const rms = computeAnalyserRms(analyser, floatBuf, byteBuf);
          if (typeof analyser.getByteFrequencyData === "function") {
            analyser.getByteFrequencyData(freqBuf);
          }
          const level = Math.min(1, rms * 6.5);
          setCallOrbLevel(cv.phase === "speaking" ? level : 0);
          const t = now * 0.009;
          for (let i = 0; i < bars.length; i += 1) {
            const norm = (i - (BAR_COUNT - 1) / 2) / ((BAR_COUNT - 1) / 2);
            const env = Math.max(0.24, 1 - norm * norm * 0.74);
            const binIdx = Math.min(
              freqBuf.length - 1,
              Math.floor(((i + 1) / (BAR_COUNT + 2)) * Math.min(56, freqBuf.length))
            );
            const freqVal = (freqBuf[binIdx] || 0) / 255;
            const energy = Math.max(level * (0.72 + 0.28 * Math.sin(t + i * 0.65)), freqVal * 0.85);
            const scale = Math.min(1, Math.max(MIN_SCALE, MIN_SCALE + env * energy * (1 - MIN_SCALE)));
            bars[i].style.transform = `scaleY(${scale.toFixed(3)})`;
          }
        } else if (cv.waveFallback && (cv.phase === "listening" || cv.phase === "speaking")) {
          wf.classList.add("is-fallback");
          if (cv.phase === "speaking") {
            setCallOrbLevel(0.45 + 0.3 * Math.sin(now * 0.006));
          } else {
            setCallOrbLevel(0);
          }
        } else {
          wf.classList.remove("is-fallback");
          setCallOrbLevel(0);
          for (let i = 0; i < bars.length; i += 1) {
            bars[i].style.transform = `scaleY(${MIN_SCALE.toFixed(3)})`;
          }
        }
      }
      cv.waveRafId = requestAnimationFrame(tick);
    }

    cv.waveRafId = requestAnimationFrame(tick);
  }

  function getSharedPlaybackAudioCtx() {
    const cv = state.coachVoice;
    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    if (!AudioCtx) return null;
    if (!cv.playbackAudioCtx || cv.playbackAudioCtx.state === "closed") {
      try {
        cv.playbackAudioCtx = new AudioCtx();
      } catch (_e) {
        return null;
      }
    }
    if (cv.playbackAudioCtx.state === "suspended" && typeof cv.playbackAudioCtx.resume === "function") {
      cv.playbackAudioCtx.resume().catch(() => {});
    }
    return cv.playbackAudioCtx;
  }

  function seedCallCaptionsFromSession(session) {
    const cv = state.coachVoice;
    const msgs = (session && session.messages) || [];
    let lastRep = "";
    let lastCoach = "";
    for (let i = msgs.length - 1; i >= 0; i -= 1) {
      if (!lastRep && msgs[i].role === "rep" && msgs[i].content) {
        lastRep = msgs[i].content;
      }
      if (!lastCoach && msgs[i].role !== "rep" && msgs[i].content) {
        lastCoach = msgs[i].content;
      }
      if (lastRep && lastCoach) break;
    }
    cv.lastRepCaption = lastRep;
    cv.lastCoachCaption = lastCoach;
  }

  function syncCallIdentity() {
    const session = state.coachSession;
    const cust = session && session.customer;
    const avatarEl = el("call-avatar");
    const nameEl = el("call-customer-name");
    const displayName = cust
      ? [cust.name, cust.company].filter(Boolean).join(" · ")
      : "AI Agent";
    if (avatarEl) {
      avatarEl.textContent = initialOf((cust && (cust.name || cust.company)) || "A");
    }
    if (nameEl) {
      nameEl.textContent = displayName;
    }
  }

  function syncCallCaptions() {
    const cv = state.coachVoice;
    const repWrap = el("call-caption-rep-wrap");
    const repEl = el("call-caption-rep");
    const coachWrap = el("call-caption-coach-wrap");
    const coachEl = el("call-caption-coach");

    if (repWrap && repEl) {
      const hasRep = Boolean(cv.lastRepCaption && cv.lastRepCaption.trim());
      repWrap.classList.toggle("hidden", !hasRep);
      repEl.textContent = hasRep ? cv.lastRepCaption.trim() : "";
    }
    if (coachWrap && coachEl) {
      const hasCoach = Boolean(cv.lastCoachCaption && cv.lastCoachCaption.trim());
      coachWrap.classList.toggle("hidden", !hasCoach);
      coachEl.textContent = hasCoach ? cv.lastCoachCaption.trim() : "";
    }
  }

  function syncCoachVoiceUi() {
    const cv = state.coachVoice;
    const callEl = el("coach-call");
    const statusEl = el("call-status");
    const orbBtn = el("btn-call-orb");
    const muteBtn = el("btn-call-mute");
    const muteLbl = el("call-mute-label");

    if (callEl) {
      callEl.classList.toggle("hidden", !cv.active);
      callEl.dataset.phase = cv.phase || "connecting";
    }
    document.body.classList.toggle("in-voice-call", Boolean(cv.active));

    if (statusEl) {
      if (cv.phase === "connecting") statusEl.textContent = "Connecting…";
      else if (cv.phase === "listening") statusEl.textContent = "Listening…";
      else if (cv.phase === "thinking") statusEl.textContent = "Thinking…";
      else if (cv.phase === "speaking") statusEl.textContent = "Speaking…";
      else if (cv.phase === "muted") statusEl.textContent = "Muted";
      else statusEl.textContent = "";
    }

    if (orbBtn) {
      orbBtn.disabled = !cv.active || cv.phase === "thinking" || cv.phase === "connecting";
      if (cv.phase === "speaking") {
        orbBtn.setAttribute("aria-label", "Interrupt coach and speak");
        orbBtn.setAttribute("title", "Tap to interrupt");
      } else if (cv.phase === "listening") {
        orbBtn.setAttribute("aria-label", "Stop listening and send");
        orbBtn.setAttribute("title", "Tap to send now");
      } else if (cv.phase === "muted") {
        orbBtn.setAttribute("aria-label", "Unmute microphone");
        orbBtn.setAttribute("title", "Tap to unmute");
      } else if (cv.phase === "thinking") {
        orbBtn.setAttribute("aria-label", "Coach is thinking");
        orbBtn.setAttribute("title", "Thinking…");
      } else {
        orbBtn.setAttribute("aria-label", "Connecting voice call");
        orbBtn.setAttribute("title", "Connecting…");
      }
    }

    if (muteBtn) {
      muteBtn.classList.toggle("is-muted", Boolean(cv.muted));
      muteBtn.setAttribute("aria-pressed", String(Boolean(cv.muted)));
      muteBtn.setAttribute("aria-label", cv.muted ? "Unmute microphone" : "Mute microphone");
      muteBtn.setAttribute("title", cv.muted ? "Unmute microphone" : "Mute microphone");
      muteBtn.innerHTML = cv.muted ? callMicOffSvg() : callMicSvg();
    }
    if (muteLbl) {
      muteLbl.textContent = cv.muted ? "Unmute" : "Mute";
    }

    syncCallCaptions();

    if (cv.active) {
      if (!cv.waveRafId) startWaveformLoop();
    } else {
      stopWaveformLoop();
    }
  }

  function renderCallNotesSheet() {
    const body = el("call-notes-body");
    const session = state.coachSession;
    if (!body || !session) return;

    const conv = session.conversion || { probability: 0.5, tier: "B", drivers: [], movement: 0 };
    const sched = session.scheduled;
    const bookedStripHtml =
      sched && sched.start
        ? `<div class="booked-strip">
            <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="4" width="18" height="18" rx="2"></rect><line x1="16" y1="2" x2="16" y2="6"></line><line x1="8" y1="2" x2="8" y2="6"></line><line x1="3" y1="10" x2="21" y2="10"></line></svg>
            <span>Meeting booked · ${escapeHtml(formatBookedDateTime(sched.start))}</span>
          </div>`
        : "";

    body.innerHTML = `
      ${bookedStripHtml}
      ${renderWinChanceHtml({
        probability: conv.probability,
        tier: conv.tier,
        movement: conv.movement,
      })}
      ${renderCoachInsightsAccordions(session, {
        idPrefix: "call-notes-acc",
        listId: "call-notes-accordions",
        openKey: state.coachVoice.notesOpenAccordion,
      })}
      <div class="call-notes-actions">
        <button id="btn-call-notes-sync" class="btn btn-primary" type="button">Sync to CRM</button>
        <button id="btn-call-notes-book" class="btn btn-secondary" type="button">Book meeting</button>
        <button id="btn-call-notes-save" class="btn btn-secondary" type="button">Save note</button>
      </div>
    `;

    bindSingleOpenAccordions(
      el("call-notes-accordions"),
      () => state.coachVoice.notesOpenAccordion,
      (key) => {
        state.coachVoice.notesOpenAccordion = key;
      }
    );

    const syncBtn = el("btn-call-notes-sync");
    if (syncBtn) syncBtn.addEventListener("click", syncCoachToCrm);
    const bookBtn = el("btn-call-notes-book");
    if (bookBtn) bookBtn.addEventListener("click", openScheduleSheet);
    const saveBtn = el("btn-call-notes-save");
    if (saveBtn) saveBtn.addEventListener("click", saveCoachPrivateNote);
  }

  function openCallNotesSheet() {
    if (!state.coachSession) return;
    state.coachVoice.notesOpen = true;
    renderCallNotesSheet();
    const sheet = el("call-notes-sheet");
    if (sheet) {
      sheet.classList.remove("hidden");
      const closeBtn = el("btn-call-notes-close");
      if (closeBtn) closeBtn.focus();
    }
  }

  function closeCallNotesSheet() {
    state.coachVoice.notesOpen = false;
    const sheet = el("call-notes-sheet");
    if (sheet) sheet.classList.add("hidden");
  }

  const LIVE_STT_TARGET_RATE = 16000;
  const LIVE_STT_CHUNK_SAMPLES = 2560; // 160 ms @ 16 kHz mono

  const PCM_WORKLET_SOURCE = `
    class GroundVoicePcmProcessor extends AudioWorkletProcessor {
      process(inputs) {
        const input = inputs && inputs[0];
        if (input && input[0] && input[0].length) {
          this.port.postMessage(new Float32Array(input[0]));
        }
        return true;
      }
    }
    registerProcessor("gv-pcm-processor", GroundVoicePcmProcessor);
  `;

  function downsampleFloat32(input, inRate, outRate) {
    if (!input || !input.length) return new Float32Array(0);
    if (!inRate || inRate === outRate) return input;
    const ratio = inRate / outRate;
    const outLen = Math.max(1, Math.floor(input.length / ratio));
    const out = new Float32Array(outLen);
    for (let i = 0; i < outLen; i += 1) {
      const srcIdx = i * ratio;
      const idx0 = Math.floor(srcIdx);
      const idx1 = Math.min(idx0 + 1, input.length - 1);
      const frac = srcIdx - idx0;
      out[i] = input[idx0] * (1 - frac) + input[idx1] * frac;
    }
    return out;
  }

  function float32ToInt16Pcm(float32Array) {
    const len = float32Array.length;
    const out = new Int16Array(len);
    for (let i = 0; i < len; i += 1) {
      const s = Math.max(-1, Math.min(1, float32Array[i]));
      out[i] = s < 0 ? Math.round(s * 0x8000) : Math.round(s * 0x7fff);
    }
    return out;
  }

  function splitSentences(text) {
    const cleaned = String(text || "").replace(/\s+/g, " ").trim();
    if (!cleaned) return [];
    return cleaned
      .split(/(?<=[.!?])\s+/)
      .map((s) => s.trim())
      .filter(Boolean);
  }

  function countWords(text) {
    const clean = String(text || "").trim();
    return clean ? clean.split(/\s+/).length : 0;
  }

  function clearPendingBargeIn() {
    const cv = state.coachVoice;
    cv.bargeInPending = false;
    cv.bargeInBaseWords = 0;
    if (cv.bargeInTimerId) {
      clearTimeout(cv.bargeInTimerId);
      cv.bargeInTimerId = null;
    }
  }

  function buildTtsStreamUrl(sentence, idx) {
    return (
      "/api/tts/stream?text=" +
      encodeURIComponent(sentence) +
      "&t=" +
      Date.now() +
      "_" +
      idx
    );
  }

  function cleanupAudioElement(audio) {
    if (!audio) return;
    try {
      audio.onplaying = null;
      audio.onended = null;
      audio.onerror = null;
      audio.pause();
      audio.removeAttribute("src");
      audio.load();
    } catch (_e) {
      // ignore audio cleanup errors
    }
  }

  function disconnectPlaybackAnalyser() {
    const cv = state.coachVoice;
    if (cv.playbackSource) {
      try {
        cv.playbackSource.disconnect();
      } catch (_e) {
        // ignore disconnect errors
      }
      cv.playbackSource = null;
    }
    if (cv.playbackAnalyser) {
      try {
        cv.playbackAnalyser.disconnect();
      } catch (_e) {
        // ignore disconnect errors
      }
      if (cv.analyser === cv.playbackAnalyser) {
        cv.analyser = null;
      }
      cv.playbackAnalyser = null;
    }
  }

  function closeLiveSttSocket() {
    const cv = state.coachVoice;
    const ws = cv.ws;
    cv.ws = null;
    cv.wsReady = false;
    cv.pcmBuffer = [];
    cv.pcmBufferedSamples = 0;
    cv.lastPartialAt = 0;
    cv.lastPartialWordCount = 0;
    clearPendingBargeIn();
    if (!ws) return;
    cv.wsClosingIntentionally = true;
    try {
      ws.onopen = null;
      ws.onmessage = null;
      ws.onerror = null;
      ws.onclose = null;
      if (ws.readyState === WebSocket.OPEN) {
        try {
          ws.send(JSON.stringify({ type: "end" }));
        } catch (_e) {
          // ignore send errors on close
        }
      }
      if (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING) {
        ws.close(1000, "call ended");
      }
    } catch (_e) {
      // ignore ws close errors
    }
    cv.wsClosingIntentionally = false;
  }

  function cleanupCoachVoiceMedia() {
    const cv = state.coachVoice;
    if (cv.vadTimerId) {
      clearInterval(cv.vadTimerId);
      cv.vadTimerId = null;
    }
    if (cv.maxTimerId) {
      clearTimeout(cv.maxTimerId);
      cv.maxTimerId = null;
    }
    if (cv.workletNode) {
      try {
        cv.workletNode.port.onmessage = null;
        cv.workletNode.disconnect();
      } catch (_e) {
        // ignore disconnect errors
      }
      cv.workletNode = null;
    }
    if (cv.workletUrl) {
      try {
        URL.revokeObjectURL(cv.workletUrl);
      } catch (_e) {
        // ignore revoke errors
      }
      cv.workletUrl = null;
    }
    if (cv.scriptNode) {
      try {
        cv.scriptNode.onaudioprocess = null;
        cv.scriptNode.disconnect();
      } catch (_e) {
        // ignore disconnect errors
      }
      cv.scriptNode = null;
    }
    if (cv.silentGain) {
      try {
        cv.silentGain.disconnect();
      } catch (_e) {
        // ignore disconnect errors
      }
      cv.silentGain = null;
    }
    if (cv.micSource) {
      try {
        cv.micSource.disconnect();
      } catch (_e) {
        // ignore disconnect errors
      }
      cv.micSource = null;
    }
    if (cv.micAnalyser) {
      try {
        cv.micAnalyser.disconnect();
      } catch (_e) {
        // ignore disconnect errors
      }
      if (cv.analyser === cv.micAnalyser) {
        cv.analyser = null;
      }
      cv.micAnalyser = null;
    }
    if (cv.analyser && cv.analyser !== cv.playbackAnalyser) {
      cv.analyser = null;
    }
    cv.pcmBuffer = [];
    cv.pcmBufferedSamples = 0;
    if (cv.audioCtx) {
      try {
        cv.audioCtx.close();
      } catch (_e) {
        // ignore close errors
      }
      cv.audioCtx = null;
    }
    if (cv.stream) {
      try {
        cv.stream.getTracks().forEach((t) => t.stop());
      } catch (_e) {
        // ignore track stop errors
      }
      cv.stream = null;
    }
  }

  function stopCoachAudioPlayback() {
    const cv = state.coachVoice;
    clearPendingBargeIn();
    if (cv.resumeTimerId) {
      clearTimeout(cv.resumeTimerId);
      cv.resumeTimerId = null;
    }
    disconnectPlaybackAnalyser();
    if (cv.audioEl) {
      cleanupAudioElement(cv.audioEl);
      cv.audioEl = null;
    }
    if (cv.preloadedAudio) {
      cleanupAudioElement(cv.preloadedAudio);
      cv.preloadedAudio = null;
    }
  }

  function stopCoachVoice() {
    const cv = state.coachVoice;
    cv.turnToken += 1;
    cv.callToken += 1;
    cv.active = false;
    cv.liveMode = false;
    cv.phase = "idle";
    cv.muted = false;
    cv.waveFallback = false;

    stopCallTimer();
    closeCallNotesSheet();
    closeLiveSttSocket();

    if (cv.abortController) {
      try {
        cv.abortController.abort();
      } catch (_e) {
        // ignore abort errors
      }
      cv.abortController = null;
    }

    stopCoachAudioPlayback();
    removeCoachThinkingBubble();

    const rec = cv.mediaRecorder;
    cv.mediaRecorder = null;
    if (rec && rec.state !== "inactive") {
      try {
        rec.onstop = null;
        rec.ondataavailable = null;
        rec.stop();
      } catch (_e) {
        // ignore recorder stop errors
      }
    }

    cleanupCoachVoiceMedia();
    cv.analyser = null;
    syncCoachVoiceUi();
  }

  function openCoachCall() {
    if (!state.coachSession || !state.coachSession.session_id) {
      showToast("Pick a customer first", true);
      return;
    }
    const cv = state.coachVoice;
    if (cv.active) return;

    toggleRepPopover(false);
    closeScheduleSheet();
    closeCallNotesSheet();

    const callToken = ++cv.callToken;
    cv.active = true;
    cv.muted = false;
    cv.phase = "connecting";
    cv.notesOpenAccordion = null;
    getSharedPlaybackAudioCtx();
    seedCallCaptionsFromSession(state.coachSession);
    syncCallIdentity();
    ensureCallWaveformBars();
    startCallTimer();
    syncCoachVoiceUi();

    const liveEngine = state.health && state.health.engines && state.health.engines.live_stt;
    if (liveEngine === "none" || typeof WebSocket === "undefined") {
      cv.liveMode = false;
      showToast("Live mode unavailable — using upload mode");
      startUploadVoiceTurn();
      return;
    }

    startLiveVoiceCall(callToken);
  }

  function syncCoachOnCallEnd() {
    const session = state.coachSession;
    if (!session || !session.session_id) return;
    if (state.coachLastSyncedId === session.session_id) return;
    fetch(`/api/coach/${encodeURIComponent(session.session_id)}/sync-crm`, { method: "POST" })
      .then((r) => (r.ok ? r.json() : null))
      .then((res) => {
        if (res && res.ok) {
          state.coachLastSyncedId = session.session_id;
          refreshStatsSilent();
          loadDashboard();
          loadCrmOverview();
        }
      })
      .catch(() => {});
  }

  function endCoachCall(opts) {
    const showEndedToast = Boolean(opts && opts.showEndedToast);
    const durationText = getCallElapsedFormatted();
    const wasActive = state.coachVoice.active;
    try {
      syncCoachOnCallEnd();
    } catch (_e) {
      // ignore sync errors on teardown
    }
    try {
      stopCoachVoice();
    } catch (err) {
      // A cleanup error must never keep the call screen open
      const cv = state.coachVoice;
      cv.active = false;
      cv.liveMode = false;
      cv.phase = "idle";
      try {
        syncCoachVoiceUi();
      } catch (_e) {
        const callEl = el("coach-call");
        if (callEl) callEl.classList.add("hidden");
      }
    }
    if (wasActive && showEndedToast) {
      showToast(`Call ended · ${durationText}`);
    }
  }

  function toggleCallMute() {
    const cv = state.coachVoice;
    if (!cv.active) return;

    if (cv.liveMode) {
      if (!cv.muted) {
        cv.muted = true;
        cv.pcmBuffer = [];
        cv.pcmBufferedSamples = 0;
        if (cv.phase === "speaking" || cv.audioEl || cv.preloadedAudio) {
          stopCoachAudioPlayback();
        }
        cv.phase = "muted";
        syncCoachVoiceUi();
        return;
      }

      cv.muted = false;
      cv.analyser = cv.micAnalyser;
      cv.waveFallback = !cv.micAnalyser;
      cv.phase = cv.wsReady ? "listening" : "connecting";
      syncCoachVoiceUi();
      return;
    }

    if (!cv.muted) {
      cv.muted = true;
      if (cv.resumeTimerId) {
        clearTimeout(cv.resumeTimerId);
        cv.resumeTimerId = null;
      }
      if (cv.phase === "listening" || cv.phase === "connecting") {
        cv.turnToken += 1;
        const rec = cv.mediaRecorder;
        cv.mediaRecorder = null;
        if (rec && rec.state !== "inactive") {
          try {
            rec.onstop = null;
            rec.ondataavailable = null;
            rec.stop();
          } catch (_e) {
            // ignore recorder stop errors
          }
        }
        cleanupCoachVoiceMedia();
        cv.phase = "muted";
      } else if (cv.phase === "speaking" || cv.audioEl || cv.preloadedAudio) {
        stopCoachAudioPlayback();
        cv.phase = "muted";
      }
      syncCoachVoiceUi();
      return;
    }

    cv.muted = false;
    if (cv.phase === "muted") {
      startUploadVoiceTurn();
    } else {
      syncCoachVoiceUi();
    }
  }

  function fallbackToUploadMode() {
    const cv = state.coachVoice;
    if (!cv.active || !cv.liveMode || cv.wsClosingIntentionally) return;
    cv.liveMode = false;
    closeLiveSttSocket();
    cleanupCoachVoiceMedia();
    showToast("Live mode unavailable — using upload mode");
    if (cv.muted) {
      cv.phase = "muted";
      syncCoachVoiceUi();
      return;
    }
    startUploadVoiceTurn();
  }

  function handleLiveMicFrame(float32Chunk, inputRate, callToken) {
    const cv = state.coachVoice;
    if (!cv.active || !cv.liveMode || callToken !== cv.callToken) return;
    if (cv.muted || !cv.ws || cv.ws.readyState !== WebSocket.OPEN || !cv.wsReady) {
      if (cv.pcmBufferedSamples) {
        cv.pcmBuffer = [];
        cv.pcmBufferedSamples = 0;
      }
      return;
    }

    const resampled = downsampleFloat32(float32Chunk, inputRate, LIVE_STT_TARGET_RATE);
    if (!resampled.length) return;
    cv.pcmBuffer.push(resampled);
    cv.pcmBufferedSamples += resampled.length;

    while (cv.pcmBufferedSamples >= LIVE_STT_CHUNK_SAMPLES) {
      const merged = new Float32Array(LIVE_STT_CHUNK_SAMPLES);
      let offset = 0;
      while (offset < LIVE_STT_CHUNK_SAMPLES && cv.pcmBuffer.length) {
        const head = cv.pcmBuffer[0];
        const needed = LIVE_STT_CHUNK_SAMPLES - offset;
        if (head.length <= needed) {
          merged.set(head, offset);
          offset += head.length;
          cv.pcmBuffer.shift();
        } else {
          merged.set(head.subarray(0, needed), offset);
          cv.pcmBuffer[0] = head.subarray(needed);
          offset += needed;
        }
      }
      cv.pcmBufferedSamples -= LIVE_STT_CHUNK_SAMPLES;

      const pcm16 = float32ToInt16Pcm(merged);
      try {
        cv.ws.send(pcm16.buffer);
      } catch (_e) {
        // onclose/onerror will trigger fallback
        break;
      }
    }
  }

  async function startLiveVoiceCall(callToken) {
    const cv = state.coachVoice;
    if (!cv.active || callToken !== cv.callToken) return;

    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      showToast("Microphone capture unavailable in this browser.", true);
      cv.liveMode = false;
      cv.muted = true;
      cv.phase = "muted";
      syncCoachVoiceUi();
      return;
    }

    cv.liveMode = true;
    cv.wsReady = false;
    cv.phase = "connecting";
    syncCoachVoiceUi();

    let stream = null;
    try {
      stream = await navigator.mediaDevices.getUserMedia({
        audio: {
          sampleRate: LIVE_STT_TARGET_RATE,
          channelCount: 1,
          echoCancellation: true,
          noiseSuppression: true,
        },
      });
    } catch (err) {
      if (err && err.name === "OverconstrainedError") {
        try {
          stream = await navigator.mediaDevices.getUserMedia({ audio: true });
        } catch (err2) {
          err = err2;
        }
      }
      if (!stream) {
        if (!cv.active || callToken !== cv.callToken) return;
        const msg =
          err && (err.name === "NotAllowedError" || err.name === "PermissionDeniedError")
            ? "Microphone permission not granted."
            : (err && err.message) || "Could not access microphone.";
        showToast(msg, true);
        cv.liveMode = false;
        cv.muted = true;
        cv.phase = "muted";
        syncCoachVoiceUi();
        return;
      }
    }

    if (!cv.active || callToken !== cv.callToken) {
      stream.getTracks().forEach((t) => t.stop());
      return;
    }

    cv.stream = stream;

    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    if (!AudioCtx) {
      fallbackToUploadMode();
      return;
    }

    let audioCtx = null;
    try {
      audioCtx = new AudioCtx({ sampleRate: LIVE_STT_TARGET_RATE });
    } catch (_e) {
      try {
        audioCtx = new AudioCtx();
      } catch (_e2) {
        fallbackToUploadMode();
        return;
      }
    }

    cv.audioCtx = audioCtx;
    if (audioCtx.state === "suspended" && typeof audioCtx.resume === "function") {
      audioCtx.resume().catch(() => {});
    }

    const source = audioCtx.createMediaStreamSource(stream);
    const analyser = audioCtx.createAnalyser();
    analyser.fftSize = 2048;
    source.connect(analyser);
    cv.micSource = source;
    cv.micAnalyser = analyser;
    cv.analyser = analyser;
    cv.waveFallback = false;

    const silentGain = audioCtx.createGain();
    silentGain.gain.value = 0;
    silentGain.connect(audioCtx.destination);
    cv.silentGain = silentGain;

    let processorAttached = false;
    if (audioCtx.audioWorklet && typeof AudioWorkletNode !== "undefined") {
      try {
        const blob = new Blob([PCM_WORKLET_SOURCE], { type: "application/javascript" });
        const url = URL.createObjectURL(blob);
        cv.workletUrl = url;
        await audioCtx.audioWorklet.addModule(url);
        if (!cv.active || !cv.liveMode || callToken !== cv.callToken) {
          return;
        }
        const workletNode = new AudioWorkletNode(audioCtx, "gv-pcm-processor");
        workletNode.port.onmessage = (ev) => {
          if (ev.data) {
            handleLiveMicFrame(ev.data, audioCtx.sampleRate, callToken);
          }
        };
        source.connect(workletNode);
        workletNode.connect(silentGain);
        cv.workletNode = workletNode;
        processorAttached = true;
      } catch (_e) {
        // Fall through to ScriptProcessorNode fallback
      }
    }

    if (!processorAttached && typeof audioCtx.createScriptProcessor === "function") {
      try {
        const scriptNode = audioCtx.createScriptProcessor(4096, 1, 1);
        scriptNode.onaudioprocess = (ev) => {
          const ch = ev.inputBuffer.getChannelData(0);
          handleLiveMicFrame(ch, audioCtx.sampleRate, callToken);
        };
        source.connect(scriptNode);
        scriptNode.connect(silentGain);
        cv.scriptNode = scriptNode;
        processorAttached = true;
      } catch (_e) {
        processorAttached = false;
      }
    }

    if (!processorAttached) {
      fallbackToUploadMode();
      return;
    }

    if (!cv.active || !cv.liveMode || callToken !== cv.callToken) return;

    const wsProto = window.location.protocol === "https:" ? "wss:" : "ws:";
    const wsUrl = `${wsProto}//${window.location.host}/ws/stt`;
    let ws = null;
    try {
      ws = new WebSocket(wsUrl);
      ws.binaryType = "arraybuffer";
    } catch (_e) {
      fallbackToUploadMode();
      return;
    }

    cv.ws = ws;

    ws.onmessage = (ev) => {
      if (!cv.active || !cv.liveMode || callToken !== cv.callToken || cv.ws !== ws) return;
      let msg = null;
      try {
        msg = JSON.parse(ev.data);
      } catch (_e) {
        return;
      }
      if (!msg || typeof msg !== "object") return;

      if (msg.type === "ready") {
        cv.wsReady = true;
        if (!cv.muted && cv.phase === "connecting") {
          cv.phase = "listening";
          cv.analyser = cv.micAnalyser;
          cv.waveFallback = !cv.micAnalyser;
          syncCoachVoiceUi();
        }
      } else if (msg.type === "speech_start") {
        if (cv.muted) return;
        const coachBusyNow =
          cv.phase === "speaking" ||
          cv.phase === "thinking" ||
          Boolean(cv.audioEl || cv.preloadedAudio);
        if (coachBusyNow) {
          // Barge-in only after real speech: require >= 2 new words in a partial within 700 ms
          clearPendingBargeIn();
          cv.bargeInPending = true;
          cv.bargeInBaseWords = 0;
          cv.bargeInTimerId = setTimeout(() => {
            clearPendingBargeIn();
          }, 700);
          return;
        }
        cv.phase = "listening";
        cv.analyser = cv.micAnalyser;
        cv.waveFallback = !cv.micAnalyser;
        syncCoachVoiceUi();
      } else if (msg.type === "partial") {
        if (cv.muted) return;
        const partialText = String(msg.text || "").trim();
        if (!partialText) return;
        cv.lastPartialAt = Date.now();
        const wordCount = countWords(partialText);
        cv.lastPartialWordCount = wordCount;

        if (cv.bargeInPending) {
          if (wordCount - cv.bargeInBaseWords >= 2) {
            clearPendingBargeIn();
            if (cv.abortController) {
              try {
                cv.abortController.abort();
              } catch (_e) {
                // ignore abort error
              }
              cv.abortController = null;
            }
            if (cv.phase === "speaking" || cv.audioEl || cv.preloadedAudio) {
              stopCoachAudioPlayback();
            }
            cv.turnToken += 1;
            cv.lastRepCaption = partialText;
            cv.phase = "listening";
            cv.analyser = cv.micAnalyser;
            cv.waveFallback = !cv.micAnalyser;
            syncCoachVoiceUi();
          }
          return;
        }

        if (cv.phase === "speaking" || cv.phase === "thinking") {
          // Ignore stray partials while coach is speaking/thinking without confirmed barge-in
          return;
        }

        cv.lastRepCaption = partialText;
        if (cv.phase !== "listening") {
          cv.phase = "listening";
          cv.analyser = cv.micAnalyser;
          cv.waveFallback = !cv.micAnalyser;
          syncCoachVoiceUi();
        } else {
          syncCallCaptions();
        }
      } else if (msg.type === "final") {
        if (cv.muted) return;
        const finalText = String(msg.text || "").trim();
        if (!finalText) return;
        clearPendingBargeIn();
        cv.lastRepCaption = finalText;
        syncCallCaptions();
        handleLiveFinalTranscript(finalText);
      } else if (msg.type === "error") {
        fallbackToUploadMode();
      }
    };

    ws.onerror = () => {
      if (!cv.active || !cv.liveMode || callToken !== cv.callToken || cv.ws !== ws) return;
      fallbackToUploadMode();
    };

    ws.onclose = () => {
      if (!cv.active || !cv.liveMode || callToken !== cv.callToken || cv.ws !== ws) return;
      if (!cv.wsClosingIntentionally) {
        fallbackToUploadMode();
      }
    };
  }

  async function handleLiveFinalTranscript(finalText) {
    const cv = state.coachVoice;
    if (!cv.active || !state.coachSession || !state.coachSession.session_id) return;

    if (cv.abortController) {
      try {
        cv.abortController.abort();
      } catch (_e) {
        // ignore abort error
      }
      cv.abortController = null;
    }
    stopCoachAudioPlayback();

    const token = ++cv.turnToken;
    cv.phase = "thinking";
    cv.analyser = null;
    cv.waveFallback = false;
    syncCoachVoiceUi();

    const controller = new AbortController();
    cv.abortController = controller;

    let updated = null;
    let streamedSentences = 0;
    try {
      const res = await streamCoachReply(finalText, token, controller);
      updated = res.session;
      streamedSentences = res.streamedSentences;
    } catch (err) {
      if (cv.abortController === controller) cv.abortController = null;
      if (err && err.name === "AbortError") return;
      if (!cv.active || token !== cv.turnToken) return;
      if (!err || !/stream_http_/.test(String(err.message || ""))) {
        // network failure mid-stream -> try the plain endpoint once
        try {
          updated = await apiJson(
            `/api/coach/${encodeURIComponent(state.coachSession.session_id)}/reply`,
            {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ message: finalText }),
              signal: controller.signal,
            }
          );
          streamedSentences = 0;
        } catch (err2) {
          if (err2 && err2.name === "AbortError") return;
          updated = null;
        }
      }
      if (!updated) {
        if (!cv.active || token !== cv.turnToken) return;
        showToast((err && err.message) || "Could not get coach reply.", true);
        cv.phase = cv.muted ? "muted" : "listening";
        cv.analyser = cv.muted ? null : cv.micAnalyser;
        syncCoachVoiceUi();
        return;
      }
    }

    if (cv.abortController === controller) cv.abortController = null;
    if (!cv.active || token !== cv.turnToken) return;

    state.coachSession = updated;
    if (updated && updated.synced && updated.synced.ok) {
      state.coachLastSyncedId = updated.session_id;
      showToast(`Synced to ${crmLabel()}`);
      refreshStatsSilent();
      loadDashboard();
      loadCrmOverview();
    }
    const msgs = (updated && updated.messages) || [];
    let coachText = "";
    for (let i = msgs.length - 1; i >= 0; i -= 1) {
      if (msgs[i].role !== "rep" && msgs[i].content) {
        coachText = String(msgs[i].content).trim();
        cv.lastCoachCaption = coachText;
        break;
      }
    }
    syncCallIdentity();
    syncCallCaptions();
    renderCoachSession(updated, { scrollLatest: true });
    if (cv.notesOpen) {
      renderCallNotesSheet();
    }

    const isAckOnly = Boolean(
      updated &&
        (updated.ack_only === true ||
          updated.conversation_state === "listening_for_rep")
    );
    const hasRealContent =
      Boolean(updated && updated.next_question) ||
      (coachText.length > 12 && !isAckOnly);

    if (!coachText || isAckOnly || !hasRealContent) {
      // Ack-only / continuing turn: show caption briefly, skip TTS audio, keep WS open & listening
      cv.analyser = cv.muted ? null : cv.micAnalyser;
      cv.waveFallback = !cv.muted && !cv.micAnalyser;
      cv.phase = cv.muted ? "muted" : cv.wsReady ? "listening" : "connecting";
      syncCoachVoiceUi();
      return;
    }

    if (streamedSentences > 0) {
      // Already spoken from the stream — the player finishes the turn itself (finishCoachSpeakingTurn)
      return;
    }
    await playCoachReplySentences(coachText, token);
  }

  function createPreloadedAudio(sentence, idx) {
    const audio = new Audio();
    audio.preload = "auto";
    audio.src = buildTtsStreamUrl(sentence, idx);
    try {
      audio.load();
    } catch (_e) {
      // ignore preload errors
    }
    return audio;
  }

  function finishCoachSpeakingTurn(token) {
    const cv = state.coachVoice;
    stopCoachAudioPlayback();
    if (!cv.active || token !== cv.turnToken) return;
    if (cv.muted) {
      cv.phase = "muted";
      syncCoachVoiceUi();
      return;
    }
    const delayMs = cv.liveMode ? 150 : 200;
    cv.resumeTimerId = setTimeout(() => {
      cv.resumeTimerId = null;
      if (!cv.active || cv.muted || token !== cv.turnToken) return;
      if (cv.liveMode) {
        cv.analyser = cv.micAnalyser;
        cv.waveFallback = !cv.micAnalyser;
        cv.phase = cv.wsReady ? "listening" : "connecting";
        syncCoachVoiceUi();
      } else {
        startUploadVoiceTurn();
      }
    }, delayMs);
  }


  // ---- streaming reply playback (first sentence speaks as soon as it streams in) ----
  function parseCoachStreamLines(buf) {
    const events = [];
    let idx = 0;
    while (true) {
      const nl = buf.indexOf("\n", idx);
      if (nl === -1) break;
      const line = buf.slice(idx, nl).trim();
      idx = nl + 1;
      if (!line) continue;
      try {
        events.push(JSON.parse(line));
      } catch (_e) {
        // ignore partial/corrupt line
      }
    }
    return { events, rest: buf.slice(idx) };
  }

  /**
   * Speak sentences from a growing queue as they arrive.
   * Returns { push(text), end(), fail() } — sentences are queued and played strictly in order.
   */
  function createStreamingPlayer(token) {
    const cv = state.coachVoice;
    const queue = [];
    let idx = 0;
    let finished = false;
    let ended = false;
    let started = false;
    let currentAudio = null;

    function tryNext() {
      if (finished || ended) return;
      if (!cv.active || token !== cv.turnToken) {
        finished = true;
        return;
      }
      if (currentAudio) return; // something is already playing
      if (!queue.length) {
        if (ended) finishCoachSpeakingTurn(token);
        return;
      }
      const sentence = queue.shift();
      const myIdx = idx;
      idx += 1;
      const audio = createPreloadedAudio(sentence, myIdx);
      currentAudio = audio;
      cv.preloadedAudio = null;
      cv.audioEl = audio;
      started = true;

      disconnectPlaybackAnalyser();
      const playbackCtx = getSharedPlaybackAudioCtx();
      cv.waveFallback = true;
      if (playbackCtx) {
        try {
          const src = playbackCtx.createMediaElementSource(audio);
          const analyser = playbackCtx.createAnalyser();
          analyser.fftSize = 256;
          src.connect(analyser);
          analyser.connect(playbackCtx.destination);
          cv.playbackSource = src;
          cv.playbackAnalyser = analyser;
          cv.analyser = analyser;
          cv.waveFallback = false;
        } catch (_e) {
          cv.analyser = null;
          cv.waveFallback = true;
        }
      }

      audio.onplaying = () => {
        if (!cv.active || token !== cv.turnToken || cv.audioEl !== audio) return;
        if (cv.muted) {
          stopCoachAudioPlayback();
          cv.phase = "muted";
          syncCoachVoiceUi();
          return;
        }
        if (playbackCtx && playbackCtx.state === "suspended" && typeof playbackCtx.resume === "function") {
          playbackCtx.resume().catch(() => {});
        }
        cv.phase = "speaking";
        syncCoachVoiceUi();
      };

      audio.onended = () => {
        if (cv.audioEl === audio) {
          disconnectPlaybackAnalyser();
          cleanupAudioElement(audio);
          cv.audioEl = null;
        }
        if (currentAudio === audio) currentAudio = null;
        if (!cv.active || token !== cv.turnToken) {
          stopCoachAudioPlayback();
          return;
        }
        if (cv.muted) {
          stopCoachAudioPlayback();
          cv.phase = "muted";
          syncCoachVoiceUi();
          return;
        }
        tryNext();
      };

      audio.onerror = () => {
        stopCoachAudioPlayback();
        if (currentAudio === audio) currentAudio = null;
        if (!cv.active || token !== cv.turnToken) return;
        if (myIdx === 0 && !started) {
          endCoachCall();
          showToast("Voice reply unavailable — continuing in text");
        } else {
          tryNext();
        }
      };

      Promise.resolve()
        .then(() => audio.play())
        .catch((err) => {
          if (!cv.active || token !== cv.turnToken || cv.audioEl !== audio) return;
          stopCoachAudioPlayback();
          if (currentAudio === audio) currentAudio = null;
          if (err && err.name === "AbortError") return;
          if (err && err.name === "NotAllowedError") {
            showToast((err && err.message) || "Audio playback blocked.", true);
            finishCoachSpeakingTurn(token);
          } else if (queue.length) {
            tryNext();
          } else {
            finishCoachSpeakingTurn(token);
          }
        });
    }

    return {
      push(text) {
        const parts = splitSentences(text);
        if (!parts.length) return;
        parts.forEach((p) => queue.push(p));
        if (!currentAudio && !finished && !ended) tryNext();
      },
      end() {
        ended = true;
        if (!currentAudio) tryNext();
      },
      cancel() {
        finished = true;
        queue.length = 0;
      },
      get started() {
        return started;
      },
    };
  }

  async function streamCoachReply(finalText, token, controller) {
    const resp = await fetch(
      `/api/coach/${encodeURIComponent(state.coachSession.session_id)}/reply/stream`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json", Accept: "application/x-ndjson" },
        body: JSON.stringify({ message: finalText }),
        signal: controller.signal,
      }
    );
    if (!resp.ok || !resp.body) {
      throw new Error(`stream_http_${resp.status}`);
    }
    const reader = resp.body.getReader();
    const decoder = new TextDecoder();
    let buf = "";
    let session = null;
    let player = null;
    let streamedSentences = 0;
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += decoder.decode(value, { stream: true });
      const { events, rest } = parseCoachStreamLines(buf);
      buf = rest;
      for (const ev of events) {
        if (!ev || typeof ev !== "object") continue;
        if (ev.type === "sentence" && ev.text) {
          streamedSentences += 1;
          if (!player) player = createStreamingPlayer(token);
          player.push(String(ev.text));
        } else if (ev.type === "session" && ev.session) {
          session = ev.session;
        }
      }
    }
    if (buf.trim()) {
      try {
        const ev = JSON.parse(buf.trim());
        if (ev && ev.type === "session" && ev.session) session = ev.session;
      } catch (_e) {
        // ignore
      }
    }
    if (player) player.end();
    return { session, streamedSentences };
  }

  async function playCoachReplySentences(coachText, token) {
    const cv = state.coachVoice;
    const sentences = splitSentences(coachText);
    if (!sentences.length) {
      finishCoachSpeakingTurn(token);
      return;
    }

    let nextAudio = createPreloadedAudio(sentences[0], 0);

    const playIndex = async (idx) => {
      if (!cv.active || token !== cv.turnToken) {
        cleanupAudioElement(nextAudio);
        return;
      }
      if (cv.muted) {
        cleanupAudioElement(nextAudio);
        cv.phase = "muted";
        syncCoachVoiceUi();
        return;
      }

      const audio = nextAudio || createPreloadedAudio(sentences[idx], idx);
      nextAudio = null;
      cv.preloadedAudio = null;
      cv.audioEl = audio;

      if (idx + 1 < sentences.length) {
        nextAudio = createPreloadedAudio(sentences[idx + 1], idx + 1);
        cv.preloadedAudio = nextAudio;
      }

      disconnectPlaybackAnalyser();
      const playbackCtx = getSharedPlaybackAudioCtx();
      cv.waveFallback = true;
      if (playbackCtx) {
        try {
          const src = playbackCtx.createMediaElementSource(audio);
          const analyser = playbackCtx.createAnalyser();
          analyser.fftSize = 256;
          src.connect(analyser);
          analyser.connect(playbackCtx.destination);
          cv.playbackSource = src;
          cv.playbackAnalyser = analyser;
          cv.analyser = analyser;
          cv.waveFallback = false;
        } catch (_e) {
          cv.analyser = null;
          cv.waveFallback = true;
        }
      }

      audio.onplaying = () => {
        if (!cv.active || token !== cv.turnToken || cv.audioEl !== audio) return;
        if (cv.muted) {
          stopCoachAudioPlayback();
          cv.phase = "muted";
          syncCoachVoiceUi();
          return;
        }
        if (
          playbackCtx &&
          playbackCtx.state === "suspended" &&
          typeof playbackCtx.resume === "function"
        ) {
          playbackCtx.resume().catch(() => {});
        }
        cv.phase = "speaking";
        syncCoachVoiceUi();
      };

      audio.onended = () => {
        if (cv.audioEl === audio) {
          disconnectPlaybackAnalyser();
          cleanupAudioElement(audio);
          cv.audioEl = null;
        }
        if (!cv.active || token !== cv.turnToken) {
          stopCoachAudioPlayback();
          return;
        }
        if (cv.muted) {
          stopCoachAudioPlayback();
          cv.phase = "muted";
          syncCoachVoiceUi();
          return;
        }
        if (idx + 1 < sentences.length) {
          playIndex(idx + 1);
        } else {
          finishCoachSpeakingTurn(token);
        }
      };

      audio.onerror = () => {
        stopCoachAudioPlayback();
        if (!cv.active || token !== cv.turnToken) return;
        if (idx === 0) {
          endCoachCall();
          showToast("Voice reply unavailable — continuing in text");
        } else {
          finishCoachSpeakingTurn(token);
        }
      };

      try {
        await audio.play();
      } catch (err) {
        if (!cv.active || token !== cv.turnToken || cv.audioEl !== audio) return;
        stopCoachAudioPlayback();
        if (err && err.name === "AbortError") return;
        if (err && err.name === "NotAllowedError") {
          showToast((err && err.message) || "Audio playback blocked.", true);
          finishCoachSpeakingTurn(token);
        } else {
          endCoachCall();
          showToast("Voice reply unavailable — continuing in text");
        }
      }
    };

    await playIndex(0);
  }

  function pickVoiceMimeType() {
    if (typeof MediaRecorder === "undefined" || !MediaRecorder.isTypeSupported) {
      return "";
    }
    const candidates = ["audio/webm;codecs=opus", "audio/webm", "audio/ogg;codecs=opus"];
    for (let i = 0; i < candidates.length; i += 1) {
      if (MediaRecorder.isTypeSupported(candidates[i])) return candidates[i];
    }
    return "";
  }

  function computeAnalyserRms(analyser, floatBuf, byteBuf) {
    if (typeof analyser.getFloatTimeDomainData === "function") {
      analyser.getFloatTimeDomainData(floatBuf);
      let sumSq = 0;
      for (let i = 0; i < floatBuf.length; i += 1) {
        sumSq += floatBuf[i] * floatBuf[i];
      }
      return Math.sqrt(sumSq / floatBuf.length);
    }
    analyser.getByteTimeDomainData(byteBuf);
    let sumSq = 0;
    for (let i = 0; i < byteBuf.length; i += 1) {
      const v = (byteBuf[i] - 128) / 128;
      sumSq += v * v;
    }
    return Math.sqrt(sumSq / byteBuf.length);
  }

  async function startUploadVoiceTurn() {
    if (!state.coachSession || !state.coachSession.session_id) {
      showToast("Pick a customer first", true);
      return;
    }

    const cv = state.coachVoice;
    if (!cv.active) {
      openCoachCall();
      return;
    }
    if (cv.muted) {
      cv.phase = "muted";
      syncCoachVoiceUi();
      return;
    }

    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      showToast("Microphone capture unavailable in this browser.", true);
      cv.muted = true;
      cv.phase = "muted";
      syncCoachVoiceUi();
      return;
    }

    stopCoachAudioPlayback();
    cleanupCoachVoiceMedia();

    const token = ++cv.turnToken;
    if (cv.phase !== "connecting") {
      cv.phase = "listening";
    }
    syncCoachVoiceUi();

    let stream = null;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    } catch (err) {
      if (token !== cv.turnToken || !cv.active) return;
      const msg =
        err && (err.name === "NotAllowedError" || err.name === "PermissionDeniedError")
          ? "Microphone permission not granted."
          : (err && err.message) || "Could not access microphone.";
      showToast(msg, true);
      cv.muted = true;
      cv.phase = "muted";
      syncCoachVoiceUi();
      return;
    }

    if (!cv.active || cv.muted || token !== cv.turnToken) {
      stream.getTracks().forEach((t) => t.stop());
      return;
    }

    cv.stream = stream;
    const chunks = [];
    const mimeType = pickVoiceMimeType();
    let recorder = null;
    try {
      recorder = mimeType ? new MediaRecorder(stream, { mimeType }) : new MediaRecorder(stream);
    } catch (_err) {
      recorder = new MediaRecorder(stream);
    }
    cv.mediaRecorder = recorder;

    recorder.ondataavailable = (ev) => {
      if (ev.data && ev.data.size > 0) chunks.push(ev.data);
    };

    recorder.onstop = async () => {
      cleanupCoachVoiceMedia();
      if (cv.mediaRecorder === recorder) cv.mediaRecorder = null;
      if (!cv.active || cv.muted || token !== cv.turnToken) return;

      const blob = new Blob(chunks, { type: recorder.mimeType || mimeType || "audio/webm" });
      if (!blob.size) {
        showToast("Didn't catch that — listening again…");
        cv.resumeTimerId = setTimeout(() => {
          cv.resumeTimerId = null;
          if (cv.active && !cv.muted && token === cv.turnToken) startUploadVoiceTurn();
        }, 500);
        return;
      }

      await processCoachVoiceBlob(blob, token);
    };

    // WebAudio AnalyserNode VAD: speech > 0.02, then silence < 0.02 for 800ms, hard stop at 25s
    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    cv.waveFallback = true;
    if (AudioCtx) {
      try {
        const audioCtx = new AudioCtx();
        cv.audioCtx = audioCtx;
        const source = audioCtx.createMediaStreamSource(stream);
        const analyser = audioCtx.createAnalyser();
        analyser.fftSize = 2048;
        source.connect(analyser);
        cv.analyser = analyser;
        cv.waveFallback = false;

        const floatBuf = new Float32Array(analyser.fftSize);
        const byteBuf = new Uint8Array(analyser.fftSize);
        const VAD_THRESHOLD = 0.02;
        const SILENCE_MS = 800;
        let speechDetected = false;
        let silenceSince = null;

        cv.vadTimerId = setInterval(() => {
          if (!cv.active || cv.muted || token !== cv.turnToken || !recorder || recorder.state !== "recording") {
            return;
          }
          const rms = computeAnalyserRms(analyser, floatBuf, byteBuf);
          const now = performance.now();
          if (rms > VAD_THRESHOLD) {
            speechDetected = true;
            silenceSince = null;
          } else if (speechDetected) {
            if (silenceSince === null) {
              silenceSince = now;
            } else if (now - silenceSince >= SILENCE_MS) {
              try {
                recorder.stop();
              } catch (_e) {
                // ignore stop error
              }
            }
          }
        }, 50);
      } catch (_e) {
        cv.analyser = null;
        cv.waveFallback = true;
      }
    }

    cv.maxTimerId = setTimeout(() => {
      if (cv.active && !cv.muted && token === cv.turnToken && recorder && recorder.state === "recording") {
        try {
          recorder.stop();
        } catch (_e) {
          // ignore stop error
        }
      }
    }, 25000);

    try {
      recorder.start();
      cv.phase = "listening";
      syncCoachVoiceUi();
    } catch (err) {
      showToast((err && err.message) || "Could not start recording.", true);
      cv.muted = true;
      cv.phase = "muted";
      syncCoachVoiceUi();
    }
  }

  async function processCoachVoiceBlob(blob, token) {
    const cv = state.coachVoice;
    if (!state.coachSession || !state.coachSession.session_id) {
      stopCoachVoice();
      return;
    }

    cv.phase = "thinking";
    cv.analyser = null;
    cv.waveFallback = false;
    syncCoachVoiceUi();

    const fd = new FormData();
    fd.append("audio", blob, "note.webm");
    fd.append("rep", currentRepName());

    const controller = new AbortController();
    cv.abortController = controller;

    let res = null;
    try {
      res = await apiJson(
        `/api/coach/${encodeURIComponent(state.coachSession.session_id)}/voice?speak=false`,
        {
          method: "POST",
          body: fd,
          signal: controller.signal,
        }
      );
    } catch (err) {
      if (cv.abortController === controller) cv.abortController = null;
      if (err && err.name === "AbortError") return;
      if (token !== cv.turnToken || !cv.active) return;
      const msg = (err && err.message) || "Voice conversation failed.";
      if (/empty text|no speech|didn't catch/i.test(msg)) {
        showToast("Didn't catch that — listening again…");
        if (cv.muted) {
          cv.phase = "muted";
          syncCoachVoiceUi();
          return;
        }
        cv.resumeTimerId = setTimeout(() => {
          cv.resumeTimerId = null;
          if (cv.active && !cv.muted && token === cv.turnToken) startUploadVoiceTurn();
        }, 600);
        return;
      }
      showToast(msg, true);
      if (cv.muted) {
        cv.phase = "muted";
        syncCoachVoiceUi();
      } else {
        endCoachCall();
      }
      return;
    }

    if (cv.abortController === controller) cv.abortController = null;
    if (token !== cv.turnToken || !cv.active) return;

    if (res && res.transcript) {
      cv.lastRepCaption = res.transcript;
      syncCallCaptions();
    }

    let coachText = "";
    if (res && res.session) {
      state.coachSession = res.session;
      if (res.session.synced && res.session.synced.ok) {
        state.coachLastSyncedId = res.session.session_id;
        showToast(`Synced to ${crmLabel()}`);
        refreshStatsSilent();
        loadDashboard();
        loadCrmOverview();
      }
      const msgs = res.session.messages || [];
      for (let i = msgs.length - 1; i >= 0; i -= 1) {
        if (msgs[i].role !== "rep" && msgs[i].content) {
          coachText = String(msgs[i].content).trim();
          cv.lastCoachCaption = coachText;
          break;
        }
      }
      syncCallIdentity();
      syncCallCaptions();
      renderCoachSession(res.session, { scrollLatest: true });
      if (cv.notesOpen) {
        renderCallNotesSheet();
      }
    }

    const isUploadAckOnly = Boolean(
      res &&
        res.session &&
        (res.session.ack_only === true ||
          res.session.conversation_state === "listening_for_rep")
    );
    if (isUploadAckOnly) {
      finishCoachSpeakingTurn(token);
      return;
    }

    const hasLegacyAudio = Boolean(res && res.audio_b64);
    if (!hasLegacyAudio && !coachText) {
      endCoachCall();
      showToast("Voice reply unavailable — continuing in text");
      return;
    }

    if (!hasLegacyAudio) {
      await playCoachReplySentences(coachText, token);
      return;
    }

    const mime = res.mime || "audio/mpeg";
    const audioSrc = `data:${mime};base64,${res.audio_b64}`;
    const audio = new Audio(audioSrc);
    cv.audioEl = audio;

    // Attach shared AudioContext analyser to animate waveform + orb rings from live reply audio
    const playbackCtx = getSharedPlaybackAudioCtx();
    cv.waveFallback = true;
    if (playbackCtx) {
      try {
        const src = playbackCtx.createMediaElementSource(audio);
        const analyser = playbackCtx.createAnalyser();
        analyser.fftSize = 256;
        src.connect(analyser);
        analyser.connect(playbackCtx.destination);
        cv.playbackSource = src;
        cv.playbackAnalyser = analyser;
        cv.analyser = analyser;
        cv.waveFallback = false;
      } catch (_e) {
        cv.analyser = null;
        cv.waveFallback = true;
      }
    }

    audio.onplaying = () => {
      if (!cv.active || token !== cv.turnToken || cv.audioEl !== audio) return;
      if (cv.muted) {
        stopCoachAudioPlayback();
        cv.phase = "muted";
        syncCoachVoiceUi();
        return;
      }
      if (playbackCtx && playbackCtx.state === "suspended" && typeof playbackCtx.resume === "function") {
        playbackCtx.resume().catch(() => {});
      }
      cv.phase = "speaking";
      syncCoachVoiceUi();
    };

    audio.onended = () => {
      finishCoachSpeakingTurn(token);
    };

    audio.onerror = () => {
      stopCoachAudioPlayback();
      if (!cv.active || token !== cv.turnToken) return;
      endCoachCall();
      showToast("Voice reply unavailable — continuing in text");
    };

    try {
      await audio.play();
    } catch (err) {
      if (!cv.active || token !== cv.turnToken || cv.audioEl !== audio) return;
      stopCoachAudioPlayback();
      if (err && err.name === "AbortError") return;
      if (err && err.name === "NotAllowedError") {
        showToast((err && err.message) || "Audio playback blocked.", true);
        finishCoachSpeakingTurn(token);
      } else {
        endCoachCall();
        showToast("Voice reply unavailable — continuing in text");
      }
    }
  }

  function handleCallOrbClick() {
    const cv = state.coachVoice;
    if (!cv.active) return;
    if (cv.muted || cv.phase === "muted") {
      toggleCallMute();
      return;
    }
    if (cv.phase === "speaking") {
      // Barge-in: stop audio immediately and listen for the next turn
      stopCoachAudioPlayback();
      if (cv.liveMode) {
        cv.analyser = cv.micAnalyser;
        cv.waveFallback = !cv.micAnalyser;
        cv.phase = cv.wsReady ? "listening" : "connecting";
        syncCoachVoiceUi();
      } else {
        startUploadVoiceTurn();
      }
      return;
    }
    if (cv.phase === "listening") {
      if (cv.liveMode) {
        if (cv.ws && cv.ws.readyState === WebSocket.OPEN) {
          try {
            cv.ws.send(JSON.stringify({ type: "flush" }));
          } catch (_e) {
            // ignore flush errors
          }
        }
        return;
      }
      // Finish recording early and process what was said
      if (cv.mediaRecorder && cv.mediaRecorder.state === "recording") {
        try {
          cv.mediaRecorder.stop();
        } catch (_e) {
          // ignore stop errors
        }
      }
    }
  }

  function renderCoachSession(session, opts) {
    const keepFocus = opts && opts.keepFocus;
    const isSameSession = state.coachRenderedSessionId === session.session_id;
    const prevCount = isSameSession ? state.coachRenderedMsgCount : 0;
    const msgs = session.messages || [];
    const animateFrom = isSameSession ? prevCount : Math.max(0, msgs.length - 1);
    state.coachRenderedSessionId = session.session_id;
    state.coachRenderedMsgCount = msgs.length;

    el("coach-loading").classList.add("hidden");
    const view = el("coach-session-view");
    view.classList.remove("hidden");
    syncBodyDockClasses();

    const cust = session.customer;
    const deal = session.deal;
    const slots = session.slots || {};
    const conv = session.conversion || { probability: 0.5, tier: "B", drivers: [], movement: 0 };

    const headerTitle = cust
      ? [cust.name, cust.company].filter(Boolean).join(" · ")
      : "AI Sales Agent";
    const headerSub = cust
      ? [cust.title, formatIndustry(cust.industry), cust.city].filter(Boolean).join(" · ")
      : `Mention any existing or new client — I'll pull context, coach you, and sync updates to ${crmLabel()}.`;

    const stageLabel = slots.stage || (deal && deal.stage) || "";
    const amtVal = slots.amount || (deal && deal.amount);
    const compRaw = slots.competitor || (deal && deal.competitor);
    const compClean =
      compRaw && String(compRaw).trim().toLowerCase() !== "none" ? String(compRaw).trim() : "";

    const metaParts = [];
    if (stageLabel) metaParts.push(`<span class="stage-pill">${escapeHtml(stageLabel)}</span>`);
    if (amtVal) metaParts.push(`<span class="meta-amount">${escapeHtml(formatInr(amtVal))}</span>`);
    if (compClean) metaParts.push(`<span class="meta-competitor">vs ${escapeHtml(compClean)}</span>`);

    const sched = session.scheduled;
    const bookedStripHtml = sched && sched.start
      ? `<div class="booked-strip" id="coach-booked-strip">
          <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="4" width="18" height="18" rx="2"></rect><line x1="16" y1="2" x2="16" y2="6"></line><line x1="8" y1="2" x2="8" y2="6"></line><line x1="3" y1="10" x2="21" y2="10"></line></svg>
          <span>Meeting booked · ${escapeHtml(formatBookedDateTime(sched.start))}</span>
        </div>`
      : "";

    const isSyncedThisSession =
      state.coachLastSyncedId === session.session_id || Boolean(session.synced && session.synced.ok);

    const lastMsg = msgs.length ? msgs[msgs.length - 1] : null;
    const lastRoleIsCoach = Boolean(lastMsg && lastMsg.role === "coach");
    const isMidBriefing =
      session.conversation_state === "listening_for_rep" ||
      Boolean(session.ack_only);
    const showSuggestionChip =
      !isMidBriefing && lastRoleIsCoach && Boolean(session.next_question);

    const suggestionHtml = showSuggestionChip
      ? `
        <button id="btn-coach-suggestion" class="suggestion-chip" type="button">
          <span class="suggestion-text"><span class="suggestion-prefix">Ask: </span>${escapeHtml(session.next_question)}</span>
          <span class="suggestion-send">Send</span>
        </button>
      `
      : "";

    view.innerHTML = `
      <div class="coach-session-header">
        <button id="btn-coach-back" class="back-btn" type="button">
          <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="15 18 9 12 15 6"></polyline></svg>
          <span>AI Agent</span>
        </button>

        <div class="coach-customer-head">
          <h1 class="h1">${escapeHtml(headerTitle)}</h1>
          ${headerSub ? `<p class="page-sub">${escapeHtml(headerSub)}</p>` : ""}
          ${metaParts.length ? `<div class="meta-row">${metaParts.join("")}</div>` : ""}
          ${bookedStripHtml}
        </div>
      </div>

      <div class="coach-layout">
        <div class="coach-insights-col">
          <div class="coach-win-area">
            ${renderWinChanceHtml({
              probability: conv.probability,
              tier: conv.tier,
              movement: conv.movement,
            })}
          </div>
          <div class="coach-crm-sync-bar">
            <div class="coach-crm-sync-row">
              <button id="btn-coach-sync-crm" class="btn btn-primary btn-sm" type="button" ${state.coachSyncBusy ? "disabled" : ""}>
                ${state.coachSyncBusy ? "Syncing…" : isSyncedThisSession ? "Synced ✓ · Sync again" : "Sync to CRM"}
              </button>
              ${
                isSyncedThisSession
                  ? `<button id="btn-coach-view-crm" class="text-link" type="button">View in CRM →</button>`
                  : `<span class="coach-crm-sync-meta">Or say “sync to CRM”</span>`
              }
            </div>
          </div>
          <div class="coach-accordions-area">
            ${renderCoachInsightsAccordions(session)}
          </div>
        </div>

        <div class="coach-chat-area">
          ${msgs.length <= 1 ? `
            <div class="desktop-call-banner">
              <button id="btn-coach-voice-desktop" class="btn btn-secondary desktop-call-btn" type="button" aria-label="Start voice call">
                ${voiceMicSvg()}
                <span>Start voice call</span>
              </button>
            </div>
          ` : ""}
          <div id="coach-chat-thread" class="chat-thread" aria-live="polite">
            ${renderCoachMessagesHtml(msgs, animateFrom)}
          </div>

          <div class="composer-dock">
            <div class="composer-dock-inner">
              ${suggestionHtml}
              <div id="coach-composer-bar" class="composer-bar">
                <button id="btn-coach-voice" class="composer-call-btn" type="button" aria-label="Start voice call" title="Start voice call">
                  ${voiceMicSvg()}
                  <span>Call</span>
                </button>
                <button id="btn-open-schedule" class="composer-tool-btn" type="button" aria-label="Book meeting" title="Book meeting">
                  <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                    <rect x="3" y="4" width="18" height="18" rx="2"></rect>
                    <line x1="16" y1="2" x2="16" y2="6"></line>
                    <line x1="8" y1="2" x2="8" y2="6"></line>
                    <line x1="3" y1="10" x2="21" y2="10"></line>
                  </svg>
                </button>
                <button id="btn-coach-save-note" class="composer-tool-btn" type="button" aria-label="Save note to CRM" title="Save note to CRM">
                  <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                    <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"></path>
                    <polyline points="14 2 14 8 20 8"></polyline>
                    <line x1="8" y1="13" x2="16" y2="13"></line>
                    <line x1="8" y1="17" x2="13" y2="17"></line>
                  </svg>
                </button>
                <div class="composer-input-wrap">
                  <label for="coach-chat-input" class="sr-only">Message AI Agent</label>
                  <input
                    id="coach-chat-input"
                    class="composer-input"
                    type="text"
                    placeholder="Tell AI what happened, or say “sync to CRM”…"
                    autocomplete="off"
                  />
                  <button id="btn-coach-send" class="composer-send-btn" type="button" aria-label="Send message">
                    <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                      <line x1="12" y1="19" x2="12" y2="5"></line>
                      <polyline points="5 12 12 5 19 12"></polyline>
                    </svg>
                  </button>
                </div>
              </div>
            </div>
          </div>
        </div>
      </div>
    `;

    bindCoachSessionEvents();
    syncCoachVoiceUi();

    if (keepFocus) {
      const inp = el("coach-chat-input");
      if (inp) inp.focus({ preventScroll: true });
    }

    scrollChatThreadToBottom(!isSameSession);
  }

  function bindCoachSessionEvents() {
    const backBtn = el("btn-coach-back");
    if (backBtn) {
      backBtn.addEventListener("click", () => showCoachPicker());
    }

    const syncBtn = el("btn-coach-sync-crm");
    if (syncBtn) {
      syncBtn.addEventListener("click", syncCoachToCrm);
    }

    const viewCrmBtn = el("btn-coach-view-crm");
    if (viewCrmBtn) {
      viewCrmBtn.addEventListener("click", () => {
        state.crmTab = "captures";
        switchScreen("crm");
      });
    }

    // Accordions (single open at a time)
    bindSingleOpenAccordions(
      el("coach-accordions"),
      () => state.coachOpenAccordion,
      (key) => {
        state.coachOpenAccordion = key;
      }
    );

    const sugBtn = el("btn-coach-suggestion");
    if (sugBtn && state.coachSession && state.coachSession.next_question) {
      sugBtn.addEventListener("click", () => {
        sendCoachReply(state.coachSession.next_question);
      });
    }

    const chatInp = el("coach-chat-input");
    const sendBtn = el("btn-coach-send");
    if (chatInp && sendBtn) {
      sendBtn.addEventListener("click", () => sendCoachReply(chatInp.value));
      chatInp.addEventListener("keydown", (ev) => {
        if (ev.key === "Enter") {
          ev.preventDefault();
          sendCoachReply(chatInp.value);
        }
      });
    }

    const voiceBtn = el("btn-coach-voice");
    if (voiceBtn) {
      voiceBtn.addEventListener("click", openCoachCall);
    }

    const desktopVoiceBtn = el("btn-coach-voice-desktop");
    if (desktopVoiceBtn) {
      desktopVoiceBtn.addEventListener("click", openCoachCall);
    }

    const schedBtn = el("btn-open-schedule");
    if (schedBtn) {
      schedBtn.addEventListener("click", openScheduleSheet);
    }

    const saveBtn = el("btn-coach-save-note");
    if (saveBtn) {
      saveBtn.addEventListener("click", saveCoachPrivateNote);
    }
  }

  async function syncCoachToCrm() {
    if (!state.coachSession || state.coachSyncBusy) return;
    state.coachSyncBusy = true;
    const btns = [el("btn-coach-sync-crm"), el("btn-call-notes-sync")].filter(Boolean);
    btns.forEach((b) => {
      b.disabled = true;
      b.textContent = "Syncing…";
    });
    try {
      const res = await apiJson(
        `/api/coach/${encodeURIComponent(state.coachSession.session_id)}/sync-crm`,
        { method: "POST" }
      );
      if (res && res.session) {
        state.coachSession = res.session;
      }
      state.coachLastSyncedId = state.coachSession.session_id;
      const summary = (res && res.written && res.written.length)
        ? `Synced to ${crmLabel()} · ${res.written[0]}`
        : `Synced to ${crmLabel()}`;
      showToast(summary);
      renderCoachSession(state.coachSession);
      if (state.coachVoice.notesOpen) {
        renderCallNotesSheet();
      }
      refreshStatsSilent();
      loadDashboard();
      loadCrmOverview();
    } catch (err) {
      showToast(err.message || "Could not sync to CRM. Mention a customer first.", true);
      btns.forEach((b) => {
        b.disabled = false;
        b.textContent = "Sync to CRM";
      });
    } finally {
      state.coachSyncBusy = false;
    }
  }

  async function sendCoachReply(rawText) {
    if (!state.coachSession || state.coachBusy) return;
    const message = (rawText || "").trim();
    if (!message) return;

    if (state.coachVoice.active) {
      stopCoachVoice();
    }

    state.coachBusy = true;
    const chatInp = el("coach-chat-input");
    const sendBtn = el("btn-coach-send");
    const sugBtn = el("btn-coach-suggestion");
    const thread = el("coach-chat-thread");

    if (chatInp) chatInp.value = "";
    if (sendBtn) sendBtn.disabled = true;
    if (sugBtn) {
      sugBtn.disabled = true;
      sugBtn.classList.add("hidden");
    }

    // Optimistic append without jumping layout
    if (thread) {
      const idleHint = el("coach-idle-hint");
      if (idleHint) idleHint.remove();

      const repGroup = document.createElement("div");
      repGroup.className = "chat-group rep";
      const repBubble = document.createElement("div");
      repBubble.className = "chat-bubble rep bubble-enter";
      repBubble.textContent = message;
      const repTs = document.createElement("div");
      repTs.className = "chat-timestamp";
      repTs.textContent = formatMessageTime();
      repGroup.appendChild(repBubble);
      repGroup.appendChild(repTs);
      thread.appendChild(repGroup);

      appendCoachThinkingBubble();
    }

    try {
      const updated = await apiJson(
        `/api/coach/${encodeURIComponent(state.coachSession.session_id)}/reply`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ message }),
        }
      );
      state.coachSession = updated;
      if (updated && updated.synced && updated.synced.ok) {
        state.coachLastSyncedId = updated.session_id;
        showToast(`Synced to ${crmLabel()}`);
        refreshStatsSilent();
        loadDashboard();
        loadCrmOverview();
      }
      renderCoachSession(updated, { keepFocus: true });
    } catch (err) {
      showToast(err.message || "Could not send message.", true);
      renderCoachSession(state.coachSession, { keepFocus: true });
    } finally {
      state.coachBusy = false;
    }
  }

  function openScheduleSheet() {
    if (!state.coachSession) return;
    const backdrop = el("schedule-sheet-backdrop");
    const startInp = el("sheet-sched-start");
    const titleInp = el("sheet-sched-title");
    const sched = state.coachSession.scheduled;
    if (startInp) {
      startInp.value = ((sched && sched.start) || defaultScheduleDateTime()).slice(0, 16);
    }
    if (titleInp) {
      titleInp.value = (sched && sched.title) || "";
    }
    if (backdrop) {
      backdrop.classList.remove("hidden");
      if (startInp) startInp.focus();
    }
  }

  function closeScheduleSheet() {
    const backdrop = el("schedule-sheet-backdrop");
    if (backdrop) backdrop.classList.add("hidden");
  }

  async function submitScheduleMeeting() {
    if (!state.coachSession) return;
    const startVal = (el("sheet-sched-start") && el("sheet-sched-start").value.trim()) || "";
    const titleVal = (el("sheet-sched-title") && el("sheet-sched-title").value.trim()) || "Follow-up call";
    if (!startVal) {
      showToast("Pick a date and time first.", true);
      return;
    }

    const btn = el("btn-sheet-book");
    if (btn) {
      btn.disabled = true;
      btn.textContent = "Booking…";
    }

    try {
      const res = await apiJson(
        `/api/coach/${encodeURIComponent(state.coachSession.session_id)}/schedule`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ start: startVal, title: titleVal }),
        }
      );
      state.coachSession = res.session;
      closeScheduleSheet();
      renderCoachSession(res.session);
      if (state.coachVoice.notesOpen) {
        renderCallNotesSheet();
      }
      showToast("Meeting booked");
      loadDashboard();
      loadCrmOverview();
    } catch (err) {
      showToast(err.message || "Could not book meeting.", true);
    } finally {
      if (btn) {
        btn.disabled = false;
        btn.textContent = "Book meeting";
      }
    }
  }

  async function saveCoachPrivateNote() {
    if (!state.coachSession) return;
    const btns = [el("btn-coach-save-note"), el("btn-call-notes-save")].filter(Boolean);
    btns.forEach((b) => {
      b.disabled = true;
    });
    try {
      const res = await apiJson(
        `/api/coach/${encodeURIComponent(state.coachSession.session_id)}/save-note`,
        { method: "POST" }
      );
      state.coachSession = res.session;
      if (state.coachVoice.notesOpen) {
        renderCallNotesSheet();
      }
      showToast(`Note saved to ${crmLabel()}`);
      refreshStatsSilent();
      loadCrmOverview();
    } catch (err) {
      showToast(err.message || "Could not save note.", true);
    } finally {
      btns.forEach((b) => {
        b.disabled = false;
      });
    }
  }

  // ===========================================================================
  // TAB 2: LOG (Voice + Typed Note -> Review Sheet -> Success Sheet)
  // ===========================================================================
  function updateRecordTimer() {
    if (!state.recordStartTs) return;
    const secs = Math.floor((Date.now() - state.recordStartTs) / 1000);
    const mm = String(Math.floor(secs / 60)).padStart(2, "0");
    const ss = String(secs % 60).padStart(2, "0");
    const node = el("mic-timer");
    if (node) node.textContent = `${mm}:${ss}`;
  }

  function resetDictationUi() {
    clearInterval(state.recordTimerId);
    state.isDictating = false;
    state.speechRecognition = null;
    el("mic-ring").classList.remove("recording");
    el("mic-status").textContent = "Tap to record";
    el("mic-timer").classList.add("hidden");
  }

  async function toggleMic() {
    const serverStt = (state.health && state.health.engines && state.health.engines.stt) || "none";

    // Browser Web Speech dictation fallback when server STT is not configured
    if (serverStt === "none") {
      if (state.isDictating && state.speechRecognition) {
        state.speechRecognition.stop();
        return;
      }

      const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;
      if (!SpeechRec) {
        showToast("Voice capture unavailable in this browser. Type your note below.", true);
        el("note-textarea").focus();
        return;
      }

      const rec = new SpeechRec();
      rec.lang = "en-IN";
      rec.continuous = true;
      rec.interimResults = true;
      state.dictationPrefix = el("note-textarea").value.trim();

      rec.onresult = (ev) => {
        let finalPart = "";
        let interimPart = "";
        for (let i = 0; i < ev.results.length; i += 1) {
          const res = ev.results[i];
          const text = (res[0] && res[0].transcript) || "";
          if (res.isFinal) {
            finalPart += text;
          } else {
            interimPart += text;
          }
        }
        const combined = (finalPart + interimPart).trim();
        const parts = [];
        if (state.dictationPrefix) parts.push(state.dictationPrefix);
        if (combined) parts.push(combined);
        el("note-textarea").value = parts.join(" ");
      };

      rec.onerror = (ev) => {
        const code = (ev && ev.error) || "unknown";
        let msg = `Voice dictation error (${code}). Type your note below.`;
        if (code === "not-allowed" || code === "service-not-allowed") {
          msg = "Microphone permission not granted. Type your note below.";
        } else if (code === "no-speech") {
          msg = "No speech detected. Tap to try again or type below.";
        } else if (code === "audio-capture") {
          msg = "No microphone found. Type your note below.";
        }
        showToast(msg, true);
        resetDictationUi();
      };

      rec.onend = () => {
        resetDictationUi();
      };

      try {
        state.speechRecognition = rec;
        state.isDictating = true;
        state.recordStartTs = Date.now();
        el("mic-ring").classList.add("recording");
        el("mic-status").textContent = "Listening… tap to stop";
        el("mic-timer").textContent = "00:00";
        el("mic-timer").classList.remove("hidden");
        state.recordTimerId = setInterval(updateRecordTimer, 500);
        rec.start();
      } catch (_err) {
        resetDictationUi();
        showToast("Microphone permission not granted. Type your note below.", true);
        el("note-textarea").focus();
      }
      return;
    }

    if (state.mediaRecorder && state.mediaRecorder.state === "recording") {
      state.mediaRecorder.stop();
      return;
    }

    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      showToast("Microphone capture unavailable in this browser. Type your note below.", true);
      el("note-textarea").focus();
      return;
    }

    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      state.audioChunks = [];
      const recorder = new MediaRecorder(stream);
      state.mediaRecorder = recorder;

      recorder.ondataavailable = (ev) => {
        if (ev.data && ev.data.size > 0) state.audioChunks.push(ev.data);
      };

      recorder.onstop = async () => {
        clearInterval(state.recordTimerId);
        el("mic-ring").classList.remove("recording");
        el("mic-status").textContent = "Tap to record";
        el("mic-timer").classList.add("hidden");
        stream.getTracks().forEach((t) => t.stop());

        const blob = new Blob(state.audioChunks, { type: recorder.mimeType || "audio/webm" });
        await submitVoiceBlob(blob);
      };

      recorder.start();
      state.recordStartTs = Date.now();
      el("mic-ring").classList.add("recording");
      el("mic-status").textContent = "Listening… tap to stop";
      el("mic-timer").textContent = "00:00";
      el("mic-timer").classList.remove("hidden");
      state.recordTimerId = setInterval(updateRecordTimer, 500);
    } catch (_err) {
      showToast("Microphone permission not granted. Type your note below.", true);
      el("note-textarea").focus();
    }
  }

  async function submitVoiceBlob(blob) {
    state.planStartedAt = performance.now();
    el("capture-card").classList.add("hidden");
    el("receipt-card").classList.add("hidden");
    el("plan-card").classList.add("hidden");
    el("loading-card").classList.remove("hidden");

    const fd = new FormData();
    fd.append("audio", blob, "note.webm");
    fd.append("rep", currentRepName());

    try {
      const res = await apiJson("/api/voice", { method: "POST", body: fd });
      el("note-textarea").value = res.transcript || "";
      renderReviewSheet(res.plan);
    } catch (err) {
      el("loading-card").classList.add("hidden");
      el("capture-card").classList.remove("hidden");
      showToast(err.message || "Voice transcription unavailable; type your note below.", true);
      el("note-textarea").focus();
    }
  }

  async function submitTypedNote() {
    if (state.isDictating && state.speechRecognition) {
      state.speechRecognition.stop();
    }
    const transcript = el("note-textarea").value.trim();
    if (!transcript) {
      showToast("Enter a call summary or tap Use demo note.", true);
      el("note-textarea").focus();
      return;
    }

    state.planStartedAt = performance.now();
    el("capture-card").classList.add("hidden");
    el("receipt-card").classList.add("hidden");
    el("plan-card").classList.add("hidden");
    el("loading-card").classList.remove("hidden");

    try {
      const res = await apiJson("/api/note", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          transcript,
          rep: currentRepName(),
        }),
      });
      renderReviewSheet(res.plan);
    } catch (err) {
      el("loading-card").classList.add("hidden");
      el("capture-card").classList.remove("hidden");
      showToast(err.message || "Could not process note.", true);
    }
  }

  function renderPlanDetailsHtml(plan) {
    const parts = [];
    const enr = plan.enrichment;
    if (enr && enr.provider && enr.provider !== "none") {
      const comp = enr.company || {};
      const meta = [comp.industry ? formatIndustry(comp.industry) : "", comp.city, comp.employees_band]
        .filter(Boolean)
        .join(" · ");
      const summaryLine = enr.summary || meta;
      if (summaryLine) {
        parts.push(`
          <div class="say-block">
            <div class="say-label">Account profile</div>
            <p class="say-opening">${escapeHtml(summaryLine)}</p>
          </div>
        `);
      }
    }

    const pred = plan.prediction || {};
    if (pred.similar && pred.similar.length) {
      const simRows = pred.similar
        .map(
          (s) => `
          <div class="kv-row">
            <span class="kv-label">${escapeHtml(s.company || s.title)}</span>
            <span class="kv-val">${escapeHtml(formatInr(s.amount))}${s.similarity ? " · " + Math.round(Number(s.similarity) * 100) + "%" : ""}</span>
          </div>
        `
        )
        .join("");
      parts.push(`
        <div class="say-block">
          <div class="say-label">Similar won deals</div>
          <div>${simRows}</div>
        </div>
      `);
    }

    if (pred.drivers && pred.drivers.length) {
      parts.push(`
        <div class="say-block">
          <div class="say-label">Why this score</div>
          <div>${renderDriversRowsHtml(pred.drivers)}</div>
        </div>
      `);
    }

    return parts.length ? parts.join("") : `<div class="caption">No additional details for this note.</div>`;
  }

  function renderReviewSheet(plan) {
    state.currentPlan = JSON.parse(JSON.stringify(plan));
    const cust = state.currentPlan.customer || {};
    state.selectedCustomerId = cust.match ? cust.match.customer_id : null;

    el("loading-card").classList.add("hidden");
    const container = el("plan-card");
    container.classList.remove("hidden");
    syncBodyDockClasses();

    const pred = plan.prediction || { probability: 0.5, tier: "B", drivers: [], similar: [] };
    const probPct = Math.round(Number(pred.probability || 0) * 100);
    const dotTone = chanceTone(probPct);

    const clarifyHtml =
      plan.needs_clarification && plan.needs_clarification.length
        ? `<div class="clarify-line">Clarify next: ${plan.needs_clarification.map(escapeHtml).join(" · ")}</div>`
        : "";

    const candidates = cust.candidates || [];
    const hasCandidates = candidates.length > 0;
    const isNewCustomer = !cust.match && !cust.needs_customer_choice;

    let customerTitle = "New prospect";
    if (cust.match) {
      customerTitle = [cust.match.name, cust.match.company].filter(Boolean).join(" · ");
    } else if (cust.needs_customer_choice) {
      customerTitle = "Choose customer";
    } else {
      const ext = cust.extracted || {};
      customerTitle = [ext.name || "New prospect", ext.company].filter(Boolean).join(" · ");
    }

    const newPillHtml = isNewCustomer
      ? `<span class="soft-pill warn">New customer</span>`
      : "";

    const changeBtnHtml = hasCandidates
      ? `<button id="btn-change-customer" class="text-link" type="button">Change</button>`
      : "";

    const drawerOpenByDefault = Boolean(cust.needs_customer_choice && hasCandidates);
    const candidatesDrawerHtml = hasCandidates
      ? `
        <div id="candidates-drawer" class="candidate-drawer ${drawerOpenByDefault ? "" : "hidden"}">
          ${candidates
            .map(
              (c) => `
              <button
                type="button"
                class="candidate-pick-btn ${state.selectedCustomerId === c.customer_id ? "selected" : ""}"
                data-cid="${c.customer_id}"
                data-cname="${escapeHtml(c.name)}"
                data-ccomp="${escapeHtml(c.company || "")}"
              >
                <span><strong>${escapeHtml(c.name)}</strong>${c.company ? " · " + escapeHtml(c.company) : ""}</span>
                <span class="caption">${escapeHtml(c.city || "")}</span>
              </button>
            `
            )
            .join("")}
        </div>
      `
      : "";

    const currentStage = (plan.deal && plan.deal.stage) || "qualified";
    const stageOptions =
      currentStage === "new" && !BASE_STAGES.includes("new")
        ? ["new", ...BASE_STAGES.slice(0, 5)]
        : BASE_STAGES;

    const stagePillsHtml = stageOptions
      .map(
        (st) =>
          `<button type="button" class="stage-opt ${currentStage === st ? "active" : ""}" data-stage="${st}" aria-pressed="${currentStage === st ? "true" : "false"}">${st}</button>`
      )
      .join("");

    const tasks = plan.tasks && plan.tasks.length ? plan.tasks : [{ title: "", due: "" }];
    const tasksHtml = tasks
      .map(
        (t, idx) => `
        <div class="task-inline-grid" data-task-idx="${idx}" style="${idx > 0 ? "margin-top:8px;" : ""}">
          <input type="text" class="field-input task-title-input" value="${escapeHtml(t.title || "")}" placeholder="Next task (optional)" aria-label="Task title" />
          <input type="date" class="field-input task-due-input" value="${escapeHtml((t.due || "").slice(0, 10))}" aria-label="Task due date" />
        </div>
      `
      )
      .join("");

    const meeting = plan.meeting || null;
    const meetingFieldHtml = meeting
      ? `
        <div class="field-group">
          <span class="field-label">Meeting</span>
          <div class="task-inline-grid">
            <input id="edit-meeting-start" class="field-input" type="datetime-local" value="${escapeHtml((meeting.start || "").slice(0, 16))}" aria-label="Meeting date and time" />
            <input id="edit-meeting-title" class="field-input" type="text" value="${escapeHtml(meeting.title || "")}" placeholder="Meeting title" aria-label="Meeting title" />
          </div>
        </div>
      `
      : "";

    container.innerHTML = `
      <div class="review-stack">
        <div class="page-head" style="margin-bottom:2px;">
          <h1 class="h1">Review update</h1>
          <p class="page-sub">Nothing is saved yet</p>
        </div>

        ${clarifyHtml}

        <div class="surface-card">
          <div class="review-customer-row">
            <div class="review-customer-info">
              <div class="review-customer-name">
                <span id="selected-cust-label">${escapeHtml(customerTitle)}</span>
                ${newPillHtml}
              </div>
            </div>
            ${changeBtnHtml}
          </div>
          ${candidatesDrawerHtml}
          <div class="review-win-line">
            <span class="win-dot ${dotTone}" aria-hidden="true"></span>
            <span>Win chance ${probPct}%</span>
          </div>
        </div>

        <div class="surface-card">
          <div class="field-group">
            <span class="field-label">Stage</span>
            <div id="plan-stage-chips" class="stage-pills" role="group" aria-label="Deal stage">
              ${stagePillsHtml}
            </div>
          </div>

          <div class="field-group">
            <label class="field-label" for="edit-amount">Amount</label>
            <div class="prefix-input-wrap">
              <span class="prefix-label">INR</span>
              <input
                id="edit-amount"
                class="prefix-input"
                type="number"
                min="0"
                step="500"
                value="${plan.deal && plan.deal.amount !== null && plan.deal.amount !== undefined ? escapeHtml(plan.deal.amount) : ""}"
                placeholder="15000"
              />
            </div>
          </div>

          <div class="field-group">
            <label class="field-label" for="edit-note">Note</label>
            <textarea id="edit-note" class="field-textarea" rows="2">${escapeHtml(plan.note || "")}</textarea>
          </div>

          <div class="field-group">
            <span class="field-label">Next task</span>
            <div id="edit-tasks-list">${tasksHtml}</div>
          </div>

          ${meetingFieldHtml}
        </div>

        <div class="accordion-list">
          <div class="accordion-item" id="plan-details-acc">
            <button type="button" class="accordion-trigger" aria-expanded="false" aria-controls="plan-details-panel">
              <span class="accordion-title">Details</span>
              <span class="accordion-right">${chevronDownSvg()}</span>
            </button>
            <div id="plan-details-panel" class="accordion-panel hidden">
              ${renderPlanDetailsHtml(plan)}
            </div>
          </div>
        </div>

        <div class="review-footer">
          <button id="btn-cancel-plan" class="btn btn-ghost" type="button">Cancel</button>
          <button id="btn-confirm-plan" class="btn btn-primary" type="button">Confirm &amp; write</button>
        </div>
      </div>
    `;

    bindReviewSheetEvents();
    window.scrollTo({ top: 0, behavior: "instant" });
  }

  function syncPlanEditsFromDom() {
    if (!state.currentPlan) return;
    const plan = state.currentPlan;
    plan.deal = plan.deal || {};
    const amtRaw = el("edit-amount") ? el("edit-amount").value.trim() : "";
    plan.deal.amount = amtRaw !== "" ? Number(amtRaw) : null;
    if (el("edit-note")) {
      plan.note = el("edit-note").value.trim();
    }

    const taskRows = document.querySelectorAll("#edit-tasks-list [data-task-idx]");
    const updatedTasks = [];
    taskRows.forEach((row) => {
      const title = row.querySelector(".task-title-input").value.trim();
      const due = row.querySelector(".task-due-input").value.trim() || null;
      if (title) updatedTasks.push({ title, due });
    });
    plan.tasks = updatedTasks;

    if (plan.meeting && el("edit-meeting-title") && el("edit-meeting-start")) {
      const mTitle = el("edit-meeting-title").value.trim();
      const mStart = el("edit-meeting-start").value.trim();
      plan.meeting = mTitle && mStart ? { ...plan.meeting, title: mTitle, start: mStart } : null;
    }
  }

  function bindReviewSheetEvents() {
    // Stage segmented pill group
    document.querySelectorAll("#plan-stage-chips .stage-opt").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.querySelectorAll("#plan-stage-chips .stage-opt").forEach((other) => {
          const active = other === btn;
          other.classList.toggle("active", active);
          other.setAttribute("aria-pressed", String(active));
        });
        state.currentPlan.deal.stage = btn.dataset.stage;
      });
    });

    // Change customer link
    const changeBtn = el("btn-change-customer");
    const drawer = el("candidates-drawer");
    if (changeBtn && drawer) {
      changeBtn.addEventListener("click", () => {
        drawer.classList.toggle("hidden");
      });
    }

    // Candidate buttons
    document.querySelectorAll("#candidates-drawer .candidate-pick-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.selectedCustomerId = Number(btn.dataset.cid);
        const lbl = el("selected-cust-label");
        if (lbl) {
          lbl.textContent = [btn.dataset.cname, btn.dataset.ccomp].filter(Boolean).join(" · ");
        }
        document.querySelectorAll("#candidates-drawer .candidate-pick-btn").forEach((other) => {
          other.classList.toggle("selected", Number(other.dataset.cid) === state.selectedCustomerId);
        });
        if (drawer) drawer.classList.add("hidden");
      });
    });

    // Details accordion
    const detailsAcc = el("plan-details-acc");
    if (detailsAcc) {
      const trig = detailsAcc.querySelector(".accordion-trigger");
      const panel = el("plan-details-panel");
      trig.addEventListener("click", () => {
        const isOpen = !detailsAcc.classList.contains("open");
        detailsAcc.classList.toggle("open", isOpen);
        trig.setAttribute("aria-expanded", String(isOpen));
        panel.classList.toggle("hidden", !isOpen);
      });
    }

    // Cancel
    el("btn-cancel-plan").addEventListener("click", async () => {
      if (!state.currentPlan) return;
      try {
        await apiJson(`/api/plans/${state.currentPlan.id}/cancel`, { method: "POST" });
      } catch (_e) {
        // ignore cancel failure
      }
      resetToNewNote();
    });

    // Confirm
    el("btn-confirm-plan").addEventListener("click", confirmCurrentPlan);
  }

  async function confirmCurrentPlan() {
    if (!state.currentPlan) return;
    syncPlanEditsFromDom();

    const custBlock = state.currentPlan.customer || {};
    if (custBlock.needs_customer_choice && !state.selectedCustomerId) {
      showToast("Select a matching customer before confirming.", true);
      const drawer = el("candidates-drawer");
      if (drawer) drawer.classList.remove("hidden");
      return;
    }

    const confirmBtn = el("btn-confirm-plan");
    confirmBtn.disabled = true;
    confirmBtn.textContent = "Saving…";

    const body = {
      customer_id: state.selectedCustomerId,
      deal: state.currentPlan.deal,
      note: state.currentPlan.note,
      tasks: state.currentPlan.tasks,
      meeting: state.currentPlan.meeting,
    };

    try {
      const receipt = await apiJson(`/api/plans/${state.currentPlan.id}/confirm`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      const elapsedSec = state.planStartedAt
        ? Math.max(0.4, (performance.now() - state.planStartedAt) / 1000).toFixed(1)
        : "1.2";
      renderSuccessSheet(receipt, elapsedSec);
      refreshStatsSilent();
    } catch (err) {
      showToast(err.message || "Could not confirm update.", true);
      confirmBtn.disabled = false;
      confirmBtn.textContent = "Confirm & write";
    }
  }

  function renderSuccessSheet(receipt, elapsedSec) {
    el("plan-card").classList.add("hidden");
    const box = el("receipt-card");
    box.classList.remove("hidden");
    syncBodyDockClasses();

    box.innerHTML = `
      <div class="success-sheet">
        <div class="success-check" aria-hidden="true">
          <svg viewBox="0 0 24 24" width="28" height="28" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round">
            <polyline points="20 6 9 17 4 12"></polyline>
          </svg>
        </div>
        <h1 class="h1">Saved to CRM</h1>
        <p class="success-timing">Logged in ${escapeHtml(elapsedSec)}s — typing takes ~4 min</p>
        <div class="success-actions">
          <button id="btn-view-crm" class="btn btn-primary" type="button">View in CRM</button>
          <button id="btn-view-deal" class="btn btn-secondary" type="button">View deal</button>
          <button id="btn-new-note" class="btn btn-ghost" type="button">Log another</button>
        </div>
      </div>
    `;

    el("btn-view-crm").addEventListener("click", () => {
      state.crmTab = "captures";
      switchScreen("crm");
    });
    el("btn-view-deal").addEventListener("click", () => {
      switchScreen("pipeline");
      openDealDetail(receipt.deal_id);
    });
    el("btn-new-note").addEventListener("click", () => {
      resetToNewNote();
    });
  }

  function resetToNewNote() {
    if (state.isDictating && state.speechRecognition) {
      state.speechRecognition.stop();
    }
    state.currentPlan = null;
    state.selectedCustomerId = null;
    el("note-textarea").value = "";
    el("plan-card").classList.add("hidden");
    el("receipt-card").classList.add("hidden");
    el("loading-card").classList.add("hidden");
    el("capture-card").classList.remove("hidden");
    syncBodyDockClasses();
  }

  // ===========================================================================
  // TAB 3: PIPELINE
  // ===========================================================================
  async function loadDealsAndStats() {
    const container = el("deals-container");
    if (!state.deals.length) {
      container.innerHTML = `<div class="list-empty">Loading pipeline…</div>`;
    }
    try {
      const [deals, stats] = await Promise.all([
        apiJson("/api/deals"),
        apiJson("/api/stats"),
      ]);
      state.deals = deals;
      state.stats = stats;
      renderPipelineStats(stats);
      renderDealsList();
    } catch (err) {
      container.innerHTML = `<div class="list-empty">${escapeHtml(err.message)}</div>`;
    }
  }

  function renderDealsList() {
    const container = el("deals-container");
    const filtered =
      state.tierFilter === "all"
        ? state.deals
        : state.deals.filter((d) => d.tier === state.tierFilter);

    if (!filtered.length) {
      if (!state.deals.length) {
        container.innerHTML = `
          <div class="empty-state-card">
            <p class="empty-state-msg">No deals yet — record your first debrief on AI Agent.</p>
            <button id="btn-pipeline-empty-coach" class="btn btn-primary btn-sm" type="button">Open AI Agent</button>
          </div>
        `;
        const cta = el("btn-pipeline-empty-coach");
        if (cta) {
          cta.addEventListener("click", () => {
            switchScreen("coach");
            startCoachSession(null);
          });
        }
        return;
      }
      const labelMap = { A: "hot", B: "warm", C: "cold" };
      const lbl = labelMap[state.tierFilter] || "";
      container.innerHTML = `
        <div class="empty-state-card">
          <p class="empty-state-msg">No ${lbl ? lbl + " " : ""}deals right now.</p>
          <button id="btn-pipeline-reset-filter" class="btn btn-secondary btn-sm" type="button">Show all deals</button>
        </div>
      `;
      const resetBtn = el("btn-pipeline-reset-filter");
      if (resetBtn) {
        resetBtn.addEventListener("click", () => {
          state.tierFilter = "all";
          document.querySelectorAll("#tier-filters .seg-btn").forEach((b) => {
            const active = b.dataset.tier === "all";
            b.classList.toggle("active", active);
            b.setAttribute("aria-pressed", String(active));
          });
          renderDealsList();
        });
      }
      return;
    }

    container.innerHTML = filtered
      .map((d) => {
        const cust = d.customer || {};
        const pct = Math.round(Number(d.probability || 0) * 100);
        const pillCls = chancePillTone(pct);
        const company = cust.company || d.title || "Account";
        const contact = cust.name || d.title || "";
        return `
          <button type="button" class="list-row-btn deal-list-row" data-deal-id="${d.id}">
            <span class="row-body">
              <span class="row-title" style="display:block;">${escapeHtml(company)}</span>
              <span class="row-sub" style="display:block;">${escapeHtml(contact)}</span>
            </span>
            <span class="deal-row-right">
              <span class="deal-row-amount">${escapeHtml(formatInr(d.amount) || "—")}</span>
              <span class="soft-pill ${pillCls}">${pct}%</span>
            </span>
          </button>
        `;
      })
      .join("");

    container.querySelectorAll(".deal-list-row").forEach((row) => {
      row.addEventListener("click", () => {
        openDealDetail(Number(row.dataset.dealId));
      });
    });
  }

  async function openDealDetail(dealId) {
    el("pipeline-list-view").classList.add("hidden");
    const view = el("deal-detail-view");
    view.classList.remove("hidden");
    view.innerHTML = `<div class="loading-state" aria-live="polite"><div class="spinner" aria-hidden="true"></div><div class="loading-title">Loading deal…</div></div>`;
    state.showAllDetailNotes = false;

    try {
      const data = await apiJson(`/api/deals/${dealId}`);
      state.activeDealDetail = data;
      renderDealDetail(data);
      window.scrollTo({ top: 0, behavior: "instant" });
    } catch (err) {
      view.innerHTML = `
        <button id="btn-back-pipeline" class="back-btn" type="button">
          <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="15 18 9 12 15 6"></polyline></svg>
          <span>Pipeline</span>
        </button>
        <div class="surface-card" style="margin-top:8px;">
          <p class="page-sub" style="margin:0;">${escapeHtml(err.message)}</p>
        </div>
      `;
      el("btn-back-pipeline").addEventListener("click", () => switchScreen("pipeline"));
    }
  }

  function renderDealDetail(data) {
    const view = el("deal-detail-view");
    const deal = data.deal || data;
    const cust = data.customer || {};
    const pred = data.prediction || { probability: 0.5, tier: "B", drivers: [], similar: [] };
    const activities = data.activities || [];
    const events = data.events || [];
    const notes = data.notes || [];

    const contactLine = [cust.name, cust.title, cust.city].filter(Boolean).join(" · ");
    const compClean =
      deal.competitor && String(deal.competitor).trim().toLowerCase() !== "none"
        ? String(deal.competitor).trim()
        : "";

    const metaParts = [];
    if (deal.stage) metaParts.push(`<span class="stage-pill">${escapeHtml(deal.stage)}</span>`);
    if (deal.amount !== null && deal.amount !== undefined) {
      metaParts.push(`<span class="meta-amount">${escapeHtml(formatInr(deal.amount))}</span>`);
    }
    if (compClean) metaParts.push(`<span class="meta-competitor">vs ${escapeHtml(compClean)}</span>`);

    // Activity accordion body (tasks + meetings)
    const activityItems = [];
    activities.forEach((a) => {
      activityItems.push(`
        <div class="detail-item-row">
          <div>${escapeHtml(a.title)}</div>
          <div class="detail-item-meta">${escapeHtml(a.due_date ? "Task · Due " + formatShortDate(a.due_date) : "Task · " + (a.status || "open"))}</div>
        </div>
      `);
    });
    events.forEach((ev) => {
      activityItems.push(`
        <div class="detail-item-row">
          <div>${escapeHtml(ev.title)}</div>
          <div class="detail-item-meta">Meeting · ${escapeHtml(formatBookedDateTime(ev.start_at))}</div>
        </div>
      `);
    });
    const activityCount = activities.length + events.length;
    const activityHtml = activityItems.length
      ? activityItems.join("")
      : `<div class="caption">No open tasks or upcoming meetings.</div>`;

    // Notes accordion body (max 3 then Show all)
    const visibleNotes = state.showAllDetailNotes ? notes : notes.slice(0, 3);
    const notesRowsHtml = visibleNotes.length
      ? visibleNotes
          .map(
            (n) => `
            <div class="detail-item-row">
              <div>${escapeHtml(n.body)}</div>
              <div class="detail-item-meta">${escapeHtml([n.rep, formatShortDate(n.created_at)].filter(Boolean).join(" · "))}</div>
            </div>
          `
          )
          .join("")
      : `<div class="caption">No notes logged yet.</div>`;

    const showAllBtnHtml =
      notes.length > 3 && !state.showAllDetailNotes
        ? `<div style="margin-top:8px;"><button id="btn-show-all-notes" class="text-link muted-link" type="button">Show all (${notes.length})</button></div>`
        : "";

    // History accordion body
    const historyRows = [];
    if (deal.stage) {
      historyRows.push(`
        <div class="kv-row">
          <span class="kv-label">Current stage</span>
          <span class="kv-val" style="text-transform:capitalize;">${escapeHtml(deal.stage)}</span>
        </div>
      `);
    }
    if (deal.touches !== undefined && deal.touches !== null) {
      historyRows.push(`
        <div class="kv-row">
          <span class="kv-label">Touches logged</span>
          <span class="kv-val">${escapeHtml(deal.touches)}</span>
        </div>
      `);
    }
    if (deal.created_at) {
      historyRows.push(`
        <div class="kv-row">
          <span class="kv-label">Created</span>
          <span class="kv-val">${escapeHtml(formatShortDate(deal.created_at))}</span>
        </div>
      `);
    }
    if (deal.closed_at) {
      historyRows.push(`
        <div class="kv-row">
          <span class="kv-label">Closed</span>
          <span class="kv-val">${escapeHtml(formatShortDate(deal.closed_at))}</span>
        </div>
      `);
    }
    const historyHtml = historyRows.length
      ? historyRows.join("")
      : `<div class="caption">No history recorded yet.</div>`;

    const sections = [
      { key: "notes", title: "Notes", summary: notes.length ? String(notes.length) : "", body: `${notesRowsHtml}${showAllBtnHtml}`, defaultOpen: notes.length > 0 },
      { key: "activity", title: "Activity", summary: activityCount ? String(activityCount) : "", body: activityHtml, defaultOpen: activityCount > 0 },
      { key: "history", title: "History", summary: "", body: historyHtml, defaultOpen: false },
    ];

    view.innerHTML = `
      <div class="detail-stack">
        <div>
          <button id="btn-back-pipeline" class="back-btn" type="button">
            <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="15 18 9 12 15 6"></polyline></svg>
            <span>Pipeline</span>
          </button>

          <div class="coach-customer-head">
            <h1 class="h1">${escapeHtml(cust.company || deal.title)}</h1>
            ${contactLine ? `<p class="page-sub">${escapeHtml(contactLine)}</p>` : ""}
            ${metaParts.length ? `<div class="meta-row">${metaParts.join("")}</div>` : ""}
          </div>
        </div>

        ${renderWinChanceHtml({
          probability: pred.probability,
          tier: pred.tier,
          movement: 0,
          rescoreId: "btn-rescore-deal",
        })}

        <div class="accordion-list" id="deal-detail-accordions">
          ${sections
            .map(
              (s) => `
              <div class="accordion-item ${s.defaultOpen ? "open" : ""}" data-detail-acc="${s.key}">
                <button type="button" class="accordion-trigger" aria-expanded="${s.defaultOpen ? "true" : "false"}" aria-controls="detail-panel-${s.key}">
                  <span class="accordion-title">${escapeHtml(s.title)}</span>
                  <span class="accordion-right">
                    ${s.summary ? `<span class="accordion-summary">${escapeHtml(s.summary)}</span>` : ""}
                    ${chevronDownSvg()}
                  </span>
                </button>
                <div id="detail-panel-${s.key}" class="accordion-panel ${s.defaultOpen ? "" : "hidden"}">
                  ${s.body}
                </div>
              </div>
            `
            )
            .join("")}
        </div>

        <div class="detail-footer">
          <button id="btn-detail-prep-call" class="btn btn-primary" type="button">Talk to AI Agent</button>
          <button id="btn-detail-open-crm" class="btn btn-secondary" type="button">Open in ${escapeHtml(crmLabel())}</button>
        </div>
      </div>
    `;

    el("btn-back-pipeline").addEventListener("click", () => switchScreen("pipeline"));

    // Accordions (Notes & Activity open by default so full history is immediately visible)
    view.querySelectorAll("#deal-detail-accordions .accordion-item").forEach((item) => {
      const trig = item.querySelector(".accordion-trigger");
      const panel = item.querySelector(".accordion-panel");
      trig.addEventListener("click", () => {
        const isOpen = !item.classList.contains("open");
        item.classList.toggle("open", isOpen);
        trig.setAttribute("aria-expanded", String(isOpen));
        panel.classList.toggle("hidden", !isOpen);
      });
    });

    const showAllBtn = el("btn-show-all-notes");
    if (showAllBtn) {
      showAllBtn.addEventListener("click", () => {
        state.showAllDetailNotes = true;
        renderDealDetail(state.activeDealDetail);
        // Keep Notes accordion open after expanding all
        const notesItem = view.querySelector('[data-detail-acc="notes"]');
        if (notesItem) {
          notesItem.classList.add("open");
          notesItem.querySelector(".accordion-trigger").setAttribute("aria-expanded", "true");
          notesItem.querySelector(".accordion-panel").classList.remove("hidden");
        }
      });
    }

    const rescoreBtn = el("btn-rescore-deal");
    if (rescoreBtn) {
      rescoreBtn.addEventListener("click", async () => {
        rescoreBtn.disabled = true;
        rescoreBtn.textContent = "Scoring…";
        try {
          await apiJson(`/api/deals/${deal.id}/predict`, { method: "POST" });
          const refreshed = await apiJson(`/api/deals/${deal.id}`);
          state.activeDealDetail = refreshed;
          renderDealDetail(refreshed);
          showToast("Score updated");
        } catch (err) {
          showToast(err.message || "Could not re-score deal.", true);
          rescoreBtn.disabled = false;
          rescoreBtn.textContent = "Re-score";
        }
      });
    }

    el("btn-detail-prep-call").addEventListener("click", () => {
      const cid = deal.customer_id || (cust && cust.id);
      switchScreen("coach");
      if (cid) {
        startCoachSession(Number(cid));
      } else {
        showCoachPicker(cust.company || cust.name || deal.title || "");
      }
    });

    const openCrmBtn = el("btn-detail-open-crm");
    if (openCrmBtn) {
      openCrmBtn.addEventListener("click", () => {
        state.crmTab = "notes";
        state.crmSearch = cust.company || cust.name || "";
        const searchInp = el("crm-search-input");
        if (searchInp) searchInp.value = state.crmSearch;
        switchScreen("crm");
      });
    }
  }

  // ===========================================================================
  // HOME COMMAND CENTER & SAMPLE CRM
  // ===========================================================================

  function formatCompactInr(amount) {
    const num = Number(amount || 0);
    if (Number.isNaN(num)) return "₹0";
    if (num >= 100000) {
      return "₹" + (num / 100000).toFixed(num >= 1000000 ? 1 : 2).replace(/\.00$/, "") + "L";
    }
    return "₹" + num.toLocaleString("en-IN");
  }

  function formatMeetingDayHour(iso) {
    if (!iso) return { day: "TBD", hour: "--:--" };
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return { day: String(iso).slice(0, 10), hour: String(iso).slice(11, 16) || "--:--" };
    const now = new Date();
    const isToday =
      d.getFullYear() === now.getFullYear() &&
      d.getMonth() === now.getMonth() &&
      d.getDate() === now.getDate();
    const tom = new Date(now);
    tom.setDate(now.getDate() + 1);
    const isTomorrow =
      d.getFullYear() === tom.getFullYear() &&
      d.getMonth() === tom.getMonth() &&
      d.getDate() === tom.getDate();
    const day = isToday
      ? "Today"
      : isTomorrow
      ? "Tomorrow"
      : d.toLocaleDateString("en-IN", { weekday: "short", day: "numeric", month: "short" });
    const hh = String(d.getHours()).padStart(2, "0");
    const mm = String(d.getMinutes()).padStart(2, "0");
    return { day, hour: `${hh}:${mm}` };
  }

  function formatSourceLabel(src) {
    const map = {
      voice_agent: "AI Agent",
      voice_note: "AI Capture",
      manual_prospect: "Manual Prospect",
      manual_meeting: "Logged Meeting",
      field_visit: "Field Visit",
      trade_show: "Trade Show",
      referral: "Referral",
      inbound: "Inbound",
    };
    return map[src] || (src ? String(src).replace(/_/g, " ") : "CRM");
  }

  function meetingStatusPill(status, label) {
    const tone =
      status === "overdue"
        ? "pill-danger"
        : status === "due_today"
        ? "pill-warn"
        : status === "upcoming"
        ? "pill-accent"
        : "pill-neutral";
    return `<span class="pill ${tone}">${escapeHtml(label || status)}</span>`;
  }

  function renderHomeGreeting() {
    const greetEl = el("home-greeting");
    const dateEl = el("home-date-pill");
    if (greetEl) {
      greetEl.textContent = state.rep ? `Hi, ${state.rep}` : "Hi";
    }
    if (dateEl) {
      dateEl.textContent = new Date().toLocaleDateString("en-IN", {
        weekday: "short",
        day: "numeric",
        month: "short",
      });
    }
  }

  function showHomeOverview() {
    state.homeKpiView = null;
    const overview = el("home-overview");
    const detail = el("home-kpi-detail");
    if (overview) overview.classList.remove("hidden");
    if (detail) detail.classList.add("hidden");
  }

  function openHomeKpiDetail(viewKey) {
    state.homeKpiView = viewKey;
    state.homeKpiMeetingFilter = "all";
    const overview = el("home-overview");
    const detail = el("home-kpi-detail");
    if (overview) overview.classList.add("hidden");
    if (detail) detail.classList.remove("hidden");
    renderHomeKpiDetail();
    window.scrollTo({ top: 0, behavior: "instant" });
  }

  function renderHomeKpiDetail() {
    const box = el("home-kpi-detail");
    const data = state.dashboard;
    if (!box || !state.homeKpiView) return;
    if (!data) {
      box.innerHTML = `<div class="surface-card list-empty">Loading details…</div>`;
      return;
    }

    const kpis = data.kpis || {};
    const meetings = data.meetings || [];
    const activities = data.activities || [];

    if (state.homeKpiView === "meetings") {
      const filter = state.homeKpiMeetingFilter || "all";
      const filtered = meetings.filter((m) => {
        if (filter === "due") return m.status === "overdue" || m.status === "due_today";
        if (filter === "upcoming") return m.status === "upcoming";
        if (filter === "completed") return m.status === "completed";
        return true;
      });

      const cardsHtml = filtered.length
        ? filtered
            .map((m) => {
              const dt = formatMeetingDayHour(m.start_at);
              const whoLine = [
                m.customer_name,
                m.customer_title,
                m.company,
              ]
                .filter(Boolean)
                .join(" · ");
              const dealBits = [
                m.deal_stage ? `${m.deal_stage}` : "",
                m.deal_amount ? formatInr(m.deal_amount) : "",
              ].filter(Boolean);
              const aiLabel = m.status === "overdue" ? "Debrief with AI" : "Talk to AI";
              return `
                <article class="kpi-detail-card">
                  <div class="kpi-detail-card-top">
                    <div class="meeting-top" style="flex:1;min-width:0;">
                      <div class="meeting-time-box">
                        <div class="meeting-day">${escapeHtml(dt.day)}</div>
                        <div class="meeting-hour">${escapeHtml(dt.hour)}</div>
                      </div>
                      <div class="kpi-detail-card-main">
                        <div class="meeting-title-row">
                          <span class="meeting-title">${escapeHtml(m.title)}</span>
                          ${meetingStatusPill(m.status, m.status_label)}
                          ${dealBits.length ? `<span class="pill pill-neutral">${escapeHtml(dealBits.join(" · "))}</span>` : ""}
                        </div>
                        <div class="meeting-meta">${escapeHtml(whoLine || "CRM Account")}${m.attendees ? ` · Attendees: ${escapeHtml(m.attendees)}` : ""}</div>
                      </div>
                    </div>
                    <div class="kpi-detail-actions">
                      <button class="btn btn-primary btn-xs kpi-ai-btn" data-cid="${m.customer_id || ""}" type="button">${escapeHtml(aiLabel)}</button>
                      ${
                        m.deal_id
                          ? `<button class="btn btn-secondary btn-xs kpi-deal-btn" data-did="${m.deal_id}" type="button">Open deal</button>`
                          : ""
                      }
                    </div>
                  </div>
                  ${
                    m.deal_last_note
                      ? `<div class="kpi-detail-note">
                          <div class="kpi-detail-note-label">Latest CRM context</div>
                          <div>${escapeHtml(m.deal_last_note)}</div>
                        </div>`
                      : ""
                  }
                </article>
              `;
            })
            .join("")
        : `<div class="surface-card list-empty">No meetings match this filter.</div>`;

      box.innerHTML = `
        <div class="kpi-detail-header">
          <button id="btn-kpi-back-home" class="back-btn" type="button">
            <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="15 18 9 12 15 6"></polyline></svg>
            <span>Home</span>
          </button>
          <div class="kpi-detail-title-row">
            <div>
              <h1 class="h1">Meetings This Week (${escapeHtml(kpis.meetings_this_week || 0)})</h1>
              <p class="page-sub">Every scheduled &amp; recent customer meeting, deal context, and AI debrief status</p>
            </div>
            <button id="btn-kpi-start-ai" class="btn btn-primary btn-sm" type="button">Talk to AI Agent</button>
          </div>
        </div>

        <div class="kpi-summary-strip">
          <div class="crm-stat-pill">
            <div class="crm-stat-val">${escapeHtml(kpis.meetings_this_week || 0)}</div>
            <div class="crm-stat-lbl">This week</div>
          </div>
          <div class="crm-stat-pill">
            <div class="crm-stat-val">${escapeHtml(kpis.meetings_due || 0)}</div>
            <div class="crm-stat-lbl">Due / Today</div>
          </div>
          <div class="crm-stat-pill">
            <div class="crm-stat-val">${escapeHtml(kpis.meetings_upcoming || 0)}</div>
            <div class="crm-stat-lbl">Upcoming</div>
          </div>
          <div class="crm-stat-pill">
            <div class="crm-stat-val">${escapeHtml(kpis.meetings_completed || 0)}</div>
            <div class="crm-stat-lbl">Completed</div>
          </div>
        </div>

        <div class="kpi-detail-section-head">
          <div id="kpi-meeting-filters" class="filter-pills" role="group" aria-label="Filter weekly meetings">
            <button class="filter-pill ${filter === "all" ? "active" : ""}" data-filter="all" type="button">All (${meetings.length})</button>
            <button class="filter-pill ${filter === "due" ? "active" : ""}" data-filter="due" type="button">Due (${kpis.meetings_due || 0})</button>
            <button class="filter-pill ${filter === "upcoming" ? "active" : ""}" data-filter="upcoming" type="button">Upcoming (${kpis.meetings_upcoming || 0})</button>
            <button class="filter-pill ${filter === "completed" ? "active" : ""}" data-filter="completed" type="button">Completed (${kpis.meetings_completed || 0})</button>
          </div>
        </div>

        <div class="kpi-detail-list">${cardsHtml}</div>
      `;

      box.querySelectorAll("#kpi-meeting-filters .filter-pill").forEach((btn) => {
        btn.addEventListener("click", () => {
          state.homeKpiMeetingFilter = btn.dataset.filter || "all";
          renderHomeKpiDetail();
        });
      });
    } else if (state.homeKpiView === "due") {
      const unloggedMeetings = meetings.filter((m) => m.status === "overdue");
      const openTasks = activities.filter((a) => a.status !== "done");
      const doneTasks = activities.filter((a) => a.status === "done");
      const totalDue = openTasks.length + unloggedMeetings.length;

      const unloggedHtml = unloggedMeetings.length
        ? unloggedMeetings
            .map((m) => {
              const dt = formatMeetingDayHour(m.start_at);
              return `
                <article class="kpi-detail-card">
                  <div class="kpi-detail-card-top">
                    <div class="kpi-detail-card-main">
                      <div class="meeting-title-row">
                        <span class="meeting-title">${escapeHtml(m.title)}</span>
                        <span class="pill pill-danger">Debrief due</span>
                      </div>
                      <div class="meeting-meta">${escapeHtml([m.customer_name, m.company, `${dt.day} ${dt.hour}`].filter(Boolean).join(" · "))}</div>
                    </div>
                    <div class="kpi-detail-actions">
                      <button class="btn btn-primary btn-xs kpi-ai-btn" data-cid="${m.customer_id || ""}" type="button">Debrief with AI</button>
                      ${
                        m.deal_id
                          ? `<button class="btn btn-secondary btn-xs kpi-deal-btn" data-did="${m.deal_id}" type="button">Open deal</button>`
                          : ""
                      }
                    </div>
                  </div>
                  ${
                    m.deal_last_note
                      ? `<div class="kpi-detail-note">
                          <div class="kpi-detail-note-label">Previous CRM note</div>
                          <div>${escapeHtml(m.deal_last_note)}</div>
                        </div>`
                      : ""
                  }
                </article>
              `;
            })
            .join("")
        : `<div class="surface-card list-empty">All recent meetings are debriefed.</div>`;

      const renderTaskCard = (a, isDone) => {
        const urgencyTone = isDone
          ? "pill-neutral"
          : a.urgency === "overdue"
          ? "pill-danger"
          : a.urgency === "today"
          ? "pill-warn"
          : "pill-accent";
        const urgencyLabel = isDone
          ? `Done${a.due_date ? ` · ${a.due_date}` : ""}`
          : a.urgency === "overdue"
          ? `Overdue · ${a.due_date || ""}`
          : a.urgency === "today"
          ? "Due today"
          : a.due_date
          ? `Due ${a.due_date}`
          : "Open";
        const acctMeta = [
          a.customer_name,
          a.company,
          a.deal_stage ? `${a.deal_stage}` : "",
          a.deal_amount ? formatInr(a.deal_amount) : "",
        ]
          .filter(Boolean)
          .join(" · ");
        return `
          <article class="kpi-detail-card ${isDone ? "is-done" : ""}">
            <div class="kpi-detail-card-top">
              <label style="display:flex;align-items:flex-start;gap:12px;flex:1;min-width:0;cursor:pointer;">
                <input type="checkbox" class="task-check kpi-task-toggle" data-aid="${a.id}" ${isDone ? "checked" : ""} />
                <span class="kpi-detail-card-main">
                  <span class="meeting-title-row">
                    <span class="task-title">${escapeHtml(a.title)}</span>
                    <span class="pill ${urgencyTone}">${escapeHtml(urgencyLabel)}</span>
                  </span>
                  <span class="meeting-meta" style="display:block;">${escapeHtml(acctMeta || "CRM Account")}</span>
                </span>
              </label>
              <div class="kpi-detail-actions">
                ${
                  a.customer_id
                    ? `<button class="btn btn-secondary btn-xs kpi-ai-btn" data-cid="${a.customer_id}" type="button">Talk to AI</button>`
                    : ""
                }
                ${
                  a.deal_id
                    ? `<button class="btn btn-ghost btn-xs kpi-deal-btn" data-did="${a.deal_id}" type="button">Deal</button>`
                    : ""
                }
              </div>
            </div>
          </article>
        `;
      };

      const openTasksHtml = openTasks.length
        ? openTasks.map((a) => renderTaskCard(a, false)).join("")
        : `<div class="surface-card list-empty">No open tasks due.</div>`;

      const doneTasksHtml = doneTasks.length
        ? doneTasks.map((a) => renderTaskCard(a, true)).join("")
        : `<div class="surface-card list-empty">No completed activities yet.</div>`;

      box.innerHTML = `
        <div class="kpi-detail-header">
          <button id="btn-kpi-back-home" class="back-btn" type="button">
            <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="15 18 9 12 15 6"></polyline></svg>
            <span>Home</span>
          </button>
          <div class="kpi-detail-title-row">
            <div>
              <h1 class="h1">Due &amp; Action Items (${escapeHtml(totalDue)})</h1>
              <p class="page-sub">Unlogged meetings, open follow-up tasks by customer, and completed activity history</p>
            </div>
            <button id="btn-kpi-start-ai" class="btn btn-primary btn-sm" type="button">Talk to AI Agent</button>
          </div>
        </div>

        <div class="kpi-summary-strip">
          <div class="crm-stat-pill">
            <div class="crm-stat-val">${escapeHtml(totalDue)}</div>
            <div class="crm-stat-lbl">Total due</div>
          </div>
          <div class="crm-stat-pill">
            <div class="crm-stat-val">${escapeHtml(unloggedMeetings.length)}</div>
            <div class="crm-stat-lbl">Unlogged meetings</div>
          </div>
          <div class="crm-stat-pill">
            <div class="crm-stat-val">${escapeHtml(kpis.overdue_tasks || 0)}</div>
            <div class="crm-stat-lbl">Overdue tasks</div>
          </div>
          <div class="crm-stat-pill">
            <div class="crm-stat-val">${escapeHtml(doneTasks.length)}</div>
            <div class="crm-stat-lbl">Completed history</div>
          </div>
        </div>

        ${
          unloggedMeetings.length
            ? `<div class="kpi-detail-section">
                <div class="kpi-detail-section-head">
                  <h2 class="h2">Meetings needing AI debrief (${unloggedMeetings.length})</h2>
                </div>
                <div class="kpi-detail-list">${unloggedHtml}</div>
              </div>`
            : ""
        }

        <div class="kpi-detail-section">
          <div class="kpi-detail-section-head">
            <h2 class="h2">Open follow-up tasks (${openTasks.length})</h2>
          </div>
          <div class="kpi-detail-list">${openTasksHtml}</div>
        </div>

        <div class="kpi-detail-section">
          <div class="kpi-detail-section-head">
            <h2 class="h2">Completed activity history (${doneTasks.length})</h2>
            <span class="caption">Past milestones already logged in ${escapeHtml(crmLabel())}</span>
          </div>
          <div class="kpi-detail-list">${doneTasksHtml}</div>
        </div>
      `;
    }

    // Bind drill-down actions
    const backBtn = el("btn-kpi-back-home");
    if (backBtn) backBtn.addEventListener("click", showHomeOverview);

    const startAiBtn = el("btn-kpi-start-ai");
    if (startAiBtn) {
      startAiBtn.addEventListener("click", () => {
        switchScreen("coach");
        startCoachSession(null);
      });
    }

    box.querySelectorAll(".kpi-ai-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const cid = btn.dataset.cid ? Number(btn.dataset.cid) : null;
        switchScreen("coach");
        startCoachSession(cid);
      });
    });

    box.querySelectorAll(".kpi-deal-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const did = Number(btn.dataset.did);
        if (did) {
          switchScreen("pipeline");
          openDealDetail(did);
        }
      });
    });

    box.querySelectorAll(".kpi-task-toggle").forEach((chk) => {
      chk.addEventListener("change", async () => {
        const aid = Number(chk.dataset.aid);
        const nextStatus = chk.checked ? "done" : "open";
        try {
          await apiJson(`/api/activities/${aid}`, {
            method: "PATCH",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ status: nextStatus }),
          });
          showToast(nextStatus === "done" ? "Task completed in CRM" : "Task reopened");
          await loadDashboard();
          if (state.crmData) loadCrmOverview();
        } catch (err) {
          chk.checked = !chk.checked;
          showToast(err.message || "Could not update task.", true);
        }
      });
    });
  }

  function renderHomeKpis(kpis) {
    const grid = el("home-kpi-grid");
    if (!grid || !kpis) return;

    grid.innerHTML = `
      <button id="kpi-btn-meetings" class="kpi-card" type="button">
        <div class="kpi-top">
          <span class="kpi-label">Meetings</span>
          ${
            kpis.meetings_due > 0
              ? `<span class="kpi-chip tone-warn">${kpis.meetings_due} due</span>`
              : `<span class="kpi-chip tone-accent">This week</span>`
          }
        </div>
        <div class="kpi-value">${escapeHtml(kpis.meetings_this_week)}</div>
        <div class="kpi-sub-row">
          <span class="kpi-sub">${kpis.meetings_upcoming} upcoming · ${kpis.meetings_completed} done</span>
          <span class="kpi-arrow" aria-hidden="true">→</span>
        </div>
      </button>

      <button id="kpi-btn-due" class="kpi-card" type="button">
        <div class="kpi-top">
          <span class="kpi-label">Due</span>
          ${
            kpis.overdue_tasks > 0
              ? `<span class="kpi-chip tone-danger">${kpis.overdue_tasks} overdue</span>`
              : `<span class="kpi-chip tone-accent">Clear</span>`
          }
        </div>
        <div class="kpi-value">${escapeHtml(kpis.open_tasks + kpis.meetings_overdue)}</div>
        <div class="kpi-sub-row">
          <span class="kpi-sub">${kpis.open_tasks} tasks · ${kpis.meetings_overdue} unlogged</span>
          <span class="kpi-arrow" aria-hidden="true">→</span>
        </div>
      </button>

      <button id="kpi-btn-pipeline" class="kpi-card" type="button">
        <div class="kpi-top">
          <span class="kpi-label">Pipeline</span>
          <span class="kpi-chip tone-accent">${kpis.hot_deals} hot</span>
        </div>
        <div class="kpi-value">${escapeHtml(formatCompactInr(kpis.open_pipeline_inr))}</div>
        <div class="kpi-sub-row">
          <span class="kpi-sub">${kpis.active_deals} deals</span>
          <span class="kpi-arrow" aria-hidden="true">→</span>
        </div>
      </button>

      <button id="kpi-btn-crm" class="kpi-card" type="button">
        <div class="kpi-top">
          <span class="kpi-label">CRM synced</span>
          <span class="kpi-chip tone-accent">${Math.round(Number(kpis.minutes_saved || 0))}m saved</span>
        </div>
        <div class="kpi-value">${escapeHtml(kpis.voice_captures)}</div>
        <div class="kpi-sub-row">
          <span class="kpi-sub">${escapeHtml(crmLabel())} captures</span>
          <span class="kpi-arrow" aria-hidden="true">→</span>
        </div>
      </button>
    `;

    const mtgBtn = el("kpi-btn-meetings");
    if (mtgBtn) mtgBtn.addEventListener("click", () => openHomeKpiDetail("meetings"));
    const dueBtn = el("kpi-btn-due");
    if (dueBtn) dueBtn.addEventListener("click", () => openHomeKpiDetail("due"));
    const pipeBtn = el("kpi-btn-pipeline");
    if (pipeBtn) pipeBtn.addEventListener("click", () => switchScreen("pipeline"));
    const crmBtn = el("kpi-btn-crm");
    if (crmBtn) {
      crmBtn.addEventListener("click", () => {
        state.crmTab = "captures";
        switchScreen("crm");
      });
    }
  }

  async function handleNotificationAction(action, isSecondary) {
    if (!action) return;
    if (isSecondary && action.deal_id) {
      switchScreen("pipeline");
      openDealDetail(Number(action.deal_id));
      return;
    }
    if (action.type === "coach" || action.type === "log") {
      switchScreen("coach");
      if (action.customer_id) {
        startCoachSession(Number(action.customer_id));
      } else {
        startCoachSession(null);
      }
    } else if (action.type === "deal" && action.deal_id) {
      switchScreen("pipeline");
      openDealDetail(Number(action.deal_id));
    } else if (action.type === "complete_task" && action.activity_id) {
      try {
        await apiJson(`/api/activities/${action.activity_id}`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ status: "done" }),
        });
        showToast("Done");
        loadDashboard();
        if (state.crmData) loadCrmOverview();
      } catch (err) {
        showToast(err.message || "Could not update task.", true);
      }
    }
  }

  function compactAlertCopy(n) {
    const rawTitle = n.title || "";
    const shortTitle = rawTitle
      .replace(/^Log call notes for\s+/i, "")
      .replace(/^Debrief meeting with\s+/i, "")
      .replace(/^Prep before meeting\s+/i, "")
      .replace(/^Prepare for\s+/i, "")
      .replace(/^Follow up on\s+/i, "");
    const cta =
      n.kind === "log_meeting"
        ? "Debrief"
        : n.kind === "prep_meeting"
        ? "Prep"
        : n.kind === "task_overdue" || n.kind === "task_due"
        ? "Done"
        : "Open";
    const shortBadge =
      n.kind === "log_meeting"
        ? "AI debrief"
        : n.kind === "task_overdue"
        ? "Overdue"
        : n.kind === "task_due"
        ? "Today"
        : n.badge || "";
    return { shortTitle, shortBadge, cta };
  }

  function renderHomeNotifications(notifications) {
    const box = el("home-notifications-list");
    const badge = el("home-notif-count");
    if (!box) return;
    const list = (notifications || []).slice(0, 6);
    if (badge) {
      badge.textContent = String(list.length);
      badge.className = `pill ${list.some((n) => n.priority === "high") ? "pill-danger" : "pill-accent"}`;
    }
    if (!list.length) {
      box.innerHTML = `
        <div class="empty-state-inline">
          <p class="empty-state-msg">All clear — no overdue follow-ups. Start a quick check-in on AI Agent.</p>
          <button id="btn-home-alerts-empty-ai" class="btn btn-secondary btn-xs" type="button">Talk to AI</button>
        </div>
      `;
      const btn = el("btn-home-alerts-empty-ai");
      if (btn) {
        btn.addEventListener("click", () => {
          switchScreen("coach");
          startCoachSession(null);
        });
      }
      return;
    }

    box.innerHTML = list
      .map((n, idx) => {
        const { shortTitle, shortBadge, cta } = compactAlertCopy(n);
        const dotTone = n.priority === "high" ? "tone-high" : n.priority === "medium" ? "tone-medium" : "";
        return `
          <div class="compact-row">
            <div class="compact-row-left">
              <span class="alert-dot ${dotTone}" aria-hidden="true"></span>
              <div class="compact-main">
                <div class="compact-title">${escapeHtml(shortTitle)}</div>
                <div class="compact-sub">${escapeHtml(shortBadge)}</div>
              </div>
            </div>
            <div class="compact-row-right">
              <button class="btn ${n.priority === "high" ? "btn-primary" : "btn-secondary"} btn-xs notif-cta-btn" data-notif-idx="${idx}" type="button">${escapeHtml(cta)}</button>
            </div>
          </div>
        `;
      })
      .join("");

    box.querySelectorAll(".notif-cta-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const item = list[Number(btn.dataset.notifIdx)];
        if (item) handleNotificationAction(item.action, false);
      });
    });
  }

  function renderHomeMeetings(meetings) {
    const box = el("home-meetings-list");
    if (!box) return;
    const all = meetings || [];
    const filter = state.homeMeetingFilter || "all";
    const filtered = all.filter((m) => {
      if (filter === "due") return m.status === "overdue" || m.status === "due_today";
      if (filter === "upcoming") return m.status === "upcoming";
      return true;
    });

    if (!filtered.length) {
      if (all.length && filter !== "all") {
        box.innerHTML = `
          <div class="empty-state-inline">
            <p class="empty-state-msg">No ${escapeHtml(filter)} meetings right now.</p>
            <button id="btn-home-mtg-show-all" class="btn btn-secondary btn-xs" type="button">Show all</button>
          </div>
        `;
        const btn = el("btn-home-mtg-show-all");
        if (btn) {
          btn.addEventListener("click", () => {
            state.homeMeetingFilter = "all";
            document.querySelectorAll("#home-meeting-filters .filter-pill").forEach((p) => {
              p.classList.toggle("active", p.dataset.filter === "all");
            });
            renderHomeMeetings(all);
          });
        }
        return;
      }
      box.innerHTML = `
        <div class="empty-state-inline">
          <p class="empty-state-msg">No meetings yet — debrief a call or book a follow-up on AI Agent.</p>
          <button id="btn-home-mtg-empty-ai" class="btn btn-secondary btn-xs" type="button">Open AI Agent</button>
        </div>
      `;
      const btn = el("btn-home-mtg-empty-ai");
      if (btn) {
        btn.addEventListener("click", () => {
          switchScreen("coach");
          startCoachSession(null);
        });
      }
      return;
    }

    box.innerHTML = filtered
      .map((m) => {
        const dt = formatMeetingDayHour(m.start_at);
        const shortDay = dt.day === "Tomorrow" ? "Tom" : dt.day;
        const shortStatus =
          m.status === "overdue"
            ? "Due"
            : m.status === "due_today"
            ? "Today"
            : m.status === "upcoming"
            ? "Next"
            : "Done";
        return `
          <div class="compact-row">
            <div class="compact-row-left">
              <span class="compact-time">${escapeHtml(shortDay)} ${escapeHtml(dt.hour)}</span>
              <div class="compact-main">
                <div class="compact-title">${escapeHtml(m.company || m.title)}</div>
                <div class="compact-sub">${escapeHtml(m.customer_name || m.title)}</div>
              </div>
            </div>
            <div class="compact-row-right">
              ${meetingStatusPill(m.status, shortStatus)}
              <button class="btn btn-ghost btn-xs mtg-ai-btn" data-cid="${m.customer_id || ""}" type="button">AI</button>
            </div>
          </div>
        `;
      })
      .join("");

    box.querySelectorAll(".mtg-ai-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const cid = btn.dataset.cid ? Number(btn.dataset.cid) : null;
        switchScreen("coach");
        startCoachSession(cid);
      });
    });
  }

  async function loadDashboard() {
    try {
      const data = await apiJson(`/api/dashboard?rep=${encodeURIComponent(state.rep)}`);
      state.dashboard = data;
      renderHomeGreeting();
      renderHomeKpis(data.kpis);
      renderHomeNotifications(data.notifications);
      renderHomeMeetings(data.meetings);
      if (state.homeKpiView) {
        renderHomeKpiDetail();
      }
    } catch (err) {
      if (!state.dashboard) {
        showToast(err.message || "Could not load dashboard.", true);
      }
    }
  }

  // --- Log Meeting Modal ---
  function setMeetingModalMode(mode) {
    state.meetingModalMode = mode;
    const isExisting = mode === "existing";
    el("btn-mtg-mode-existing").classList.toggle("active", isExisting);
    el("btn-mtg-mode-existing").setAttribute("aria-pressed", String(isExisting));
    el("btn-mtg-mode-new").classList.toggle("active", !isExisting);
    el("btn-mtg-mode-new").setAttribute("aria-pressed", String(!isExisting));
    el("mtg-existing-fields").classList.toggle("hidden", !isExisting);
    el("mtg-new-fields").classList.toggle("hidden", isExisting);
  }

  async function openMeetingModal() {
    setMeetingModalMode("existing");
    el("meeting-title-input").value = "";
    el("meeting-attendees-input").value = "";
    el("meeting-notes-input").value = "";
    el("meeting-new-name").value = "";
    el("meeting-new-company").value = "";
    el("meeting-start-input").value = defaultScheduleDateTime();

    const select = el("meeting-customer-select");
    const renderOptions = (customers) => {
      if (!customers || !customers.length) {
        select.innerHTML = `<option value="">No CRM accounts yet — switch to New prospect</option>`;
        return;
      }
      select.innerHTML = customers
        .map(
          (c) =>
            `<option value="${c.id}">${escapeHtml(c.name)}${c.company ? ` · ${escapeHtml(c.company)}` : ""}</option>`
        )
        .join("");
    };

    if (state.crmData && state.crmData.customers && state.crmData.customers.length) {
      renderOptions(state.crmData.customers);
    } else {
      select.innerHTML = `<option value="">Loading CRM accounts…</option>`;
    }
    el("meeting-modal-backdrop").classList.remove("hidden");

    try {
      const overview = await apiJson("/api/crm/overview");
      state.crmData = overview;
      renderOptions(overview.customers || []);
    } catch (_err) {
      if (!state.crmData || !state.crmData.customers || !state.crmData.customers.length) {
        try {
          const list = await apiJson("/api/customers?q=");
          renderOptions(list || []);
        } catch (_err2) {
          select.innerHTML = `<option value="">Could not load accounts — use New prospect</option>`;
        }
      }
    }
    el("meeting-title-input").focus();
  }

  function closeMeetingModal() {
    const node = el("meeting-modal-backdrop");
    if (node) node.classList.add("hidden");
  }

  async function submitMeetingForm(ev) {
    ev.preventDefault();
    const title = el("meeting-title-input").value.trim();
    const start = el("meeting-start-input").value.trim();
    const attendees = el("meeting-attendees-input").value.trim() || null;
    const notes = el("meeting-notes-input").value.trim() || null;

    const payload = { title, start, attendees, notes, rep: state.rep };
    if (state.meetingModalMode === "existing") {
      const cidVal = el("meeting-customer-select").value;
      if (!cidVal) {
        showToast("Please select a CRM account.", true);
        return;
      }
      payload.customer_id = Number(cidVal);
    } else {
      payload.customer_name = el("meeting-new-name").value.trim();
      payload.company = el("meeting-new-company").value.trim();
      if (!payload.customer_name && !payload.company) {
        showToast("Enter a prospect name or company.", true);
        return;
      }
    }

    const btn = el("btn-save-meeting");
    btn.disabled = true;
    btn.textContent = "Saving to CRM…";
    try {
      await apiJson("/api/meetings", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      closeMeetingModal();
      showToast(`Meeting saved to ${crmLabel()}`);
      loadDashboard();
      runCoachCustomerSearch(el("coach-customer-search").value || "");
      if (state.activeScreen === "crm" || state.crmData) {
        loadCrmOverview();
      }
    } catch (err) {
      showToast(err.message || "Could not save meeting.", true);
    } finally {
      btn.disabled = false;
      btn.textContent = "Save meeting to CRM";
    }
  }

  // --- Add Prospect Modal ---
  function openProspectModal() {
    el("prospect-form").reset();
    el("prospect-stage").value = "qualified";
    el("prospect-amount").value = "25000";
    el("prospect-modal-backdrop").classList.remove("hidden");
    el("prospect-name").focus();
  }

  function closeProspectModal() {
    const node = el("prospect-modal-backdrop");
    if (node) node.classList.add("hidden");
  }

  async function submitProspectForm(ev) {
    ev.preventDefault();
    const payload = {
      name: el("prospect-name").value.trim(),
      company: el("prospect-company").value.trim(),
      title: el("prospect-title").value.trim() || null,
      industry: el("prospect-industry").value || "trading",
      phone: el("prospect-phone").value.trim() || null,
      email: el("prospect-email").value.trim() || null,
      city: el("prospect-city").value.trim() || null,
      stage: el("prospect-stage").value || "qualified",
      amount: Number(el("prospect-amount").value || 0),
      notes: el("prospect-notes").value.trim() || null,
      rep: state.rep,
    };
    if (!payload.name || !payload.company) {
      showToast("Contact name and company are required.", true);
      return;
    }

    const btn = el("btn-save-prospect");
    btn.disabled = true;
    btn.textContent = "Adding to CRM…";
    try {
      const res = await apiJson("/api/prospects", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      closeProspectModal();
      const pct = res.prediction ? Math.round(res.prediction.probability * 100) : null;
      showToast(
        `Added ${payload.company} to ${crmLabel()}` + (pct !== null ? ` (${pct}% win chance)` : "")
      );
      loadDashboard();
      runCoachCustomerSearch(el("coach-customer-search").value || "");
      if (state.activeScreen === "crm" || state.crmData) {
        loadCrmOverview();
      }
    } catch (err) {
      showToast(err.message || "Could not add prospect.", true);
    } finally {
      btn.disabled = false;
      btn.textContent = "Add prospect to CRM";
    }
  }

  // --- Sample CRM View ---
  function matchesCrmQuery(obj, q) {
    if (!q) return true;
    const hay = JSON.stringify(obj || {}).toLowerCase();
    return hay.includes(q);
  }

  function renderCrmSummary(summary) {
    const strip = el("crm-summary-strip");
    if (!strip || !summary) return;
    const items = [
      { label: "AI Captures", val: summary.voice_captures, tab: "captures" },
      { label: "Contacts", val: summary.customers, tab: "contacts" },
      { label: "Deals", val: summary.deals, tab: "deals" },
      { label: "Meetings", val: summary.events, tab: "activity" },
      { label: "Open Tasks", val: summary.open_tasks, tab: "activity" },
      { label: "CRM Notes", val: summary.notes, tab: "notes" },
    ];
    strip.innerHTML = items
      .map(
        (it) => `
        <button class="crm-stat-pill" data-jump-tab="${it.tab}" type="button" style="text-align:left;cursor:pointer;">
          <div class="crm-stat-val">${escapeHtml(it.val)}</div>
          <div class="crm-stat-lbl">${escapeHtml(it.label)}</div>
        </button>
      `
      )
      .join("");

    strip.querySelectorAll("[data-jump-tab]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.crmTab = btn.dataset.jumpTab || "captures";
        renderCrmView();
      });
    });
  }

  function renderCrmView() {
    const box = el("crm-content");
    const data = state.crmData;

    // Sync subtab active buttons even while data loads
    document.querySelectorAll("#crm-subtabs .filter-pill").forEach((btn) => {
      const active = btn.dataset.crmTab === state.crmTab;
      btn.classList.toggle("active", active);
      btn.setAttribute("aria-selected", String(active));
    });

    if (!box) return;
    if (!data) {
      box.innerHTML = `<div class="surface-card list-empty">Loading ${escapeHtml(crmLabel())} records…</div>`;
      return;
    }

    renderCrmSummary(data.summary);

    const q = (state.crmSearch || "").trim().toLowerCase();
    const crmName = crmLabel();

    const renderCrmEmptyCard = (message, showClearSearch) => {
      if (showClearSearch && q) {
        return `
          <div class="surface-card empty-state-card">
            <p class="empty-state-msg">${escapeHtml(message)}</p>
            <button class="btn btn-secondary btn-sm crm-clear-search" type="button">Clear search</button>
          </div>
        `;
      }
      return `
        <div class="surface-card empty-state-card">
          <p class="empty-state-msg">${escapeHtml(message)}</p>
          <button class="btn btn-primary btn-sm crm-empty-ai-btn" type="button">Open AI Agent</button>
        </div>
      `;
    };

    if (state.crmTab === "captures") {
      const captures = (data.voice_captures || []).filter((c) => matchesCrmQuery(c, q));
      if (!captures.length) {
        box.innerHTML = q
          ? renderCrmEmptyCard(`No AI captures match "${state.crmSearch.trim()}".`, true)
          : renderCrmEmptyCard(
              `No AI captures yet — start a debrief on AI Agent and sync to ${crmName}.`,
              false
            );
      } else {
        box.innerHTML = captures
          .map((c) => {
            const statusTone =
              c.status === "confirmed" || c.status === "synced"
                ? "pill-accent"
                : c.status === "cancelled"
                ? "pill-danger"
                : "pill-warn";
            const statusText =
              c.status === "confirmed"
                ? `Synced to ${crmName}`
                : c.status === "synced"
                ? "AI synced"
                : c.status;
            return `
              <article class="capture-card">
                <div class="capture-card-head">
                  <div class="capture-card-id">
                    <span class="pill pill-neutral">${escapeHtml(c.channel)}</span>
                    <span class="pill ${statusTone}">${escapeHtml(statusText)}</span>
                    <span class="caption">${escapeHtml(c.rep || currentRepName())} · ${escapeHtml(formatBookedDateTime(c.timestamp))}</span>
                  </div>
                  <div class="meeting-actions">
                    ${
                      c.deal_id
                        ? `<button class="btn btn-secondary btn-xs crm-open-deal" data-did="${c.deal_id}" type="button">Open deal</button>`
                        : ""
                    }
                    ${
                      c.customer_id
                        ? `<button class="btn btn-ghost btn-xs crm-open-coach" data-cid="${c.customer_id}" type="button">Talk to AI</button>`
                        : ""
                    }
                  </div>
                </div>

                <div class="capture-transcript-box">
                  <div class="capture-transcript-label">Conversation Captured</div>
                  <div class="capture-transcript-text">“${escapeHtml(c.transcript)}”</div>
                </div>

                <div>
                  <div class="capture-transcript-label" style="margin-bottom:8px;">Structured CRM Fields Extracted &amp; Written</div>
                  <div class="capture-fields-grid">
                    ${(c.captured_fields || [])
                      .map(
                        (f) => `
                      <div class="capture-field-cell">
                        <div class="capture-field-k">${escapeHtml(f.field)}</div>
                        <div class="capture-field-v">${escapeHtml(f.value)}</div>
                      </div>
                    `
                      )
                      .join("")}
                  </div>
                </div>

                ${
                  c.summary_note
                    ? `<div class="capture-card-foot"><span class="caption"><strong>CRM Note saved:</strong> ${escapeHtml(c.summary_note)}</span></div>`
                    : ""
                }
              </article>
            `;
          })
          .join("");
      }
    } else if (state.crmTab === "contacts") {
      const contacts = (data.customers || []).filter((c) => matchesCrmQuery(c, q));
      if (!contacts.length) {
        box.innerHTML = q
          ? renderCrmEmptyCard(`No matching contacts in ${crmName}.`, true)
          : renderCrmEmptyCard(
              `No contacts in ${crmName} yet — mention a prospect on AI Agent to add one.`,
              false
            );
      } else {
        box.innerHTML = `
          <div class="crm-table-wrap">
            <table class="crm-table">
              <thead>
                <tr>
                  <th>Contact &amp; Company</th>
                  <th>Source</th>
                  <th>Contact Info</th>
                  <th>Active Deal</th>
                  <th>Activity</th>
                  <th>Actions</th>
                </tr>
              </thead>
              <tbody>
                ${contacts
                  .map((c) => {
                    const srcTone =
                      c.source === "voice_agent" || c.source === "voice_note"
                        ? "pill-accent"
                        : c.source === "manual_prospect" || c.source === "manual_meeting"
                        ? "pill-warn"
                        : "pill-neutral";
                    return `
                      <tr>
                        <td>
                          <div class="td-strong">${escapeHtml(c.name)}</div>
                          <div class="td-sub">${escapeHtml(c.company || "")}${c.city ? ` · ${escapeHtml(c.city)}` : ""}${c.industry ? ` · ${escapeHtml(formatIndustry(c.industry))}` : ""}</div>
                        </td>
                        <td><span class="pill ${srcTone}">${escapeHtml(formatSourceLabel(c.source))}</span></td>
                        <td>
                          <div>${escapeHtml(c.phone || "—")}</div>
                          <div class="td-sub">${escapeHtml(c.email || "")}</div>
                        </td>
                        <td>
                          ${
                            c.deal_stage
                              ? `<div class="td-strong">${escapeHtml(c.deal_stage)}</div><div class="td-sub">${escapeHtml(formatInr(c.deal_amount))}</div>`
                              : `<span class="caption">No deal</span>`
                          }
                        </td>
                        <td>
                          <div class="caption">${c.meetings_count || 0} meetings · ${c.notes_count || 0} notes</div>
                        </td>
                        <td>
                          <div class="meeting-actions" style="justify-content:flex-start;">
                            <button class="btn btn-secondary btn-xs crm-open-coach" data-cid="${c.id}" type="button">Talk to AI</button>
                            ${
                              c.deal_id
                                ? `<button class="btn btn-ghost btn-xs crm-open-deal" data-did="${c.deal_id}" type="button">Deal</button>`
                                : ""
                            }
                          </div>
                        </td>
                      </tr>
                    `;
                  })
                  .join("")}
              </tbody>
            </table>
          </div>
        `;
      }
    } else if (state.crmTab === "deals") {
      const deals = (data.deals || []).filter((d) => matchesCrmQuery(d, q));
      if (!deals.length) {
        box.innerHTML = q
          ? renderCrmEmptyCard(`No matching deals in ${crmName}.`, true)
          : renderCrmEmptyCard(
              `No deals in ${crmName} yet — record your first debrief on AI Agent.`,
              false
            );
      } else {
        box.innerHTML = `
          <div class="crm-table-wrap">
            <table class="crm-table">
              <thead>
                <tr>
                  <th>Deal &amp; Account</th>
                  <th>Stage</th>
                  <th>Value</th>
                  <th>Win Chance</th>
                  <th>Next Step / Last Note</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                ${deals
                  .map((d) => {
                    const pct = Math.round(Number(d.probability || 0) * 100);
                    const tone = chancePillTone(pct);
                    return `
                      <tr>
                        <td>
                          <div class="td-strong">${escapeHtml(d.company || d.title)}</div>
                          <div class="td-sub">${escapeHtml(d.customer_name || "")} · ${escapeHtml(d.title)}${d.competitor ? ` · vs ${escapeHtml(d.competitor)}` : ""}</div>
                        </td>
                        <td><span class="pill pill-neutral">${escapeHtml(d.stage)}</span></td>
                        <td class="td-num">${escapeHtml(formatInr(d.amount))}</td>
                        <td><span class="pill pill-${tone}">${pct}%</span></td>
                        <td>
                          <div>${escapeHtml(d.next_step || "—")}</div>
                          <div class="td-sub">${escapeHtml((d.last_note || "").slice(0, 72))}</div>
                        </td>
                        <td>
                          <button class="btn btn-secondary btn-xs crm-open-deal" data-did="${d.id}" type="button">Inspect</button>
                        </td>
                      </tr>
                    `;
                  })
                  .join("")}
              </tbody>
            </table>
          </div>
        `;
      }
    } else if (state.crmTab === "activity") {
      const events = (data.events || []).filter((e) => matchesCrmQuery(e, q));
      const activities = (data.activities || []).filter((a) => matchesCrmQuery(a, q));

      const eventsHtml = events.length
        ? events
            .map((m) => {
              const dt = formatMeetingDayHour(m.start_at);
              return `
                <div class="meeting-card">
                  <div class="meeting-top">
                    <div class="meeting-time-box">
                      <div class="meeting-day">${escapeHtml(dt.day)}</div>
                      <div class="meeting-hour">${escapeHtml(dt.hour)}</div>
                    </div>
                    <div class="meeting-info">
                      <div class="meeting-title-row">
                        <span class="meeting-title">${escapeHtml(m.title)}</span>
                        ${meetingStatusPill(m.status, m.status_label)}
                      </div>
                      <div class="meeting-meta">${escapeHtml([m.customer_name, m.company].filter(Boolean).join(" · "))}${m.attendees ? ` · ${escapeHtml(m.attendees)}` : ""}</div>
                    </div>
                  </div>
                </div>
              `;
            })
            .join("")
        : `<div class="empty-state-inline"><p class="empty-state-msg">No meetings logged yet — book or debrief one on AI Agent.</p><button class="btn btn-secondary btn-xs crm-empty-ai-btn" type="button">Open AI Agent</button></div>`;

      const tasksHtml = activities.length
        ? activities
            .map((a) => {
              const isDone = a.status === "done";
              return `
                <label class="task-row ${isDone ? "is-done" : ""}">
                  <input type="checkbox" class="task-check crm-task-toggle" data-aid="${a.id}" ${isDone ? "checked" : ""} />
                  <span class="row-body">
                    <span class="task-title" style="display:block;">${escapeHtml(a.title)}</span>
                    <span class="caption">${escapeHtml([a.company || a.customer_name, a.deal_stage ? a.deal_stage : "", a.due_date ? `${isDone ? "Done" : "Due"} ${a.due_date}` : ""].filter(Boolean).join(" · "))}</span>
                  </span>
                </label>
              `;
            })
            .join("")
        : `<div class="empty-state-inline"><p class="empty-state-msg">No tasks in ${escapeHtml(crmName)} yet — next steps appear here after each debrief.</p></div>`;

      box.innerHTML = `
        <div class="crm-activity-grid">
          <div class="surface-card home-panel">
            <div class="panel-head">
              <div>
                <h2 class="h2">Meetings (${events.length})</h2>
                <p class="caption">Calendar events captured via AI Agent and ${escapeHtml(crmName)}</p>
              </div>
            </div>
            <div class="meeting-list">${eventsHtml}</div>
          </div>

          <div class="surface-card home-panel">
            <div class="panel-head">
              <div>
                <h2 class="h2">Activities &amp; Follow-ups (${activities.length})</h2>
                <p class="caption">Open tasks &amp; completed historical milestones</p>
              </div>
            </div>
            <div class="notif-list">${tasksHtml}</div>
          </div>
        </div>
      `;
    } else if (state.crmTab === "notes") {
      const notes = (data.notes || []).filter((n) => matchesCrmQuery(n, q));
      if (!notes.length) {
        box.innerHTML = q
          ? renderCrmEmptyCard(`No notes match "${state.crmSearch.trim()}".`, true)
          : renderCrmEmptyCard(
              `No notes in ${crmName} yet — record a debrief on AI Agent to save call notes.`,
              false
            );
      } else {
        box.innerHTML = `
          <div class="crm-notes-grid">
            ${notes
              .map((n) => {
                const accountLine = [n.customer_name, n.company].filter(Boolean).join(" · ");
                return `
                  <article class="crm-note-card">
                    <div class="crm-note-head">
                      <div class="capture-card-id">
                        <span class="td-strong">${escapeHtml(accountLine || "CRM Account")}</span>
                        ${n.deal_stage ? `<span class="pill pill-neutral">${escapeHtml(n.deal_stage)}</span>` : ""}
                        <span class="caption">${escapeHtml(n.rep || currentRepName())} · ${escapeHtml(formatShortDate(n.created_at))}</span>
                      </div>
                      <div class="meeting-actions">
                        ${
                          n.deal_id
                            ? `<button class="btn btn-secondary btn-xs crm-open-deal" data-did="${n.deal_id}" type="button">Open deal</button>`
                            : ""
                        }
                        ${
                          n.customer_id
                            ? `<button class="btn btn-ghost btn-xs crm-open-coach" data-cid="${n.customer_id}" type="button">Talk to AI</button>`
                            : ""
                        }
                      </div>
                    </div>
                    <div class="crm-note-body">${escapeHtml(n.body)}</div>
                  </article>
                `;
              })
              .join("")}
          </div>
        `;
      }
    }

    // Attach CRM empty-state & row actions
    box.querySelectorAll(".crm-empty-ai-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        switchScreen("coach");
        startCoachSession(null);
      });
    });
    box.querySelectorAll(".crm-clear-search").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.crmSearch = "";
        const inp = el("crm-search-input");
        if (inp) inp.value = "";
        renderCrmView();
      });
    });
    box.querySelectorAll(".crm-open-deal").forEach((btn) => {
      btn.addEventListener("click", () => {
        switchScreen("pipeline");
        openDealDetail(Number(btn.dataset.did));
      });
    });
    box.querySelectorAll(".crm-open-coach").forEach((btn) => {
      btn.addEventListener("click", () => {
        switchScreen("coach");
        startCoachSession(Number(btn.dataset.cid));
      });
    });
    box.querySelectorAll(".crm-task-toggle").forEach((chk) => {
      chk.addEventListener("change", async () => {
        const aid = Number(chk.dataset.aid);
        const nextStatus = chk.checked ? "done" : "open";
        try {
          await apiJson(`/api/activities/${aid}`, {
            method: "PATCH",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ status: nextStatus }),
          });
          showToast(nextStatus === "done" ? "Task completed in CRM" : "Task reopened");
          loadCrmOverview();
          loadDashboard();
        } catch (err) {
          chk.checked = !chk.checked;
          showToast(err.message || "Could not update task.", true);
        }
      });
    });
  }

  async function loadCrmOverview() {
    try {
      const data = await apiJson("/api/crm/overview");
      state.crmData = data;
      renderCrmView();
    } catch (err) {
      if (!state.crmData) {
        showToast(err.message || "Could not load Sample CRM.", true);
      }
    }
  }

  // ===========================================================================
  // SETTINGS & PRODUCT SHEET (Profile, Google Calendar, Team)
  // ===========================================================================
  function isProfileReadOnly() {
    return state.role === "rep";
  }

  function handleCalendarCallbackParams() {
    try {
      const params = new URLSearchParams(window.location.search);
      const cal = params.get("calendar");
      if (!cal) return;
      if (cal === "connected") {
        showToast("Google Calendar connected");
      } else if (cal === "error") {
        const reason = params.get("reason");
        showToast(
          reason
            ? `Google Calendar connection failed: ${reason}`
            : "Google Calendar connection failed",
          true
        );
      }
      window.history.replaceState(
        {},
        document.title,
        window.location.pathname + window.location.hash
      );
    } catch (_err) {
      // ignore URL parsing errors
    }
  }

  function openSettingsSheet(options) {
    toggleRepPopover(false);
    const sheet = el("settings-sheet");
    if (!sheet) return;
    const focusSection =
      options && typeof options.focusSection === "string" ? options.focusSection : null;
    state.settings.open = true;
    sheet.classList.remove("hidden");
    document.body.classList.add("settings-open");
    const sub = el("settings-workspace-sub");
    if (sub) {
      const parts = [];
      if (state.workspace && state.workspace.name) parts.push(state.workspace.name);
      if (state.role) parts.push(state.role);
      sub.textContent = parts.join(" · ") || "Workspace configuration";
    }
    const scrollBox = sheet.querySelector(".settings-scroll");
    if (scrollBox && !focusSection) scrollBox.scrollTop = 0;

    const scrollToTarget = (behavior) => {
      if (!focusSection || !state.settings.open) return;
      const target = el(focusSection);
      if (target && typeof target.scrollIntoView === "function") {
        target.scrollIntoView({ behavior, block: "start" });
      }
    };

    const loadPromise = loadSettingsData();
    if (focusSection) {
      window.requestAnimationFrame(() => {
        scrollToTarget("smooth");
        if (focusSection === "settings-section-csv" && canManageCsvImport()) {
          const fileInp = el("csv-import-file");
          if (fileInp) {
            try {
              fileInp.focus({ preventScroll: true });
            } catch (_err) {
              // ignore focus errors on older browsers
            }
          }
        }
      });
      loadPromise.finally(() => {
        window.requestAnimationFrame(() => scrollToTarget("smooth"));
      });
    }
  }

  function closeSettingsSheet() {
    const sheet = el("settings-sheet");
    if (sheet) sheet.classList.add("hidden");
    state.settings.open = false;
    document.body.classList.remove("settings-open");
  }

  async function loadSettingsData() {
    setupInviteSection();
    setupCsvImportSection();
    await Promise.all([
      loadSettingsProfileAndTemplates(),
      loadGoogleCalendarStatus(),
      loadSettingsMembers(),
    ]);
  }

  async function loadSettingsProfileAndTemplates() {
    const grid = el("settings-templates-grid");
    try {
      const [tplRes, profRes] = await Promise.all([
        apiJson("/api/profile/templates"),
        apiJson("/api/profile"),
      ]);
      state.settings.templates = (tplRes && tplRes.templates) || [];
      state.settings.fullProfile = (profRes && profRes.profile) || {};
      state.settings.templateSlug = (profRes && profRes.template_slug) || null;
      renderSettingsTemplates();
      populateProfileForm(state.settings.fullProfile, state.settings.templateSlug);
    } catch (err) {
      if (grid) {
        grid.innerHTML = `<div class="caption">${escapeHtml(err.message || "Could not load product profile.")}</div>`;
      }
      showToast(err.message || "Could not load product profile.", true);
    }
  }

  function renderSettingsTemplates() {
    const grid = el("settings-templates-grid");
    if (!grid) return;
    const templates = state.settings.templates || [];
    const readOnly = isProfileReadOnly();
    if (!templates.length) {
      grid.innerHTML = `<div class="caption">No starter templates available.</div>`;
      return;
    }

    grid.innerHTML = templates
      .map((tpl) => {
        const isActive = state.settings.templateSlug && state.settings.templateSlug === tpl.slug;
        return `
          <div class="template-card ${isActive ? "active" : ""}">
            <div class="template-card-head">
              <span class="template-card-name">${escapeHtml(tpl.name)}</span>
              ${isActive ? `<span class="pill pill-accent">Active</span>` : ""}
            </div>
            <p class="template-card-desc">${escapeHtml(tpl.description || "")}</p>
            <div class="template-card-foot">
              <button
                class="btn btn-secondary btn-xs btn-apply-template"
                data-slug="${escapeHtml(tpl.slug)}"
                type="button"
                ${readOnly ? "disabled" : ""}
              >
                Use this template
              </button>
            </div>
          </div>
        `;
      })
      .join("");

    grid.querySelectorAll(".btn-apply-template").forEach((btn) => {
      btn.addEventListener("click", () => applySettingsTemplate(btn.dataset.slug, btn));
    });
  }

  async function applySettingsTemplate(slug, btn) {
    if (!slug) return;
    const origText = btn ? btn.textContent : "Use this template";
    if (btn) {
      btn.disabled = true;
      btn.textContent = "Applying…";
    }
    try {
      const res = await apiJson("/api/profile/apply-template", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ slug }),
      });
      state.settings.fullProfile = (res && res.profile) || {};
      state.settings.templateSlug = (res && res.template_slug) || slug;
      state.profile = {
        product_name: state.settings.fullProfile.product_name || "GroundVoice",
        crm_label: state.settings.fullProfile.crm_label || "CRM",
      };
      applyBrandLabels();
      renderSettingsTemplates();
      populateProfileForm(state.settings.fullProfile, state.settings.templateSlug);
      showToast("Template applied");
    } catch (err) {
      showToast(err.message || "Could not apply template.", true);
      if (btn) {
        btn.disabled = isProfileReadOnly();
        btn.textContent = origText;
      }
    }
  }

  function populateProfileForm(prof, templateSlug) {
    const p = prof || {};
    const readOnly = isProfileReadOnly();

    const badge = el("settings-template-badge");
    if (badge) {
      if (templateSlug) {
        const match = (state.settings.templates || []).find((t) => t.slug === templateSlug);
        badge.textContent = (match && match.name) || templateSlug;
        badge.classList.remove("hidden");
      } else {
        badge.classList.add("hidden");
      }
    }

    const hint = el("settings-rep-hint");
    if (hint) hint.classList.toggle("hidden", !readOnly);

    const setVal = (id, val) => {
      const node = el(id);
      if (!node) return;
      node.value = val || "";
      node.disabled = readOnly;
    };

    setVal("prof-product-name", p.product_name);
    setVal("prof-crm-label", p.crm_label);
    setVal("prof-category", p.category);
    setVal("prof-one-liner", p.one_liner);
    setVal("prof-pricing-model", p.pricing_model);
    setVal("prof-greeting", p.greeting);
    setVal(
      "prof-value-props",
      Array.isArray(p.value_props) ? p.value_props.join("\n") : ""
    );
    setVal(
      "prof-competitors",
      Array.isArray(p.competitors) ? p.competitors.join(", ") : ""
    );

    const saveBtn = el("btn-save-profile");
    if (saveBtn) saveBtn.disabled = readOnly;
  }

  async function submitProfileForm(ev) {
    ev.preventDefault();
    if (isProfileReadOnly()) {
      showToast("Ask an owner or manager to edit the product profile.", true);
      return;
    }

    const prodName = (el("prof-product-name").value || "").trim();
    if (!prodName) {
      showToast("Product name is required.", true);
      el("prof-product-name").focus();
      return;
    }

    const valueProps = (el("prof-value-props").value || "")
      .split(/\r?\n/)
      .map((line) => line.trim())
      .filter(Boolean);
    const competitors = (el("prof-competitors").value || "")
      .split(",")
      .map((item) => item.trim())
      .filter(Boolean);

    const payload = Object.assign({}, state.settings.fullProfile || {}, {
      product_name: prodName,
      crm_label: (el("prof-crm-label").value || "").trim() || "CRM",
      category: (el("prof-category").value || "").trim(),
      one_liner: (el("prof-one-liner").value || "").trim(),
      pricing_model: (el("prof-pricing-model").value || "").trim(),
      greeting: (el("prof-greeting").value || "").trim(),
      value_props: valueProps,
      competitors: competitors,
    });

    const saveBtn = el("btn-save-profile");
    if (saveBtn) {
      saveBtn.disabled = true;
      saveBtn.textContent = "Saving…";
    }

    try {
      const res = await apiJson("/api/profile", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      state.settings.fullProfile = (res && res.profile) || payload;
      state.settings.templateSlug = (res && res.template_slug) || state.settings.templateSlug;
      state.profile = {
        product_name: state.settings.fullProfile.product_name || "GroundVoice",
        crm_label: state.settings.fullProfile.crm_label || "CRM",
      };
      applyBrandLabels();
      populateProfileForm(state.settings.fullProfile, state.settings.templateSlug);
      renderSettingsTemplates();
      showToast("Profile saved");
    } catch (err) {
      showToast(err.message || "Could not save profile.", true);
    } finally {
      if (saveBtn) {
        saveBtn.disabled = isProfileReadOnly();
        saveBtn.textContent = "Save changes";
      }
    }
  }

  // --- Google Calendar section ---
  async function loadGoogleCalendarStatus() {
    const section = el("settings-section-google");
    if (!section) return;
    try {
      const status = await apiJson("/api/integrations/google/status");
      state.settings.googleStatus = status;
      section.classList.remove("hidden");
      renderGoogleCalendarSection(status);
    } catch (_err) {
      state.settings.googleStatus = null;
      section.classList.add("hidden");
    }
  }

  function renderGoogleCalendarSection(status) {
    const body = el("settings-google-body");
    if (!body || !status) return;

    if (status.configured === false) {
      body.innerHTML = `<p class="caption" style="margin:0;">Google Calendar isn't configured on this server.</p>`;
      return;
    }

    if (status.connected) {
      const email = status.email || "Google account";
      const sub = status.connected_at
        ? `Connected ${formatShortDate(status.connected_at)}`
        : "Syncing upcoming meetings";
      body.innerHTML = `
        <div class="google-status-row">
          <div class="google-status-info">
            <span class="google-status-title">Connected as ${escapeHtml(email)}</span>
            <span class="caption">${escapeHtml(sub)}</span>
          </div>
          <button id="btn-google-disconnect" class="btn btn-secondary btn-sm" type="button">Disconnect</button>
        </div>
      `;
      const discBtn = el("btn-google-disconnect");
      if (discBtn) {
        discBtn.addEventListener("click", disconnectGoogleCalendar);
      }
      return;
    }

    body.innerHTML = `
      <div class="google-status-row">
        <div class="google-status-info">
          <span class="google-status-title">Not connected</span>
          <span class="caption">Connect your calendar to pull upcoming sales calls.</span>
        </div>
        <button id="btn-google-connect" class="btn btn-primary btn-sm" type="button">Connect Google Calendar</button>
      </div>
    `;
    const connBtn = el("btn-google-connect");
    if (connBtn) {
      connBtn.addEventListener("click", connectGoogleCalendar);
    }
  }

  async function connectGoogleCalendar() {
    const btn = el("btn-google-connect");
    if (btn) {
      btn.disabled = true;
      btn.textContent = "Connecting…";
    }
    try {
      const res = await apiJson("/api/integrations/google/connect");
      if (res && res.auth_url) {
        window.location.href = res.auth_url;
        return;
      }
      showToast("Google Calendar authorization URL unavailable.", true);
    } catch (err) {
      showToast(err.message || "Could not connect Google Calendar.", true);
    } finally {
      if (btn) {
        btn.disabled = false;
        btn.textContent = "Connect Google Calendar";
      }
    }
  }

  async function disconnectGoogleCalendar() {
    const btn = el("btn-google-disconnect");
    if (btn) {
      btn.disabled = true;
      btn.textContent = "Disconnecting…";
    }
    try {
      await apiJson("/api/integrations/google/disconnect", { method: "POST" });
      showToast("Google Calendar disconnected");
      await loadGoogleCalendarStatus();
    } catch (err) {
      showToast(err.message || "Could not disconnect Google Calendar.", true);
      if (btn) {
        btn.disabled = false;
        btn.textContent = "Disconnect";
      }
    }
  }

  // --- Team section ---
  function setupInviteSection() {
    const wrap = el("settings-invite-wrap");
    const roleSelect = el("invite-role-select");
    const errBox = el("settings-invite-error");
    const resBox = el("settings-invite-result");
    if (!wrap) return;

    const canInvite = state.role === "owner" || state.role === "manager";
    wrap.classList.toggle("hidden", !canInvite);
    if (errBox) {
      errBox.classList.add("hidden");
      errBox.textContent = "";
    }
    if (resBox) resBox.classList.add("hidden");
    if (!canInvite || !roleSelect) return;

    const roles =
      state.role === "owner"
        ? [
            { value: "rep", label: "Rep" },
            { value: "manager", label: "Manager" },
            { value: "owner", label: "Owner" },
          ]
        : [{ value: "rep", label: "Rep" }];

    roleSelect.innerHTML = roles
      .map((r) => `<option value="${r.value}">${escapeHtml(r.label)}</option>`)
      .join("");
  }

  async function loadSettingsMembers() {
    const listEl = el("settings-members-list");
    const countEl = el("settings-members-count");
    if (!listEl) return;
    try {
      const res = await apiJson("/api/workspace/members");
      const members = (res && res.members) || [];
      state.settings.members = members;
      if (countEl) countEl.textContent = String(members.length);
      if (!members.length) {
        listEl.innerHTML = `<div class="list-empty">No workspace members found.</div>`;
        return;
      }
      listEl.innerHTML = members
        .map((m) => {
          const roleTone =
            m.role === "owner"
              ? "pill-accent"
              : m.role === "manager"
              ? "pill-warn"
              : "pill-neutral";
          const inactiveBadge =
            m.status && m.status !== "active"
              ? `<span class="pill pill-danger">${escapeHtml(m.status)}</span>`
              : "";
          return `
            <div class="member-row">
              <div class="member-info">
                <div class="member-name">${escapeHtml(m.name || m.email)}</div>
                <div class="member-email">${escapeHtml(m.email || "")}</div>
              </div>
              <div class="member-badges">
                ${inactiveBadge}
                <span class="pill ${roleTone}" style="text-transform:capitalize;">${escapeHtml(m.role || "rep")}</span>
              </div>
            </div>
          `;
        })
        .join("");
    } catch (err) {
      listEl.innerHTML = `<div class="list-empty">${escapeHtml(err.message || "Could not load team members.")}</div>`;
    }
  }

  async function submitInviteForm(ev) {
    ev.preventDefault();
    const emailInp = el("invite-email-input");
    const roleSel = el("invite-role-select");
    const errBox = el("settings-invite-error");
    const resBox = el("settings-invite-result");
    const linkOut = el("invite-link-output");
    const btn = el("btn-send-invite");

    const email = (emailInp && emailInp.value.trim()) || "";
    const role = (roleSel && roleSel.value) || "rep";
    if (!email) {
      showToast("Enter an email address to invite.", true);
      if (emailInp) emailInp.focus();
      return;
    }

    if (errBox) {
      errBox.classList.add("hidden");
      errBox.textContent = "";
    }
    if (resBox) resBox.classList.add("hidden");
    if (btn) {
      btn.disabled = true;
      btn.textContent = "Creating…";
    }

    try {
      const res = await apiJson("/api/workspace/invites", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email, role }),
      });
      const relLink = (res && res.invite && res.invite.link) || "";
      const absUrl = relLink.startsWith("http")
        ? relLink
        : `${window.location.origin}${relLink}`;
      if (linkOut) linkOut.value = absUrl;
      if (resBox) resBox.classList.remove("hidden");
      if (emailInp) emailInp.value = "";
      showToast("Invite link created");
    } catch (err) {
      const msg = err.message || "Could not create invite.";
      if (errBox) {
        errBox.textContent = msg;
        errBox.classList.remove("hidden");
      }
      showToast(msg, true);
    } finally {
      if (btn) {
        btn.disabled = false;
        btn.textContent = "Create invite";
      }
    }
  }

  async function copyInviteLink() {
    const out = el("invite-link-output");
    if (!out || !out.value) return;
    const text = out.value;
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(text);
      } else {
        out.select();
        document.execCommand("copy");
      }
      showToast("Invite link copied");
    } catch (_err) {
      out.select();
      showToast("Select and copy the invite link above.");
    }
  }

  // --- Import & export (CSV) section ---
  const CSV_TEMPLATE_CONTENT =
    [
      "name,company,phone,email,city,industry,title,notes,amount,stage",
      'Rakesh Sharma,Acme Traders,+91 98765 43210,rakesh@acmetraders.in,Mumbai,Manufacturing,Director,"Interested in annual plan, wants proposal by Thursday",150000,qualified',
    ].join("\r\n") + "\r\n";

  const CSV_EXPORT_ENTITIES = ["customers", "deals", "notes", "activities"];

  function canManageCsvImport() {
    return state.role === "owner" || state.role === "manager";
  }

  function initCsvTemplateLink() {
    const link = el("btn-csv-template");
    if (!link) return;
    link.href =
      "data:text/csv;charset=utf-8," + encodeURIComponent("\ufeff" + CSV_TEMPLATE_CONTENT);
    link.setAttribute("download", "groundvoice-leads-template.csv");
  }

  function resetCsvImportUi(clearFileInput) {
    state.settings.csvBusy = false;
    if (clearFileInput) {
      state.settings.csvFile = null;
      state.settings.csvPreview = null;
      const fileInp = el("csv-import-file");
      if (fileInp) {
        fileInp.value = "";
        fileInp.disabled = false;
      }
    }
    const errBox = el("csv-import-error");
    if (errBox) {
      errBox.classList.add("hidden");
      errBox.textContent = "";
    }
    const preview = el("csv-import-preview");
    if (preview) preview.classList.add("hidden");
    const sampleBox = el("csv-preview-sample");
    if (sampleBox) {
      sampleBox.classList.add("hidden");
      sampleBox.innerHTML = "";
    }
    const errorsBox = el("csv-preview-errors");
    if (errorsBox) {
      errorsBox.classList.add("hidden");
      errorsBox.innerHTML = "";
    }
    const result = el("csv-import-result");
    if (result) result.classList.add("hidden");
  }

  function setupCsvImportSection() {
    const controls = el("csv-import-controls");
    const repHint = el("csv-import-rep-hint");
    const allowed = canManageCsvImport();
    if (controls) controls.classList.toggle("hidden", !allowed);
    if (repHint) repHint.classList.toggle("hidden", allowed);
    if (!state.settings.csvBusy) {
      resetCsvImportUi(true);
    }
  }

  function showCsvImportError(message) {
    const msg = message || "Could not process CSV file.";
    const errBox = el("csv-import-error");
    if (errBox) {
      errBox.textContent = msg;
      errBox.classList.remove("hidden");
    }
    showToast(msg, true);
  }

  function renderCsvPreview(res) {
    const preview = el("csv-import-preview");
    const summaryEl = el("csv-preview-summary");
    const sampleBox = el("csv-preview-sample");
    const errorsBox = el("csv-preview-errors");
    const commitBtn = el("btn-csv-import-commit");
    const clearBtn = el("btn-csv-import-clear");
    if (!preview || !summaryEl) return;

    const total = Number(res.total || 0);
    const valid = Number(res.valid || 0);
    const duplicates = Number(res.duplicates || 0);
    const invalid = Number(res.invalid || 0);

    summaryEl.textContent =
      `${total} ${total === 1 ? "row" : "rows"} · ` +
      `${valid} valid · ` +
      `${duplicates} ${duplicates === 1 ? "duplicate" : "duplicates"} (skipped) · ` +
      `${invalid} invalid`;

    const sample = Array.isArray(res.sample) ? res.sample.slice(0, 5) : [];
    if (sampleBox) {
      if (sample.length) {
        const headerHtml = `
          <div class="csv-sample-row csv-sample-head">
            <span class="csv-sample-cell">Company</span>
            <span class="csv-sample-cell">Name</span>
            <span class="csv-sample-cell">Phone</span>
          </div>
        `;
        const rowsHtml = sample
          .map((r) => {
            const company = r.company ? escapeHtml(r.company) : '<span class="csv-sample-muted">—</span>';
            const name = r.name ? escapeHtml(r.name) : '<span class="csv-sample-muted">—</span>';
            const phone = r.phone ? escapeHtml(r.phone) : '<span class="csv-sample-muted">—</span>';
            return `
              <div class="csv-sample-row">
                <span class="csv-sample-cell">${company}</span>
                <span class="csv-sample-cell">${name}</span>
                <span class="csv-sample-cell">${phone}</span>
              </div>
            `;
          })
          .join("");
        sampleBox.innerHTML = headerHtml + rowsHtml;
        sampleBox.classList.remove("hidden");
      } else {
        sampleBox.innerHTML = "";
        sampleBox.classList.add("hidden");
      }
    }

    const errors = Array.isArray(res.errors) ? res.errors : [];
    if (errorsBox) {
      if (errors.length) {
        const shown = errors.slice(0, 5);
        const lines = shown.map(
          (item) => `<div>Row ${escapeHtml(String(item.row))}: ${escapeHtml(item.error || "Invalid row")}</div>`
        );
        const remaining = Math.max(invalid, errors.length) - shown.length;
        if (remaining > 0) {
          lines.push(`<div>…and ${remaining} more ${remaining === 1 ? "error" : "errors"}</div>`);
        }
        errorsBox.innerHTML = lines.join("");
        errorsBox.classList.remove("hidden");
      } else {
        errorsBox.innerHTML = "";
        errorsBox.classList.add("hidden");
      }
    }

    if (commitBtn) {
      commitBtn.textContent = `Import ${valid} ${valid === 1 ? "lead" : "leads"}`;
      commitBtn.disabled = valid <= 0;
      commitBtn.classList.remove("hidden");
    }
    if (clearBtn) {
      clearBtn.disabled = false;
    }
    preview.classList.remove("hidden");
  }

  async function handleCsvFileSelect(ev) {
    const input = ev && ev.target ? ev.target : el("csv-import-file");
    const file = input && input.files && input.files[0] ? input.files[0] : null;
    resetCsvImportUi(false);

    if (!file) {
      state.settings.csvFile = null;
      state.settings.csvPreview = null;
      return;
    }

    if (!canManageCsvImport()) {
      showCsvImportError("Ask an owner or manager to import leads.");
      return;
    }

    state.settings.csvFile = file;
    state.settings.csvPreview = null;
    state.settings.csvBusy = true;

    const preview = el("csv-import-preview");
    const summaryEl = el("csv-preview-summary");
    const commitBtn = el("btn-csv-import-commit");
    const clearBtn = el("btn-csv-import-clear");

    if (input) input.disabled = true;
    if (summaryEl) summaryEl.textContent = `Checking ${file.name}…`;
    if (commitBtn) {
      commitBtn.disabled = true;
      commitBtn.classList.add("hidden");
    }
    if (clearBtn) clearBtn.disabled = true;
    if (preview) preview.classList.remove("hidden");

    try {
      const formData = new FormData();
      formData.append("file", file);
      const res = await apiJson("/api/import/csv?dry_run=true", {
        method: "POST",
        body: formData,
      });
      state.settings.csvPreview = res;
      renderCsvPreview(res);
    } catch (err) {
      state.settings.csvPreview = null;
      if (preview) preview.classList.add("hidden");
      const msg =
        err && err.status === 403
          ? "Ask an owner or manager to import leads."
          : (err && err.message) || "Could not preview CSV file.";
      showCsvImportError(msg);
    } finally {
      state.settings.csvBusy = false;
      if (input) input.disabled = false;
      if (clearBtn) clearBtn.disabled = false;
    }
  }

  async function commitCsvImport() {
    if (state.settings.csvBusy) return;
    if (!canManageCsvImport()) {
      showCsvImportError("Ask an owner or manager to import leads.");
      return;
    }
    const file = state.settings.csvFile;
    if (!file) {
      showCsvImportError("Choose a CSV file first.");
      return;
    }

    const fileInp = el("csv-import-file");
    const errBox = el("csv-import-error");
    const preview = el("csv-import-preview");
    const resultCard = el("csv-import-result");
    const resultSummary = el("csv-result-summary");
    const commitBtn = el("btn-csv-import-commit");
    const clearBtn = el("btn-csv-import-clear");

    if (errBox) {
      errBox.classList.add("hidden");
      errBox.textContent = "";
    }
    if (resultCard) resultCard.classList.add("hidden");

    state.settings.csvBusy = true;
    if (fileInp) fileInp.disabled = true;
    if (clearBtn) clearBtn.disabled = true;
    if (commitBtn) {
      commitBtn.disabled = true;
      commitBtn.textContent = "Importing…";
    }

    try {
      const formData = new FormData();
      formData.append("file", file);
      const res = await apiJson("/api/import/csv", {
        method: "POST",
        body: formData,
      });

      const imported = Number(res.imported || 0);
      const dealsCreated = Number(res.deals_created || 0);
      const skipped = Number(res.skipped || 0);
      const summaryText =
        `Imported ${imported} ${imported === 1 ? "lead" : "leads"} ` +
        `(${dealsCreated} ${dealsCreated === 1 ? "deal" : "deals"} created, ${skipped} skipped)`;

      if (preview) preview.classList.add("hidden");
      if (resultSummary) resultSummary.textContent = summaryText;
      if (resultCard) resultCard.classList.remove("hidden");

      state.settings.csvFile = null;
      state.settings.csvPreview = null;
      if (fileInp) fileInp.value = "";

      markOnboardingDone();
      showToast(summaryText);
      loadDashboard();
      loadCrmOverview();
      runCoachCustomerSearch("");
      loadDealsAndStats();
    } catch (err) {
      const msg =
        err && err.status === 403
          ? "Ask an owner or manager to import leads."
          : (err && err.message) || "Could not import CSV leads.";
      showCsvImportError(msg);
      if (commitBtn && state.settings.csvPreview) {
        const valid = Number(state.settings.csvPreview.valid || 0);
        commitBtn.textContent = `Import ${valid} ${valid === 1 ? "lead" : "leads"}`;
        commitBtn.disabled = valid <= 0;
      }
    } finally {
      state.settings.csvBusy = false;
      if (fileInp) fileInp.disabled = false;
      if (clearBtn) clearBtn.disabled = false;
    }
  }

  function triggerCsvExport(entity) {
    const clean = String(entity || "").trim().toLowerCase();
    if (!CSV_EXPORT_ENTITIES.includes(clean)) return;
    const url = `/api/export/csv?entity=${encodeURIComponent(clean)}`;
    const link = document.createElement("a");
    link.href = url;
    link.setAttribute("download", "");
    link.style.display = "none";
    document.body.appendChild(link);
    link.click();
    link.remove();
  }

  // ===========================================================================
  // FIRST-RUN ONBOARDING WIZARD
  // ===========================================================================
  function markOnboardingDone() {
    try {
      localStorage.setItem("gv_onboarding_done", "1");
    } catch (_err) {
      // ignore storage quota errors
    }
  }

  async function maybeOpenOnboarding() {
    try {
      if (localStorage.getItem("gv_onboarding_done") === "1") return;
    } catch (_err) {
      // continue if localStorage unavailable
    }
    try {
      const customers = await apiJson("/api/customers?q=");
      if (Array.isArray(customers) && customers.length === 0) {
        openOnboardingWizard();
      }
    } catch (_err) {
      // do not block app boot on onboarding check failure
    }
  }

  async function openOnboardingWizard() {
    const modal = el("onboarding-modal");
    if (!modal) return;
    state.onboarding.open = true;
    state.onboarding.step = 1;
    state.onboarding.selectedProfile = null;
    state.onboarding.selectedSlug = null;
    setOnboardingStep(1);
    modal.classList.remove("hidden");

    const readOnly = isProfileReadOnly();
    const repNote = el("onboarding-rep-note");
    if (repNote) repNote.classList.toggle("hidden", !readOnly);
    ["ob-product-name", "ob-category", "ob-one-liner"].forEach((id) => {
      const node = el(id);
      if (node) node.disabled = readOnly;
    });

    try {
      const [profRes, tplRes] = await Promise.all([
        apiJson("/api/profile"),
        apiJson("/api/profile/templates"),
      ]);
      const prof = (profRes && profRes.profile) || {};
      state.onboarding.fullProfile = prof;
      state.onboarding.selectedSlug = (profRes && profRes.template_slug) || null;
      state.onboarding.templates = (tplRes && tplRes.templates) || [];

      if (el("ob-product-name")) el("ob-product-name").value = prof.product_name || "";
      if (el("ob-category")) el("ob-category").value = prof.category || "";
      if (el("ob-one-liner")) el("ob-one-liner").value = prof.one_liner || "";
      renderOnboardingTemplateChips();
    } catch (_err) {
      // still let the user complete or skip
    }
  }

  function renderOnboardingTemplateChips() {
    const box = el("onboarding-template-chips");
    if (!box) return;
    const templates = state.onboarding.templates || [];
    const readOnly = isProfileReadOnly();
    if (!templates.length) {
      box.innerHTML = "";
      return;
    }

    box.innerHTML = templates
      .map((tpl) => {
        const active = state.onboarding.selectedSlug === tpl.slug;
        return `<button class="filter-pill ob-tpl-chip ${active ? "active" : ""}" data-slug="${escapeHtml(tpl.slug)}" type="button" ${readOnly ? "disabled" : ""}>${escapeHtml(tpl.name)}</button>`;
      })
      .join("");

    box.querySelectorAll(".ob-tpl-chip").forEach((btn) => {
      btn.addEventListener("click", () => {
        const slug = btn.dataset.slug;
        const tpl = templates.find((t) => t.slug === slug);
        if (!tpl || !tpl.profile) return;
        state.onboarding.selectedSlug = slug;
        state.onboarding.selectedProfile = tpl.profile;
        if (el("ob-product-name")) el("ob-product-name").value = tpl.profile.product_name || "";
        if (el("ob-category")) el("ob-category").value = tpl.profile.category || "";
        if (el("ob-one-liner")) el("ob-one-liner").value = tpl.profile.one_liner || "";
        renderOnboardingTemplateChips();
      });
    });
  }

  function setOnboardingStep(step) {
    state.onboarding.step = step;
    [1, 2, 3].forEach((n) => {
      const stepEl = el(`onboarding-step-${n}`);
      if (stepEl) stepEl.classList.toggle("hidden", n !== step);
    });
    document.querySelectorAll("#onboarding-dots .onboarding-dot").forEach((dot) => {
      const n = Number(dot.dataset.step);
      dot.classList.toggle("active", n === step);
      dot.classList.toggle("done", n < step);
    });
  }

  function closeOnboardingWizard(markDone) {
    const modal = el("onboarding-modal");
    if (modal) modal.classList.add("hidden");
    state.onboarding.open = false;
    if (markDone !== false) {
      markOnboardingDone();
    }
  }

  async function submitOnboardingStep1(ev) {
    ev.preventDefault();
    if (isProfileReadOnly()) {
      setOnboardingStep(2);
      return;
    }

    const prodName = (el("ob-product-name").value || "").trim();
    if (!prodName) {
      showToast("Enter your product name to continue.", true);
      el("ob-product-name").focus();
      return;
    }

    const base = state.onboarding.selectedProfile || state.onboarding.fullProfile || {};
    const catVal = (el("ob-category").value || "").trim() || base.category || "B2B sales";
    const payload = Object.assign({}, base, {
      product_name: prodName,
      category: catVal,
      one_liner: (el("ob-one-liner").value || "").trim(),
    });

    const btn = el("btn-ob-step1-next");
    if (btn) {
      btn.disabled = true;
      btn.textContent = "Saving…";
    }
    try {
      const res = await apiJson("/api/profile", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const saved = (res && res.profile) || payload;
      state.onboarding.fullProfile = saved;
      state.profile = {
        product_name: saved.product_name || "GroundVoice",
        crm_label: saved.crm_label || "CRM",
      };
      applyBrandLabels();
      setOnboardingStep(2);
      const nameInp = el("ob-prospect-name");
      if (nameInp) nameInp.focus();
    } catch (err) {
      showToast(err.message || "Could not save product profile.", true);
    } finally {
      if (btn) {
        btn.disabled = false;
        btn.textContent = "Continue";
      }
    }
  }

  async function submitOnboardingStep2(ev) {
    ev.preventDefault();
    const name = (el("ob-prospect-name").value || "").trim();
    const company = (el("ob-prospect-company").value || "").trim();
    const phone = (el("ob-prospect-phone").value || "").trim() || null;

    if (!name || !company) {
      showToast("Enter both contact name and company, or click Skip.", true);
      if (!name) el("ob-prospect-name").focus();
      else el("ob-prospect-company").focus();
      return;
    }

    const btn = el("btn-ob-step2-next");
    if (btn) {
      btn.disabled = true;
      btn.textContent = "Adding…";
    }
    try {
      await apiJson("/api/prospects", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          name,
          company,
          phone,
          rep: currentRepName(),
        }),
      });
      showToast(`Added ${company} to ${crmLabel()}`);
      loadDashboard();
      loadCrmOverview();
      runCoachCustomerSearch("");
      loadDealsAndStats();
      setOnboardingStep(3);
    } catch (err) {
      showToast(err.message || "Could not add prospect.", true);
    } finally {
      if (btn) {
        btn.disabled = false;
        btn.textContent = "Continue";
      }
    }
  }

  // ===========================================================================
  // INIT
  // ===========================================================================
  async function init() {
    const me = await loadMe();
    if (!me) return;

    handleCalendarCallbackParams();

    // Brand link -> Home command center
    el("brand-link").addEventListener("click", (ev) => {
      ev.preventDefault();
      switchScreen("home");
    });

    // Rep popover
    el("btn-rep-chip").addEventListener("click", (ev) => {
      ev.stopPropagation();
      toggleRepPopover();
    });

    const openSettingsBtn = el("btn-open-settings");
    if (openSettingsBtn) {
      openSettingsBtn.addEventListener("click", () => openSettingsSheet());
    }

    const closeSettingsBtn = el("btn-settings-close");
    if (closeSettingsBtn) {
      closeSettingsBtn.addEventListener("click", closeSettingsSheet);
    }

    const profileForm = el("settings-profile-form");
    if (profileForm) {
      profileForm.addEventListener("submit", submitProfileForm);
    }

    const inviteForm = el("settings-invite-form");
    if (inviteForm) {
      inviteForm.addEventListener("submit", submitInviteForm);
    }

    const copyInviteBtn = el("btn-copy-invite");
    if (copyInviteBtn) {
      copyInviteBtn.addEventListener("click", copyInviteLink);
    }

    // CSV import & export events
    initCsvTemplateLink();
    const csvFileInput = el("csv-import-file");
    if (csvFileInput) {
      csvFileInput.addEventListener("change", handleCsvFileSelect);
    }
    const csvCommitBtn = el("btn-csv-import-commit");
    if (csvCommitBtn) {
      csvCommitBtn.addEventListener("click", commitCsvImport);
    }
    const csvClearBtn = el("btn-csv-import-clear");
    if (csvClearBtn) {
      csvClearBtn.addEventListener("click", () => resetCsvImportUi(true));
    }
    const csvViewPipelineBtn = el("btn-csv-view-pipeline");
    if (csvViewPipelineBtn) {
      csvViewPipelineBtn.addEventListener("click", () => switchScreen("pipeline"));
    }
    document.querySelectorAll(".btn-csv-export").forEach((btn) => {
      btn.addEventListener("click", () => triggerCsvExport(btn.dataset.entity));
    });

    // Onboarding wizard events
    const obSkipTour = el("btn-onboarding-skip-tour");
    if (obSkipTour) obSkipTour.addEventListener("click", () => closeOnboardingWizard(true));
    const obClose = el("btn-onboarding-close");
    if (obClose) obClose.addEventListener("click", () => closeOnboardingWizard(true));
    const obStep1Form = el("onboarding-step1-form");
    if (obStep1Form) obStep1Form.addEventListener("submit", submitOnboardingStep1);
    const obStep2Form = el("onboarding-step2-form");
    if (obStep2Form) obStep2Form.addEventListener("submit", submitOnboardingStep2);
    const obStep2ImportCsv = el("btn-ob-step2-import-csv");
    if (obStep2ImportCsv) {
      obStep2ImportCsv.addEventListener("click", () => {
        closeOnboardingWizard(true);
        openSettingsSheet({ focusSection: "settings-section-csv" });
      });
    }
    const obStep2Skip = el("btn-ob-step2-skip");
    if (obStep2Skip) obStep2Skip.addEventListener("click", () => setOnboardingStep(3));
    const obOpenCoach = el("btn-ob-open-coach");
    if (obOpenCoach) {
      obOpenCoach.addEventListener("click", () => {
        closeOnboardingWizard(true);
        const navCoach = el("nav-coach");
        if (navCoach) navCoach.click();
        else switchScreen("coach");
      });
    }

    const signOutBtn = el("btn-sign-out");
    if (signOutBtn) {
      signOutBtn.addEventListener("click", () => signOut());
    }

    document.addEventListener("click", (ev) => {
      const pop = el("rep-popover");
      const btn = el("btn-rep-chip");
      if (pop && !pop.classList.contains("hidden")) {
        if (!pop.contains(ev.target) && !btn.contains(ev.target)) {
          toggleRepPopover(false);
        }
      }
    });

    document.addEventListener("keydown", (ev) => {
      if (ev.key === "Escape") {
        toggleRepPopover(false);
        const schedBackdrop = el("schedule-sheet-backdrop");
        const mtgBackdrop = el("meeting-modal-backdrop");
        const prospBackdrop = el("prospect-modal-backdrop");
        if (state.onboarding.open) {
          closeOnboardingWizard(true);
        } else if (state.settings.open) {
          closeSettingsSheet();
        } else if (mtgBackdrop && !mtgBackdrop.classList.contains("hidden")) {
          closeMeetingModal();
        } else if (prospBackdrop && !prospBackdrop.classList.contains("hidden")) {
          closeProspectModal();
        } else if (schedBackdrop && !schedBackdrop.classList.contains("hidden")) {
          closeScheduleSheet();
        } else if (state.coachVoice.notesOpen) {
          closeCallNotesSheet();
        }
      }
    });

    // Voice Call overlay controls — delegated from document so a re-render or overlay
    // never leaves these buttons dead (tap always resolves to the closest button).
    ensureCallWaveformBars();
    document.addEventListener("click", (ev) => {
      const target = ev.target && ev.target.closest ? ev.target.closest("button") : null;
      if (!target) return;
      const id = target.id;
      if (id === "btn-call-minimize") {
        endCoachCall();
      } else if (id === "btn-call-end") {
        endCoachCall({ showEndedToast: true });
      } else if (id === "btn-call-mute") {
        toggleCallMute();
      } else if (id === "btn-call-orb") {
        handleCallOrbClick();
      } else if (id === "btn-call-notes" || id === "btn-call-notes-bottom") {
        openCallNotesSheet();
      } else if (id === "btn-call-notes-close") {
        closeCallNotesSheet();
      }
    });
    el("call-notes-sheet").addEventListener("click", (ev) => {
      if (ev.target === el("call-notes-sheet")) {
        closeCallNotesSheet();
      }
    });

    // Primary tabs (4 tabs: Home, AI Agent, Pipeline, CRM)
    el("nav-home").addEventListener("click", () => switchScreen("home"));
    el("nav-coach").addEventListener("click", () => switchScreen("coach"));
    el("nav-pipeline").addEventListener("click", () => switchScreen("pipeline"));
    el("nav-crm").addEventListener("click", () => switchScreen("crm"));

    // Home actions (Conversational AI-first)
    const aiStartBtn = el("btn-home-ai-start");
    if (aiStartBtn) {
      aiStartBtn.addEventListener("click", () => {
        switchScreen("coach");
        startCoachSession(null);
      });
    }
    const homeCoachBtn = el("btn-home-coach");
    if (homeCoachBtn) {
      homeCoachBtn.addEventListener("click", () => {
        switchScreen("coach");
        showCoachPicker();
      });
    }

    document.querySelectorAll("#home-meeting-filters .filter-pill").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.querySelectorAll("#home-meeting-filters .filter-pill").forEach((other) => {
          other.classList.toggle("active", other === btn);
        });
        state.homeMeetingFilter = btn.dataset.filter || "all";
        if (state.dashboard) {
          renderHomeMeetings(state.dashboard.meetings);
        }
      });
    });

    // Sample CRM actions
    const crmAiBtn = el("btn-crm-test-voice");
    if (crmAiBtn) {
      crmAiBtn.addEventListener("click", () => {
        switchScreen("coach");
        startCoachSession(null);
      });
    }
    document.querySelectorAll("#crm-subtabs .filter-pill").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.crmTab = btn.dataset.crmTab || "captures";
        renderCrmView();
      });
    });
    el("crm-search-input").addEventListener("input", (ev) => {
      state.crmSearch = ev.target.value || "";
      renderCrmView();
    });

    // AI Agent picker
    el("coach-customer-search").addEventListener("input", (ev) => {
      runCoachCustomerSearch(ev.target.value);
    });
    el("btn-coach-blank").addEventListener("click", () => startCoachSession(null));

    // Schedule bottom sheet
    el("btn-sheet-close").addEventListener("click", closeScheduleSheet);
    el("schedule-sheet-backdrop").addEventListener("click", (ev) => {
      if (ev.target === el("schedule-sheet-backdrop")) {
        closeScheduleSheet();
      }
    });
    el("btn-sheet-book").addEventListener("click", submitScheduleMeeting);

    // Pipeline segmented filter
    document.querySelectorAll("#tier-filters .seg-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.querySelectorAll("#tier-filters .seg-btn").forEach((other) => {
          const active = other === btn;
          other.classList.toggle("active", active);
          other.setAttribute("aria-pressed", String(active));
        });
        state.tierFilter = btn.dataset.tier;
        renderDealsList();
      });
    });

    // Initial data
    loadHealthAndStats();
    loadDashboard();
    loadCrmOverview();
    runCoachCustomerSearch("");
    loadCoachRecentSessions();
    maybeOpenOnboarding();
  }

  document.addEventListener("DOMContentLoaded", init);
})();
