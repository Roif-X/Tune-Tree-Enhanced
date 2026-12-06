/* 视图：曲库预览（专辑网格 + 筛选 + 详情抽屉） */
(function () {
  "use strict";
  const {
    $, $$, esc, icon, fmtNum, fmtBytes, fmtBitrate, fmtFormat, fmtPercent,
    api, coverUrl, toast, openDrawer, closeDrawer,
  } = window.TT;

  const FILTERS_ALBUM = [
    { key: "all", label: "全部专辑", icon: "library" },
    { key: "missing_cover", label: "缺失封面", icon: "image" },
    { key: "has_cover", label: "已有封面", icon: "check" },
    { key: "low_res", label: "低清封面", icon: "warn" },
    { key: "oversize", label: "超大封面", icon: "warn" },
    { key: "missing_lyrics", label: "缺失歌词", icon: "lyrics" },
    { key: "incomplete_tags", label: "标签不完整", icon: "alert" },
    { key: "abnormal", label: "异常歌曲", icon: "alert" },
  ];

  // 单曲口径：没有归属专辑的曲目也要能看到，否则和「概况」的总数永远对不上
  const FILTERS_TRACK = [
    { key: "all", label: "全部单曲", icon: "library" },
    { key: "missing_cover", label: "缺失内嵌封面", icon: "image" },
    { key: "has_cover", label: "已有内嵌封面", icon: "check" },
    { key: "missing_lyrics", label: "缺失歌词", icon: "lyrics" },
    { key: "incomplete_tags", label: "标签不完整", icon: "alert" },
    { key: "abnormal", label: "异常曲目", icon: "alert" },
    { key: "orphan", label: "未归属专辑", icon: "warn" },
  ];

  const filtersOf = (mode) => (mode === "tracks" ? FILTERS_TRACK : FILTERS_ALBUM);
  const filterKey = (mode) => (mode === "tracks" ? lib().trackFilter : lib().filter);

  let data = { items: [], total: 0, pages: 1, facets: {} };
  let lastFetch = 0;
  // 从单曲模式点进专辑时，用来在抽屉里高亮那一条
  let focusTrackId = null;
  const lib = () => window.TT.state.library;

  function shell() {
    const mode = lib().mode || "albums";
    const filters = filtersOf(mode);
    const active = filterKey(mode);
    return `
      <div class="library-layout">
        <aside class="filters" id="filters">
          <div class="filters-title">${mode === "tracks" ? "筛选单曲" : "筛选专辑"}</div>
          ${filters.map(
            (f) => `
            <button class="filter-item ${active === f.key ? "is-active" : ""}" data-filter="${f.key}">
              <span style="display:flex;align-items:center;gap:8px">${icon(f.icon)}${esc(f.label)}</span>
              <span class="filter-count" data-count="${f.key}">—</span>
            </button>`
          ).join("")}
        </aside>
        <section class="library-main">
          <div class="toolbar-row">
            <div class="seg" id="lib-mode">
              <button data-mode="albums" class="${mode === "albums" ? "is-active" : ""}">专辑</button>
              <button data-mode="tracks" class="${mode === "tracks" ? "is-active" : ""}">单曲</button>
            </div>
            <label class="search-box">
              ${icon("search")}
              <input type="text" id="lib-q" placeholder="${mode === "tracks" ? "搜索曲名、艺术家或专辑…" : "搜索专辑、艺术家或曲名…"}" value="${esc(lib().q)}">
            </label>
            <select class="select" id="lib-sort">
              <option value="artist" ${lib().sort === "artist" ? "selected" : ""}>按艺术家排序</option>
              <option value="title" ${lib().sort === "title" ? "selected" : ""}>按专辑名排序</option>
              ${mode === "tracks" ? `<option value="album" ${lib().sort === "album" ? "selected" : ""}>按专辑归组</option>` : ""}
              <option value="size" ${lib().sort === "size" ? "selected" : ""}>按体积排序</option>
              <option value="tracks" ${lib().sort === "tracks" ? "selected" : ""} ${mode === "tracks" ? "hidden" : ""}>按曲目数排序</option>
              <option value="date" ${lib().sort === "date" ? "selected" : ""}>按加入时间排序</option>
            </select>
            ${mode === "albums" ? `<button class="btn sm ghost" id="lib-select-all">全选本页</button>` : ""}
            <div id="lib-selection" class="hidden" style="display:flex;align-items:center;gap:8px">
              <span class="muted" id="lib-sel-count">已选 0 张</span>
              <button class="btn sm primary" id="lib-batch-wash">${icon("wash")}批量刷洗</button>
              <button class="btn sm ghost" id="lib-clear-sel">取消</button>
            </div>
          </div>
          <div class="album-grid" id="album-grid">
            <div class="loading" style="grid-column:1/-1"><span class="spinner"></span>正在读取曲库…</div>
          </div>
          <div class="pager" id="lib-pager"></div>
        </section>
      </div>`;
  }

  function badges(item) {
    const flags = item.flags || [];
    const tags = [];
    if (item.dominant_format) {
      tags.push(`<span class="tag">${fmtFormat(item.dominant_format)}</span>`);
    }
    if (item.cover.exists && item.cover.side) {
      tags.push(`<span class="tag">${item.cover.side}px</span>`);
    }
    if (flags.includes("low_res")) tags.push(`<span class="tag warn">低清</span>`);
    if (flags.includes("oversize")) tags.push(`<span class="tag warn">超大</span>`);
    if (flags.includes("abnormal")) tags.push(`<span class="tag bad">异常</span>`);
    if (flags.includes("incomplete_tags")) tags.push(`<span class="tag warn">标签缺${item.tag_gap_count || 0}</span>`);
    if (!item.cover.exists) tags.push(`<span class="tag">无封面</span>`);
    return tags.join("");
  }

  function card(item) {
    const selected = lib().selection.has(item.id);
    const url = item.cover.exists || item.cover.folder ? coverUrl(item) : "";
    return `
      <article class="album-card" data-id="${item.id}">
        <div class="album-cover">
          ${url ? `<img loading="lazy" src="${esc(url)}" alt="">` : `<div class="placeholder">${icon("disc")}</div>`}
          <button class="album-check ${selected ? "checked" : ""}" data-check="${item.id}" title="选择该专辑">${icon("check")}</button>
          <div class="album-badges">${badges(item)}</div>
          <div class="album-actions">
            <button class="btn sm" data-scrape="${item.id}">${icon("scrape")}刮削</button>
            <button class="btn sm" data-wash="${item.id}">${icon("wash")}刷洗</button>
          </div>
        </div>
        <div class="album-meta">
          <div class="album-title" title="${esc(item.title)}">${esc(item.title || "未命名专辑")}</div>
          <div class="album-artist">${esc(item.artist)}${item.year ? " · " + esc(item.year) : ""}</div>
          <div class="album-info">
            <span>${fmtNum(item.track_count)} 首</span><span>·</span><span>${fmtBytes(item.size)}</span>
            <span>·</span><span>${fmtBitrate(item.avg_bitrate)}</span>
          </div>
        </div>
      </article>`;
  }

  function trackRow(item, focusId) {
    const gaps = item.gaps || [];
    return `
      <tr class="track-row ${focusId && focusId === item.id ? "is-focus" : ""}" data-track="${item.id}" data-album="${item.album_id || ""}" style="cursor:${item.album_id ? "pointer" : "default"}">
        <td class="num" style="width:48px">${item.track_num != null ? String(item.track_num).padStart(2, "0") : "—"}</td>
        <td class="strong" style="max-width:300px">
          <div style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(item.title || item.filename)}</div>
          ${item.orphan ? `<div style="margin-top:4px"><span class="tag warn">未归属专辑</span></div>` : ""}
        </td>
        <td style="max-width:150px"><div style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(item.artist)}</div></td>
        <td style="max-width:200px"><div style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(item.album)}</div></td>
        <td class="num" style="white-space:nowrap">${fmtFormat(item.ext)} · ${fmtBitrate(item.bitrate)}</td>
        <td style="width:96px;white-space:nowrap">${item.has_cover ? `<span class="tag ok">封面</span>` : `<span class="tag">无封面</span>`} ${item.has_lyrics ? `<span class="tag ok">歌词</span>` : `<span class="tag">无歌词</span>`}</td>
        <td style="max-width:220px">${gaps.length ? gaps.map((g) => `<span class="tag warn">缺${esc(g)}</span>`).join(" ") : `<span class="tag ok">完整</span>`}</td>
      </tr>`;
  }

  function paint() {
    const mode = lib().mode || "albums";
    const grid = $("#album-grid");
    if (!grid) return;

    if (mode === "tracks") {
      const rows = data.items.map((item) => trackRow(item, focusTrackId)).join("");
      grid.style.display = "block";
      grid.innerHTML = data.items.length
        ? `<div class="table-wrap"><table class="table">
             <thead><tr><th>#</th><th>标题</th><th>艺术家</th><th>专辑</th><th>格式</th><th>标签状态</th><th>缺失字段</th></tr></thead>
             <tbody>${rows}</tbody></table></div>
             <div class="muted" style="font-size:11.5px;margin-top:8px">点击任意一行可跳转到它所属的专辑；未归属专辑的曲目没有可跳转目标。</div>`
        : `<div class="empty">${icon("library")}<div>该筛选条件下没有曲目</div><div class="muted" style="margin-top:6px">试试换个筛选条件，或先扫描曲库</div></div>`;
      grid.querySelectorAll(".track-row").forEach((node) => {
        node.addEventListener("click", () => {
          const albumId = Number(node.dataset.album || 0);
          if (!albumId) {
            toast("这条曲目还没有归属专辑，先刮削或整理后才能跳转", "warn");
            return;
          }
          openAlbum(albumId, Number(node.dataset.track));
        });
      });
    } else {
      grid.style.display = "";
      if (!data.items.length) {
        grid.innerHTML = `<div class="empty" style="grid-column:1/-1">${icon("disc")}
        <div>该筛选条件下没有专辑</div>
        <div class="muted" style="margin-top:6px">试试切换筛选条件，或先执行一次扫描</div>
      </div>`;
      } else {
        grid.innerHTML = data.items.map(card).join("");
      }

      // 卡片事件
      $$("#album-grid .album-card").forEach((node) => {
        const id = Number(node.dataset.id);
        node.addEventListener("click", (event) => {
          if (event.target.closest("[data-check]")) return;
          if (event.target.closest("[data-scrape]")) {
            startScrapeAlbum(id);
            return;
          }
          if (event.target.closest("[data-wash]")) {
            lib().selection = new Set([id]);
            window.App.go("wash", { scope: "selection" });
            return;
          }
          openAlbum(id);
        });
        const check = node.querySelector("[data-check]");
        check.addEventListener("click", (event) => {
          event.stopPropagation();
          toggleSelect(id, check);
        });
      });
    }

    const pager = $("#lib-pager");
    if (pager) {
      const unit = mode === "tracks" ? "首单曲" : "张专辑";
      pager.innerHTML = data.total
        ? `<button class="btn sm ghost" id="pg-prev" ${lib().page <= 1 ? "disabled" : ""}>上一页</button>
           <span>第 ${lib().page} / ${data.pages} 页 · 共 ${fmtNum(data.total)} ${unit}</span>
           <button class="btn sm ghost" id="pg-next" ${lib().page >= data.pages ? "disabled" : ""}>下一页</button>`
        : "";
      if ($("#pg-prev")) $("#pg-prev").addEventListener("click", () => { lib().page -= 1; load(); });
      if ($("#pg-next")) $("#pg-next").addEventListener("click", () => { lib().page += 1; load(); });
    }

    const facets = data.facets || {};
    filtersOf(mode).forEach((f) => {
      const node = document.querySelector(`[data-count="${f.key}"]`);
      if (node) node.textContent = facets[f.key] != null ? fmtNum(facets[f.key]) : "—";
    });

    updateSelectionBar();
  }

  function updateSelectionBar() {
    const bar = $("#lib-selection");
    if (!bar) return;
    const count = lib().selection.size;
    bar.classList.toggle("hidden", count === 0);
    if (count) $("#lib-sel-count").textContent = `已选 ${count} 张`;
  }

  function toggleSelect(id, node) {
    const sel = lib().selection;
    if (sel.has(id)) sel.delete(id);
    else sel.add(id);
    node.classList.toggle("checked", sel.has(id));
    updateSelectionBar();
  }

  async function load() {
    const mode = lib().mode || "albums";
    const grid = $("#album-grid");
    if (grid && !data.items.length) {
      grid.innerHTML = `<div class="loading" style="grid-column:1/-1"><span class="spinner"></span>正在读取曲库…</div>`;
    }
    const params = new URLSearchParams({
      filter: filterKey(mode),
      q: lib().q,
      sort: mode === "tracks" && lib().sort === "tracks" ? "artist" : lib().sort,
      page: String(lib().page),
      size: String(mode === "tracks" ? 100 : lib().size),
    });
    const endpoint = mode === "tracks" ? "/api/studio/tracks?" : "/api/studio/albums?";
    try {
      data = await api(endpoint + params.toString());
      lastFetch = Date.now();
      paint();
    } catch (err) {
      if (grid) grid.innerHTML = `<div class="empty" style="grid-column:1/-1">${icon("alert")}<div>${esc(err.message)}</div></div>`;
    }
  }

  async function startScrapeAlbum(albumId) {
    try {
      const ok = await window.TT.confirm(
        "刮削该专辑",
        "将按「刮削中心」的音源顺序与封面规范，抓取元数据、封面与歌词。\n开始后可在「任务与日志」查看进度。",
        "开始刮削"
      );
      if (!ok) return;
      const resp = await api("/api/studio/scrape/run", {
        method: "POST",
        body: { scope: { mode: "albums", album_ids: [albumId] } },
      });
      if (resp && resp.job) {
        toast("刮削任务已启动，可在任务页查看进度", "ok");
        window.App.watchJob(resp.job.id);
      }
    } catch (err) {
      toast(err.message, "error");
    }
  }

  async function openAlbum(albumId, trackId) {
    focusTrackId = trackId || null;
    openDrawer("专辑详情", "正在读取曲目…", `<div class="loading"><span class="spinner"></span>加载中…</div>`);
    let album = lib().mode === "tracks" ? null : data.items.find((item) => item.id === albumId);
    let tracksResp;
    try {
      tracksResp = await api(`/api/studio/albums/${albumId}/tracks`);
    } catch (err) {
      $("#drawer-body").innerHTML = `<div class="empty">${icon("alert")}<div>${esc(err.message)}</div></div>`;
      return;
    }
    if (!album) {
      album = {
        id: albumId,
        title: (tracksResp.tracks[0] || {}).album || "未命名专辑",
        artist: (tracksResp.tracks[0] || {}).artist || "未知艺术家",
        year: (tracksResp.tracks[0] || {}).year || "",
        dir: "",
        cover: { exists: false, url: "" },
        size: tracksResp.tracks.reduce((sum, t) => sum + t.size, 0),
      };
    }

    const tracks = tracksResp.tracks;
    const url = album.cover && album.cover.exists ? coverUrl(album) : "";
    const lyricCount = tracks.filter((t) => t.has_lyrics).length;
    const coverCount = tracks.filter((t) => t.has_cover).length;
    const avgBitrate = tracks.length
      ? Math.round(tracks.reduce((sum, t) => sum + (t.bitrate || 0), 0) / tracks.length)
      : 0;

    const rows = tracks
      .map(
        (track) => `
        <tr ${focusTrackId === track.id ? `class="is-focus" id="focus-track"` : ""}>
          <td class="num" style="width:44px">${track.track_num != null ? String(track.track_num).padStart(2, "0") : "—"}</td>
          <td class="strong" style="max-width:280px">
            <div style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(track.title || track.filename)}</div>
            ${track.reasons.length ? `<div style="margin-top:4px">${track.reasons.map((r) => `<span class="tag warn">${esc(r)}</span>`).join(" ")}</div>` : ""}
          </td>
          <td>${esc(track.artist || "—")}</td>
          <td class="num">${fmtFormat(track.ext)} · ${fmtBitrate(track.bitrate)}</td>
          <td style="width:52px" title="内嵌封面">${track.has_cover ? `<span class="tag ok">封面</span>` : `<span class="tag">无</span>`}</td>
          <td style="width:52px" title="歌词">${track.has_lyrics ? `<span class="tag ok">歌词</span>` : `<span class="tag">无</span>`}</td>
        </tr>`
      )
      .join("");

    $("#drawer-title").textContent = album.title || "专辑详情";
    $("#drawer-sub").textContent = `${album.artist || "未知艺术家"}${album.year ? " · " + album.year : ""}`;
    $("#drawer-body").innerHTML = `
      <div class="album-hero">
        ${url ? `<img src="${esc(url)}" alt="">` : `<div class="ph">${icon("disc")}</div>`}
        <div style="min-width:0">
          <h4>${esc(album.title || "未命名专辑")}</h4>
          <div class="by">${esc(album.artist || "未知艺术家")}${album.year ? " · " + esc(album.year) : ""}</div>
          ${album.dir ? `<div class="path">${esc(album.dir)}</div>` : ""}
          <div class="hero-stats">
            <div><b>${fmtNum(tracks.length)}</b><span>曲目</span></div>
            <div><b>${fmtBytes(album.size || 0)}</b><span>体积</span></div>
            <div><b>${fmtBitrate(avgBitrate)}</b><span>平均码率</span></div>
            <div><b>${fmtPercent(coverCount, tracks.length)}</b><span>内嵌封面</span></div>
            <div><b>${fmtPercent(lyricCount, tracks.length)}</b><span>歌词</span></div>
          </div>
        </div>
      </div>
      ${album.cover && album.cover.exists ? `<div class="hint-box" style="margin-bottom:12px">专辑封面 ${album.cover.side ? album.cover.side + "×" + album.cover.side + " 像素 · " : ""}${album.cover.kb || 0} KB</div>` : `<div class="hint-box warn" style="margin-bottom:12px">该专辑还没有封面文件，可在「刷洗元数据」中一键补全。</div>`}
      <div class="table-wrap">
        <table class="table">
          <thead><tr><th>#</th><th>标题</th><th>艺术家</th><th>格式</th><th colspan="2">标签</th></tr></thead>
          <tbody>${rows || `<tr><td colspan="6"><div class="empty">该专辑暂无曲目</div></td></tr>`}</tbody>
        </table>
      </div>`;

    $("#drawer-foot").innerHTML = `
      <button class="btn ghost" data-act="close">关闭</button>
      <button class="btn" data-act="scrape">${icon("scrape")}刮削此专辑</button>
      <button class="btn primary" data-act="wash">${icon("wash")}刷洗此专辑</button>`;
    $("#drawer-foot [data-act='close']").addEventListener("click", closeDrawer);
    $("#drawer-foot [data-act='scrape']").addEventListener("click", () => startScrapeAlbum(albumId));
    $("#drawer-foot [data-act='wash']").addEventListener("click", () => {
      lib().selection = new Set([albumId]);
      closeDrawer();
      window.App.go("wash", { scope: "selection" });
    });

    const focusRow = $("#focus-track");
    if (focusRow) {
      focusRow.scrollIntoView({ block: "center" });
      focusRow.classList.add("flash");
    }
  }

  async function render(root) {
    const state = lib();
    state.mode = state.mode === "tracks" ? "tracks" : "albums";
    state.filter = state.filter || "all";
    state.trackFilter = state.trackFilter || "all";
    state.selection = state.selection || new Set();

    root.innerHTML = shell();

    $("#lib-mode").addEventListener("click", (event) => {
      const btn = event.target.closest("[data-mode]");
      if (!btn || btn.dataset.mode === state.mode) return;
      state.mode = btn.dataset.mode;
      state.page = 1;
      data = { items: [], total: 0, pages: 1, facets: {} };
      render(root);
    });

    $("#filters").addEventListener("click", (event) => {
      const btn = event.target.closest("[data-filter]");
      if (!btn) return;
      if (state.mode === "tracks") state.trackFilter = btn.dataset.filter;
      else state.filter = btn.dataset.filter;
      state.page = 1;
      $$("#filters .filter-item").forEach((n) => n.classList.toggle("is-active", n === btn));
      load();
    });

    let qTimer = null;
    $("#lib-q").addEventListener("input", (event) => {
      clearTimeout(qTimer);
      qTimer = setTimeout(() => {
        state.q = event.target.value.trim();
        state.page = 1;
        load();
      }, 260);
    });
    $("#lib-sort").addEventListener("change", (event) => {
      state.sort = event.target.value;
      state.page = 1;
      load();
    });
    if ($("#lib-select-all")) {
      $("#lib-select-all").addEventListener("click", () => {
        data.items.forEach((item) => state.selection.add(item.id));
        paint();
      });
    }
    if ($("#lib-clear-sel")) {
      $("#lib-clear-sel").addEventListener("click", () => {
        state.selection.clear();
        paint();
      });
    }
    if ($("#lib-batch-wash")) {
      $("#lib-batch-wash").addEventListener("click", () => {
        window.App.go("wash", { scope: "selection" });
      });
    }

    await load();
  }

  window.Views = window.Views || {};
  window.Views.library = { render, get data() { return data; }, reload: load };
})();