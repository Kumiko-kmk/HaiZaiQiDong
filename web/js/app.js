/** Main UI controller — talks to Python via pywebview.api */

const api = () => window.pywebview && window.pywebview.api;
const THEMES = new Set(["ironclad", "silent", "regent", "necrobinder", "defect"]);

let wheelMenu = null;
let toastTimer = null;
let canvasEditor = null;
let currentState = null;
let manageMode = null;
let libraryRevision = -1;
let historyRevision = -1;
let confirming = false;
let canvasBusy = false;

function applyTheme(theme) {
  const selected = THEMES.has(theme) ? theme : "ironclad";
  document.documentElement.dataset.theme = selected;
  document.querySelectorAll(".theme-dot").forEach((dot) => {
    dot.setAttribute("aria-pressed", String(dot.dataset.themeValue === selected));
  });
}

function restoreTheme(color) {
  const style = getComputedStyle(document.documentElement);
  const theme = [...THEMES].find((name) =>
    style.getPropertyValue("--theme-" + name).trim().toUpperCase() === color
  );
  applyTheme(theme);
}

function showToast(message) {
  if (!message) return;
  const el = document.getElementById("toast");
  el.textContent = message;
  el.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => {
    el.hidden = true;
  }, 2800);
}

function showPage(pageId) {
  document.querySelectorAll(".page").forEach((page) => {
    page.classList.toggle("page--active", page.id === `page-${pageId}`);
  });
  document.querySelectorAll(".nav-btn").forEach((btn) => {
    const active = btn.dataset.page === pageId;
    btn.classList.toggle("active", active);
    if (active) btn.setAttribute("aria-current", "page");
    else btn.removeAttribute("aria-current");
  });
  document.getElementById("toast").hidden = true;
  if (pageId === "canvas" && canvasEditor) {
    // Measure immediately so the first pointer event on a just-revealed
    // canvas cannot be mapped with the previous window's dimensions.
    canvasEditor.resize();
  }
}

function renderHistory(history) {
  const list = document.getElementById("history-list");
  list.innerHTML = "";
  if (!history.length) {
    list.innerHTML = '<li class="history-item history-item--empty pywebview-drag-region"><span>暂无记录</span></li>';
    return;
  }
  for (const entry of history) {
    const li = document.createElement("li");
    li.className = "history-item pywebview-drag-region";
    const eventCount = Number.isFinite(Number(entry.eventCount)) ? Number(entry.eventCount) : 0;
    const drawButton = entry.drawButton === "left" ? "左键" : "右键";
    const failureDetail = entry.message ? ` · ${entry.message}` : "";
    const exactTime = entry.timestamp
      ? String(entry.timestamp).replace("T", " ")
      : entry.time;
    li.title = `${entry.presetName} · ${entry.status} · ${exactTime}` +
      ` · 缩放 ${entry.scale}x · ${drawButton}` +
      ` · ${entry.durationSec}s · ${eventCount} 个事件${failureDetail}`;
    li.innerHTML = `
      <strong class="history-name">${escapeHtml(entry.presetName)}</strong>
      <span class="history-status" title="${escapeHtml(entry.message || entry.status)}">${escapeHtml(entry.status)}</span>
      <span class="history-detail">${escapeHtml(entry.time)}</span>
      <span class="history-detail" title="缩放">${entry.scale}×</span>
      <span class="history-detail history-draw-button">${drawButton}</span>
      <span class="history-detail" title="耗时">${entry.durationSec}s</span>
      <span class="history-detail history-events" title="输入事件数">${eventCount}点</span>
    `;
    list.appendChild(li);
  }
}

