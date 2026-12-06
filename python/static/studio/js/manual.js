/* 手动刮削面板：改字段 → 多源搜索 → 人工指定一条强制覆盖标签。
   复用现有接口，不新增后端：
   - GET  /api/tracks/<id>                  读当前标签
   - POST /api/tracks/<id>/scrape-source    单源候选（每源最多 10 条，带 _match_score）
   - POST /api/tracks/<id>/apply-scrape     强制写回（含 _cover_data / lyrics）
*/
(function () {
  const { esc, icon, api, toast } = window.TT;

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

  function panelHtml() {
    const t = current.track;
    return `
      <div class="hint-box" style="margin-bottom:12px">
        正在编辑：<b>${esc(t.filename || "")}</b><br>
        <span class="muted" style="font-size:11.5px">先改好下面这些字段，再用它们去各音乐源搜索；选中的候选会按你填的字段强制覆盖写入标签。</span>
      </div>
      <div class="form-grid" id="manual-fields" style="display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px">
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
      <div class="manual-cand" data-idx="${idx}" style="display:flex;gap:12px;align-items:center;padding:10px;border:1px solid var(--border);border-radius:10px;margin-bottom:8px">
        <div style="flex:1;min-width:0">
          <div style="display:flex;gap:6px;align-items:center;flex-wrap:wrap">
            <b style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;max-width:260px">${esc(r.title || "—")}</b>
            ${scoreTag(r._match_score)}
            <span class="tag">${esc(SOURCE_LABEL[r._api] || r._source || "未知音源")}</span>
            ${r._has_cover ? `<span class="tag ok">含封面</span>` : `<span class="tag">无封面</span>`}
            ${r.lyrics ? `<span class="tag ok">含歌词</span>` : `<span class="tag">无歌词</span>`}
          </div>
          <div class="muted" style="font-size:11.5px;margin-top:4px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">
            ${esc(r.artist || "未知艺术家")} · ${esc(r.album || "未知专辑")}${r.year ? ` · ${esc(String(r.year))}` : ""}${r.track_num ? ` · 第 ${esc(String(r.track_num))} 首` : ""}
          </div>
        </div>
        <button class="btn sm" data-apply="${idx}">用这条覆盖</button>
      </div>`
      )
      .join("")}`;
  }

  function paintResults() {
    const box = window.TT.$("#manual-results");
    if (!box) return;
    box.innerHTML = resultsHtml();
    box.querySelectorAll("[data-apply]").forEach((btn) => {
      btn.addEventListener("click", () => applyCandidate(Number(btn.dataset.apply)));
    });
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
    if (cand._cover_data) payload._cover_data = cand._cover_data;
    if (cand.lyrics) payload.lyrics = cand.lyrics;

    const ok = await window.TT.confirm(
      "强制覆盖这条曲目的标签？",
      `将写入：${payload.title} / ${payload.artist || "未知艺术家"} / ${payload.album || "未知专辑"}${cand._cover_data ? "，并替换内嵌封面" : ""}${cand.lyrics ? "，并替换歌词" : ""}。原标签会被直接覆盖，不做备份。`,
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
      window.TT.closeDrawer();
      if (window.App && window.App.refreshCurrent) window.App.refreshCurrent();
    } catch (err) {
      toast(err.message, "error");
    }
  }

  window.TT.openManualScrape = async function openManualScrape(trackId) {
    if (!trackId) return;
    current = { track: { id: trackId }, results: [], busy: false };
    window.TT.openDrawer("手动刮削", "改动字段后搜索，人工指定一条强制覆盖", `<div class="loading" style="padding:30px 0"><span class="spinner"></span>正在读取曲目…</div>`, footHtml());
    try {
      const track = await api(`/api/tracks/${trackId}`);
      current.track = track;
    } catch (err) {
      window.TT.$("#drawer-body").innerHTML = `<div class="empty">读取曲目失败：${esc(err.message)}</div>`;
      return;
    }
    window.TT.$("#drawer-body").innerHTML = panelHtml();
    window.TT.$("#drawer-foot [data-act='close']").addEventListener("click", window.TT.closeDrawer);
    window.TT.$("#manual-search").addEventListener("click", search);
    window.TT.$("#manual-fields").addEventListener("keydown", (event) => {
      if (event.key === "Enter") {
        event.preventDefault();
        search();
      }
    });
    search();
  };
})();