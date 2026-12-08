/* 视图：刷洗元数据（范围 + 动作 + 预览 + 实时进度） */
(function () {
  "use strict";
  const { $, $$, esc, icon, api, toast, fmtNum, fmtBytes, fmtDuration } = window.TT;

  const FILTER_LABELS = {
    all: "全部专辑",
    missing_cover: "缺失封面",
    has_cover: "已有封面",
    low_res: "低清封面",
    oversize: "超大封面",
    missing_lyrics: "缺失歌词",
    abnormal: "异常歌曲",
  };

  // 封面动作是单选：补全缺失 / 升级低清 / 强制替换，三者互斥，不再单独暴露「覆盖已有内嵌」。
  const COVER_ACTIONS = [
    { key: "none", label: "不处理封面", hint: "只改标签与歌词，不改动任何封面。" },
    { key: "cover_missing", label: "补全缺失封面", hint: "只为没有封面的专辑抓取；已有封面不动，已有内嵌封面也保留。" },
    { key: "cover_upgrade", label: "升级低清封面", hint: "低于目标分辨率才换，并且只有比现有封面更清晰时才写入；已有内嵌封面一并更新。" },
    { key: "cover_force", label: "强制替换全部封面", hint: "不比较画质，按音源结果重新写入，已有内嵌封面也被覆盖。谨慎使用，可能降级。" },
  ];

  const OTHER_ACTIONS = [
    { key: "cover_compress", label: "压缩超大封面", hint: "把现有封面压到目标分辨率与体积上限以内，不重新抓图，可与上面的封面动作同时使用。" },
    { key: "tags", label: "规范标签写法", hint: "按下方「刷洗参数」清理空白与全角字符、去除音质广告后缀、补齐缺失字段与音轨号。" },
    { key: "lyrics", label: "补全缺失歌词", hint: "按下方音源顺序获取歌词并写入标签；是否覆盖已有歌词由「刷洗参数」控制。" },
  ];

  // 破坏性操作：与同类补全互斥，勾选后对应补全自动失效；执行前需二次确认
  const DANGER_ACTIONS = [
    {
      key: "cover_remove",
      seg: "cover",
      label: "删除封面",
      hint: "按当前封面模式删除：内嵌模式删标签内的封面，目录模式删专辑目录里的 cover.jpg，两者都选则一起删。删除后封面统计会立刻归零。",
    },
    {
      key: "lyrics_remove",
      seg: "lyrics",
      label: "删除歌词",
      hint: "清空音频标签里已有的歌词（USLT / lyrics / ©lyr），只删内嵌歌词，不动文件本身。",
    },
    {
      key: "strip_tags",
      seg: "tags",
      label: "清除全部内嵌元数据",
      hint: "清空文件内所有内嵌标签：标题、艺术家、专辑、年份、音轨号、歌词与内嵌封面全部删除，音频本体保留。清空后需重新刮削才能补回，曲库会先显示为「缺失标签」。",
    },
  ];

  const SCOPES = [
    { key: "all", label: "全部曲库", desc: "对整库执行所选动作" },
    { key: "filter", label: "当前筛选结果", desc: "沿用曲库预览中的筛选条件" },
    { key: "selection", label: "已选队列", desc: "曲库预览中勾选的专辑或单曲" },
    { key: "abnormal", label: "异常歌曲", desc: "标签缺失或刮削失败的曲目" },
    { key: "external", label: "库外单文件", desc: "不入库，直接处理单个音频文件" },
  ];

  // 顶部「处理范围」开关：默认三项全开；点灭封面后，封面相关动作与参数整块隐藏
  const SEGMENTS = [
    { key: "cover", label: "封面" },
    { key: "lyrics", label: "歌词" },
    { key: "tags", label: "其他必要元数据" },
  ];

  const EXT_ACTIONS = [
    { key: "cover", label: "封面", hint: "按刷洗音源顺序抓取封面，写入内嵌标签。" },
    { key: "tags", label: "标签", hint: "按下方「刷洗参数」补齐与规范化标签。" },
    { key: "lyrics", label: "歌词", hint: "缺歌词时补全；已有歌词需开启「覆盖已有歌词」才会替换。" },
    { key: "save_cover_file", label: "同时保存同目录 cover.jpg", hint: "在文件所在目录写入或覆盖 cover.jpg，谨慎用于下载目录。" },
  ];

  let externalPath = "";
  let externalInfo = null;
  let externalBusy = false;
  const extActions = { tags: true, cover: true, lyrics: true, save_cover_file: false };

  let preview = null;
  let runningJob = null;
  let pollTimer = null;
  let previewBusy = false;
  let previewStartedAt = 0;
  let previewTick = null;
  let previewSeq = 0;
  let previewElapsed = 0;
  let previewToken = "";
  let previewProgress = null;
  let draft = null;
  // 上一次任务的「跳过 / 异常」两组曲目，供队列抽屉使用
  let lastQueues = { skipped: [], failed: [] };
  let paramsDirty = false;
  let structure = null;
  let structureChecking = false;

  const SOURCE_LABELS = { apple: "Apple Music", qq: "QQ音乐", cloud: "网易云音乐", kugou: "酷狗音乐" };

  const wash = () => window.TT.state.wash;

  // 处理范围开关（封面 / 歌词 / 其他元数据），存在 TT.state.wash.segments 里
  function segOn(key) {
    const segs = wash().segments || (wash().segments = {});
    return segs[key] !== false;
  }

  function dangerOn(key) {
    return !!wash().actions[key];
  }

  // 勾了「清除全部内嵌元数据」之后，其他动作都不会再有意义
  function stripOn() {
    return dangerOn("strip_tags");
  }

  function rangeBarHtml(scopeWord) {
    return `<section class="panel range-bar">
      <div class="panel-head">
        <div class="panel-title">${icon("check")}${scopeWord}范围</div>
        <span class="panel-sub">关掉的类别整块隐藏，不参与本次${scopeWord}</span>
      </div>
      <div class="panel-body" style="padding-top:2px">
        <div class="seg cover-action-seg" id="range-seg">
          ${SEGMENTS.map(
            (s) => `<button type="button" data-range="${s.key}" class="${segOn(s.key) ? "is-active accent" : ""}">${s.label}</button>`
          ).join("")}
        </div>
      </div>
    </section>`;
  }

  function wseg(field, value, options, suffix) {
    return `<div class="seg">${options
      .map((opt) => `<button type="button" data-wfield="${field}" data-value="${opt.value}"
        class="${Number(value) === Number(opt.value) ? "is-active accent" : ""}">${opt.label}${opt.noSuffix ? "" : suffix || ""}</button>`)
      .join("")}</div>`;
  }

  function wswitch(field, checked) {
    return `<label class="switch"><input type="checkbox" data-wtoggle="${field}" ${checked ? "checked" : ""}><i></i></label>`;
  }

  function wrow(label, hint, control) {
    return `<div class="form-row">
      <div><div class="label">${label}</div>${hint ? `<div class="hint">${hint}</div>` : ""}</div>
      <div class="control">${control}</div>
    </div>`;
  }

  function getPath(obj, path) {
    return path.split(".").reduce((acc, key) => (acc == null ? undefined : acc[key]), obj);
  }

  function setPath(obj, path, value) {
    const keys = path.split(".");
    let node = obj;
    keys.slice(0, -1).forEach((key) => {
      if (!node[key] || typeof node[key] !== "object") node[key] = {};
      node = node[key];
    });
    node[keys[keys.length - 1]] = value;
  }

  function coverModeBlock() {
    if (!draft) return "";
    return window.TT.coverModeSeg(draft.cover.cover_mode || "embed", structure, structureChecking, {label: false});
  }

  function coverBlockedNow() {
    return (draft.cover.cover_mode || "embed") === "folder" && structure && structure.ok === false;
  }

  async function refreshStructure(force) {
    structureChecking = true;
    try {
      structure = await window.TT.coverStructure(force);
    } catch (err) {
      structure = null;
    }
    structureChecking = false;
    repaint();
  }

  function coverModePanel() {
    return `<section class="panel">
      <div class="panel-head">
        <div class="panel-title">${icon("image")}封面模式</div>
        <span class="panel-sub">新封面写到哪里，刷洗全流程生效</span>
      </div>
      <div class="panel-body" style="padding-top:2px">
        ${coverModeBlock()}
        ${coverBlockedNow()
          ? `<div class="cover-mode-alert">目录结构不规范，本次刷洗不拉取、也不写入封面，只处理封面以外的元数据。完成后可执行「曲库目录结构整理」，再按目录封面模式补封面。</div>`
          : ""}
      </div>
    </section>`;
  }

  function currentCoverAction() {
    const actions = wash().actions;
    if (actions.cover_force) return "cover_force";
    if (actions.cover_upgrade) return "cover_upgrade";
    if (actions.cover_missing) return "cover_missing";
    return "none";
  }

  function setCoverAction(key) {
    const actions = wash().actions;
    actions.cover_missing = key === "cover_missing";
    actions.cover_upgrade = key === "cover_upgrade";
    actions.cover_force = key === "cover_force";
    delete actions.cover_embed_all;
  }

  function coverActionsPanel() {
    const active = currentCoverAction();
    const blocked = coverBlockedNow();
    const withCover = segOn("cover");
    const strip = stripOn();
    const coverRemove = dangerOn("cover_remove");
    const lyricsRemove = dangerOn("lyrics_remove");
    const coverFillOff = strip || coverRemove;
    return `<section class="panel">
      <div class="panel-head">
        <div class="panel-title">${icon("wash")}刷洗规则</div>
        <span class="panel-sub">${withCover ? "封面动作为单选，其余可多选" : "本次不处理封面"}</span>
      </div>
      <div class="panel-body" style="padding-top:4px">
        ${blocked
          ? `<div class="cover-mode-alert" style="margin-bottom:10px">目录结构不规范：本次刷洗不拉取、也不写入封面，只处理封面以外的元数据。完成后可执行「曲库目录结构整理」，再按目录封面模式补封面。</div>`
          : ""}
        <div ${strip ? 'style="opacity:.45;pointer-events:none"' : ""}>
        ${withCover ? `<div class="label" style="margin-bottom:8px">封面动作</div>
        <div class="seg cover-action-seg">
          ${COVER_ACTIONS.map(
            (a) => `<button type="button" data-cover-action="${a.key}"
              class="${!blocked && active === a.key ? "is-active accent" : ""} ${(blocked || coverRemove) && a.key !== "none" ? "is-disabled" : ""}">${a.label}</button>`
          ).join("")}
        </div>
        <div class="hint" style="margin:8px 0 14px">
          ${esc(coverRemove ? "已勾选「删除封面」，本次不再补全或升级封面。" : (COVER_ACTIONS.find((a) => a.key === (blocked ? "none" : active)) || {}).hint || "")}
        </div>` : ""}
        ${OTHER_ACTIONS.filter((action) => withCover || action.key !== "cover_compress").map((action) => {
          const disabled = (blocked && action.key === "cover_compress")
            || (coverRemove && action.key === "cover_compress")
            || (lyricsRemove && action.key === "lyrics");
          return `<label class="checkline" ${disabled ? 'style="opacity:.45"' : ""}>
            <input type="checkbox" data-action="${action.key}" ${wash().actions[action.key] && !disabled ? "checked" : ""} ${disabled ? "disabled" : ""}>
            <div><div class="label">${action.label}</div><div class="hint">${action.hint}</div></div>
          </label>`;
        }).join("")}
        </div>

        <div class="danger-zone">
          <div class="danger-head">
            ${icon("alert")}破坏性操作
            <span>删除后无法通过刷洗自动恢复，需重新刮削或从备份还原</span>
          </div>
          ${DANGER_ACTIONS.map((action) => {
            const segOff = !segOn(action.seg);
            // 「清空内嵌」之外的选项在它开启后全部失效；同类补全已勾选时也提示互斥
            const disabled = segOff || (strip && action.key !== "strip_tags");
            return `<label class="checkline danger ${disabled ? "is-disabled" : ""}">
              <input type="checkbox" data-action="${action.key}" ${wash().actions[action.key] ? "checked" : ""} ${disabled ? "disabled" : ""}>
              <div><div class="label">${action.label}</div><div class="hint">${esc(action.hint)}</div></div>
            </label>`;
          }).join("")}
        </div>
      </div>
    </section>`;
  }

  function paramsPanel() {
    if (!draft) return "";
    const wc = draft.cover;
    const wt = draft.tags;
    const withCover = segOn("cover");
    return `
      <section class="panel">
        <div class="panel-head">
          <div class="panel-title">${icon("image")}刷洗参数</div>
          <span class="panel-sub">仅作用于手动刷洗与库外单文件，不联动刮削中心</span>
        </div>
        <div class="panel-body">
          ${withCover ? `
          ${wrow("封面目标分辨率", "低于该分辨率的封面才会升级；选「最高」则按音源可拉取的最高画质重取，只在比现有封面更清晰时写入。写库前统一压缩到该分辨率。",
            wseg("cover.min_side", wc.min_side, [
              { label: "600", value: 600 }, { label: "800", value: 800 },
              { label: "1000", value: 1000 }, { label: "1200", value: 1200 },
              { label: "1500", value: 1500 }, { label: "最高", value: 0, noSuffix: true },
            ], "px"))}
          <div id="wash-compress-rows">
            ${wrow("封面体积上限", "超过上限的封面会被判定为「超大」并重编码；选「不限制」则只按目标分辨率压缩。",
              wseg("cover.max_kb", wc.max_kb, [
                { label: "512K", value: 512 }, { label: "1M", value: 1024 },
                { label: "2M", value: 2048 }, { label: "4M", value: 4096 },
                { label: "不限制", value: 0, noSuffix: true },
              ]))}
            ${wrow("JPEG 质量", "92 为视觉无损的常用档位，越低体积越小。",
              wseg("cover.jpeg_quality", wc.jpeg_quality, [
                { label: "85", value: 85 }, { label: "90", value: 90 },
                { label: "92", value: 92 }, { label: "95", value: 95 },
              ]))}
          </div>
          ${wrow("只接受接近正方形的封面", "宽高比在 0.9～1.1 之间才写入，避免拉伸或留白。",
            wswitch("cover.require_square", wc.require_square))}
          ` : `<div class="hint">本次不处理封面，封面相关参数已隐藏。</div>`}
        </div>
      </section>

      <section class="panel">
        <div class="panel-head">
          <div class="panel-title">${icon("lyrics")}标签与歌词</div>
          <span class="panel-sub">刷洗时对标签的规范化动作</span>
        </div>
        <div class="panel-body">
          ${segOn("tags") ? `
          ${wrow("补齐缺失字段", "只填写为空的标题、艺术家、专辑等字段，不覆盖已有内容。",
            wswitch("tags.fill_missing", wt.fill_missing))}
          ${wrow("清理空白与全角字符", "统一全角/半角、去除零宽字符与多余空格。",
            wswitch("tags.normalize_whitespace", wt.normalize_whitespace))}
          ${wrow("统一多艺术家分隔符", "把分号分隔的艺术家统一为指定符号，避免同名不同写法。",
            `<div style="display:flex;align-items:center;gap:8px">
              ${wswitch("tags.normalize_artist_sep", wt.normalize_artist_sep)}
              <select class="select" data-wselect="tags.artist_separator" style="height:32px">
                ${["、", "/", ",", "&"].map((s) => `<option value="${s}" ${wt.artist_separator === s ? "selected" : ""}>${s}</option>`).join("")}
              </select>
            </div>`)}
          ${wrow("去除音质广告后缀", "清理「(320K)」「[无损]」「Hi-Res」等与曲名无关的标记。",
            wswitch("tags.strip_junk_suffix", wt.strip_junk_suffix))}
          ${wrow("自动补全音轨号", "从文件名开头的序号推断音轨号，便于按顺序整理。",
            wswitch("tags.auto_track_number", wt.auto_track_number))}
          ` : `<div class="hint">本次不处理其他元数据，标签规则已隐藏。</div>`}
          ${segOn("lyrics") ? wrow("覆盖已有歌词", "关闭时只补缺失歌词；开启会用音源歌词替换本地已有内容，谨慎使用。",
            wswitch("lyrics.overwrite", draft.lyrics.overwrite)) : `<div class="hint">本次不处理歌词。</div>`}
        </div>
      </section>

      <section class="panel">
        <div class="panel-head">
          <div class="panel-title">${icon("link")}音源顺序</div>
          <span class="panel-sub">仅刷洗使用，从上到下依次尝试</span>
        </div>
        <div class="panel-body">
          <div class="source-list">
            ${draft.sources.map((src, index) => `
              <div class="source-item">
                <span class="idx">${index + 1}</span>
                <span class="name">${esc(SOURCE_LABELS[src] || src)}</span>
                <button class="icon-btn" data-wsrc-up="${index}" ${index === 0 ? "disabled" : ""} title="上移">${icon("up")}</button>
                <button class="icon-btn" data-wsrc-down="${index}" ${index === draft.sources.length - 1 ? "disabled" : ""} title="下移">${icon("down")}</button>
              </div>`).join("")}
          </div>
          <div class="hint" style="margin-top:10px">与刮削中心的音源顺序互不影响；自动监视沿用刮削中心的设置。</div>
          <div style="display:flex;align-items:center;gap:10px;margin-top:14px">
            <button class="btn primary sm" id="wash-params-save">${icon("check")}保存刷洗参数</button>
            <span class="hint" id="wash-params-hint">${paramsDirty ? "有未保存的修改" : "参数已保存"}</span>
          </div>
        </div>
      </section>`;
  }

  function externalResult() {
    if (!externalInfo) {
      return `<div class="muted" style="font-size:12px;margin:10px 0 4px">点「浏览…」挑选文件或直接填写路径，再点「检查文件」确认现有标签与封面。</div>`;
    }
    const info = externalInfo;
    return `<div class="ext-result">
      <div class="ext-head">
        <strong>${esc(info.filename)}</strong>
        <span class="muted">${esc((info.ext || "").toUpperCase())} · ${fmtBytes(info.size)}${info.duration ? ` · ${fmtDuration(info.duration)}` : ""}</span>
      </div>
      <div class="ext-grid">
        <div><span class="muted">标题</span><b>${esc(info.title || "（空，将按文件名推测）")}</b></div>
        <div><span class="muted">艺术家</span><b>${esc(info.artist || "（空）")}</b></div>
        <div><span class="muted">专辑</span><b>${esc(info.album || "（空）")}</b></div>
        <div><span class="muted">年份</span><b>${esc(info.year || "（空）")}</b></div>
        <div><span class="muted">封面</span><b>${info.has_cover ? `${fmtNum(info.cover_side)} px` : "无"}</b></div>
        <div><span class="muted">歌词</span><b>${info.has_lyrics ? "已有" : "无"}</b></div>
      </div>
      <div class="lib-path" title="${esc(info.path)}">${esc(info.dir)}</div>
    </div>`;
  }

  function externalPanel() {
    return `
      <section class="panel">
        <div class="panel-head">
          <div class="panel-title">${icon("disc")}库外单文件</div>
          <span class="panel-sub">不入库，直接处理单个音频文件</span>
        </div>
        <div class="panel-body">
          <div class="form-row">
            <div><div class="label">文件路径</div><div class="hint">可直接粘贴绝对路径，或点「浏览…」在服务端目录里挑选；Docker 部署时这里是容器内的路径。</div></div>
            <div style="display:flex;gap:8px;align-items:center">
              <input class="input wide" id="ext-path" value="${esc(externalPath)}" placeholder="例如 D:\\Downloads\\晴天.mp3">
              <button class="btn" id="ext-browse">${icon("folder")}浏览…</button>
            </div>
          </div>
          <div style="display:flex;gap:8px;margin:4px 0 12px">
            <button class="btn" id="ext-inspect">${icon("search")}检查文件</button>
          </div>
          <div id="ext-result-box">${externalResult()}</div>
          <div style="margin-top:12px;border-top:1px dashed var(--border-soft);padding-top:8px">
            ${EXT_ACTIONS.map((a) => `<label class="checkline">
              <input type="checkbox" data-ext-action="${a.key}" ${extActions[a.key] ? "checked" : ""}>
              <div><div class="label">${a.label}</div><div class="hint">${a.hint}</div></div>
            </label>`).join("")}
          </div>
          <div style="display:flex;justify-content:flex-end;margin-top:8px">
            <button class="btn primary" id="ext-run" ${externalInfo ? "" : "disabled"}>${icon("play")}开始处理</button>
          </div>
          <div class="hint-box" style="margin-top:10px">处理会直接改写该文件的标签与封面。建议先「检查文件」确认是目标文件；任务进度在「任务与日志」查看。</div>
        </div>
      </section>`;
  }

  // 范围卡片的副标题：缺封面这几个字必须跟着「内嵌 / 目录」和单曲 / 专辑口径走
  function filterScopeLabel() {
    const lib = window.TT.state.library || {};
    const trackMode = lib.mode === "tracks";
    const key = (trackMode ? lib.trackFilter : lib.filter) || "all";
    if (key === "missing_cover") {
      const coverMode = (window.TT.state.settings && window.TT.state.settings.cover
        && window.TT.state.settings.cover.cover_mode) || "embed";
      return `缺失${coverMode === "folder" ? "目录" : "内嵌"}封面 · ${trackMode ? "单曲" : "专辑"}`;
    }
    return FILTER_LABELS[key] || "当前筛选";
  }

  function scopePayload() {
    const scope = wash().scope;
    const lib = window.TT.state.library;
    if (scope === "all") return { mode: "all" };
    if (scope === "abnormal") return { mode: "abnormal" };
    if (scope === "filter") {
      const trackMode = lib.mode === "tracks";
      return {
        mode: "filter",
        filter: (trackMode ? lib.trackFilter : lib.filter) || "all",
        track_mode: trackMode,
      };
    }
    // 队列来自「曲库预览」的勾选：可能是专辑，也可能是单曲
    const ids = (lib.queue && lib.queue.length ? lib.queue : Array.from(lib.selection || []));
    if ((lib.queueMode || "albums") === "tracks") {
      return { mode: "tracks", track_ids: ids };
    }
    return { mode: "albums", album_ids: ids };
  }

  function scopeLabel() {
    const scope = wash().scope;
    const lib = window.TT.state.library;
    if (scope === "filter") {
      return filterScopeLabel();
    }
    if (scope === "selection") {
      const ids = (lib.queue && lib.queue.length ? lib.queue : Array.from(lib.selection || []));
      return (lib.queueMode || "albums") === "tracks"
        ? `已选 ${ids.length} 首单曲`
        : `已选 ${ids.length} 张专辑`;
    }
    const found = SCOPES.find((s) => s.key === scope);
    return found ? found.label : scope;
  }

  function body() {
    const selectionCount = window.TT.state.library.selection.size;
    const queueCount = (window.TT.state.library.queue || []).length;
    const queueMode = window.TT.state.library.queueMode || "albums";
    const selectionTotal = selectionCount || queueCount;
    const running = !!runningJob && runningJob.status === "running";
    return `
      <div class="setting-layout">
        <div class="settings-stack">
          ${rangeBarHtml("刷洗")}
          ${wash().scope === "external" || !segOn("cover") ? "" : coverModePanel()}
          <section class="panel">
            <div class="panel-head">
              <div class="panel-title">${icon("disc")}刷洗范围</div>
              <span class="panel-sub">${esc(scopeLabel())}</span>
            </div>
            <div class="panel-body">
              <div class="scope-grid">
                ${SCOPES.map((s) => {
                  const disabled = s.key === "selection" && selectionTotal === 0;
                  const label = s.key === "selection" && selectionTotal
                    ? `${queueMode === "tracks" ? "已选队列" : "已选队列"} · ${selectionTotal} ${queueMode === "tracks" ? "首" : "张"}`
                    : s.label;
                  return `<button class="scope-card ${wash().scope === s.key ? "is-active" : ""}" data-scope="${s.key}" ${disabled ? "disabled style='opacity:.45;cursor:not-allowed'" : ""}>
                    <strong>${label}</strong>
                    <span>${s.key === "filter" ? esc(filterScopeLabel()) : s.desc}</span>
                  </button>`;
                }).join("")}
              </div>
              <div class="hint" style="margin-top:12px">范围在「曲库预览」中筛选或勾选后回到本页即可生效；选「库外单文件」则只处理下方指定的单个文件。</div>
            </div>
          </section>

          ${wash().scope === "external" ? externalPanel() : coverActionsPanel()}

          ${paramsPanel()}

          <div class="hint-box warn">
            ${wash().scope === "external"
              ? "会直接改写该文件的标签与封面，处理前请先用「检查文件」确认是目标文件。"
              : "刷洗会直接改写音频文件的标签与封面。建议先用「预览」确认影响范围；首次使用可先对少量专辑试跑。"}
          </div>
        </div>

        <aside class="side-card">
          <section class="panel" id="progress-panel" ${runningJob ? "" : "hidden"}>
            <div class="panel-head"><div class="panel-title">${icon("tasks")}任务进度</div></div>
            <div class="panel-body">
              <div id="progress-body"></div>
            </div>
          </section>

          <section class="panel" id="queue-panel" hidden>
            <div class="panel-head"><div class="panel-title">${icon("alert")}结果队列</div></div>
            <div class="panel-body" id="queue-body"></div>
          </section>

          ${wash().scope === "external" ? "" : `
          <section class="panel" id="preview-panel" ${running ? "hidden" : ""}>
            <div class="panel-head">
              <div class="panel-title">${icon("search")}执行预览</div>
              ${runningJob ? "" : `<span class="panel-sub">生成后才可开始</span>`}
            </div>
            <div class="panel-body">
              <div id="preview-box" class="preview-box">
                <div class="muted" style="font-size:12px">点击「生成预览」查看受影响范围与待处理条目。</div>
              </div>
              <div style="display:flex;gap:8px;margin-top:14px">
                <button class="btn ghost" id="wash-preview" style="flex:1">生成预览</button>
                <button class="btn primary" id="wash-run" style="flex:1" disabled>${icon("play")}开始刷洗</button>
              </div>
              <div class="hint" style="margin-top:10px">刷洗在后台执行，执行期间这里会自动折叠，进度面板固定在最上方。</div>
            </div>
          </section>`}

          <section class="panel">
            <div class="panel-head"><div class="panel-title">${icon("image")}刷洗参数摘要</div></div>
            <div class="panel-body" id="norm-box"><div class="muted" style="font-size:12px">读取中…</div></div>
          </section>
        </aside>
      </div>`;
  }

  function renderNorm() {
    const box = $("#norm-box");
    if (!box || !draft) return;
    box.innerHTML = `
      ${segOn("cover") ? `
      <div class="summary-item"><span class="muted">封面目标分辨率</span><b style="font-size:13px">${Number(draft.cover.min_side) === 0 ? "最高" : `${draft.cover.min_side} px`}</b></div>
      <div class="summary-item"><span class="muted">封面体积上限</span><b style="font-size:13px">${Number(draft.cover.max_kb) === 0 ? "不限制" : fmtBytes(draft.cover.max_kb * 1024)}</b></div>
      <div class="summary-item"><span class="muted">封面压缩</span><b style="font-size:13px">${Number(draft.cover.min_side) === 0 ? "不压缩（音源原图）" : `≤ ${draft.cover.min_side} px`}</b></div>` : `<div class="summary-item"><span class="muted">封面</span><b style="font-size:13px">本次不处理</b></div>`}
      <div class="summary-item"><span class="muted">音源顺序</span><b style="font-size:13px">${draft.sources.map((s) => (SOURCE_LABELS[s] || s).replace("音乐", "")).join(" › ")}</b></div>
      <div class="summary-item"><span class="muted">歌词覆盖</span><b style="font-size:13px">${draft.lyrics.overwrite ? "允许覆盖" : "仅补缺失"}</b></div>
      ${stripOn() ? `<div class="summary-item danger"><span class="muted">本次动作</span><b style="font-size:13px">清除全部内嵌元数据</b></div>`
        : `${dangerOn("cover_remove") ? `<div class="summary-item danger"><span class="muted">封面</span><b style="font-size:13px">删除现有封面</b></div>` : ""}
        ${dangerOn("lyrics_remove") ? `<div class="summary-item danger"><span class="muted">歌词</span><b style="font-size:13px">删除已有歌词</b></div>` : ""}`}
      <div class="hint" style="margin-top:10px">以上参数只影响手动刷洗与库外单文件；自动监视沿用「刮削中心」的设置。</div>`;
  }

  function paintPreview() {
    const box = $("#preview-box");
    if (!box) return;
    const genBtn = $("#wash-preview");
    if (previewBusy) {
      if (genBtn) {
        genBtn.disabled = true;
        genBtn.textContent = "生成中…";
      }
      $("#wash-run").disabled = true;
      const p = previewProgress || { phase: "init", processed: 0, total: 0 };
      const total = Number(p.total || 0);
      const done = Math.min(Number(p.processed || 0), total || Number.MAX_SAFE_INTEGER);
      const pct = total ? Math.min(100, Math.round((done / total) * 100)) : 0;
      const phaseText = total
        ? `正在扫描 ${fmtNum(done)} / ${fmtNum(total)}（${pct}%）`
        : "正在统计处理范围…";
      box.innerHTML = `
        <div class="preview-loading">
          <span class="spinner"></span>
          <div style="flex:1;min-width:0">
            <div style="font-size:12.5px" id="preview-phase">${phaseText}</div>
            <div class="preview-bar"><i id="preview-bar-fill" style="width:${total ? pct : 0}%"></i></div>
            <div class="muted" style="font-size:11.5px;margin-top:4px" id="preview-elapsed">已用 0 秒</div>
          </div>
        </div>`;
      return;
    }
    if (genBtn) {
      genBtn.disabled = false;
      genBtn.textContent = "生成预览";
    }
    if (!preview) {
      box.innerHTML = `<div class="muted" style="font-size:12px">点击「生成预览」查看将处理多少条目。</div>`;
      $("#wash-run").disabled = true;
      return;
    }
    const items = preview.plan_items || [];
    // 预览与实际写入必须同一口径：内嵌模式不展示 cover.jpg，目录模式不展示内嵌。
    const coverMode = preview.cover_mode || (draft && draft.cover.cover_mode) || "embed";
    const showFolderLine = coverMode !== "embed";
    const showEmbedLine = coverMode !== "folder";
    const albumless = Number(preview.cover_albumless_tracks || 0);
    const samples = (preview.plan_samples || [])
      .map(
        (s) => `<div class="row"><span class="tag ${actionTagClass(s.action)}">${esc(actionLabel(s))}</span>
          <span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(s.artist)} · ${esc(s.title)}</span>
          <span class="muted">${planTail(s)}</span></div>`
      )
      .join("");
    // 条目数一律用数字判断，绝不能用拼接后的 HTML 字符串长度（会把 1269 项判成「无需展开」）
    const total = Number(preview.plan_total != null ? preview.plan_total : items.length);
    const sampleCount = (preview.plan_samples || []).length;
    box.innerHTML = `
      ${preview.cover_blocked
        ? `<div class="cover-mode-alert" style="margin-bottom:10px">目录封面模式：${esc(preview.cover_blocked.reason)}。本次不拉取、也不写入封面，只处理封面以外的元数据。</div>`
        : ""}
      ${albumless
        ? `<div class="cover-mode-alert" style="margin-bottom:10px">有 ${fmtNum(albumless)} 首曲目尚未归属专辑，将按文件名逐首抓取内嵌封面；正序、反序都低于匹配阈值时会跳过。</div>`
        : ""}
      <div class="preview-scope">
        ${showFolderLine ? `<div class="preview-line">
          <span>目录 cover.jpg</span>
          <b>${fmtNum(preview.cover_folder_writes || 0)} 张专辑</b>
          <em>只写图片，不动音频</em>
        </div>` : ""}
        ${showEmbedLine ? `<div class="preview-line">
          <span>内嵌封面</span>
          <b>${fmtNum(preview.cover_embed_tracks || 0)} 首单曲</b>
          <em>${albumless ? "逐首抓取，低匹配跳过" : "会重写音频文件"}</em>
        </div>` : ""}
        <div class="preview-line">
          <span>标签 / 歌词</span>
          <b>${fmtNum(preview.tag_tracks || 0)} 首单曲</b>
          <em>与封面分开统计</em>
        </div>
      </div>
      ${breakdownHtml(preview)}
      <div class="muted" style="font-size:11.5px;margin-top:8px">
        标签完整 ${fmtNum(preview.affected_tagged || 0)} 首 · 待补全 ${fmtNum(preview.affected_tags_incomplete != null ? preview.affected_tags_incomplete : Math.max(0, (preview.affected_tracks || 0) - (preview.affected_tagged || 0)))} 首 · 扫描范围：${fmtNum(preview.scope.albums)} 张专辑 / ${fmtNum(preview.scope.tracks)} 首曲目
      </div>
      <div class="muted" style="font-size:11.5px;margin-top:4px">合计待处理 ${fmtNum(total)} 项${preview.cover_blocked ? "（本次不处理封面）" : ""}${previewElapsed ? ` · 预览耗时 ${previewElapsed < 0.1 ? "不足 0.1" : previewElapsed.toFixed(1)} 秒` : ""}</div>
      ${dangerSummaryHtml(preview)}
      ${samples ? `<div class="sample-list">${samples}</div>` : ""}
      ${total > sampleCount ? `<button class="btn sm ghost" id="preview-all" style="margin-top:10px;width:100%">查看全部 ${fmtNum(total)} 项</button>` : ""}`;
    const allBtn = $("#preview-all");
    if (allBtn) allBtn.addEventListener("click", () => openPlanList(preview));
    $("#wash-run").disabled = preview.total_steps === 0;
  }

  const BREAKDOWN_ORDER = [
    "missing", "upgrade", "compress", "force", "track_cover", "tags", "lyrics", "tags_lyrics",
    "cover_remove", "lyrics_remove", "cover_lyrics_remove", "strip", "delete",
  ];

  // 按动作分组：让「待处理 N 项」能看出补全多少、升级多少、删多少
  function breakdownHtml(preview) {
    const counts = (preview && preview.plan_counts) || {};
    const keys = BREAKDOWN_ORDER.filter((key) => Number(counts[key]));
    if (!keys.length) return "";
    const chips = keys
      .map((key) => `<span class="tag ${actionTagClass(key)}">${ACTION_LABEL[key] || key} ${fmtNum(counts[key])}</span>`)
      .join("");
    return `<div class="plan-breakdown">${chips}</div>`;
  }

  const ACTION_LABEL = {
    missing: "补全",
    upgrade: "升级",
    compress: "压缩",
    force: "强刷",
    track_cover: "逐首封面",
    delete: "删封面",
    tags: "标签",
    lyrics: "歌词",
    tags_lyrics: "标签+歌词",
    cover_remove: "删封面",
    lyrics_remove: "删歌词",
    cover_lyrics_remove: "删封面+歌词",
    strip: "清空内嵌",
  };

  const DANGER_ACTIONS_SET = new Set([
    "delete", "cover_remove", "lyrics_remove", "cover_lyrics_remove", "strip",
  ]);

  function actionLabel(item) {
    return item.label || ACTION_LABEL[item.action] || item.action;
  }

  function actionTagClass(action) {
    if (DANGER_ACTIONS_SET.has(action)) return "danger";
    return action === "compress" ? "warn" : "blue";
  }

  // 预览里的破坏性动作汇总：只有勾选时才出现，红字提示
  function dangerSummaryHtml(preview) {
    const d = (preview && preview.destructive) || {};
    const parts = [];
    if (d.cover) parts.push(`删内嵌封面 ${fmtNum(d.cover)} 首`);
    if (d.album_covers) parts.push(`删目录 cover.jpg ${fmtNum(d.album_covers)} 张`);
    if (d.lyrics) parts.push(`删歌词 ${fmtNum(d.lyrics)} 首`);
    if (d.strip) parts.push(`清空内嵌标签 ${fmtNum(d.strip)} 首`);
    if (!parts.length) return "";
    return `<div class="danger-summary">${icon("alert")}本次将删除：${parts.join(" · ")}。此操作不可撤销。</div>`;
  }

  // 行尾补充信息：封面显示当前边长，标签/歌词显示作用对象
  function planTail(item) {
    if (item.kind === "track") return "曲目";
    if (item.kind === "track_cover") return "逐首内嵌";
    return item.cover_side ? item.cover_side + "px" : "无封面";
  }

  function openPlanList(preview) {
    const items = preview.plan_items || [];
    const rows = items
      .map(
        (s, index) => `<div class="row"><span class="muted" style="width:52px">${index + 1}</span>
          <span class="tag ${actionTagClass(s.action)}">${esc(actionLabel(s))}</span>
          <span style="flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(s.artist)} · ${esc(s.title)}</span>
          <span class="muted">${planTail(s)}</span></div>`
      )
      .join("");
    window.TT.openDrawer(
      "完整处理清单",
      `${fmtNum(preview.affected_tracks)} 首单曲受影响（${fmtNum(preview.affected_albums)} 张专辑）${
        preview.cover_folder_writes ? ` · 目录封面 ${fmtNum(preview.cover_folder_writes)} 张` : ""
      } · 待处理 ${fmtNum(preview.plan_total || items.length)} 项${
        preview.plan_truncated ? " · 列表已截断，仅显示前 3000 项" : ""
      }`,
      `<div class="sample-list" style="margin-top:0">${rows || `<div class="muted">没有可展示的条目</div>`}</div>`
    );
  }

  async function maybeOfferOrganize(job) {
    const detail = job.detail || {};
    if (!detail.suggest_organize) return;
    const blocked = detail.cover_skipped || {};
    const ok = await window.TT.confirm(
      "是否进行曲库目录结构整理？",
      `本次因目录结构不规范跳过了封面写入${blocked.reason ? `（${blocked.reason}）` : ""}。\n现在可以按标签把散落单曲移动到「歌手 / 专辑」目录；整理完成后，再把封面模式切到「目录封面」重新拉取封面。\n整理会真实移动音频文件，请确认。`,
      "去整理"
    );
    if (ok) window.App.go("organize");
  }

  function paintQueues(detail) {
    const panel = $("#queue-panel");
    const box = $("#queue-body");
    if (!panel || !box) return;
    const skipped = (detail && detail.skipped_tracks) || [];
    const failed = (detail && detail.failed_tracks) || [];
    if (!skipped.length && !failed.length) {
      panel.hidden = true;
      lastQueues = { skipped: [], failed: [] };
      return;
    }
    lastQueues = { skipped, failed };
    panel.hidden = false;
    box.innerHTML = `
      <div class="list-row" style="align-items:center">
        <div><div style="font-size:12.5px">跳过</div><div class="muted" style="font-size:11px">按当前规则无需改动</div></div>
        <div style="display:flex;align-items:center;gap:8px">
          <span class="tag">${fmtNum(skipped.length)} 首</span>
          <button class="btn sm ghost" data-queue="skipped" ${skipped.length ? "" : "disabled"}>查看</button>
        </div>
      </div>
      <div class="list-row" style="align-items:center">
        <div><div style="font-size:12.5px">异常</div><div class="muted" style="font-size:11px">写入失败或标签处理报错</div></div>
        <div style="display:flex;align-items:center;gap:8px">
          <span class="tag ${failed.length ? "bad" : ""}">${fmtNum(failed.length)} 首</span>
          <button class="btn sm ghost" data-queue="failed" ${failed.length ? "" : "disabled"}>查看</button>
        </div>
      </div>
      <div class="hint" style="margin-top:8px">进队列可以逐首手动刮削，或把队列当作刷洗范围再跑一遍。</div>`;
    box.querySelectorAll("[data-queue]").forEach((btn) => {
      btn.addEventListener("click", () => openQueueDrawer(btn.dataset.queue));
    });
  }

  function openQueueDrawer(kind) {
    const items = (lastQueues[kind] || []).slice();
    if (!items.length) return;
    const title = kind === "failed" ? "异常队列" : "跳过队列";
    const rows = items
      .map(
        (item) => `
        <tr>
          <td class="strong" style="max-width:260px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(item.title || item.filename || "—")}</td>
          <td style="max-width:160px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(item.album || "—")}</td>
          <td class="muted" style="max-width:220px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(item.reason || "—")}</td>
          <td style="width:190px;white-space:nowrap">
            <button class="btn sm ghost" data-q-manual="${item.id}">手动刮削</button>
            <button class="btn sm ghost" data-q-wash="${item.id}">单曲刷洗</button>
          </td>
        </tr>`
      )
      .join("");
    window.TT.openDrawer(
      title,
      `共 ${fmtNum(items.length)} 首，可逐首处理`,
      `<div class="table-wrap"><table class="table">
        <thead><tr><th>曲目</th><th>专辑</th><th>原因</th><th>操作</th></tr></thead>
        <tbody>${rows}</tbody>
      </table></div>`,
      `<button class="btn ghost" data-act="close">关闭</button>
       <button class="btn primary" data-act="queue-all">整队加入刷洗范围</button>`
    );
    $("#drawer-foot [data-act='close']").addEventListener("click", window.TT.closeDrawer);
    $("#drawer-foot [data-act='queue-all']").addEventListener("click", () => {
      useTrackQueue(items.map((item) => item.id));
      window.TT.closeDrawer();
    });
    $("#drawer-body").querySelectorAll("[data-q-manual]").forEach((btn) => {
      btn.addEventListener("click", () => window.TT.openManualScrape(Number(btn.dataset.qManual)));
    });
    $("#drawer-body").querySelectorAll("[data-q-wash]").forEach((btn) => {
      btn.addEventListener("click", () => {
        useTrackQueue([Number(btn.dataset.qWash)]);
        window.TT.closeDrawer();
      });
    });
  }

  // 把一串单曲 id 变成「已选队列」，回到刷洗页后可直接预览/开始
  function useTrackQueue(ids) {
    const lib = window.TT.state.library;
    lib.queue = ids;
    lib.queueMode = "tracks";
    lib.selection = new Set();
    lib.selectionTracks = new Set(ids);
    wash().scope = "selection";
    repaint();
    toast(`已把 ${ids.length} 首放入刷洗范围`, "ok");
  }

  function renderProgress(job) {
    if (!job) return;
    runningJob = job;
    const panel = $("#progress-panel");
    const bodyNode = $("#progress-body");
    if (!panel || !bodyNode) return;
    panel.hidden = false;
    // 执行中折叠「执行预览」，把进度面板留在最上方
    const previewPanel = $("#preview-panel");
    if (previewPanel) previewPanel.hidden = job.status === "running";
    window.TT.paintJobPanel(bodyNode, job, {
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
    paintQueues(job.detail || {});
  }

  function watchJob(jobId) {
    if (pollTimer) clearInterval(pollTimer);
    const tick = async () => {
      try {
        const job = await api(`/api/studio/jobs/${jobId}`);
        renderProgress(job);
        if (job.status !== "running") {
          clearInterval(pollTimer);
          pollTimer = null;
          toast(job.status === "success" ? job.message || "刷洗完成" : job.message || "任务结束", job.status === "success" ? "ok" : "warn");
          window.App.refreshStatus();
          maybeOfferOrganize(job);
        }
      } catch (err) {
        clearInterval(pollTimer);
        pollTimer = null;
      }
    };
    tick();
    pollTimer = setInterval(tick, 1200);
  }

  function effectiveActions() {
    const actions = { ...wash().actions };
    if (!segOn("cover")) {
      ["cover_missing", "cover_upgrade", "cover_compress", "cover_force"].forEach((key) => {
        actions[key] = false;
      });
    }
    if (!segOn("tags")) actions.tags = false;
    if (!segOn("lyrics")) actions.lyrics = false;
    if (!segOn("cover")) actions.cover_remove = false;
    if (!segOn("lyrics")) actions.lyrics_remove = false;
    if (!segOn("tags")) actions.strip_tags = false;
    if (coverBlockedNow()) {
      ["cover_missing", "cover_upgrade", "cover_compress", "cover_force"].forEach((key) => {
        actions[key] = false;
      });
    }
    // 与后端 normalize_actions 保持一致：危险项优先，同类补全自动失效
    if (actions.strip_tags) {
      ["cover_missing", "cover_upgrade", "cover_compress", "cover_force",
        "cover_remove", "tags", "lyrics", "lyrics_remove"].forEach((key) => {
        actions[key] = false;
      });
    } else {
      if (actions.cover_remove) {
        ["cover_missing", "cover_upgrade", "cover_compress", "cover_force"].forEach((key) => {
          actions[key] = false;
        });
      }
      if (actions.lyrics_remove) actions.lyrics = false;
    }
    delete actions.cover_embed_all;
    return actions;
  }

  const DANGER_LABELS = {
    cover_remove: "删除封面",
    lyrics_remove: "删除歌词",
    strip_tags: "清除全部内嵌元数据",
  };

  async function generatePreview() {
    if (previewBusy) return;
    const actions = effectiveActions();
    if (!Object.values(actions).some(Boolean)) return toast("请至少打开一项处理范围，并选择对应规则", "warn");
    const seq = ++previewSeq;
    previewBusy = true;
    previewStartedAt = Date.now();
    previewElapsed = 0;
    previewProgress = null;
    previewToken = `p${Date.now()}${Math.floor(Math.random() * 100000)}`;
    paintPreview();
    if (previewTick) clearInterval(previewTick);
    previewTick = setInterval(async () => {
      const sec = Math.round((Date.now() - previewStartedAt) / 1000);
      try {
        const data = await api(
          `/api/studio/wash/preview/progress?token=${encodeURIComponent(previewToken)}`
        );
        if (seq !== previewSeq) return;
        if (data && data.total) previewProgress = data;
      } catch (err) {
        /* 进度接口失败不影响预览本身 */
      }
      const phaseNode = $("#preview-phase");
      const barNode = $("#preview-bar-fill");
      const elapsedNode = $("#preview-elapsed");
      const total = Number((previewProgress || {}).total || 0);
      const done = Math.min(Number((previewProgress || {}).processed || 0), total || Number.MAX_SAFE_INTEGER);
      const pct = total ? Math.min(100, Math.round((done / total) * 100)) : 0;
      if (phaseNode) {
        phaseNode.textContent = total
          ? `正在扫描 ${fmtNum(done)} / ${fmtNum(total)}（${pct}%）`
          : "正在统计处理范围…";
      }
      if (barNode && total) barNode.style.width = `${pct}%`;
      if (elapsedNode) elapsedNode.textContent = `已用 ${sec} 秒`;
    }, 600);
    try {
      const resp = await api("/api/studio/wash/preview", {
        method: "POST",
        body: { scope: scopePayload(), actions, token: previewToken },
      });
      if (seq !== previewSeq) return;
      preview = resp;
      previewElapsed = (Date.now() - previewStartedAt) / 1000;
    } catch (err) {
      if (seq !== previewSeq) return;
      preview = null;
      toast(err.message, "error");
    } finally {
      if (seq === previewSeq) {
        previewBusy = false;
        if (previewTick) clearInterval(previewTick);
        previewTick = null;
        paintPreview();
      }
    }
  }

  async function runWash() {
    if (!preview) return;
    const dangers = Object.keys(DANGER_LABELS).filter((key) => effectiveActions()[key]);
    const dangerText = dangers.length
      ? `\n\n⚠ 本次包含破坏性操作：${dangers.map((k) => DANGER_LABELS[k]).join("、")}。\n被删除的封面 / 歌词 / 内嵌标签不会自动恢复，需要重新刮削或从备份还原。`
      : "";
    const folderWrites = Number(preview.cover_folder_writes || 0);
    const embedTracks = Number(preview.cover_embed_tracks || 0);
    const mode = preview.cover_mode || (draft && draft.cover.cover_mode) || "embed";
    const acts = effectiveActions();
    const coverRequested = ["cover_missing", "cover_upgrade", "cover_compress",
      "cover_force", "cover_remove"].some((key) => acts[key]);
    const audioTouched = !!(acts.tags || acts.lyrics || acts.lyrics_remove || acts.strip_tags);
    const albumless = Number(preview.cover_albumless_tracks || 0);
    const coverBits = [];
    if (folderWrites) coverBits.push(`写入/替换 ${fmtNum(folderWrites)} 张专辑的 cover.jpg`);
    if (embedTracks) coverBits.push(`重写 ${fmtNum(embedTracks)} 首曲目的内嵌封面`);
    const trackLine =
      Number(preview.affected_tracks) > 0
        ? `受影响 ${fmtNum(preview.affected_tracks)} 首单曲（${fmtNum(preview.affected_albums)} 张专辑），其中 ${fmtNum(preview.affected_tagged)} 首已含完整标签。`
        : "本次没有需要改写的曲目。";
    // 说明必须跟当前封面模式一致：内嵌模式绝不提 cover.jpg，目录模式也不说会写内嵌。
    let writeLine = "本次不改动封面。";
    if (coverRequested) {
      if (acts.cover_remove) {
        if (mode === "embed") {
          writeLine = "只删除音频文件的内嵌封面，不会改动目录里的封面图片。";
        } else if (mode === "folder") {
          writeLine = "只删除专辑目录下的 cover.jpg，不会改动音频文件的内嵌封面。";
        } else {
          writeLine = "会同时删除专辑目录 cover.jpg 与音频文件的内嵌封面。";
        }
        if (audioTouched) writeLine += " 标签 / 歌词仍会改写音频文件。";
      } else if (mode === "embed") {
        if (embedTracks) {
          writeLine = `封面只写入音频文件的内嵌标签（${fmtNum(embedTracks)} 首），不会改动目录里的封面图片。`;
          if (albumless) {
            writeLine += ` 其中 ${fmtNum(albumless)} 首未归属专辑，按单曲逐首刮削，正反序都不匹配则跳过。`;
          }
        } else {
          writeLine = "本次没有可写入的内嵌封面，音频文件的封面保持不变。";
        }
        if (audioTouched) writeLine += " 标签 / 歌词仍会改写音频文件。";
      } else if (mode === "folder") {
        writeLine = folderWrites
          ? `封面只写入专辑目录下的 cover.jpg（${fmtNum(folderWrites)} 张），不会写入或改动音频的内嵌封面。`
          : "本次没有可写入的目录封面，不会写入或改动音频的内嵌封面。";
        if (audioTouched) writeLine += " 标签 / 歌词仍会改写音频文件。";
      } else {
        writeLine = "封面会同时写入专辑目录 cover.jpg 与音频内嵌封面，音频文件会被重写。";
      }
    } else if (audioTouched) {
      writeLine = "只处理标签 / 歌词，封面不会改动。";
    }
    const ok = await window.TT.confirm(
      dangers.length ? "确认执行破坏性操作" : "确认开始刷洗",
      `范围：${scopeLabel()}\n${trackLine}${coverBits.length ? `\n封面：${coverBits.join("，")}。` : ""}\n${writeLine}${dangerText}`,
      dangers.length ? "确认删除" : "开始刷洗"
    );
    if (!ok) return;
    try {
      const resp = await api("/api/studio/wash/run", {
        method: "POST",
        body: { scope: scopePayload(), actions: effectiveActions() },
      });
      toast("刷洗任务已启动", "ok");
      if (resp.job) watchJob(resp.job.id);
    } catch (err) {
      toast(err.message, "error");
    }
  }

  async function inspectExternal() {
    const input = $("#ext-path");
    const path = ((input && input.value) || externalPath || "").trim();
    externalPath = path;
    if (!path) return toast("请填写文件路径或直接拖入文件", "warn");
    try {
      externalInfo = await api("/api/studio/external/inspect", { method: "POST", body: { path } });
      repaint();
    } catch (err) {
      externalInfo = null;
      toast(err.message, "error");
      repaint();
    }
  }

  /* 服务端目录浏览：直接列出后端所在机器的目录，Docker 下就是容器内路径 */
  let pickerEl = null;
  let pickerState = { path: "", parent: null, dirs: [], files: [], error: "" };

  function closePicker() {
    if (pickerEl) pickerEl.remove();
    pickerEl = null;
  }

  function pickerHtml() {
    const rows = [];
    if (pickerState.error) {
      rows.push(`<div class="picker-empty">${esc(pickerState.error)}</div>`);
    }
    if (pickerState.parent || pickerState.path) {
      rows.push(`<div class="picker-row is-dir" data-picker-go="${esc(pickerState.parent || "")}">
        <span class="picker-name">.. 上一级</span></div>`);
    }
    pickerState.dirs.forEach((dir) => {
      rows.push(`<div class="picker-row is-dir" data-picker-go="${esc(dir.path)}">
        <span class="picker-name">${esc(dir.name)}</span><span class="muted">目录</span></div>`);
    });
    pickerState.files.forEach((file) => {
      rows.push(`<div class="picker-row" data-picker-file="${esc(file.path)}">
        <span class="picker-name">${esc(file.name)}</span><span class="muted">${fmtBytes(file.size)}</span></div>`);
    });
    if (!rows.length) rows.push(`<div class="picker-empty">这个目录里没有子目录或支持的音频文件</div>`);
    return `
      <div class="picker-head">
        <strong>选择音频文件</strong>
        <button class="btn sm ghost" data-picker-close>关闭</button>
      </div>
      <div class="picker-path" title="${esc(pickerState.path || "选择磁盘")}">${esc(pickerState.path || "选择磁盘 / 挂载点")}</div>
      <div class="picker-list">${rows.join("")}</div>`;
  }

  function paintPicker() {
    if (!pickerEl) return;
    pickerEl.querySelector(".picker").innerHTML = pickerHtml();
  }

  async function pickerGo(path) {
    pickerState.error = "";
    try {
      const resp = await api("/api/studio/fs/list", { method: "POST", body: { path } });
      pickerState = {
        path: resp.path,
        parent: resp.parent,
        dirs: resp.dirs || [],
        files: resp.files || [],
        error: "",
      };
    } catch (err) {
      pickerState.error = err.message;
      pickerState.dirs = [];
      pickerState.files = [];
    }
    paintPicker();
  }

  function openPicker() {
    closePicker();
    const typed = (($("#ext-path") && $("#ext-path").value) || externalPath || "").trim();
    const start = typed.replace(/[\\/][^\\/]*$/, "");
    pickerEl = document.createElement("div");
    pickerEl.className = "picker-overlay";
    pickerEl.innerHTML = `<div class="picker">${pickerHtml()}</div>`;
    pickerEl.addEventListener("click", (event) => {
      if (event.target === pickerEl || event.target.closest("[data-picker-close]")) {
        closePicker();
        return;
      }
      const go = event.target.closest("[data-picker-go]");
      if (go) {
        pickerGo(go.dataset.pickerGo || "");
        return;
      }
      const file = event.target.closest("[data-picker-file]");
      if (file) {
        externalPath = file.dataset.pickerFile;
        closePicker();
        repaint();
        inspectExternal();
      }
    });
    document.body.appendChild(pickerEl);
    pickerGo(start || (start === "" ? "" : ""));
  }

  async function runExternal() {
    if (!externalInfo || externalBusy) return;
    const choose = Object.keys(extActions).filter((k) => extActions[k]);
    if (!choose.length) return toast("请至少选择一项处理内容", "warn");
    const ok = await window.TT.confirm(
      "处理库外文件",
      `文件：${externalInfo.filename}\n处理项：${choose.map((k) => (EXT_ACTIONS.find((a) => a.key === k) || {}).label).join("、")}\n将直接改写该文件，请确认无误。`,
      "开始处理"
    );
    if (!ok) return;
    externalBusy = true;
    try {
      const resp = await api("/api/studio/external/run", {
        method: "POST",
        body: { path: externalInfo.path, actions: extActions },
      });
      toast("单文件任务已启动", "ok");
      if (resp.job) watchJob(resp.job.id);
    } catch (err) {
      toast(err.message, "error");
    } finally {
      externalBusy = false;
    }
  }

  function repaint() {
    const root = $("#view");
    root.innerHTML = body();
    paintPreview();
    renderNorm();
    syncWashCoverInterlock();
    // 重绘后把上次任务的队列面板恢复出来（执行中不显示，避免和进度面板抢位置）
    if (!runningJob || runningJob.status !== "running") paintQueues(lastQueues);
  }

  function syncWashSeg(field, value) {
    document.querySelectorAll(`[data-wfield="${field}"]`).forEach((btn) => {
      const active = Number(btn.dataset.value) === Number(value);
      btn.classList.toggle("is-active", active);
      btn.classList.toggle("accent", active);
    });
  }

  function setWashSegDisabled(field, disabled) {
    document.querySelectorAll(`[data-wfield="${field}"]`).forEach((btn) => {
      btn.disabled = disabled;
      btn.style.opacity = disabled ? "0.5" : "";
    });
  }

  function syncWashCoverInterlock() {
    // 「最高」= 不压缩：体积上限锁定「不限制」，JPEG 质量一并置灰，但都保持可见
    if (!draft) return;
    const noCompress = Number(draft.cover.min_side) === 0;
    if (noCompress && Number(draft.cover.max_kb) !== 0) {
      draft.cover.max_kb = 0;
      syncWashSeg("cover.max_kb", 0);
    }
    setWashSegDisabled("cover.max_kb", noCompress);
    setWashSegDisabled("cover.jpeg_quality", noCompress);
  }

  async function render(root, params) {
    if (params && params.scope) {
      const valid = SCOPES.some((s) => s.key === params.scope);
      if (valid) wash().scope = params.scope;
    }
    wash().segments = wash().segments || { cover: true, lyrics: true, tags: true };
    // 首次进入先取设置，刷洗参数独立于刮削中心
    if (!window.TT.state.settings) {
      try {
        const resp = await api("/api/studio/settings");
        window.TT.state.settings = resp.settings;
      } catch (err) {
        console.warn(err);
      }
    }
    draft = window.TT.state.settings ? JSON.parse(JSON.stringify(window.TT.state.settings.wash)) : null;
    paramsDirty = false;
    preview = null;
    structure = null;
    structureChecking = false;
    repaint();
    if (draft && (draft.cover.cover_mode || "embed") === "folder") refreshStructure(true);

    root.addEventListener("click", async (event) => {
      const rangeBtn = event.target.closest("[data-range]");
      if (rangeBtn) {
        const key = rangeBtn.dataset.range;
        const segs = wash().segments || (wash().segments = {});
        segs[key] = segs[key] === false;
        if (key === "cover" && segs[key] === false) {
          // 关掉封面时把封面动作复位，避免预览时又冒出来
          setCoverAction("none");
        }
        preview = null;
        repaint();
        return;
      }
      const scopeBtn = event.target.closest("[data-scope]");
      if (scopeBtn && !scopeBtn.disabled) {
        wash().scope = scopeBtn.dataset.scope;
        preview = null;
        repaint();
        return;
      }
      const segBtn = event.target.closest("[data-wfield]");
      if (segBtn) {
        const field = segBtn.dataset.wfield;
        const value = Number(segBtn.dataset.value);
        setPath(draft, field, value);
        if (field === "cover.min_side") {
          // 压缩统一跟随目标分辨率
          draft.cover.compress_max_side = value;
          draft.cover.compress_oversize = value > 0;
        }
        markParamsDirty();
        repaint();
        return;
      }
      const modeBtn = event.target.closest("[data-cover-mode]");
      if (modeBtn) {
        const mode = modeBtn.dataset.coverMode;
        if (!draft || (draft.cover.cover_mode || "embed") === mode) return;
        draft.cover.cover_mode = mode;
        // 换封面模式会改变「写哪里、多少单曲受影响」，旧预览必须作废
        preview = null;
        previewElapsed = 0;
        markParamsDirty();
        if (mode === "folder") {
          // 选目录封面时先提示「正在检测目录结构是否规范」，检测完再决定是否标红禁用
          structure = null;
          repaint();
          return refreshStructure(true);
        }
        repaint();
        return;
      }
      const coverActionBtn = event.target.closest("[data-cover-action]");
      if (coverActionBtn) {
        if (coverBlockedNow() && coverActionBtn.dataset.coverAction !== "none") {
          toast("目录结构不规范，本次不能拉取封面；可先做「曲库目录结构整理」", "warn");
          return;
        }
        if (dangerOn("cover_remove") && coverActionBtn.dataset.coverAction !== "none") {
          toast("已勾选「删除封面」，本次不会再补全或升级封面；如需补封面请先取消删除", "warn");
          return;
        }
        setCoverAction(coverActionBtn.dataset.coverAction);
        preview = null;
        repaint();
        return;
      }
      const up = event.target.closest("[data-wsrc-up]");
      const down = event.target.closest("[data-wsrc-down]");
      if (up || down) {
        const index = Number((up || down).dataset.wsrcUp || (up || down).dataset.wsrcDown);
        const next = up ? index - 1 : index + 1;
        if (next < 0 || next >= draft.sources.length) return;
        [draft.sources[index], draft.sources[next]] = [draft.sources[next], draft.sources[index]];
        markParamsDirty();
        repaint();
        return;
      }
      if (event.target.closest("#wash-params-save")) return saveParams();
      if (event.target.closest("#wash-preview")) return generatePreview();
      if (event.target.closest("#wash-run")) return runWash();
      if (event.target.closest("#ext-browse")) return openPicker();
      if (event.target.closest("#ext-inspect")) return inspectExternal();
      if (event.target.closest("#ext-run")) return runExternal();
    });

    root.addEventListener("change", (event) => {
      const target = event.target;
      if (target.dataset.extAction) {
        extActions[target.dataset.extAction] = target.checked;
        return;
      }
      if (target.dataset.action) {
        wash().actions[target.dataset.action] = target.checked;
        preview = null;
        // 破坏性选项会改变其他选项的可用状态，需要整块重绘
        if (DANGER_ACTIONS.some((a) => a.key === target.dataset.action)) {
          repaint();
          paintPreview();
        } else {
          paintPreview();
        }
        return;
      }
      if (target.dataset.wtoggle) {
        setPath(draft, target.dataset.wtoggle, target.checked);
        markParamsDirty();
        renderNorm();
        return;
      }
      if (target.dataset.wselect) {
        setPath(draft, target.dataset.wselect, target.value);
        markParamsDirty();
        renderNorm();
      }
    });

    // 读取正在运行的任务
    try {
      const jobs = await api("/api/studio/jobs?limit=1");
      const running = (jobs.running || []).find((job) => job.type === "wash");
      if (running) watchJob(running.id);
    } catch (err) {
      console.warn(err);
    }
  }

  function markParamsDirty() {
    paramsDirty = true;
    preview = null;
    const hint = $("#wash-params-hint");
    if (hint) {
      hint.textContent = "有未保存的修改";
      hint.style.color = "var(--warn)";
    }
  }

  async function saveParams() {
    try {
      const resp = await api("/api/studio/settings", {
        method: "POST",
        body: { settings: { wash: draft } },
      });
      window.TT.state.settings = resp.settings;
      draft = JSON.parse(JSON.stringify(resp.settings.wash));
      paramsDirty = false;
      toast("刷洗参数已保存", "ok");
      repaint();
    } catch (err) {
      toast(err.message, "error");
    }
  }

  window.Views = window.Views || {};
  window.Views.wash = { render, watchJob };
})();