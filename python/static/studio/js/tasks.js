/* 视图：任务进度与日志 */
(function () {
  "use strict";
  const { $, $$, esc, icon, api, toast, fmtNum, fmtBytes, fmtDuration, fmtTime, timeAgo } = window.TT;

  const STATUS_LABEL = {
    running: "进行中",
    success: "已完成",
    failed: "失败",
    cancelled: "已取消",
    interrupted: "已中断",
  };
  const TYPE_LABEL = {
    wash: "刷洗 / 刮削",
    scrape: "刮削",
    watch: "自动监视",
    scan: "曲库扫描",
    organize: "整理",
  };

  let timers = [];
  let logType = "";
  let cache = { running: [], history: [] };

  function statusTag(status) {
    const cls = status === "success" ? "ok" : status === "failed" ? "bad" : status === "running" ? "warn" : "";
    return `<span class="tag ${cls}">${STATUS_LABEL[status] || status}</span>`;
  }

  function runningCard(job) {
    const logs = (job.logs || []).slice(-8);
    return `
      <article class="job-card" data-job="${job.id}">
        <div class="job-head">
          <div>
            <div class="job-title">${esc(job.title)} ${statusTag(job.status)}</div>
            <div class="job-meta">
              <span>${TYPE_LABEL[job.type] || job.type}</span>
              <span>${job.processed} / ${job.total || "?"}</span>
              <span>成功 ${job.succeeded}</span><span>跳过 ${job.skipped}</span><span>失败 ${job.failed}</span>
              <span>${fmtDuration(job.elapsed_seconds)}</span>
            </div>
          </div>
          <button class="btn sm danger" data-cancel="${job.id}">停止</button>
        </div>
        <div class="progress"><i style="width:${job.percent}%"></i></div>
        <div class="log-stream mini">${logs
          .map((log) => `<div class="${log.level === "error" ? "error" : log.level === "warn" ? "warn" : ""}"><span class="t">${log.ts}</span>${esc(log.text)}</div>`)
          .join("") || `<div class="muted">等待输出…</div>`}</div>
      </article>`;
  }

  function body() {
    return `
      <div class="tasks-layout">
        <section class="panel">
          <div class="panel-head">
            <div class="panel-title">${icon("tasks")}正在运行</div>
            <button class="btn sm ghost" id="jobs-refresh">${icon("refresh")}刷新</button>
          </div>
          <div class="panel-body" id="running-box">
            <div class="muted" style="font-size:12.5px">当前没有运行中的任务。</div>
          </div>
        </section>

        <section class="panel">
          <div class="panel-head">
            <div class="panel-title">${icon("check")}任务记录</div>
            <span class="panel-sub">最近 40 条，记录保存在本地数据库</span>
          </div>
          <div class="panel-body flush">
            <div class="table-wrap">
              <table class="table" id="history-table">
                <thead><tr><th style="width:132px">开始时间</th><th>任务</th><th style="width:96px">状态</th><th style="width:150px">结果</th><th style="width:96px">耗时</th><th style="width:96px">节省空间</th></tr></thead>
                <tbody><tr><td colspan="6"><div class="muted" style="font-size:12.5px;padding:10px">读取中…</div></td></tr></tbody>
              </table>
            </div>
          </div>
        </section>

        <section class="panel">
          <div class="panel-head">
            <div class="panel-title">${icon("lyrics")}操作日志</div>
            <div style="display:flex;gap:8px;align-items:center">
              <select class="select" id="log-type" style="height:30px">
                <option value="">全部类型</option>
              </select>
              <button class="btn sm ghost" id="log-clear">${icon("trash")}清空</button>
            </div>
          </div>
          <div class="panel-body flush">
            <div class="log-list" id="log-list"><div class="muted" style="font-size:12.5px;padding:10px">读取中…</div></div>
          </div>
        </section>
      </div>`;
  }

  function paintRunning() {
    const box = $("#running-box");
    if (!box) return;
    if (!cache.running.length) {
      box.innerHTML = `<div class="muted" style="font-size:12.5px">当前没有运行中的任务。</div>`;
      return;
    }
    box.innerHTML = cache.running.map(runningCard).join("");
    $$("[data-cancel]", box).forEach((btn) => {
      btn.addEventListener("click", async () => {
        try {
          await api(`/api/studio/jobs/${btn.dataset.cancel}/cancel`, { method: "POST" });
          toast("已请求停止任务", "warn");
        } catch (err) {
          toast(err.message, "error");
        }
      });
    });
  }

  function paintHistory() {
    const tbody = $("#history-table tbody");
    if (!tbody) return;
    if (!cache.history.length) {
      tbody.innerHTML = `<tr><td colspan="6"><div class="muted" style="padding:12px;font-size:12.5px">还没有任务记录，去「刷洗元数据」执行一次试试。</div></td></tr>`;
      return;
    }
    tbody.innerHTML = cache.history
      .map(
        (row) => `<tr class="clickable" data-history="${esc(row.job_id)}">
          <td class="num">${fmtTime(row.created_at)}</td>
          <td><div class="strong">${esc(row.title)}</div><div class="muted" style="font-size:11.5px">${TYPE_LABEL[row.job_type] || row.job_type}${row.message ? " · " + esc(row.message) : ""}</div></td>
          <td>${statusTag(row.status)}</td>
          <td class="num">成功 ${fmtNum(row.succeeded)} · 跳过 ${fmtNum(row.skipped)} · 失败 ${fmtNum(row.failed)}</td>
          <td class="num">${row.finished_at ? fmtDuration(row.finished_at - row.created_at) : "—"}</td>
          <td class="num">${row.bytes_saved ? fmtBytes(row.bytes_saved) : "—"}</td>
        </tr>`
      )
      .join("");
    $$("[data-history]", tbody).forEach((tr) => {
      tr.addEventListener("click", () => openJobDetail(tr.dataset.history, cache.history.find((r) => r.job_id === tr.dataset.history)));
    });
  }

  function shortTs(ts) {
    const text = String(ts || "");
    return text.replace(/^\d{4}-/, "").slice(0, 14);
  }

  function paintLogs(items) {
    const box = $("#log-list");
    if (!box) return;
    if (!items.length) {
      box.innerHTML = `<div class="muted" style="font-size:12.5px;padding:10px">暂无日志。</div>`;
      return;
    }
    box.innerHTML = items
      .map(
        (item) => `<div class="log-item">
          <span class="ts" title="${esc(item.ts || "")}">${esc(shortTs(item.ts))}</span>
          <span class="tag">${esc(item.op_type || "操作")}</span>
          <span class="msg">${esc(item.message || "")}</span>
        </div>`
      )
      .join("");
  }

  function fillLogTypes(types) {
    const select = $("#log-type");
    if (!select || select.dataset.filled) return;
    types.filter(Boolean).forEach((type) => {
      const opt = document.createElement("option");
      opt.value = type;
      opt.textContent = type;
      select.appendChild(opt);
    });
    select.dataset.filled = "1";
    select.value = logType;
  }

  async function openJobDetail(jobId, row) {
    window.TT.openDrawer("任务详情", row ? row.title : "", `<div class="loading"><span class="spinner"></span>加载中…</div>`);
    try {
      const job = await api(`/api/studio/jobs/${jobId}`);
      $("#drawer-body").innerHTML = `
        <div class="preview-stats">
          <div class="preview-stat"><b>${job.processed}</b><span>已处理 / 共 ${job.total || "?"}</span></div>
          <div class="preview-stat"><b>${job.succeeded}</b><span>成功</span></div>
          <div class="preview-stat"><b>${job.failed}</b><span>失败</span></div>
          <div class="preview-stat"><b>${job.bytes_saved ? fmtBytes(job.bytes_saved) : "—"}</b><span>节省空间</span></div>
        </div>
        <div class="hint-box" style="margin:12px 0">${esc(job.message || "")}</div>
        <div class="log-stream">${(job.logs || [])
          .map((log) => `<div class="${log.level === "error" ? "error" : log.level === "warn" ? "warn" : ""}"><span class="t">${log.ts}</span>${esc(log.text)}</div>`)
          .join("") || `<div class="muted">该任务的进程日志已被清理，仅保留摘要。</div>`}</div>`;
    } catch (err) {
      const summary = row
        ? `<div class="hint-box">${esc(row.message || "任务已结束")}</div>
           <div class="summary-item"><span class="muted">开始时间</span><b style="font-size:13px">${fmtTime(row.created_at)}</b></div>
           <div class="summary-item"><span class="muted">结果</span><b style="font-size:13px">成功 ${row.succeeded} · 跳过 ${row.skipped} · 失败 ${row.failed}</b></div>`
        : `<div class="empty">${icon("alert")}<div>${esc(err.message)}</div></div>`;
      $("#drawer-body").innerHTML = summary;
    }
  }

  async function loadAll(showToast) {
    try {
      const [jobs, logs] = await Promise.all([
        api("/api/studio/jobs?limit=40"),
        api(`/api/studio/logs?limit=200${logType ? "&type=" + encodeURIComponent(logType) : ""}`),
      ]);
      cache = jobs;
      paintRunning();
      paintHistory();
      fillLogTypes(logs.types || []);
      paintLogs(logs.items || []);
      const dot = $("#rail-job-dot");
      if (dot) dot.hidden = !(jobs.running || []).length;
      if (showToast) toast("已刷新", "ok");
    } catch (err) {
      if (showToast) toast(err.message, "error");
    }
  }

  function schedule() {
    timers.forEach((t) => clearInterval(t));
    timers = [setInterval(() => loadAll(false), 4000)];
  }

  async function render(root) {
    root.innerHTML = body();
    $("#jobs-refresh").addEventListener("click", () => loadAll(true));
    $("#log-type").addEventListener("change", (event) => {
      logType = event.target.value;
      loadAll(false);
    });
    $("#log-clear").addEventListener("click", async () => {
      const ok = await window.TT.confirm("清空操作日志", "将删除本地数据库中全部操作日志记录，不影响曲库文件。", "清空");
      if (!ok) return;
      try {
        await api("/api/studio/logs", { method: "DELETE" });
        toast("日志已清空", "ok");
        loadAll(false);
      } catch (err) {
        toast(err.message, "error");
      }
    });
    await loadAll(false);
    schedule();
  }

  window.Views = window.Views || {};
  window.Views.tasks = {
    render,
    stop() {
      timers.forEach((t) => clearInterval(t));
      timers = [];
    },
    reload() {
      return loadAll(false);
    },
  };
})();