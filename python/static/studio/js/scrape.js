/* 视图：刮削中心（封面规范、歌词标签、音源顺序、自动监视） */
(function () {
  "use strict";
  const { $, $$, esc, icon, api, toast, fmtNum, fmtBytes } = window.TT;

  let draft = null;
  let structure = null;
  let structureChecking = false;
  let dirty = false;

  const SOURCE_LABELS = { apple: "Apple Music", qq: "QQ音乐", cloud: "网易云音乐", kugou: "酷狗音乐" };
  const MIN_SIDE_HINT = (value) => (Number(value) === 0
    ? "音源可拉取的最高分辨率。"
    : "优先按该分辨率取图；音源没有该档位时自动向下顺延，不会因为缺档拿不到封面。常规推荐 1000 像素，收藏级可用 1200 以上。");
  const SCOPE_OPTIONS = [
    { key: "missing_cover", label: "缺失封面的专辑", desc: "只处理当前封面口径下缺封面的专辑" },
    { key: "missing_lyrics", label: "缺失歌词的专辑", desc: "补齐未写入歌词的曲目" },
    { key: "abnormal", label: "异常歌曲", desc: "缺标题 / 艺术家 / 专辑或刮削失败" },
    { key: "all", label: "全部曲库", desc: "按规范逐张检查（耗时较长）" },
  ];

  // 下拉里的封面文字跟着「内嵌 / 目录」口径变化，避免在目录模式下写「内嵌缺失」
  function scopeOptions() {
    const mode = (draft && draft.cover && draft.cover.cover_mode)
      || (window.TT.state.settings && window.TT.state.settings.cover
        && window.TT.state.settings.cover.cover_mode)
      || "embed";
    const side = mode === "folder" ? "目录封面" : "内嵌封面";
    return SCOPE_OPTIONS.map((opt) =>
      opt.key === "missing_cover"
        ? {
            ...opt,
            label: `缺失${side}的专辑`,
            desc: mode === "folder"
              ? "只处理专辑目录里没有 cover.jpg 的专辑（忽略内嵌封面）"
              : "只处理标签中没有内嵌封面的曲目对应的专辑",
          }
        : opt
    );
  }

  function seg(field, value, options, suffix) {
    return `<div class="seg">${options
      .map(
        (opt) => `<button type="button" data-field="${field}" data-value="${opt.value}"
          class="${Number(value) === Number(opt.value) ? "is-active accent" : ""}">${opt.label}${opt.noSuffix ? "" : suffix || ""}</button>`
      )
      .join("")}</div>`;
  }

  function switchHtml(field, checked) {
    return `<label class="switch"><input type="checkbox" data-toggle="${field}" ${checked ? "checked" : ""}><i></i></label>`;
  }

  function row(label, hint, control) {
    return `<div class="form-row">
      <div><div class="label">${label}</div>${hint ? `<div class="hint">${hint}</div>` : ""}</div>
      <div class="control">${control}</div>
    </div>`;
  }

  function watchDirRow(dir, index) {
    return `<div class="watch-dir">
      <label class="switch" style="width:32px;height:19px"><input type="checkbox" data-watch-toggle="${index}" ${dir.enabled ? "checked" : ""}><i></i></label>
      <span class="path" title="${esc(dir.path)}">${esc(dir.path)}</span>
      <button class="icon-btn" data-watch-remove="${index}" title="移除">${icon("trash")}</button>
    </div>`;
  }

  function scrapeSegOn(key) {
    const state = window.TT.state;
    state.scrape = state.scrape || {};
    const segs = state.scrape.segments || (state.scrape.segments = {});
    return segs[key] !== false;
  }

  function rangeBar() {
    const items = [
      { key: "cover", label: "封面" },
      { key: "lyrics", label: "歌词" },
      { key: "tags", label: "其他必要元数据" },
    ];
    return `<section class="panel range-bar">
      <div class="panel-head">
        <div class="panel-title">${icon("check")}刮削范围</div>
        <span class="panel-sub">关掉的类别整块隐藏，本次刮削不处理</span>
      </div>
      <div class="panel-body" style="padding-top:2px">
        <div class="seg cover-action-seg" id="range-seg">
          ${items.map((i) => `<button type="button" data-range="${i.key}" class="${scrapeSegOn(i.key) ? "is-active accent" : ""}">${i.label}</button>`).join("")}
        </div>
      </div>
    </section>`;
  }

  function body() {
    const cover = draft.cover;
    const tags = draft.tags;
    const lyrics = draft.lyrics;
    const auto = draft.auto;

    return `
      <div class="setting-layout">
        <div class="settings-stack">
          ${rangeBar()}
          ${scrapeSegOn("cover") ? `<section class="panel">
            <div class="panel-head">
              <div class="panel-title">${icon("image")}封面规范</div>
              <span class="panel-sub">影响刮削与刷洗时的封面取舍</span>
            </div>
            <div class="panel-body">
              ${window.TT.coverModeSeg(cover.cover_mode || "embed", structure, structureChecking)}
              ${row("封面首选边长", `<span id="min-side-hint">${MIN_SIDE_HINT(cover.min_side)}</span>`,
                seg("cover.min_side", cover.min_side, [
                  { label: "600", value: 600 }, { label: "800", value: 800 },
                  { label: "1000", value: 1000 }, { label: "1200", value: 1200 },
                  { label: "1500", value: 1500 },
                  { label: "最高", value: 0, noSuffix: true },
                ], "px"))}
              <div id="compress-rows">
                ${row("封面体积上限", "压缩后仍超过该体积时继续重编码，选「不限制」则只按分辨率压缩。",
                  seg("cover.max_kb", cover.max_kb, [
                    { label: "512K", value: 512 }, { label: "1M", value: 1024 },
                    { label: "2M", value: 2048 }, { label: "4M", value: 4096 },
                    { label: "不限制", value: 0, noSuffix: true },
                  ]))}
                ${row("JPEG 质量", "92 为视觉无损的常用档位，越低体积越小。",
                  seg("cover.jpeg_quality", cover.jpeg_quality, [
                    { label: "85", value: 85 }, { label: "90", value: 90 },
                    { label: "92", value: 92 }, { label: "95", value: 95 },
                  ]))}
              </div>
              ${row("只接受接近正方形的封面", "宽高比在 0.9～1.1 之间才写入，避免拉伸或留白。",
                switchHtml("cover.require_square", cover.require_square))}
              ${row("覆盖已有更清晰的封面", "开启后，抓到的封面会直接覆盖现有封面，即使现有封面比它更清晰也被替换，画质可能变差；默认关闭，自动监视不会改动已有封面。",
                switchHtml("cover.overwrite_clearer", cover.overwrite_clearer))}
            </div>
          </section>` : `<section class="panel"><div class="panel-head"><div class="panel-title">${icon("image")}封面规范</div></div><div class="panel-body"><div class="hint">本次刮削不处理封面，封面规范已隐藏。</div></div></section>`}

          <section class="panel">
            <div class="panel-head">
              <div class="panel-title">${icon("lyrics")}歌词与标签</div>
              <span class="panel-sub">遵循大陆常用写法</span>
            </div>
            <div class="panel-body">
              ${row("自动补全缺失歌词", "刮削时一并获取歌词（含翻译），写入标签内。",
                switchHtml("lyrics.fill_missing", lyrics.fill_missing))}
              ${row("覆盖已有歌词", "谨慎开启：会用音源歌词替换本地已有内容。",
                switchHtml("lyrics.overwrite", lyrics.overwrite))}
              ${row("只补充缺失字段", "开启后不会覆盖已有标签，只补齐空值。",
                switchHtml("tags.fill_missing", tags.fill_missing))}
              ${row("清理空白与全角字符", "统一全角/半角、去除零宽字符与多余空格。",
                switchHtml("tags.normalize_whitespace", tags.normalize_whitespace))}
              ${row("统一多艺术家分隔符", "把分号分隔的艺术家统一为指定符号，避免同名不同写法。",
                `<div style="display:flex;align-items:center;gap:10px">
                  ${switchHtml("tags.normalize_artist_sep", tags.normalize_artist_sep)}
                  <select class="select" data-select="tags.artist_separator" style="height:32px">
                    ${["、", "/", ",", "&"].map((s) => `<option value="${s}" ${tags.artist_separator === s ? "selected" : ""}>${s === "&" ? "&" : s}</option>`).join("")}
                  </select>
                </div>`)}
              ${row("去除音质广告后缀", "清理「(320K)」「[无损]」「Hi-Res」等与曲名无关的标记。",
                switchHtml("tags.strip_junk_suffix", tags.strip_junk_suffix))}
              ${row("自动补全音轨号", "从文件名开头的序号推断音轨号，便于按顺序整理。",
                switchHtml("tags.auto_track_number", tags.auto_track_number))}
            </div>
          </section>

          <section class="panel">
            <div class="panel-head">
              <div class="panel-title">${icon("link")}音源顺序</div>
              <span class="panel-sub">从上到下依次尝试，命中即停止</span>
            </div>
            <div class="panel-body">
              <div class="source-list">
                ${draft.sources
                  .map(
                    (src, index) => `
                    <div class="source-item">
                      <span class="idx">${index + 1}</span>
                      <span class="name">${esc(SOURCE_LABELS[src] || src)}</span>
                      <button class="icon-btn" data-src-up="${index}" ${index === 0 ? "disabled" : ""} title="上移">${icon("up")}</button>
                      <button class="icon-btn" data-src-down="${index}" ${index === draft.sources.length - 1 ? "disabled" : ""} title="下移">${icon("down")}</button>
                    </div>`
                  )
                  .join("")}
              </div>
              <div class="hint" style="margin-top:10px">Apple Music 为首选匹配源（元数据与封面更规范）；未匹配到高置信度结果时，依次顺延 QQ音乐、网易云音乐，酷狗作为补充音源。Apple Music 不提供歌词，缺歌词时会自动从后续音源补齐。</div>
            </div>
          </section>

          <section class="panel">
            <div class="panel-head">
              <div class="panel-title">${icon("folder")}自动监视</div>
              <span class="panel-sub">新文件入库后可自动刮削</span>
            </div>
            <div class="panel-body">
              ${row("开启自动监视", "按设定间隔检查监视目录，发现新增或修改的音频文件时自动增量入库。",
                switchHtml("auto.enabled", auto.enabled))}
              ${row("检查间隔", "间隔越短越及时，但会占用少量磁盘扫描开销。",
                `<select class="select" data-select="auto.interval_minutes" style="height:32px">
                  ${[1, 5, 10, 15, 30, 60].map((m) => `<option value="${m}" ${Number(auto.interval_minutes) === m ? "selected" : ""}>${m} 分钟</option>`).join("")}
                </select>`)}
              <div class="form-row">
                <div>
                  <div class="label">监视目录</div>
                  <div class="hint">可分别开关；建议指向下载器完成目录，避免监视整个曲库造成重复扫描。</div>
                </div>
              </div>
              <div id="watch-dirs">
                ${auto.watch_dirs.length
                  ? auto.watch_dirs.map(watchDirRow).join("")
                  : `<div class="muted" style="font-size:12px;padding:6px 0 10px">还没有监视目录，添加后才会生效。</div>`}
              </div>
              <div class="watch-add">
                <input class="input wide" id="watch-input" placeholder="例如 D:\\Music\\下载 或 /music/incoming">
                <button class="btn sm" id="watch-add-btn">${icon("plus")}添加</button>
                <button class="btn sm ghost" id="watch-check-btn" title="立即按当前设置检查一次">${icon("refresh")}立即检查</button>
              </div>
              <div style="margin-top:14px;border-top:1px dashed var(--border-soft);padding-top:6px">
                <label class="checkline">
                  <input type="checkbox" data-toggle="auto.on_new_file.scrape" ${auto.on_new_file.scrape ? "checked" : ""}>
                  <div><div class="label">新文件自动刮削</div><div class="hint">补全缺失的封面与歌词（仅新增曲目）。</div></div>
                </label>
              </div>
            </div>
          </section>

          <div class="save-bar">
            <span class="hint" id="save-hint">${dirty ? "有未保存的修改" : "设置已保存"}</span>
            <div style="display:flex;gap:8px">
              <button class="btn ghost" id="settings-reset">恢复默认</button>
              <button class="btn primary" id="settings-save">${icon("check")}保存设置</button>
            </div>
          </div>
        </div>

        <aside class="side-card">
          <section class="panel">
            <div class="panel-head"><div class="panel-title">${icon("play")}开始刮削</div></div>
            <div class="panel-body">
              <label class="field" style="margin-bottom:12px">
                <span style="font-size:11.5px;color:var(--text-3)">处理范围</span>
                <select class="select" id="scrape-scope" style="width:100%;height:36px">
                  ${scopeOptions().map((o) => `<option value="${o.key}">${o.label}</option>`).join("")}
                </select>
              </label>
              <div class="hint" id="scope-hint" style="margin-bottom:14px">${scopeOptions()[0].desc}</div>
              <button class="btn primary block" id="scrape-start">${icon("scrape")}按当前规范刮削</button>
              <div class="summary-item" style="margin-top:16px"><span class="muted">封面标准</span><b style="font-size:13px" id="sum-min-side">${Number(draft.cover.min_side) === 0 ? "首选 最高" : `首选 ${draft.cover.min_side}px`}</b></div>
              <div class="summary-item"><span class="muted">体积上限</span><b style="font-size:13px" id="sum-max-kb">${Number(draft.cover.max_kb) === 0 ? "不限制" : fmtBytes(draft.cover.max_kb * 1024)}</b></div>
              <div class="summary-item"><span class="muted">封面压缩</span><b style="font-size:13px" id="sum-compress">${Number(draft.cover.min_side) === 0 ? "不压缩（音源原图）" : `≤ ${draft.cover.min_side}px`}</b></div>
        <div class="summary-item"><span class="muted">封面模式</span><b style="font-size:13px" id="sum-cover-mode">${(() => { const m = (window.TT.COVER_MODES.find((x) => x.value === (draft.cover.cover_mode || "embed")) || {}).label || "内嵌"; return coverBlockedNow() ? `${m}（本次跳过）` : m; })()}</b></div>
              <div class="summary-item"><span class="muted">音源顺序</span><b style="font-size:13px" id="sum-sources">${draft.sources.map((s) => (SOURCE_LABELS[s] || s).replace("音乐", "")).join(" › ")}</b></div>
              <div class="hint-box" style="margin-top:12px">刮削会按专辑逐张匹配，网络请求较多；建议先处理「缺失封面」范围，再逐步扩大。</div>
            </div>
          </section>

          <section class="panel" id="scrape-progress-panel" hidden>
            <div class="panel-head"><div class="panel-title">${icon("tasks")}刮削进度</div></div>
            <div class="panel-body"><div id="scrape-progress-body"></div></div>
          </section>

          <section class="panel">
            <div class="panel-head"><div class="panel-title">${icon("folder")}监视状态</div></div>
            <div class="panel-body">
              <div class="summary-item"><span class="muted">自动监视</span><b style="font-size:13px" id="sum-auto">${draft.auto.enabled ? "已开启" : "未开启"}</b></div>
              <div class="summary-item"><span class="muted">监视目录</span><b style="font-size:13px" id="sum-dirs">${draft.auto.watch_dirs.length} 个</b></div>
              <div class="summary-item"><span class="muted">检查间隔</span><b style="font-size:13px" id="sum-interval">${draft.auto.interval_minutes} 分钟</b></div>
              <div class="hint" style="margin-top:10px">保存后立即生效，无需重启服务。</div>
            </div>
          </section>
        </aside>
      </div>`;
  }

  function setPath(obj, path, value) {
    const parts = path.split(".");
    let node = obj;
    for (let i = 0; i < parts.length - 1; i += 1) node = node[parts[i]];
    node[parts[parts.length - 1]] = value;
  }
  function getPath(obj, path) {
    return path.split(".").reduce((acc, key) => (acc == null ? acc : acc[key]), obj);
  }

  function syncSeg(field, value) {
    document.querySelectorAll(`[data-field="${field}"]`).forEach((btn) => {
      const active = Number(btn.dataset.value) === Number(value);
      btn.classList.toggle("is-active", active);
      btn.classList.toggle("accent", active);
    });
  }

  function setSegDisabled(field, disabled) {
    document.querySelectorAll(`[data-field="${field}"]`).forEach((btn) => {
      btn.disabled = disabled;
      btn.style.opacity = disabled ? "0.5" : "";
    });
  }

  function syncCoverInterlock() {
    // 「最高」= 不压缩：体积上限锁定为「不限制」，JPEG 质量一并不生效。
    // 两者都保持可见，只是置灰，避免选项突然消失。
    const noCompress = Number(draft.cover.min_side) === 0;
    if (noCompress && Number(draft.cover.max_kb) !== 0) {
      draft.cover.max_kb = 0;
      syncSeg("cover.max_kb", 0);
    }
    setSegDisabled("cover.max_kb", noCompress);
    setSegDisabled("cover.jpeg_quality", noCompress);
  }

  function syncSummary() {
    const set = (id, text) => {
      const node = $("#" + id);
      if (node) node.textContent = text;
    };
    set("sum-min-side", Number(draft.cover.min_side) === 0 ? "首选 最高" : `首选 ${draft.cover.min_side}px`);
    set("sum-max-kb", Number(draft.cover.max_kb) === 0 ? "不限制" : fmtBytes(draft.cover.max_kb * 1024));
    set("sum-compress", Number(draft.cover.min_side) === 0
      ? "不压缩（音源原图）"
      : `≤ ${draft.cover.min_side}px`);
    set("sum-sources", draft.sources.map((s) => (SOURCE_LABELS[s] || s).replace("音乐", "")).join(" › "));
    set("sum-auto", draft.auto.enabled ? "已开启" : "未开启");
    set("sum-dirs", `${draft.auto.watch_dirs.length} 个`);
    set("sum-interval", `${draft.auto.interval_minutes} 分钟`);
    syncCoverInterlock();
    set("sum-max-kb", Number(draft.cover.max_kb) === 0 ? "不限制" : fmtBytes(draft.cover.max_kb * 1024));
  }

  function renderWatchDirs() {
    const box = $("#watch-dirs");
    if (!box) return;
    box.innerHTML = draft.auto.watch_dirs.length
      ? draft.auto.watch_dirs.map(watchDirRow).join("")
      : `<div class="muted" style="font-size:12px;padding:6px 0 10px">还没有监视目录，添加后才会生效。</div>`;
    syncSummary();
  }

  function markDirty() {
    dirty = true;
    const hint = $("#save-hint");
    if (hint) {
      hint.textContent = "有未保存的修改";
      hint.style.color = "var(--warn)";
    }
  }

  async function save() {
    try {
      const resp = await api("/api/studio/settings", {
        method: "POST",
        body: { settings: draft },
      });
      draft = resp.settings;
      dirty = false;
      toast("设置已保存", "ok");
      paint();
    } catch (err) {
      toast(err.message, "error");
    }
  }

  function paint(skipStructureCheck) {
    const root = $("#view");
    root.innerHTML = body();
    bind(root);
    syncCoverInterlock();
    // 目录模式才检测目录结构；检测结束后的重绘必须跳过这一步，
    // 否则 paint → refreshStructure → paint 会无限循环，把页面拖死。
    if (!skipStructureCheck && !structureChecking && structure === null
        && (draft.cover.cover_mode || "embed") === "folder") {
      refreshStructure(true);
    }
  }

  async function refreshStructure(force) {
    if (structureChecking) return;
    structureChecking = true;
    try {
      structure = await window.TT.coverStructure(force);
    } catch (err) {
      structure = null;
    }
    structureChecking = false;
    paint(true);
  }

  function coverBlockedNow() {
    return (draft.cover.cover_mode || "embed") === "folder" && structure && structure.ok === false;
  }

  function bind(root) {
    root.addEventListener("click", async (event) => {
      const segBtn = event.target.closest("[data-field]");
      if (segBtn) {
        const field = segBtn.dataset.field;
        const value = Number(segBtn.dataset.value);
        setPath(draft, field, value);
        // 压缩档跟随首选边长：选「最高」即不压缩
        if (field === "cover.min_side") {
          draft.cover.compress_max_side = value;
          draft.cover.compress_oversize = value > 0;
          const hint = $("#min-side-hint");
          if (hint) hint.textContent = MIN_SIDE_HINT(value);
        }
        markDirty();
        const group = segBtn.parentElement;
        Array.from(group.querySelectorAll("button")).forEach((btn) => {
          btn.classList.toggle("is-active", btn === segBtn);
          btn.classList.toggle("accent", btn === segBtn);
        });
        syncSummary();
        return;
      }

      const modeBtn = event.target.closest("[data-cover-mode]");
      if (modeBtn) {
        const mode = modeBtn.dataset.coverMode;
        if ((draft.cover.cover_mode || "embed") === mode) return;
        draft.cover.cover_mode = mode;
        markDirty();
        if (mode === "folder") {
          structure = null;
          paint();
          return refreshStructure(true);
        }
        paint();
        return;
      }

      const up = event.target.closest("[data-src-up]");
      const down = event.target.closest("[data-src-down]");
      if (up || down) {
        const index = Number((up || down).dataset.srcUp || (up || down).dataset.srcDown);
        const next = up ? index - 1 : index + 1;
        if (next < 0 || next >= draft.sources.length) return;
        [draft.sources[index], draft.sources[next]] = [draft.sources[next], draft.sources[index]];
        markDirty();
        paint();
        return;
      }

      const removeDir = event.target.closest("[data-watch-remove]");
      if (removeDir) {
        const index = Number(removeDir.dataset.watchRemove);
        draft.auto.watch_dirs.splice(index, 1);
        markDirty();
        renderWatchDirs();
        return;
      }

      if (event.target.closest("#watch-add-btn")) {
        const input = $("#watch-input");
        const value = (input.value || "").trim();
        if (!value) return toast("请先填写目录路径", "warn");
        draft.auto.watch_dirs.push({ path: value, enabled: true });
        markDirty();
        renderWatchDirs();
        return;
      }

      if (event.target.closest("#watch-check-btn")) {
        try {
          await api("/api/studio/watch/check", { method: "POST" });
          toast("已触发一次监视检查，结果可在任务页查看", "ok");
        } catch (err) {
          toast(err.message, "error");
        }
        return;
      }

      if (event.target.closest("#settings-save")) return save();

      const rangeBtn = event.target.closest("[data-range]");
      if (rangeBtn) {
        const key = rangeBtn.dataset.range;
        const segs = window.TT.state.scrape.segments || (window.TT.state.scrape.segments = {});
        segs[key] = segs[key] === false;
        paint();
        return;
      }

      if (event.target.closest("#settings-reset")) {
        const ok = await window.TT.confirm("恢复默认设置", "将把封面规范、歌词标签、音源顺序与自动监视全部恢复为默认值。", "恢复默认");
        if (!ok) return;
        try {
          const resp = await api("/api/studio/settings/reset", { method: "POST" });
          draft = resp.settings;
          dirty = false;
          toast("已恢复默认设置", "ok");
          paint();
        } catch (err) {
          toast(err.message, "error");
        }
        return;
      }

      if (event.target.closest("#scrape-start")) {
        await startScrape();
      }
    });

    root.addEventListener("change", (event) => {
      const target = event.target;
      if (target.dataset.toggle) {
        const field = target.dataset.toggle;
        setPath(draft, field, target.checked);
        markDirty();
        syncSummary();
        return;
      }
      if (target.dataset.select) {
        const value = Number(target.value);
        setPath(draft, target.dataset.select, Number.isNaN(value) ? target.value : value);
        markDirty();
        syncSummary();
        return;
      }
      if (target.dataset.watchToggle != null) {
        const index = Number(target.dataset.watchToggle);
        draft.auto.watch_dirs[index].enabled = target.checked;
        markDirty();
        return;
      }
      if (target.id === "scrape-scope") {
        const opt = scopeOptions().find((o) => o.key === target.value);
        $("#scope-hint").textContent = opt ? opt.desc : "";
      }
    });
  }

  async function startScrape() {
    const scopeKey = $("#scrape-scope").value;
    const lib = window.TT.state.library || {};
    // 缺失封面的判据跟着封面模式走：目录模式只认 cover.jpg，内嵌模式只认标签内的图
    const scope = scopeKey === "all"
      ? { mode: "all" }
      : scopeKey === "abnormal"
        ? { mode: "abnormal" }
        : {
            mode: "filter",
            filter: scopeKey,
            track_mode: lib.mode === "tracks",
          };
    const label = (scopeOptions().find((o) => o.key === scopeKey) || {}).label || scopeKey;
    const ok = await window.TT.confirm(
      "开始刮削",
      `范围：${label}\n将按当前音源顺序与封面规范执行，任务在后台运行，可在「任务与日志」查看进度。${
        coverBlockedNow()
          ? `\n\n注意：封面模式为「目录封面」，但${structure.reason}，本次只拉取封面以外的元数据。`
          : ""
      }`,
      "开始刮削"
    );
    if (!ok) return;
    try {
      const resp = await api("/api/studio/scrape/run", {
        method: "POST",
        body: {
          scope,
          segments: {
            cover: scrapeSegOn("cover"),
            lyrics: scrapeSegOn("lyrics"),
            tags: scrapeSegOn("tags"),
          },
        },
      });
      toast("刮削任务已启动", "ok");
      if (resp.job) {
        paintJob(resp.job);
        watchScrapeJob(resp.job.id);
      }
    } catch (err) {
      toast(err.message, "error");
    }
  }

  let jobTimer = null;

  function paintJob(job) {
    const panel = $("#scrape-progress-panel");
    const box = $("#scrape-progress-body");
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

  async function maybeOfferOrganize(job) {
    const detail = job.detail || {};
    if (!detail.suggest_organize) return;
    const blocked = detail.cover_skipped || {};
    const ok = await window.TT.confirm(
      "是否进行曲库目录结构整理？",
      `本次因目录结构不规范跳过了封面写入${blocked.reason ? `（${blocked.reason}）` : ""}。\n整理会把散落单曲按标签移动到「歌手 / 专辑」目录，之后可按「目录封面」模式重新拉取封面。\n整理会真实移动音频文件，请确认。`,
      "去整理"
    );
    if (ok) window.App.go("organize");
  }

  function watchScrapeJob(jobId) {
    if (jobTimer) clearInterval(jobTimer);
    const tick = async () => {
      if (!$("#scrape-progress-body")) {
        clearInterval(jobTimer);
        jobTimer = null;
        return;
      }
      try {
        const job = await api(`/api/studio/jobs/${jobId}`);
        paintJob(job);
        if (job.status !== "running") {
          clearInterval(jobTimer);
          jobTimer = null;
          toast(job.message || "刮削任务结束", job.status === "success" ? "ok" : "warn");
          window.App.refreshStatus();
          maybeOfferOrganize(job);
        }
      } catch (err) {
        clearInterval(jobTimer);
        jobTimer = null;
      }
    };
    tick();
    jobTimer = setInterval(tick, 1200);
  }

  async function render(root) {
    root.innerHTML = `<div class="loading"><span class="spinner"></span>正在读取刮削设置…</div>`;
    // 处理范围开关放在 TT.state.scrape.segments 里，首次进入要初始化
    window.TT.state.scrape = window.TT.state.scrape || {};
    window.TT.state.scrape.segments = window.TT.state.scrape.segments || {};
    try {
      const resp = await api("/api/studio/settings");
      draft = JSON.parse(JSON.stringify(resp.settings));
      dirty = false;
      paint();
      // 回到页面时接上正在运行（或刚结束）的刮削任务，状态与刷洗页一致
      try {
        const jobs = await api("/api/studio/jobs?limit=5");
        const job = (jobs.running || []).find((j) => j.type === "wash")
          || (jobs.history || []).find((j) => j.type === "wash");
        if (job) {
          paintJob(job);
          if (job.status === "running") watchScrapeJob(job.id);
        }
      } catch (err) {
        /* 忽略 */
      }
    } catch (err) {
      root.innerHTML = `<div class="empty">${icon("alert")}<div>${esc(err.message)}</div></div>`;
    }
  }

  window.Views = window.Views || {};
  window.Views.scrape = { render, get draft() { return draft; } };
})();
