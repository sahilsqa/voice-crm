(function () {
  "use strict";

  const STAGES = ["new", "contacted", "qualified", "proposal", "negotiation", "won", "lost"];
  const DEMO_NOTE =
    "Met Rakesh at Acme Traders. He's interested in the ₹15,000 annual plan, wants the proposal by Thursday, and his partner will join the next call. He mentioned he's also talking to Competitor X.";

  const state = {
    health: null,
    currentPlan: null,
    selectedCustomerId: null,
    planStartedAt: null,
    deals: [],
    tierFilter: "all",
    mediaRecorder: null,
    audioChunks: [],
    recordStartTs: null,
    recordTimerId: null,
    speechRecognition: null,
    isDictating: false,
    dictationPrefix: "",
    coachSession: null,
    coachBusy: false,
  };

  const el = (id) => document.getElementById(id);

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

  function engineDisplayName(engine) {
    return ENGINE_LABELS[engine] || engine || "Local rules";
  }

  function escapeHtml(val) {
    if (val === null || val === undefined) return "";
    return String(val)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function formatInr(amount) {
    if (amount === null || amount === undefined || amount === "") return "Unspecified";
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

  function showAlert(msg) {
    const box = el("global-alert");
    if (!msg) {
      box.textContent = "";
      box.classList.add("hidden");
      return;
    }
    box.textContent = msg;
    box.classList.remove("hidden");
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

  async function loadHealthAndStats() {
    try {
      const [health, stats] = await Promise.all([
        apiJson("/api/health"),
        apiJson("/api/stats"),
      ]);
      state.health = health;
      const badge = el("engine-badge");
      const llmEngine = (health.engines && health.engines.llm) || "local";
      const enrichEngine = (health.engines && health.engines.enrich) || "mock-apollo";
      const llmLabel = engineDisplayName(llmEngine);
      badge.textContent = `${llmLabel} · ${enrichEngine}`;
      badge.classList.toggle("fallback", llmEngine === "local" || llmEngine === "fallback");
      renderStats(stats);
    } catch (_err) {
      el("engine-badge").textContent = "fallback";
      el("engine-badge").classList.add("fallback");
    }
  }

  function renderStats(stats) {
    if (!stats) return;
    el("stat-notes").textContent = `${stats.notes_created} notes`;
    el("stat-deals").textContent = `${stats.deals_touched} deals touched`;
    el("stat-minutes").textContent = `${stats.minutes_saved} min saved`;
  }

  function switchScreen(screenName) {
    showAlert("");
    const isCoach = screenName === "coach";
    const isNote = screenName === "note";
    const isPipeline = screenName === "pipeline";

    el("screen-coach").classList.toggle("hidden", !isCoach);
    el("screen-note").classList.toggle("hidden", !isNote);
    el("screen-pipeline").classList.toggle("hidden", !isPipeline);

    el("nav-coach").classList.toggle("active", isCoach);
    el("nav-note").classList.toggle("active", isNote);
    el("nav-pipeline").classList.toggle("active", isPipeline);

    if (isPipeline) {
      el("deal-detail-view").classList.add("hidden");
      el("pipeline-list-view").classList.remove("hidden");
      loadDeals();
    } else if (isCoach) {
      loadCoachRecentSessions();
    }
  }

  // --- Voice recording ---
  function updateRecordTimer() {
    if (!state.recordStartTs) return;
    const secs = Math.floor((Date.now() - state.recordStartTs) / 1000);
    const mm = String(Math.floor(secs / 60)).padStart(2, "0");
    const ss = String(secs % 60).padStart(2, "0");
    el("mic-timer").textContent = `${mm}:${ss}`;
  }

  function resetDictationUi() {
    clearInterval(state.recordTimerId);
    state.isDictating = false;
    state.speechRecognition = null;
    el("mic-ring").classList.remove("recording");
    el("mic-status").textContent = "Tap mic to record";
    el("mic-timer").classList.add("hidden");
  }

  async function toggleMic() {
    showAlert("");
    const serverStt = (state.health && state.health.engines && state.health.engines.stt) || "none";

    // Browser Web Speech dictation fallback when server STT is not configured
    if (serverStt === "none") {
      if (state.isDictating && state.speechRecognition) {
        state.speechRecognition.stop();
        return;
      }

      const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;
      if (!SpeechRec) {
        showAlert("Microphone capture is unavailable in this browser. Type your note below.");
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
          msg = "Microphone permission was not granted. Use the text box or demo note below.";
        } else if (code === "no-speech") {
          msg = "No speech detected. Tap the mic to try again or type your note below.";
        } else if (code === "audio-capture") {
          msg = "No microphone found. Type your note below.";
        }
        showAlert(msg);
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
        showAlert("Microphone permission was not granted. Use the text box or demo note below.");
        el("note-textarea").focus();
      }
      return;
    }

    if (state.mediaRecorder && state.mediaRecorder.state === "recording") {
      state.mediaRecorder.stop();
      return;
    }

    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      showAlert("Microphone capture is unavailable in this browser. Type your note below.");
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
        el("mic-status").textContent = "Tap mic to record";
        el("mic-timer").classList.add("hidden");
        stream.getTracks().forEach((t) => t.stop());

        const blob = new Blob(state.audioChunks, { type: recorder.mimeType || "audio/webm" });
        await submitVoiceBlob(blob);
      };

      recorder.start();
      state.recordStartTs = Date.now();
      el("mic-ring").classList.add("recording");
      el("mic-status").textContent = "Recording... tap to stop";
      el("mic-timer").textContent = "00:00";
      el("mic-timer").classList.remove("hidden");
      state.recordTimerId = setInterval(updateRecordTimer, 500);
    } catch (_err) {
      showAlert("Microphone permission was not granted. Use the text box or demo note below.");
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
    fd.append("rep", el("rep-input").value.trim() || "Priya");

    try {
      const res = await apiJson("/api/voice", { method: "POST", body: fd });
      el("note-textarea").value = res.transcript || "";
      renderPlanCard(res.plan);
    } catch (err) {
      el("loading-card").classList.add("hidden");
      el("capture-card").classList.remove("hidden");
      showAlert(err.message || "Voice transcription unavailable; please type your note.");
      el("note-textarea").focus();
    }
  }

  async function submitTypedNote() {
    showAlert("");
    if (state.isDictating && state.speechRecognition) {
      state.speechRecognition.stop();
    }
    const transcript = el("note-textarea").value.trim();
    if (!transcript) {
      showAlert("Enter a short call summary or click 'Use demo note'.");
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
          rep: el("rep-input").value.trim() || "Priya",
        }),
      });
      renderPlanCard(res.plan);
    } catch (err) {
      el("loading-card").classList.add("hidden");
      el("capture-card").classList.remove("hidden");
      showAlert(err.message || "Could not process note.");
    }
  }

  // --- Plan Card Rendering & Inline Editing ---
  function computeWriteSummary(plan) {
    const parts = ["1 deal", "1 note"];
    const taskCount = (plan.tasks || []).filter((t) => t.title && t.title.trim()).length;
    if (taskCount > 0) {
      parts.push(`${taskCount} ${taskCount === 1 ? "task" : "tasks"}`);
    }
    if (plan.meeting && plan.meeting.title && plan.meeting.start) {
      parts.push("1 meeting");
    }
    return "Writes " + parts.join(" · ");
  }

  function renderDriversHtml(drivers) {
    if (!drivers || !drivers.length) return "<p class='card-subtitle'>No feature drivers available.</p>";
    return drivers
      .map((d) => {
        const pct = Math.round(Number(d.impact || 0) * 100);
        const sign = pct >= 0 ? "+" : "";
        const cls = pct >= 0 ? "impact-pos" : "impact-neg";
        return `
          <div class="driver-row">
            <span>${escapeHtml(d.label)}</span>
            <span class="${cls}">${sign}${pct}%</span>
          </div>
        `;
      })
      .join("");
  }

  function renderSimilarHtml(similar) {
    if (!similar || !similar.length) return "";
    const rows = similar
      .map(
        (s) => `
        <div class="similar-row">
          <span><strong>${escapeHtml(s.company)}</strong> · ${escapeHtml(s.title)}</span>
          <span>${formatInr(s.amount)} (${Math.round(Number(s.similarity || 0) * 100)}% match)</span>
        </div>
      `
      )
      .join("");
    return `
      <div class="similar-list">
        <div class="field-label">Similar won deals</div>
        ${rows}
      </div>
    `;
  }

  function renderEnrichmentHtml(enrichment) {
    if (!enrichment || enrichment.provider === "none") {
      return `<p class="card-subtitle">Not enriched (${escapeHtml((enrichment && enrichment.error) || "no external profile")}).</p>`;
    }
    const comp = enrichment.company || {};
    const contact = enrichment.contact || {};
    const badges = (enrichment.source_badges || [])
      .map((b) => `<span class="small-badge">${escapeHtml(b)}</span>`)
      .join("");
    const signals = (enrichment.signals || [])
      .map((s) => `<span class="small-badge emerald">${escapeHtml(s)}</span>`)
      .join("");

    return `
      <p style="margin:0 0 10px;font-size:0.9rem;">${escapeHtml(enrichment.summary || "")}</p>
      <div class="facts-grid">
        <div class="fact-box">
          <div class="fact-key">Industry</div>
          <div class="fact-val">${escapeHtml(comp.industry || "B2B")}</div>
        </div>
        <div class="fact-box">
          <div class="fact-key">Team size</div>
          <div class="fact-val">${escapeHtml(comp.employees_band || String(comp.employees || "-"))} (${escapeHtml(comp.employees || "-")} staff)</div>
        </div>
        <div class="fact-box">
          <div class="fact-key">City</div>
          <div class="fact-val">${escapeHtml(comp.city || "-")}</div>
        </div>
        <div class="fact-box">
          <div class="fact-key">Revenue band</div>
          <div class="fact-val">${escapeHtml(comp.revenue_band || "-")}</div>
        </div>
      </div>
      <div style="font-size:0.85rem;color:var(--text-secondary);">
        <strong>Contact:</strong> ${escapeHtml(contact.name || "-")} · ${escapeHtml(contact.title || "-")} (${escapeHtml(contact.seniority || "-")})
      </div>
      ${signals ? `<div class="badge-row">${signals}</div>` : ""}
      <div class="badge-row">${badges}</div>
    `;
  }

  function renderPrepBriefHtml(brief) {
    const questions = (brief.questions || [])
      .map((q) => `<li>${escapeHtml(q)}</li>`)
      .join("");
    const checklist = (brief.checklist || [])
      .map((c) => `<li>${escapeHtml(c)}</li>`)
      .join("");
    return `
      <div class="prep-content">
        <div class="prep-block">
          <strong>Opening line</strong>
          <div>${escapeHtml(brief.opening_line || "")}</div>
        </div>
        <div class="prep-block">
          <strong>3 discovery questions</strong>
          <ol class="prep-questions">${questions}</ol>
        </div>
        <div class="prep-block">
          <strong>Recommended offer</strong>
          <div>${escapeHtml(brief.offer || "")}</div>
        </div>
        <div class="prep-block">
          <strong>Likely objection &amp; counter</strong>
          <div>${escapeHtml(brief.likely_objection || "")}</div>
        </div>
        ${
          checklist
            ? `<div class="prep-block"><strong>Checklist</strong><ul class="prep-questions">${checklist}</ul></div>`
            : ""
        }
      </div>
    `;
  }

  function renderPlanCard(plan) {
    state.currentPlan = JSON.parse(JSON.stringify(plan));
    const cust = state.currentPlan.customer || {};
    state.selectedCustomerId = cust.match ? cust.match.customer_id : null;

    el("loading-card").classList.add("hidden");
    const container = el("plan-card");
    container.classList.remove("hidden");

    const engineLabel = engineDisplayName(plan.engine);
    const engineCls = plan.engine === "local" || plan.engine === "fallback" ? "amber" : "emerald";
    const enrichProv = (plan.enrichment && plan.enrichment.provider) || "none";
    const pred = plan.prediction || { probability: 0.5, tier: "B", drivers: [], similar: [], engine: "heuristic" };
    const probPct = Math.round(Number(pred.probability || 0) * 100);

    const warningsHtml =
      plan.needs_clarification && plan.needs_clarification.length
        ? `<div class="warning-strip">Clarify on next touch: ${plan.needs_clarification.map(escapeHtml).join(" · ")}</div>`
        : "";

    const stageTransition =
      plan.stage_before && plan.stage_before !== (plan.deal && plan.deal.stage)
        ? `<span class="small-badge emerald">${escapeHtml(plan.stage_before)} -&gt; ${escapeHtml(plan.deal.stage)}</span>`
        : "";

    // Customer block
    let customerSummaryHtml = "";
    if (cust.match) {
      customerSummaryHtml = `
        <div class="customer-matched-box">
          <div>
            <div class="customer-primary-name" id="selected-cust-label">${escapeHtml(cust.match.name)} · ${escapeHtml(cust.match.company || "")}</div>
            <div class="customer-primary-sub">Matched (${Math.round(Number(cust.match.confidence || 0) * 100)}% confidence)${cust.match.city ? " · " + escapeHtml(cust.match.city) : ""}</div>
          </div>
          <button id="btn-change-customer" class="btn-ghost" type="button">Change</button>
        </div>
      `;
    } else if (cust.needs_customer_choice) {
      customerSummaryHtml = `
        <div class="customer-matched-box">
          <div>
            <div class="customer-primary-name" id="selected-cust-label">Choose matching customer</div>
            <div class="customer-primary-sub">Multiple customers share this name — pick one before confirming</div>
          </div>
          <button id="btn-change-customer" class="btn-ghost" type="button">Search</button>
        </div>
      `;
    } else {
      const ext = cust.extracted || {};
      customerSummaryHtml = `
        <div class="customer-matched-box">
          <div>
            <div class="customer-primary-name" id="selected-cust-label">${escapeHtml(ext.name || "New prospect")}${ext.company ? " · " + escapeHtml(ext.company) : ""}</div>
            <div class="customer-primary-sub"><span class="small-badge amber">New customer</span> Will be created on confirm</div>
          </div>
          <button id="btn-change-customer" class="btn-ghost" type="button">Match existing</button>
        </div>
      `;
    }

    const candidatesHtml =
      cust.candidates && cust.candidates.length > 1
        ? `<div class="candidates-list" id="candidates-list">
            <div class="field-label">${cust.needs_customer_choice ? "Select customer" : "Other matching candidates"}</div>
            ${cust.candidates
              .map(
                (c) => `
                <button type="button" class="candidate-option ${state.selectedCustomerId === c.customer_id ? "selected" : ""}" data-cid="${c.customer_id}" data-cname="${escapeHtml(c.name)}" data-ccomp="${escapeHtml(c.company || "")}">
                  <span><strong>${escapeHtml(c.name)}</strong> · ${escapeHtml(c.company || "")}${c.city ? " (" + escapeHtml(c.city) + ")" : ""}</span>
                  <span class="small-badge">${Math.round(Number(c.confidence || 0) * 100)}%</span>
                </button>
              `
              )
              .join("")}
          </div>`
        : "";

    const stageChipsHtml = STAGES.map(
      (st) =>
        `<button type="button" class="stage-chip ${(plan.deal && plan.deal.stage) === st ? "active" : ""}" data-stage="${st}">${st}</button>`
    ).join("");

    const tasks = plan.tasks && plan.tasks.length ? plan.tasks : [{ title: "", due: "" }];
    const tasksHtml = tasks
      .map(
        (t, idx) => `
        <div class="task-row" data-task-idx="${idx}">
          <input type="text" class="task-title-input" value="${escapeHtml(t.title || "")}" placeholder="Task title (e.g. Send proposal)" aria-label="Task title" />
          <input type="date" class="task-due-input" value="${escapeHtml((t.due || "").slice(0, 10))}" aria-label="Task due date" />
        </div>
      `
      )
      .join("");

    const meeting = plan.meeting || null;
    const meetingHtml = meeting
      ? `
        <div class="two-col-fields">
          <div>
            <label class="field-label" for="edit-meeting-title">Meeting title</label>
            <input id="edit-meeting-title" type="text" value="${escapeHtml(meeting.title || "")}" />
          </div>
          <div>
            <label class="field-label" for="edit-meeting-start">Start time</label>
            <input id="edit-meeting-start" type="datetime-local" value="${escapeHtml((meeting.start || "").slice(0, 16))}" />
          </div>
        </div>
        <div style="margin-top:6px;font-size:0.82rem;color:var(--text-secondary);">
          Attendees: ${escapeHtml((meeting.attendees || []).join(", "))}
        </div>
      `
      : `<div class="card-subtitle">No meeting mentioned in transcript.</div>`;

    container.innerHTML = `
      <div class="card" style="padding:14px 16px;">
        <div class="plan-header-bar">
          <div class="plan-title-group">
            <strong style="font-size:1.05rem;">Draft CRM Update</strong>
            <span class="small-badge ${engineCls}">LLM: ${escapeHtml(engineLabel)}</span>
            <span class="small-badge">Enrich: ${escapeHtml(enrichProv)}</span>
            ${stageTransition}
          </div>
          <span class="small-badge">Confidence ${Math.round(Number(plan.confidence || 0.8) * 100)}%</span>
        </div>
        ${warningsHtml}
        <div style="font-size:0.84rem;color:var(--text-secondary);background:var(--card-muted);padding:9px 11px;border-radius:10px;">
          "${escapeHtml(plan.transcript)}"
        </div>
      </div>

      <div class="plan-grid">
        <div class="plan-col-main">
          <!-- 1. Customer -->
          <details class="plan-section" open>
            <summary>
              <span>1. Customer</span>
              <span class="summary-chevron">v</span>
            </summary>
            <div class="section-body">
              ${customerSummaryHtml}
              ${candidatesHtml}
              <div id="customer-search-panel" class="customer-search-panel hidden">
                <label class="field-label" for="customer-search-input">Search CRM customers</label>
                <input id="customer-search-input" type="text" placeholder="Type name, company, or phone..." />
                <div id="customer-search-results" class="search-results"></div>
              </div>
            </div>
          </details>

          <!-- 2. What I'll write -->
          <details class="plan-section" open>
            <summary>
              <span>2. What I'll write</span>
              <span class="summary-chevron">v</span>
            </summary>
            <div class="section-body">
              <div class="field-group">
                <span class="field-label">Deal stage</span>
                <div id="plan-stage-chips" class="stage-chips">${stageChipsHtml}</div>
              </div>
              <div class="field-group two-col-fields">
                <div>
                  <label class="field-label" for="edit-amount">Amount (INR)</label>
                  <input id="edit-amount" type="number" min="0" step="500" value="${plan.deal && plan.deal.amount !== null && plan.deal.amount !== undefined ? escapeHtml(plan.deal.amount) : ""}" placeholder="e.g. 15000" />
                </div>
                <div>
                  <label class="field-label" for="edit-product">Product / Plan</label>
                  <input id="edit-product" type="text" value="${escapeHtml((plan.deal && plan.deal.product) || "")}" placeholder="Annual plan" />
                </div>
              </div>
              <div class="field-group">
                <label class="field-label" for="edit-competitor">Competitor</label>
                <input id="edit-competitor" type="text" value="${escapeHtml((plan.deal && plan.deal.competitor) || "")}" placeholder="None mentioned" />
              </div>
              <div class="field-group">
                <label class="field-label" for="edit-note">CRM Note</label>
                <textarea id="edit-note" rows="3">${escapeHtml(plan.note || "")}</textarea>
              </div>
              <div class="field-group">
                <span class="field-label">Follow-up Tasks</span>
                <div id="edit-tasks-list">${tasksHtml}</div>
              </div>
              <div class="field-group">
                <span class="field-label">Meeting</span>
                ${meetingHtml}
              </div>
            </div>
          </details>
        </div>

        <div class="plan-col-side">
          <!-- 3. Who they are -->
          <details class="plan-section" open>
            <summary>
              <span>3. Who they are</span>
              <span class="summary-chevron">v</span>
            </summary>
            <div class="section-body">
              ${renderEnrichmentHtml(plan.enrichment)}
            </div>
          </details>

          <!-- 4. Will it convert -->
          <details class="plan-section" open>
            <summary>
              <span>4. Will it convert</span>
              <span class="summary-chevron">v</span>
            </summary>
            <div class="section-body">
              <div class="prob-hero">
                <span class="prob-number">${probPct}%</span>
                <div>
                  <span class="tier-pill tier-${escapeHtml(pred.tier)}">Tier ${escapeHtml(pred.tier)}</span>
                  <span class="small-badge">${escapeHtml(pred.engine || "gbdt")}</span>
                </div>
              </div>
              <div class="prob-bar-track">
                <div class="prob-bar-fill tier-${escapeHtml(pred.tier)}" style="width:${probPct}%"></div>
              </div>
              <div class="field-label">Top conversion drivers</div>
              <div>${renderDriversHtml(pred.drivers)}</div>
              ${renderSimilarHtml(pred.similar)}
            </div>
          </details>

          <!-- 5. Call prep (collapsed initially) -->
          <details id="plan-prep-details" class="plan-section">
            <summary>
              <span>5. Call prep</span>
              <span class="summary-chevron">v</span>
            </summary>
            <div class="section-body">
              <button id="btn-generate-prep" class="btn btn-secondary" style="width:100%;" type="button">Generate call prep</button>
              <div id="plan-prep-output"></div>
            </div>
          </details>
        </div>
      </div>

      <div class="plan-footer-card">
        <div id="confirm-summary-text" class="confirm-summary">${escapeHtml(computeWriteSummary(state.currentPlan))}</div>
        <div class="footer-actions">
          <button id="btn-cancel-plan" class="btn btn-secondary" type="button">Cancel</button>
          <button id="btn-confirm-plan" class="btn btn-primary" type="button">Confirm &amp; write</button>
        </div>
      </div>
    `;

    bindPlanCardEvents();
  }

  function syncPlanEditsFromDom() {
    if (!state.currentPlan) return;
    const plan = state.currentPlan;
    const amtRaw = el("edit-amount").value.trim();
    plan.deal = plan.deal || {};
    plan.deal.amount = amtRaw !== "" ? Number(amtRaw) : null;
    plan.deal.product = el("edit-product").value.trim() || null;
    plan.deal.competitor = el("edit-competitor").value.trim() || null;
    plan.note = el("edit-note").value.trim();

    const taskRows = document.querySelectorAll("#edit-tasks-list .task-row");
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

    const summaryEl = el("confirm-summary-text");
    if (summaryEl) summaryEl.textContent = computeWriteSummary(plan);
  }

  function selectCandidateCustomer(cid, cname, ccomp) {
    state.selectedCustomerId = Number(cid);
    const lbl = el("selected-cust-label");
    if (lbl) lbl.textContent = `${cname}${ccomp ? " · " + ccomp : ""}`;
    document.querySelectorAll(".candidate-option").forEach((btn) => {
      btn.classList.toggle("selected", Number(btn.dataset.cid) === state.selectedCustomerId);
    });
  }

  function bindPlanCardEvents() {
    // Stage chips
    document.querySelectorAll("#plan-stage-chips .stage-chip").forEach((chip) => {
      chip.addEventListener("click", () => {
        document.querySelectorAll("#plan-stage-chips .stage-chip").forEach((c) => c.classList.remove("active"));
        chip.classList.add("active");
        state.currentPlan.deal.stage = chip.dataset.stage;
      });
    });

    // Candidate picker options
    document.querySelectorAll("#candidates-list .candidate-option").forEach((btn) => {
      btn.addEventListener("click", () => {
        selectCandidateCustomer(btn.dataset.cid, btn.dataset.cname, btn.dataset.ccomp);
      });
    });

    // Change / Search customer button
    const changeBtn = el("btn-change-customer");
    if (changeBtn) {
      changeBtn.addEventListener("click", () => {
        const panel = el("customer-search-panel");
        panel.classList.toggle("hidden");
        if (!panel.classList.contains("hidden")) {
          const inp = el("customer-search-input");
          inp.focus();
          runCustomerSearch("");
        }
      });
    }

    const searchInp = el("customer-search-input");
    if (searchInp) {
      searchInp.addEventListener("input", () => {
        runCustomerSearch(searchInp.value.trim());
      });
    }

    // Live summary update on form input
    ["edit-amount", "edit-product", "edit-competitor", "edit-note", "edit-meeting-title", "edit-meeting-start"].forEach((id) => {
      const node = el(id);
      if (node) node.addEventListener("input", syncPlanEditsFromDom);
    });
    document.querySelectorAll("#edit-tasks-list input").forEach((inp) => {
      inp.addEventListener("input", syncPlanEditsFromDom);
    });

    // Generate call prep on plan card
    const prepBtn = el("btn-generate-prep");
    if (prepBtn) {
      prepBtn.addEventListener("click", async () => {
        const out = el("plan-prep-output");
        prepBtn.disabled = true;
        prepBtn.textContent = "Generating call prep...";
        try {
          const url = state.currentPlan.deal_id
            ? `/api/deals/${state.currentPlan.deal_id}/prep`
            : `/api/plans/${state.currentPlan.id}/prep`;
          const brief = await apiJson(url, { method: "POST" });
          out.innerHTML = renderPrepBriefHtml(brief);
          prepBtn.textContent = "Refresh call prep";
        } catch (err) {
          out.innerHTML = `<p class="card-subtitle">${escapeHtml(err.message)}</p>`;
          prepBtn.textContent = "Generate call prep";
        } finally {
          prepBtn.disabled = false;
        }
      });
    }

    // Cancel plan
    el("btn-cancel-plan").addEventListener("click", async () => {
      if (!state.currentPlan) return;
      try {
        await apiJson(`/api/plans/${state.currentPlan.id}/cancel`, { method: "POST" });
      } catch (_e) {
        // Ignore cancel failure and return cleanly to note screen
      }
      resetToNewNote();
    });

    // Confirm & write
    el("btn-confirm-plan").addEventListener("click", confirmCurrentPlan);
  }

  async function runCustomerSearch(q) {
    const box = el("customer-search-results");
    if (!box) return;
    try {
      const list = await apiJson(`/api/customers?q=${encodeURIComponent(q)}`);
      if (!list.length) {
        box.innerHTML = `<div class="card-subtitle">No matching customers found.</div>`;
        return;
      }
      box.innerHTML = list
        .slice(0, 6)
        .map(
          (c) => `
          <button type="button" class="candidate-option ${state.selectedCustomerId === c.id ? "selected" : ""}" data-pick-id="${c.id}" data-pick-name="${escapeHtml(c.name)}" data-pick-comp="${escapeHtml(c.company || "")}">
            <span><strong>${escapeHtml(c.name)}</strong> · ${escapeHtml(c.company || "")}</span>
            <span class="small-badge">${escapeHtml(c.city || "Pick")}</span>
          </button>
        `
        )
        .join("");
      box.querySelectorAll("[data-pick-id]").forEach((btn) => {
        btn.addEventListener("click", () => {
          selectCandidateCustomer(btn.dataset.pickId, btn.dataset.pickName, btn.dataset.pickComp);
          el("customer-search-panel").classList.add("hidden");
        });
      });
    } catch (_e) {
      box.innerHTML = "";
    }
  }

  async function confirmCurrentPlan() {
    if (!state.currentPlan) return;
    showAlert("");
    syncPlanEditsFromDom();

    const custBlock = state.currentPlan.customer || {};
    if (custBlock.needs_customer_choice && !state.selectedCustomerId) {
      showAlert("Please select which matching customer this note belongs to before confirming.");
      return;
    }

    const confirmBtn = el("btn-confirm-plan");
    confirmBtn.disabled = true;
    confirmBtn.textContent = "Writing to CRM...";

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
      renderReceiptCard(receipt, elapsedSec);
      const stats = await apiJson("/api/stats");
      renderStats(stats);
    } catch (err) {
      showAlert(err.message || "Could not confirm CRM write.");
      confirmBtn.disabled = false;
      confirmBtn.textContent = "Confirm & write";
    }
  }

  function renderReceiptCard(receipt, elapsedSec) {
    el("plan-card").classList.add("hidden");
    const box = el("receipt-card");
    box.classList.remove("hidden");

    const items = (receipt.written || [])
      .map((line) => `<li>${escapeHtml(line)}</li>`)
      .join("");

    box.innerHTML = `
      <span class="receipt-badge">CRM Updated</span>
      <h2 class="card-title">Confirmed &amp; written</h2>
      <ul class="receipt-list">${items}</ul>
      <div class="receipt-timing">Took ${escapeHtml(elapsedSec)} s · would take ~4 min to type</div>
      <div class="footer-actions">
        <button id="btn-view-deal" class="btn btn-primary" type="button">View deal</button>
        <button id="btn-new-note" class="btn btn-secondary" type="button">New note</button>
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
    showAlert("");
    el("note-textarea").value = "";
    el("plan-card").classList.add("hidden");
    el("receipt-card").classList.add("hidden");
    el("loading-card").classList.add("hidden");
    el("capture-card").classList.remove("hidden");
  }

  // --- Pipeline & Deal Detail ---
  async function loadDeals() {
    const container = el("deals-container");
    container.innerHTML = `<div class="card"><div class="card-subtitle">Loading pipeline...</div></div>`;
    try {
      const deals = await apiJson("/api/deals");
      state.deals = deals;
      renderDealsList();
    } catch (err) {
      container.innerHTML = `<div class="card"><div class="card-subtitle">${escapeHtml(err.message)}</div></div>`;
    }
  }

  function renderDealsList() {
    const container = el("deals-container");
    const filtered =
      state.tierFilter === "all"
        ? state.deals
        : state.deals.filter((d) => d.tier === state.tierFilter);

    if (!filtered.length) {
      container.innerHTML = `<div class="card"><div class="card-subtitle">No deals in Tier ${escapeHtml(state.tierFilter)}.</div></div>`;
      return;
    }

    container.innerHTML = filtered
      .map((d) => {
        const cust = d.customer || {};
        const pct = Math.round(Number(d.probability || 0) * 100);
        return `
          <button type="button" class="deal-card" data-deal-id="${d.id}">
            <div class="deal-card-top">
              <div>
                <div class="deal-company">${escapeHtml(cust.company || d.title || "Account")}</div>
                <div class="deal-sub">${escapeHtml(cust.name || "")} · ${escapeHtml(d.title || "")}</div>
              </div>
              <span class="tier-pill tier-${escapeHtml(d.tier)}">Tier ${escapeHtml(d.tier)} · ${pct}%</span>
            </div>
            <div class="prob-bar-track" style="margin:10px 0;">
              <div class="prob-bar-fill tier-${escapeHtml(d.tier)}" style="width:${pct}%"></div>
            </div>
            <div class="deal-meta-row">
              <span class="stage-pill">${escapeHtml(d.stage)}</span>
              <span class="deal-amount">${formatInr(d.amount)}</span>
            </div>
          </button>
        `;
      })
      .join("");

    container.querySelectorAll(".deal-card").forEach((card) => {
      card.addEventListener("click", () => {
        openDealDetail(Number(card.dataset.dealId));
      });
    });
  }

  async function openDealDetail(dealId) {
    el("pipeline-list-view").classList.add("hidden");
    const view = el("deal-detail-view");
    view.classList.remove("hidden");
    view.innerHTML = `<div class="card"><div class="card-subtitle">Loading deal #${escapeHtml(dealId)}...</div></div>`;

    try {
      const data = await apiJson(`/api/deals/${dealId}`);
      renderDealDetail(data);
    } catch (err) {
      view.innerHTML = `
        <div class="card">
          <p>${escapeHtml(err.message)}</p>
          <button id="btn-back-pipeline" class="btn btn-secondary" type="button">Back to pipeline</button>
        </div>
      `;
      el("btn-back-pipeline").addEventListener("click", () => switchScreen("pipeline"));
    }
  }

  function renderDealDetail(data) {
    const view = el("deal-detail-view");
    const deal = data.deal || data;
    const cust = data.customer || {};
    const pred = data.prediction || { probability: 0.5, tier: "B", drivers: [], similar: [], engine: "gbdt" };
    const pct = Math.round(Number(pred.probability || 0) * 100);

    const tasksHtml = (data.activities || []).length
      ? data.activities
          .map(
            (a) => `
            <div class="timeline-item">
              <strong>${escapeHtml(a.title)}</strong>
              <span class="small-badge">${escapeHtml(a.due_date ? "Due " + formatShortDate(a.due_date) : a.status)}</span>
            </div>
          `
          )
          .join("")
      : `<div class="card-subtitle">No open tasks yet.</div>`;

    const eventsHtml = (data.events || []).length
      ? data.events
          .map(
            (ev) => `
            <div class="timeline-item">
              <strong>${escapeHtml(ev.title)}</strong>
              <div class="timeline-meta">${escapeHtml(ev.start_at)} · Attendees: ${escapeHtml(ev.attendees || "-")}</div>
            </div>
          `
          )
          .join("")
      : `<div class="card-subtitle">No scheduled meetings.</div>`;

    const notesHtml = (data.notes || []).length
      ? data.notes
          .map(
            (n) => `
            <div class="timeline-item">
              <div class="timeline-meta">${escapeHtml(n.rep || "Rep")} · ${escapeHtml(formatShortDate(n.created_at))}</div>
              <div>${escapeHtml(n.body)}</div>
            </div>
          `
          )
          .join("")
      : `<div class="card-subtitle">No call notes logged yet.</div>`;

    view.innerHTML = `
      <div style="margin-bottom:12px;">
        <button id="btn-back-pipeline" class="btn btn-secondary" type="button">Back to pipeline</button>
      </div>

      <div class="card">
        <div class="deal-card-top">
          <div>
            <h1 class="card-title">${escapeHtml(cust.company || deal.title)} — ${escapeHtml(deal.title)}</h1>
            <p class="card-subtitle">${escapeHtml(cust.name || "")}${cust.title ? " (" + escapeHtml(cust.title) + ")" : ""}${cust.city ? " · " + escapeHtml(cust.city) : ""}</p>
          </div>
          <span class="stage-pill">${escapeHtml(deal.stage)}</span>
        </div>
        <div class="facts-grid" style="margin-bottom:0;">
          <div class="fact-box">
            <div class="fact-key">Deal Value</div>
            <div class="fact-val">${formatInr(deal.amount)}</div>
          </div>
          <div class="fact-box">
            <div class="fact-key">Touches</div>
            <div class="fact-val">${escapeHtml(deal.touches || 1)}</div>
          </div>
          <div class="fact-box">
            <div class="fact-key">Competitor</div>
            <div class="fact-val">${escapeHtml(deal.competitor || "None")}</div>
          </div>
          <div class="fact-box">
            <div class="fact-key">Next step</div>
            <div class="fact-val">${escapeHtml(deal.next_step || "-")}</div>
          </div>
        </div>
      </div>

      <div class="plan-grid">
        <div>
          <div class="card">
            <div class="plan-header-bar">
              <strong>Conversion Likelihood</strong>
              <button id="btn-rescore-deal" class="btn-ghost" type="button">Re-score</button>
            </div>
            <div class="prob-hero">
              <span class="prob-number">${pct}%</span>
              <div>
                <span class="tier-pill tier-${escapeHtml(pred.tier)}">Tier ${escapeHtml(pred.tier)}</span>
                <span class="small-badge">${escapeHtml(pred.engine || "gbdt")}</span>
              </div>
            </div>
            <div class="prob-bar-track">
              <div class="prob-bar-fill tier-${escapeHtml(pred.tier)}" style="width:${pct}%"></div>
            </div>
            <div>${renderDriversHtml(pred.drivers)}</div>
            ${renderSimilarHtml(pred.similar)}
          </div>

          <div class="card">
            <h2 class="card-title" style="font-size:1rem;">Notes Timeline</h2>
            ${notesHtml}
          </div>
        </div>

        <div>
          <div class="card">
            <div class="plan-header-bar">
              <strong>Next Call Prep</strong>
              <button id="btn-detail-prep" class="btn-ghost" type="button">${data.prep ? "Refresh brief" : "Generate call prep"}</button>
            </div>
            <div id="detail-prep-box">
              ${data.prep ? renderPrepBriefHtml(data.prep) : `<p class="card-subtitle">Generate tailored questions, offer, and objection counter before calling.</p>`}
            </div>
          </div>

          <div class="card">
            <h2 class="card-title" style="font-size:1rem;">Tasks &amp; Meetings</h2>
            <div class="field-label" style="margin-top:8px;">Open tasks</div>
            ${tasksHtml}
            <div class="field-label" style="margin-top:12px;">Meetings</div>
            ${eventsHtml}
          </div>

          <div class="card">
            <h2 class="card-title" style="font-size:1rem;">Customer Profile</h2>
            ${renderEnrichmentHtml(data.enrichment)}
          </div>
        </div>
      </div>
    `;

    el("btn-back-pipeline").addEventListener("click", () => switchScreen("pipeline"));

    el("btn-rescore-deal").addEventListener("click", async () => {
      const btn = el("btn-rescore-deal");
      btn.disabled = true;
      btn.textContent = "Scoring...";
      try {
        await apiJson(`/api/deals/${deal.id}/predict`, { method: "POST" });
        await openDealDetail(deal.id);
      } catch (err) {
        showAlert(err.message);
        btn.disabled = false;
        btn.textContent = "Re-score";
      }
    });

    el("btn-detail-prep").addEventListener("click", async () => {
      const btn = el("btn-detail-prep");
      const box = el("detail-prep-box");
      btn.disabled = true;
      btn.textContent = "Generating...";
      try {
        const brief = await apiJson(`/api/deals/${deal.id}/prep?refresh=true`, { method: "POST" });
        box.innerHTML = renderPrepBriefHtml(brief);
        btn.textContent = "Refresh brief";
      } catch (err) {
        box.innerHTML = `<p class="card-subtitle">${escapeHtml(err.message)}</p>`;
        btn.textContent = "Generate call prep";
      } finally {
        btn.disabled = false;
      }
    });
  }

  // --- Sales Coach Screen ---
  function defaultScheduleDateTime() {
    const d = new Date();
    d.setDate(d.getDate() + 1);
    const yyyy = d.getFullYear();
    const mm = String(d.getMonth() + 1).padStart(2, "0");
    const dd = String(d.getDate()).padStart(2, "0");
    return `${yyyy}-${mm}-${dd}T11:00`;
  }

  async function runCoachCustomerSearch(q) {
    const box = el("coach-customer-results");
    if (!box) return;
    try {
      const list = await apiJson(`/api/customers?q=${encodeURIComponent(q || "")}`);
      if (!list.length) {
        box.innerHTML = `<div class="card-subtitle">No matching customers found. Try another search or start a blank chat.</div>`;
        return;
      }
      box.innerHTML = list
        .slice(0, 6)
        .map(
          (c) => `
          <button type="button" class="candidate-option coach-cust-pick" data-cid="${c.id}">
            <span>
              <strong>${escapeHtml(c.name)}</strong> · ${escapeHtml(c.company || "")}
              <span style="display:block;font-size:0.78rem;color:var(--text-secondary);">
                ${escapeHtml((c.industry || "B2B").replace(/_/g, " "))}${c.city ? " · " + escapeHtml(c.city) : ""}${c.title ? " · " + escapeHtml(c.title) : ""}
              </span>
            </span>
            <span class="small-badge emerald">Coach</span>
          </button>
        `
        )
        .join("");

      box.querySelectorAll(".coach-cust-pick").forEach((btn) => {
        btn.addEventListener("click", () => {
          startCoachSession(Number(btn.dataset.cid));
        });
      });
    } catch (err) {
      box.innerHTML = `<div class="card-subtitle">${escapeHtml(err.message)}</div>`;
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
        .slice(0, 4)
        .map(
          (s) => `
          <button type="button" class="candidate-option coach-session-pick" data-sid="${escapeHtml(s.id)}">
            <span>
              <strong>${escapeHtml(s.customer_name || "Blank session")}</strong>${s.company ? " · " + escapeHtml(s.company) : ""}
              <span style="display:block;font-size:0.78rem;color:var(--text-secondary);">${escapeHtml(s.last_message || "")}</span>
            </span>
            <span class="small-badge">Resume</span>
          </button>
        `
        )
        .join("");
      box.querySelectorAll(".coach-session-pick").forEach((btn) => {
        btn.addEventListener("click", () => openCoachSession(btn.dataset.sid));
      });
    } catch (_err) {
      wrap.classList.add("hidden");
    }
  }

  async function openCoachSession(sessionId) {
    showAlert("");
    el("coach-picker-card").classList.add("hidden");
    el("coach-session-view").classList.add("hidden");
    el("coach-loading").classList.remove("hidden");
    try {
      const session = await apiJson(`/api/coach/${encodeURIComponent(sessionId)}`);
      state.coachSession = session;
      renderCoachSession(session);
    } catch (err) {
      el("coach-loading").classList.add("hidden");
      el("coach-picker-card").classList.remove("hidden");
      showAlert(err.message || "Could not load coach session.");
    }
  }

  async function startCoachSession(customerId) {
    showAlert("");
    el("coach-picker-card").classList.add("hidden");
    el("coach-session-view").classList.add("hidden");
    el("coach-loading").classList.remove("hidden");

    const repVal = (el("coach-rep-input") && el("coach-rep-input").value.trim()) || "Priya";
    if (el("rep-input")) el("rep-input").value = repVal;

    const payload = { rep: repVal };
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
      renderCoachSession(session);
    } catch (err) {
      el("coach-loading").classList.add("hidden");
      el("coach-picker-card").classList.remove("hidden");
      showAlert(err.message || "Could not start sales coach session.");
    }
  }

  function renderSlotsChecklistHtml(slots) {
    const s = slots || {};
    const items = [
      {
        label: "Decision maker",
        filled: s.decision_maker !== null && s.decision_maker !== undefined,
        val:
          s.decision_maker === true
            ? "Confirmed"
            : s.decision_maker === false
            ? "Not yet engaged"
            : "Unknown",
      },
      {
        label: "Budget",
        filled: Boolean(s.budget || s.amount),
        val: s.amount ? formatInr(s.amount) : s.budget || "Missing",
      },
      {
        label: "Timeline",
        filled: Boolean(s.timeline),
        val: s.timeline || "Missing",
      },
      {
        label: "Competitor",
        filled: Boolean(s.competitor),
        val: s.competitor || "Unknown",
      },
      {
        label: "Pain point",
        filled: Boolean(s.pain),
        val: s.pain || "Missing",
      },
      {
        label: "Next step",
        filled: Boolean(s.next_step),
        val: s.next_step || "Missing",
      },
    ];

    return `
      <div class="slots-checklist">
        ${items
          .map(
            (it) => `
            <div class="slot-item ${it.filled ? "filled" : ""}">
              <span class="slot-mark" aria-hidden="true">${it.filled ? "✓" : "○"}</span>
              <span class="slot-text">
                <span class="slot-name">${escapeHtml(it.label)}</span>
                <span class="slot-val">${escapeHtml(it.val)}</span>
              </span>
            </div>
          `
          )
          .join("")}
      </div>
    `;
  }

  function renderCoachSession(session, toastMsg) {
    el("coach-loading").classList.add("hidden");
    const view = el("coach-session-view");
    view.classList.remove("hidden");

    const cust = session.customer;
    const deal = session.deal;
    const slots = session.slots || {};
    const conv = session.conversion || { probability: 0.5, tier: "B", drivers: [], movement: 0 };
    const pct = Math.round(Number(conv.probability || 0) * 100);
    const mvPct = Math.round(Number(conv.movement || 0) * 100);
    const engineLabel = engineDisplayName(session.engine);
    const engineCls = session.engine === "local" || session.engine === "fallback" ? "amber" : "emerald";

    let movementHtml = "";
    if (mvPct > 0) {
      movementHtml = `<span class="movement-pill up">▲ +${mvPct}%</span>`;
    } else if (mvPct < 0) {
      movementHtml = `<span class="movement-pill down">▼ ${mvPct}%</span>`;
    }

    const headerTitle = cust
      ? `${escapeHtml(cust.name)} · ${escapeHtml(cust.company || "")}`
      : "Blank Coaching Session";
    const headerSub = cust
      ? `${escapeHtml((cust.industry || "B2B").replace(/_/g, " "))}${cust.city ? " · " + escapeHtml(cust.city) : ""}${cust.title ? " · " + escapeHtml(cust.title) : ""}`
      : "Tell the coach which customer or industry you are working on.";

    const stageLabel = slots.stage || (deal && deal.stage) || "discovery";
    const amtLabel = slots.amount || (deal && deal.amount);
    const compLabel = slots.competitor || (deal && deal.competitor);

    const bestTimeHtml = (session.best_time || []).length
      ? session.best_time
          .map(
            (w) => `
            <div class="timing-item">
              <div class="timing-window">${escapeHtml(w.window)}</div>
              <div class="timing-why">${escapeHtml(w.why)}</div>
            </div>
          `
          )
          .join("")
      : `<div class="card-subtitle">No timing windows available yet.</div>`;

    const proofHtml = (session.proof || []).length
      ? session.proof
          .map(
            (p) => `
            <div class="proof-chip">
              <div class="proof-head">
                <span>${escapeHtml(p.company)} · ${escapeHtml((p.industry || "").replace(/_/g, " "))}</span>
                <span class="small-badge">${escapeHtml(p.stage)}${p.amount ? " · " + formatInr(p.amount) : ""}</span>
              </div>
              <div class="proof-benefit">Clients like ${escapeHtml(p.company)} use Meera — ${escapeHtml(p.benefit)}</div>
            </div>
          `
          )
          .join("")
      : `<div class="card-subtitle">No peer proof points loaded yet.</div>`;

    const notesObj = session.notes || {};
    const tpHtml = (notesObj.talking_points || []).length
      ? `<ul class="prep-questions">${notesObj.talking_points.map((t) => `<li>${escapeHtml(t)}</li>`).join("")}</ul>`
      : `<div class="card-subtitle">Talking points will update as you chat.</div>`;

    const messagesHtml = (session.messages || [])
      .map(
        (m) => `
        <div class="chat-bubble ${m.role === "rep" ? "rep" : "coach"}">
          <div class="chat-role">${m.role === "rep" ? escapeHtml(session.rep || "Rep") : "Meera Coach"}</div>
          <div>${escapeHtml(m.content)}</div>
        </div>
      `
      )
      .join("");

    const sched = session.scheduled;
    const bookedHtml = sched
      ? `<div class="booked-banner">Booked: ${escapeHtml(sched.title || "Follow-up call")} · ${escapeHtml(sched.start || "")}${sched.attendees ? " · " + escapeHtml(sched.attendees) : ""}</div>`
      : "";

    const defaultStart = (sched && sched.start) || defaultScheduleDateTime();
    const defaultTitle = (sched && sched.title) || "Follow-up call";

    view.innerHTML = `
      <div class="coach-top-actions">
        <button id="btn-coach-switch" class="btn btn-secondary" type="button">Change customer</button>
        <div style="display:flex;gap:6px;flex-wrap:wrap;align-items:center;">
          <span class="small-badge ${engineCls}">Coach: ${escapeHtml(engineLabel)}</span>
          <span class="small-badge">Session ${escapeHtml(session.session_id)}</span>
        </div>
      </div>

      <!-- Session summary card -->
      <div class="card">
        <div class="deal-card-top">
          <div>
            <h1 class="card-title">${headerTitle}</h1>
            <p class="card-subtitle">${headerSub}</p>
          </div>
          <span class="stage-pill">${escapeHtml(stageLabel)}</span>
        </div>
        <div class="badge-row">
          <span class="small-badge emerald">Amount: ${amtLabel ? formatInr(amtLabel) : "Unspecified"}</span>
          <span class="small-badge ${compLabel && compLabel !== "none" ? "amber" : ""}">Competitor: ${escapeHtml(compLabel || "None noted")}</span>
          ${deal && deal.title ? `<span class="small-badge">${escapeHtml(deal.title)}</span>` : ""}
        </div>
      </div>

      <div class="plan-grid">
        <!-- Main column: Gaps + Chat + Schedule/Save -->
        <div>
          <!-- What you missed card -->
          <div class="card">
            <h2 class="card-title" style="font-size:1.02rem;margin-bottom:10px;">What you missed</h2>
            <div class="coach-missed-box ${session.next_question ? "" : "complete"}">
              <div class="coach-missed-label">${session.next_question ? "Next high-value question" : "Discovery checklist complete"}</div>
              <p class="coach-missed-q">${
                session.next_question
                  ? escapeHtml(session.next_question)
                  : "All core deal gaps are filled. Lock your call slot or save private notes below."
              }</p>
              ${
                session.next_question
                  ? `
                  <div class="coach-inline-reply">
                    <label for="coach-quick-reply" class="sr-only">Quick answer to coach question</label>
                    <input id="coach-quick-reply" type="text" placeholder="Type quick answer..." />
                    <button id="btn-coach-quick-send" class="btn btn-primary" type="button">Answer</button>
                  </div>
                `
                  : ""
              }
            </div>
            <div class="field-label">Deal context checklist</div>
            ${renderSlotsChecklistHtml(slots)}
          </div>

          <!-- Chat thread card -->
          <div class="card">
            <h2 class="card-title" style="font-size:1.02rem;margin-bottom:8px;">Coach chat</h2>
            <div id="coach-chat-thread" class="chat-thread">${messagesHtml}</div>
            <div id="coach-typing" class="typing-indicator hidden">Coach is thinking...</div>
            <div class="chat-compose">
              <label for="coach-chat-input" class="sr-only">Message your sales coach</label>
              <input id="coach-chat-input" type="text" placeholder="Share deal details, objections, budget, or timeline..." />
              <button id="btn-coach-send" class="btn btn-primary" type="button">Send</button>
            </div>
          </div>

          <!-- Schedule & Save note card -->
          <div class="card">
            <h2 class="card-title" style="font-size:1.02rem;margin-bottom:10px;">Schedule meeting &amp; save notes</h2>
            <div class="two-col-fields">
              <div>
                <label class="field-label" for="coach-sched-start">Date &amp; time</label>
                <input id="coach-sched-start" type="datetime-local" value="${escapeHtml(defaultStart.slice(0, 16))}" />
              </div>
              <div>
                <label class="field-label" for="coach-sched-title">Meeting title</label>
                <input id="coach-sched-title" type="text" value="${escapeHtml(defaultTitle)}" placeholder="Follow-up call" />
              </div>
            </div>
            <div class="footer-actions" style="margin-top:12px;">
              <button id="btn-coach-schedule" class="btn btn-primary" type="button">Schedule meeting</button>
              <button id="btn-coach-save-note" class="btn btn-secondary" type="button">Save private note</button>
            </div>
            ${bookedHtml}
            <div id="coach-toast" class="toast-inline ${toastMsg ? "" : "hidden"}">${escapeHtml(toastMsg || "")}</div>
          </div>
        </div>

        <!-- Side column: Conversion + Call timing + Proof + Talking points/private notes -->
        <div>
          <!-- Conversion meter -->
          <div class="card">
            <div class="plan-header-bar" style="margin-bottom:6px;">
              <strong>Can it convert?</strong>
              ${movementHtml}
            </div>
            <div class="prob-hero">
              <span class="prob-number">${pct}%</span>
              <div>
                <span class="tier-pill tier-${escapeHtml(conv.tier)}">Tier ${escapeHtml(conv.tier)}</span>
                <span class="small-badge">${escapeHtml(conv.engine || "gbdt")}</span>
              </div>
            </div>
            <div class="prob-bar-track">
              <div class="prob-bar-fill tier-${escapeHtml(conv.tier)}" style="width:${pct}%"></div>
            </div>
            <div class="field-label">Top drivers</div>
            <div>${renderDriversHtml(conv.drivers)}</div>
          </div>

          <!-- Call timing -->
          <div class="card">
            <h2 class="card-title" style="font-size:1.02rem;margin-bottom:10px;">Best time to call</h2>
            ${bestTimeHtml}
          </div>

          <!-- Proof points -->
          <div class="card">
            <h2 class="card-title" style="font-size:1.02rem;margin-bottom:10px;">Industry proof (Meera)</h2>
            ${proofHtml}
          </div>

          <!-- Talking points & private notes -->
          <details class="plan-section" open>
            <summary>
              <span>Talking points &amp; private notes</span>
              <span class="summary-chevron">v</span>
            </summary>
            <div class="section-body">
              ${
                notesObj.opening_line
                  ? `<div class="prep-block" style="margin-bottom:10px;"><strong>Opening line</strong><div>${escapeHtml(notesObj.opening_line)}</div></div>`
                  : ""
              }
              <div class="field-label">What to say</div>
              ${tpHtml}
              <div class="private-notes-box">
                <div class="private-label">Private — only visible to you</div>
                <div style="font-size:0.86rem;color:var(--text-main);">${escapeHtml(notesObj.private_notes || "Notes will populate as you discuss the deal.")}</div>
              </div>
            </div>
          </details>
        </div>
      </div>
    `;

    // Scroll chat thread to bottom
    const thread = el("coach-chat-thread");
    if (thread) thread.scrollTop = thread.scrollHeight;

    bindCoachSessionEvents();
  }

  function bindCoachSessionEvents() {
    el("btn-coach-switch").addEventListener("click", () => {
      showAlert("");
      el("coach-session-view").classList.add("hidden");
      el("coach-picker-card").classList.remove("hidden");
      loadCoachRecentSessions();
      runCoachCustomerSearch(el("coach-customer-search").value.trim());
    });

    const quickInp = el("coach-quick-reply");
    const quickBtn = el("btn-coach-quick-send");
    if (quickInp && quickBtn) {
      quickBtn.addEventListener("click", () => sendCoachReply(quickInp.value));
      quickInp.addEventListener("keydown", (ev) => {
        if (ev.key === "Enter") {
          ev.preventDefault();
          sendCoachReply(quickInp.value);
        }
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

    el("btn-coach-schedule").addEventListener("click", scheduleCoachMeeting);
    el("btn-coach-save-note").addEventListener("click", saveCoachPrivateNote);
  }

  async function sendCoachReply(rawText) {
    if (!state.coachSession || state.coachBusy) return;
    const message = (rawText || "").trim();
    if (!message) {
      showAlert("Type a reply to send to the coach.");
      return;
    }
    showAlert("");
    state.coachBusy = true;

    const typingEl = el("coach-typing");
    const sendBtn = el("btn-coach-send");
    const quickBtn = el("btn-coach-quick-send");
    if (typingEl) typingEl.classList.remove("hidden");
    if (sendBtn) sendBtn.disabled = true;
    if (quickBtn) quickBtn.disabled = true;

    try {
      const updated = await apiJson(`/api/coach/${encodeURIComponent(state.coachSession.session_id)}/reply`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ message }),
      });
      state.coachSession = updated;
      renderCoachSession(updated);
    } catch (err) {
      showAlert(err.message || "Could not send message to coach.");
      if (typingEl) typingEl.classList.add("hidden");
      if (sendBtn) sendBtn.disabled = false;
      if (quickBtn) quickBtn.disabled = false;
    } finally {
      state.coachBusy = false;
    }
  }

  async function scheduleCoachMeeting() {
    if (!state.coachSession) return;
    showAlert("");
    const startVal = (el("coach-sched-start") && el("coach-sched-start").value.trim()) || "";
    const titleVal = (el("coach-sched-title") && el("coach-sched-title").value.trim()) || "Follow-up call";
    if (!startVal) {
      showAlert("Pick a date and time before scheduling.");
      return;
    }
    const btn = el("btn-coach-schedule");
    btn.disabled = true;
    btn.textContent = "Scheduling...";
    try {
      const res = await apiJson(`/api/coach/${encodeURIComponent(state.coachSession.session_id)}/schedule`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ start: startVal, title: titleVal }),
      });
      state.coachSession = res.session;
      renderCoachSession(res.session, `Meeting scheduled: ${res.event.title} at ${res.event.start}`);
    } catch (err) {
      showAlert(err.message || "Could not schedule meeting.");
      btn.disabled = false;
      btn.textContent = "Schedule meeting";
    }
  }

  async function saveCoachPrivateNote() {
    if (!state.coachSession) return;
    showAlert("");
    const btn = el("btn-coach-save-note");
    btn.disabled = true;
    btn.textContent = "Saving...";
    try {
      const res = await apiJson(`/api/coach/${encodeURIComponent(state.coachSession.session_id)}/save-note`, {
        method: "POST",
      });
      state.coachSession = res.session;
      renderCoachSession(res.session, `Private note saved to CRM (Note #${res.note_id}).`);
      const stats = await apiJson("/api/stats");
      renderStats(stats);
    } catch (err) {
      showAlert(err.message || "Could not save private note.");
      btn.disabled = false;
      btn.textContent = "Save private note";
    }
  }

  // --- Wire top-level listeners ---
  function init() {
    el("nav-coach").addEventListener("click", () => switchScreen("coach"));
    el("nav-note").addEventListener("click", () => switchScreen("note"));
    el("nav-pipeline").addEventListener("click", () => switchScreen("pipeline"));
    el("btn-mic").addEventListener("click", toggleMic);
    el("btn-demo-note").addEventListener("click", () => {
      showAlert("");
      el("note-textarea").value = DEMO_NOTE;
      el("note-textarea").focus();
    });
    el("btn-submit-note").addEventListener("click", submitTypedNote);

    const coachSearch = el("coach-customer-search");
    if (coachSearch) {
      coachSearch.addEventListener("input", () => {
        runCoachCustomerSearch(coachSearch.value.trim());
      });
    }
    const blankBtn = el("btn-coach-blank");
    if (blankBtn) {
      blankBtn.addEventListener("click", () => startCoachSession(null));
    }

    document.querySelectorAll("#tier-filters .chip-btn").forEach((chip) => {
      chip.addEventListener("click", () => {
        document.querySelectorAll("#tier-filters .chip-btn").forEach((c) => c.classList.remove("active"));
        chip.classList.add("active");
        state.tierFilter = chip.dataset.tier;
        renderDealsList();
      });
    });

    loadHealthAndStats();
    runCoachCustomerSearch("");
    loadCoachRecentSessions();
  }

  document.addEventListener("DOMContentLoaded", init);
})();
