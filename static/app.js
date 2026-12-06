const state = {
  selectedAccount: "account_1",
  settings: null,
  sessions: {},
  sessionDetails: {},
  openHomeAccounts: [],
  analytics: {},
  expandedAnalyticsAcc: null,
  currentUploadToken: "",
  currentEmbeddedImages: 0,
  currentTableCount: 0,
  lastUploadedLength: 0,
  currentJobId: null,
  currentArticle: null,
  logCursor: 0,
};

function $(id) {
  return document.getElementById(id);
}

function escapeHtml(str) {
  return String(str || "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function appendLocalLog(text) {
  const box = $("logBox");
  const div = document.createElement("div");
  div.className = "log-line";
  div.textContent = text;
  box.appendChild(div);
  box.scrollTop = box.scrollHeight;
}

async function pollLogs() {
  try {
    const res = await fetch(`/api/logs?since=${state.logCursor}`);
    if (!res.ok) return;
    const data = await res.json();
    (data.logs || []).forEach((line) => appendLocalLog(line));
    state.logCursor = data.next_index ?? state.logCursor;
  } catch (_) {}
}

function applyServerState(data) {
  state.settings = data.settings;
  state.sessions = data.account_sessions || {};
  state.sessionDetails = data.account_session_details || {};
  if (data.analytics) state.analytics = data.analytics;
  state.openHomeAccounts = data.open_home_accounts || [];
  const accIds = Object.keys(state.settings?.accounts || {});
  if (accIds.length > 0 && !state.settings.accounts[state.selectedAccount]) {
    state.selectedAccount = accIds[0];
  }
  renderAccountsUI();
  renderAnalyticsDashboard();
  syncSettingsForm();
}

async function fetchInitialState() {
  const res = await fetch("/api/state");
  const data = await res.json();
  applyServerState(data);
}

function getSelectedAccountObj() {
  return state.settings?.accounts?.[state.selectedAccount] || {
    name: "所选头条号",
    niche: "",
    persona_prompt: "",
  };
}

function getSelectedAccountName() {
  return getSelectedAccountObj().name || state.selectedAccount;
}

function updatePrimaryActionButtonLabel() {
  const curName = getSelectedAccountName();
  const isDirect = $("processModeSelect").value === "direct";
  $("apiOnlyOptions").classList.toggle("hidden", isDirect);
  if (isDirect) {
    $("btnStartRewrite").textContent = state.currentEmbeddedImages > 0
      ? `免 API 提取图文（含原图 ${state.currentEmbeddedImages} 张）`
      : "免 API 提取图文并进入预览";
  } else {
    $("btnStartRewrite").textContent = `调 API 按【${curName}】风格改写`;
  }
  if ($("btnCopyGeminiPrompt")) {
    $("btnCopyGeminiPrompt").textContent = `📋 复制【${curName}】Gemini 网页改写指令`;
  }
}


function formatCnNum(val) {
  const n = Number(val || 0);
  if (n >= 100000000) return (n / 100000000).toFixed(2) + "亿";
  if (n >= 10000) return (n / 10000).toFixed(2) + "万";
  return Math.round(n).toLocaleString("zh-CN");
}

function formatMoney(val) {
  return "¥" + Number(val || 0).toFixed(2);
}

function renderAnalyticsDashboard() {
  if (!state.settings || !$("analyticsTableBody")) return;
  const accountsMap = state.settings.accounts || {};
  const accEntries = Object.entries(accountsMap);

  let sumViewsTotal = 0;
  let sumViewsYest = 0;
  let sumImps = 0;
  let sumLikes = 0;
  let sumFans = 0;
  let sumIncYest = 0;
  let sumIncRecent = 0;
  let sumIncCum = 0;
  let sumWithdraw = 0;

  const tbody = $("analyticsTableBody");
  tbody.innerHTML = "";

  accEntries.forEach(([accId, acc]) => {
    const snap = state.analytics?.[accId] || null;
    const uname = snap?.username || state.sessionDetails?.[accId]?.username || "";
    const isLogged = Boolean(state.sessions[accId]);

    if (snap) {
      sumViewsTotal += Number(snap.views_total || 0);
      sumViewsYest += Number(snap.views_yesterday || 0);
      sumImps += Number(snap.impressions || 0);
      sumLikes += Number(snap.likes || 0);
      sumFans += Number(snap.fans || 0);
      sumIncYest += Number(snap.income_yesterday || 0);
      sumIncRecent += Number(snap.income_recent || 0);
      sumIncCum += Number(snap.income_cumulative || 0);
      sumWithdraw += Number(snap.withdrawable || 0);
    }

    const tr = document.createElement("tr");
    const nickTag = uname ? ` <span class="muted-small">(${escapeHtml(uname)})</span>` : "";
    const updatedStr = snap?.updated_at ? snap.updated_at.slice(5, 16) : (isLogged ? "尚未同步" : "未扫码登录");
    const artCount = (snap?.recent_articles || []).length;

    tr.innerHTML = `
      <td><strong>${escapeHtml(acc.name)}</strong>${nickTag}</td>
      <td>${snap ? formatCnNum(snap.fans) : "--"}</td>
      <td>
        <span class="num-strong">${snap ? formatCnNum(snap.views_yesterday) : "--"}</span>
        <span class="muted-small"> / 总 ${snap ? formatCnNum(snap.views_total) : "--"}</span>
      </td>
      <td><span class="num-strong">${snap ? formatCnNum(snap.likes) : "--"}</span></td>
      <td>
        <span class="money-val">${snap ? formatMoney(snap.income_yesterday) : "--"}</span>
        <span class="muted-small"> / 近期 ${snap ? formatMoney(snap.income_recent) : "--"}</span>
      </td>
      <td>
        <span class="money-val">${snap ? formatMoney(snap.income_cumulative) : "--"}</span>
        ${snap && snap.withdrawable > 0 ? `<span class="muted-small"> (可提 ${formatMoney(snap.withdrawable)})</span>` : ""}
      </td>
      <td>
        <div class="img-btn-row">
          <span class="muted-small">${escapeHtml(updatedStr)}</span>
          <button type="button" class="btn btn-sm btn-secondary" data-sync-acc="${escapeHtml(accId)}">同步</button>
          <button type="button" class="btn btn-sm btn-outline" data-table-home="${escapeHtml(accId)}">主页</button>
          ${artCount > 0 ? `<button type="button" class="btn btn-sm btn-ghost" data-view-arts="${escapeHtml(accId)}">文章(${artCount})</button>` : ""}
        </div>
      </td>
    `;
    tbody.appendChild(tr);
  });

  $("kpiTotalViews").textContent = formatCnNum(sumViewsTotal);
  $("kpiSubViews").textContent = `昨日阅读合计：${formatCnNum(sumViewsYest)} ｜ 总展现：${formatCnNum(sumImps)}`;
  $("kpiTotalLikes").textContent = formatCnNum(sumLikes);
  $("kpiSubFans").textContent = `全部账号总粉丝：${formatCnNum(sumFans)}`;
  $("kpiRecentIncome").textContent = formatMoney(sumIncYest);
  $("kpiSubRecentIncome").textContent = `近期/本月收益合计：${formatMoney(sumIncRecent)}`;
  $("kpiCumulativeIncome").textContent = formatMoney(sumIncCum);
  $("kpiSubWithdrawable").textContent = `可提现余额合计：${formatMoney(sumWithdraw)}`;

  tbody.querySelectorAll("[data-table-home]").forEach((btn) => {
    btn.addEventListener("click", () => openAccountHomeWindow(btn.getAttribute("data-table-home"), btn));
  });

  tbody.querySelectorAll("[data-sync-acc]").forEach((btn) => {
    btn.addEventListener("click", () => syncSingleAccountAnalytics(btn.getAttribute("data-sync-acc"), btn));
  });

  tbody.querySelectorAll("[data-view-arts]").forEach((btn) => {
    btn.addEventListener("click", () => showRecentArticlesForAccount(btn.getAttribute("data-view-arts")));
  });

  if (state.expandedAnalyticsAcc && state.analytics?.[state.expandedAnalyticsAcc]) {
    showRecentArticlesForAccount(state.expandedAnalyticsAcc);
  }
}

function showRecentArticlesForAccount(accId) {
  const snap = state.analytics?.[accId];
  const arts = snap?.recent_articles || [];
  if (!arts.length) return;
  state.expandedAnalyticsAcc = accId;
  const accName = state.settings?.accounts?.[accId]?.name || accId;
  $("recentArticlesTitle").textContent = `【${accName}】近期发布作品阅读与互动明细（最新 ${arts.length} 篇）`;
  const listEl = $("recentArticlesList");
  listEl.innerHTML = "";
  arts.forEach((a) => {
    const row = document.createElement("div");
    row.className = "recent-art-row";
    row.innerHTML = `
      <span>📄 ${escapeHtml(a.title)}</span>
      <span class="recent-art-metrics">
        <span>展现 <strong>${escapeHtml(a.impressions)}</strong></span>
        <span>阅读 <strong>${escapeHtml(a.views)}</strong></span>
        <span>点赞 <strong>${escapeHtml(a.likes)}</strong></span>
        <span>评论 <strong>${escapeHtml(a.comments)}</strong></span>
      </span>
    `;
    listEl.appendChild(row);
  });
  $("recentArticlesDrawer").classList.remove("hidden");
}

async function syncSingleAccountAnalytics(accId, btnEl) {
  const orig = btnEl ? btnEl.textContent : "";
  if (btnEl) {
    btnEl.disabled = true;
    btnEl.textContent = "同步中...";
  }
  try {
    const res = await fetch(`/api/accounts/${accId}/sync-analytics`, { method: "POST" });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "数据同步失败");
    applyServerState(data);
    if ((data.snapshot?.recent_articles || []).length > 0) {
      showRecentArticlesForAccount(accId);
    }
  } catch (err) {
    alert("同步数据失败：" + err.message);
  } finally {
    if (btnEl) {
      btnEl.disabled = false;
      btnEl.textContent = orig;
    }
  }
}

