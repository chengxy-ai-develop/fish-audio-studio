(() => {
  const TOKEN = document.body.dataset.token || "";

  const state = {
    view: "single",
    scriptUiMode: "text",
    voiceTab: "online",
    onlineVoices: [],
    constants: null,
    config: {},
    favorites: {},
    roleVoices: {},
    selectedRole: "",
    history: [],
    currentClip: null,
    refAudioBase64: "",
    refAudioName: "",
    voicePage: 1,
    voiceTotal: 0,
    voicePageSize: 24,
    isGenerating: false,
    pollTimer: null,
    peaks: [],
    scrubbing: false,
    hoverRatio: -1,
  };

  const ROLE_COLORS = ["#38BDF8", "#A78BFA", "#34D399", "#FB7185", "#FBBF24", "#60A5FA"];

  const $ = (id) => document.getElementById(id);
  const audioEl = $("audioEl");
  const canvas = $("waveformCanvas");
  const ctx = canvas.getContext("2d");

  function escapeHtml(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  async function apiGet(path) {
    const res = await fetch(path, { headers: { "X-Studio-Token": TOKEN } });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
    return data;
  }

  async function apiPost(path, payload = {}) {
    const res = await fetch(path, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-Studio-Token": TOKEN,
      },
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
    return data;
  }

  function toast(msg, type = "info") {
    const stack = $("toastStack");
    const el = document.createElement("div");
    el.className = `toast ${type}`;
    el.textContent = msg;
    stack.appendChild(el);
    setTimeout(() => {
      el.style.opacity = "0";
      setTimeout(() => el.remove(), 220);
    }, 3200);
  }

  function formatMMSS(sec) {
    const s = Math.max(0, Math.floor(sec || 0));
    const m = Math.floor(s / 60);
    const r = s % 60;
    return `${String(m).padStart(2, "0")}:${String(r).padStart(2, "0")}`;
  }

  function fillSelect(el, items, valueKey = null, labelKey = null) {
    el.innerHTML = "";
    items.forEach((item) => {
      const opt = document.createElement("option");
      opt.value = valueKey ? item[valueKey] : item;
      opt.textContent = labelKey ? item[labelKey] : item;
      el.appendChild(opt);
    });
  }

  // ---------------- 波形绘制、拖动搓碟与悬停气泡 ----------------
  function drawWaveform(progress = 0) {
    const dpr = window.devicePixelRatio || 1;
    const rect = canvas.getBoundingClientRect();
    const w = Math.max(200, Math.floor(rect.width));
    const h = Math.max(36, Math.floor(rect.height));
    if (canvas.width !== w * dpr || canvas.height !== h * dpr) {
      canvas.width = w * dpr;
      canvas.height = h * dpr;
    }
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);

    const bars = state.peaks.length
      ? state.peaks
      : Array.from({ length: 72 }, (_, i) => 0.12 + 0.08 * Math.sin(i * 0.5));
    const count = bars.length;
    const gap = 2;
    const barW = Math.max(2, (w - gap * (count - 1)) / count);
    const playedIdx = Math.floor(progress * count);

    const grad = ctx.createLinearGradient(0, 0, w, 0);
    grad.addColorStop(0, "#38BDF8");
    grad.addColorStop(1, "#6366F1");

    const isLight = document.documentElement.dataset.theme === "light";
    const idleColor = isLight ? "rgba(15, 23, 42, 0.16)" : "rgba(255, 255, 255, 0.16)";

    for (let i = 0; i < count; i++) {
      const amp = Math.max(0.08, Math.min(1, bars[i]));
      const bh = amp * (h - 10);
      const x = i * (barW + gap);
      const y = (h - bh) / 2;
      ctx.fillStyle = i <= playedIdx && state.peaks.length ? grad : idleColor;
      ctx.beginPath();
      ctx.roundRect(x, y, barW, bh, 2);
      ctx.fill();
    }

    // 悬停竖线指示
    if (state.hoverRatio >= 0 && state.hoverRatio <= 1 && audioEl.duration) {
      const hx = state.hoverRatio * w;
      ctx.strokeStyle = "rgba(56, 189, 248, 0.75)";
      ctx.lineWidth = 1.5;
      ctx.beginPath();
      ctx.moveTo(hx, 2);
      ctx.lineTo(hx, h - 2);
      ctx.stroke();
    }
  }

  async function decodeWaveform(url) {
    try {
      const res = await fetch(url);
      const buf = await res.arrayBuffer();
      const AudioCtx = window.AudioContext || window.webkitAudioContext;
      const ac = new AudioCtx();
      const decoded = await ac.decodeAudioData(buf);
      const raw = decoded.getChannelData(0);
      const bucketCount = 96;
      const blockSize = Math.max(1, Math.floor(raw.length / bucketCount));
      const peaks = [];
      let maxVal = 0.01;
      for (let i = 0; i < bucketCount; i++) {
        let sum = 0;
        const start = i * blockSize;
        for (let j = 0; j < blockSize && start + j < raw.length; j++) {
          sum += Math.abs(raw[start + j]);
        }
        const avg = sum / blockSize;
        peaks.push(avg);
        if (avg > maxVal) maxVal = avg;
      }
      state.peaks = peaks.map((v) => v / maxVal);
      ac.close();
      drawWaveform(0);
    } catch {
      state.peaks = Array.from({ length: 84 }, (_, i) => 0.25 + 0.55 * Math.abs(Math.sin(i * 0.35)));
      drawWaveform(0);
    }
  }

  async function loadAndPlayUrl(url, title, subtitle, autoplay = true) {
    const authedUrl = `${url}${url.includes("?") ? "&" : "?"}token=${encodeURIComponent(TOKEN)}`;
    audioEl.src = authedUrl;
    $("trackTitle").textContent = title;
    $("trackSub").textContent = subtitle;
    $("playPauseBtn").disabled = false;
    $("stopBtn").disabled = false;
    drawWaveform(0);
    decodeWaveform(authedUrl);
    if (autoplay) {
      try {
        await audioEl.play();
      } catch {
        // 自动播放受限时等待用户点击
      }
    }
  }

  function selectClip(clip, autoplay = false) {
    state.currentClip = clip;
    $("downloadAudioBtn").disabled = false;
    $("downloadSegmentsBtn").classList.toggle("hidden", !clip.has_segments);
    const sub = `${clip.model} · ${clip.voice_label} · ${clip.audio_format.toUpperCase()} · ${(clip.size_bytes / 1024).toFixed(1)} KB`;
    loadAndPlayUrl(clip.audio_url, clip.text_preview || "生成音频", sub, autoplay);
    renderHistory();
  }

  audioEl.addEventListener("play", () => { $("playPauseBtn").textContent = "❚❚"; });
  audioEl.addEventListener("pause", () => { $("playPauseBtn").textContent = "▶"; });
  audioEl.addEventListener("ended", () => {
    $("playPauseBtn").textContent = "▶";
    drawWaveform(1);
  });
  audioEl.addEventListener("timeupdate", () => {
    if (state.scrubbing) return;
    const dur = audioEl.duration || 0;
    const cur = audioEl.currentTime || 0;
    $("curTimeLabel").textContent = formatMMSS(cur);
    $("durTimeLabel").textContent = formatMMSS(dur);
    drawWaveform(dur > 0 ? cur / dur : 0);
  });
  audioEl.addEventListener("loadedmetadata", () => {
    $("durTimeLabel").textContent = formatMMSS(audioEl.duration || 0);
  });

  function ratioFromEvent(e) {
    const rect = canvas.getBoundingClientRect();
    return Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width));
  }

  function updateWaveTooltip(ratio) {
    const tip = $("waveTooltip");
    if (!audioEl.duration || ratio < 0) {
      tip.classList.add("hidden");
      return;
    }
    tip.textContent = formatMMSS(ratio * audioEl.duration);
    tip.style.left = `${ratio * 100}%`;
    tip.classList.remove("hidden");
  }

  canvas.addEventListener("pointerdown", (e) => {
    if (!audioEl.duration) return;
    state.scrubbing = true;
    canvas.setPointerCapture(e.pointerId);
    const ratio = ratioFromEvent(e);
    audioEl.currentTime = ratio * audioEl.duration;
    $("curTimeLabel").textContent = formatMMSS(audioEl.currentTime);
    drawWaveform(ratio);
    updateWaveTooltip(ratio);
  });

  canvas.addEventListener("pointermove", (e) => {
    const ratio = ratioFromEvent(e);
    state.hoverRatio = ratio;
    if (state.scrubbing && audioEl.duration) {
      audioEl.currentTime = ratio * audioEl.duration;
      $("curTimeLabel").textContent = formatMMSS(audioEl.currentTime);
      drawWaveform(ratio);
    } else {
      const dur = audioEl.duration || 0;
      drawWaveform(dur > 0 ? audioEl.currentTime / dur : 0);
    }
    updateWaveTooltip(ratio);
  });

  canvas.addEventListener("pointerup", (e) => {
    if (state.scrubbing) {
      state.scrubbing = false;
      canvas.releasePointerCapture(e.pointerId);
    }
  });

  canvas.addEventListener("pointerleave", () => {
    state.hoverRatio = -1;
    $("waveTooltip").classList.add("hidden");
    const dur = audioEl.duration || 0;
    drawWaveform(dur > 0 ? audioEl.currentTime / dur : 0);
  });

  $("playPauseBtn").addEventListener("click", () => {
    if (audioEl.paused) audioEl.play();
    else audioEl.pause();
  });

  $("stopBtn").addEventListener("click", () => {
    audioEl.pause();
    audioEl.currentTime = 0;
    drawWaveform(0);
  });

  $("playerVolRange").addEventListener("input", (e) => {
    audioEl.volume = parseFloat(e.target.value);
  });

  $("downloadAudioBtn").addEventListener("click", () => {
    if (!state.currentClip) return;
    const url = `${state.currentClip.audio_url}?download=1&token=${encodeURIComponent(TOKEN)}`;
    const a = document.createElement("a");
    a.href = url;
    a.click();
    toast("已开始下载音频文件", "success");
  });

  $("downloadSegmentsBtn").addEventListener("click", () => {
    if (!state.currentClip || !state.currentClip.segments_zip_url) return;
    const url = `${state.currentClip.segments_zip_url}?token=${encodeURIComponent(TOKEN)}`;
    const a = document.createElement("a");
    a.href = url;
    a.click();
    toast("已开始打包下载分轨 ZIP", "success");
  });

  // ---------------- 导航与主题 ----------------
  const VIEW_TITLES = {
    single: "单人配音工作室",
    script: "多角色剧本配音",
    voices: "Fish Audio 音色库",
    history: "生成历史",
    settings: "设置与调试日志",
  };

  function switchView(viewName) {
    state.view = viewName;
    document.querySelectorAll(".nav-item").forEach((b) => {
      b.classList.toggle("active", b.dataset.view === viewName);
    });
    document.querySelectorAll(".view").forEach((v) => {
      v.classList.toggle("active", v.id === `view-${viewName}`);
    });
    $("viewTitle").textContent = VIEW_TITLES[viewName] || "Fish Audio Studio";
  }

  document.querySelectorAll(".nav-item").forEach((btn) => {
    btn.addEventListener("click", () => switchView(btn.dataset.view));
  });

  $("jumpVoicesBtn").addEventListener("click", () => switchView("voices"));
  $("toggleParamsBtn").addEventListener("click", () => $("paramsDrawer").classList.toggle("hidden"));

  $("themeToggleBtn").addEventListener("click", () => {
    const cur = document.documentElement.dataset.theme;
    const next = cur === "dark" ? "light" : "dark";
    document.documentElement.dataset.theme = next;
    $("themeIcon").textContent = next === "dark" ? "🌙" : "☀️";
    $("themeLabel").textContent = next === "dark" ? "深色工作室" : "浅色工作台";
    drawWaveform(audioEl.duration ? audioEl.currentTime / audioEl.duration : 0);
    saveConfigNow();
  });

  // ---------------- 配置同步 ----------------
  function updateApiPill() {
    const hasKey = Boolean($("apiKeyInput").value.trim());
    $("apiStatusPill").classList.toggle("ok", hasKey);
    $("apiStatusText").textContent = hasKey ? "API Key 已就绪" : "未配置 Key";
  }

  function collectConfig() {
    const synthRadio = document.querySelector('input[name="scriptSynthMode"]:checked');
    return {
      remember_key: $("rememberKeyCheck").checked,
      api_key: $("rememberKeyCheck").checked ? $("apiKeyInput").value.trim() : "",
      persist_history: $("persistHistoryCheck").checked,
      output_dir: $("outputDirInput").value.trim(),
      proxy_url: $("proxyUrlInput").value.trim(),
      theme: document.documentElement.dataset.theme,
      model: $("modelSelect").value,
      format: $("formatSelect").value,
      mp3_bitrate: $("bitrateSelect").value,
      sample_rate: $("sampleRateSelect").value,
      latency: $("latencySelect").value,
      normalize: $("normalizeCheck").checked,
      autoplay: $("autoplayCheck").checked,
      seed: $("seedInput").value.trim(),
      speed: parseFloat($("speedRange").value),
      volume: parseFloat($("volumeRange").value),
      temperature: parseFloat($("tempRange").value),
      top_p: parseFloat($("topPRange").value),
      chunk_length: parseInt($("chunkRange").value, 10),
      reference_id: $("singleRefIdInput").value.trim(),
      script_synth_mode: synthRadio ? synthRadio.value : "native",
      pause_ms: parseInt($("pauseMsSelect").value, 10),
      single_text: $("singleTextInput").value,
      script_text: $("scriptTextInput").value,
      role_voices: state.roleVoices,
      favorite_voices: state.favorites,
    };
  }

  let saveTimer = null;
  function saveConfigSoon() {
    clearTimeout(saveTimer);
    saveTimer = setTimeout(saveConfigNow, 600);
  }

  async function saveConfigNow() {
    try {
      await apiPost("/api/config", collectConfig());
    } catch {
      // 忽略静默保存失败
    }
  }

  function refreshFavoritesUI() {
    const keys = Object.keys(state.favorites);
    $("favTabCount").textContent = String(keys.length);
    const sSel = $("singleFavSelect");
    const rSel = $("roleFavPick");
    sSel.innerHTML = `<option value="">★ 收藏夹 (${keys.length})</option>`;
    rSel.innerHTML = `<option value="">填入收藏</option>`;
    keys.forEach((label) => {
      const o1 = document.createElement("option");
      o1.value = state.favorites[label];
      o1.textContent = label;
      sSel.appendChild(o1);

      const o2 = document.createElement("option");
      o2.value = label;
      o2.textContent = label;
      rSel.appendChild(o2);
    });
    if (state.voiceTab === "favorites") renderFavoriteCards();
  }

  $("singleFavSelect").addEventListener("change", (e) => {
    if (e.target.value) {
      $("singleRefIdInput").value = e.target.value;
      saveConfigSoon();
      toast("已切换为收藏音色", "success");
    }
  });

  $("clearSingleRefBtn").addEventListener("click", () => {
    $("singleRefIdInput").value = "";
    $("singleFavSelect").value = "";
    saveConfigSoon();
  });

  // ---------------- 参数滑块与预设 ----------------
  function syncSliderLabels() {
    $("speedVal").textContent = `${parseFloat($("speedRange").value).toFixed(2)}x`;
    const vol = parseInt($("volumeRange").value, 10);
    $("volumeVal").textContent = `${vol > 0 ? "+" : ""}${vol}dB`;
    $("tempVal").textContent = parseFloat($("tempRange").value).toFixed(2);
    $("topPVal").textContent = parseFloat($("topPRange").value).toFixed(2);
    $("chunkVal").textContent = $("chunkRange").value;
    $("bitrateSelect").disabled = $("formatSelect").value !== "mp3";
  }

  ["speedRange", "volumeRange", "tempRange", "topPRange", "chunkRange", "formatSelect", "pauseMsSelect"].forEach((id) => {
    $(id).addEventListener("input", () => {
      syncSliderLabels();
      saveConfigSoon();
    });
  });

  const PRESETS = {
    balanced: { speed: 1.0, volume: 0, temperature: 0.7, top_p: 0.7, latency: "balanced", chunk_length: 200 },
    narrator: { speed: 0.95, volume: 0, temperature: 0.45, top_p: 0.6, latency: "normal", chunk_length: 240 },
    expressive: { speed: 1.05, volume: 1, temperature: 0.9, top_p: 0.85, latency: "balanced", chunk_length: 180 },
    fast: { speed: 1.1, volume: 0, temperature: 0.65, top_p: 0.7, latency: "low", chunk_length: 150 },
  };

  document.querySelectorAll(".preset-chip").forEach((btn) => {
    btn.addEventListener("click", () => {
      const p = PRESETS[btn.dataset.preset];
      if (!p) return;
      $("speedRange").value = p.speed;
      $("volumeRange").value = p.volume;
      $("tempRange").value = p.temperature;
      $("topPRange").value = p.top_p;
      $("latencySelect").value = p.latency;
      $("chunkRange").value = p.chunk_length;
      syncSliderLabels();
      saveConfigSoon();
      toast(`已应用参数预设：${btn.textContent}`, "success");
    });
  });

  $("resetParamsBtn").addEventListener("click", () => {
    const d = state.constants.defaults;
    $("formatSelect").value = d.format;
    $("bitrateSelect").value = d.mp3_bitrate;
    $("sampleRateSelect").value = d.sample_rate;
    $("latencySelect").value = d.latency;
    $("normalizeCheck").checked = d.normalize;
    $("seedInput").value = "";
    $("speedRange").value = d.speed;
    $("volumeRange").value = d.volume;
    $("tempRange").value = d.temperature;
    $("topPRange").value = d.top_p;
    $("chunkRange").value = d.chunk_length;
    syncSliderLabels();
    saveConfigSoon();
    toast("参数已重置为默认");
  });

  // ---------------- 情绪标签与字数 ----------------
  function insertAtCursor(textarea, text) {
    const start = textarea.selectionStart;
    const end = textarea.selectionEnd;
    const val = textarea.value;
    textarea.value = val.slice(0, start) + text + val.slice(end);
    textarea.selectionStart = textarea.selectionEnd = start + text.length;
    textarea.focus();
    updateCounters();
    saveConfigSoon();
  }

  function buildEmotionBars(tags) {
    ["singleEmotionBar", "scriptEmotionBar"].forEach((barId) => {
      const bar = $(barId);
      const target = barId === "singleEmotionBar" ? $("singleTextInput") : $("scriptTextInput");
      bar.innerHTML = "";
      tags.forEach(({ label, tag }) => {
        const b = document.createElement("button");
        b.className = "tag-pill";
        b.textContent = label;
        b.title = `插入 ${tag}`;
        b.addEventListener("click", () => insertAtCursor(target, tag));
        bar.appendChild(b);
      });
    });
  }

  function updateCounters() {
    $("singleCharCount").textContent = `${$("singleTextInput").value.trim().length} 字`;
    $("scriptCharCount").textContent = `${$("scriptTextInput").value.trim().length} 字`;
  }

  $("singleTextInput").addEventListener("input", () => { updateCounters(); saveConfigSoon(); });
  $("scriptTextInput").addEventListener("input", () => { updateCounters(); saveConfigSoon(); });

  // ---------------- 拖拽参考音频 ----------------
  function handleRefFile(file) {
    if (!file) return;
    const reader = new FileReader();
    reader.onload = () => {
      const dataUrl = String(reader.result || "");
      const idx = dataUrl.indexOf(",");
      state.refAudioBase64 = idx >= 0 ? dataUrl.slice(idx + 1) : "";
      state.refAudioName = file.name;
      $("refFileStatus").textContent = `✅ 已加载参考音频: ${file.name} (${(file.size / 1024).toFixed(1)} KB)`;
      toast(`已加载本地参考音频：${file.name}`, "success");
    };
    reader.readAsDataURL(file);
  }

  $("pickRefFileBtn").addEventListener("click", () => $("refFileInput").click());
  $("refFileInput").addEventListener("change", (e) => handleRefFile(e.target.files[0]));
  $("clearRefFileBtn").addEventListener("click", () => {
    state.refAudioBase64 = "";
    state.refAudioName = "";
    $("refFileInput").value = "";
    $("refTextInput").value = "";
    $("refFileStatus").textContent = "📂 将本地参考音频拖放到此处，或点击右侧「选择音频」";
  });

  const dz = $("refDropzone");
  dz.addEventListener("dragover", (e) => { e.preventDefault(); dz.classList.add("dragover"); });
  dz.addEventListener("dragleave", () => dz.classList.remove("dragover"));
  dz.addEventListener("drop", (e) => {
    e.preventDefault();
    dz.classList.remove("dragover");
    if (e.dataTransfer.files && e.dataTransfer.files[0]) {
      handleRefFile(e.dataTransfer.files[0]);
    }
  });

  // ---------------- 多角色剧本管理 ----------------
  function renderCastChips() {
    const wrap = $("castChips");
    wrap.innerHTML = "";
    const roles = Object.keys(state.roleVoices);
    roles.forEach((role, idx) => {
      const [vid, note] = state.roleVoices[role];
      const chip = document.createElement("div");
      chip.className = `cast-chip ${state.selectedRole === role ? "active" : ""}`;
      const color = ROLE_COLORS[idx % ROLE_COLORS.length];
      chip.innerHTML = `<span class="cast-dot" style="background:${color}"></span><strong>${escapeHtml(role)}</strong><span class="muted">${vid ? escapeHtml(vid.slice(0, 8)) + "…" : "未配置"}</span>`;
      chip.title = note || vid || "未配置音色";
      chip.addEventListener("click", () => {
        state.selectedRole = role;
        $("roleNameInput").value = role;
        $("roleVoiceIdInput").value = vid || "";
        $("roleNoteInput").value = note || "";
        renderCastChips();
      });
      wrap.appendChild(chip);
    });
  }

  $("roleFavPick").addEventListener("change", (e) => {
    const label = e.target.value;
    if (label && state.favorites[label]) {
      $("roleVoiceIdInput").value = state.favorites[label];
      $("roleNoteInput").value = label;
    }
  });

  $("saveRoleBtn").addEventListener("click", () => {
    const role = $("roleNameInput").value.trim();
    const vid = $("roleVoiceIdInput").value.trim();
    const note = $("roleNoteInput").value.trim() || (vid ? "已配置" : "待配置");
    if (!role) return toast("请输入角色名称", "error");
    state.roleVoices[role] = [vid, note];
    state.selectedRole = role;
    renderCastChips();
    if (state.scriptUiMode === "cards") renderDialogueCards();
    saveConfigSoon();
    toast(`已更新角色「${role}」`, "success");
  });

  $("deleteRoleBtn").addEventListener("click", () => {
    const role = $("roleNameInput").value.trim() || state.selectedRole;
    if (!role || !state.roleVoices[role]) return;
    delete state.roleVoices[role];
    state.selectedRole = "";
    $("roleNameInput").value = "";
    $("roleVoiceIdInput").value = "";
    $("roleNoteInput").value = "";
    renderCastChips();
    saveConfigSoon();
  });

  $("extractRolesBtn").addEventListener("click", async () => {
    try {
      const data = await apiPost("/api/script/extract", { script: $("scriptTextInput").value });
      let added = 0;
      (data.roles || []).forEach((r) => {
        if (!state.roleVoices[r]) {
          state.roleVoices[r] = ["", "待配置"];
          added++;
        }
      });
      renderCastChips();
      saveConfigSoon();
      toast(`识别到 ${data.roles.length} 个角色（新增 ${added} 个）`, "success");
    } catch (err) {
      toast(err.message, "error");
    }
  });

  // 可视化对话卡片模式（支持单句试听/重生成 + 上下排序）
  function scriptToLines() {
    const lines = [];
    $("scriptTextInput").value.split(/\r?\n/).forEach((raw) => {
      const t = raw.trim();
      if (!t || t.startsWith("#")) return;
      const m = t.match(/^([^:：]{1,30})[：:]\s*(.+)$/);
      if (m) lines.push({ role: m[1].trim(), text: m[2].trim() });
      else if (lines.length) lines[lines.length - 1].text += " " + t;
    });
    return lines;
  }

  function syncCardsToScript() {
    const rows = Array.from(document.querySelectorAll(".dialogue-item"));
    const out = rows
      .map((row) => {
        const r = row.querySelector("select").value;
        const txt = row.querySelector("input").value.trim();
        return txt ? `${r}：${txt}` : "";
      })
      .filter(Boolean)
      .join("\n");
    $("scriptTextInput").value = out;
    updateCounters();
    saveConfigSoon();
  }

  async function previewSingleDialogueLine(role, text, triggerBtn) {
    if (state.isGenerating) return toast("当前正在合成，请稍候", "error");
    const apiKey = $("apiKeyInput").value.trim();
    if (!apiKey) {
      toast("请先在「设置与日志」填入 API Key", "error");
      switchView("settings");
      return;
    }
    const rv = state.roleVoices[role];
    const refId = rv ? rv[0] : "";
    if (!refId) {
      toast(`角色「${role}」尚未配置音色 ID`, "error");
      return;
    }
    if (!text.trim()) return toast("该行台词为空", "error");

    triggerBtn.disabled = true;
    const origTxt = triggerBtn.textContent;
    triggerBtn.textContent = "…";
    try {
      const res = await apiPost("/api/synthesize", {
        api_key: apiKey,
        proxy_url: $("proxyUrlInput").value.trim(),
        mode: "single",
        model: $("modelSelect").value,
        format: $("formatSelect").value,
        text: text.trim(),
        reference_id: refId,
        voice_label: `单句:${role}`,
        params: collectParamsObj(),
      });
      if (res.clip) {
        state.history.unshift(res.clip);
        selectClip(res.clip, true);
        toast(`单句试听完成（${role}）`, "success");
      }
    } catch (err) {
      toast(err.message, "error");
    } finally {
      triggerBtn.disabled = false;
      triggerBtn.textContent = origTxt;
    }
  }

  function renderDialogueCards() {
    const wrap = $("dialogueCardsContainer");
    const lines = scriptToLines();
    const roles = Object.keys(state.roleVoices);
    lines.forEach((l) => { if (!roles.includes(l.role)) roles.push(l.role); });
    if (!roles.length) roles.push("旁白");

    wrap.innerHTML = "";
    lines.forEach((line, idx) => {
      const item = document.createElement("div");
      item.className = "dialogue-item";

      const sel = document.createElement("select");
      roles.forEach((r) => {
        const o = document.createElement("option");
        o.value = r;
        o.textContent = r;
        if (r === line.role) o.selected = true;
        sel.appendChild(o);
      });

      const inp = document.createElement("input");
      inp.type = "text";
      inp.value = line.text;

      const playLineBtn = document.createElement("button");
      playLineBtn.className = "btn btn-ghost btn-sm";
      playLineBtn.textContent = "▶";
      playLineBtn.title = "单句试听 / 重新生成这一句";

      const upBtn = document.createElement("button");
      upBtn.className = "btn btn-ghost btn-sm";
      upBtn.textContent = "↑";
      upBtn.title = "上移";
      upBtn.disabled = idx === 0;

      const downBtn = document.createElement("button");
      downBtn.className = "btn btn-ghost btn-sm";
      downBtn.textContent = "↓";
      downBtn.title = "下移";
      downBtn.disabled = idx === lines.length - 1;

      const del = document.createElement("button");
      del.className = "btn btn-ghost btn-sm";
      del.textContent = "✕";
      del.title = "删除该句";

      sel.addEventListener("change", syncCardsToScript);
      inp.addEventListener("input", syncCardsToScript);
      playLineBtn.addEventListener("click", () =>
        previewSingleDialogueLine(sel.value, inp.value, playLineBtn)
      );
      upBtn.addEventListener("click", () => {
        if (idx > 0) {
          const arr = scriptToLines();
          [arr[idx - 1], arr[idx]] = [arr[idx], arr[idx - 1]];
          $("scriptTextInput").value = arr.map((x) => `${x.role}：${x.text}`).join("\n");
          renderDialogueCards();
          saveConfigSoon();
        }
      });
      downBtn.addEventListener("click", () => {
        const arr = scriptToLines();
        if (idx < arr.length - 1) {
          [arr[idx + 1], arr[idx]] = [arr[idx], arr[idx + 1]];
          $("scriptTextInput").value = arr.map((x) => `${x.role}：${x.text}`).join("\n");
          renderDialogueCards();
          saveConfigSoon();
        }
      });
      del.addEventListener("click", () => {
        item.remove();
        syncCardsToScript();
        renderDialogueCards();
      });

      item.append(sel, inp, playLineBtn, upBtn, downBtn, del);
      wrap.appendChild(item);
    });
  }

  document.querySelectorAll(".seg-btn[data-script-ui]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const mode = btn.dataset.scriptUi;
      state.scriptUiMode = mode;
      document.querySelectorAll(".seg-btn[data-script-ui]").forEach((b) =>
        b.classList.toggle("active", b === btn)
      );
      if (mode === "cards") {
        $("scriptTextInput").classList.add("hidden");
        $("dialogueCardsContainer").classList.remove("hidden");
        $("addDialogueLineBtn").classList.remove("hidden");
        renderDialogueCards();
      } else {
        $("scriptTextInput").classList.remove("hidden");
        $("dialogueCardsContainer").classList.add("hidden");
        $("addDialogueLineBtn").classList.add("hidden");
      }
    });
  });

  $("addDialogueLineBtn").addEventListener("click", () => {
    const roles = Object.keys(state.roleVoices);
    const r = roles[0] || "小明";
    const cur = $("scriptTextInput").value.trim();
    $("scriptTextInput").value = (cur ? cur + "\n" : "") + `${r}：新台词`;
    renderDialogueCards();
    updateCounters();
  });

  $("previewScriptBtn").addEventListener("click", async () => {
    try {
      const data = await apiPost("/api/script/preview", {
        script: $("scriptTextInput").value,
        role_voices: state.roleVoices,
      });
      const mapLines = data.ordered_roles.map((r, i) => `  speaker:${i} -> ${r} (${data.reference_ids[i]})`).join("\n");
      $("previewModalContent").textContent = `角色映射:\n${mapLines}\n\n发送给 API 的 text:\n${data.formatted_text}`;
      $("previewModal").classList.remove("hidden");
    } catch (err) {
      toast(err.message, "error");
    }
  });

  $("closePreviewModal").addEventListener("click", () => $("previewModal").classList.add("hidden"));

  $("importScriptBtn").addEventListener("click", () => $("importScriptInput").click());
  $("importScriptInput").addEventListener("change", (e) => {
    const file = e.target.files[0];
    if (!file) return;
    const reader = new FileReader();
    reader.onload = () => {
      const txt = String(reader.result || "");
      if (file.name.toLowerCase().endsWith(".json")) {
        try {
          const obj = JSON.parse(txt);
          $("scriptTextInput").value = obj.script || "";
          if (obj.roles) {
            Object.entries(obj.roles).forEach(([r, info]) => {
              state.roleVoices[r] = [info.voice_id || "", info.note || ""];
            });
            renderCastChips();
          }
        } catch {
          return toast("JSON 工程文件解析失败", "error");
        }
      } else {
        $("scriptTextInput").value = txt;
      }
      if (state.scriptUiMode === "cards") renderDialogueCards();
      updateCounters();
      saveConfigSoon();
      toast(`已导入剧本：${file.name}`, "success");
    };
    reader.readAsText(file, "utf-8");
  });

  $("exportScriptBtn").addEventListener("click", () => {
    const payload = {
      version: 1,
      roles: Object.fromEntries(
        Object.entries(state.roleVoices).map(([r, [v, n]]) => [r, { voice_id: v, note: n }])
      ),
      script: $("scriptTextInput").value,
    };
    const blob = new Blob([JSON.stringify(payload, null, 2)], { type: "application/json" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = `fish_script_${Date.now()}.json`;
    a.click();
    toast("已导出剧本工程 (.json)", "success");
  });

  // ---------------- 音色库（在线发现 + 我的收藏） ----------------
  document.querySelectorAll(".seg-btn[data-voice-tab]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.voiceTab = btn.dataset.voiceTab;
      document.querySelectorAll(".seg-btn[data-voice-tab]").forEach((b) =>
        b.classList.toggle("active", b === btn)
      );
      if (state.voiceTab === "favorites") {
        $("onlineSearchControls").classList.add("hidden");
        $("voiceResultSummary").textContent = `已收藏 ${Object.keys(state.favorites).length} 个常用音色`;
        renderFavoriteCards();
      } else {
        $("onlineSearchControls").classList.remove("hidden");
        renderVoiceGrid(state.onlineVoices);
      }
    });
  });

  async function fetchVoices(page = 1) {
    const apiKey = $("apiKeyInput").value.trim();
    if (!apiKey) {
      toast("请先在「设置与日志」填入 API Key", "error");
      switchView("settings");
      return;
    }
    $("searchVoicesBtn").disabled = true;
    try {
      const data = await apiPost("/api/voices", {
        api_key: apiKey,
        proxy_url: $("proxyUrlInput").value.trim(),
        title: $("voiceSearchInput").value.trim(),
        language: $("voiceLangSelect").value,
        sort_by: $("voiceSortSelect").value,
        only_self: $("voiceOnlySelf").checked,
        page,
        page_size: state.voicePageSize,
      });
      state.voicePage = data.page;
      state.voiceTotal = data.total;
      state.onlineVoices = data.items || [];
      const totalPages = Math.max(1, Math.ceil(data.total / state.voicePageSize));
      $("voicePageText").textContent = `${data.page} / ${totalPages}`;
      $("voicePrevBtn").disabled = data.page <= 1;
      $("voiceNextBtn").disabled = data.page >= totalPages;
      $("voiceResultSummary").textContent = `共找到约 ${data.total} 个音色，当前显示 ${state.onlineVoices.length} 个`;
      if (state.voiceTab === "online") renderVoiceGrid(state.onlineVoices);
    } catch (err) {
      toast(err.message, "error");
    } finally {
      $("searchVoicesBtn").disabled = false;
    }
  }

  function renderFavoriteCards() {
    const grid = $("voiceGrid");
    const entries = Object.entries(state.favorites);
    if (!entries.length) {
      grid.innerHTML = `<div class="empty-state"><div class="empty-icon">⭐</div><p>暂无收藏音色</p><span class="muted">在「在线发现」中点击音色卡片的 ☆ 收藏按钮即可加入这里</span></div>`;
      return;
    }
    grid.innerHTML = "";
    entries.forEach(([label, vid]) => {
      const card = document.createElement("div");
      card.className = "voice-card";
      card.innerHTML = `
        <div class="vc-top">
          <div class="vc-title">${escapeHtml(label)}</div>
          <button class="btn btn-ghost btn-sm unfav-btn">✕ 移除</button>
        </div>
        <div class="vc-badges"><span class="vc-badge">${escapeHtml(vid.slice(0, 12))}…</span></div>
        <div class="vc-actions">
          <button class="btn btn-primary btn-sm use-single-btn">设为单人</button>
          <button class="btn btn-ghost btn-sm use-role-btn">填给当前角色</button>
          <button class="btn btn-ghost btn-sm copy-id-btn">复制 ID</button>
        </div>
      `;
      card.querySelector(".unfav-btn").addEventListener("click", () => {
        delete state.favorites[label];
        refreshFavoritesUI();
        saveConfigSoon();
        toast(`已移除收藏：${label}`);
      });
      card.querySelector(".use-single-btn").addEventListener("click", () => {
        $("singleRefIdInput").value = vid;
        saveConfigSoon();
        switchView("single");
        toast(`单人音色已设为：${label}`, "success");
      });
      card.querySelector(".use-role-btn").addEventListener("click", () => {
        $("roleVoiceIdInput").value = vid;
        $("roleNoteInput").value = label;
        switchView("script");
        toast(`已填入角色音色输入框：${label}`, "success");
      });
      card.querySelector(".copy-id-btn").addEventListener("click", () => {
        navigator.clipboard?.writeText(vid);
        toast("已复制音色 ID", "success");
      });
      grid.appendChild(card);
    });
  }

  function renderVoiceGrid(items) {
    const grid = $("voiceGrid");
    if (!items.length) {
      grid.innerHTML = `<div class="empty-state"><div class="empty-icon">🔍</div><p>未找到匹配的音色</p></div>`;
      return;
    }
    grid.innerHTML = "";
    items.forEach((v) => {
      const card = document.createElement("div");
      card.className = "voice-card";
      const label = `${v.title} (${v.id.slice(0, 8)}...)`;
      const isFav = Object.values(state.favorites).includes(v.id);
      const langs = (v.languages || [])
        .map((l) => `<span class="vc-badge">${escapeHtml(l)}</span>`)
        .join("");

      card.innerHTML = `
        <div class="vc-top">
          <div class="vc-title">${escapeHtml(v.title)}</div>
          <button class="btn btn-ghost btn-sm fav-btn">${isFav ? "★ 已收藏" : "☆ 收藏"}</button>
        </div>
        <div class="vc-badges">${langs}<span class="vc-badge">${escapeHtml(v.id.slice(0, 8))}…</span></div>
        <div class="vc-desc">${escapeHtml(v.description || "暂无音色简介")}</div>
        <div class="vc-actions">
          <button class="btn btn-ghost btn-sm preview-btn" ${v.sample_url ? "" : "disabled"}>▶ 试听</button>
          <button class="btn btn-primary btn-sm use-single-btn">设为单人</button>
          <button class="btn btn-ghost btn-sm use-role-btn">填给角色</button>
        </div>
      `;

      card.querySelector(".fav-btn").addEventListener("click", (e) => {
        if (Object.values(state.favorites).includes(v.id)) {
          for (const [k, id] of Object.entries(state.favorites)) {
            if (id === v.id) delete state.favorites[k];
          }
          e.target.textContent = "☆ 收藏";
          toast(`已取消收藏：${v.title}`);
        } else {
          state.favorites[label] = v.id;
          e.target.textContent = "★ 已收藏";
          toast(`已收藏音色：${v.title}`, "success");
        }
        refreshFavoritesUI();
        saveConfigSoon();
      });

      card.querySelector(".preview-btn").addEventListener("click", async (e) => {
        const b = e.target;
        b.disabled = true;
        try {
          const res = await apiPost("/api/voice-preview", {
            sample_url: v.sample_url,
            api_key: $("apiKeyInput").value.trim(),
            proxy_url: $("proxyUrlInput").value.trim(),
          });
          await loadAndPlayUrl(res.audio_url, `试听: ${v.title}`, `音色 ID: ${v.id}`, true);
        } catch (err) {
          toast(err.message, "error");
        } finally {
          b.disabled = false;
        }
      });

      card.querySelector(".use-single-btn").addEventListener("click", () => {
        $("singleRefIdInput").value = v.id;
        saveConfigSoon();
        switchView("single");
        toast(`单人音色已设为：${v.title}`, "success");
      });

      card.querySelector(".use-role-btn").addEventListener("click", () => {
        $("roleVoiceIdInput").value = v.id;
        $("roleNoteInput").value = v.title;
        switchView("script");
        toast(`已填入角色音色输入框：${v.title}`, "success");
      });

      grid.appendChild(card);
    });
  }

  $("searchVoicesBtn").addEventListener("click", () => fetchVoices(1));
  $("voiceSearchInput").addEventListener("keydown", (e) => { if (e.key === "Enter") fetchVoices(1); });
  $("voicePrevBtn").addEventListener("click", () => fetchVoices(state.voicePage - 1));
  $("voiceNextBtn").addEventListener("click", () => fetchVoices(state.voicePage + 1));

  // ---------------- 历史记录 ----------------
  function renderHistory() {
    $("historyCountBadge").textContent = String(state.history.length);
    const list = $("historyList");
    if (!state.history.length) {
      list.innerHTML = `<div class="empty-state"><div class="empty-icon">🎙️</div><p>暂无生成记录</p></div>`;
      return;
    }
    list.innerHTML = "";
    state.history.forEach((clip) => {
      const row = document.createElement("div");
      row.className = `history-row ${state.currentClip && state.currentClip.clip_id === clip.clip_id ? "active" : ""}`;
      const segBtnHtml = clip.has_segments
        ? `<button class="btn btn-ghost btn-sm seg-h" title="打包下载分轨 ZIP">📦 分轨</button>`
        : "";
      row.innerHTML = `
        <div class="hr-info">
          <div class="hr-title">${escapeHtml(clip.text_preview)}</div>
          <div class="hr-meta">[${escapeHtml(clip.timestamp)}] ${escapeHtml(clip.model)} · ${escapeHtml(clip.voice_label)} · ${escapeHtml(clip.audio_format.toUpperCase())} · ${formatMMSS(clip.duration_sec)} · ${(clip.size_bytes / 1024).toFixed(1)} KB</div>
        </div>
        <div class="btn-group">
          <button class="btn btn-ghost btn-sm play-h">▶ 播放</button>
          <button class="btn btn-ghost btn-sm restore-h">↺ 回填参数</button>
          ${segBtnHtml}
          <button class="btn btn-ghost btn-sm dl-h" title="下载音频">⬇</button>
          <button class="btn btn-ghost btn-sm del-h" title="删除">✕</button>
        </div>
      `;
      row.querySelector(".play-h").addEventListener("click", () => selectClip(clip, true));
      row.querySelector(".restore-h").addEventListener("click", () => restoreFromClip(clip));
      const segBtn = row.querySelector(".seg-h");
      if (segBtn) {
        segBtn.addEventListener("click", () => {
          const a = document.createElement("a");
          a.href = `${clip.segments_zip_url}?token=${encodeURIComponent(TOKEN)}`;
          a.click();
        });
      }
      row.querySelector(".dl-h").addEventListener("click", () => {
        const a = document.createElement("a");
        a.href = `${clip.audio_url}?download=1&token=${encodeURIComponent(TOKEN)}`;
        a.click();
      });
      row.querySelector(".del-h").addEventListener("click", async () => {
        await apiPost("/api/history/delete", { clip_id: clip.clip_id });
        state.history = state.history.filter((c) => c.clip_id !== clip.clip_id);
        renderHistory();
      });
      list.appendChild(row);
    });
  }

  function restoreFromClip(clip) {
    const s = clip.payload_snapshot || {};
    $("modelSelect").value = clip.model;
    $("formatSelect").value = clip.audio_format;
    if (s.mp3_bitrate) $("bitrateSelect").value = String(s.mp3_bitrate);
    $("sampleRateSelect").value = s.sample_rate ? String(s.sample_rate) : "默认";
    if (s.latency) $("latencySelect").value = s.latency;
    if (typeof s.normalize === "boolean") $("normalizeCheck").checked = s.normalize;
    $("seedInput").value = s.seed !== undefined ? String(s.seed) : "";
    if (s.temperature !== undefined) $("tempRange").value = s.temperature;
    if (s.top_p !== undefined) $("topPRange").value = s.top_p;
    if (s.chunk_length !== undefined) $("chunkRange").value = s.chunk_length;
    if (s.prosody) {
      if (s.prosody.speed !== undefined) $("speedRange").value = s.prosody.speed;
      if (s.prosody.volume !== undefined) $("volumeRange").value = s.prosody.volume;
    }
    syncSliderLabels();

    if (clip.is_script) {
      $("scriptTextInput").value = clip.raw_text;
      if (clip.role_voices_snapshot && Object.keys(clip.role_voices_snapshot).length) {
        state.roleVoices = JSON.parse(JSON.stringify(clip.role_voices_snapshot));
        renderCastChips();
      }
      switchView("script");
    } else {
      $("singleTextInput").value = clip.raw_text;
      $("singleRefIdInput").value = typeof s.reference_id === "string" ? s.reference_id : "";
      switchView("single");
    }
    updateCounters();
    toast(`已回填 [${clip.timestamp}] 的参数与文本`, "success");
  }

  // ---------------- 合成主流程 ----------------
  function collectParamsObj() {
    return {
      mp3_bitrate: $("bitrateSelect").value,
      sample_rate: $("sampleRateSelect").value,
      latency: $("latencySelect").value,
      normalize: $("normalizeCheck").checked,
      seed: $("seedInput").value.trim(),
      speed: parseFloat($("speedRange").value),
      volume: parseFloat($("volumeRange").value),
      temperature: parseFloat($("tempRange").value),
      top_p: parseFloat($("topPRange").value),
      chunk_length: parseInt($("chunkRange").value, 10),
    };
  }

  function startStatusPolling() {
    clearInterval(state.pollTimer);
    state.pollTimer = setInterval(async () => {
      try {
        const res = await apiGet("/api/status");
        if (res.status && res.status.running) {
          const kb = res.status.bytes > 0 ? ` · ${(res.status.bytes / 1024).toFixed(1)} KB` : "";
          $("generateBtnText").textContent = `${res.status.stage} (${res.status.elapsed}s${kb})`;
        }
        if (res.logs) $("logConsole").textContent = res.logs.join("\n");
      } catch {}
    }, 300);
  }

  async function triggerSynthesize() {
    if (state.isGenerating) return;
    const apiKey = $("apiKeyInput").value.trim();
    if (!apiKey) {
      toast("请先在「设置与日志」填入 API Key", "error");
      switchView("settings");
      return;
    }

    const mode = state.view === "script" ? "script" : "single";
    const synthRadio = document.querySelector('input[name="scriptSynthMode"]:checked');
    const payload = {
      api_key: apiKey,
      proxy_url: $("proxyUrlInput").value.trim(),
      mode,
      script_synth_mode: synthRadio ? synthRadio.value : "native",
      pause_ms: parseInt($("pauseMsSelect").value, 10),
      model: $("modelSelect").value,
      format: $("formatSelect").value,
      text: $("singleTextInput").value,
      reference_id: $("singleRefIdInput").value.trim(),
      ref_audio_base64: state.refAudioBase64,
      ref_audio_name: state.refAudioName,
      ref_audio_text: $("refTextInput").value.trim(),
      script: $("scriptTextInput").value,
      role_voices: state.roleVoices,
      params: collectParamsObj(),
    };

    state.isGenerating = true;
    $("generateCtaBtn").disabled = true;
    $("cancelGenBtn").classList.remove("hidden");
    $("generateBtnText").textContent = "正在合成...";
    startStatusPolling();

    try {
      const res = await apiPost("/api/synthesize", payload);
      if (res.clip) {
        state.history.unshift(res.clip);
        selectClip(res.clip, $("autoplayCheck").checked);
        toast(`合成完成 (${res.clip.elapsed_sec}s)`, "success");
      }
    } catch (err) {
      if (!String(err.message).includes("取消")) {
        toast(err.message, "error");
      }
    } finally {
      state.isGenerating = false;
      clearInterval(state.pollTimer);
      $("generateCtaBtn").disabled = false;
      $("cancelGenBtn").classList.add("hidden");
      $("generateBtnText").textContent = "✦ 生成语音";
      try {
        const st = await apiGet("/api/status");
        if (st.logs) $("logConsole").textContent = st.logs.join("\n");
      } catch {}
    }
  }

  $("generateCtaBtn").addEventListener("click", triggerSynthesize);
  $("cancelGenBtn").addEventListener("click", async () => {
    await apiPost("/api/cancel");
    toast("已取消合成请求");
  });

  // ---------------- 设置与快捷键 ----------------
  $("toggleKeyVisBtn").addEventListener("click", () => {
    const inp = $("apiKeyInput");
    const isPwd = inp.type === "password";
    inp.type = isPwd ? "text" : "password";
    $("toggleKeyVisBtn").textContent = isPwd ? "隐藏" : "显示";
  });

  $("saveSettingsBtn").addEventListener("click", async () => {
    updateApiPill();
    await saveConfigNow();
    toast("设置已保存至本地配置文件", "success");
  });

  $("clearLogsBtn").addEventListener("click", async () => {
    await apiPost("/api/logs/clear");
    $("logConsole").textContent = "";
  });

  document.addEventListener("keydown", (e) => {
    if (e.ctrlKey && e.key === "Enter") {
      e.preventDefault();
      triggerSynthesize();
    } else if (e.code === "Space") {
      const tag = document.activeElement?.tagName;
      if (tag === "TEXTAREA" || tag === "INPUT" || tag === "SELECT") return;
      if (audioEl.src) {
        e.preventDefault();
        if (audioEl.paused) audioEl.play();
        else audioEl.pause();
      }
    }
  });

  window.addEventListener("resize", () => {
    drawWaveform(audioEl.duration ? audioEl.currentTime / audioEl.duration : 0);
  });

  // ---------------- 启动初始化 ----------------
  async function bootstrap() {
    try {
      const data = await apiGet("/api/bootstrap");
      state.constants = data.constants;
      const c = data.constants;

      fillSelect($("modelSelect"), c.models);
      fillSelect($("formatSelect"), c.formats);
      fillSelect($("bitrateSelect"), c.mp3_bitrates);
      fillSelect($("sampleRateSelect"), c.sample_rates);
      fillSelect($("latencySelect"), c.latency_modes);
      fillSelect($("voiceLangSelect"), c.languages);
      fillSelect($("voiceSortSelect"), c.sort_options, "value", "label");
      buildEmotionBars(c.emotion_tags);

      const cfg = data.config || {};
      if (cfg.theme === "light") {
        document.documentElement.dataset.theme = "light";
        $("themeIcon").textContent = "☀️";
        $("themeLabel").textContent = "浅色工作台";
      }
      $("apiKeyInput").value = cfg.api_key || "";
      $("rememberKeyCheck").checked = cfg.remember_key !== false;
      $("persistHistoryCheck").checked = cfg.persist_history !== false;
      $("outputDirInput").value = cfg.output_dir || "";
      $("proxyUrlInput").value = cfg.proxy_url || "";
      $("autoplayCheck").checked = cfg.autoplay !== false;
      $("modelSelect").value = cfg.model || c.defaults.model;
      $("formatSelect").value = cfg.format || c.defaults.format;
      $("bitrateSelect").value = String(cfg.mp3_bitrate || c.defaults.mp3_bitrate);
      $("sampleRateSelect").value = String(cfg.sample_rate || c.defaults.sample_rate);
      $("latencySelect").value = cfg.latency || c.defaults.latency;
      $("normalizeCheck").checked = cfg.normalize !== false;
      $("seedInput").value = cfg.seed || "";
      $("speedRange").value = cfg.speed ?? c.defaults.speed;
      $("volumeRange").value = cfg.volume ?? c.defaults.volume;
      $("tempRange").value = cfg.temperature ?? c.defaults.temperature;
      $("topPRange").value = cfg.top_p ?? c.defaults.top_p;
      $("chunkRange").value = cfg.chunk_length ?? c.defaults.chunk_length;
      if (cfg.pause_ms !== undefined) $("pauseMsSelect").value = String(cfg.pause_ms);
      $("singleRefIdInput").value = cfg.reference_id || "";
      $("singleTextInput").value =
        cfg.single_text ||
        "你好！欢迎使用 Fish Audio Studio 音频工作站。Hello! Welcome to Fish Audio Studio.";
      $("scriptTextInput").value =
        cfg.script_text ||
        "# 示例剧本（角色名：台词）\n小明：早安！(happy) 你昨天说的那个新点子，我觉得特别有意思。\n小红：真的吗？(excited) 那我们今天就一起把工作站原型做出来吧！";

      state.favorites = cfg.favorite_voices || {};
      state.roleVoices =
        cfg.role_voices && Object.keys(cfg.role_voices).length
          ? cfg.role_voices
          : { 小明: ["", "待配置"], 小红: ["", "待配置"] };
      state.history = data.history || [];
      $("logConsole").textContent = (data.logs || []).join("\n");

      updateApiPill();
      syncSliderLabels();
      refreshFavoritesUI();
      renderCastChips();
      renderHistory();
      updateCounters();
      drawWaveform(0);
    } catch (err) {
      toast(`初始化失败: ${err.message}`, "error");
    }
  }

  bootstrap();
})();
