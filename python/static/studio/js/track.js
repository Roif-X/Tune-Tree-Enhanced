/* 视图：单曲详情
   单曲模式里作为主抽屉打开；专辑抽屉里作为二级抽屉打开，复用同一套渲染。 */
(function () {
  "use strict";
  const {
    $, esc, icon, fmtBytes, fmtBitrate, fmtFormat, fmtNum,
    api, coverUrl, toast, openDrawer, closeDrawer, openSubDrawer, closeSubDrawer,
  } = window.TT;

  function fmtDuration(sec) {
    const total = Math.max(0, Math.round(Number(sec) || 0));
    if (!total) return "—";
    const m = Math.floor(total / 60);
    const s = total % 60;
    return `${m}:${String(s).padStart(2, "0")}`;
  }

  function fmtSampleRate(hz) {
    const n = Number(hz) || 0;
    if (!n) return "—";
    return `${(n / 1000).toFixed(n % 1000 ? 1 : 0)} kHz`;
  }

  function fmtTime(ts) {
    const n = Number(ts) || 0;
    if (!n) return "—";
    const d = new Date(n * 1000);
    const pad = (v) => String(v).padStart(2, "0");
    return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
  }

  function imgUrl(path) {
    return coverUrl({ cover: { url: path } });
  }

  function coverSide(c) {
    if (!c || !c.exists || !c.side) return "";
    return `${c.side}×${c.side} 像素 · ${Math.round(Number(c.kb) || 0)} KB`;
  }

  function statusTags(t) {
    const tags = [];
    if (t.scrape_failed) tags.push(`<span class="tag bad">上次刮削失败</span>`);
    if (t.pending) tags.push(`<span class="tag warn">待补全标签</span>`);
    if ((t.gaps || []).length) tags.push(`<span class="tag warn">标签缺 ${t.gaps.length} 项</span>`);
    if (!t.has_cover) tags.push(`<span class="tag">无内嵌封面</span>`);
    if (!t.has_lyrics) tags.push(`<span class="tag">无歌词</span>`);
    if (!tags.length) tags.push(`<span class="tag ok">状态正常</span>`);
    return tags.join("");
  }

  function coverPanel(t) {
    const emb = t.embedded_cover || {};
    const fold = t.folder_cover || {};
    const rows = [
      {
        label: "内嵌封面",
        info: t.has_cover ? coverSide(emb) || "已有内嵌封面" : "无（标签里没有 APIC）",
        ok: !!t.has_cover,
        thumb: t.has_cover ? imgUrl(`/api/cover/${t.id}?v=${Math.round((t.mtime || 0) * 1000)}`) : "",
      },
      {
        label: "目录封面",
        info: fold.exists ? coverSide(fold) || "已有 cover.jpg" : "无（专辑目录里没有 cover.jpg）",
        ok: !!fold.exists,
        thumb: fold.exists && t.album_id ? imgUrl(`/api/albums/${t.album_id}/cover?v=${t.id}`) : "",
      },
    ];
    return `
      <div class="section-title">封面</div>
      <div class="cover-pair">
        ${rows
          .map(
            (r) => `
          <div class="cover-cell">
            ${r.thumb ? `<img src="${esc(r.thumb)}" alt="">` : `<div class="ph">${icon("image")}</div>`}
            <div>
              <b>${esc(r.label)}</b>
              <div class="muted">${esc(r.info)}</div>
            </div>
          </div>`
          )
          .join("")}
      </div>
      <div class="muted" style="font-size:11.5px;margin-top:6px">
        当前统计口径：${t.cover_mode === "folder" ? "目录封面" : "内嵌封面"}。两种封面会同时列出，避免口径之外的实况被藏起来。
      </div>`;
  }

  function lyricsPanel(t) {
    const raw = (t.lyrics || "").trim();
    if (!raw) {
      return `<div class="section-title">歌词</div>
        <div class="hint-box">${t.has_lyrics ? "标记为有歌词，但没能读出内容。" : "这首没有内嵌歌词，也没有同名 .lrc。"}</div>`;
    }
    const lines = raw.split(/\r?\n/).filter((line) => line.trim());
    const head = lines.slice(0, 3).map((line) => esc(line)).join("<br>");
    return `<div class="section-title">歌词 <span class="muted" style="font-weight:400">${lines.length} 行</span></div>
      <div class="lyric-preview">${head}${lines.length > 3 ? "<br><span class='muted'>…</span>" : ""}</div>`;
  }

  function detailHtml(t) {
    const embed = t.has_cover
      ? imgUrl(`/api/cover/${t.id}?v=${Math.round((t.mtime || 0) * 1000)}`)
      : t.folder_cover && t.folder_cover.exists && t.album_id
        ? imgUrl(`/api/albums/${t.album_id}/cover?v=${t.id}`)
        : "";
    const gapText = (t.gaps || []).length
      ? (t.gaps || []).map((g) => `<span class="tag warn">缺${esc(g)}</span>`).join(" ")
      : `<span class="tag ok">字段完整</span>`;
    return `
      <div class="album-hero">
        ${embed ? `<img src="${esc(embed)}" alt="">` : `<div class="ph">${icon("disc")}</div>`}
        <div style="min-width:0">
          <h4>${esc(t.title || t.filename || "未命名曲目")}</h4>
          <div class="by">${esc(t.artist || "未知艺术家")}${t.album ? " · " + esc(t.album) : ""}</div>
          <div class="tag-row">${statusTags(t)}</div>
          <div class="tag-row">${gapText}</div>
        </div>
      </div>

      <div class="section-title">标签</div>
      <div class="kv-grid">
        <div><span>标题</span><b>${esc(t.title || "—")}</b></div>
        <div><span>艺术家</span><b>${esc(t.artist || "—")}</b></div>
        <div><span>专辑艺术家</span><b>${esc(t.album_artist || "—")}</b></div>
        <div><span>专辑</span><b>${esc(t.album || "—")}</b></div>
        <div><span>年份</span><b>${esc(t.year || "—")}</b></div>
        <div><span>音轨号</span><b>${t.track_num != null ? esc(String(t.track_num)) : "—"}</b></div>
        <div><span>碟号</span><b>${t.disc_num != null ? esc(String(t.disc_num)) : "—"}</b></div>
        <div><span>时长</span><b>${fmtDuration(t.duration)}</b></div>
      </div>

      ${coverPanel(t)}

      <div class="section-title">文件</div>
      <div class="kv-grid">
        <div><span>格式</span><b>${fmtFormat(t.ext)} · ${fmtBitrate(t.bitrate)}</b></div>
        <div><span>采样率</span><b>${fmtSampleRate(t.sample_rate)}</b></div>
        <div><span>体积</span><b>${fmtBytes(t.size || 0)}</b></div>
        <div><span>加入时间</span><b>${fmtTime(t.ctime)}</b></div>
        <div><span>文件修改</span><b>${fmtTime(t.mtime)}</b></div>
        <div><span>上次扫描</span><b>${fmtTime(t.scanned_at)}</b></div>
      </div>
      <div class="path" title="${esc(t.path || "")}">${esc(t.relative_path || t.path || "")}</div>

      ${lyricsPanel(t)}`;
  }

  let activeDetail = null;

  async function openTrackDetail(trackId, opts) {
    const options = opts || {};
    const asSub = !!options.sub;
    activeDetail = { id: Number(trackId), sub: asSub };
    const bodySel = asSub ? "#drawer2-body" : "#drawer-body";
    const open = asSub ? openSubDrawer : openDrawer;
    const close = asSub ? closeSubDrawer : closeDrawer;
    open("单曲详情", "正在读取…", `<div class="loading"><span class="spinner"></span>加载中…</div>`, "");
    let t;
    try {
      t = await api(`/api/tracks/${trackId}`);
    } catch (err) {
      $(bodySel).innerHTML = `<div class="empty">${icon("alert")}<div>${esc(err.message)}</div></div>`;
      return;
    }
    $(asSub ? "#drawer2-title" : "#drawer-title").textContent = t.title || t.filename || "单曲详情";
    $(asSub ? "#drawer2-sub" : "#drawer-sub").textContent =
      `${t.artist || "未知艺术家"}${t.album ? " · " + t.album : ""}`;
    $(bodySel).innerHTML = detailHtml(t);

    const footSel = asSub ? "#drawer2-foot" : "#drawer-foot";
    $(footSel).innerHTML = `
      <button class="btn ghost" data-act="close">关闭</button>
      <button class="btn ghost" data-act="copy">${icon("link")}复制路径</button>
      ${t.album_id && !asSub ? `<button class="btn ghost" data-act="album">查看所属专辑</button>` : ""}
      <button class="btn primary" data-act="manual">${icon("scrape")}手动刮削</button>`;
    $(footSel).querySelector("[data-act='close']").addEventListener("click", close);
    $(footSel).querySelector("[data-act='copy']").addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText(t.path || "");
        toast("路径已复制", "ok");
      } catch (err) {
        toast("复制失败，请手动选中路径", "warn");
      }
    });
    const albumBtn = $(footSel).querySelector("[data-act='album']");
    if (albumBtn) {
      albumBtn.addEventListener("click", () => {
        if (window.Views.library && window.Views.library.openAlbum) {
          window.Views.library.openAlbum(t.album_id, t.id);
        }
      });
    }
    $(footSel).querySelector("[data-act='manual']").addEventListener("click", () => {
      window.TT.openManualScrape(t.id);
    });
  }

  window.TT.openTrackDetail = openTrackDetail;

  // 手动刮削写入后，如果详情正开着同一条，就重新拉一遍，别停在旧数据上
  document.addEventListener("tt:track-updated", (event) => {
    if (!activeDetail || Number((event.detail || {}).id) !== activeDetail.id) return;
    const open = activeDetail.sub ? $("#drawer2") : $("#drawer");
    if (open && !open.hidden) openTrackDetail(activeDetail.id, { sub: activeDetail.sub });
  });
})();