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

  function loadStoredRep() {
    try {
      const saved = window.localStorage.getItem("gv_rep");
      if (saved && saved.trim()) return saved.trim();
    } catch (_e) {
      // ignore storage errors
    }
    return "Priya";
  }

  function saveStoredRep(name) {
    try {
      window.localStorage.setItem("gv_rep", name);
    } catch (_e) {
      // ignore storage errors
    }
  }

  const state = {
    rep: loadStoredRep(),
    health: null,
    stats: null,
    activeScreen: "coach",

    // Log tab state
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

    // Coach tab state
    coachSession: null,
    coachBusy: false,
    coachOpenAccordion: null,
    coachSearchSeq: 0,
    coachVoice: {
      active: false,
      phase: "idle", // idle | listening | thinking | speaking
      stream: null,
      mediaRecorder: null,
      audioCtx: null,
      vadTimerId: null,
      maxTimerId: null,
      resumeTimerId: null,
      audioEl: null,
      abortController: null,
      turnToken: 0,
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

  // --- Rep Popover & Health/Stats ---
  function syncRepUi() {
    const name = state.rep || "Priya";
    const initNode = el("rep-initial");
    const inpNode = el("rep-name-input");
    if (initNode) initNode.textContent = initialOf(name);
    if (inpNode && inpNode.value !== name) inpNode.value = name;
  }

  function toggleRepPopover(forceState) {
    const pop = el("rep-popover");
    const btn = el("btn-rep-chip");
    if (!pop || !btn) return;
    const willOpen = typeof forceState === "boolean" ? forceState : pop.classList.contains("hidden");
    pop.classList.toggle("hidden", !willOpen);
    btn.setAttribute("aria-expanded", String(willOpen));
    if (willOpen) {
      const inp = el("rep-name-input");
      if (inp) {
        inp.focus();
        inp.select();
      }
    }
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
  }

  function syncBodyDockClasses() {
    const coachDockVisible =
      state.activeScreen === "coach" &&
      !el("coach-session-view").classList.contains("hidden");
    const reviewFooterVisible =
      state.activeScreen === "note" &&
      !el("plan-card").classList.contains("hidden");
    document.body.classList.toggle("has-coach-dock", coachDockVisible);
    document.body.classList.toggle("has-review-footer", reviewFooterVisible);
  }

  // --- Tab Navigation ---
  function switchScreen(screenName) {
    stopCoachVoice();
    state.activeScreen = screenName;
    toggleRepPopover(false);
    closeScheduleSheet();

    const isCoach = screenName === "coach";
    const isNote = screenName === "note";
    const isPipeline = screenName === "pipeline";

    el("screen-coach").classList.toggle("hidden", !isCoach);
    el("screen-note").classList.toggle("hidden", !isNote);
    el("screen-pipeline").classList.toggle("hidden", !isPipeline);

    const tabs = [
      ["nav-coach", isCoach],
      ["nav-note", isNote],
      ["nav-pipeline", isPipeline],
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

    if (isPipeline) {
      el("deal-detail-view").classList.add("hidden");
      el("pipeline-list-view").classList.remove("hidden");
      loadDealsAndStats();
    } else if (isCoach) {
      if (!el("coach-picker-view").classList.contains("hidden")) {
        loadCoachRecentSessions();
      }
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
        box.innerHTML = `<div class="list-empty">No matching customers. Try another search or start a blank chat.</div>`;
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

    const payload = { rep: state.rep || "Priya" };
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

  function renderCoachInsightsAccordions(session) {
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
      <div class="accordion-list" id="coach-accordions">
        ${rows
          .map((r) => {
            const isOpen = state.coachOpenAccordion === r.key;
            return `
              <div class="accordion-item ${isOpen ? "open" : ""}" data-acc-key="${r.key}">
                <button
                  type="button"
                  class="accordion-trigger"
                  aria-expanded="${isOpen ? "true" : "false"}"
                  aria-controls="coach-acc-panel-${r.key}"
                >
                  <span class="accordion-title">${escapeHtml(r.title)}</span>
                  <span class="accordion-right">
                    ${r.summary ? `<span class="accordion-summary">${escapeHtml(r.summary)}</span>` : ""}
                    ${chevronDownSvg()}
                  </span>
                </button>
                <div id="coach-acc-panel-${r.key}" class="accordion-panel ${isOpen ? "" : "hidden"}">
                  ${r.body}
                </div>
              </div>
            `;
          })
          .join("")}
      </div>
    `;
  }

  function renderCoachMessagesHtml(messages) {
    return (messages || [])
      .map(
        (m) => `
        <div class="chat-bubble ${m.role === "rep" ? "rep" : "coach"}">${escapeHtml(m.content)}</div>
      `
      )
      .join("");
  }

  function voiceMicSvg() {
    return `<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="9" y="2" width="6" height="12" rx="3"></rect><path d="M5 10a7 7 0 0 0 14 0"></path><line x1="12" y1="17" x2="12" y2="22"></line><line x1="8" y1="22" x2="16" y2="22"></line></svg>`;
  }

  function voiceStopSvg() {
    return `<svg viewBox="0 0 24 24" width="16" height="16" fill="currentColor" stroke="none" aria-hidden="true"><rect x="6" y="6" width="12" height="12" rx="2.5"></rect></svg>`;
  }

  function syncCoachVoiceUi() {
    const cv = state.coachVoice;
    const strip = el("coach-voice-status");
    const statusText = el("coach-voice-status-text");
    const voiceBtn = el("btn-coach-voice");

    if (strip) {
      strip.classList.toggle("hidden", !cv.active);
      strip.dataset.phase = cv.phase || "idle";
    }
    if (statusText) {
      if (cv.phase === "listening") statusText.textContent = "Listening…";
      else if (cv.phase === "thinking") statusText.textContent = "Thinking…";
      else if (cv.phase === "speaking") statusText.textContent = "Speaking…";
      else statusText.textContent = "";
    }
    if (voiceBtn) {
      voiceBtn.classList.remove("is-listening", "is-thinking", "is-speaking");
      if (!cv.active || cv.phase === "idle") {
        voiceBtn.innerHTML = voiceMicSvg();
        voiceBtn.disabled = false;
        voiceBtn.setAttribute("aria-label", "Start voice conversation");
        voiceBtn.setAttribute("title", "Start voice conversation");
      } else if (cv.phase === "listening") {
        voiceBtn.classList.add("is-listening");
        voiceBtn.innerHTML = voiceStopSvg();
        voiceBtn.disabled = false;
        voiceBtn.setAttribute("aria-label", "Stop listening and send");
        voiceBtn.setAttribute("title", "Stop listening and send");
      } else if (cv.phase === "thinking") {
        voiceBtn.classList.add("is-thinking");
        voiceBtn.innerHTML = voiceStopSvg();
        voiceBtn.disabled = true;
        voiceBtn.setAttribute("aria-label", "Coach is thinking");
        voiceBtn.setAttribute("title", "Thinking…");
      } else if (cv.phase === "speaking") {
        voiceBtn.classList.add("is-speaking");
        voiceBtn.innerHTML = voiceMicSvg();
        voiceBtn.disabled = false;
        voiceBtn.setAttribute("aria-label", "Interrupt coach and speak");
        voiceBtn.setAttribute("title", "Interrupt and speak");
      }
    }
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
    if (cv.resumeTimerId) {
      clearTimeout(cv.resumeTimerId);
      cv.resumeTimerId = null;
    }
    if (cv.audioEl) {
      try {
        cv.audioEl.onended = null;
        cv.audioEl.onerror = null;
        cv.audioEl.pause();
        cv.audioEl.currentTime = 0;
      } catch (_e) {
        // ignore audio stop errors
      }
      cv.audioEl = null;
    }
  }

  function stopCoachVoice() {
    const cv = state.coachVoice;
    cv.turnToken += 1;
    cv.active = false;
    cv.phase = "idle";

    if (cv.abortController) {
      try {
        cv.abortController.abort();
      } catch (_e) {
        // ignore abort errors
      }
      cv.abortController = null;
    }

    stopCoachAudioPlayback();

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
    syncCoachVoiceUi();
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

  async function startVoiceTurn() {
    if (!state.coachSession || !state.coachSession.session_id) {
      showToast("Pick a customer first", true);
      return;
    }
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      showToast("Microphone capture unavailable in this browser.", true);
      stopCoachVoice();
      return;
    }

    const cv = state.coachVoice;
    stopCoachAudioPlayback();
    cleanupCoachVoiceMedia();

    const token = ++cv.turnToken;
    cv.active = true;
    cv.phase = "listening";
    syncCoachVoiceUi();

    let stream = null;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    } catch (err) {
      if (token !== cv.turnToken) return;
      const msg =
        err && (err.name === "NotAllowedError" || err.name === "PermissionDeniedError")
          ? "Microphone permission not granted."
          : (err && err.message) || "Could not access microphone.";
      showToast(msg, true);
      stopCoachVoice();
      return;
    }

    if (!cv.active || token !== cv.turnToken) {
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
      if (!cv.active || token !== cv.turnToken) return;

      const blob = new Blob(chunks, { type: recorder.mimeType || mimeType || "audio/webm" });
      if (!blob.size) {
        showToast("No audio captured. Tap mic to try again.", true);
        stopCoachVoice();
        return;
      }

      await processCoachVoiceBlob(blob, token);
    };

    // WebAudio AnalyserNode VAD: speech > 0.02, then silence < 0.02 for 1.2s, hard stop at 25s
    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    if (AudioCtx) {
      try {
        const audioCtx = new AudioCtx();
        cv.audioCtx = audioCtx;
        const source = audioCtx.createMediaStreamSource(stream);
        const analyser = audioCtx.createAnalyser();
        analyser.fftSize = 2048;
        source.connect(analyser);

        const floatBuf = new Float32Array(analyser.fftSize);
        const byteBuf = new Uint8Array(analyser.fftSize);
        const VAD_THRESHOLD = 0.02;
        const SILENCE_MS = 1200;
        let speechDetected = false;
        let silenceSince = null;

        cv.vadTimerId = setInterval(() => {
          if (!cv.active || token !== cv.turnToken || !recorder || recorder.state !== "recording") {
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
        // Proceed with manual stop / 25s hard stop if WebAudio cannot initialize
      }
    }

    cv.maxTimerId = setTimeout(() => {
      if (cv.active && token === cv.turnToken && recorder && recorder.state === "recording") {
        try {
          recorder.stop();
        } catch (_e) {
          // ignore stop error
        }
      }
    }, 25000);

    try {
      recorder.start();
    } catch (err) {
      showToast((err && err.message) || "Could not start recording.", true);
      stopCoachVoice();
    }
  }

  async function processCoachVoiceBlob(blob, token) {
    const cv = state.coachVoice;
    if (!state.coachSession || !state.coachSession.session_id) {
      stopCoachVoice();
      return;
    }

    cv.phase = "thinking";
    syncCoachVoiceUi();

    const fd = new FormData();
    fd.append("audio", blob, "note.webm");
    fd.append("rep", state.rep || "Priya");

    const controller = new AbortController();
    cv.abortController = controller;

    let res = null;
    try {
      res = await apiJson(
        `/api/coach/${encodeURIComponent(state.coachSession.session_id)}/voice`,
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
      // Silence / no speech captured: keep the conversation going instead of exiting voice mode
      if (/empty text|no speech|didn't catch/i.test(msg)) {
        showToast("Didn't catch that — listening again…");
        cv.resumeTimerId = setTimeout(() => {
          cv.resumeTimerId = null;
          if (cv.active && token === cv.turnToken) startVoiceTurn();
        }, 600);
        return;
      }
      showToast(msg, true);
      stopCoachVoice();
      return;
    }

    if (cv.abortController === controller) cv.abortController = null;
    if (token !== cv.turnToken || !cv.active) return;

    if (res && res.session) {
      state.coachSession = res.session;
      renderCoachSession(res.session, { scrollLatest: true });
    }

    if (!res || !res.audio_b64) {
      stopCoachVoice();
      showToast("Voice reply unavailable — continuing in text");
      return;
    }

    cv.phase = "speaking";
    syncCoachVoiceUi();

    const mime = res.mime || "audio/mpeg";
    const audio = new Audio(`data:${mime};base64,${res.audio_b64}`);
    cv.audioEl = audio;

    audio.onended = () => {
      if (cv.audioEl === audio) cv.audioEl = null;
      if (!cv.active || token !== cv.turnToken) return;
      cv.resumeTimerId = setTimeout(() => {
        cv.resumeTimerId = null;
        if (cv.active && token === cv.turnToken) {
          startVoiceTurn();
        }
      }, 300);
    };

    audio.onerror = () => {
      if (cv.audioEl === audio) cv.audioEl = null;
      if (!cv.active || token !== cv.turnToken) return;
      showToast("Could not play voice reply.", true);
      stopCoachVoice();
    };

    try {
      await audio.play();
    } catch (err) {
      if (cv.audioEl === audio) cv.audioEl = null;
      if (!cv.active || token !== cv.turnToken) return;
      showToast((err && err.message) || "Audio playback blocked.", true);
      stopCoachVoice();
    }
  }

  function handleCoachVoiceButtonClick() {
    if (!state.coachSession || !state.coachSession.session_id) {
      showToast("Pick a customer first", true);
      return;
    }
    const cv = state.coachVoice;
    if (!cv.active || cv.phase === "idle") {
      startVoiceTurn();
      return;
    }
    if (cv.phase === "speaking") {
      // Barge-in: stop audio immediately and listen for the next turn
      stopCoachAudioPlayback();
      startVoiceTurn();
      return;
    }
    if (cv.phase === "listening") {
      // Finish recording early and process what was said
      if (cv.mediaRecorder && cv.mediaRecorder.state === "recording") {
        try {
          cv.mediaRecorder.stop();
        } catch (_e) {
          stopCoachVoice();
        }
      }
    }
  }

  function renderCoachSession(session, opts) {
    const keepFocus = opts && opts.keepFocus;
    const scrollLatest = Boolean((opts && opts.scrollLatest) || keepFocus);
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
      : "New coaching chat";
    const headerSub = cust
      ? [cust.title, formatIndustry(cust.industry), cust.city].filter(Boolean).join(" · ")
      : "Tell your coach who you're meeting and what you need to prepare.";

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

    const suggestionHtml = session.next_question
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
          <span>Coach</span>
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
          <div class="coach-accordions-area">
            ${renderCoachInsightsAccordions(session)}
          </div>
        </div>

        <div class="coach-chat-area">
          <div id="coach-chat-thread" class="chat-thread" aria-live="polite">
            ${renderCoachMessagesHtml(session.messages)}
          </div>

          <div class="composer-dock">
            <div class="composer-dock-inner">
              ${suggestionHtml}
              <div id="coach-voice-status" class="coach-voice-status hidden" role="status" aria-live="polite">
                <span class="coach-voice-status-left">
                  <span class="voice-pulse-dot" aria-hidden="true"></span>
                  <span id="coach-voice-status-text" class="coach-voice-status-text">Listening…</span>
                </span>
                <button id="btn-coach-voice-end" class="coach-voice-end-btn" type="button">End</button>
              </div>
              <div class="composer-bar">
                <button id="btn-coach-voice" class="composer-voice-btn" type="button" aria-label="Start voice conversation" title="Start voice conversation">
                  ${voiceMicSvg()}
                </button>
                <button id="btn-open-schedule" class="composer-tool-btn" type="button" aria-label="Book meeting" title="Book meeting">
                  <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                    <rect x="3" y="4" width="18" height="18" rx="2"></rect>
                    <line x1="16" y1="2" x2="16" y2="6"></line>
                    <line x1="8" y1="2" x2="8" y2="6"></line>
                    <line x1="3" y1="10" x2="21" y2="10"></line>
                  </svg>
                </button>
                <button id="btn-coach-save-note" class="composer-tool-btn" type="button" aria-label="Save private note" title="Save private note">
                  <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                    <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"></path>
                    <polyline points="14 2 14 8 20 8"></polyline>
                    <line x1="8" y1="13" x2="16" y2="13"></line>
                    <line x1="8" y1="17" x2="13" y2="17"></line>
                  </svg>
                </button>
                <div class="composer-input-wrap">
                  <label for="coach-chat-input" class="sr-only">Message your coach</label>
                  <input
                    id="coach-chat-input"
                    class="composer-input"
                    type="text"
                    placeholder="Message your coach"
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

    const thread = el("coach-chat-thread");
    if (thread && thread.lastElementChild && scrollLatest) {
      thread.lastElementChild.scrollIntoView({ behavior: "smooth", block: "nearest" });
    }
  }

  function bindCoachSessionEvents() {
    const backBtn = el("btn-coach-back");
    if (backBtn) {
      backBtn.addEventListener("click", () => showCoachPicker());
    }

    // Accordions (single open at a time)
    const accRoot = el("coach-accordions");
    if (accRoot) {
      accRoot.querySelectorAll(".accordion-item").forEach((item) => {
        const trigger = item.querySelector(".accordion-trigger");
        if (!trigger) return;
        trigger.addEventListener("click", () => {
          const key = item.dataset.accKey;
          const willOpen = state.coachOpenAccordion !== key;
          state.coachOpenAccordion = willOpen ? key : null;
          accRoot.querySelectorAll(".accordion-item").forEach((other) => {
            const openNow = other.dataset.accKey === state.coachOpenAccordion;
            other.classList.toggle("open", openNow);
            const t = other.querySelector(".accordion-trigger");
            const p = other.querySelector(".accordion-panel");
            if (t) t.setAttribute("aria-expanded", String(openNow));
            if (p) p.classList.toggle("hidden", !openNow);
          });
        });
      });
    }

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
      voiceBtn.addEventListener("click", handleCoachVoiceButtonClick);
    }

    const voiceEndBtn = el("btn-coach-voice-end");
    if (voiceEndBtn) {
      voiceEndBtn.addEventListener("click", stopCoachVoice);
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
    if (sugBtn) sugBtn.disabled = true;

    // Optimistic append without jumping layout
    if (thread) {
      const repBubble = document.createElement("div");
      repBubble.className = "chat-bubble rep";
      repBubble.textContent = message;
      thread.appendChild(repBubble);

      const typingBubble = document.createElement("div");
      typingBubble.id = "coach-typing-bubble";
      typingBubble.className = "chat-bubble coach typing";
      typingBubble.setAttribute("aria-label", "Coach is typing");
      typingBubble.innerHTML = `<span class="typing-dot"></span><span class="typing-dot"></span><span class="typing-dot"></span>`;
      thread.appendChild(typingBubble);
      typingBubble.scrollIntoView({ behavior: "smooth", block: "nearest" });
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
      showToast("Meeting booked");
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
    const btn = el("btn-coach-save-note");
    if (btn) btn.disabled = true;
    try {
      const res = await apiJson(
        `/api/coach/${encodeURIComponent(state.coachSession.session_id)}/save-note`,
        { method: "POST" }
      );
      state.coachSession = res.session;
      showToast("Private note saved to CRM");
      refreshStatsSilent();
    } catch (err) {
      showToast(err.message || "Could not save private note.", true);
    } finally {
      if (btn) btn.disabled = false;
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
    fd.append("rep", state.rep || "Priya");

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
          rep: state.rep || "Priya",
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
        <h1 class="h1">Saved</h1>
        <p class="success-timing">Logged in ${escapeHtml(elapsedSec)}s — typing takes ~4 min</p>
        <div class="success-actions">
          <button id="btn-view-deal" class="btn btn-primary" type="button">View deal</button>
          <button id="btn-new-note" class="btn btn-secondary" type="button">Log another</button>
        </div>
      </div>
    `;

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
      const labelMap = { A: "hot", B: "warm", C: "cold" };
      const lbl = labelMap[state.tierFilter] || "";
      container.innerHTML = `<div class="list-empty">No ${lbl ? lbl + " " : ""}deals right now.</div>`;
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
      { key: "activity", title: "Activity", summary: activityCount ? String(activityCount) : "", body: activityHtml },
      { key: "notes", title: "Notes", summary: notes.length ? String(notes.length) : "", body: `${notesRowsHtml}${showAllBtnHtml}` },
      { key: "history", title: "History", summary: "", body: historyHtml },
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
              <div class="accordion-item" data-detail-acc="${s.key}">
                <button type="button" class="accordion-trigger" aria-expanded="false" aria-controls="detail-panel-${s.key}">
                  <span class="accordion-title">${escapeHtml(s.title)}</span>
                  <span class="accordion-right">
                    ${s.summary ? `<span class="accordion-summary">${escapeHtml(s.summary)}</span>` : ""}
                    ${chevronDownSvg()}
                  </span>
                </button>
                <div id="detail-panel-${s.key}" class="accordion-panel hidden">
                  ${s.body}
                </div>
              </div>
            `
            )
            .join("")}
        </div>

        <div class="detail-footer">
          <button id="btn-detail-prep-call" class="btn btn-primary" type="button">Prep call</button>
          <button id="btn-detail-log-note" class="btn btn-secondary" type="button">Log a note</button>
        </div>
      </div>
    `;

    el("btn-back-pipeline").addEventListener("click", () => switchScreen("pipeline"));

    // Accordions (collapsed by default)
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

    el("btn-detail-log-note").addEventListener("click", () => {
      resetToNewNote();
      switchScreen("note");
      el("note-textarea").focus();
    });
  }

  // ===========================================================================
  // INIT
  // ===========================================================================
  function init() {
    syncRepUi();

    // Brand link -> Coach picker
    el("brand-link").addEventListener("click", (ev) => {
      ev.preventDefault();
      switchScreen("coach");
      showCoachPicker();
    });

    // Rep popover
    el("btn-rep-chip").addEventListener("click", (ev) => {
      ev.stopPropagation();
      toggleRepPopover();
    });

    el("rep-name-input").addEventListener("input", (ev) => {
      const val = ev.target.value.trim();
      state.rep = val || "Priya";
      el("rep-initial").textContent = initialOf(state.rep);
      saveStoredRep(state.rep);
    });

    el("rep-name-input").addEventListener("keydown", (ev) => {
      if (ev.key === "Enter" || ev.key === "Escape") {
        toggleRepPopover(false);
      }
    });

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
        closeScheduleSheet();
      }
    });

    // Primary tabs
    el("nav-coach").addEventListener("click", () => switchScreen("coach"));
    el("nav-note").addEventListener("click", () => switchScreen("note"));
    el("nav-pipeline").addEventListener("click", () => switchScreen("pipeline"));

    // Coach picker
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

    // Log tab
    el("btn-mic").addEventListener("click", toggleMic);
    el("btn-demo-note").addEventListener("click", () => {
      el("note-textarea").value = DEMO_NOTE;
      el("note-textarea").focus();
    });
    el("btn-submit-note").addEventListener("click", submitTypedNote);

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
    runCoachCustomerSearch("");
    loadCoachRecentSessions();
  }

  document.addEventListener("DOMContentLoaded", init);
})();
