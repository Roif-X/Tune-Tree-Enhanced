/* 视图：音乐库元数据概况 */
(function () {
  "use strict";
  const { $, esc, icon, fmtNum, fmtBytes, fmtPercent, fmtBitrate, timeAgo, api } = window.TT;

  function kpiCard(opts) {
    return `
      <div class="kpi ${opts.tone || ""} ${opts.onclick ? "clickable" : ""}" ${opts.onclick ? `id="${opts.onclick}"` : ""}>
        <div class="kpi-top">
          <span class="kpi-label">${esc(opts.label)}</span>
          <span class="kpi-icon">${icon(opts.icon)}</span>
        </div>
        <div class="kpi-value" ${opts.kpi ? `data-kpi="${opts.kpi}"` : ""}>${opts.value}${opts.unit ? `<small>${esc(opts.unit)}</small>` : ""}</div>
        <div class="kpi-meta">${opts.meta || ""}</div>
        ${opts.meter != null ? `<div class="meter ${opts.meterClass || ""}"><i style="width:${Math.min(100, opts.meter)}%"></i></div>` : ""}
      </div>`;
  }

  // 数字变化时给 KPI 打一次跳动标记，配合 studio.css 的 num-pop
  let lastKpis = {};
  function pulseKpis(root) {
    root.querySelectorAll("[data-kpi]").forEach((node) => {
      const key = node.dataset.kpi;
      if (lastKpis[key] !== undefined && lastKpis[key] !== node.textContent) {
        node.classList.remove("num-pop");
        void node.offsetWidth;
        node.classList.add("num-pop");
      }
      lastKpis[key] = node.textContent;
    });
  }

  async function render(root) {
    root.innerHTML = `<div class="loading"><span class="spinner"></span>正在汇总曲库数据…</div>`;
    let data;
    let jobs = { history: [] };
    try {
      [data, jobs] = await Promise.all([
        api("/api/studio/overview"),
        api("/api/studio/jobs?limit=5").catch(() => ({ history: [] })),
      ]);
      window.TT.state.overview = data;
    } catch (err) {
      root.innerHTML = `<div class="empty">${icon("alert")}<div>${esc(err.message)}</div></div>`;
      return;
    }

    const tracks = data.tracks;
    const albums = data.albums;
    const artists = data.artists;
    const coverPct = tracks.total ? (tracks.cover_covered / tracks.total) * 100 : 0;
    const lyricPct = tracks.total ? (tracks.lyrics / tracks.total) * 100 : 0;

    const formatRows = data.formats
      .map(
        (item) => `
        <div class="list-row">
          <div class="bar-line" style="flex:1">
            <span style="width:46px" class="mono">${esc(item.ext.toUpperCase())}</span>
            <div class="meter"><i style="width:${item.percent}%"></i></div>
          </div>
          <span class="num" style="width:74px;text-align:right">${fmtNum(item.count)} 首</span>
          <span class="muted num" style="width:80px;text-align:right">${fmtBytes(item.bytes)}</span>
        </div>`
      )
      .join("");

    const jobRows = (jobs.history || [])
      .map(
        (job) => `
        <div class="list-row">
          <div style="min-width:0">
            <div style="font-size:12.5px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(job.title)}</div>
            <div class="muted" style="font-size:11px">${timeAgo(job.created_at)} · 处理 ${fmtNum(job.processed)} 项</div>
          </div>
          <span class="tag ${job.status === "success" ? "ok" : job.status === "failed" ? "bad" : "warn"}">
            ${job.status === "success" ? "完成" : job.status === "failed" ? "失败" : job.status === "running" ? "运行中" : "已中断"}
          </span>
        </div>`
      )
      .join("");

    const firstRun = tracks.total === 0;
    root.innerHTML = `
      ${firstRun ? `<div class="hint-box warn" id="first-run-box" style="display:flex;align-items:center;justify-content:space-between;gap:14px;margin-bottom:14px">
        <div><b>曲库还是空的</b><div class="muted" style="font-size:12px;margin-top:4px">先在「音乐库」确认目录，然后扫描一次入库；扫描过程中这里会实时更新条目。</div></div>
        <button class="btn sm primary" id="first-scan">${icon("scan")}立即扫描</button>
      </div>` : ""}
      <div class="kpis">
        ${kpiCard({
          label: "歌曲总量",
          icon: "disc",
          kpi: "tracks",
          value: fmtNum(tracks.total),
          unit: "首",
          meta: `<span class="tag">${fmtNum(albums.total)} 张专辑</span><span class="tag">${fmtNum(artists.total)} 位艺术家</span>`,
        })}
        ${kpiCard({
          label: `封面覆盖（按单曲）`,
          icon: "image",
          kpi: "cover",
          value: fmtPercent(tracks.cover_covered, tracks.total),
          unit: `${fmtNum(tracks.cover_covered)} 首`,
          meta: `<span class="muted">当前口径：${data.cover_mode === "folder" ? "目录封面" : "内嵌封面"} · 专辑侧 ${fmtNum(albums.with_cover)} / ${fmtNum(albums.total)} 张</span>`,
          meter: coverPct,
          onclick: "kpi-cover",
        })}
        ${kpiCard({
          label: "歌词覆盖",
          icon: "lyrics",
          kpi: "lyrics",
          value: fmtPercent(tracks.lyrics, tracks.total),
          unit: `${fmtNum(tracks.lyrics)} 首`,
          meta: `<span class="muted">未写入歌词 ${fmtNum(Math.max(0, tracks.total - tracks.lyrics))} 首</span>`,
          meter: lyricPct,
          meterClass: "blue",
        })}
        ${kpiCard({
          label: "无法识别的异常歌曲",
          icon: "warn",
          kpi: "abnormal",
          value: fmtNum(tracks.abnormal),
          unit: "首",
          tone: tracks.abnormal > 0 ? "bad" : "",
          meta: `<span class="muted">缺标题 / 艺术家 / 专辑或刮削失败</span>`,
          onclick: "kpi-abnormal",
        })}
      </div>

      <div class="grid-3">
        <div class="panel">
          <div class="panel-head">
            <div class="panel-title">${icon("image")}封面质量</div>
            <button class="btn sm ghost" id="goto-scrape">刮削规范</button>
          </div>
          <div class="panel-body">
            <div class="preview-stats" style="margin-bottom:10px">
              <div class="preview-stat"><b>${fmtNum(albums.avg_cover_side)}</b><span>平均边长（像素）</span></div>
              <div class="preview-stat"><b>${fmtNum(albums.low_res)}</b><span>低清封面</span></div>
            </div>
            <div class="list-row"><span class="muted">缺失专辑封面</span><span class="tag ${albums.missing_cover ? "warn" : "ok"}">${fmtNum(albums.missing_cover)} 张</span></div>
            <div class="list-row"><span class="muted">超大封面（&gt; 2MB）</span><span class="tag ${albums.oversize ? "warn" : "ok"}">${fmtNum(albums.oversize)} 张</span></div>
            <div class="list-row"><span class="muted">艺术家头像</span><span class="num">${fmtNum(artists.cover)} / ${fmtNum(artists.total)}</span></div>
            <div class="hint-box" style="margin-top:12px">封面标准可在「刮削中心」统一设置，刷洗时会按封面首选边长（缺档自动向下顺延）与体积上限自动替换或压缩。</div>
          </div>
        </div>

        <div class="panel">
          <div class="panel-head">
            <div class="panel-title">${icon("disc")}存储与格式</div>
            <span class="panel-sub">${fmtBytes(tracks.bytes)}</span>
          </div>
          <div class="panel-body">
            ${formatRows || `<div class="empty">暂无曲目</div>`}
            <div class="list-row"><span class="muted">平均码率</span><span class="num">${fmtBitrate(tracks.avg_bitrate)}</span></div>
            <div class="list-row"><span class="muted">高解析（≥ 88.2kHz）</span><span class="num">${fmtNum(tracks.hires)} 首</span></div>
            <div class="list-row"><span class="muted">上次扫描</span><span class="num">${esc(data.last_scan || "—")}</span></div>
          </div>
        </div>

        <div class="panel">
          <div class="panel-head">
            <div class="panel-title">${icon("tasks")}最近任务</div>
            <button class="btn sm ghost" id="goto-tasks">全部</button>
          </div>
          <div class="panel-body">
            ${jobRows || `<div class="empty">${icon("tasks")}<div>还没有刷洗或刮削记录</div></div>`}
            <div style="display:flex;gap:8px;margin-top:14px;flex-wrap:wrap">
              <button class="btn sm" id="quick-scrape">${icon("scrape")}补全封面与歌词</button>
              <button class="btn sm" id="quick-wash">${icon("wash")}批量刷洗</button>
            </div>
          </div>
        </div>
      </div>

      <div class="hint-box ${tracks.abnormal ? "warn" : ""}" style="margin-top:14px">
        ${tracks.abnormal
          ? `检测到 <b>${fmtNum(tracks.abnormal)}</b> 首歌曲标签不完整或刮削失败，建议先在「曲库预览 → 异常」中确认，再执行批量刮削。`
          : `曲库状态良好：所有曲目均具备标题、艺术家与专辑标签。`}
      </div>
    `;

    $("#kpi-abnormal").addEventListener("click", openAbnormalDrawer);
    const coverKpi = $("#kpi-cover");
    if (coverKpi) {
      // 统计口径是单曲，跳转也落到「曲库预览 → 单曲」，并按缺失封面筛选
      coverKpi.addEventListener("click", () => {
        const missing = tracks.cover_covered < tracks.total;
        window.App.go("library", {
          mode: "tracks",
          filter: missing ? "missing_cover" : "all",
        });
      });
    }
    $("#goto-scrape").addEventListener("click", () => window.App.go("scrape"));
    $("#goto-tasks").addEventListener("click", () => window.App.go("tasks"));
    $("#quick-scrape").addEventListener("click", () => window.App.go("scrape"));
    $("#quick-wash").addEventListener("click", () => window.App.go("wash"));
    const firstScan = $("#first-scan");
    if (firstScan) firstScan.addEventListener("click", () => window.App.startScan());
    pulseKpis(root);
  }

  async function openAbnormalDrawer() {
    window.TT.openDrawer(
      "异常歌曲明细",
      "缺少核心标签、刮削失败或文件已丢失的曲目",
      `<div class="loading"><span class="spinner"></span>正在检查…</div>`
    );
    try {
      const data = await api("/api/studio/abnormal?limit=300");
      if (!data.items.length) {
        $("#drawer-body").innerHTML = `<div class="empty">${icon("check")}<div>没有发现异常歌曲</div></div>`;
        return;
      }
      const rows = data.items
        .map(
          (item) => `
          <tr>
            <td class="strong" style="max-width:280px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">
              ${esc(item.filename)}${item.missing_file ? ` <span class="tag bad">文件丢失</span>` : ""}
            </td>
            <td>${esc(item.artist || "—")}</td>
            <td>${esc(item.album || "—")}</td>
            <td>${item.reasons.map((r) => `<span class="tag warn">${esc(r)}</span>`).join(" ")}</td>
          </tr>`
        )
        .join("");
      $("#drawer-body").innerHTML = `
        <div class="hint-box" style="margin-bottom:14px">
          共 ${fmtNum(data.total)} 首。可先在「刷洗元数据」中选择「异常歌曲」范围执行标签补全；文件已丢失的曲目建议重新扫描曲库以清理记录。
        </div>
        <div class="table-wrap">
          <table class="table">
            <thead><tr><th>文件名</th><th>艺术家</th><th>专辑</th><th>异常原因</th></tr></thead>
            <tbody>${rows}</tbody>
          </table>
        </div>`;
      $("#drawer-foot").innerHTML = `
        <button class="btn" id="ab-wash">${icon("wash")}刷洗异常歌曲</button>`;
      $("#ab-wash").addEventListener("click", () => {
        window.TT.closeDrawer();
        window.App.go("wash", { scope: "abnormal" });
      });
    } catch (err) {
      $("#drawer-body").innerHTML = `<div class="empty">${icon("alert")}<div>${esc(err.message)}</div></div>`;
    }
  }

  window.Views = window.Views || {};
  window.Views.overview = { render };
})();