function escapeHtml(text) {
  return String(text)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function customPresets() {
  return (currentState?.presets || []).filter((preset) => preset.isCustom);
}

function renderManagedPresets() {
  const list = document.getElementById("manage-preset-list");
  if (!list) return;
  const presets = customPresets();
  if (!presets.length) {
    list.innerHTML = '<p class="manage-preset-empty">暂无自定义预设</p>';
    return;
  }

  list.innerHTML = presets.map((preset) => {
    const id = escapeHtml(preset.id);
    const name = escapeHtml(preset.name);
    const preview = preset.previewUrl
      ? `<img class="managed-preset__preview" src="${escapeHtml(preset.previewUrl)}" alt="" />`
      : `<span class="managed-preset__preview" aria-hidden="true">${window.PresetPreview.buildPreviewSvg(preset.strokes, 32)}</span>`;
    if (manageMode && manageMode.id === preset.id && manageMode.type === "rename") {
      return `
        <div class="managed-preset" data-preset-id="${id}">
          ${preview}
          <input class="managed-preset__input" type="text" maxlength="40" value="${name}" aria-label="新预设名称" />
          <div class="managed-preset__actions">
            <button class="managed-preset__button" type="button" data-manage-action="rename-cancel">取消</button>
            <button class="managed-preset__button" type="button" data-manage-action="rename-save">保存</button>
          </div>
        </div>`;
    }
    if (manageMode && manageMode.id === preset.id && manageMode.type === "delete") {
      return `
        <div class="managed-preset" data-preset-id="${id}">
          ${preview}
          <span class="managed-preset__confirm" title="${name}">确定删除「${name}」？</span>
          <div class="managed-preset__actions">
            <button class="managed-preset__button" type="button" data-manage-action="delete-cancel">取消</button>
            <button class="managed-preset__button managed-preset__button--danger" type="button" data-manage-action="delete-confirm">删除</button>
          </div>
        </div>`;
    }
    return `
      <div class="managed-preset" data-preset-id="${id}">
        ${preview}
        <span class="managed-preset__name" title="${name}">${name}</span>
        <div class="managed-preset__actions">
          <button class="managed-preset__button" type="button" data-manage-action="edit">更改</button>
          <button class="managed-preset__button" type="button" data-manage-action="rename-start">重命名</button>
          <button class="managed-preset__button" type="button" data-manage-action="export" title="导出 JSON 文件">导出</button>
          <button class="managed-preset__button managed-preset__button--danger" type="button" data-manage-action="delete-start">删除</button>
        </div>
      </div>`;
  }).join("");
}

async function callApi(method, ...args) {
  const bridge = api();
  if (!bridge || typeof bridge[method] !== "function") return null;
  return bridge[method](...args);
}

function renderSession() {
  if (!currentState || !wheelMenu) return;
  const state = currentState;
  const idle = state.appState === "idle" && !confirming;
  const card = wheelMenu.selectedCard;
  const preview = document.getElementById("btn-preview");
  const stop = document.getElementById("btn-stop");
  const search = document.getElementById("btn-search");
  const title = document.getElementById("selection-name");
  const hint = document.getElementById("scale-hint");
  const { zoom, rotationDeg } = state.transform;
  preview.hidden = !idle;
  preview.disabled = !card;
  preview.setAttribute("aria-label", card ? "预览「" + card.name + "」" : "预览");
  search.hidden = !idle;
  search.disabled = !card;
  stop.hidden = idle;
  stop.disabled = confirming || state.appState === "terminating";
  wheelMenu.setEnabled(idle && !!card);
  document.querySelectorAll(".nav-btn").forEach((button) => {
    button.disabled = !idle || canvasBusy;
  });
  document.getElementById("btn-manage-presets").disabled = !idle || canvasBusy;
  document.getElementById("btn-canvas-upload-svg").disabled = !idle || canvasBusy;
  document.getElementById("topmost-switch").checked = state.topmost;
  for (const input of document.querySelectorAll('input[name="draw-button"]')) {
    input.checked = input.value === state.drawButton;
  }

  if (confirming && state.appState === "idle") {
    title.textContent = "正在打开预览…";
    hint.textContent = "";
  } else if (state.appState === "ready") {
    title.textContent = `预览 · ${Math.round(zoom * 100)}% · ${rotationDeg}° · 窗口外左键落笔`;
    hint.textContent = "W/S 缩放 · A/D 旋转 · 右键或 Esc 取消";
  } else if (state.appState === "drawing" || state.appState === "terminating") {
    const action = state.appState === "drawing" ? "正在绘制" : "正在停止";
    title.textContent = `${action} · ${state.strokeIndex} / ${state.strokeCount} 笔`;
    hint.textContent = "右键或 Esc 取消";
  } else {
    title.textContent = card ? card.name : "暂无可用预设";
    title.title = title.textContent;
    hint.textContent = card ? "滚轮或 ↑ ↓ 选图 · 单击卡片或回车预览" : "前往画布创建或导入预设";
  }
}

// The native bridge can return requests and push notifications out of order.
// Session updates intentionally omit the library and, usually, history.
window.app = {
  onStateUpdate(update) {
    if (!update) return;
    const { presets, history, ...session } = update;
    const latest = !currentState || update.revision > currentState.revision;
    if (latest) {
      if (session.previewColor !== currentState?.previewColor) restoreTheme(session.previewColor);
      currentState = { ...currentState, ...session };
    }
    if (history && update.revision > historyRevision) {
      historyRevision = update.revision;
      renderHistory(history);
    }
    if (presets && update.revision > libraryRevision) {
      libraryRevision = update.revision;
      currentState.presets = presets;
      if (wheelMenu) wheelMenu.setPresets(presets);
      if (update.deletedPresetId) canvasEditor?.forgetPreset(update.deletedPresetId);
      if (document.getElementById("manage-presets-dialog").open && !manageMode) {
        renderManagedPresets();
      }
    }
    if (!wheelMenu) return;
    if (currentState.selectedPresetId && (presets || currentState.appState !== "idle")) {
      wheelMenu.bringToFront(currentState.selectedPresetId);
    }
    renderSession();
    if (latest && update.message && !document.querySelector("dialog[open]")) {
      showToast(update.message);
    }
  },
};

async function updateFromApi(method, ...args) {
  try {
    const state = await callApi(method, ...args);
    if (!state) throw new Error("无法连接程序，请重新启动。");
    window.app.onStateUpdate(state);
  } catch (error) {
    showToast(error.message || "操作失败，请重试。");
    renderSession();
  }
}

async function previewCard(id) {
  if (!id || confirming || !wheelMenu.enabled) return;
  confirming = true;
  document.getElementById("toast").hidden = true;
  renderSession();
  try {
    await updateFromApi("confirm_card", id);
  } finally {
    confirming = false;
    renderSession();
  }
}

function initDrawControls() {
  // Keep the immediate wheel selection local. The exact selected id is
  // submitted on confirmation, including when a spring is still settling.
  wheelMenu = new window.WheelCardMenu(document.getElementById("wheel-root"), {
    onTopChanged: selectCard,
    onConfirm: previewCard,
  });
  function selectCard(id) {
    if (currentState) currentState.selectedPresetId = id;
    renderSession();
    // The service remembers the selection when returning from other pages.
    callApi("select_preset", id).catch(() => showToast("无法切换预设。"));
  }
  if (currentState?.presets) {
    wheelMenu.setPresets(currentState.presets);
    wheelMenu.bringToFront(currentState.selectedPresetId);
    renderSession();
  }

  const search = new window.PresetSearch(() => wheelMenu.cards, (card) => {
    wheelMenu.bringToFront(card.id);
    selectCard(card.id);
    wheelMenu.stage.focus({ preventScroll: true });
  });
  const searchButton = document.getElementById("btn-search");
  searchButton.addEventListener("click", () => search.open());
  document.getElementById("btn-preview").addEventListener("click", () => {
    previewCard(wheelMenu.selectedCard?.id);
  });
  document.getElementById("btn-stop").addEventListener("click", () => updateFromApi("cancel_action"));
  document.addEventListener("keydown", (event) => {
    if (event.isComposing || document.querySelector("dialog[open]")) return;
    if (event.ctrlKey && event.key.toLowerCase() === "f" &&
        document.getElementById("page-draw").classList.contains("page--active")) {
      event.preventDefault();
      if (wheelMenu.enabled) searchButton.click();
    }
  });
}

function initPresetManager(selectCanvasTool) {
  const manageDialog = document.getElementById("manage-presets-dialog");
  const manageList = document.getElementById("manage-preset-list");
  const message = document.getElementById("manage-message");
  let busy = false;

  function feedback(text = "", failed = false) {
    message.hidden = !text;
    message.textContent = text;
    message.classList.toggle("manage-message--error", failed);
  }

  async function runOperation(operation) {
    if (busy) return;
    busy = true;
    feedback();
    manageDialog.setAttribute("aria-busy", "true");
    try {
      await operation();
    } catch (error) {
      feedback(error.message || "预设操作失败，请重试。", true);
    } finally {
      busy = false;
      manageDialog.removeAttribute("aria-busy");
    }
  }

  document.getElementById("btn-manage-presets").addEventListener("click", () => {
    manageMode = null;
    feedback();
    renderManagedPresets();
    manageDialog.showModal();
  });
  document.getElementById("btn-manage-close").addEventListener("click", () => {
    if (!busy) manageDialog.close();
  });
  manageDialog.addEventListener("cancel", (event) => {
    if (busy) event.preventDefault();
  });
  manageDialog.addEventListener("close", () => { manageMode = null; });
  manageList.addEventListener("keydown", (event) => {
    if (event.isComposing || !event.target.matches(".managed-preset__input")) return;
    if (event.key === "Enter") {
      event.preventDefault();
      manageList.querySelector('[data-manage-action="rename-save"]').click();
    } else if (event.key === "Escape") {
      event.preventDefault();
      manageList.querySelector('[data-manage-action="rename-cancel"]').click();
    }
  });
  document.getElementById("btn-import-json").addEventListener("click", () => {
    runOperation(async () => {
      const state = await callApi("import_preset");
      if (state?.importedPresetId) {
        manageDialog.close();
        showPage("draw");
        window.app.onStateUpdate(state);
      } else if (state?.message) {
        feedback(state.message, true);
      }
    });
  });
  manageList.addEventListener("click", (event) => {
    const button = event.target.closest("[data-manage-action]");
    const row = event.target.closest("[data-preset-id]");
    if (!button || !row || busy) return;
    const presetId = row.dataset.presetId;
    const action = button.dataset.manageAction;
    feedback();
    if (action === "export") {
      runOperation(async () => {
        const result = await callApi("export_preset", presetId);
        if (result?.status !== "cancelled") {
          feedback(result?.message || "导出失败，请重试。", result?.status !== "exported");
        }
      });
      return;
    }
    if (action === "edit") {
      if (canvasEditor.hasDraft() && !window.confirm("编辑预设将替换画布上的草稿和撤销记录，继续吗？")) return;
      runOperation(async () => {
        const result = await callApi("load_custom_preset_for_edit", presetId);
        if (result?.status !== "loaded") {
          feedback(result?.message || "无法载入该预设。", true);
          return;
        }
        canvasEditor.loadPresetStrokes(result.strokes, result.suggestedName, true, result.presetId);
        selectCanvasTool("draw");
        manageDialog.close();
        showToast(result.message);
      });
      return;
    }
    if (action.endsWith("-start") || action.endsWith("-cancel")) {
      manageMode = action.endsWith("-start") ? { id: presetId, type: action.split("-")[0] } : null;
      renderManagedPresets();
      const input = manageList.querySelector(".managed-preset__input");
      if (input) {
        input.focus();
        input.select();
      }
      return;
    }
    runOperation(async () => {
      let state;
      if (action === "rename-save") {
        const input = row.querySelector(".managed-preset__input");
        const name = input.value.trim();
        if (!name) {
          feedback("预设名称不能为空。", true);
          input.focus();
          return;
        }
        state = await callApi("rename_custom_preset", presetId, name);
      } else if (action === "delete-confirm") {
        state = await callApi("delete_custom_preset", presetId);
      }
      if (state?.renamedPresetId || state?.deletedPresetId) {
        manageMode = null;
        window.app.onStateUpdate(state);
        feedback(state.message);
      } else {
        feedback(state?.message || "操作失败，请重试。", true);
      }
    });
  });
}

function initSaveDialog(selectCanvasTool) {
  const saveDialog = document.getElementById("save-preset-dialog");
  const saveForm = document.getElementById("save-preset-form");
  const nameInput = document.getElementById("preset-name-input");
  const nameError = document.getElementById("preset-name-error");
  const saveConfirm = document.getElementById("btn-save-confirm");
  const saveCopy = document.getElementById("btn-save-copy");
  const saveTitle = document.getElementById("save-preset-title");
  let editing = null;

  const showNameError = (message) => {
    nameError.textContent = message || "";
    nameError.hidden = !message;
    nameInput.setAttribute("aria-invalid", String(!!message));
  };

  document.getElementById("btn-canvas-save").addEventListener("click", () => {
    if (!canvasEditor.hasDrawing()) return;
    editing = customPresets().find((preset) => preset.id === canvasEditor.editingPresetId);
    nameInput.value = editing ? editing.name : canvasEditor.suggestedName || "";
    saveTitle.textContent = editing ? "编辑「" + editing.name + "」" : "保存自定义预设";
    saveTitle.title = saveTitle.textContent;
    saveCopy.hidden = !editing;
    saveConfirm.textContent = editing ? "保存更改" : "保存";
    showNameError("");
    saveDialog.showModal();
    nameInput.focus();
    nameInput.select();
  });

  document.getElementById("btn-save-cancel").addEventListener("click", () => {
    if (!saveConfirm.disabled) saveDialog.close();
  });
  saveDialog.addEventListener("cancel", (event) => {
    if (saveConfirm.disabled) event.preventDefault();
  });
  nameInput.addEventListener("input", () => showNameError(""));
  saveForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (saveConfirm.disabled) return;
    const name = nameInput.value.trim();
    if (!name) {
      showNameError("请输入预设名称。");
      nameInput.focus();
      return;
    }
    const editingPresetId = event.submitter === saveCopy ? null : editing?.id;
    saveConfirm.disabled = saveCopy.disabled = nameInput.disabled = true;
    saveConfirm.textContent = "保存中…";
    try {
      const payload = canvasEditor.buildPayload(name);
      const state = editingPresetId
        ? await callApi("update_canvas_preset", editingPresetId, payload)
        : await callApi("save_canvas_preset", payload);
      const saved = editingPresetId ? state?.updatedPresetId : state?.savedPresetId;
      if (saved) {
        canvasEditor.reset();
        selectCanvasTool("draw");
        saveDialog.close();
        showPage("draw");
        window.app.onStateUpdate(state);
      } else {
        showNameError(state?.message || "保存失败，请重试。");
      }
    } catch (error) {
      showNameError(error.message || "保存失败，请重试。");
    } finally {
      saveConfirm.disabled = saveCopy.disabled = nameInput.disabled = false;
      saveConfirm.textContent = editing ? "保存更改" : "保存";
    }
  });
}

