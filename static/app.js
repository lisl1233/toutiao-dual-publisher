const state = {
  selectedAccount: "account_1",
  settings: null,
  sessions: { account_1: false, account_2: false },
  sessionDetails: { account_1: {}, account_2: {} },
  currentJobId: null,
  currentArticle: null,
  logCursor: 0,
};

function $(id) {
  return document.getElementById(id);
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
  } catch (_) {
    // Ignore transient network hiccups
  }
}

async function fetchInitialState() {
  const res = await fetch("/api/state");
  const data = await res.json();
  state.settings = data.settings;
  state.sessions = data.account_sessions;
  state.sessionDetails = data.account_session_details || { account_1: {}, account_2: {} };
  renderAccountsUI();
  syncSettingsForm();
}

function getSelectedAccountName() {
  if (!state.settings) return "所选头条号";
  return state.settings.accounts[state.selectedAccount]?.name || state.selectedAccount;
}

function renderAccountsUI() {
  if (!state.settings) return;
  ["account_1", "account_2"].forEach((accId) => {
    const acc = state.settings.accounts[accId];
    $("name_" + accId).textContent = acc.name;
    $("niche_" + accId).textContent = acc.niche;
    $("persona_" + accId).textContent = acc.persona_prompt;

    const badge = $("badge_" + accId);
    if (state.sessions[accId]) {
      const uname = state.sessionDetails?.[accId]?.username;
      badge.textContent = uname ? `已登录：${uname}` : "已保存登录态";
      badge.className = "session-badge ok";
    } else {
      badge.textContent = "首次需扫码";
      badge.className = "session-badge pending";
    }

    const card = $("card_" + accId);
    card.classList.toggle("active", state.selectedAccount === accId);
  });

  const curName = getSelectedAccountName();
  $("selectedAccountBanner").textContent = `当前投递目标：${curName}`;
  $("btnStartRewrite").textContent = `按【${curName}】风格改写并配图`;
  $("btnSaveDraft").textContent = `存入【${curName}】草稿箱预览（默认推荐）`;
  $("btnDirectPublish").textContent = `一键正式发布至【${curName}】`;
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

// Account switching & login & editing
function bindAccountEvents() {
  ["account_1", "account_2"].forEach((accId) => {
    $("card_" + accId).addEventListener("click", (e) => {
      if (e.target.closest("button")) return;
      state.selectedAccount = accId;
      renderAccountsUI();
    });
  });

  document.querySelectorAll("[data-login]").forEach((btn) => {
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

  document.querySelectorAll("[data-edit-account]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const accId = btn.getAttribute("data-edit-account");
      const acc = state.settings.accounts[accId];
      $("editAccountId").value = accId;
      $("editAccountName").value = acc.name;
      $("editAccountNiche").value = acc.niche;
      $("editAccountPersona").value = acc.persona_prompt;
      $("accountModal").classList.remove("hidden");
    });
  });

  $("btnSaveAccountModal").addEventListener("click", async () => {
    const accId = $("editAccountId").value;
    const payload = {
      accounts: {
        [accId]: {
          name: $("editAccountName").value.trim() || "头条账号",
          niche: $("editAccountNiche").value.trim() || "综合赛道",
          persona_prompt: $("editAccountPersona").value.trim(),
        },
      },
    };
    const res = await fetch("/api/settings", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    state.settings = data.settings;
    renderAccountsUI();
    $("accountModal").classList.add("hidden");
  });
}

// Drag & Drop + File Picker
function bindDocumentInputEvents() {
  const dropZone = $("dropZone");
  const fileInput = $("fileInput");
  const rawInput = $("rawTextInput");

  $("btnPickFile").addEventListener("click", () => fileInput.click());
  dropZone.addEventListener("click", (e) => {
    if (e.target.id !== "btnPickFile") fileInput.click();
  });

  dropZone.addEventListener("dragover", (e) => {
    e.preventDefault();
    dropZone.classList.add("dragover");
  });
  dropZone.addEventListener("dragleave", () => dropZone.classList.remove("dragover"));
  dropZone.addEventListener("drop", async (e) => {
    e.preventDefault();
    dropZone.classList.remove("dragover");
    if (e.dataTransfer.files && e.dataTransfer.files[0]) {
      await handleFileUpload(e.dataTransfer.files[0]);
    }
  });

  fileInput.addEventListener("change", async () => {
    if (fileInput.files && fileInput.files[0]) {
      await handleFileUpload(fileInput.files[0]);
      fileInput.value = "";
    }
  });

  rawInput.addEventListener("input", () => {
    $("docCharCounter").textContent = `当前 ${rawInput.value.trim().length} 字`;
  });

  $("chkAutoImages").addEventListener("change", (e) => {
    $("imageCountSelect").disabled = !e.target.checked;
  });
}

async function handleFileUpload(file) {
  const pill = $("fileParsedInfo");
  pill.classList.remove("hidden");
  pill.textContent = `正在解析 ${file.name}...`;

  const fd = new FormData();
  fd.append("file", file);
  try {
    const res = await fetch("/api/parse-file", { method: "POST", body: fd });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "文件解析失败");
    $("rawTextInput").value = data.text;
    $("docCharCounter").textContent = `当前 ${data.stats.char_count} 字`;
    pill.textContent = `已加载：${data.stats.filename}（${data.stats.char_count} 字）`;
  } catch (err) {
    pill.textContent = `解析失败：${err.message}`;
    alert(err.message);
  }
}

