/**
 * Draw-page preset selector: stacked cards (left) + grouped thumbnail
 * navigation (right), driven by lightweight rAF springs. Public API is kept
 * compatible with app.js: constructor({ onTopChanged, onConfirm }), and the
 * methods setPresets / bringToFront / setEnabled plus the `cards` array.
 */

const WHEEL_STEP_PX = 100; // device pixels per selection step
const WHEEL_LINE_PX = 40; // Firefox and some mice report wheel deltas in lines
const WHEEL_IDLE_RESET_MS = 180; // discard only an incomplete step after scrolling stops

// Stage (card) layout, tuned for the small 480x297 window.
const CARD_STEP_X = 40; // horizontal spacing per index of distance (up-right stagger)
const CARD_STEP_Y = 30; // vertical spacing per index of distance
const FADE_INNER = 3; // |diff| fully visible below this
const FADE_OUTER = 5; // |diff| fully hidden beyond this

const OWNER_TAGS = new Set(["战士", "猎手", "储君", "骨妹", "鸡煲", "其他"]);


const CARD_HTML_ESCAPES = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };

function escapeCardHtml(text) {
  return String(text).replace(/[&<>"']/g, (ch) => CARD_HTML_ESCAPES[ch]);
}

function mod(value, n) {
  return ((value % n) + n) % n;
}

function ownerTagForPreset(tags) {
  const ownerTag = Array.isArray(tags) && tags.length > 0 ? String(tags[0]) : "";
  return OWNER_TAGS.has(ownerTag) ? ownerTag : "其他";
}

/** Signed circular distance, mapped into (-n/2, n/2]. */
function wrapDiff(value, n) {
  let d = value % n;
  if (d > n / 2) d -= n;
  else if (d < -n / 2) d += n;
  return d;
}

class Spring {
  constructor(value, { stiffness, damping, mass = 1 } = {}) {
    this.value = value;
    this.target = value;
    this.velocity = 0;
    this.stiffness = stiffness;
    this.damping = damping;
    this.mass = mass;
  }

  set(target) {
    this.target = target;
  }

  jump(value) {
    this.value = value;
    this.target = value;
    this.velocity = 0;
  }

  step(dt) {
    const x = this.value - this.target;
    const acc = (-this.stiffness * x - this.damping * this.velocity) / this.mass;
    this.velocity += acc * dt;
    this.value += this.velocity * dt;
    if (Math.abs(this.value - this.target) < 0.0008 && Math.abs(this.velocity) < 0.0008) {
      this.value = this.target;
      this.velocity = 0;
      return true;
    }
    return false;
  }
}

class WheelCardMenu {
  constructor(root, { onTopChanged, onConfirm } = {}) {
    this.root = root;
    this.onTopChanged = onTopChanged || (() => {});
    this.onConfirm = onConfirm || (() => {});

    this.cards = [];
    this.enabled = true;
    // Unbounded "virtual" index on an infinite circular strip; the real card
    // is `mod(targetIndex, cards.length)`. Keeps spring motion continuous
    // when the selection wraps past either end.
    this.targetIndex = 0;
    this._userInteracted = false;
    this.reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");

    this._scrollAccumulator = 0;
    this._wheelIdleTimeout = null;
    this._scrollTimeout = null;
    this._rafId = null;
    this._navResizeRaf = null;
    this._lastTime = 0;

    this.progress = new Spring(0, { stiffness: 250, damping: 28, mass: 1 });
    this.scrolling = new Spring(1, { stiffness: 300, damping: 25, mass: 1 });

    this._buildStructure();
    this._bindEvents();
  }

  _buildStructure() {
    this.root.classList.add("selector");

    this.stage = document.createElement("div");
    this.stage.className = "stage";
    this.stage.tabIndex = 0;
    this.stage.setAttribute("role", "group");
    this.stage.setAttribute("aria-label", "预设卡片，上下键切换，回车预览");

    this.menu = document.createElement("div");
    this.menu.className = "thumbnail-nav";
    this.menu.setAttribute("aria-label", "预设缩略导航");

    this.root.appendChild(this.stage);
    this.root.appendChild(this.menu);
  }

  _bindEvents() {
    this.root.addEventListener("wheel", (e) => this._onWheel(e), { passive: false });

    this.stage.addEventListener("click", (e) => {
      if (!this.enabled) return;
      const card = e.target.closest(".card3d");
      if (!card) return;
      const delta = this._deltaToCard(Number(card.dataset.index));
      if (delta === 0) {
        this.onConfirm(this.selectedCard.id);
      } else {
        this._setTarget(this.targetIndex + delta, false);
      }
    });

    this.menu.addEventListener("click", (e) => {
      if (!this.enabled) return;
      const item = e.target.closest("[data-preset-index]");
      if (!item) return;
      if (e.detail > 0) this.stage.focus({ preventScroll: true });
      const delta = this._deltaToCard(Number(item.dataset.presetIndex));
      if (delta !== 0) this._setTarget(this.targetIndex + delta, false);
    });

    document.addEventListener("keydown", (e) => {
      if (!this.enabled || this.cards.length === 0) return;
      if (e.isComposing || e.altKey || e.ctrlKey || e.metaKey ||
          document.querySelector("dialog[open]") || e.target.closest("input, textarea")) return;
      const page = this.root.closest(".page");
      if (page && !page.classList.contains("page--active")) return;
      if (e.key === "ArrowDown") {
        e.preventDefault();
        this.stage.focus({ preventScroll: true });
        this._setTarget(this.targetIndex + 1, false);
      } else if (e.key === "ArrowUp") {
        e.preventDefault();
        this.stage.focus({ preventScroll: true });
        this._setTarget(this.targetIndex - 1, false);
      } else if (e.key === "Enter" && !e.repeat && !e.target.closest("button")) {
        e.preventDefault();
        this.onConfirm(this.selectedCard.id);
      }
    });

    window.addEventListener("resize", () => {
      if (this.cards.length === 0 || this._navResizeRaf !== null) return;
      this._navResizeRaf = requestAnimationFrame(() => {
        this._navResizeRaf = null;
        this._syncNavigator(mod(this.targetIndex, this.cards.length), false);
      });
    });
  }

  /** Shortest signed step count from the current selection to a real card index. */
  _deltaToCard(cardIndex) {
    const n = this.cards.length;
    if (n === 0) return 0;
    return Math.round(wrapDiff(cardIndex - mod(this.targetIndex, n), n));
  }

  // --- public API (consumed by app.js) ---

  get selectedCard() {
    return this.cards.length ? this.cards[mod(this.targetIndex, this.cards.length)] : null;
  }

  setPresets(presets) {
    this.cards = presets.map((preset) => ({
      id: preset.id,
      name: preset.name,
      description: preset.description || "简笔画预设",
      tags: Array.isArray(preset.tags) ? preset.tags : [],
      ownerTag: ownerTagForPreset(preset.tags),
      isCustom: preset.isCustom,
      strokes: preset.strokes || [],
      // Optional card artwork; falls back to the stroke SVG preview.
      previewUrl: preset.previewUrl || "",
    }));
    // Re-anchor the virtual index onto the fresh list.
    const n = this.cards.length;
    this.targetIndex = n > 0 ? Math.min(mod(this.targetIndex, n), n - 1) : 0;
    this._render();
    this.progress.jump(this.targetIndex);
    this.scrolling.jump(1);
    clearTimeout(this._scrollTimeout);
    this._scrollAccumulator = 0;
    this._userInteracted = false;
    this._update();
    if (n > 0) this._syncNavigator(mod(this.targetIndex, n), false);
  }

  bringToFront(presetId) {
    const index = this.cards.findIndex((c) => c.id === presetId);
    if (index < 0) return;
    const delta = this._deltaToCard(index);
    if (delta === 0) {
      this._syncNavigator(index, false);
      return;
    }
    this.targetIndex += delta;
    if (this._userInteracted && !this.reducedMotion.matches) {
      this.progress.set(this.targetIndex);
    } else {
      this.progress.jump(this.targetIndex);
    }
    this._syncNavigator(index, this._userInteracted);
    this._wake();
  }

  setEnabled(enabled) {
    this.enabled = enabled;
    this.root.inert = !enabled;
    this.root.classList.toggle("selector--disabled", !enabled);
  }

  // --- interaction helpers ---

  _onWheel(e) {
    if (!this.enabled || this.cards.length < 2 || document.querySelector("dialog[open]")) return;
    e.preventDefault();

    let delta = Number(e.deltaY);
    if (!Number.isFinite(delta) || delta === 0) return;
    if (e.deltaMode === 0) {
      // Chromium converts device pixels to CSS pixels at non-default DPI.
      // Keep the fractional part for high-resolution wheels and trackpads.
      delta = Math.round(delta * (window.devicePixelRatio || 1) * 1000) / 1000;
    } else if (e.deltaMode === 1) {
      delta *= WHEEL_LINE_PX;
    } else if (e.deltaMode === 2) {
      delta *= Math.max(1, this.root.clientHeight);
    }

    // Do not let a partial step in the old direction make the first reverse
    // gesture feel sticky.
    if (
      this._scrollAccumulator !== 0 &&
      Math.sign(delta) !== Math.sign(this._scrollAccumulator)
    ) {
      this._scrollAccumulator = 0;
    }
    this._scrollAccumulator += delta;

    if (this._wheelIdleTimeout) clearTimeout(this._wheelIdleTimeout);
    this._wheelIdleTimeout = setTimeout(() => {
      this._scrollAccumulator = 0;
      this._wheelIdleTimeout = null;
    }, WHEEL_IDLE_RESET_MS);

    const steps = Math.trunc(this._scrollAccumulator / WHEEL_STEP_PX);
    if (steps === 0) return;

    // Preserve the fractional remainder and append every complete step to the
    // current animation target. Fast wheels and touchpads can therefore pass
    // through several cards without waiting for each spring to settle.
    this._scrollAccumulator -= steps * WHEEL_STEP_PX;
    this.stage.focus({ preventScroll: true });
    this._setTarget(this.targetIndex + steps, true);
  }

  _setTarget(virtualIndex, isWheel) {
    if (virtualIndex === this.targetIndex) return;
    const distance = Math.abs(virtualIndex - this.targetIndex);
    this._userInteracted = true;
    this.targetIndex = virtualIndex;
    clearTimeout(this._scrollTimeout);
    if (this.reducedMotion.matches) {
      this.progress.jump(virtualIndex);
      this.scrolling.jump(1);
    } else {
      this.progress.set(virtualIndex);
      this.scrolling.set(0);
      const settleMs = isWheel ? 140 : Math.min(360, 140 + distance * 22);
      this._scrollTimeout = setTimeout(() => {
        this.scrolling.set(1);
        this._wake();
      }, settleMs);
    }

    this._wake();
    const selectedIndex = mod(virtualIndex, this.cards.length);
    this._syncNavigator(selectedIndex, true);
    const card = this.cards[selectedIndex];
    if (card) this.onTopChanged(card.id);
  }

  // --- rendering ---

  _render() {
    this.stage.innerHTML = "";
    this.menu.innerHTML = "";
    this.cardEls = [];
    this.navLineEls = new Array(this.cards.length);
    this.navGroupEls = [];

    this.cards.forEach((card, index) => {
      this.stage.appendChild(this._createCard(card, index));
    });
    this._renderNavigator();
  }

  _createCard(card, index) {
    const el = document.createElement("div");
    el.className = "card3d";
    el.dataset.index = String(index);
    el.title = `${card.name} · ${card.description}`;
    const art = card.previewUrl
      ? `<img class="card3d__img" src="${escapeCardHtml(card.previewUrl)}" alt="" draggable="false" />`
      : window.PresetPreview.buildPreviewSvg(card.strokes, 64);
    el.innerHTML = `
      <div class="card3d__panel" aria-hidden="true">
        <div class="card3d__header">
          <span class="card3d__tick"></span>
          <span class="card3d__name">${escapeCardHtml(card.name)}</span>
          <span class="card3d__index">${String(index + 1).padStart(2, "0")}</span>
        </div>
        <div class="card3d__art">${art}</div>
      </div>
    `;
    if (card.previewUrl && !card.isCustom) {
      el.querySelector(".card3d__img").classList.add("card3d__img--artwork");
    }
    this.cardEls.push({ el });
    return el;
  }

  _renderNavigator() {
    const groups = [];
    const groupByOwner = new Map();
    this.cards.forEach((card, index) => {
      let group = groupByOwner.get(card.ownerTag);
      if (!group) {
        group = { ownerTag: card.ownerTag, entries: [] };
        groupByOwner.set(card.ownerTag, group);
        groups.push(group);
      }
      group.entries.push({ card, index });
    });

    groups.forEach((group) => {
      const section = document.createElement("section");
      section.className = "thumbnail-nav__group";
      section.dataset.owner = group.ownerTag;

      const header = document.createElement("button");
      header.type = "button";
      header.className = "thumbnail-nav__header";
      header.dataset.presetIndex = String(group.entries[0].index);
      header.setAttribute("aria-label", `跳转到${group.ownerTag}分类`);
      header.innerHTML = `
        <span class="thumbnail-nav__label">${escapeCardHtml(group.ownerTag)}</span>
        <span class="thumbnail-nav__dot" aria-hidden="true"></span>
      `;
      section.appendChild(header);

      const levels = document.createElement("div");
      levels.className = "thumbnail-nav__levels";
      group.entries.forEach(({ card, index }) => {
        const line = document.createElement("button");
        line.type = "button";
        line.className = "thumbnail-nav__line";
        line.dataset.presetIndex = String(index);
        line.setAttribute("aria-label", card.name);
        line.title = card.name;
        levels.appendChild(line);
        this.navLineEls[index] = line;
      });
      section.appendChild(levels);
      this.menu.appendChild(section);
      this.navGroupEls.push({ el: section, ownerTag: group.ownerTag, entries: group.entries });
    });
  }

  _syncNavigator(index, smooth) {
    if (!this.navLineEls || this.navLineEls.length === 0) return;
    const card = this.cards[index];
    this.navLineEls.forEach((line, lineIndex) => {
      if (!line) return;
      const active = lineIndex === index;
      line.classList.toggle("thumbnail-nav__line--active", active);
      if (active) line.setAttribute("aria-current", "true");
      else line.removeAttribute("aria-current");
    });
    this.navGroupEls.forEach(({ el, ownerTag, entries }) => {
      const selected = !!card && ownerTag === card.ownerTag;
      el.classList.toggle("thumbnail-nav__group--active", selected);
      // Keep every group in reach even with a large custom library.
      const position = entries.findIndex((entry) => entry.index === index);
      const start = Math.max(0, Math.min(position - 2, entries.length - 5));
      entries.forEach((entry, i) => {
        this.navLineEls[entry.index].hidden = !selected || i < start || i >= start + 5;
      });
    });

    const activeLine = this.navLineEls[index];
    if (!activeLine) return;
    requestAnimationFrame(() => {
      const navRect = this.menu.getBoundingClientRect();
      const lineRect = activeLine.getBoundingClientRect();
      const centeredTop = this.menu.scrollTop + lineRect.top - navRect.top -
        (this.menu.clientHeight - lineRect.height) / 2;
      const maxScrollTop = Math.max(0, this.menu.scrollHeight - this.menu.clientHeight);
      this.menu.scrollTo({
        top: Math.max(0, Math.min(centeredTop, maxScrollTop)),
        behavior: smooth && !this.reducedMotion.matches ? "smooth" : "auto",
      });
    });
  }

  _wake() {
    if (this._rafId !== null) return;
    this._lastTime = performance.now();
    this._rafId = requestAnimationFrame((t) => this._tick(t));
  }

  _tick(now) {
    let dt = (now - this._lastTime) / 1000;
    this._lastTime = now;
    if (dt > 1 / 30) dt = 1 / 30;

    const doneA = this.progress.step(dt);
    const doneB = this.scrolling.step(dt);
    this._update();

    if (doneA && doneB) {
      this._rafId = null;
    } else {
      this._rafId = requestAnimationFrame((t) => this._tick(t));
    }
  }

  _update() {
    if (!this.cardEls) return;
    const n = this.cardEls.length;
    if (n === 0) return;
    const p = this.progress.value;
    const s = this.scrolling.value;
    const half = n / 2;
    // The circular strip re-enters at |diff| = n/2; cards must be fully
    // faded out there so wrapping from one side to the other is invisible.
    const fadeOuter = Math.min(FADE_OUTER, half);
    const fadeInner = Math.min(FADE_INNER, Math.max(0.5, fadeOuter - 1));
    for (let i = 0; i < n; i += 1) {
      const { el } = this.cardEls[i];
      const diff = wrapDiff(i - p, n);
      const abs = Math.abs(diff);
      let opacity;
      if (abs <= fadeInner) opacity = 1;
      else if (abs >= fadeOuter) opacity = 0;
      else opacity = 1 - (abs - fadeInner) / (fadeOuter - fadeInner);

      if (opacity <= 0.001) {
        if (el.style.display !== "none") el.style.display = "none";
        continue;
      }
      if (el.style.display === "none") el.style.display = "";

      const closeness = Math.max(0, 1 - abs);
      const pop = closeness * s;
      // Selected card slides strictly horizontally to the right, out of the
      // stack; no vertical drift and no scaling during the pull.
      const x = diff * CARD_STEP_X;
      const y = diff * -CARD_STEP_Y;
      // Physical depth follows circular distance: cards in front (negative
      // diff, lower left) always cover cards behind. The pulled card keeps
      // its own depth — it slides out from underneath the cards in front of
      // it and over the cards behind it, like drawing a card from a deck.
      const z = Math.round(10000 - diff * 100);

      el.style.opacity = String(opacity);
      el.style.zIndex = String(z);
      el.style.transform =
        `translate(-50%, -50%) translate(calc(${x.toFixed(2)}px + ${(pop * 82).toFixed(2)}%), ${y.toFixed(2)}px)`;
      el.classList.toggle("card3d--active", pop > 0.5);
    }

  }
}

window.WheelCardMenu = WheelCardMenu;