function bindAnalyticsEvents() {
  if ($("btnSyncCurrentAnalytics")) {
    $("btnSyncCurrentAnalytics").addEventListener("click", () => {
      syncSingleAccountAnalytics(state.selectedAccount, $("btnSyncCurrentAnalytics"));
    });
  }

  if ($("btnSyncAllAnalytics")) {
    $("btnSyncAllAnalytics").addEventListener("click", async () => {
      const btn = $("btnSyncAllAnalytics");
      btn.disabled = true;
      const orig = btn.textContent;
      btn.textContent = "正在顺序巡检各号...";
      try {
        const res = await fetch("/api/analytics/sync-all", { method: "POST" });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || "批量巡检失败");
        applyServerState(data);
        if (data.errors && data.errors.length > 0) {
          alert(`巡检完成（成功 ${data.synced.length} 个，异常 ${data.errors.length} 个）：\n` + data.errors.join("\n"));
        }
      } catch (err) {
        alert(err.message);
      } finally {
        btn.disabled = false;
        btn.textContent = orig;
      }
    });
  }

  if ($("btnToggleAnalyticsBody")) {
    $("btnToggleAnalyticsBody").addEventListener("click", () => {
      $("analyticsBody").classList.toggle("hidden");
    });
  }

  if ($("btnCloseArticlesDrawer")) {
    $("btnCloseArticlesDrawer").addEventListener("click", () => {
      state.expandedAnalyticsAcc = null;
      $("recentArticlesDrawer").classList.add("hidden");
    });
  }
}