// Rewrite & Preview Rendering
function updateTitleCounter() {
  const len = $("articleTitleInput").value.trim().length;
  const badge = $("titleLenBadge");
  badge.textContent = `${len} / 30`;
  badge.style.color = len > 30 || len < 5 ? "#e11d48" : "#16a34a";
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
  $("rewriteStatsMeta").textContent = `适配账号：${curName} · 正文约 ${article.word_count || 0} 字`;

  // Backup titles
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

  // Cover card
  const hasCover = Boolean(article.cover_image_url);
  $("coverCard").classList.toggle("hidden", !hasCover);
  if (hasCover) {
    $("coverPreviewImg").src = article.cover_image_url;
    $("coverPromptInput").value = article.cover_prompt_en || "";
  }

  // Sections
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
          <div class="cover-img-wrap">
            <img src="${sec.image_url}" id="secImg_${idx}" alt="正文配图" />
          </div>
          <div class="cover-controls">
            <strong>第 ${idx + 1} 节正文插图</strong>
            <textarea class="section-prompt-input" rows="2">${sec.image_prompt_en || ""}</textarea>
            <div class="img-btn-row">
              <button type="button" class="btn btn-sm btn-secondary" data-redraw-sec="${idx}">AI 重绘插图</button>
              <label class="btn btn-sm btn-outline file-btn-label">
                换本地图
                <input type="file" accept="image/*" data-upload-sec="${idx}" hidden />
              </label>
            </div>
          </div>
        </div>
      `;
    }

    div.innerHTML = `
      <div class="section-item-header">
        <span class="section-num">第 ${idx + 1} 节</span>
        <input type="text" class="section-heading-input" value="${(sec.heading || "").replace(/"/g, "&quot;")}" placeholder="小标题（导语段可留空）" />
      </div>
      <textarea class="section-body-textarea" rows="5">${joinedParas}</textarea>
      ${imgHtml}
    `;
    container.appendChild(div);
  });

  // Bind section image redraw & upload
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
        btn.textContent = "AI 重绘插图";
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
        $("secImg_" + idx).src = data.image_url;
        state.currentArticle.sections[idx].image_local_path = data.local_path;
        state.currentArticle.sections[idx].image_url = data.image_url;
      } catch (err) {
        alert("替换本地配图失败：" + err.message);
      }
    });
  });

  $("previewSection").scrollIntoView({ behavior: "smooth", block: "start" });
}

function bindRewriteAndDeliverEvents() {
  $("articleTitleInput").addEventListener("input", updateTitleCounter);

  $("btnStartRewrite").addEventListener("click", async () => {
    const rawText = $("rawTextInput").value.trim();
    if (rawText.length < 50) {
      alert("请先拖入调研文档或粘贴至少 50 字以上的报告正文！");
      return;
    }

    const btn = $("btnStartRewrite");
    btn.disabled = true;
    const origLabel = btn.textContent;
    btn.textContent = "正在改写排版并生成配图，请稍候...";

    try {
      const res = await fetch("/api/rewrite", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          account_id: state.selectedAccount,
          raw_text: rawText,
          word_range: $("wordRangeSelect").value,
          auto_images: $("chkAutoImages").checked,
          image_count: parseInt($("imageCountSelect").value, 10),
          extra_note: $("extraNoteInput").value.trim(),
        }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "改写请求失败");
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

  // Cover redraw & upload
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
      $("coverPreviewImg").src = data.image_url;
      state.currentArticle.cover_local_path = data.local_path;
      state.currentArticle.cover_image_url = data.image_url;
    } catch (err) {
      alert(err.message);
    } finally {
      btn.disabled = false;
      btn.textContent = "AI 重绘封面";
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
      $("coverPreviewImg").src = data.image_url;
      state.currentArticle.cover_local_path = data.local_path;
      state.currentArticle.cover_image_url = data.image_url;
    } catch (err) {
      alert(err.message);
    }
  });

  // Deliver: Save Draft vs Direct Publish
  async function triggerDeliver(mode) {
    const edited = collectEditedArticleFromDOM();
    if (!edited || !state.currentJobId) return;

    const curName = getSelectedAccountName();
    if (mode === "publish") {
      const ok = confirm(`确定要将《${edited.title}》直接正式发布到【${curName}】吗？\n（若想先检查排版，建议点左侧“存入草稿箱预览”）`);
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

// Modals & Settings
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
    state.settings = data.settings;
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
          alert("已成功从 GitHub 同步最新代码！\n\n" + data.output + "\n\n提示：若涉及后端 Python 文件更新，重启一次黑色后台窗口即可生效。");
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
  bindAccountEvents();
  bindDocumentInputEvents();
  bindRewriteAndDeliverEvents();
  bindModalEvents();
  await fetchInitialState();
  await pollLogs();
  setInterval(pollLogs, 1200);
});
