/* 应用外壳：登录、导航、状态轮询、任务跟随 */
(function () {
  "use strict";
  const { $, $$, api, toast, esc, fmtNum } = window.TT;

  const PAGES = {
    overview: { title: "元数据概况", sub: "曲库健康度、封面质量与歌词覆盖一屏掌握" },
    library: { title: "曲库预览", sub: "专辑与单曲双口径浏览，支持封面 / 歌词 / 标签与异常筛选" },
    libraries: { title: "音乐库", sub: "多库切换与目录管理" },
    scrape: { title: "刮削中心", sub: "封面规范、音源顺序与自动监视" },
    wash: { title: "刷洗元数据", sub: "按规范批量改写标签、封面与歌词" },
    organize: { title: "曲库目录结构整理", sub: "按标签把散落单曲归位到「歌手 / 专辑」目录" },
    tasks: { title: "任务与日志", sub: "后台任务进度、历史记录与操作日志" },
  };
  const THEME_KEY = "tt_studio_theme";

  let current = "overview";
  let runningIds = new Set();
  let statusTimer = null;
  let scanFastTimer = null;
  // 每次导航自增；异步视图晚到的渲染不能覆盖已经切走的页面
  let renderSeq = 0;

  function setTitle(page) {
    const meta = PAGES[page] || PAGES.overview;
    $("#page-title").textContent = meta.title;
    $("#page-sub").textContent = meta.sub;
  }

  function setRail(page) {
    $$(".rail-item").forEach((item) => item.classList.toggle("is-active", item.dataset.page === page));
  }

  async function go(page, params) {
    if (!PAGES[page]) page = "overview";
    if (current === "tasks" && page !== "tasks" && window.Views.tasks && window.Views.tasks.stop) {
      window.Views.tasks.stop();
    }
    current = page;
    window.TT.state.page = page;
    setRail(page);
    setTitle(page);
    if (location.hash !== `#/${page}`) history.replaceState(null, "", `#/${page}`);
    const view = $("#view");
    view.scrollTop = 0;
    const target = window.Views[page];
    if (!target) {
      view.innerHTML = `<div class="empty">页面加载失败，请刷新重试</div>`;
      return;
    }
    const seq = ++renderSeq;
    try {
      await target.render(view, params || {});
    } catch (err) {
      console.error(err);
      if (seq === renderSeq) view.innerHTML = `<div class="empty">${esc(err.message)}</div>`;
    }
    // 上一个页面的异步渲染晚到，把当前页面又盖掉了：等它结束后重画当前页
    if (seq !== renderSeq && current !== page) {
      go(current);
      return;
    }
    refreshRailCount();
  }

  async function refreshRailCount() {
    try {
      const data = window.TT.state.overview || (await api("/api/studio/overview"));
      window.TT.state.overview = data;
      const node = $("#rail-album-count");
      if (node) node.textContent = fmtNum(data.albums.total);
    } catch (err) {
      /* 静默失败，不打断主流程 */
    }
  }

  function updateScanBadge(status) {
    const badge = $("#scan-badge");
    if (!badge) return;
    badge.hidden = !status.scanning;
    if (status.scanning) {
      const p = status.scan_progress || {};
      const secs = status.scan_elapsed_seconds || 0;
      $("#scan-badge-text").textContent =
        p.phase === "walk" || !p.total
          ? `扫描中 · 遍历目录 ${secs}s`
          : `扫描中 ${p.percent || 0}%（${fmtNum(p.processed || 0)}/${fmtNum(p.total)}）`;
    }
  }

  function updateRailFoot(status) {
    const auto = status.auto_watch || {};
    const railAuto = $("#rail-auto");
    if (railAuto) {
      railAuto.classList.toggle("on", !!auto.enabled);
      $("#rail-auto-text").textContent = auto.enabled
        ? `自动监视 ${auto.dirs ? auto.dirs.filter((d) => d.enabled !== false).length : 0} 个目录`
        : "自动监视未开启";
    }
    const path = $("#rail-lib-path");
    if (path) {
      path.textContent = status.library_root || "未配置";
      path.title = status.library_root || "";
    }
  }

  async function refreshStatus() {
    if (document.hidden) return;
    const prevScanning = window.TT.state.status ? window.TT.state.status.scanning : false;
    try {
      const status = await api("/api/studio/status");
      window.TT.state.status = status;
      updateScanBadge(status);
      updateRailFoot(status);
      if (prevScanning && !status.scanning && (current === "overview" || current === "library")) {
        toast("扫描已完成，曲库数据已更新", "ok");
        go(current);
      }
    } catch (err) {
      /* 忽略轮询异常 */
    }
    try {
      const jobs = await api("/api/studio/jobs?limit=1");
      const running = jobs.running || [];
      const ids = new Set(running.map((job) => job.id));
      const finished = Array.from(runningIds).filter((id) => !ids.has(id));
      runningIds = ids;
      const dot = $("#rail-job-dot");
      if (dot) dot.hidden = running.length === 0;
      if (finished.length) {
        toast("后台任务已结束", "ok");
        if (current === "overview" || current === "library") go(current);
        else if (current === "tasks" && window.Views.tasks) window.Views.tasks.reload();
      }
    } catch (err) {
      /* 忽略 */
    }
  }

  function startFastScanPoll() {
    if (scanFastTimer) return;
    scanFastTimer = setInterval(async () => {
      await refreshStatus();
      const status = window.TT.state.status;
      if (!status || !status.scanning) {
        clearInterval(scanFastTimer);
        scanFastTimer = null;
      }
    }, 1000);
  }

  // 扫描刚发起时立刻点亮右上角，并进入 1 秒轮询；
  // 否则 8 秒的常规轮询会让短扫描整个「看不见」。
  function markScanStarted() {
    const prev = window.TT.state.status || {};
    window.TT.state.status = {
      ...prev,
      scanning: true,
      scan_elapsed_seconds: 0,
      scan_progress: { running: true, phase: "walk", processed: 0, total: 0, percent: 0 },
    };
    updateScanBadge(window.TT.state.status);
    startFastScanPoll();
  }

  async function startScan() {
    const status = window.TT.state.status;
    if (status && status.scanning) {
      toast("扫描正在进行中，请稍候", "warn");
      return;
    }
    try {
      await api("/api/scan", { method: "POST" });
      markScanStarted();
      toast("已开始扫描曲库，可在右上角查看进度", "ok");
      setTimeout(refreshStatus, 300);
    } catch (err) {
      toast(err.message, "error");
    }
  }

  function applyTheme(theme) {
    document.documentElement.dataset.theme = theme;
    const btn = $("#theme-btn");
    if (btn) btn.textContent = theme === "dark" ? "浅色" : "深色";
    localStorage.setItem(THEME_KEY, theme);
  }

  function bindShell() {
    $("#rail-nav").addEventListener("click", (event) => {
      const item = event.target.closest("[data-page]");
      if (item) go(item.dataset.page);
    });
    $("#scan-btn").addEventListener("click", startScan);
    $("#refresh-btn").addEventListener("click", () => {
      go(current);
      toast("已刷新", "ok");
    });
    $("#theme-btn").addEventListener("click", () => {
      applyTheme(document.documentElement.dataset.theme === "dark" ? "light" : "dark");
    });
    window.addEventListener("hashchange", () => {
      const page = (location.hash || "").replace(/^#\/?/, "") || "overview";
      if (page !== current) go(page);
    });
  }

  function bindLogin() {
    const submit = async () => {
      const key = ($("#login-key").value || "").trim();
      if (!key) {
        $("#login-error").textContent = "请输入访问密钥";
        return;
      }
      window.TT.state.token = key;
      try {
        await api("/api/studio/status");
        localStorage.setItem("tt_studio_token", key);
        $("#login-error").textContent = "";
        boot();
      } catch (err) {
        window.TT.state.token = "";
        localStorage.removeItem("tt_studio_token");
        $("#login-error").textContent = err.status === 401 ? "访问密钥不正确" : err.message;
      }
    };
    $("#login-btn").addEventListener("click", submit);
    $("#login-key").addEventListener("keydown", (event) => {
      if (event.key === "Enter") submit();
    });
  }

  async function boot() {
    $("#login").hidden = true;
    $("#app").hidden = false;
    bindShellOnce();
    loadVersion();
    const page = (location.hash || "").replace(/^#\/?/, "") || "overview";
    await go(page);
    if (statusTimer) clearInterval(statusTimer);
    statusTimer = setInterval(refreshStatus, 8000);
    refreshStatus();
  }

  // 左上角版本徽标：镜像里是构建期注入的 tag，本地源码是 vX.Y.Z-dev
  async function loadVersion() {
    const badge = $("#ver-badge");
    if (!badge) return;
    try {
      const info = await api("/api/version");
      if (!info || !info.version) return;
      badge.textContent = info.version;
      badge.title = `构建时间 ${info.build_time || "未知"}`;
      badge.hidden = false;
    } catch (err) {
      badge.hidden = true;
    }
  }

  let shellBound = false;
  function bindShellOnce() {
    if (shellBound) return;
    shellBound = true;
    bindShell();
  }

  window.App = {
    go,
    refreshStatus,
    startScan,
    scanStarted: markScanStarted,
    watchJob(jobId) {
      toast("任务在后台运行，进度可在「任务与日志」查看", "ok");
      if (current === "tasks" && window.Views.tasks) window.Views.tasks.reload();
      refreshStatus();
    },
  };

  document.addEventListener("DOMContentLoaded", () => {
    applyTheme(localStorage.getItem(THEME_KEY) || "dark");
    bindLogin();
    const saved = localStorage.getItem("tt_studio_token");
    if (saved) {
      window.TT.state.token = saved;
      api("/api/studio/status")
        .then(boot)
        .catch(() => window.TT.showLogin("请重新输入访问密钥"));
    } else {
      window.TT.showLogin("");
    }
  });
})();