async function openAccountHomeWindow(accId, btnEl) {
  const orig = btnEl ? btnEl.innerHTML : "";
  if (btnEl) {
    btnEl.disabled = true;
    btnEl.textContent = "正在唤起后台...";
  }
  try {
    const res = await fetch(`/api/accounts/${accId}/open-home`, { method: "POST" });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "打开账号主页失败");
    applyServerState(data);
  } catch (err) {
    alert("打开账号主页失败：" + err.message);
  } finally {
    if (btnEl) {
      btnEl.disabled = false;
      btnEl.innerHTML = orig;
      renderAccountsUI();
    }
  }
}

function renderAccountsUI() {
  if (!state.settings) return;
  const grid = $("accountsGrid");
  grid.innerHTML = "";
  const accountsMap = state.settings.accounts || {};
  const accEntries = Object.entries(accountsMap);
  const canDelete = accEntries.length > 1;

  accEntries.forEach(([accId, acc]) => {
    const isActive = state.selectedAccount === accId;
    const isLogged = Boolean(state.sessions[accId]);
    const uname = state.sessionDetails?.[accId]?.username;
    const badgeText = isLogged ? (uname ? `已登录：${uname}` : "已保存登录态") : "首次需扫码";
    const badgeCls = isLogged ? "session-badge ok" : "session-badge pending";

    const fp = acc.fingerprint || {};
    const fpText = fp.fp_id ? `独立指纹 #${fp.fp_id} · ${fp.label || ""}` : "独立环境隔离";

    const card = document.createElement("div");
    card.className = `account-card${isActive ? " active" : ""}`;
    card.innerHTML = `
      <div class="account-card-top">
        <div>
          <div class="account-radio-row">
            <span class="radio-dot"></span>
            <h3>${escapeHtml(acc.name)}</h3>
          </div>
          <p class="account-niche">${escapeHtml(acc.niche)}</p>
        </div>
        <span class="${badgeCls}">${escapeHtml(badgeText)}</span>
      </div>
      <div class="fp-pill" title="该账号专属固化的浏览器视口、UA、WebGL显卡与Canvas哈希指纹">🛡️ ${escapeHtml(fpText)}</div>
      <p class="account-persona">${escapeHtml(acc.persona_prompt)}</p>
      <div class="account-actions">
        <button type="button" class="btn btn-sm btn-accent-soft" data-open-home="${escapeHtml(accId)}" title="常驻打开该账号的创作者后台主页（办作者认证、改资料、提现、回评论），手动点右上角关闭前不会自动退出">
          ${state.openHomeAccounts.includes(accId) ? '<span class="open-win-dot"></span>主页开启中(置顶)' : '🏠 打开账号主页'}
        </button>
        <button type="button" class="btn btn-sm btn-secondary" data-login="${escapeHtml(accId)}">扫码登录</button>
        <button type="button" class="btn btn-sm btn-ghost" data-edit-account="${escapeHtml(accId)}">编辑人设</button>
        ${canDelete ? `<button type="button" class="btn btn-sm btn-danger-ghost" data-delete-account="${escapeHtml(accId)}">删除</button>` : ""}
      </div>
    `;

    card.addEventListener("click", (e) => {
      if (e.target.closest("button")) return;
      state.selectedAccount = accId;
      renderAccountsUI();
    });

    grid.appendChild(card);
  });

  // Bind card buttons dynamically
  grid.querySelectorAll("[data-open-home]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      openAccountHomeWindow(btn.getAttribute("data-open-home"), btn);
    });
  });
  grid.querySelectorAll("[data-login]").forEach((btn) => {
    btn.addEventListener("click", async (e) => {
      e.stopPropagation();
      const accId = btn.getAttribute("data-login");
      btn.disabled = true;
      const origText = btn.textContent;
      btn.textContent = "等待浏览器扫码...";
      try {
        const res = await fetch(`/api/accounts/${accId}/login`, { method: "POST" });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || "登录窗口启动失败");
        state.sessions[accId] = Boolean(data.logged_in);
        state.sessionDetails[accId] = { logged_in: Boolean(data.logged_in), username: data.username || "" };
        renderAccountsUI();
      } catch (err) {
        alert("启动扫码登录失败：" + err.message);
      } finally {
        btn.disabled = false;
        btn.textContent = origText;
      }
    });
  });

  grid.querySelectorAll("[data-edit-account]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      openEditAccountModal(btn.getAttribute("data-edit-account"));
    });
  });

  grid.querySelectorAll("[data-delete-account]").forEach((btn) => {
    btn.addEventListener("click", async (e) => {
      e.stopPropagation();
      const accId = btn.getAttribute("data-delete-account");
      const accName = state.settings.accounts[accId]?.name || accId;
      if (!confirm(`确定要从面板移除【${accName}】吗？`)) return;
      try {
        const res = await fetch(`/api/accounts/${accId}`, { method: "DELETE" });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || "删除失败");
        applyServerState(data);
      } catch (err) {
        alert(err.message);
      }
    });
  });

  const curName = getSelectedAccountName();
  $("selectedAccountBanner").textContent = `当前投递目标：${curName}（共 ${accEntries.length} 个号）`;
  $("btnSaveDraft").textContent = `存入【${curName}】草稿箱预览（默认推荐）`;
  $("btnDirectPublish").textContent = `一键正式发布至【${curName}】`;
  updatePrimaryActionButtonLabel();
}

