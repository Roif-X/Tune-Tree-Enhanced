/* TuneTree Enhanced — 公共基础：请求、状态、格式化、交互小件 */
(function () {
  "use strict";

  const TOKEN_KEY = "tt_studio_token";

  const state = {
    token: localStorage.getItem(TOKEN_KEY) || "",
    page: "overview",
    overview: null,
    status: null,
    settings: null,
    defaults: null,
    sources: [],
    library: {
      filter: "all",
      q: "",
      sort: "artist",
      page: 1,
      size: 24,
      selection: new Set(),
    },
    wash: {
      scope: "all",
      actions: {
        cover_missing: true,
        cover_upgrade: false,
        cover_compress: false,
        cover_force: false,
        tags: false,
        lyrics: true,
        // 破坏性清理，默认关闭
        cover_remove: false,
        lyrics_remove: false,
        strip_tags: false,
      },
      preview: null,
      job: null,
    },
    jobsTimer: null,
    timers: [],
  };

  const $ = (sel, root) => (root || document).querySelector(sel);
  const $$ = (sel, root) => Array.from((root || document).querySelectorAll(sel));

  function esc(value) {
    return String(value == null ? "" : value)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function icon(name, cls) {
    return `<svg class="ico ${cls || ""}"><use href="#i-${name}"/></svg>`;
  }

  function fmtBytes(bytes, digits) {
    const n = Number(bytes) || 0;
    if (n <= 0) return "0 B";
    const units = ["B", "KB", "MB", "GB", "TB"];
    const i = Math.min(units.length - 1, Math.floor(Math.log(n) / Math.log(1024)));
    const value = n / Math.pow(1024, i);
    return value.toFixed(i === 0 ? 0 : digits == null ? 1 : digits) + " " + units[i];
  }

  function fmtNum(value) {
    return (Number(value) || 0).toLocaleString("zh-CN");
  }

  function fmtPercent(part, total) {
    if (!total) return "0%";
    return ((part / total) * 100).toFixed(1).replace(/\.0$/, "") + "%";
  }

  function fmtDuration(seconds) {
    const s = Math.max(0, Math.round(Number(seconds) || 0));
    if (s < 60) return `${s} 秒`;
    const m = Math.floor(s / 60);
    if (m < 60) return `${m} 分 ${s % 60} 秒`;
    return `${Math.floor(m / 60)} 小时 ${m % 60} 分`;
  }

  function fmtBitrate(bps) {
    const n = Number(bps) || 0;
    if (!n) return "—";
    return Math.round(n / 1000) + " kbps";
  }

  function fmtFormat(ext) {
    return (ext || "").toUpperCase() || "—";
  }

  function timeAgo(value) {
    if (!value) return "—";
    const ts = typeof value === "number" ? value * 1000 : Date.parse(String(value).replace(" ", "T"));
    if (!ts || Number.isNaN(ts)) return String(value);
    const diff = Math.max(0, (Date.now() - ts) / 1000);
    if (diff < 60) return "刚刚";
    if (diff < 3600) return `${Math.floor(diff / 60)} 分钟前`;
    if (diff < 86400) return `${Math.floor(diff / 3600)} 小时前`;
    if (diff < 86400 * 7) return `${Math.floor(diff / 86400)} 天前`;
    return new Date(ts).toLocaleDateString("zh-CN");
  }

  function fmtTime(ts) {
    if (!ts) return "—";
    const date = new Date(Number(ts) * 1000);
    return date.toLocaleString("zh-CN", { hour12: false });
  }

  async function api(path, options) {
    const opts = Object.assign({ method: "GET" }, options || {});
    const headers = Object.assign({ "X-Token": state.token }, opts.headers || {});
    if (opts.body && !(opts.body instanceof FormData)) {
      headers["Content-Type"] = "application/json";
      if (typeof opts.body !== "string") opts.body = JSON.stringify(opts.body);
    }
    const resp = await fetch(path, Object.assign({}, opts, { headers }));
    if (resp.status === 401) {
      showLogin("登录状态已失效，请重新输入访问密钥");
      throw new Error("未授权");
    }
    let data = null;
    try {
      data = await resp.json();
    } catch (err) {
      data = null;
    }
    if (!resp.ok) {
      const message = (data && (data.message || data.error)) || `请求失败（${resp.status}）`;
      const error = new Error(message);
      error.status = resp.status;
      error.data = data;
      throw error;
    }
    return data;
  }

  function coverUrl(item, tokenized) {
    const url = item && item.cover && item.cover.url;
    if (!url) return "";
    if (tokenized === false) return url;
    const sep = url.includes("?") ? "&" : "?";
    return `${url}${sep}token=${encodeURIComponent(state.token)}`;
  }

  // ---------------- 数字动效 ----------------
  // 数量变化时做一次短促的跳动 + 数字滚动，用于任务状态、统计卡等
  function animateNumber(node, to) {
    if (!node) return;
    const target = Number(to) || 0;
    const from = Number(node.dataset.value ?? node.textContent.replace(/[^\d.-]/g, "")) || 0;
    if (from === target) return;
    node.dataset.value = String(target);
    node.classList.remove("num-pop");
    void node.offsetWidth;
    node.classList.add("num-pop");
    const start = performance.now();
    const duration = 520;
    const step = (now) => {
      const p = Math.min(1, (now - start) / duration);
      const eased = 1 - Math.pow(1 - p, 3);
      node.textContent = fmtNum(Math.round(from + (target - from) * eased));
      if (p < 1) requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
  }

  // 任务体积对比：任务结束前后各量一次范围内曲目文件体积，
  // 不看 bytes_saved（那只是封面压缩省下的字节，不能代表整体变化）。
  function bytesDeltaText(detail) {
    const d = detail || {};
    if (d.bytes_after == null || d.bytes_before == null) return "";
    const delta = Number(d.bytes_delta) || 0;
    const before = fmtBytes(d.bytes_before);
    const after = fmtBytes(d.bytes_after);
    if (!delta) return `体积 ${before} → ${after}（无变化）`;
    return `体积 ${before} → ${after}（${delta > 0 ? "增加" : "减少"} ${fmtBytes(Math.abs(delta))}）`;
  }

  // ---------------- 统一任务状态 ----------------
  function jobStatsHtml(job) {
    const j = job || {};
    const cells = [
      ["succeeded", "成功", "ok"],
      ["skipped", "跳过", ""],
      ["failed", "异常", "bad"],
    ];
    return `<div class="job-stats">${cells
      .map(
        ([key, label, tone]) => `<div class="job-stat ${tone}">
          <b data-job-num="${key}">${fmtNum(j[key] || 0)}</b><span>${label}</span>
        </div>`
      )
      .join("")}</div>`;
  }

  function updateJobStats(root, job) {
    if (!root || !job) return;
    ["succeeded", "skipped", "failed"].forEach((key) => {
      const node = root.querySelector(`[data-job-num="${key}"]`);
      if (node) animateNumber(node, job[key] || 0);
    });
  }

  // 刮削中心与刷洗元数据共用的任务面板：
  // 结构只建一次，之后只更新文本/宽度，数字变化时才有跳动动画且不闪烁。
  function paintJobPanel(box, job, opts) {
    if (!box || !job) return;
    const options = opts || {};
    if (!box.dataset.built) {
      box.innerHTML = `
        <div class="progress-head">
          <span class="job-title"><span data-jp="title"></span> <span class="tag" data-jp="tag"></span></span>
          <span class="muted" data-jp="count"></span>
        </div>
        <div class="progress"><i data-jp="bar" style="width:0%"></i></div>
        ${jobStatsHtml(job)}
        <div class="job-meta"><span data-jp="elapsed"></span><span data-jp="bytes"></span></div>
        <div class="log-stream" data-jp="log"></div>
        <div class="job-actions" data-jp="actions" style="display:flex;gap:8px;margin-top:12px"></div>`;
      box.dataset.built = "1";
    }
    const q = (key) => box.querySelector(`[data-jp="${key}"]`);
    const statusText =
      job.status === "running" ? "执行中"
        : job.status === "success" ? "已完成"
        : job.status === "cancelled" ? "已取消" : "失败";
    q("title").textContent = job.title || "任务";
    const tag = q("tag");
    tag.textContent = statusText;
    tag.className = `tag ${job.status === "success" ? "ok" : job.status === "failed" ? "bad" : "warn"}`;
    q("count").textContent = `${job.processed || 0} / ${job.total || "?"}`;
    q("bar").style.width = `${Math.max(0, Math.min(100, job.percent || 0))}%`;
    q("elapsed").textContent = fmtDuration(job.elapsed_seconds || 0);
    q("bytes").textContent = bytesDeltaText(job.detail);
    updateJobStats(box, job);

    const logHtml = (job.logs || [])
      .slice(-40)
      .map(
        (log) =>
          `<div class="${log.level === "error" ? "error" : log.level === "warn" ? "warn" : ""}"><span class="t">${log.ts}</span>${esc(log.text)}</div>`
      )
      .join("");
    const logBox = q("log");
    if (logBox && logBox.dataset.len !== String((job.logs || []).length)) {
      logBox.dataset.len = String((job.logs || []).length);
      logBox.innerHTML = logHtml;
      logBox.scrollTop = logBox.scrollHeight;
    }

    const actions = q("actions");
    if (actions && actions.dataset.status !== job.status) {
      actions.dataset.status = job.status;
      actions.innerHTML =
        job.status === "running"
          ? `<button class="btn sm danger" data-jp-cancel>停止任务</button>`
          : `<button class="btn sm ghost" data-jp-goto>查看任务记录</button>`;
      const cancelBtn = actions.querySelector("[data-jp-cancel]");
      if (cancelBtn && options.onCancel) cancelBtn.addEventListener("click", () => options.onCancel(job));
      const gotoBtn = actions.querySelector("[data-jp-goto]");
      if (gotoBtn) gotoBtn.addEventListener("click", () => (options.onTasks || (() => {}))());
    }
  }

  // ---------------- 提示 ----------------
  function toast(message, type) {
    const box = $("#toasts");
    if (!box) return;
    const node = document.createElement("div");
    node.className = "toast " + (type || "");
    node.textContent = message;
    box.appendChild(node);
    setTimeout(() => {
      node.style.opacity = "0";
      node.style.transform = "translateY(6px)";
      node.style.transition = "0.2s ease";
      setTimeout(() => node.remove(), 220);
    }, type === "error" ? 4800 : 2800);
  }

  let confirmResolver = null;
  function confirmBox(title, text, okText) {
    $("#confirm-title").textContent = title || "确认操作";
    $("#confirm-text").textContent = text || "";
    $("#confirm-ok").textContent = okText || "确认";
    $("#confirm-mask").hidden = false;
    return new Promise((resolve) => {
      confirmResolver = resolve;
    });
  }
  function closeConfirm(result) {
    $("#confirm-mask").hidden = true;
    if (confirmResolver) {
      const fn = confirmResolver;
      confirmResolver = null;
      fn(result);
    }
  }

  // ---------------- 抽屉 ----------------
  let drawerOnClose = null;
  function openDrawer(title, sub, bodyHtml, footHtml, onClose) {
    $("#drawer-title").textContent = title || "详情";
    $("#drawer-sub").textContent = sub || "";
    $("#drawer-body").innerHTML = bodyHtml || "";
    $("#drawer-foot").innerHTML = footHtml || "";
    $("#drawer-mask").hidden = false;
    $("#drawer").hidden = false;
    drawerOnClose = onClose || null;
  }
  function closeDrawer() {
    closeSubDrawer();
    $("#drawer-mask").hidden = true;
    $("#drawer").hidden = true;
    $("#drawer-body").innerHTML = "";
    $("#drawer-foot").innerHTML = "";
    if (drawerOnClose) {
      const fn = drawerOnClose;
      drawerOnClose = null;
      fn();
    }
  }

  // ---------------- 二级抽屉（专辑 → 单曲详情） ----------------
  let subDrawerOnClose = null;
  function openSubDrawer(title, sub, bodyHtml, footHtml, onClose) {
    $("#drawer2-title").textContent = title || "详情";
    $("#drawer2-sub").textContent = sub || "";
    $("#drawer2-body").innerHTML = bodyHtml || "";
    $("#drawer2-foot").innerHTML = footHtml || "";
    $("#drawer2-mask").hidden = false;
    $("#drawer2").hidden = false;
    subDrawerOnClose = onClose || null;
  }
  function closeSubDrawer() {
    if ($("#drawer2").hidden) return;
    $("#drawer2-mask").hidden = true;
    $("#drawer2").hidden = true;
    $("#drawer2-body").innerHTML = "";
    $("#drawer2-foot").innerHTML = "";
    if (subDrawerOnClose) {
      const fn = subDrawerOnClose;
      subDrawerOnClose = null;
      fn();
    }
  }

  // ---------------- 中央弹窗（手动刮削等需要大画布的面板） ----------------
  let modalOnClose = null;
  function openModal(title, sub, bodyHtml, footHtml, onClose) {
    $("#modal-title").textContent = title || "详情";
    $("#modal-sub").textContent = sub || "";
    $("#modal-body").innerHTML = bodyHtml || "";
    $("#modal-foot").innerHTML = footHtml || "";
    $("#modal-mask").hidden = false;
    $("#modal").hidden = false;
    modalOnClose = onClose || null;
  }
  function closeModal() {
    $("#modal-mask").hidden = true;
    $("#modal").hidden = true;
    $("#modal-body").innerHTML = "";
    $("#modal-foot").innerHTML = "";
    if (modalOnClose) {
      const fn = modalOnClose;
      modalOnClose = null;
      fn();
    }
  }

  // ---------------- 登录 ----------------
  function showLogin(message) {
    $("#login").hidden = false;
    $("#app").hidden = true;
    $("#login-error").textContent = message || "";
    setTimeout(() => $("#login-key").focus(), 60);
  }

  // ---------------- 轮询 ----------------
  function poll(fn, interval) {
    const timer = setInterval(() => {
      try {
        fn();
      } catch (err) {
        console.warn(err);
      }
    }, interval);
    state.timers.push(timer);
    return timer;
  }
  function clearTimers() {
    state.timers.forEach((timer) => clearInterval(timer));
    state.timers = [];
  }

  // ---------------- 事件绑定 ----------------
  document.addEventListener("DOMContentLoaded", () => {
    $("#confirm-ok").addEventListener("click", () => closeConfirm(true));
    $("#confirm-cancel").addEventListener("click", () => closeConfirm(false));
    $("#confirm-mask").addEventListener("click", (event) => {
      if (event.target === $("#confirm-mask")) closeConfirm(false);
    });
    $("#drawer-close").addEventListener("click", closeDrawer);
    $("#drawer-mask").addEventListener("click", closeDrawer);
    $("#drawer2-close").addEventListener("click", closeSubDrawer);
    $("#drawer2-mask").addEventListener("click", closeSubDrawer);
    $("#modal-close").addEventListener("click", closeModal);
    $("#modal-mask").addEventListener("click", (event) => {
      if (event.target === $("#modal-mask")) closeModal();
    });
    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape") {
        if (!$("#confirm-mask").hidden) closeConfirm(false);
        else if (!$("#modal").hidden) closeModal();
        else if (!$("#drawer2").hidden) closeSubDrawer();
        else if (!$("#drawer").hidden) closeDrawer();
      }
    });
  });

  /* ---------- 封面模式（刮削中心 / 刷洗元数据共用） ---------- */
  const COVER_MODES = [
    { value: "embed", label: "内嵌", desc: "向音乐元数据中嵌入封面图" },
    { value: "folder", label: "目录封面", desc: "在专辑目录下生成 cover.jpg 封面文件" },
    { value: "both", label: "同时", desc: "同时嵌入和生成封面" },
  ];

  let structureCache = null;

  async function coverStructure(force) {
    if (!structureCache || force) {
      const resp = await api("/api/studio/cover/structure");
      structureCache = resp.structure || {};
    }
    return structureCache;
  }

  /* 封面模式选择器：blocked 时整段标红并给出禁用原因 */
  function coverModeSeg(mode, structure, checking, opts) {
    const showLabel = !opts || opts.label !== false;
    const blocked = mode === "folder" && structure && structure.ok === false;
    const info = COVER_MODES.find((m) => m.value === mode) || COVER_MODES[0];
    let note = "";
    if (mode === "folder") {
      if (checking || !structure) {
        note = `<div class="hint" style="margin-top:8px">正在检测目录结构是否规范…</div>`;
      } else if (blocked) {
        note = `<div class="cover-mode-alert">⚠ 目录结构不规范：${esc(structure.reason || "歌曲缺少专辑父文件夹")}（音乐库根目录：${esc(structure.root || "—")}）。本次将跳过封面的拉取与写入，只处理封面以外的元数据；完成后可按「曲库目录结构整理」归位，再用目录封面模式补封面。</div>`;
      } else {
        note = `<div class="hint" style="margin-top:8px">目录结构规范：音乐库根目录 ${esc(structure.root || "—")} 下没有直接散落的曲目。</div>`;
      }
    }
    return `
      <div class="form-row cover-mode-row">
        ${showLabel ? `<div><div class="label">封面模式</div><div class="hint">决定新封面写到哪里。内嵌最可靠；大量单曲挤在同一目录时，目录封面会互相覆盖。</div></div>` : ""}
        <div class="control">
          <div style="width:100%">
          <div class="seg cover-mode-seg ${blocked ? "is-danger" : ""}">
            ${COVER_MODES.map((m) => `<button type="button" data-cover-mode="${m.value}" class="${m.value === mode ? "is-active accent" : ""} ${m.value === "folder" && blocked ? "is-danger" : ""}">${m.label}</button>`).join("")}
          </div>
          <div class="hint" style="margin-top:8px" id="cover-mode-desc">${esc(info.desc)}</div>
          ${note}
          </div>
        </div>
      </div>`;
  }

  window.TT = {
    state,
    COVER_MODES,
    coverStructure,
    coverModeSeg,
    $,
    $$,
    esc,
    icon,
    fmtBytes,
    fmtNum,
    fmtPercent,
    fmtDuration,
    fmtBitrate,
    fmtFormat,
    timeAgo,
    fmtTime,
    api,
    coverUrl,
    animateNumber,
    jobStatsHtml,
    updateJobStats,
    paintJobPanel,
    bytesDeltaText,
    toast,
    confirm: confirmBox,
    openDrawer,
    closeDrawer,
    openSubDrawer,
    closeSubDrawer,
    openModal,
    closeModal,
    showLogin,
    poll,
    clearTimers,
  };
})();