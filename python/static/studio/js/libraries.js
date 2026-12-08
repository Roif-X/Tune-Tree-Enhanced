/* 视图：音乐库（多库切换、统一管理、库外单文件处理） */
(function () {
  "use strict";
  const { $, esc, icon, api, toast, fmtNum, fmtBytes, fmtDuration } = window.TT;

  let data = { items: [], current_id: null, current_root: "" };
  let editingId = null;
  let editDraft = { name: "", path: "" };
  let addPath = "";

  function badge(text, tone) {
    return `<span class="tag ${tone || ""}">${esc(text)}</span>`;
  }

  function libraryRow(lib) {
    if (editingId === lib.id) {
      return `<div class="lib-row is-editing">
        <div class="lib-main">
          <input class="input" id="edit-name" value="${esc(editDraft.name)}" placeholder="音乐库名称">
          <div class="path-pick">
            <div class="path-value ${editDraft.path ? "" : "is-empty"}" id="edit-path">${esc(editDraft.path || "未选择目录")}</div>
            <button class="btn sm" data-lib-browse-edit="${lib.id}">${icon("folder")}浏览…</button>
          </div>
        </div>
        <div class="lib-actions">
          <button class="btn sm primary" data-lib-save="${lib.id}">保存</button>
          <button class="btn sm ghost" data-lib-cancel="${lib.id}">取消</button>
        </div>
      </div>`;
    }
    const tags = [];
    if (lib.is_current) tags.push(badge("当前使用", "ok"));
    if (lib.is_default) tags.push(badge("默认", "blue"));
    if (!lib.path_exists) tags.push(badge("目录不存在", "warn"));
    return `<div class="lib-row ${lib.is_current ? "is-current" : ""}">
      <div class="lib-main">
        <div class="lib-title"><strong>${esc(lib.name)}</strong>${tags.join("")}</div>
        <div class="lib-path" title="${esc(lib.path)}">${esc(lib.path || "（未设置路径）")}</div>
        <div class="lib-meta">${fmtNum(lib.albums)} 张专辑 · ${fmtNum(lib.tracks)} 首曲目</div>
      </div>
      <div class="lib-actions">
        ${lib.is_current
          ? `<button class="btn sm ghost" disabled>使用中</button>`
          : `<button class="btn sm" data-lib-switch="${lib.id}" ${lib.path_exists ? "" : "disabled title='目录不存在'"}>切换</button>`}
        <button class="btn sm ghost" data-lib-edit="${lib.id}">编辑</button>
        ${lib.is_default || lib.is_current ? "" : `<button class="icon-btn" data-lib-delete="${lib.id}" title="移除">${icon("trash")}</button>`}
      </div>
    </div>`;
  }

  /* 服务端目录浏览：只展示目录，确认后回填到「添加」或「编辑」的路径框 */
  let dirPickerEl = null;
  let dirPickerState = { path: "", parent: null, dirs: [], error: "" };
  let dirPickerTarget = null;

  function closeDirPicker() {
    if (dirPickerEl) dirPickerEl.remove();
    dirPickerEl = null;
    dirPickerTarget = null;
  }

  function dirPickerHtml() {
    const rows = [];
    if (dirPickerState.error) {
      rows.push(`<div class="picker-empty">${esc(dirPickerState.error)}</div>`);
    }
    if (dirPickerState.parent !== null && dirPickerState.path) {
      rows.push(`<div class="picker-row is-dir" data-dir-go="${esc(dirPickerState.parent || "")}">
        <span class="picker-name">.. 上一级</span></div>`);
    }
    dirPickerState.dirs.forEach((dir) => {
      rows.push(`<div class="picker-row is-dir" data-dir-go="${esc(dir.path)}">
        <span class="picker-name">${esc(dir.name)}</span><span class="muted">目录</span></div>`);
    });
    if (!dirPickerState.dirs.length && !dirPickerState.error) {
      rows.push(`<div class="picker-empty">这个目录下没有子目录</div>`);
    }
    return `
      <div class="picker-head">
        <strong>选择音乐库目录</strong>
        <button class="btn sm ghost" data-dir-close>关闭</button>
      </div>
      <div class="picker-path" title="${esc(dirPickerState.path || "选择磁盘")}">${esc(dirPickerState.path || "选择磁盘 / 挂载点")}</div>
      <div class="picker-list">${rows.join("")}</div>
      <div style="display:flex;justify-content:flex-end;align-items:center;gap:8px;padding-top:2px">
        <button class="btn sm primary" data-dir-choose ${dirPickerState.path ? "" : "disabled"}>选择此目录</button>
      </div>`;
  }

  function paintDirPicker() {
    if (!dirPickerEl) return;
    dirPickerEl.querySelector(".picker").innerHTML = dirPickerHtml();
  }

  async function dirPickerGo(path) {
    dirPickerState.error = "";
    try {
      const resp = await api("/api/studio/fs/list", { method: "POST", body: { path } });
      dirPickerState = {
        path: resp.path || "",
        parent: resp.parent,
        dirs: resp.dirs || [],
        error: "",
      };
    } catch (err) {
      dirPickerState = { path: "", parent: null, dirs: [], error: err.message };
    }
    paintDirPicker();
  }

  function chooseDir() {
    const target = dirPickerTarget;
    const path = dirPickerState.path;
    if (!path) return;
    if (target && target.type === "edit") {
      editDraft.path = path;
      const el = $("#edit-path");
      if (el) {
        el.textContent = path;
        el.classList.remove("is-empty");
      }
    } else {
      addPath = path;
      const el = $("#lib-path-chosen");
      if (el) {
        el.textContent = path;
        el.classList.remove("is-empty");
      }
    }
    closeDirPicker();
  }

  function openDirPicker(target, startPath) {
    closeDirPicker();
    dirPickerTarget = target;
    dirPickerEl = document.createElement("div");
    dirPickerEl.className = "picker-overlay";
    dirPickerEl.innerHTML = `<div class="picker">${dirPickerHtml()}</div>`;
    dirPickerEl.addEventListener("click", (event) => {
      if (event.target === dirPickerEl || event.target.closest("[data-dir-close]")) {
        closeDirPicker();
        return;
      }
      const go = event.target.closest("[data-dir-go]");
      if (go) {
        dirPickerGo(go.dataset.dirGo || "");
        return;
      }
      if (event.target.closest("[data-dir-choose]")) chooseDir();
    });
    document.body.appendChild(dirPickerEl);
    dirPickerGo((startPath || "").trim());
  }

  function body() {
    const current = data.items.find((i) => i.id === data.current_id);
    return `<div class="settings-stack" style="max-width:1080px">
      <section class="panel">
        <div class="panel-head">
          <div class="panel-title">${icon("library")}当前音乐库</div>
          <span class="panel-sub">扫描、刮削与刷洗都以当前库为范围</span>
        </div>
        <div class="panel-body">
          <div class="lib-current">
            <div>
              <div class="lib-title"><strong>${esc(current ? current.name : "未配置")}</strong>
                ${current ? (current.path_exists ? badge("目录可访问", "ok") : badge("目录不存在", "warn")) : badge("需要先添加", "warn")}
              </div>
              <div class="lib-path">${esc(data.current_root || "（未设置有效路径）")}</div>
              <div class="hint">切换音乐库后，「曲库预览」「元数据概况」会自动按新库统计；旧库的索引记录不会丢失。</div>
            </div>
            <div style="display:flex;gap:8px">
              <button class="btn" id="lib-scan">${icon("scan")}扫描当前库</button>
            </div>
          </div>
        </div>
      </section>

      <section class="panel">
        <div class="panel-head">
          <div class="panel-title">${icon("folder")}全部音乐库</div>
          <span class="panel-sub">${fmtNum(data.items.length)} 个库</span>
        </div>
        <div class="panel-body" style="padding-top:6px">
          ${data.items.length
            ? data.items.map(libraryRow).join("")
            : `<div class="muted" style="font-size:12px;padding:8px 0">还没有音乐库，先在下方添加一个音乐目录。</div>`}
        </div>
      </section>

      <section class="panel">
        <div class="panel-head">
          <div class="panel-title">${icon("plus")}添加音乐库</div>
          <span class="panel-sub">支持多个库并存，随时切换</span>
        </div>
        <div class="panel-body">
          <div class="form-row">
            <div><div class="label">名称</div></div>
            <input class="input" id="lib-name" placeholder="例如 主力曲库 / 移动硬盘">
          </div>
          <div class="form-row">
            <div><div class="label">目录</div></div>
            <div class="control path-pick">
              <div class="path-value ${addPath ? "" : "is-empty"}" id="lib-path-chosen">${esc(addPath || "未选择目录")}</div>
              <button class="btn sm" id="lib-browse">${icon("folder")}浏览…</button>
            </div>
          </div>
          <div style="display:flex;justify-content:flex-end;gap:8px;margin-top:6px">
            <label class="checkline" style="margin:0 12px 0 0;padding:0">
              <input type="checkbox" id="lib-activate" checked>
              <div><div class="label">添加后立即切换</div></div>
            </label>
            <button class="btn primary" id="lib-add">${icon("plus")}添加音乐库</button>
          </div>
        </div>
      </section>
    </div>`;
  }

  async function load(render) {
    const resp = await api("/api/studio/libraries");
    data = resp;
    if (render !== false) paint();
  }

  function paint() {
    const root = $("#view");
    root.innerHTML = body();
    bind(root);
  }

  function bind(root) {
    root.addEventListener("click", async (event) => {
      const switchBtn = event.target.closest("[data-lib-switch]");
      if (switchBtn) {
        const id = Number(switchBtn.dataset.libSwitch);
        try {
          await api(`/api/studio/libraries/${id}/switch`, { method: "POST" });
          window.TT.state.overview = null;
          toast("已切换音乐库", "ok");
          await load(false);
          paint();
        } catch (err) {
          toast(err.message, "error");
        }
        return;
      }

      const editBtn = event.target.closest("[data-lib-edit]");
      if (editBtn) {
        const lib = data.items.find((i) => i.id === Number(editBtn.dataset.libEdit));
        if (!lib) return;
        editingId = lib.id;
        editDraft = { name: lib.name, path: lib.path };
        paint();
        return;
      }

      if (event.target.closest("[data-lib-cancel]")) {
        editingId = null;
        paint();
        return;
      }

      const saveBtn = event.target.closest("[data-lib-save]");
      if (saveBtn) {
        const id = Number(saveBtn.dataset.libSave);
        try {
          await api(`/api/studio/libraries/${id}`, {
            method: "PATCH",
            body: { name: $("#edit-name").value.trim(), path: (editDraft.path || "").trim() },
          });
          editingId = null;
          toast("已保存音乐库设置", "ok");
          await load(false);
          paint();
        } catch (err) {
          toast(err.message, "error");
        }
        return;
      }

      const delBtn = event.target.closest("[data-lib-delete]");
      if (delBtn) {
        const lib = data.items.find((i) => i.id === Number(delBtn.dataset.libDelete));
        if (!lib) return;
        const ok = await window.TT.confirm(
          "移除音乐库",
          `将从索引中移除「${lib.name}」及其曲目记录（${fmtNum(lib.tracks)} 首）。磁盘上的音乐文件不会被删除。`,
          "移除"
        );
        if (!ok) return;
        try {
          await api(`/api/studio/libraries/${lib.id}`, { method: "DELETE" });
          toast("已移除该音乐库记录", "ok");
          await load(false);
          paint();
        } catch (err) {
          toast(err.message, "error");
        }
        return;
      }

      if (event.target.closest("#lib-browse")) {
        openDirPicker({ type: "add" }, addPath);
        return;
      }

      const browseEdit = event.target.closest("[data-lib-browse-edit]");
      if (browseEdit) {
        openDirPicker({ type: "edit" }, editDraft.path);
        return;
      }

      if (event.target.closest("#lib-add")) {
        const name = ($("#lib-name").value || "").trim();
        const path = (addPath || "").trim();
        const activate = $("#lib-activate").checked;
        if (!path) return toast("请先选择音乐库目录", "warn");
        try {
          const resp = await api("/api/studio/libraries", {
            method: "POST",
            body: { name, path, activate },
          });
          window.TT.state.overview = null;
          addPath = "";
          toast(resp.message || "已添加音乐库", "ok");
          await load(false);
          paint();
        } catch (err) {
          toast(err.message, "error");
        }
        return;
      }

      if (event.target.closest("#lib-scan")) {
        try {
          await api("/api/scan", { method: "POST" });
          if (window.App && window.App.scanStarted) window.App.scanStarted();
          toast("已开始扫描当前音乐库，进度在右上角", "ok");
        } catch (err) {
          toast(err.message, "error");
        }
        return;
      }

      });
  }

  async function render(root) {
    root.innerHTML = `<div class="loading"><span class="spinner"></span>正在读取音乐库…</div>`;
    try {
      await load(false);
      paint();
    } catch (err) {
      root.innerHTML = `<div class="empty">${icon("alert")}<div>${esc(err.message)}</div></div>`;
    }
  }

  window.Views = window.Views || {};
  window.Views.libraries = { render };
})();