function openEditAccountModal(accId) {
  const acc = state.settings.accounts[accId];
  if (!acc) return;
  $("editAccountMode").value = "edit";
  $("accountModalTitle").textContent = `编辑【${acc.name}】定位、署名与指纹`;
  $("editAccountId").value = accId;
  $("editAccountName").value = acc.name || "";
  $("editAccountWatermark").value = acc.watermark || "";
  $("editAccountNiche").value = acc.niche || "";
  $("editAccountPersona").value = acc.persona_prompt || "";
  $("fingerprintInfoBox").classList.remove("hidden");
  const fp = acc.fingerprint || {};
  $("editAccountFpLabel").textContent = fp.fp_id ? `#${fp.fp_id} · ${fp.label}` : "默认隔离";
  $("accountModal").classList.remove("hidden");
}

function openCreateAccountModal() {
  const count = Object.keys(state.settings?.accounts || {}).length + 1;
  $("editAccountMode").value = "create";
  $("accountModalTitle").textContent = `新增第 ${count} 个今日头条号（自动分配独立指纹与目录）`;
  $("editAccountId").value = "";
  $("editAccountName").value = `头条 ${count} 号`;
  $("editAccountWatermark").value = "";
  $("editAccountNiche").value = "";
  $("editAccountPersona").value = "语言精炼有洞察力，多用短段落与具体案例支撑观点，贴合今日头条手机端读者阅读习惯。";
  $("fingerprintInfoBox").classList.add("hidden");
  $("accountModal").classList.remove("hidden");
}

function syncSettingsForm() {
  const s = state.settings;
  if (!s) return;
  $("cfgLlmProvider").value = s.llm_provider || "gemini";
  $("cfgGeminiKey").value = s.gemini_api_key || "";
  $("cfgGeminiModel").value = s.gemini_model || "gemini-2.5-pro";
  $("cfgOpenaiBase").value = s.openai_base_url || "https://api.deepseek.com/v1";
  $("cfgOpenaiKey").value = s.openai_api_key || "";
  $("cfgOpenaiModel").value = s.openai_model || "deepseek-chat";
  $("cfgImageProvider").value = s.image_provider || "auto";
  $("cfgProxyUrl").value = s.proxy_url || "";
  $("chkAiDeclaration").checked = Boolean(s.default_ai_declaration);
  $("chkKeepBrowser").checked = s.keep_browser_open !== false;
  toggleLlmProviderFields();
}

function toggleLlmProviderFields() {
  const isOpenAI = $("cfgLlmProvider").value === "openai_compatible";
  $("geminiCfgGroup").classList.toggle("hidden", isOpenAI);
  $("openaiCfgGroup").classList.toggle("hidden", !isOpenAI);
}

function buildGeminiWebPrompt() {
  const acc = getSelectedAccountObj();
  return [
    `请把上面这份 Deep Research 调查报告改写成一篇适合直接发在「今日头条」的深度原创图文。`,
    ``,
    `【目标账号定位】`,
    `- 赛道领域：${acc.niche}`,
    `- 文风与人设：${acc.persona_prompt}`,
    ``,
    `【排版硬性要求】`,
    `1. 第一行给出一句 18-28 字的今日头条高点击率主标题（用 # 开头）。`,
    `2. 开篇前 150 字直接抛反常识结论或核心数据留住读者，不要“摘要/引言/综述”等学术词。`,
    `3. 正文分 3-4 个小节，每节带 ## 小标题；每段控制在 80-130 字适合手机阅读，关键数字可适度 **加粗**。`,
    `4. 彻底删掉所有参考链接网址和 [1] 角标；若原报告有核心配图或数据对比表请保留在对应小节位置，方便我另存为 HTML 网页或导出文档直接发布。`
  ].join("\n");
}

function bindAccountModalEvents() {
  $("btnAddAccount").addEventListener("click", openCreateAccountModal);

  $("btnRegenFp").addEventListener("click", async () => {
    const accId = $("editAccountId").value;
    if (!accId) return;
    if (!confirm("提示：如果该槽位已经扫码登录过某个头条号，建议保持指纹恒定不要频繁更换。\n确定要为该槽位更换一套新的硬件指纹吗？")) {
      return;
    }
    const res = await fetch(`/api/accounts/${accId}/regenerate-fingerprint`, { method: "POST" });
    const data = await res.json();
    if (!res.ok) {
      alert(data.detail || "更换指纹失败");
      return;
    }
    applyServerState(data);
    const fp = data.fingerprint || {};
    $("editAccountFpLabel").textContent = `#${fp.fp_id} · ${fp.label}`;
  });

  $("btnSaveAccountModal").addEventListener("click", async () => {
    const mode = $("editAccountMode").value;
    const nameVal = $("editAccountName").value.trim() || "头条账号";
    const wmVal = $("editAccountWatermark").value.trim();
    const nicheVal = $("editAccountNiche").value.trim() || "综合垂直赛道";
    const personaVal = $("editAccountPersona").value.trim();

    if (mode === "create") {
      const res = await fetch("/api/accounts", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          name: nameVal,
          watermark: wmVal,
          niche: nicheVal,
          persona_prompt: personaVal,
        }),
      });
      const data = await res.json();
      if (!res.ok) {
        alert(data.detail || "新增账号失败");
        return;
      }
      if (data.created?.id) {
        state.selectedAccount = data.created.id;
      }
      applyServerState(data);
    } else {
      const accId = $("editAccountId").value;
      const payload = {
        accounts: {
          [accId]: {
            name: nameVal,
            watermark: wmVal,
            niche: nicheVal,
            persona_prompt: personaVal,
          },
        },
      };
      const res = await fetch("/api/settings", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const data = await res.json();
      applyServerState(data);
    }
    $("accountModal").classList.add("hidden");
  });
}

