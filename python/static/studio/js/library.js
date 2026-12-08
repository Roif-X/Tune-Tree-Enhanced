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

  function filterLabel(mode, f) {
    if (mode !== "tracks") return f.label;
    const side = coverMode === "folder" ? "目录" : "内嵌";
    if (f.key === "missing_cover") return `缺失${side}封面`;
    if (f.key === "has_cover") return `已有${side}封面`;
    return f.label;
  }

  const filtersOf = (mode) => (mode === "tracks" ? FILTERS_TRACK : FILTERS_ALBUM);
  const filterKey = (mode) => (mode === "tracks" ? lib().trackFilter : lib().filter);

  let data = { items: [], total: 0, pages: 1, facets: {} };
  let lastFetch = 0;
  let coverMode = "embed";
  // 从单曲模式点进专辑时，用来在抽屉里高亮那一条
  let focusTrackId = null;
  const lib = () => window.TT.state.library;

  function trackSel() {
    const state = lib();
    return state.selectionTracks || (state.selectionTracks = new Set());
  }

  /* ── 真实目录浏览模式 ──────────────────────────────────────────────
   * 与「专辑 / 单曲」的元数据视图并列：直接读取当前音乐库所在磁盘的
   * 真实文件夹结构。后端复用 /api/files（已有 commonpath 穿越防护），
   * 前端只负责逐级导航与展示，不引入新的权限面。
   */
  const DIR_PAGE_SIZE = 200;
  const DIR_MODES = ["albums", "tracks", "dirs"];
  let dirData = { items: [], total: 0 };
  let dirRootPath = "";

  function dirState() {
    const s = lib();
    return s.dir || (s.dir = { path: "", sort: "name", search: "", offset: 0 });
  }

  // 路径可能含引号，插入 HTML 属性前需额外转义单引号
  function attr(value) {
    return esc(value).replace(/'/g, "&#39;");
  }

  function dirBreadcrumbHtml(rel) {
    const parts = String(rel || "").split("/").filter(Boolean);
    let acc = "";
    let html = `<button class="dir-crumb" data-dir-crumb="">${icon("library")} 音乐库根目录</button>`;
    parts.forEach((part) => {
      acc = acc ? `${acc}/${part}` : part;
      html += `<span class="dir-crumb-sep">/</span><button class="dir-crumb" data-dir-crumb="${attr(acc)}">${esc(part)}</button>`;
    });
    return html;
  }

  function dirToolbarHtml() {
    const d = dirState();
    return `
      <button class="btn sm ghost" id="dir-up" title="返回上级目录">${icon("chevron")} 上级</button>
      <label class="search-box">
        ${icon("search")}
        <input type="text" id="dir-q" placeholder="搜索当前目录下的文件或文件夹…" value="${esc(d.search)}">
      </label>
      <select class="select" id="dir-sort">
        <option value="name" ${d.sort === "name" ? "selected" : ""}>按名称排序</option>
        <option value="date" ${d.sort === "date" ? "selected" : ""}>按修改时间排序</option>
      </select>
      <button class="btn sm ghost" id="dir-refresh" title="重新读取当前目录">${icon("refresh")} 刷新</button>`;
  }

  function shell() {
    const mode = lib().mode || "albums";
    const isDir = mode === "dirs";
    const filters = filtersOf(mode);
    const active = filterKey(mode);
    return `
      <div class="library-layout">
        <aside class="filters" id="filters">
          ${isDir ? `
            <div class="filters-title">真实目录</div>
            <div class="dir-side">
              <div class="dir-side-label">音乐库根目录</div>
              <div class="dir-side-path" id="dir-root">读取中…</div>
              <div class="dir-side-label" style="margin-top:16px">关于此模式</div>
              <div class="dir-side-note">按磁盘上的实际文件夹逐级浏览，与「专辑 / 单曲」的元数据视图相互独立。可用来核对扫描是否漏掉文件，或查看尚未入库的音频。</div>
              <div class="dir-side-stat" id="dir-side-stat"></div>
            </div>` : `
            <div class="filters-title">${mode === "tracks" ? "筛选单曲" : "筛选专辑"}</div>
            ${filters.map(
              (f) => `
              <button class="filter-item ${active === f.key ? "is-active" : ""}" data-filter="${f.key}">
                <span style="display:flex;align-items:center;gap:8px">${icon(f.icon)}${esc(filterLabel(mode, f))}</span>
                <span class="filter-count" data-count="${f.key}">—</span>
              </button>`
            ).join("")}`}
        </aside>
        <section class="library-main">
          <div class="toolbar-row">
            <div class="seg" id="lib-mode">
              <button data-mode="albums" class="${mode === "albums" ? "is-active" : ""}">专辑</button>
              <button data-mode="tracks" class="${mode === "tracks" ? "is-active" : ""}">单曲</button>
              <button data-mode="dirs" class="${isDir ? "is-active" : ""}">目录</button>
            </div>
            ${isDir ? dirToolbarHtml() : `
            <div class="seg" id="lib-cover-mode" title="封面统计与显示口径">
              <button data-cmode="embed" class="${coverMode === "embed" ? "is-active" : ""}">内嵌封面</button>
              <button data-cmode="folder" class="${coverMode === "folder" ? "is-active" : ""}">目录封面</button>
            </div>
            <label class="search-box">
              ${icon("search")}
              <input type="text" id="lib-q" placeholder="搜索曲名、艺术家、专辑或文件名…" value="${esc(lib().q)}">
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
              <button class="btn sm ghost" id="lib-clear-sel">取消</button>
            </div>`}
          </div>
          ${isDir ? `<div class="dir-breadcrumb" id="dir-breadcrumb"></div>` : ""}
          <div class="album-grid" id="album-grid">
            <div class="loading" style="grid-column:1/-1"><span class="spinner"></span>正在读取${isDir ? "目录" : "曲库"}…</div>
          </div>
          <div class="pager" id="lib-pager"></div>
        </section>
      </div>
      ${isDir ? "" : `
      <div class="selection-dock" id="lib-dock" hidden>
        <span class="dock-count" id="dock-count"></span>
        <div class="dock-actions">
          <button class="btn sm primary" id="dock-manual">${icon("scrape")}手动刮削</button>
          <button class="btn sm" id="dock-wash">${icon("wash")}刷洗队列</button>
          <button class="btn sm danger solid" id="dock-clear">${icon("alert")}清空元数据</button>
        </div>
      </div>`}`;
  }

  function badges(item) {
    const flags = item.flags || [];
    const tags = [];
    if (item.dominant_format) {
      tags.push(`<span class="tag">${fmtFormat(item.dominant_format)}</span>`);
    }
    if (item.cover.exists && item.cover.side) {
      const sideLabel = item.cover.mode === "folder" ? "目录" : "内嵌";
      tags.push(`<span class="tag">${sideLabel} ${item.cover.side}px</span>`);
    }
    if (flags.includes("low_res")) tags.push(`<span class="tag warn">低清</span>`);
    if (flags.includes("oversize")) tags.push(`<span class="tag warn">超大</span>`);
    if (flags.includes("abnormal")) tags.push(`<span class="tag bad">异常</span>`);
    if (flags.includes("incomplete_tags")) tags.push(`<span class="tag warn">标签缺${item.tag_gap_count || 0}</span>`);
    if (!item.cover.exists) {
      tags.push(`<span class="tag">无${item.cover.mode === "folder" ? "目录" : "内嵌"}封面</span>`);
    }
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
    const selected = trackSel().has(item.id);
    // 无论整体用哪种封面口径，单曲这一栏都如实显示「内嵌」情况
    const coverCell = item.embedded_cover
      ? `<span class="tag ok">内嵌${item.embedded_side ? " " + item.embedded_side + "px" : ""}</span>`
      : `<span class="tag">无内嵌</span>`;
    const modeCell = item.cover_mode === "folder"
      ? (item.has_cover ? `<span class="tag ok">有目录封面</span>` : `<span class="tag warn">无目录封面</span>`)
      : "";
    return `
      <tr class="track-row ${focusId && focusId === item.id ? "is-focus" : ""}" data-track="${item.id}" data-album="${item.album_id || ""}" style="cursor:pointer">
        <td class="num" style="width:34px"><input type="checkbox" class="row-check" data-track-check="${item.id}" ${selected ? "checked" : ""}></td>
        <td class="num" style="width:48px">${item.track_num != null ? String(item.track_num).padStart(2, "0") : "—"}</td>
        <td class="strong" style="max-width:280px">
          <div style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(item.title || item.filename)}</div>
          ${item.orphan ? `<div style="margin-top:4px"><span class="tag warn">未归属专辑</span></div>` : ""}
        </td>
        <td style="max-width:140px"><div style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(item.artist)}</div></td>
        <td style="max-width:180px"><div style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(item.album)}</div></td>
        <td class="num" style="white-space:nowrap">${fmtFormat(item.ext)} · ${fmtBitrate(item.bitrate)}</td>
        <td style="width:150px;white-space:nowrap">${coverCell} ${modeCell} ${item.has_lyrics ? `<span class="tag ok">歌词</span>` : `<span class="tag">无歌词</span>`}</td>
        <td style="max-width:180px">${gaps.length ? gaps.map((g) => `<span class="tag warn">缺${esc(g)}</span>`).join(" ") : `<span class="tag ok">完整</span>`}</td>
        <td style="width:132px;white-space:nowrap">
          <button class="btn sm ghost" data-manual-track="${item.id}">手动刮削</button>
          ${item.album_id ? `<button class="icon-btn" data-album-link="${item.album_id}" title="查看所属专辑">${icon("chevron")}</button>` : ""}
        </td>
      </tr>`;
  }

  function dirRow(item) {
    const isDir = item.is_dir;
    const glyph = isDir
      ? icon("folder")
      : item.is_audio
        ? icon("play")
        : `<span class="dir-generic">•</span>`;
    const type = isDir
      ? `<span class="tag blue">文件夹</span>`
      : item.is_audio
        ? `<span class="tag ok">音频</span>`
        : `<span class="tag">${esc(item.ext || "文件")}</span>`;
    const actions = isDir
      ? `<button class="btn sm ghost" data-dir-open="${attr(item.path)}">进入</button>`
      : item.is_audio
        ? `<button class="btn sm ghost" data-file-detail="${attr(item.path)}" data-file-name="${attr(item.name)}">详情</button>
           <a class="btn sm ghost" href="/api/files/download?path=${encodeURIComponent(item.path)}&token=${encodeURIComponent(window.TT.state.token)}" download title="下载该音频">下载</a>`
        : `<span class="muted">—</span>`;
    return `
      <tr class="dir-row ${isDir ? "is-dir" : ""}" data-dir-path="${attr(item.path)}"
          data-dir-isdir="${isDir}" data-dir-audio="${item.is_audio}" data-dir-name="${attr(item.name)}"
          style="${isDir || item.is_audio ? "cursor:pointer" : ""}">
        <td class="strong"><div class="dir-name">${glyph}${esc(item.name)}</div></td>
        <td>${type}</td>
        <td class="num">${isDir ? "—" : fmtBytes(item.size)}</td>
        <td class="num">${esc(item.mtime)}</td>
        <td>${actions}</td>
      </tr>`;
  }

  function enterDir(path) {
    const d = dirState();
    d.path = path || "";
    d.offset = 0;
    d.search = "";
    const box = $("#dir-q");
    if (box) box.value = "";
    load();
  }

  // 按文件名在曲库里找对应曲目，找到就复用现有详情抽屉；未入库则如实提示。
  async function openDirFile(name) {
    try {
      const resp = await api(`/api/studio/tracks?filter=all&q=${encodeURIComponent(name)}&size=200`);
      const hit = (resp.items || []).find((t) => t.filename === name);
      if (hit) return window.TT.openTrackDetail(hit.id);
    } catch (err) {
      // 查询失败时走下面的降级提示
    }
    toast(`「${name}」尚未登记到曲库，可先执行一次扫描入库`, "warn");
  }

  function bindDirEvents() {
    $$("#album-grid .dir-row").forEach((row) => {
      row.addEventListener("click", (event) => {
        if (event.target.closest("button") || event.target.closest("a")) return;
        if (row.dataset.dirIsdir === "true") return enterDir(row.dataset.dirPath);
        if (row.dataset.dirAudio === "true") return openDirFile(row.dataset.dirName);
      });
    });
    $$("#album-grid [data-dir-open]").forEach((btn) => {
      btn.addEventListener("click", () => enterDir(btn.dataset.dirOpen));
    });
    $$("#album-grid [data-file-detail]").forEach((btn) => {
      btn.addEventListener("click", () => openDirFile(btn.dataset.fileName));
    });
    const crumbs = $("#dir-breadcrumb");
    if (crumbs) {
      $$("#dir-breadcrumb [data-dir-crumb]").forEach((btn) => {
        btn.addEventListener("click", () => {
          const d = dirState();
          const next = btn.dataset.dirCrumb;
          if (next === d.path) return;
          d.path = next;
          d.offset = 0;
          load();
        });
      });
    }
  }

  function paintDirs() {
    const grid = $("#album-grid");
    if (!grid) return;
    grid.style.display = "block";
    const d = dirState();
    const crumb = $("#dir-breadcrumb");
    if (crumb) crumb.innerHTML = dirBreadcrumbHtml(d.path);

    if (!dirData.items.length) {
      grid.innerHTML = `<div class="empty">${icon("folder")}
        <div>${d.search ? "没有匹配的文件或文件夹" : "此目录为空"}</div>
        <div class="muted" style="margin-top:6px">${d.path ? "点击上方「上级」返回" : "这是当前音乐库的根目录"}</div>
      </div>`;
    } else {
      grid.innerHTML = `<div class="table-wrap"><table class="table dir-table">
        <thead><tr><th>名称</th><th style="width:92px">类型</th><th style="width:110px">大小</th><th style="width:160px">修改时间</th><th style="width:170px">操作</th></tr></thead>
        <tbody>${dirData.items.map(dirRow).join("")}</tbody></table></div>`;
      bindDirEvents();
    }

    const stat = $("#dir-side-stat");
    if (stat) stat.textContent = `本层共 ${fmtNum(dirData.total)} 项`;

    const pager = $("#lib-pager");
    if (pager) {
      const pages = Math.max(1, Math.ceil(dirData.total / DIR_PAGE_SIZE));
      const page = Math.floor(d.offset / DIR_PAGE_SIZE) + 1;
      pager.innerHTML = dirData.total
        ? `<button class="btn sm ghost" id="dir-prev" ${page <= 1 ? "disabled" : ""}>上一页</button>
           <span>第 ${page} / ${pages} 页 · 共 ${fmtNum(dirData.total)} 项</span>
           <button class="btn sm ghost" id="dir-next" ${page >= pages ? "disabled" : ""}>下一页</button>`
        : "";
      if ($("#dir-prev")) {
        $("#dir-prev").addEventListener("click", () => {
          d.offset = Math.max(0, d.offset - DIR_PAGE_SIZE);
          load();
        });
      }
      if ($("#dir-next")) {
        $("#dir-next").addEventListener("click", () => {
          d.offset += DIR_PAGE_SIZE;
          load();
        });
      }
    }
  }

  function paint() {
    const mode = lib().mode || "albums";
    const grid = $("#album-grid");
    if (!grid) return;

    if (mode === "dirs") {
      paintDirs();
      return;
    }

    if (mode === "tracks") {
      const rows = data.items.map((item) => trackRow(item, focusTrackId)).join("");
      grid.style.display = "block";
      grid.innerHTML = data.items.length
        ? `<div class="table-wrap"><table class="table">
             <thead><tr><th></th><th>#</th><th>标题</th><th>艺术家</th><th>专辑</th><th>格式</th><th>标签状态</th><th>缺失字段</th><th>操作</th></tr></thead>
             <tbody>${rows}</tbody></table></div>
             <div class="muted" style="font-size:11.5px;margin-top:8px">点击任意一行查看单曲详情；行尾箭头可直接跳到所属专辑。勾选一首可「手动刮削」，勾选多首可加入「刷洗队列」。</div>`
        : `<div class="empty">${icon("library")}<div>该筛选条件下没有曲目</div><div class="muted" style="margin-top:6px">试试换个筛选条件，或先扫描曲库</div></div>`;
      grid.querySelectorAll(".track-row").forEach((node) => {
        node.addEventListener("click", (event) => {
          if (event.target.closest("[data-track-check]") || event.target.closest("[data-manual-track]")) return;
          const albumLink = event.target.closest("[data-album-link]");
          if (albumLink) {
            openAlbum(Number(albumLink.dataset.albumLink), Number(node.dataset.track));
            return;
          }
          window.TT.openTrackDetail(Number(node.dataset.track));
        });
      });
      grid.querySelectorAll("[data-track-check]").forEach((box) => {
        box.addEventListener("click", (event) => event.stopPropagation());
        box.addEventListener("change", () => {
          const id = Number(box.dataset.trackCheck);
          const sel = trackSel();
          if (box.checked) sel.add(id);
          else sel.delete(id);
          updateSelectionBar();
        });
      });
      grid.querySelectorAll("[data-manual-track]").forEach((btn) => {
        btn.addEventListener("click", (event) => {
          event.stopPropagation();
          window.TT.openManualScrape(Number(btn.dataset.manualTrack));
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
    const mode = lib().mode || "albums";
    const count = mode === "tracks" ? trackSel().size : lib().selection.size;
    const unit = mode === "tracks" ? "首" : "张";
    const bar = $("#lib-selection");
    if (bar) {
      bar.classList.toggle("hidden", count === 0);
      if (count) $("#lib-sel-count").textContent = `已选 ${count} ${unit}`;
    }
    const dock = $("#lib-dock");
    if (!dock) return;
    dock.hidden = count === 0;
    if (!count) return;
    $("#dock-count").textContent = `已选 ${count} ${unit}`;
    // 单选 → 手动刮削；多选 → 刷洗队列。两个按钮互斥点亮。
    const multi = count > 1;
    const manual = $("#dock-manual");
    const washBtn = $("#dock-wash");
    manual.classList.toggle("is-disabled", multi);
    manual.disabled = multi;
    washBtn.disabled = !multi;
    washBtn.classList.toggle("is-disabled", !multi);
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

    if (mode === "dirs") {
      if (grid) {
        grid.innerHTML = `<div class="loading" style="grid-column:1/-1"><span class="spinner"></span>正在读取目录…</div>`;
      }
      const d = dirState();
      const params = new URLSearchParams({
        path: d.path,
        limit: String(DIR_PAGE_SIZE),
        offset: String(d.offset),
        sort: d.sort,
        folders_first: "true",
      });
      if (d.search) params.set("search", d.search);
      try {
        dirData = await api("/api/files?" + params.toString());
        // Windows 上后端返回反斜杠路径；统一成正斜杠，面包屑与下级请求才能正确逐级拼接
        (dirData.items || []).forEach((it) => { it.path = String(it.path).replace(/\\/g, "/"); });
        // 库根路径只取一次，展示在左侧信息面板，便于确认当前浏览的是哪个库
        if (!dirRootPath) {
          try {
            const settings = await api("/api/studio/settings");
            dirRootPath = (settings.paths && settings.paths.library_root) || "—";
          } catch (err) {
            dirRootPath = "—";
          }
        }
        const rootNode = $("#dir-root");
        if (rootNode) rootNode.textContent = dirRootPath;
        paint();
      } catch (err) {
        if (grid) {
          grid.innerHTML = `<div class="empty" style="grid-column:1/-1">${icon("alert")}<div>${esc(err.message)}</div></div>`;
        }
      }
      return;
    }

    if (grid && !data.items.length) {
      grid.innerHTML = `<div class="loading" style="grid-column:1/-1"><span class="spinner"></span>正在读取曲库…</div>`;
    }
    const params = new URLSearchParams({
      filter: filterKey(mode),
      q: lib().q,
      sort: mode === "tracks" && lib().sort === "tracks" ? "artist" : lib().sort,
      page: String(lib().page),
      size: String(mode === "tracks" ? 100 : lib().size),
      // 只是预览口径，不回写 settings，避免牵连刷洗 / 刮削的封面模式
      cover_mode: coverMode,
    });
    const endpoint = mode === "tracks" ? "/api/studio/tracks?" : "/api/studio/albums?";
    try {
      data = await api(endpoint + params.toString());
      coverMode = data.cover_mode || coverMode;
      $$("#lib-cover-mode button").forEach((n) => n.classList.toggle("is-active", n.dataset.cmode === coverMode));
      lastFetch = Date.now();
      paint();
    } catch (err) {
      if (grid) grid.innerHTML = `<div class="empty" style="grid-column:1/-1">${icon("alert")}<div>${esc(err.message)}</div></div>`;
    }
  }

  async function clearSelectedMetadata() {
    const mode = lib().mode || "albums";
    const isTracks = mode === "tracks";
    const ids = isTracks ? Array.from(trackSel()) : Array.from(lib().selection);
    if (!ids.length) return;
    const unit = isTracks ? "首单曲" : "张专辑（含其中全部曲目）";
    const ok = await window.TT.confirm(
      "清空内嵌元数据",
      `将清空所选 ${ids.length} ${unit}的内嵌标签：标题、艺术家、专辑、年份、音轨号、歌词与内嵌封面全部删除，只保留音频本体。\n清空后曲库会显示为「缺失标签」，需要重新刮削才能补回，此操作不可撤销。`,
      "确认清空"
    );
    if (!ok) return;
    try {
      const resp = await api("/api/studio/wash/run", {
        method: "POST",
        body: {
          scope: isTracks ? { mode: "tracks", track_ids: ids } : { mode: "albums", album_ids: ids },
          actions: { strip_tags: true },
        },
      });
      if (resp && resp.job) {
        toast("清空任务已启动，可在任务页查看进度", "ok");
        window.App.watchJob(resp.job.id);
      }
    } catch (err) {
      toast(err.message, "error");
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

  // 封面提示同时看「当前口径」和「聚焦的那一首」：
  // 内嵌口径下专辑里只要有一首缺封面，专辑级就是缺失，但聚焦的这首可能是好的。
  function coverHintHtml(album, focusTrack, coverCount, total) {
    const cover = album.cover || {};
    const isFolder = cover.mode === "folder";
    if (cover.exists && cover.side) {
      const label = isFolder ? "目录专辑封面" : "内嵌封面";
      const from = !isFolder && cover.embedded_track_title
        ? `，取自「${esc(cover.embedded_track_title)}」`
        : "";
      return `<div class="hint-box" style="margin-bottom:12px">${label} ${cover.side}×${cover.side} 像素 · ${cover.kb || 0} KB${from}</div>`;
    }
    if (!isFolder && focusTrack && focusTrack.has_cover) {
      const side = focusTrack.embedded_side || 0;
      const missing = Math.max(0, total - coverCount);
      const size = side ? ` ${side}×${side} 像素` : "";
      const rest = missing > 0 ? `；同专辑还有 ${missing} 首缺内嵌封面，可在「刷洗元数据」中补全。` : "";
      return `<div class="hint-box" style="margin-bottom:12px">本曲内嵌封面${size} · ${focusTrack.embedded_kb || 0} KB${rest}</div>`;
    }
    if (!isFolder && !focusTrack && cover.embedded > 0) {
      const sample = cover.embedded_track_title ? `，样本取自「${esc(cover.embedded_track_title)}」` : "";
      const side = cover.embedded_side ? `（${cover.embedded_side}×${cover.embedded_side} 像素）` : "";
      return `<div class="hint-box warn" style="margin-bottom:12px">内嵌封面不完整：${cover.embedded}/${total} 首有${sample}${side}。整张专辑要全部曲目都有内嵌，才算「有封面」。</div>`;
    }
    const subject = !isFolder && focusTrack ? "本曲" : "该专辑";
    const label = isFolder ? "目录封面" : "内嵌封面";
    return `<div class="hint-box warn" style="margin-bottom:12px">${subject}在「${label}」口径下还没有封面，可在「刷洗元数据」中补全。</div>`;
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
    const tracks = tracksResp.tracks || [];
    // 单曲模式下专辑列表里没有这张专辑，用曲目接口带回的专辑信息兜底，
    // 避免退化成「封面必定缺失」的假数据。
    if (!album) album = tracksResp.album || null;
    if (!album) {
      album = {
        id: albumId,
        title: (tracks[0] || {}).album || "未命名专辑",
        artist: (tracks[0] || {}).artist || "未知艺术家",
        year: (tracks[0] || {}).year || "",
        dir: "",
        cover: { exists: false, mode: "embed", url: "" },
        size: tracks.reduce((sum, t) => sum + t.size, 0),
      };
    }
    if (!album.cover) album.cover = { exists: false, mode: "embed", url: "" };

    const focusTrack = focusTrackId ? tracks.find((t) => t.id === focusTrackId) : null;
    // 专辑封面不全时，单曲模式聚焦的那首如果有内嵌封面就直接展示它，
    // 否则题图会空白，看起来像「这首没封面」。
    const url = album.cover.exists
      ? coverUrl(album)
      : focusTrack && focusTrack.has_cover
        ? coverUrl({ cover: { url: `/api/cover/${focusTrack.id}` } })
        : "";
    const lyricCount = tracks.filter((t) => t.has_lyrics).length;
    const coverCount = tracks.filter((t) => t.has_cover).length;
    const avgBitrate = tracks.length
      ? Math.round(tracks.reduce((sum, t) => sum + (t.bitrate || 0), 0) / tracks.length)
      : 0;

    const rows = tracks
      .map(
        (track) => `
        <tr ${focusTrackId === track.id ? `class="is-focus" id="focus-track"` : ""} data-track-open="${track.id}" style="cursor:pointer">
          <td class="num" style="width:44px">${track.track_num != null ? String(track.track_num).padStart(2, "0") : "—"}</td>
          <td class="strong" style="max-width:260px">
            <div style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(track.title || track.filename)}</div>
            ${track.reasons.length ? `<div style="margin-top:4px">${track.reasons.map((r) => `<span class="tag warn">${esc(r)}</span>`).join(" ")}</div>` : ""}
          </td>
          <td>${esc(track.artist || "—")}</td>
          <td class="num">${fmtFormat(track.ext)} · ${fmtBitrate(track.bitrate)}</td>
          <td style="width:96px" title="内嵌封面">${track.has_cover ? `<span class="tag ok">内嵌${track.embedded_side ? " " + track.embedded_side + "px" : ""}</span>` : `<span class="tag">无内嵌</span>`}</td>
          <td style="width:52px" title="歌词">${track.has_lyrics ? `<span class="tag ok">歌词</span>` : `<span class="tag">无</span>`}</td>
          <td style="width:96px"><button class="btn sm ghost" data-manual-track="${track.id}">手动刮削</button></td>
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
      ${coverHintHtml(album, focusTrack, coverCount, tracks.length)}
      <div class="table-wrap">
        <table class="table">
          <thead><tr><th>#</th><th>标题</th><th>艺术家</th><th>格式</th><th>内嵌封面</th><th>歌词</th><th>操作</th></tr></thead>
          <tbody>${rows || `<tr><td colspan="7"><div class="empty">该专辑暂无曲目</div></td></tr>`}</tbody>
        </table>
      </div>`;

    $("#drawer-foot").innerHTML = `
      <button class="btn ghost" data-act="close">关闭</button>
      <button class="btn" data-act="manual">${icon("scrape")}手动刮削</button>
      <button class="btn" data-act="scrape">${icon("scrape")}刮削此专辑</button>
      <button class="btn primary" data-act="wash">${icon("wash")}刷洗此专辑</button>`;
    $("#drawer-foot [data-act='close']").addEventListener("click", closeDrawer);
    $("#drawer-foot [data-act='scrape']").addEventListener("click", () => startScrapeAlbum(albumId));
    $("#drawer-foot [data-act='manual']").addEventListener("click", () => {
      const first = tracks[0];
      if (!first) return toast("该专辑暂无曲目", "warn");
      window.TT.openManualScrape(first.id);
    });
    $("#drawer-foot [data-act='wash']").addEventListener("click", () => {
      lib().selection = new Set([albumId]);
      lib().queue = [albumId];
      lib().queueMode = "albums";
      closeDrawer();
      window.App.go("wash", { scope: "selection" });
    });
    $$("#drawer-body [data-manual-track]").forEach((btn) => {
      btn.addEventListener("click", (event) => {
        event.stopPropagation();
        window.TT.openManualScrape(Number(btn.dataset.manualTrack));
      });
    });
    $$("#drawer-body [data-track-open]").forEach((row) => {
      row.addEventListener("click", (event) => {
        if (event.target.closest("[data-manual-track]")) return;
        window.TT.openTrackDetail(Number(row.dataset.trackOpen), { sub: true });
      });
    });

    const focusRow = $("#focus-track");
    if (focusRow) {
      focusRow.scrollIntoView({ block: "center" });
      focusRow.classList.add("flash");
    }
  }

  async function render(root, params) {
    const state = lib();
    if (DIR_MODES.indexOf(state.mode) < 0) state.mode = "albums";
    // 从首页覆盖率 / 浮动栏跳进来时可以指定初始视图与筛选
    if (params && params.mode && DIR_MODES.indexOf(params.mode) >= 0) state.mode = params.mode;
    if (params && params.filter) {
      if (state.mode === "tracks") state.trackFilter = params.filter;
      else state.filter = params.filter;
      state.page = 1;
      data = { items: [], total: 0, pages: 1, facets: {} };
    }
    state.filter = state.filter || "all";
    state.trackFilter = state.trackFilter || "all";
    state.selection = state.selection || new Set();
    state.selectionTracks = state.selectionTracks || new Set();

    root.innerHTML = shell();

    $("#lib-mode").addEventListener("click", (event) => {
      const btn = event.target.closest("[data-mode]");
      if (!btn || btn.dataset.mode === state.mode) return;
      state.mode = btn.dataset.mode;
      state.page = 1;
      data = { items: [], total: 0, pages: 1, facets: {} };
      dirData = { items: [], total: 0 };
      render(root);
    });

    // 目录模式的导航控件（这些节点只在 dirs 视图里存在）
    if (state.mode === "dirs") {
      const up = $("#dir-up");
      if (up) {
        up.addEventListener("click", () => {
          const d = dirState();
          const idx = d.path.lastIndexOf("/");
          enterDir(idx < 0 ? "" : d.path.slice(0, idx));
        });
      }
      const qBox = $("#dir-q");
      if (qBox) {
        let dirQTimer = null;
        qBox.addEventListener("input", (event) => {
          clearTimeout(dirQTimer);
          dirQTimer = setTimeout(() => {
            const d = dirState();
            d.search = event.target.value.trim();
            d.offset = 0;
            load();
          }, 260);
        });
      }
      const sortSel = $("#dir-sort");
      if (sortSel) {
        sortSel.addEventListener("change", (event) => {
          dirState().sort = event.target.value;
          dirState().offset = 0;
          load();
        });
      }
      const refresh = $("#dir-refresh");
      if (refresh) refresh.addEventListener("click", () => load());
    }

    // 封面口径切换：内嵌看标签，目录只看专辑目录里的 cover.jpg
    // 只切换本页的展示口径，不写入 settings —— 刷洗/刮削的封面模式由各自页面控制
    const coverSeg = $("#lib-cover-mode");
    if (coverSeg) coverSeg.addEventListener("click", (event) => {
      const btn = event.target.closest("[data-cmode]");
      if (!btn || btn.dataset.cmode === coverMode) return;
      coverMode = btn.dataset.cmode;
      $$("#lib-cover-mode button").forEach((n) => n.classList.toggle("is-active", n === btn));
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
    const libQ = $("#lib-q");
    if (libQ) libQ.addEventListener("input", (event) => {
      clearTimeout(qTimer);
      qTimer = setTimeout(() => {
        state.q = event.target.value.trim();
        state.page = 1;
        load();
      }, 260);
    });
    const libSort = $("#lib-sort");
    if (libSort) libSort.addEventListener("change", (event) => {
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
        trackSel().clear();
        paint();
      });
    }
    if ($("#dock-manual")) {
      $("#dock-manual").addEventListener("click", () => {
        const ids = state.mode === "tracks" ? Array.from(trackSel()) : Array.from(state.selection);
        if (ids.length !== 1) return;
        if (state.mode === "tracks") {
          window.TT.openManualScrape(ids[0]);
        } else {
          openAlbum(ids[0]);
          toast("在专辑内选择单曲后即可手动刮削", "warn");
        }
      });
    }
    if ($("#dock-wash")) {
      // 刷洗队列：把勾选结果存成队列，跳到刷洗页并自动选中「已选队列」
      $("#dock-wash").addEventListener("click", () => {
        const isTracks = state.mode === "tracks";
        const ids = isTracks ? Array.from(trackSel()) : Array.from(state.selection);
        if (!ids.length) return;
        state.queue = ids;
        state.queueMode = isTracks ? "tracks" : "albums";
        window.App.go("wash", { scope: "selection" });
      });
    }
    if ($("#lib-batch-wash")) {
      $("#lib-batch-wash").addEventListener("click", () => {
        window.App.go("wash", { scope: "selection" });
      });
    }
    if ($("#dock-clear")) {
      $("#dock-clear").addEventListener("click", clearSelectedMetadata);
    }

    await load();
  }

  window.Views = window.Views || {};
  window.Views.library = { render, openAlbum, get data() { return data; }, reload: load };
})();