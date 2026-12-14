(() => {
  const SIDEBAR_PREF_KEY = "chip_sidebar_closed";
  const ACTIVE_SESSION_KEY = "chip_active_session_id";

  const SEND_ICON_SVG = `<svg width="16" height="16" viewBox="0 0 16 16" fill="none" aria-hidden="true"><path d="M8 13V3M8 3L3.5 7.5M8 3L12.5 7.5" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg>`;
  const STOP_ICON_SVG = `<svg width="14" height="14" viewBox="0 0 14 14" fill="none" aria-hidden="true"><rect x="3" y="3" width="8" height="8" rx="1.5" fill="currentColor"/></svg>`;

  const state = {
    sessionId: generateSessionId(),
    busy: false,
    abortController: null,
    activeCitations: [],
    sessions: [],
    catalog: [],
    sidebarAutoCollapsed: false,
  };

  const els = {
    body: document.body,
    libStats: document.getElementById("lib-stats"),
    sidebarToggleBtn: document.getElementById("sidebar-toggle-btn"),
    sidebarNewChatBtn: document.getElementById("sidebar-new-chat-btn"),
    sessionList: document.getElementById("session-list"),
    newChatBtn: document.getElementById("new-chat-btn"),
    messages: document.getElementById("messages"),
    form: document.getElementById("composer-form"),
    input: document.getElementById("query-input"),
    sendBtn: document.getElementById("send-btn"),
    starters: document.getElementById("starters"),
    sidePanel: document.getElementById("side-panel"),
    sideTitle: document.getElementById("side-title"),
    sideOpenNew: document.getElementById("side-open-new"),
    sideCloseBtn: document.getElementById("side-close-btn"),
    sideTabs: document.getElementById("side-tabs"),
    sideBody: document.getElementById("side-body"),
  };

  function generateSessionId() {
    if (window.crypto && typeof window.crypto.randomUUID === "function") {
      return window.crypto.randomUUID().replace(/-/g, "").slice(0, 12);
    }
    return "s" + Math.random().toString(36).slice(2, 12);
  }

  function escapeHtml(str) {
    return String(str || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function shortDocName(doc) {
    return String(doc || "")
      .replace(/\.pdf$/i, "")
      .replace(/_Datasheet$/i, "");
  }

  function normalizeDocFile(rawDoc) {
    const clean = String(rawDoc || "").trim();
    if (!clean) return "";
    return /\.pdf$/i.test(clean) ? clean : `${clean}.pdf`;
  }

  function makeLocalTitle(msg) {
    const clean = String(msg || "").replace(/\s+/g, " ").trim();
    if (!clean) return "新对话";
    return clean.length <= 24 ? clean : clean.slice(0, 24).trimEnd() + "…";
  }

  function setSavedActiveSession(sessionId) {
    try {
      if (sessionId) localStorage.setItem(ACTIVE_SESSION_KEY, sessionId);
      else localStorage.removeItem(ACTIVE_SESSION_KEY);
    } catch {
      // ignore
    }
  }

  function getSavedActiveSession() {
    try {
      return localStorage.getItem(ACTIVE_SESSION_KEY) || "";
    } catch {
      return "";
    }
  }

  function setSidebarClosed(closed, persist = true) {
    els.body.classList.toggle("sidebar-closed", Boolean(closed));
    if (persist) {
      state.sidebarAutoCollapsed = false;
      try {
        localStorage.setItem(SIDEBAR_PREF_KEY, closed ? "1" : "0");
      } catch {
        // ignore storage errors
      }
    }
  }

  function initSidebarState() {
    let closed = window.innerWidth <= 960;
    try {
      const saved = localStorage.getItem(SIDEBAR_PREF_KEY);
      if (saved === "1") closed = true;
      else if (saved === "0" && window.innerWidth > 960) closed = false;
    } catch {
      // ignore
    }
    setSidebarClosed(closed, false);
  }

  function setBusyState(busy) {
    state.busy = Boolean(busy);
    if (state.busy) {
      els.sendBtn.type = "button";
      els.sendBtn.classList.add("is-stop");
      els.sendBtn.innerHTML = STOP_ICON_SVG;
      els.sendBtn.title = "停止生成";
      els.sendBtn.setAttribute("aria-label", "停止生成");
      els.sendBtn.disabled = false;
    } else {
      state.abortController = null;
      els.sendBtn.type = "submit";
      els.sendBtn.classList.remove("is-stop");
      els.sendBtn.innerHTML = SEND_ICON_SVG;
      els.sendBtn.title = "发送";
      els.sendBtn.setAttribute("aria-label", "发送");
      els.sendBtn.disabled = false;
    }
  }

  function classifyDateBucket(isoStr) {
    if (!isoStr) return "更早";
    const dt = new Date(isoStr);
    if (Number.isNaN(dt.getTime())) return "更早";
    const now = new Date();
    const todayStart = new Date(now.getFullYear(), now.getMonth(), now.getDate());
    const itemDay = new Date(dt.getFullYear(), dt.getMonth(), dt.getDate());
    const diffDays = Math.round((todayStart - itemDay) / 86400000);
    if (diffDays <= 0) return "今天";
    if (diffDays === 1) return "昨天";
    return "更早";
  }

  function renderSessionList() {
    els.sessionList.innerHTML = "";
    if (!state.sessions.length) {
      els.sessionList.innerHTML = `<div class="session-empty">暂无历史对话</div>`;
      return;
    }

    const groups = { 今天: [], 昨天: [], 更早: [] };
    state.sessions.forEach((s) => {
      const bucket = classifyDateBucket(s.updated_at);
      groups[bucket].push(s);
    });

    ["今天", "昨天", "更早"].forEach((label) => {
      const items = groups[label];
      if (!items.length) return;
      const gLabel = document.createElement("div");
      gLabel.className = "session-group-label";
      gLabel.textContent = label;
      els.sessionList.appendChild(gLabel);

      items.forEach((item) => {
        const row = document.createElement("div");
        row.className = "session-item" + (item.session_id === state.sessionId ? " active" : "");
        row.dataset.sessionId = item.session_id;
        row.title = item.title || "未命名对话";

        const titleEl = document.createElement("span");
        titleEl.className = "session-title";
        titleEl.textContent = item.title || "未命名对话";

        const delBtn = document.createElement("button");
        delBtn.type = "button";
        delBtn.className = "session-del-btn";
        delBtn.title = "删除该对话";
        delBtn.setAttribute("aria-label", "删除该对话");
        delBtn.textContent = "✕";

        let resetTimer = null;
        delBtn.addEventListener("click", (e) => {
          e.stopPropagation();
          if (state.busy) return;
          if (!delBtn.classList.contains("confirming")) {
            delBtn.classList.add("confirming");
            delBtn.textContent = "确认";
            delBtn.title = "再次点击确认删除";
            clearTimeout(resetTimer);
            resetTimer = setTimeout(() => {
              delBtn.classList.remove("confirming");
              delBtn.textContent = "✕";
              delBtn.title = "删除该对话";
            }, 3000);
            return;
          }
          clearTimeout(resetTimer);
          deleteSession(item.session_id);
        });

        row.appendChild(titleEl);
        row.appendChild(delBtn);
        row.addEventListener("click", () => openSession(item.session_id));
        els.sessionList.appendChild(row);
      });
    });
  }

  async function refreshSessions() {
    try {
      const res = await fetch("/api/sessions");
      if (!res.ok) return;
      const data = await res.json();
      state.sessions = Array.isArray(data.sessions) ? data.sessions : [];
      renderSessionList();
    } catch {
      // ignore
    }
  }

  function upsertLocalSession(sessionSummary) {
    if (!sessionSummary || !sessionSummary.session_id) return;
    const filtered = state.sessions.filter((s) => s.session_id !== sessionSummary.session_id);
    state.sessions = [sessionSummary, ...filtered];
    renderSessionList();
  }

  function removeLocalSession(sessionId) {
    state.sessions = state.sessions.filter((s) => s.session_id !== sessionId);
    renderSessionList();
  }

  function startNewChat() {
    if (state.busy) return;
    state.sessionId = generateSessionId();
    state.activeCitations = [];
    setSavedActiveSession("");
    showFollowupPoint({});
    els.messages.innerHTML = "";
    els.body.classList.add("is-empty");
    closeSidePanel();
    renderSessionList();
    els.input.focus();
  }

  async function openSession(sessionId) {
    if (state.busy || !sessionId) return;
    try {
      const res = await fetch(`/api/sessions/${encodeURIComponent(sessionId)}`);
      if (!res.ok) return;
      const th = await res.json();
      state.sessionId = th.session_id || sessionId;
      setSavedActiveSession(state.sessionId);
      els.messages.innerHTML = "";
      closeSidePanel();

      showFollowupPoint({});
      const turns = Array.isArray(th.turns) ? th.turns : [];
      if (!turns.length) {
        els.body.classList.add("is-empty");
      } else {
        els.body.classList.remove("is-empty");
        let lastCites = [];
        turns.forEach((turn) => {
          const userTurn = document.createElement("div");
          userTurn.className = "turn-user";
          userTurn.innerHTML = `<div class="user-bubble">${escapeHtml(turn.user || "")}</div>`;
          els.messages.appendChild(userTurn);

          const doneEvt = turn.done || {};
          const botTurn = buildAssistantTurnElement(doneEvt);
          els.messages.appendChild(botTurn);
          if (Array.isArray(doneEvt.citations) && doneEvt.citations.length) {
            lastCites = doneEvt.citations;
          }
        });
        state.activeCitations = lastCites;
        scrollToBottom(true);
      }
      renderSessionList();
      if (window.innerWidth <= 960) {
        setSidebarClosed(true, false);
      }
    } catch {
      // ignore
    }
  }

  async function deleteSession(sessionId) {
    if (state.busy || !sessionId) return;
    try {
      const res = await fetch(`/api/sessions/${encodeURIComponent(sessionId)}`, { method: "DELETE" });
      if (!res.ok && res.status !== 404) return;
      state.sessions = state.sessions.filter((s) => s.session_id !== sessionId);
      if (state.sessionId === sessionId) {
        startNewChat();
      } else {
        renderSessionList();
      }
    } catch {
      // ignore
    }
  }

  const CITE_RE = /\[([A-Za-z0-9_.-]+(?:_Datasheet(?:\.pdf)?)?)\s*[,，]\s*([^\]]+)\]/g;
  const PAGE_TOKEN_RE = /P\.?\s*(\d+)(?:\s*[-–~]\s*(?:P\.?\s*)?(\d+))?/gi;

  function renderCitationsInline(escapedText) {
    return escapedText.replace(CITE_RE, (full, rawDoc, pagesPart) => {
      if (/^(文件名|文档名|Doc|Document|filename|source_file)$/i.test(rawDoc)) {
        return full;
      }
      const docFile = normalizeDocFile(rawDoc);
      const shortName = shortDocName(docFile);
      const pills = [];
      let match;
      PAGE_TOKEN_RE.lastIndex = 0;
      while ((match = PAGE_TOKEN_RE.exec(pagesPart)) !== null) {
        const p0 = parseInt(match[1], 10);
        const p1 = match[2] ? parseInt(match[2], 10) : p0;
        if (!Number.isFinite(p0) || p0 < 1) continue;
        const pageLabel = p1 > p0 ? `P.${p0}-${p1}` : `P.${p0}`;
        pills.push(
          `<button type="button" class="cite-pill" data-doc="${escapeHtml(docFile)}" data-page="${p0}" title="查看 ${escapeHtml(docFile)} 第 ${p0} 页">${escapeHtml(shortName)} · ${pageLabel}</button>`
        );
      }
      return pills.length ? pills.join(" ") : full;
    });
  }

  function renderInline(raw) {
    const codeTokens = [];
    let text = escapeHtml(raw);
    text = text.replace(/`([^`\n]+)`/g, (_, code) => {
      const idx = codeTokens.length;
      codeTokens.push(`<code>${code}</code>`);
      return `\u0000CODE${idx}\u0000`;
    });
    text = renderCitationsInline(text);
    text = text.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
    text = text.replace(/(^|[^*])\*([^*\n]+)\*/g, "$1<em>$2</em>");
    text = text.replace(/\u0000CODE(\d+)\u0000/g, (_, i) => codeTokens[Number(i)]);
    return text;
  }

  function splitTableRow(line) {
    let s = line.trim();
    if (s.startsWith("|")) s = s.slice(1);
    if (s.endsWith("|")) s = s.slice(0, -1);
    return s.split("|").map((c) => c.trim());
  }

  function isTableSep(line) {
    const s = line.trim();
    return /^\|?[\s:-]+\|[\s|:-]*$/.test(s) && s.includes("-");
  }

  function renderMarkdown(md) {
    const lines = String(md || "").replace(/\r\n/g, "\n").split("\n");
    const out = [];
    let i = 0;

    while (i < lines.length) {
      const line = lines[i];
      const trimmed = line.trim();

      if (!trimmed) {
        i += 1;
        continue;
      }

      if (trimmed.startsWith("```")) {
        const buf = [];
        i += 1;
        while (i < lines.length && !lines[i].trim().startsWith("```")) {
          buf.push(escapeHtml(lines[i]));
          i += 1;
        }
        i += 1;
        out.push(`<pre><code>${buf.join("\n")}</code></pre>`);
        continue;
      }

      if (/^([-*_]){3,}$/.test(trimmed)) {
        i += 1;
        continue;
      }

      const hMatch = trimmed.match(/^(#{1,4})\s+(.+)$/);
      if (hMatch) {
        const level = Math.min(4, Math.max(2, hMatch[1].length));
        out.push(`<h${level}>${renderInline(hMatch[2])}</h${level}>`);
        i += 1;
        continue;
      }

      if (line.includes("|") && i + 1 < lines.length && isTableSep(lines[i + 1])) {
        const headers = splitTableRow(line);
        i += 2;
        const rows = [];
        while (i < lines.length && lines[i].trim() && lines[i].includes("|")) {
          rows.push(splitTableRow(lines[i]));
          i += 1;
        }
        const thead = `<thead><tr>${headers.map((h) => `<th>${renderInline(h)}</th>`).join("")}</tr></thead>`;
        const tbody = `<tbody>${rows
          .map((r) => `<tr>${headers.map((_, idx) => `<td>${renderInline(r[idx] || "")}</td>`).join("")}</tr>`)
          .join("")}</tbody>`;
        out.push(`<div class="table-wrap"><table>${thead}${tbody}</table></div>`);
        continue;
      }

      if (trimmed.startsWith(">")) {
        const bq = [];
        while (i < lines.length && lines[i].trim().startsWith(">")) {
          bq.push(lines[i].trim().replace(/^>\s?/, ""));
          i += 1;
        }
        out.push(`<blockquote>${bq.map((l) => renderInline(l)).join("<br/>")}</blockquote>`);
        continue;
      }

      if (/^[-*+]\s+/.test(trimmed)) {
        const items = [];
        while (i < lines.length && /^\s*[-*+]\s+/.test(lines[i])) {
          items.push(lines[i].replace(/^\s*[-*+]\s+/, ""));
          i += 1;
        }
        out.push(`<ul>${items.map((it) => `<li>${renderInline(it)}</li>`).join("")}</ul>`);
        continue;
      }

      if (/^\d+\.\s+/.test(trimmed)) {
        const items = [];
        while (i < lines.length && /^\s*\d+\.\s+/.test(lines[i])) {
          items.push(lines[i].replace(/^\s*\d+\.\s+/, ""));
          i += 1;
        }
        out.push(`<ol>${items.map((it) => `<li>${renderInline(it)}</li>`).join("")}</ol>`);
        continue;
      }

      const para = [];
      while (
        i < lines.length &&
        lines[i].trim() &&
        !lines[i].trim().startsWith("```") &&
        !/^(#{1,4})\s+/.test(lines[i].trim()) &&
        !/^[-*+]\s+/.test(lines[i].trim()) &&
        !/^\d+\.\s+/.test(lines[i].trim()) &&
        !lines[i].trim().startsWith(">") &&
        !(lines[i].includes("|") && i + 1 < lines.length && isTableSep(lines[i + 1]))
      ) {
        para.push(lines[i].trim());
        i += 1;
      }
      out.push(`<p>${para.map((l) => renderInline(l)).join("<br/>")}</p>`);
    }

    return out.join("");
  }

  function autoResizeInput() {
    els.input.style.height = "auto";
    els.input.style.height = Math.min(els.input.scrollHeight, 160) + "px";
  }

  function isNearBottom() {
    return els.messages.scrollHeight - els.messages.scrollTop - els.messages.clientHeight < 90;
  }

  function scrollToBottom(force = false) {
    if (force || isNearBottom()) {
      els.messages.scrollTop = els.messages.scrollHeight;
    }
  }

  function closeSidePanel() {
    els.sidePanel.classList.remove("open");
    els.sidePanel.setAttribute("aria-hidden", "true");
    els.sideBody.innerHTML = "";
    els.sideTabs.hidden = true;
    els.sideTabs.innerHTML = "";
    if (state.sidebarAutoCollapsed && window.innerWidth > 960) {
      state.sidebarAutoCollapsed = false;
      setSidebarClosed(false, false);
    }
  }

  function maybeCollapseSidebarForPanel() {
    if (window.innerWidth < 1360 && !els.body.classList.contains("sidebar-closed")) {
      state.sidebarAutoCollapsed = true;
      setSidebarClosed(true, false);
    }
  }

  function openPdfPanel(docFile, page, turnCitations) {
    const cleanDoc = normalizeDocFile(docFile);
    const pg = Math.max(1, parseInt(page, 10) || 1);
    const url = `/api/pdf/${encodeURIComponent(cleanDoc)}?p=${pg}#page=${pg}&view=FitH`;

    maybeCollapseSidebarForPanel();
    els.sideTitle.textContent = `${cleanDoc} · 第 ${pg} 页`;
    els.sideOpenNew.href = url;
    els.sideOpenNew.hidden = false;

    const list = Array.isArray(turnCitations) && turnCitations.length ? turnCitations : state.activeCitations;
    if (list && list.length > 1) {
      els.sideTabs.hidden = false;
      els.sideTabs.innerHTML = list
        .map((c) => {
          const isAct = c.doc === cleanDoc && Number(c.page) === pg;
          return `<button type="button" class="side-tab${isAct ? " active" : ""}" data-doc="${escapeHtml(c.doc)}" data-page="${c.page}">${escapeHtml(c.short_doc)} · P.${c.page}</button>`;
        })
        .join("");
    } else {
      els.sideTabs.hidden = true;
      els.sideTabs.innerHTML = "";
    }

    els.sideBody.innerHTML = "";
    const iframe = document.createElement("iframe");
    iframe.className = "pdf-frame";
    iframe.src = url;
    iframe.title = `${cleanDoc} 第 ${pg} 页`;
    els.sideBody.appendChild(iframe);

    els.sidePanel.classList.add("open");
    els.sidePanel.setAttribute("aria-hidden", "false");
  }

  function formatRange(row) {
    const bits = [];
    if (row.min_raw !== null && row.min_raw !== undefined) bits.push(`Min ${row.min_raw}`);
    if (row.typ_raw !== null && row.typ_raw !== undefined) bits.push(`Typ ${row.typ_raw}`);
    if (row.max_raw !== null && row.max_raw !== undefined) bits.push(`Max ${row.max_raw}`);
    const unit = row.raw_unit ? ` ${row.raw_unit}` : "";
    return (bits.join(" / ") + unit).trim() || "-";
  }

  function openSafetyPanel(safetyCard) {
    maybeCollapseSidebarForPanel();
    els.sideTitle.textContent = "绝对最大额定值红线（ABSOLUTE_MAX_RATING）";
    els.sideOpenNew.hidden = true;
    els.sideTabs.hidden = true;
    els.sideTabs.innerHTML = "";

    const rowsHtml = (safetyCard || [])
      .map(
        (r) => `
        <tr>
          <td>${escapeHtml(shortDocName(r.doc_id || ""))}</td>
          <td>${escapeHtml(r.scope_value || "-")}</td>
          <td>${escapeHtml(r.param_symbol || r.param_name_std || "-")}</td>
          <td>${escapeHtml(formatRange(r))}</td>
          <td><button type="button" class="cite-pill" data-doc="${escapeHtml(normalizeDocFile(r.doc_id || ""))}" data-page="${escapeHtml(r.source_page || 1)}">P.${escapeHtml(r.source_page || "-")}</button></td>
        </tr>`
      )
      .join("");

    els.sideBody.innerHTML = `
      <div class="safety-drawer">
        <p class="safety-note">以下参数为器件物理耐受红线，超出可能导致永久损坏，严禁当作长期推荐工作条件使用。</p>
        <table class="safety-table">
          <thead>
            <tr><th>器件</th><th>范围</th><th>参数</th><th>极限值</th><th>原页</th></tr>
          </thead>
          <tbody>${rowsHtml}</tbody>
        </table>
      </div>
    `;

    els.sidePanel.classList.add("open");
    els.sidePanel.setAttribute("aria-hidden", "false");
  }

  function openCatalogPanel() {
    maybeCollapseSidebarForPanel();
    els.sideTitle.textContent = `可查芯片手册目录（${state.catalog.length} 份）`;
    els.sideOpenNew.hidden = true;
    els.sideTabs.hidden = true;
    els.sideTabs.innerHTML = "";

    if (!state.catalog.length) {
      els.sideBody.innerHTML = `<div class="catalog-drawer"><p class="muted-note">当前暂无可见芯片手册。</p></div>`;
    } else {
      const wrap = document.createElement("div");
      wrap.className = "catalog-drawer";
      const intro = document.createElement("p");
      intro.className = "catalog-intro";
      intro.textContent = "点击任意芯片可预览原版 PDF，或直接带入提问框查询规格。";
      wrap.appendChild(intro);

      state.catalog.forEach((item) => {
        const card = document.createElement("div");
        card.className = "catalog-card";

        const pkgTags = (item.packages || [])
          .map((p) => `<span class="catalog-tag">${escapeHtml(p)}</span>`)
          .join("");
        const sampleText = (item.sample_mpns || []).join(" · ");

        card.innerHTML = `
          <div class="catalog-card-top">
            <span class="catalog-name">${escapeHtml(item.short_doc || item.doc_id)}</span>
            <span class="catalog-cat">${escapeHtml(item.category)} · ${item.variant_count} 料号 · ${item.total_pages} 页</span>
          </div>
          <div class="catalog-meta">${pkgTags}</div>
          ${sampleText ? `<div class="catalog-mpns">${escapeHtml(sampleText)}</div>` : ""}
          <div class="catalog-actions">
            <button type="button" class="catalog-btn" data-action="pdf">查看手册</button>
            <button type="button" class="catalog-btn primary" data-action="ask">快捷提问</button>
          </div>
        `;

        card.querySelector('[data-action="pdf"]').addEventListener("click", () => {
          openPdfPanel(item.filename, 1, []);
        });
        card.querySelector('[data-action="ask"]').addEventListener("click", () => {
          els.input.value = `${item.family_name || item.short_doc} 的核心电气规格、封装选项与引脚定义是什么？`;
          autoResizeInput();
          els.input.focus();
        });
        wrap.appendChild(card);
      });

      els.sideBody.innerHTML = "";
      els.sideBody.appendChild(wrap);
    }

    els.sidePanel.classList.add("open");
    els.sidePanel.setAttribute("aria-hidden", "false");
  }

  function renderTraceDetails(data) {
    const verifier = data.verifier || {};
    const passed = verifier.passed === true;
    const elapsed = Number(data.elapsed_sec || 0).toFixed(1);
    const route = String(data.route || "hybrid").toUpperCase();
    const warnings = Array.isArray(verifier.warnings) ? verifier.warnings : [];
    const sql = String(data.sql || "").trim();

    const status = data.evidence_status || (verifier.passed === false ? "有待核对项" :
      passed ? "未记录原表依据" : "无核验记录");
    const label = escapeHtml(status) + " · " + elapsed + "s ▾";
    const evidence = (data.row_evidence || []).map(row => "<li>" + escapeHtml(row) + "</li>").join("");
    const warnHtml = warnings.length
      ? `<ul class="trace-warn-list">${warnings.map((w) => `<li>${escapeHtml(w)}</li>`).join("")}</ul>`
      : "";
    const sqlHtml = sql ? `<pre>${escapeHtml(sql)}</pre>` : "";

    return `
      <details class="trace-details${passed ? "" : " is-warn"}">
        <summary>${label}</summary>
        <div class="trace-panel">
          <div>路由：<code>${escapeHtml(route)}</code></div>
          ${evidence ? "<ul>" + evidence + "</ul>" : ""}
          ${warnHtml}
          ${sqlHtml}
        </div>
      </details>
    `;
  }

  async function submitFeedback(traceId, rating, upBtn, downBtn) {
    if (!traceId) return;
    upBtn.classList.toggle("is-active", rating === "up");
    downBtn.classList.toggle("is-active", rating === "down");
    try {
      await fetch("/api/feedback", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ trace_id: traceId, rating, note: "" }),
      });
    } catch {
      // ignore network error
    }
  }

  function showFollowupPoint(evt) {
    const point = document.getElementById("followup-point");
    point.hidden = !evt.budget_point;
    point.textContent = evt.budget_point ? "上轮工况 · " + evt.budget_point : "";
    if (evt.budget_changes?.length) {
      const changes = document.createElement("strong");
      changes.textContent = evt.budget_changes.join("，");
      point.append("　", changes);
    }
  }

  function attachValueEvidence(body, evt) {
    const rows = evt.budget_rows || [];
    for (const tr of body.querySelectorAll("tbody tr")) {
      const cells = tr.cells;
      if (cells.length === 6 && evt.psrr_source_rows?.length) {
        const source = cells[5].querySelector(".cite-pill");
        const prefix = "| " + Array.from(cells).slice(0, 5).map(cell => cell.textContent.trim()).join(" | ") + " | ";
        if (source && evt.psrr_source_rows.some(line => line.startsWith(prefix))) {
          const valueLink = source.cloneNode(false);
          valueLink.textContent = cells[3].textContent;
          valueLink.title = "核对 " + cells[0].textContent + " " + cells[1].textContent + " " + cells[2].textContent + " 的 Typ 列";
          cells[3].replaceChildren(valueLink);
        }
      }
      const row = rows.find(item => item.symbol === cells[0]?.textContent.trim());
      if (!row || cells.length !== 4) continue;
      for (const [index, key, column] of [[1, "typ_raw", "Typ"], [2, "max_raw", "Max"]]) {
        if (row[key] == null || Number(cells[index].textContent) !== row[key]) continue;
        const details = document.createElement("details");
        details.className = "cell-proof";
        const summary = document.createElement("summary");
        summary.textContent = cells[index].textContent;
        summary.setAttribute("aria-label", row.symbol + " " + column + " " + summary.textContent + " mA，查看依据");
        const note = document.createElement("div");
        note.textContent = [row.matched ? "已匹配原表列" : "仅定位原页", evt.budget_point,
          row.symbol + " · " + column, row.voltage, row.temperature,
          column === "Typ" ? row.typical_at : ""].filter(Boolean).join(" · ");
        const source = document.createElement("button");
        source.type = "button";
        source.className = "side-link";
        source.textContent = "查看原页 P." + row.page;
        source.addEventListener("click", () => openPdfPanel(normalizeDocFile(row.doc), row.page, evt.citations || []));
        details.append(summary, note, source);
        cells[index].replaceChildren(details);
      }
    }
  }

  function populateAssistantTurn(botTurn, statusRow, answerBody, actionRow, evt) {
    statusRow.innerHTML = renderTraceDetails(evt);
    answerBody.innerHTML = renderMarkdown(evt.answer || "");
    attachValueEvidence(answerBody, evt);
    showFollowupPoint(evt);
    const turnCitations = Array.isArray(evt.citations) ? evt.citations : [];
    botTurn._citations = turnCitations;

    actionRow.innerHTML = "";
    if (evt.show_safety && Array.isArray(evt.safety_card) && evt.safety_card.length) {
      const sBtn = document.createElement("button");
      sBtn.type = "button";
      sBtn.className = "safety-pill";
      sBtn.textContent = "⚠️ 查看绝对最大额定值红线";
      sBtn.addEventListener("click", () => openSafetyPanel(evt.safety_card));
      actionRow.appendChild(sBtn);
    }

    const copyBtn = document.createElement("button");
    copyBtn.type = "button";
    copyBtn.className = "micro-btn";
    copyBtn.textContent = "复制";
    copyBtn.addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText(evt.answer || "");
        copyBtn.textContent = "已复制";
        setTimeout(() => (copyBtn.textContent = "复制"), 1400);
      } catch {
        copyBtn.textContent = "复制失败";
      }
    });
    actionRow.appendChild(copyBtn);

    if (evt.has_brief && evt.trace_id && evt.verifier?.passed === true) {
      const briefLink = document.createElement("a");
      briefLink.className = "micro-btn";
      briefLink.href = `/api/brief/${encodeURIComponent(evt.trace_id)}`;
      briefLink.textContent = "导出简报";
      actionRow.appendChild(briefLink);
    }

    if (evt.trace_id) {
      const upBtn = document.createElement("button");
      upBtn.type = "button";
      upBtn.className = "micro-btn";
      upBtn.title = "回答准确有帮助";
      upBtn.textContent = "👍";

      const downBtn = document.createElement("button");
      downBtn.type = "button";
      downBtn.className = "micro-btn is-down";
      downBtn.title = "回答有误或需改进";
      downBtn.textContent = "👎";

      upBtn.addEventListener("click", () => submitFeedback(evt.trace_id, "up", upBtn, downBtn));
      downBtn.addEventListener("click", () => submitFeedback(evt.trace_id, "down", upBtn, downBtn));
      actionRow.appendChild(upBtn);
      actionRow.appendChild(downBtn);
    }
  }

  function buildAssistantTurnElement(evt) {
    const botTurn = document.createElement("div");
    botTurn.className = "turn-assistant";
    const statusRow = document.createElement("div");
    statusRow.className = "status-row";
    const answerBody = document.createElement("div");
    answerBody.className = "answer-body";
    const actionRow = document.createElement("div");
    actionRow.className = "action-row";

    botTurn.appendChild(statusRow);
    botTurn.appendChild(answerBody);
    botTurn.appendChild(actionRow);
    populateAssistantTurn(botTurn, statusRow, answerBody, actionRow, evt);
    return botTurn;
  }

  async function sendQuery(text) {
    const query = String(text || "").trim();
    if (!query || state.busy) return;

    const controller = new AbortController();
    state.abortController = controller;
    setBusyState(true);
    els.body.classList.remove("is-empty");
    els.input.value = "";
    autoResizeInput();

    const existedBefore = state.sessions.some((s) => s.session_id === state.sessionId);
    if (!existedBefore) {
      upsertLocalSession({
        session_id: state.sessionId,
        title: makeLocalTitle(query),
        updated_at: new Date().toISOString(),
        turn_count: 1,
      });
    }

    const userTurn = document.createElement("div");
    userTurn.className = "turn-user";
    userTurn.innerHTML = `<div class="user-bubble">${escapeHtml(query)}</div>`;
    els.messages.appendChild(userTurn);

    const botTurn = document.createElement("div");
    botTurn.className = "turn-assistant";
    const statusRow = document.createElement("div");
    statusRow.className = "status-row";
    statusRow.innerHTML = `<span class="status-live"><span class="pulse-dot"></span><span class="status-text">正在解析型号与工况…</span></span>`;
    const answerBody = document.createElement("div");
    answerBody.className = "answer-body";
    const actionRow = document.createElement("div");
    actionRow.className = "action-row";

    botTurn.appendChild(statusRow);
    botTurn.appendChild(answerBody);
    botTurn.appendChild(actionRow);
    els.messages.appendChild(botTurn);
    scrollToBottom(true);

    let completed = false;
    let lastDeltaText = "";

    try {
      const resp = await fetch("/api/chat/stream", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        signal: controller.signal,
        body: JSON.stringify({
          message: query,
          session_id: state.sessionId,
          role: "guest",
        }),
      });

      if (!resp.ok || !resp.body) {
        throw new Error(`HTTP ${resp.status}`);
      }

      const reader = resp.body.getReader();
      const decoder = new TextDecoder("utf-8");
      let buffer = "";

      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const chunks = buffer.split("\n\n");
        buffer = chunks.pop() || "";

        for (const chunk of chunks) {
          const line = chunk.split("\n").find((l) => l.startsWith("data:"));
          if (!line) continue;
          const payloadStr = line.slice(5).trim();
          if (!payloadStr) continue;

          let evt;
          try {
            evt = JSON.parse(payloadStr);
          } catch {
            continue;
          }

          if (evt.type === "stage") {
            const st = statusRow.querySelector(".status-text");
            if (st) st.textContent = `${evt.stage}…`;
          } else if (evt.type === "delta") {
            const shouldStick = isNearBottom();
            lastDeltaText = evt.text || "";
            answerBody.innerHTML = renderMarkdown(lastDeltaText);
            if (shouldStick) scrollToBottom(true);
          } else if (evt.type === "error") {
            statusRow.innerHTML = "";
            answerBody.innerHTML = `<p class="error-text">${escapeHtml(evt.message || "请求失败")}</p>`;
          } else if (evt.type === "done") {
            const shouldStick = isNearBottom();
            completed = true;
            populateAssistantTurn(botTurn, statusRow, answerBody, actionRow, evt);
            state.activeCitations = Array.isArray(evt.citations) ? evt.citations : [];
            setSavedActiveSession(state.sessionId);
            if (evt.session) {
              upsertLocalSession(evt.session);
            } else {
              refreshSessions();
            }
            if (shouldStick) scrollToBottom(true);
          }
        }
      }
      if (!completed && !existedBefore) {
        removeLocalSession(state.sessionId);
      }
    } catch (err) {
      if (!existedBefore && !completed) {
        removeLocalSession(state.sessionId);
      }
      if (err && err.name === "AbortError") {
        statusRow.innerHTML = `<span class="muted-note">已停止生成</span>`;
        if (!lastDeltaText) {
          answerBody.innerHTML = `<p class="muted-note">本次请求已取消。</p>`;
        }
      } else {
        statusRow.innerHTML = "";
        answerBody.innerHTML = `<p class="error-text">连接失败：${escapeHtml(err && err.message ? err.message : String(err))}</p>`;
      }
    } finally {
      setBusyState(false);
      els.input.focus();
    }
  }

  document.addEventListener("click", (e) => {
    const pill = e.target.closest(".cite-pill");
    if (pill) {
      const doc = pill.getAttribute("data-doc");
      const page = pill.getAttribute("data-page");
      const turnEl = pill.closest(".turn-assistant");
      const list = turnEl && turnEl._citations ? turnEl._citations : state.activeCitations;
      if (doc) openPdfPanel(doc, page, list);
      return;
    }

    const tab = e.target.closest(".side-tab");
    if (tab) {
      const doc = tab.getAttribute("data-doc");
      const page = tab.getAttribute("data-page");
      if (doc) openPdfPanel(doc, page, state.activeCitations);
    }
  });

  els.libStats.addEventListener("click", openCatalogPanel);
  els.sideCloseBtn.addEventListener("click", closeSidePanel);
  els.newChatBtn.addEventListener("click", startNewChat);
  els.sidebarNewChatBtn.addEventListener("click", startNewChat);
  els.sidebarToggleBtn.addEventListener("click", () => {
    const isClosed = els.body.classList.contains("sidebar-closed");
    setSidebarClosed(!isClosed, true);
  });

  els.sendBtn.addEventListener("click", (e) => {
    if (state.busy && state.abortController) {
      e.preventDefault();
      state.abortController.abort();
    }
  });

  els.form.addEventListener("submit", (e) => {
    e.preventDefault();
    if (!state.busy) sendQuery(els.input.value);
  });

  els.input.addEventListener("input", autoResizeInput);
  els.input.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
      e.preventDefault();
      if (!state.busy) sendQuery(els.input.value);
    }
  });

  async function initMeta() {
    try {
      const res = await fetch("/api/meta");
      if (!res.ok) return;
      const data = await res.json();
      state.catalog = Array.isArray(data.catalog) ? data.catalog : [];
      els.libStats.textContent = "查看可查手册 · " + state.catalog.length + " 份";
      els.libStats.hidden = false;
      if (!state.catalog.length) {
        els.starters.textContent = "当前没有可查询的手册。";
        return;
      }
      const starters = Array.isArray(data.starters) ? data.starters : [];
      els.starters.innerHTML = "";
      starters.forEach((item) => {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "starter-chip";
        btn.textContent = item.title;
        btn.addEventListener("click", () => sendQuery(item.prompt));
        els.starters.appendChild(btn);
      });
    } catch {
      // ignore offline meta errors
    }
  }

  async function init() {
    setBusyState(false);
    initSidebarState();
    await Promise.all([initMeta(), refreshSessions()]);
    const savedId = getSavedActiveSession();
    if (savedId && state.sessions.some((s) => s.session_id === savedId)) {
      await openSession(savedId);
    }
  }

  init();
})();