async function collectDroppedFiles(dataTransfer) {
  const collected = [];
  async function traverseEntry(entry, prefix = "") {
    if (!entry) return;
    if (entry.isFile) {
      await new Promise((resolve) => {
        entry.file((file) => {
          const relName = prefix ? `${prefix}/${file.name}` : file.name;
          collected.push({ file, relName });
          resolve();
        }, () => resolve());
      });
    } else if (entry.isDirectory) {
      const reader = entry.createReader();
      const entries = await new Promise((resolve) => {
        const all = [];
        function readBatch() {
          reader.readEntries((batch) => {
            if (!batch.length) resolve(all);
            else {
              all.push(...batch);
              readBatch();
            }
          }, () => resolve(all));
        }
        readBatch();
      });
      const nextPrefix = prefix ? `${prefix}/${entry.name}` : entry.name;
      for (const child of entries) {
        await traverseEntry(child, nextPrefix);
      }
    }
  }

  if (dataTransfer.items && dataTransfer.items.length > 0 && dataTransfer.items[0].webkitGetAsEntry) {
    const entries = [];
    for (let i = 0; i < dataTransfer.items.length; i++) {
      const ent = dataTransfer.items[i].webkitGetAsEntry();
      if (ent) entries.push(ent);
    }
    for (const ent of entries) {
      await traverseEntry(ent, "");
    }
  }
  if (collected.length === 0 && dataTransfer.files) {
    for (const f of dataTransfer.files) {
      collected.push({ file: f, relName: f.name });
    }
  }
  return collected;
}

async function pickLocalFileViaNativeDialog(fallbackInput) {
  const pill = $("fileParsedInfo");
  try {
    const res = await fetch("/api/pick-local-file", { method: "POST" });
    if (!res.ok) {
      fallbackInput.click();
      return;
    }
    const data = await res.json();
    if (data.cancelled) return;

    pill.classList.remove("hidden");
    state.currentUploadToken = data.upload_token || "";
    state.currentEmbeddedImages = data.stats?.embedded_images || 0;
    state.currentTableCount = data.stats?.table_count || 0;

    $("rawTextInput").value = data.text;
    state.lastUploadedLength = data.text.trim().length;
    $("docCharCounter").textContent = `当前 ${data.stats.char_count} 字`;

    const parts = [];
    if (state.currentEmbeddedImages > 0) parts.push(`${state.currentEmbeddedImages} 张原图`);
    if (state.currentTableCount > 0) parts.push(`${state.currentTableCount} 张数据表`);
    const imgBadge = parts.length > 0 ? `，已关联 ${parts.join(" + ")}` : "";
    pill.textContent = `已加载：${data.stats.filename}（${data.stats.char_count} 字${imgBadge}）`;
    updatePrimaryActionButtonLabel();
  } catch (_) {
    fallbackInput.click();
  }
}

function bindDocumentInputEvents() {
  const dropZone = $("dropZone");
  const fileInput = $("fileInput");
  const rawInput = $("rawTextInput");

  $("btnPickFile").addEventListener("click", (e) => {
    e.stopPropagation();
    pickLocalFileViaNativeDialog(fileInput);
  });
  dropZone.addEventListener("click", () => {
    pickLocalFileViaNativeDialog(fileInput);
  });

  dropZone.addEventListener("dragover", (e) => {
    e.preventDefault();
    dropZone.classList.add("dragover");
  });
  dropZone.addEventListener("dragleave", () => dropZone.classList.remove("dragover"));
  dropZone.addEventListener("drop", async (e) => {
    e.preventDefault();
    dropZone.classList.remove("dragover");
    const items = await collectDroppedFiles(e.dataTransfer);
    if (items.length > 0) {
      await handleFileUploadList(items);
    }
  });

  fileInput.addEventListener("change", async () => {
    if (fileInput.files && fileInput.files.length > 0) {
      const items = Array.from(fileInput.files).map((f) => ({ file: f, relName: f.name }));
      await handleFileUploadList(items);
      fileInput.value = "";
    }
  });

  rawInput.addEventListener("input", () => {
    const curLen = rawInput.value.trim().length;
    $("docCharCounter").textContent = `当前 ${curLen} 字`;
    if (state.currentUploadToken && (curLen === 0 || ((!rawInput.value.includes("内嵌图片") && !rawInput.value.includes("远程配图")) && Math.abs(curLen - state.lastUploadedLength) > 150))) {
      state.currentUploadToken = "";
      state.currentEmbeddedImages = 0;
      state.currentTableCount = 0;
      $("fileParsedInfo").classList.add("hidden");
      updatePrimaryActionButtonLabel();
    }
  });

  $("chkAutoImages").addEventListener("change", (e) => {
    $("imageCountSelect").disabled = !e.target.checked;
  });

  $("processModeSelect").addEventListener("change", updatePrimaryActionButtonLabel);

  $("btnCopyGeminiPrompt").addEventListener("click", async () => {
    const promptTxt = buildGeminiWebPrompt();
    try {
      await navigator.clipboard.writeText(promptTxt);
      const orig = $("btnCopyGeminiPrompt").textContent;
      $("btnCopyGeminiPrompt").textContent = "✅ 已复制！去 Gemini 网页粘贴即可";
      setTimeout(() => {
        $("btnCopyGeminiPrompt").textContent = orig;
      }, 2600);
    } catch (_) {
      prompt("请复制以下指令发给 Gemini 网页版：", promptTxt);
    }
  });
}

