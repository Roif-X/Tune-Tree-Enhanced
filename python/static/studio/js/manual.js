/* 手动刮削面板：中央弹窗，改字段 → 多源搜索 → 带封面预览 → 选画质挡位 → 人工指定一条强制覆盖。
   复用现有接口，不新增后端：
   - GET  /api/tracks/<id>                  读当前标签
   - POST /api/tracks/<id>/scrape-source    单源候选（每源最多 10 条，带 _match_score）
   - POST /api/tracks/<id>/apply-scrape     强制写回（含 _cover_data / lyrics）
   封面挡位在前端用 canvas 缩放后再提交，标签接口无需改动。
*/
(function () {
  const {
    esc, icon, api, toast, coverUrl, $, openModal, closeModal,
  } = window.TT;

  const SOURCES = [
    { key: "apple", label: "Apple Music" },
    { key: "cloud", label: "网易云音乐" },
    { key: "qq", label: "QQ 音乐" },
    { key: "kugou", label: "酷狗音乐" },
  ];
  const SOURCE_LABEL = Object.fromEntries(SOURCES.map((s) => [s.key, s.label]));

  let current = null; // { track, results, busy }

  function fieldRow(name, label, value, placeholder, width) {
    return `
      <label class="field" style="${width ? `grid-column:span ${width};` : ""}">
        <span>${label}</span>
        <input class="input" data-field="${name}" value="${esc(value == null ? "" : value)}" placeholder="${esc(placeholder || "")}">
      </label>`;
  }

  function currentCoverUrl(track) {
    if (!track || !track.has_cover) return "";
    return coverUrl({ cover: { url: `/api/cover/${track.id}?v=${Date.now()}` } });
  }

  function panelHtml() {
    const t = current.track;
    const src = currentCoverUrl(t);
    return `
      <div class="manual-hero">
        <div class="manual-cover">
          ${src ? `<img src="${esc(src)}" alt="" id="manual-now-cover">` : icon("disc")}
        </div>
        <div style="flex:1;min-width:0">
          <div class="manual-file">${esc(t.filename || "")}</div>
          <div class="manual-status" id="manual-now-status">${t.has_cover ? "正在读取当前内嵌封面…" : "当前没有内嵌封面"}</div>
          <div class="hint-box" style="margin-top:10px">
            先改好下面这些字段，再用它们去各音乐源搜索；选中候选后可以按挡位决定封面写入多大。
          </div>
        </div>
      </div>
      <div class="form-grid" id="manual-fields" style="display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px;margin-top:14px">
        ${fieldRow("title", "歌曲名", t.title, "必填", 2)}
        ${fieldRow("artist", "艺术家", t.artist, "歌手")}
        ${fieldRow("album_artist", "专辑艺术家", t.album_artist, "留空则不修改")}
        ${fieldRow("album", "专辑", t.album, "专辑名")}
        ${fieldRow("year", "年份", t.year, "如 2003")}
        ${fieldRow("track_num", "音轨号", t.track_num, "如 1")}
      </div>
      <div style="display:flex;align-items:center;gap:10px;margin:14px 0 10px">
        <button class="btn sm primary" id="manual-search">${icon("search")}按这些字段搜索</button>
        <span class="muted" id="manual-search-hint" style="font-size:11.5px">会同时查询 4 个音乐源，按匹配度从高到低排列</span>
      </div>
      <div id="manual-results"><div class="empty" style="padding:24px 0">还没有候选，先点「按这些字段搜索」。</div></div>`;
  }

  function footHtml() {
    return `<button class="btn ghost" data-act="close">关闭</button>`;
  }

  function scoreTag(score) {
    const s = Number(score || 0);
    const cls = s >= 20 ? "ok" : s >= 12 ? "warn" : "";
    return `<span class="tag ${cls}" title="匹配度">匹配 ${s.toFixed(0)}</span>`;
  }

  function candidateThumb(r) {
    if (!r._cover_data) {
      return `<div class="manual-thumb is-empty">${icon("image")}<span>无封面</span></div>`;
    }
    return `<div class="manual-thumb"><img src="data:image/jpeg;base64,${r._cover_data}" alt="" data-cover-size="${r._api || ""}"></div>`;
  }

  function resultsHtml() {
    const list = current.results || [];
    if (current.busy) {
      return `<div class="loading" style="padding:24px 0"><span class="spinner"></span>正在查询各音乐源…</div>`;
    }
    if (!list.length) {
      return `<div class="empty" style="padding:24px 0">没有搜到候选。可以改短歌名、去掉括号里的后缀再试。</div>`;
    }
    return `${list
      .map(
        (r, idx) => `
      <div class="manual-cand" data-idx="${idx}">
        ${candidateThumb(r)}
        <div class="manual-cand-main">
          <div style="display:flex;gap:6px;align-items:center;flex-wrap:wrap">
            <b>${esc(r.title || "—")}</b>
            ${scoreTag(r._match_score)}
            <span class="tag">${esc(SOURCE_LABEL[r._api] || r._source || "未知音源")}</span>
            ${r._has_cover ? `<span class="tag ok">含封面</span>` : `<span class="tag">无封面</span>`}
            ${r.lyrics ? `<span class="tag ok">含歌词</span>` : `<span class="tag">无歌词</span>`}
          </div>
          <div class="muted" style="font-size:11.5px;margin-top:6px">
            ${esc(r.artist || "未知艺术家")} · ${esc(r.album || "未知专辑")}${r.year ? ` · ${esc(String(r.year))}` : ""}${r.track_num ? ` · 第 ${esc(String(r.track_num))} 首` : ""}
          </div>
        </div>
        <button class="btn sm" data-apply="${idx}">用这条覆盖</button>
      </div>`
      )
      .join("")}`;
  }

  function paintResults() {
    const box = $("#manual-results");
    if (!box) return;
    box.innerHTML = resultsHtml();
    box.querySelectorAll("[data-apply]").forEach((btn) => {
      btn.addEventListener("click", () => applyCandidate(Number(btn.dataset.apply)));
    });
  }

  // 测量当前封面尺寸，写进状态行
  function paintCurrentCoverMeta() {
    const img = $("#manual-now-cover");
    const line = $("#manual-now-status");
    if (!img || !line) return;
    const done = () => {
      if (img.naturalWidth) line.textContent = `当前内嵌封面 ${img.naturalWidth}×${img.naturalHeight} 像素`;
    };
    if (img.complete) done();
    else img.addEventListener("load", done, { once: true });
  }

  function readFields() {
    const out = {};
    document.querySelectorAll("#manual-fields [data-field]").forEach((input) => {
      out[input.dataset.field] = input.value.trim();
    });
    return out;
  }

  async function search() {
    if (!current) return;
    const fields = readFields();
    if (!fields.title) {
      toast("歌曲名不能为空", "warn");
      return;
    }
    current.busy = true;
    current.results = [];
    paintResults();
    const trackId = current.track.id;
    try {
      const settled = await Promise.all(
        SOURCES.map((s) =>
          api(`/api/tracks/${trackId}/scrape-source`, {
            method: "POST",
            body: { source: s.key, ...fields },
          }).catch(() => ({ results: [] }))
        )
      );
      const merged = [];
      settled.forEach((resp) => {
        (resp && resp.results ? resp.results : []).forEach((r) => merged.push(r));
      });
      merged.sort((a, b) => Number(b._match_score || 0) - Number(a._match_score || 0));
      current.results = merged;
    } catch (err) {
      toast(err.message, "error");
    } finally {
      current.busy = false;
      paintResults();
    }
  }

  // ---------------- 封面画质挡位 ----------------
  function preferredSide() {
    const cover = (window.TT.state && window.TT.state.settings && window.TT.state.settings.cover) || {};
    const side = Number(cover.min_side || 0);
    return side > 0 ? side : 0;
  }

  function tierOptions(w, h) {
    const longest = Math.max(w, h);
    const preferred = preferredSide();
    const tiers = [{ key: "original", label: "原图", desc: `${w}×${h}，不缩放不重编码` }];
    [1000, 800, 600, 400].forEach((side) => {
      if (side >= longest) return;
      tiers.push({
        key: String(side),
        label: `${side} px`,
        desc: `长边压到 ${side} px，JPEG 92${preferred === side ? " · 刮削中心首选" : ""}`,
        preferred: preferred === side,
      });
    });
    tiers.push({ key: "none", label: "不写入封面", desc: "只覆盖标签与歌词，保留当前封面" });
    return tiers;
  }

  function chooseCoverTier(cand) {
    return new Promise((resolve) => {
      const src = `data:image/jpeg;base64,${cand._cover_data}`;
      const probe = new Image();
      probe.onerror = () => resolve({ key: "original" });
      probe.onload = () => {
        const w = probe.naturalWidth;
        const h = probe.naturalHeight;
        const tiers = tierOptions(w, h);
        const def = tiers.find((t) => t.preferred) || tiers[0];
        const mask = document.createElement("div");
        mask.className = "confirm-mask";
        mask.innerHTML = `
          <div class="confirm-card tier-card">
            <h3>选择封面画质挡位</h3>
            <p>候选封面原图 ${w}×${h} 像素（约 ${Math.max(1, Math.round((cand._cover_data.length * 3) / 4 / 1024))} KB）。选中挡位后仍会再确认一次才写入。</p>
            <div class="tier-options">
              ${tiers
                .map(
                  (t) => `
                <button class="tier-option${t.key === def.key ? " is-default" : ""}" data-tier="${t.key}">
                  <b>${esc(t.label)}${t.preferred ? `<span class="tag ok">首选</span>` : ""}</b>
                  <span>${esc(t.desc)}</span>
                </button>`
                )
                .join("")}
            </div>
            <div class="confirm-actions"><button class="btn ghost" data-tier-cancel>取消</button></div>
          </div>`;
        document.body.appendChild(mask);
        const finish = (value) => {
          mask.remove();
          document.removeEventListener("keydown", onKey);
          resolve(value);
        };
        const onKey = (event) => {
          if (event.key === "Escape") finish(null);
        };
        mask.addEventListener("click", (event) => {
          const tierBtn = event.target.closest("[data-tier]");
          if (tierBtn) finish({ key: tierBtn.dataset.tier });
          else if (event.target === mask || event.target.closest("[data-tier-cancel]")) finish(null);
        });
        document.addEventListener("keydown", onKey);
      };
      probe.src = src;
    });
  }

  function resizeCover(dataB64, maxSide) {
    return new Promise((resolve, reject) => {
      const img = new Image();
      img.onload = () => {
        const longest = Math.max(img.naturalWidth, img.naturalHeight);
        if (!maxSide || longest <= maxSide) {
          resolve({ data: dataB64, side: longest });
          return;
        }
        const scale = maxSide / longest;
        const canvas = document.createElement("canvas");
        canvas.width = Math.max(1, Math.round(img.naturalWidth * scale));
        canvas.height = Math.max(1, Math.round(img.naturalHeight * scale));
        canvas.getContext("2d").drawImage(img, 0, 0, canvas.width, canvas.height);
        const url = canvas.toDataURL("image/jpeg", 0.92);
        resolve({ data: url.split(",")[1] || "", side: Math.max(canvas.width, canvas.height) });
      };
      img.onerror = () => reject(new Error("候选封面解码失败"));
      img.src = `data:image/jpeg;base64,${dataB64}`;
    });
  }

  // ---------------- 应用候选 ----------------
  async function applyCandidate(idx) {
    if (!current) return;
    const cand = (current.results || [])[idx];
    if (!cand) return;
    const fields = readFields();
    const payload = {
      title: fields.title || cand.title,
      artist: fields.artist || cand.artist,
      album: fields.album || cand.album,
      year: fields.year || cand.year || null,
      track_num: fields.track_num || cand.track_num || null,
    };
    if (fields.album_artist) payload.album_artist = fields.album_artist;

    let coverInfo = "";
    if (cand._cover_data) {
      const tier = await chooseCoverTier(cand);
      if (!tier) return;
      if (tier.key === "none") {
        coverInfo = "，保留当前封面";
      } else {
        const maxSide = tier.key === "original" ? 0 : Number(tier.key);
        try {
          const resized = await resizeCover(cand._cover_data, maxSide);
          payload._cover_data = resized.data;
          coverInfo = `，并替换内嵌封面（长边 ${resized.side} px）`;
        } catch (err) {
          toast(err.message, "error");
          return;
        }
      }
    }
    if (cand.lyrics) payload.lyrics = cand.lyrics;

    const ok = await window.TT.confirm(
      "强制覆盖这条曲目的标签？",
      `将写入：${payload.title} / ${payload.artist || "未知艺术家"} / ${payload.album || "未知专辑"}${coverInfo}${cand.lyrics ? "，并替换歌词" : ""}。原标签会被直接覆盖，不做备份。`,
      "覆盖写入"
    );
    if (!ok) return;
    try {
      const resp = await api(`/api/tracks/${current.track.id}/apply-scrape`, {
        method: "POST",
        body: payload,
      });
      if (!resp.ok) throw new Error(resp.error || "写入失败");
      toast("已按选中的候选覆盖标签", "success");
      closeModal();
      if (window.App && window.App.refreshCurrent) window.App.refreshCurrent();
    } catch (err) {
      toast(err.message, "error");
    }
  }

  window.TT.openManualScrape = async function openManualScrape(trackId) {
    if (!trackId) return;
    current = { track: { id: trackId }, results: [], busy: false };
    openModal(
      "手动刮削",
      "改动字段后搜索，人工指定一条强制覆盖",
      `<div class="loading" style="padding:30px 0"><span class="spinner"></span>正在读取曲目…</div>`,
      footHtml()
    );
    try {
      const track = await api(`/api/tracks/${trackId}`);
      current.track = track;
    } catch (err) {
      $("#modal-body").innerHTML = `<div class="empty">读取曲目失败：${esc(err.message)}</div>`;
      return;
    }
    $("#modal-body").innerHTML = panelHtml();
    $("#modal-foot [data-act='close']").addEventListener("click", closeModal);
    $("#manual-search").addEventListener("click", search);
    $("#manual-fields").addEventListener("keydown", (event) => {
      if (event.key === "Enter") {
        event.preventDefault();
        search();
      }
    });
    paintCurrentCoverMeta();
    search();
  };
})();