function initUi() {
  canvasEditor = new window.CanvasPresetEditor(document.getElementById("sketch-canvas"), showToast);
  initDrawControls();

  document.getElementById("nav").addEventListener("click", (e) => {
    const btn = e.target.closest(".nav-btn");
    if (!btn) return;
    showPage(btn.dataset.page);
  });

  const canvasToolButtons = [
    document.getElementById("btn-canvas-pencil"),
    document.getElementById("btn-canvas-eraser"),
  ];
  const selectCanvasTool = (tool) => {
    canvasEditor.setTool(tool);
    for (const button of canvasToolButtons) {
      const isActive = button.dataset.canvasTool === tool;
      button.classList.toggle("canvas-tool-button--active", isActive);
      button.setAttribute("aria-pressed", String(isActive));
    }
  };
  for (const button of canvasToolButtons) {
    button.addEventListener("click", () => selectCanvasTool(button.dataset.canvasTool));
  }
  selectCanvasTool("draw");

  const undoCanvasButton = document.getElementById("btn-canvas-undo");
  const redoCanvasButton = document.getElementById("btn-canvas-redo");
  let draftRevision = Date.now() * 1000;
  let reportedDraft = false;
  canvasEditor.setHistoryChangeListener(({ canUndo, canRedo }) => {
    const present = canvasEditor.hasDraft();
    if (present !== reportedDraft) {
      reportedDraft = present;
      const revision = ++draftRevision;
      callApi("set_canvas_draft", present, revision).catch(() => {
        if (revision === draftRevision) reportedDraft = null;
      });
    }
    undoCanvasButton.disabled = !canUndo;
    redoCanvasButton.disabled = !canRedo;
    const save = document.getElementById("btn-canvas-save");
    save.textContent = canvasEditor.editingPresetId ? "保存更改" : "保存预设";
    save.disabled = !canvasEditor.hasDrawing();
    document.getElementById("btn-canvas-clear").disabled =
      !canvasEditor.hasDrawing() && !canvasEditor.editingPresetId;
  });
  undoCanvasButton.addEventListener("click", () => canvasEditor.undo());
  redoCanvasButton.addEventListener("click", () => canvasEditor.redo());

  document.getElementById("btn-canvas-clear").addEventListener("click", () => {
    canvasEditor.clear();
  });

  const uploadSvgButton = document.getElementById("btn-canvas-upload-svg");
  uploadSvgButton.addEventListener("click", async () => {
    if (canvasEditor.hasDraft() && !window.confirm("导入 SVG 会替换画布内容并清除重做记录，继续吗？")) {
      return;
    }
    canvasBusy = true;
    renderSession();
    document.querySelector(".canvas-workspace").inert = true;
    document.getElementById("btn-canvas-save").inert = true;
    uploadSvgButton.textContent = "载入中…";
    try {
      const result = await callApi("load_svg_to_canvas");
      if (!result || result.status === "cancelled") return;
      if (result.status !== "loaded") {
        showToast(result.message || "SVG 加载失败，请重试。");
        return;
      }
      canvasEditor.loadPresetStrokes(result.strokes, result.suggestedName);
      selectCanvasTool("draw");
      showToast(result.message || "SVG 已载入画布。");
    } catch (error) {
      showToast(error.message || "SVG 加载失败，请重试。");
    } finally {
      canvasBusy = false;
      uploadSvgButton.textContent = "导入 SVG";
      document.querySelector(".canvas-workspace").inert = false;
      document.getElementById("btn-canvas-save").inert = false;
      renderSession();
    }
  });

  initPresetManager(selectCanvasTool);
  initSaveDialog(selectCanvasTool);

  document.addEventListener("keydown", (event) => {
    if (canvasBusy || event.isComposing || event.altKey || event.metaKey ||
        !document.getElementById("page-canvas").classList.contains("page--active") ||
        document.querySelector("dialog[open]") || event.target.closest("input, textarea")) return;
    const key = event.key.toLowerCase();
    if (event.ctrlKey) {
      if (key === "z" && !event.shiftKey) canvasEditor.undo();
      else if (key === "y" || (key === "z" && event.shiftKey)) canvasEditor.redo();
      else if (key === "s") document.getElementById("btn-canvas-save").click();
      else return;
    } else if (key === "b" || key === "e") {
      selectCanvasTool(key === "b" ? "draw" : "erase");
    } else return;
    event.preventDefault();
  });

  document.getElementById("btn-history-refresh").addEventListener("click", () => updateFromApi("get_state"));
  document.getElementById("topmost-switch").addEventListener("change", (e) => {
    updateFromApi("set_topmost", e.target.checked);
  });
  document.getElementById("draw-button-picker").addEventListener("change", (e) => {
    if (e.target.matches('input[name="draw-button"]')) updateFromApi("set_draw_button", e.target.value);
  });

  document.getElementById("theme-picker").addEventListener("click", (e) => {
    const dot = e.target.closest(".theme-dot");
    if (!dot) return;
    applyTheme(dot.dataset.themeValue);
    const accent = getComputedStyle(document.documentElement).getPropertyValue("--accent").trim();
    updateFromApi("set_preview_color", accent);
  });

  document.getElementById("btn-close").addEventListener("click", () => {
    callApi("close_window", canvasEditor.hasDraft(), ++draftRevision)
      .catch(() => showToast("无法关闭程序，请稍后重试。"));
  });

  const dailyJokeDialog = document.getElementById("daily-joke-dialog");
  document.getElementById("btn-daily-joke").addEventListener("click", () => {
    document.getElementById("daily-joke-text").textContent =
      window.DailyJoke.getToday();
    dailyJokeDialog.showModal();
  });

  document.getElementById("btn-daily-joke-close").addEventListener("click", () => {
    dailyJokeDialog.close();
  });

  document.getElementById("btn-about").addEventListener("click", () => {
    document.getElementById("about-dialog").showModal();
  });

  document.getElementById("btn-about-close").addEventListener("click", () => {
    document.getElementById("about-dialog").close();
  });
}

// The shell delivers the initial library once, after the API is ready. A
// second request here can return after a fast close has destroyed WebView2.
if (api()?.get_state) initUi();
else window.addEventListener("pywebviewready", initUi, { once: true });