async function handleFileUploadList(fileItems) {
  const pill = $("fileParsedInfo");
  pill.classList.remove("hidden");
  const mainLabel = fileItems[0].relName;
  pill.textContent = `正在解析 ${mainLabel}${fileItems.length > 1 ? ` 等 ${fileItems.length} 个文件` : ""}...`;

  const fd = new FormData();
  fileItems.forEach((item) => {
    fd.append("files", item.file, item.relName);
  });

  try {
    const res = await fetch("/api/parse-file", { method: "POST", body: fd });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "文件解析失败");
    state.currentUploadToken = data.upload_token || "";
    state.currentEmbeddedImages = data.stats?.embedded_images || 0;
    state.currentTableCount = data.stats?.table_count || 0;

    $("rawTextInput").value = data.text;
    state.lastUploadedLength = data.text.trim().length;
    $("docCharCounter").textContent = `当前 ${data.stats.char_count} 字`;

    const parts = [];
    if (state.currentEmbeddedImages > 0) parts.push(`${state.currentEmbeddedImages} 张原图`);
    if (state.currentTableCount > 0) parts.push(`${state.currentTableCount} 张数据表`);
    const imgBadge = parts.length > 0 ? `，检测到 ${parts.join(" + ")}` : "";
    pill.textContent = `已加载：${data.stats.filename}（${data.stats.char_count} 字${imgBadge}）`;
    updatePrimaryActionButtonLabel();
  } catch (err) {
    pill.textContent = `解析失败：${err.message}`;
    alert(err.message);
  }
}

function updateTitleCounter() {
  const len = $("articleTitleInput").value.trim().length;
  const badge = $("titleLenBadge");
  badge.textContent = `${len} / 30`;
  badge.style.color = len > 30 || len < 2 ? "#e11d48" : "#16a34a";
}

function collectEditedArticleFromDOM() {
  if (!state.currentArticle) return null;
  const art = JSON.parse(JSON.stringify(state.currentArticle));
  art.title = $("articleTitleInput").value.trim();
  art.cover_prompt_en = $("coverPromptInput").value.trim();

  document.querySelectorAll(".section-item").forEach((cardEl, idx) => {
    if (!art.sections[idx]) return;
    const hInput = cardEl.querySelector(".section-heading-input");
    const pTextarea = cardEl.querySelector(".section-body-textarea");
    const promptInput = cardEl.querySelector(".section-prompt-input");

    art.sections[idx].heading = hInput ? hInput.value.trim() : "";
    const rawLines = pTextarea ? pTextarea.value.split(/\n+/) : [];
    art.sections[idx].paragraphs = rawLines.map((s) => s.trim()).filter(Boolean);
    if (promptInput) {
      art.sections[idx].image_prompt_en = promptInput.value.trim();
    }
  });
  return art;
}

