/* 视图：曲库目录结构整理（检测散落曲目并按标签归位） */
(function () {
  "use strict";
  const { $, esc, icon, api, toast, fmtNum } = window.TT;

  let plan = null;
  let busy = false;
  let scene = { structure: null };

  function statRow(label, value, tone) {
    return `<div class="org-stat"><span class="muted">${label}</span><b class="${tone || ""}">${value}</b></div>`;
  }

  function body() {
    const structure = scene.structure || {};
    const groups = (plan && plan.groups) || [];
    const rows = groups
      .slice(0, 200)
      .map(
        (g, index) => `<tr>
          <td class="muted">${index + 1}</td>
          <td>${esc(g.artist)}</td>
          <td>${esc(g.album)}</td>
          <td class="muted mono">${esc(g.dir)}</td>
          <td class="num">${fmtNum(g.count)}</td>
        </tr>`
      )
      .join("");

    return `
      <div class="setting-layout">
        <div class="settings-stack">
          <section class="panel">
            <div class="panel-head">
              <div class="panel-title">${icon("folder")}目录结构检测</div>
              <span class="panel-sub">音乐库根目录：${esc(structure.root || plan && plan.root || "—")}</span>
            </div>
            <div class="panel-body">
              ${structure.ok
                ? `<div class="hint-box">结构规范：没有曲目直接躺在音乐库根目录。</div>`
                : `<div class="hint-box warn">${esc(structure.reason || "检测中…")}</div>`}
              <div class="hint" style="margin-top:10px">
                判断标准是「音乐文件的父目录是否就是音乐库根目录」。曲目直接躺在根目录时无法生成各自的专辑封面（cover.jpg 会互相覆盖），
                先归位到「歌手 / 专辑」目录再选「目录封面」模式最稳妥。
              </div>
            </div>
          </section>

          <section class="panel">
            <div class="panel-head">
              <div class="panel-title">${icon("library")}整理计划</div>
              <span class="panel-sub">${plan ? `${fmtNum(plan.group_count || 0)} 个目标目录 · 待移动 ${fmtNum(plan.moved_tracks || 0)} 首` : "尚未生成"}</span>
            </div>
            <div class="panel-body">
              ${plan
                ? `<div style="display:flex;gap:10px;flex-wrap:wrap" class="org-stats">
                     ${statRow("根目录曲目", fmtNum(plan.total || 0))}
                     ${statRow("可归位", fmtNum(plan.moved_tracks || 0))}
                     ${statRow("缺标签待刮削", fmtNum(plan.untagged || 0), plan.untagged ? "warn" : "")}
                   </div>
                   <div class="hint" style="margin-top:10px">${esc(plan.reason || "")}</div>`
                : `<div class="muted" style="font-size:12px">点「生成计划」查看会移动哪些曲目。</div>`}
            </div>
          </section>

          ${
            rows
              ? `<section class="panel">
                   <div class="panel-head">
                     <div class="panel-title">${icon("disc")}目标目录</div>
                     <span class="panel-sub">最多显示 200 个</span>
                   </div>
                   <div class="panel-body">
                     <div class="table-wrap">
                       <table class="table">
                         <thead><tr><th>#</th><th>歌手</th><th>专辑</th><th>目录</th><th class="num">曲目</th></tr></thead>
                         <tbody>${rows}</tbody>
                       </table>
                     </div>
                   </div>
                 </section>`
              : ""
          }

          <div class="hint-box warn">
            整理是真实的文件移动：先建「歌手 / 专辑」目录，再把音频文件移进去，之后同步更新数据库路径与归属。
            同名文件会按冲突规则跳过，不会覆盖已有文件；建议先「生成计划」核对。
          </div>
        </div>

        <aside class="side-card">
          <section class="panel">
            <div class="panel-head"><div class="panel-title">${icon("play")}执行</div></div>
            <div class="panel-body">
              <button class="btn ghost" id="org-preview" style="width:100%" ${busy ? "disabled" : ""}>生成计划</button>
              <button class="btn primary" id="org-run" style="width:100%;margin-top:8px"
                ${busy || !plan || !plan.moved_tracks ? "disabled" : ""}>${icon("play")}开始整理</button>
              <div class="hint" style="margin-top:10px">整理在后台执行，进度可在「任务与日志」查看。整理完成后，可回到刮削中心或刷洗元数据，把封面模式切到「目录封面」补封面。</div>
            </div>
          </section>

          <section class="panel" id="org-progress-panel" hidden>
            <div class="panel-head"><div class="panel-title">${icon("tasks")}任务进度</div></div>
            <div class="panel-body"><div id="org-progress-body"></div></div>
          </section>
        </aside>
      </div>`;
  }

  function paint() {
    const root = $("#view");
    root.innerHTML = body();
  }

  async function loadPlan() {
    const resp = await api("/api/studio/organize/preview");
    plan = resp.plan;
  }

  function renderProgress(job) {
    const panel = $("#org-progress-panel");
    const box = $("#org-progress-body");
    if (!panel || !box) return;
    panel.hidden = false;
    window.TT.paintJobPanel(box, job, {
      onCancel: async (j) => {
        try {
          await api(`/api/studio/jobs/${j.id}/cancel`, { method: "POST" });
          toast("已请求停止任务", "warn");
        } catch (err) {
          toast(err.message, "error");
        }
      },
      onTasks: () => window.App.go("tasks"),
    });
  }

  let timer = null;

  function watchJob(jobId) {
    if (timer) clearInterval(timer);
    const tick = async () => {
      try {
        const job = await api(`/api/studio/jobs/${jobId}`);
        renderProgress(job);
        if (job.status !== "running") {
          clearInterval(timer);
          timer = null;
          busy = false;
          toast(job.message || "整理结束", job.status === "success" ? "ok" : "warn");
          window.App.refreshStatus();
          await loadPlan().catch(() => {});
          scene.structure = await window.TT.coverStructure(true).catch(() => null);
          paint();
        }
      } catch (err) {
        clearInterval(timer);
        timer = null;
      }
    };
    tick();
    timer = setInterval(tick, 1200);
  }

  async function startOrganize() {
    if (!plan || !plan.moved_tracks) return;
    const ok = await window.TT.confirm(
      "确认开始整理",
      `将按标签把 ${fmtNum(plan.moved_tracks)} 首曲目移动到 ${fmtNum(plan.group_count)} 个「歌手 / 专辑」目录，并同步更新数据库路径。\n这是真实的文件移动操作，请确认。`,
      "开始整理"
    );
    if (!ok) return;
    busy = true;
    paint();
    try {
      const resp = await api("/api/studio/organize/run", { method: "POST", body: {} });
      toast("整理任务已启动", "ok");
      if (resp.job) watchJob(resp.job.id);
    } catch (err) {
      busy = false;
      toast(err.message, "error");
      paint();
    }
  }

  async function render(root) {
    root.innerHTML = `<div class="loading"><span class="spinner"></span>正在检测曲库目录结构…</div>`;
    try {
      scene.structure = await window.TT.coverStructure(true);
      await loadPlan();
    } catch (err) {
      root.innerHTML = `<div class="empty">${icon("alert")}<div>${esc(err.message)}</div></div>`;
      return;
    }
    paint();

    root.addEventListener("click", async (event) => {
      if (event.target.closest("#org-preview")) {
        try {
          await loadPlan();
          paint();
        } catch (err) {
          toast(err.message, "error");
        }
        return;
      }
      if (event.target.closest("#org-run")) return startOrganize();
    });

    try {
      const jobs = await api("/api/studio/jobs?limit=1");
      const running = (jobs.running || []).find((job) => job.type === "organize");
      if (running) {
        busy = true;
        watchJob(running.id);
      }
    } catch (err) {
      console.warn(err);
    }
  }

  window.Views = window.Views || {};
  window.Views.organize = { render };
})();