function renderArticlePreview(article) {
  $("previewSection").classList.remove("hidden");
  $("articleTitleInput").value = article.title || "";
  updateTitleCounter();

  const curName = getSelectedAccountName();
  const metaTips = [];
  if (article.extracted_doc_images > 0) metaTips.push(`原图 ${article.extracted_doc_images} 张`);
  if (article.rendered_table_images > 0) metaTips.push(`署名表格图 ${article.rendered_table_images} 张`);
  const docImgTip = metaTips.length > 0 ? ` · 已挂载 ${metaTips.join(" + ")}` : "";
  $("rewriteStatsMeta").textContent = `目标账号：${curName} · 正文约 ${article.word_count || 0} 字${docImgTip}`;

  const btBar = $("backupTitlesBar");
  btBar.innerHTML = "";
  (article.backup_titles || []).forEach((bt) => {
    const chip = document.createElement("span");
    chip.className = "backup-chip";
    chip.textContent = `换用备选：${bt}`;
    chip.addEventListener("click", () => {
      $("articleTitleInput").value = bt;
      updateTitleCounter();
    });
    btBar.appendChild(chip);
  });

  const hasCover = Boolean(article.cover_image_url);
  $("coverCard").classList.toggle("hidden", !hasCover);
  if (hasCover) {
    $("coverPreviewImg").src = article.cover_image_url;
    $("coverPromptInput").value = article.cover_prompt_en || "";
  }

  const container = $("sectionsContainer");
  container.innerHTML = "";
  (article.sections || []).forEach((sec, idx) => {
    const div = document.createElement("div");
    div.className = "section-item";

    const joinedParas = (sec.paragraphs || []).join("\n\n");
    let imgHtml = "";
    if (sec.need_image && sec.image_url) {
      imgHtml = `
        <div class="section-img-box">
          <div class="cover-img-wrap natural-ratio">
            <img src="${sec.image_url}" id="secImg_${idx}" alt="正文配图" />
          </div>
          <div class="cover-controls">
            <strong>${sec.is_table_image ? `📊 第 ${idx + 1} 节 · 专属署名数据表格图` : `第 ${idx + 1} 节配图（${escapeHtml(sec.image_caption_zh || "正文插图")}）`}</strong>
            <p class="muted-small ${sec.is_table_image ? "" : "hidden"}">已自动印上【${escapeHtml(curName)}】专属署名角标与防裁切轻水印。</p>
            <textarea class="section-prompt-input ${sec.is_table_image ? "hidden" : ""}" rows="2">${escapeHtml(sec.image_prompt_en || "")}</textarea>
            <div class="img-btn-row">
              <button type="button" class="btn btn-sm btn-secondary ${sec.is_table_image ? "hidden" : ""}" data-redraw-sec="${idx}">免 Key AI 重绘</button>
              <label class="btn btn-sm btn-outline file-btn-label">
                换本地图替换
                <input type="file" accept="image/*" data-upload-sec="${idx}" hidden />
              </label>
            </div>
          </div>
        </div>
      `;
    } else {
      imgHtml = `
        <div class="add-inline-img-row">
          <label class="btn btn-sm btn-outline file-btn-label">
            + 为本小节添加本地插图
            <input type="file" accept="image/*" data-upload-sec="${idx}" hidden />
          </label>
        </div>
      `;
    }

    div.innerHTML = `
      <div class="section-item-header">
        <span class="section-num">第 ${idx + 1} 节</span>
        <input type="text" class="section-heading-input" value="${escapeHtml(sec.heading || "")}" placeholder="小标题（首段导语可留空）" />
      </div>
      <textarea class="section-body-textarea" rows="5">${escapeHtml(joinedParas)}</textarea>
      ${imgHtml}
    `;
    container.appendChild(div);
  });

  container.querySelectorAll("[data-redraw-sec]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const idx = parseInt(btn.getAttribute("data-redraw-sec"), 10);
      const cardEl = container.children[idx];
      const promptVal = cardEl.querySelector(".section-prompt-input").value.trim();
      const headingVal = cardEl.querySelector(".section-heading-input").value.trim();
      btn.disabled = true;
      btn.textContent = "重绘中...";
      try {
        const res = await fetch("/api/images/redraw", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            job_id: state.currentJobId,
            slot_type: "section",
            section_index: idx,
            prompt_en: promptVal,
            caption_zh: headingVal,
            article_title: $("articleTitleInput").value.trim(),
          }),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || "重绘失败");
        $("secImg_" + idx).src = data.image_url;
        state.currentArticle.sections[idx].image_local_path = data.local_path;
        state.currentArticle.sections[idx].image_url = data.image_url;
      } catch (err) {
        alert("重绘插图失败：" + err.message);
      } finally {
        btn.disabled = false;
        btn.textContent = "免 Key AI 重绘";
      }
    });
  });

  container.querySelectorAll("[data-upload-sec]").forEach((inp) => {
    inp.addEventListener("change", async () => {
      if (!inp.files || !inp.files[0]) return;
      const idx = parseInt(inp.getAttribute("data-upload-sec"), 10);
      const fd = new FormData();
      fd.append("job_id", state.currentJobId);
      fd.append("slot_type", "section");
      fd.append("section_index", String(idx));
      fd.append("file", inp.files[0]);
      try {
        const res = await fetch("/api/images/upload", { method: "POST", body: fd });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || "上传失败");
        state.currentArticle = collectEditedArticleFromDOM();
        state.currentArticle.sections[idx].need_image = true;
        state.currentArticle.sections[idx].is_table_image = false;
        state.currentArticle.sections[idx].image_local_path = data.local_path;
        state.currentArticle.sections[idx].image_url = data.image_url;
        renderArticlePreview(state.currentArticle);
      } catch (err) {
        alert("上传配图失败：" + err.message);
      }
    });
  });

  $("previewSection").scrollIntoView({ behavior: "smooth", block: "start" });
}

function bindRewriteAndDeliverEvents() {
  $("articleTitleInput").addEventListener("input", updateTitleCounter);

  $("btnStartRewrite").addEventListener("click", async () => {
    const rawText = $("rawTextInput").value.trim();
    if (rawText.length < 20 && !state.currentUploadToken) {
      alert("请先拖入 Gemini 另存为的网页/文档或粘贴正文内容！");
      return;
    }

    const btn = $("btnStartRewrite");
    btn.disabled = true;
    btn.textContent = "正在提取图文结构与专属表格图，请稍候...";

    try {
      const res = await fetch("/api/rewrite", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          account_id: state.selectedAccount,
          raw_text: rawText,
          process_mode: $("processModeSelect").value,
          upload_token: state.currentUploadToken,
          use_doc_images: $("chkUseDocImages").checked,
          render_tables_as_images: $("chkRenderTables") ? $("chkRenderTables").checked : true,
          auto_fill_missing_images: $("chkAutoImages").checked,
          word_range: $("wordRangeSelect").value,
          image_count: parseInt($("imageCountSelect").value, 10),
          extra_note: $("extraNoteInput").value.trim(),
        }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "处理失败");
      state.currentJobId = data.job_id;
      state.currentArticle = data.article;
      renderArticlePreview(data.article);
    } catch (err) {
      alert(err.message);
    } finally {
      btn.disabled = false;
      renderAccountsUI();
    }
  });

  $("btnRedrawCover").addEventListener("click", async () => {
    if (!state.currentJobId) return;
    const btn = $("btnRedrawCover");
    btn.disabled = true;
    btn.textContent = "重绘中...";
    try {
      const res = await fetch("/api/images/redraw", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          job_id: state.currentJobId,
          slot_type: "cover",
          section_index: 0,
          prompt_en: $("coverPromptInput").value.trim(),
          caption_zh: $("articleTitleInput").value.trim(),
          article_title: $("articleTitleInput").value.trim(),
        }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "封面重绘失败");
      $("coverCard").classList.remove("hidden");
      $("coverPreviewImg").src = data.image_url;
      state.currentArticle.cover_local_path = data.local_path;
      state.currentArticle.cover_image_url = data.image_url;
    } catch (err) {
      alert(err.message);
    } finally {
      btn.disabled = false;
      btn.textContent = "免 Key AI 重绘封面";
    }
  });

  $("uploadCoverInput").addEventListener("change", async (e) => {
    const file = e.target.files?.[0];
    if (!file || !state.currentJobId) return;
    const fd = new FormData();
    fd.append("job_id", state.currentJobId);
    fd.append("slot_type", "cover");
    fd.append("section_index", "0");
    fd.append("file", file);
    try {
      const res = await fetch("/api/images/upload", { method: "POST", body: fd });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "上传失败");
      $("coverCard").classList.remove("hidden");
      $("coverPreviewImg").src = data.image_url;
      state.currentArticle.cover_local_path = data.local_path;
      state.currentArticle.cover_image_url = data.image_url;
    } catch (err) {
      alert(err.message);
    }
  });

  async function triggerDeliver(mode) {
    const edited = collectEditedArticleFromDOM();
    if (!edited || !state.currentJobId) return;

    const curName = getSelectedAccountName();
    if (mode === "publish") {
      const ok = confirm(`确定要将《${edited.title}》直接正式发布到【${curName}】吗？\n（多号同机运营建议优先“存入草稿箱预览”并在头条后台错峰定时发布）`);
      if (!ok) return;
    }

    $("btnSaveDraft").disabled = true;
    $("btnDirectPublish").disabled = true;

    try {
      const res = await fetch("/api/deliver", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          job_id: state.currentJobId,
          account_id: state.selectedAccount,
          mode,
          cover_style: $("coverStyleSelect").value,
          ai_declaration: $("chkAiDeclaration").checked,
          keep_browser_open: $("chkKeepBrowser").checked,
          article: edited,
        }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "投递执行失败");
      state.sessions[state.selectedAccount] = true;
      renderAccountsUI();

      if (data.status === "published") {
        alert(`已正式提交发布至【${curName}】！`);
      } else if (data.status === "awaiting_manual_confirm") {
        alert(`图文与配图已填入【${curName}】，请在浏览器窗口完成最后确认。`);
      } else {
        alert(`已成功存入【${curName}】草稿箱！`);
      }
    } catch (err) {
      alert("投递出错：" + err.message);
    } finally {
      $("btnSaveDraft").disabled = false;
      $("btnDirectPublish").disabled = false;
    }
  }

  $("btnSaveDraft").addEventListener("click", () => triggerDeliver("draft"));
  $("btnDirectPublish").addEventListener("click", () => triggerDeliver("publish"));
}

function bindModalEvents() {
  $("btnOpenSettings").addEventListener("click", () => {
    syncSettingsForm();
    $("settingsModal").classList.remove("hidden");
  });

  $("cfgLlmProvider").addEventListener("change", toggleLlmProviderFields);

  document.querySelectorAll("[data-close]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const targetId = btn.getAttribute("data-close");
      $(targetId).classList.add("hidden");
    });
  });

  $("btnSaveGlobalSettings").addEventListener("click", async () => {
    const payload = {
      llm_provider: $("cfgLlmProvider").value,
      gemini_api_key: $("cfgGeminiKey").value.trim(),
      gemini_model: $("cfgGeminiModel").value,
      openai_base_url: $("cfgOpenaiBase").value.trim(),
      openai_api_key: $("cfgOpenaiKey").value.trim(),
      openai_model: $("cfgOpenaiModel").value.trim(),
      image_provider: $("cfgImageProvider").value,
      proxy_url: $("cfgProxyUrl").value.trim(),
    };
    const res = await fetch("/api/settings", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    applyServerState(data);
    $("settingsModal").classList.add("hidden");
  });

  if ($("btnGitPull")) {
    $("btnGitPull").addEventListener("click", async () => {
      const btn = $("btnGitPull");
      btn.disabled = true;
      const orig = btn.textContent;
      btn.textContent = "正在拉取...";
      try {
        const res = await fetch("/api/git-pull", { method: "POST" });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || "拉取失败");
        if (data.already_latest) {
          alert("当前已经是 GitHub 上的最新代码版本！");
        } else {
          alert("已成功从 GitHub 同步最新代码！\n\n" + data.output + "\n\n提示：若涉及后端 Python 文件更新，请重启一次黑色后台窗口使其生效。");
          window.location.reload();
        }
      } catch (err) {
        alert("GitHub 同步失败：" + err.message);
      } finally {
        btn.disabled = false;
        btn.textContent = orig;
      }
    });
  }

  $("btnClearLogs").addEventListener("click", () => {
    $("logBox").innerHTML = "";
  });
}

window.addEventListener("DOMContentLoaded", async () => {
  bindAccountModalEvents();
  bindAnalyticsEvents();
  bindDocumentInputEvents();
  bindRewriteAndDeliverEvents();
  bindModalEvents();
  await fetchInitialState();
  await pollLogs();
  setInterval(pollLogs, 1200);
});
