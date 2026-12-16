(function () {
  "use strict";

  let currentState = null;
  let expandedId = null;
  let lastListSignature = "";
  const detailCache = new Map();
  const loadingIds = new Set();
  const submissionDrafts = new Map();

  function updateScale() {
    const w = Math.max(240, window.innerWidth || 340);
    const scale = Math.max(0.92, Math.min(1.85, w / 340));
    document.documentElement.style.setProperty("--s", scale.toFixed(4));
  }

  let scaleRaf = 0;
  function scheduleScale() {
    if (scaleRaf) return;
    scaleRaf = requestAnimationFrame(() => {
      scaleRaf = 0;
      updateScale();
    });
  }
  window.addEventListener("resize", scheduleScale);
  updateScale();

  function bindWindowChrome() {
    document.querySelectorAll("[data-edge]").forEach((el) => {
      el.addEventListener("mousedown", (e) => {
        if (e.button !== 0) return;
        e.preventDefault();
        e.stopPropagation();
        const edge = el.getAttribute("data-edge");
        if (window.pywebview && window.pywebview.api) {
          window.pywebview.api.start_resize(edge);
        }
      });
    });

    let isCompact = false;
    let compactFallbackTimer = null;

    function updateCompactButtonMeta(compact) {
      const compactBtn = document.getElementById("compact-btn");
      if (compactBtn) {
        const label = compact ? "展开看板（双击标题栏可切换）" : "收起为迷你条（双击标题栏可切换）";
        compactBtn.title = label;
        compactBtn.setAttribute("aria-label", compact ? "展开看板" : "收起为迷你条");
      }
    }

    function clearCountFlipStyles() {
      const compactSum = document.getElementById("compact-summary");
      const subCount = document.getElementById("subtitle-count");
      if (compactSum) {
        compactSum.style.transition = "";
        compactSum.style.transform = "";
        compactSum.style.opacity = "";
      }
      if (subCount) {
        subCount.style.transition = "";
        subCount.style.transform = "";
        subCount.style.opacity = "";
      }
    }

    function applyCompactUi(compact) {
      if (compactFallbackTimer) {
        clearTimeout(compactFallbackTimer);
        compactFallbackTimer = null;
      }
      clearCountFlipStyles();
      isCompact = !!compact;
      const shell = document.querySelector(".app-shell");
      if (shell) {
        shell.classList.remove("compact-leaving", "compact-entering", "compact-entering-active");
        shell.classList.toggle("compact", isCompact);
      }
      document.body.classList.toggle("compact", isCompact);
      updateCompactButtonMeta(isCompact);
    }

    window.__BOARD_COMPACT_DONE__ = function (compact) {
      applyCompactUi(!!compact);
    };

    function measureCompactHeightCss() {
      const hdr = document.getElementById("board-header");
      if (!hdr) return 52;
      const titleRow = hdr.querySelector(".title-row");
      const actions = document.getElementById("header-actions");
      const hdrRect = hdr.getBoundingClientRect();
      const rowRect = titleRow ? titleRow.getBoundingClientRect() : null;
      const actRect = actions ? actions.getBoundingClientRect() : null;
      const padTop = parseFloat(getComputedStyle(hdr).paddingTop) || 10;
      const topGap = rowRect ? Math.max(padTop, rowRect.top - hdrRect.top) : padTop;
      const bottomEdge = Math.max(
        rowRect ? rowRect.bottom : 0,
        actRect ? actRect.bottom : 0
      );
      if (bottomEdge > 0) {
        return Math.ceil(bottomEdge + topGap);
      }
      return 52;
    }

    async function toggleCompactMode() {
      const next = !isCompact;
      const compactTargetCssH = next ? measureCompactHeightCss() : null;
      isCompact = next;
      updateCompactButtonMeta(next);
      if (compactFallbackTimer) {
        clearTimeout(compactFallbackTimer);
        compactFallbackTimer = null;
      }

      const shell = document.querySelector(".app-shell");
      const subCount = document.getElementById("subtitle-count");
      const compactSum = document.getElementById("compact-summary");
      clearCountFlipStyles();

      if (next) {
        // Measure subtitle-count's starting rect on line 2 BEFORE collapsing
        const fromRect = subCount ? subCount.getBoundingClientRect() : null;
        if (shell) {
          shell.classList.remove("compact", "compact-entering", "compact-entering-active");
          shell.classList.add("compact-leaving");
        }
        document.body.classList.add("compact");

        if (compactSum && fromRect && fromRect.width > 0) {
          const slot = document.getElementById("title-meta-slot");
          const slotRect = slot ? slot.getBoundingClientRect() : compactSum.getBoundingClientRect();
          const targetLeft = slotRect.left;
          const targetCenterY = slotRect.top + slotRect.height / 2;
          const fromCenterY = fromRect.top + fromRect.height / 2;
          const dx = fromRect.left - targetLeft;
          const dy = fromCenterY - targetCenterY;

          compactSum.style.transition = "none";
          compactSum.style.transform = `translate3d(${dx}px, calc(-50% + ${dy}px), 0) scale(0.92)`;
          compactSum.style.opacity = "1";
          void compactSum.offsetWidth;
          compactSum.style.transition =
            "transform 0.21s cubic-bezier(0.22, 1, 0.36, 1), opacity 0.16s ease";
          compactSum.style.transform = "translate3d(0, -50%, 0) scale(1)";
        }
      } else {
        // Measure compact-summary's starting rect on line 1 BEFORE expanding
        const fromRect = compactSum ? compactSum.getBoundingClientRect() : null;
        document.body.classList.remove("compact");
        if (shell) {
          shell.classList.remove("compact", "compact-leaving");
          shell.classList.add("compact-entering");
        }

        if (subCount && fromRect && fromRect.width > 0) {
          const toRect = subCount.getBoundingClientRect();
          if (toRect.width > 0) {
            const dx = fromRect.left - toRect.left;
            const dy = fromRect.top + fromRect.height / 2 - (toRect.top + toRect.height / 2);
            subCount.style.transition = "none";
            subCount.style.transform = `translate3d(${dx}px, ${dy}px, 0) scale(1.08)`;
            subCount.style.opacity = "1";
            void subCount.offsetWidth;
            subCount.style.transition = "transform 0.21s cubic-bezier(0.22, 1, 0.36, 1)";
            subCount.style.transform = "translate3d(0, 0, 0) scale(1)";
          }
        }

        if (shell) {
          requestAnimationFrame(() => {
            requestAnimationFrame(() => {
              if (shell.classList.contains("compact-entering")) {
                shell.classList.add("compact-entering-active");
              }
            });
          });
        }
      }

      compactFallbackTimer = setTimeout(() => {
        applyCompactUi(isCompact);
      }, 280);

      try {
        const res = await window.pywebview?.api?.toggle_compact(compactTargetCssH);
        if (res && typeof res.compact === "boolean") {
          isCompact = res.compact;
          if (!res.animating) {
            applyCompactUi(res.compact);
          }
        }
      } catch (_e) {
        applyCompactUi(isCompact);
      }
    }

    function openCloseModal() {
      const backdrop = document.getElementById("close-modal-backdrop");
      if (backdrop) backdrop.classList.remove("hidden");
    }

    function dismissCloseModal() {
      const backdrop = document.getElementById("close-modal-backdrop");
      if (backdrop) backdrop.classList.add("hidden");
    }

    let updatePromptHandled = false;
    let activeUpdateInfo = null;

    function openUpdatePromptModal() {
      const backdrop = document.getElementById("update-prompt-backdrop");
      if (backdrop) backdrop.classList.remove("hidden");
    }

    function dismissUpdatePromptModal() {
      const backdrop = document.getElementById("update-prompt-backdrop");
      if (backdrop) backdrop.classList.add("hidden");
    }

    window.__BOARD_SYNC_UPDATE__ = function (state) {
      if (state.needUpdatePrompt && !updatePromptHandled) {
        openUpdatePromptModal();
      } else {
        dismissUpdatePromptModal();
      }
      const uBanner = document.getElementById("update-banner");
      const uText = document.getElementById("update-banner-text");
      if (state.availableUpdate && state.availableUpdate.version && state.availableUpdate.url) {
        activeUpdateInfo = state.availableUpdate;
        if (uText) uText.textContent = `发现新版本 ${state.availableUpdate.version}`;
        if (uBanner) uBanner.classList.remove("hidden");
      } else {
        activeUpdateInfo = null;
        if (uBanner) uBanner.classList.add("hidden");
      }
    };

    window.__BOARD_UI_COMPACT__ = applyCompactUi;

    const header = document.getElementById("board-header");
    header.addEventListener("mousedown", (e) => {
      if (e.button !== 0) return;
      if (e.target.closest("button, a, input")) return;
      e.preventDefault();
      if (e.detail >= 2) {
        toggleCompactMode();
        return;
      }
      if (window.pywebview && window.pywebview.api) {
        window.pywebview.api.start_drag();
      }
    });

    document.getElementById("pin-btn").addEventListener("click", () => {
      window.pywebview?.api?.toggle_pin();
    });
    document.getElementById("compact-btn").addEventListener("click", () => {
      toggleCompactMode();
    });
    document.getElementById("min-btn").addEventListener("click", () => {
      window.pywebview?.api?.minimize_board();
    });
    document.getElementById("close-btn").addEventListener("click", async () => {
      try {
        const res = await window.pywebview?.api?.request_close();
        if (res && res.action === "ask") {
          applyCompactUi(false);
          openCloseModal();
        }
      } catch (_e) {
        window.pywebview?.api?.hide_board();
      }
    });
    document.getElementById("close-modal-cancel").addEventListener("click", dismissCloseModal);
    document.getElementById("close-modal-backdrop").addEventListener("click", (e) => {
      if (e.target === e.currentTarget) dismissCloseModal();
    });
    document.getElementById("close-modal-tray").addEventListener("click", () => {
      const remember = !!document.getElementById("close-modal-remember")?.checked;
      dismissCloseModal();
      window.pywebview?.api?.confirm_close("tray", remember);
    });
    document.getElementById("close-modal-exit").addEventListener("click", () => {
      const remember = !!document.getElementById("close-modal-remember")?.checked;
      dismissCloseModal();
      window.pywebview?.api?.confirm_close("exit", remember);
    });
    document.getElementById("update-prompt-accept").addEventListener("click", () => {
      updatePromptHandled = true;
      dismissUpdatePromptModal();
      window.pywebview?.api?.set_update_preference(true);
    });
    document.getElementById("update-prompt-decline").addEventListener("click", () => {
      updatePromptHandled = true;
      dismissUpdatePromptModal();
      window.pywebview?.api?.set_update_preference(false);
    });
    document.getElementById("update-banner-btn").addEventListener("click", () => {
      if (activeUpdateInfo && activeUpdateInfo.url) {
        window.pywebview?.api?.open_url(activeUpdateInfo.url);
      }
    });
    document.getElementById("update-banner-close").addEventListener("click", () => {
      const ver = activeUpdateInfo?.version || "";
      const uBanner = document.getElementById("update-banner");
      if (uBanner) uBanner.classList.add("hidden");
      if (ver) window.pywebview?.api?.dismiss_update_banner(ver);
    });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape") {
        dismissCloseModal();
        dismissTodoModal();
      }
    });
    document.getElementById("banner-btn").addEventListener("click", () => {
      window.pywebview?.api?.open_ucloud();
    });
    document.getElementById("open-ucloud-btn").addEventListener("click", () => {
      window.pywebview?.api?.open_ucloud();
    });
    document.getElementById("refresh-btn").addEventListener("click", () => {
      window.pywebview?.api?.refresh_now();
    });
    document.getElementById("add-todo-btn").addEventListener("click", () => {
      openTodoModal(null);
    });
    document.getElementById("settings-btn").addEventListener("click", () => {
      window.pywebview?.api?.open_settings();
    });
    bindTodoModal();
  }

  let editingTodoId = null;
  const todoPicker = {
    hasDeadline: false,
    year: 0,
    month: 0, // 0-indexed
    day: 1,
    hour: 23,
    minute: 59,
    viewYear: 0,
    viewMonth: 0,
    panelMode: "none", // "none" | "cal" | "time"
  };

  const WEEKDAY_CN = ["周日", "周一", "周二", "周三", "周四", "周五", "周六"];

  function pad2(n) {
    return String(Math.max(0, Math.floor(Number(n) || 0))).padStart(2, "0");
  }

  function isSameDate(y1, m1, d1, y2, m2, d2) {
    return y1 === y2 && m1 === m2 && d1 === d2;
  }

  function getTodoDeadlineString() {
    if (!todoPicker.hasDeadline) return "";
    return `${todoPicker.year}-${pad2(todoPicker.month + 1)}-${pad2(todoPicker.day)}T${pad2(todoPicker.hour)}:${pad2(todoPicker.minute)}`;
  }

  function detectActiveDatePreset() {
    if (!todoPicker.hasDeadline) return "none";
    const now = new Date();
    const checks = [
      { key: "today", offset: 0 },
      { key: "tomorrow", offset: 1 },
      { key: "dayafter", offset: 2 },
    ];
    for (const c of checks) {
      const d = new Date(now.getFullYear(), now.getMonth(), now.getDate() + c.offset);
      if (isSameDate(todoPicker.year, todoPicker.month, todoPicker.day, d.getFullYear(), d.getMonth(), d.getDate())) {
        return c.key;
      }
    }
    return "custom";
  }

  const WHEEL_ITEM_H = 28;
  const wheelBuilt = { hour: false, min: false };

  function updateWheelVisuals(colEl) {
    if (!colEl) return;
    const center = colEl.scrollTop;
    const items = colEl.children;
    const activeIdx = Math.round(center / WHEEL_ITEM_H);
    for (let i = 0; i < items.length; i += 1) {
      const dist = (i * WHEEL_ITEM_H - center) / WHEEL_ITEM_H;
      const absD = Math.min(2.6, Math.abs(dist));
      const scale = Math.max(0.74, 1 - absD * 0.115);
      const opacity = Math.max(0.16, 1 - absD * 0.34);
      const rotX = Math.max(-40, Math.min(40, dist * -17));
      const el = items[i];
      el.style.transform = `rotateX(${rotX.toFixed(1)}deg) scale(${scale.toFixed(3)})`;
      el.style.opacity = opacity.toFixed(3);
      el.classList.toggle("selected", i === activeIdx);
    }
  }

  function scrollWheelTo(colEl, value, smooth = false) {
    if (!colEl) return;
    const targetTop = Math.max(0, Number(value) || 0) * WHEEL_ITEM_H;
    if (smooth) {
      colEl.scrollTo({ top: targetTop, behavior: "smooth" });
    } else {
      colEl.scrollTop = targetTop;
    }
    updateWheelVisuals(colEl);
  }

  function syncQuickTimeChips() {
    const timePanel = document.getElementById("todo-time-panel");
    const curTimeStr = `${pad2(todoPicker.hour)}:${pad2(todoPicker.minute)}`;
    timePanel?.querySelectorAll(".todo-time-chip").forEach((chip) => {
      chip.classList.toggle("active", chip.getAttribute("data-time") === curTimeStr);
    });
  }

  function ensureTimeWheelBuilt(colEl, key, count, inputEl) {
    if (!colEl || wheelBuilt[key]) return;
    wheelBuilt[key] = true;
    const frag = document.createDocumentFragment();
    for (let v = 0; v < count; v += 1) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "todo-wheel-item";
      btn.setAttribute("role", "option");
      btn.textContent = pad2(v);
      btn.addEventListener("click", () => {
        if (colEl._suppressClickUntil && performance.now() < colEl._suppressClickUntil) return;
        scrollWheelTo(colEl, v, true);
      });
      frag.appendChild(btn);
    }
    colEl.appendChild(frag);

    let rafId = 0;
    colEl.addEventListener("scroll", () => {
      if (rafId) return;
      rafId = requestAnimationFrame(() => {
        rafId = 0;
        updateWheelVisuals(colEl);
        const idx = Math.max(0, Math.min(count - 1, Math.round(colEl.scrollTop / WHEEL_ITEM_H)));
        if (todoPicker[key] !== idx) {
          todoPicker[key] = idx;
          if (inputEl && document.activeElement !== inputEl) {
            inputEl.value = pad2(idx);
          }
          syncQuickTimeChips();
        }
      });
    }, { passive: true });

    colEl.addEventListener("wheel", (e) => {
      e.preventDefault();
      const step = e.deltaY > 0 ? 1 : -1;
      const curIdx = Math.round(colEl.scrollTop / WHEEL_ITEM_H);
      const nextIdx = Math.max(0, Math.min(count - 1, curIdx + step));
      scrollWheelTo(colEl, nextIdx, true);
    }, { passive: false });

    let isDown = false, dragMoved = false, startY = 0, startTop = 0, lastY = 0, lastT = 0, vel = 0, ptrId = null, inertiaRaf = 0;
    const syncWheel = () => {
      updateWheelVisuals(colEl);
      const idx = Math.max(0, Math.min(count - 1, Math.round(colEl.scrollTop / WHEEL_ITEM_H)));
      if (todoPicker[key] !== idx) {
        todoPicker[key] = idx;
        if (inputEl && document.activeElement !== inputEl) inputEl.value = pad2(idx);
        syncQuickTimeChips();
      }
    };
    colEl.addEventListener("pointerdown", (e) => {
      if (e.button !== 0) return;
      if (inertiaRaf) { cancelAnimationFrame(inertiaRaf); inertiaRaf = 0; }
      isDown = true; dragMoved = false; startY = e.clientY; startTop = colEl.scrollTop;
      lastY = e.clientY; lastT = performance.now(); vel = 0; ptrId = e.pointerId;
    });
    colEl.addEventListener("pointermove", (e) => {
      if (!isDown || e.pointerId !== ptrId) return;
      const dy = e.clientY - startY;
      if (!dragMoved && Math.abs(dy) > 3) {
        dragMoved = true; colEl.classList.add("dragging");
        try { colEl.setPointerCapture(e.pointerId); } catch (_) {}
      }
      if (!dragMoved) return;
      colEl.scrollTop = Math.max(0, Math.min((count - 1) * WHEEL_ITEM_H, startTop - dy));
      syncWheel();
      const now = performance.now(), dt = now - lastT;
      if (dt > 0) { vel = vel * 0.45 + ((lastY - e.clientY) / dt) * 0.55; lastY = e.clientY; lastT = now; }
    });
    const finishDrag = (e) => {
      if (!isDown || (e && e.pointerId !== ptrId)) return;
      isDown = false; ptrId = null;
      if (!dragMoved) return;
      colEl._suppressClickUntil = performance.now() + 90;
      try { if (colEl.hasPointerCapture?.(e.pointerId)) colEl.releasePointerCapture(e.pointerId); } catch (_) {}
      const maxTop = (count - 1) * WHEEL_ITEM_H;
      const snap = () => {
        colEl.classList.remove("dragging");
        scrollWheelTo(colEl, Math.max(0, Math.min(count - 1, Math.round(colEl.scrollTop / WHEEL_ITEM_H))), true);
      };
      if (Math.abs(vel) > 0.14) {
        let prevT = performance.now();
        const step = (now) => {
          const dt = Math.min(32, Math.max(8, now - prevT)); prevT = now;
          const nextTop = colEl.scrollTop + vel * dt;
          if (nextTop <= 0 || nextTop >= maxTop) {
            colEl.scrollTop = Math.max(0, Math.min(maxTop, nextTop));
            syncWheel(); inertiaRaf = 0; snap(); return;
          }
          colEl.scrollTop = nextTop; syncWheel();
          vel *= Math.pow(0.92, dt / 16);
          if (Math.abs(vel) < 0.04) { inertiaRaf = 0; snap(); return; }
          inertiaRaf = requestAnimationFrame(step);
        };
        inertiaRaf = requestAnimationFrame(step);
      } else { snap(); }
    };
    colEl.addEventListener("pointerup", finishDrag);
    colEl.addEventListener("pointercancel", finishDrag);
  }

  function renderTodoPicker({ smoothWheel = false } = {}) {
    const seg = document.getElementById("todo-quick-seg");
    const dtBar = document.getElementById("todo-dt-bar");
    const dateTrigger = document.getElementById("todo-date-trigger");
    const timeBox = document.getElementById("todo-time-box");
    const dateDisplay = document.getElementById("todo-date-display");
    const hourInput = document.getElementById("todo-hour-input");
    const minInput = document.getElementById("todo-min-input");
    const calPanel = document.getElementById("todo-cal-panel");
    const timePanel = document.getElementById("todo-time-panel");
    const calMonth = document.getElementById("todo-cal-month");
    const calGrid = document.getElementById("todo-cal-grid");
    const hourCol = document.getElementById("todo-wheel-hour");
    const minCol = document.getElementById("todo-wheel-min");

    const activePreset = detectActiveDatePreset();
    seg?.querySelectorAll(".todo-seg-btn").forEach((btn) => {
      btn.classList.toggle("active", btn.getAttribute("data-preset") === activePreset);
    });

    if (!todoPicker.hasDeadline) {
      dtBar?.classList.add("hidden");
      calPanel?.classList.add("hidden");
      timePanel?.classList.add("hidden");
      return;
    }

    dtBar?.classList.remove("hidden");
    dateTrigger?.classList.toggle("active", todoPicker.panelMode === "cal");
    timeBox?.classList.toggle("active", todoPicker.panelMode === "time");

    const selDate = new Date(todoPicker.year, todoPicker.month, todoPicker.day);
    const now = new Date();
    const yearPrefix = todoPicker.year !== now.getFullYear() ? `${todoPicker.year}年` : "";
    if (dateDisplay) {
      dateDisplay.textContent = `${yearPrefix}${todoPicker.month + 1}月${todoPicker.day}日 ${WEEKDAY_CN[selDate.getDay()]}`;
    }
    if (hourInput && document.activeElement !== hourInput) {
      hourInput.value = pad2(todoPicker.hour);
    }
    if (minInput && document.activeElement !== minInput) {
      minInput.value = pad2(todoPicker.minute);
    }

    // Calendar panel
    if (todoPicker.panelMode === "cal") {
      calPanel?.classList.remove("hidden");
      if (calMonth) {
        calMonth.textContent = `${todoPicker.viewYear}年${todoPicker.viewMonth + 1}月`;
      }
      if (calGrid) {
        calGrid.innerHTML = "";
        const firstOfMonth = new Date(todoPicker.viewYear, todoPicker.viewMonth, 1);
        const startOffset = (firstOfMonth.getDay() + 6) % 7;
        const startDate = new Date(todoPicker.viewYear, todoPicker.viewMonth, 1 - startOffset);
        for (let i = 0; i < 42; i += 1) {
          const d = new Date(startDate.getFullYear(), startDate.getMonth(), startDate.getDate() + i);
          const btn = document.createElement("button");
          btn.type = "button";
          btn.className = "todo-cal-day";
          btn.textContent = String(d.getDate());
          if (d.getMonth() !== todoPicker.viewMonth) btn.classList.add("other-month");
          if (isSameDate(d.getFullYear(), d.getMonth(), d.getDate(), now.getFullYear(), now.getMonth(), now.getDate())) {
            btn.classList.add("today");
          }
          if (isSameDate(d.getFullYear(), d.getMonth(), d.getDate(), todoPicker.year, todoPicker.month, todoPicker.day)) {
            btn.classList.add("selected");
          }
          btn.addEventListener("click", () => {
            todoPicker.year = d.getFullYear();
            todoPicker.month = d.getMonth();
            todoPicker.day = d.getDate();
            todoPicker.viewYear = d.getFullYear();
            todoPicker.viewMonth = d.getMonth();
            renderTodoPicker();
          });
          calGrid.appendChild(btn);
        }
      }
    } else {
      calPanel?.classList.add("hidden");
    }

    // Vertical scroll drum time panel
    if (todoPicker.panelMode === "time") {
      timePanel?.classList.remove("hidden");
      ensureTimeWheelBuilt(hourCol, "hour", 24, hourInput);
      ensureTimeWheelBuilt(minCol, "minute", 60, minInput);
      syncQuickTimeChips();
      requestAnimationFrame(() => {
        scrollWheelTo(hourCol, todoPicker.hour, smoothWheel);
        scrollWheelTo(minCol, todoPicker.minute, smoothWheel);
      });
    } else {
      timePanel?.classList.add("hidden");
    }
  }

  function setTodoPickerFromLocalStr(localStr) {
    const now = new Date();
    const m = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})/.exec(String(localStr || "").trim());
    if (m) {
      todoPicker.hasDeadline = true;
      todoPicker.year = Number(m[1]);
      todoPicker.month = Number(m[2]) - 1;
      todoPicker.day = Number(m[3]);
      todoPicker.hour = Math.min(23, Math.max(0, Number(m[4])));
      todoPicker.minute = Math.min(59, Math.max(0, Number(m[5])));
      todoPicker.viewYear = todoPicker.year;
      todoPicker.viewMonth = todoPicker.month;
      todoPicker.panelMode = "none";
    } else {
      todoPicker.hasDeadline = false;
      todoPicker.year = now.getFullYear();
      todoPicker.month = now.getMonth();
      todoPicker.day = now.getDate();
      todoPicker.hour = 23;
      todoPicker.minute = 59;
      todoPicker.viewYear = now.getFullYear();
      todoPicker.viewMonth = now.getMonth();
      todoPicker.panelMode = "none";
    }
    renderTodoPicker();
  }

  function openTodoModal(item) {
    const backdrop = document.getElementById("todo-modal-backdrop");
    if (!backdrop) return;
    const titleHeader = document.getElementById("todo-modal-title");
    const saveBtn = document.getElementById("todo-modal-save");
    const titleInput = document.getElementById("todo-title-input");
    const courseInput = document.getElementById("todo-course-input");
    const noteInput = document.getElementById("todo-note-input");
    const errEl = document.getElementById("todo-error-text");

    if (item && item.id) {
      editingTodoId = item.id;
      if (titleHeader) titleHeader.textContent = "编辑自定义待办";
      if (saveBtn) saveBtn.textContent = "保存";
      if (titleInput) titleInput.value = item.title || "";
      if (courseInput) courseInput.value = item.course === "自定义待办" ? "" : (item.course || "");
      if (noteInput) noteInput.value = item.note || "";
      setTodoPickerFromLocalStr(item.deadlineLocal || "");
    } else {
      editingTodoId = null;
      if (titleHeader) titleHeader.textContent = "添加自定义待办";
      if (saveBtn) saveBtn.textContent = "添加";
      if (titleInput) titleInput.value = "";
      if (courseInput) courseInput.value = "";
      if (noteInput) noteInput.value = "";
      setTodoPickerFromLocalStr("");
    }
    if (errEl) {
      errEl.textContent = "";
      errEl.classList.add("hidden");
    }
    backdrop.classList.remove("hidden");
    setTimeout(() => {
      titleInput?.focus();
    }, 20);
  }

  function dismissTodoModal() {
    const backdrop = document.getElementById("todo-modal-backdrop");
    if (backdrop) backdrop.classList.add("hidden");
    editingTodoId = null;
    todoPicker.panelMode = "none";
  }

  function bindTodoModal() {
    const backdrop = document.getElementById("todo-modal-backdrop");
    if (!backdrop) return;
    const titleInput = document.getElementById("todo-title-input");
    const courseInput = document.getElementById("todo-course-input");
    const noteInput = document.getElementById("todo-note-input");
    const hourInput = document.getElementById("todo-hour-input");
    const minInput = document.getElementById("todo-min-input");
    const errEl = document.getElementById("todo-error-text");
    const saveBtn = document.getElementById("todo-modal-save");

    const showErr = (msg) => {
      if (!errEl) return;
      errEl.textContent = msg || "";
      errEl.classList.toggle("hidden", !msg);
    };

    const syncTimeInputsToState = () => {
      if (hourInput) {
        const h = parseInt(hourInput.value.replace(/\D/g, ""), 10);
        if (!Number.isNaN(h)) todoPicker.hour = Math.min(23, Math.max(0, h));
        hourInput.value = pad2(todoPicker.hour);
      }
      if (minInput) {
        const m = parseInt(minInput.value.replace(/\D/g, ""), 10);
        if (!Number.isNaN(m)) todoPicker.minute = Math.min(59, Math.max(0, m));
        minInput.value = pad2(todoPicker.minute);
      }
    };

    const submitForm = async () => {
      syncTimeInputsToState();
      const title = (titleInput?.value || "").trim();
      const course = (courseInput?.value || "").trim();
      const deadline = getTodoDeadlineString();
      const note = (noteInput?.value || "").trim();
      if (!title) {
        showErr("请输入待办标题");
        titleInput?.focus();
        return;
      }
      showErr("");
      if (saveBtn) saveBtn.disabled = true;
      try {
        const res = editingTodoId
          ? await window.pywebview?.api?.update_custom_todo(editingTodoId, title, course, deadline, note)
          : await window.pywebview?.api?.add_custom_todo(title, course, deadline, note);
        if (res && res.ok) {
          const wasEdit = Boolean(editingTodoId);
          dismissTodoModal();
          showBoardToast(wasEdit ? "已更新自定义待办" : "已添加自定义待办");
        } else {
          showErr((res && res.error) || "保存失败，请重试");
        }
      } catch (err) {
        showErr(`保存失败：${err && err.message ? err.message : err}`);
      } finally {
        if (saveBtn) saveBtn.disabled = false;
      }
    };

    document.getElementById("todo-modal-cancel-x")?.addEventListener("click", dismissTodoModal);
    document.getElementById("todo-modal-cancel")?.addEventListener("click", dismissTodoModal);
    backdrop.addEventListener("click", (e) => {
      if (e.target === e.currentTarget) dismissTodoModal();
    });
    saveBtn?.addEventListener("click", submitForm);

    [titleInput, courseInput].forEach((inp) => {
      inp?.addEventListener("keydown", (e) => {
        if (e.key === "Enter") {
          e.preventDefault();
          submitForm();
        }
      });
    });

    // Quick segmented presets
    document.getElementById("todo-quick-seg")?.querySelectorAll(".todo-seg-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const preset = btn.getAttribute("data-preset");
        if (preset === "none") {
          todoPicker.hasDeadline = false;
          todoPicker.panelMode = "none";
          renderTodoPicker();
          return;
        }
        const now = new Date();
        if (preset === "today" || preset === "tomorrow" || preset === "dayafter") {
          const offset = preset === "today" ? 0 : (preset === "tomorrow" ? 1 : 2);
          const d = new Date(now.getFullYear(), now.getMonth(), now.getDate() + offset);
          todoPicker.hasDeadline = true;
          todoPicker.year = d.getFullYear();
          todoPicker.month = d.getMonth();
          todoPicker.day = d.getDate();
          todoPicker.viewYear = d.getFullYear();
          todoPicker.viewMonth = d.getMonth();
          todoPicker.panelMode = "none";
        } else if (preset === "custom") {
          if (!todoPicker.hasDeadline) {
            todoPicker.hasDeadline = true;
            todoPicker.year = now.getFullYear();
            todoPicker.month = now.getMonth();
            todoPicker.day = now.getDate();
            todoPicker.viewYear = now.getFullYear();
            todoPicker.viewMonth = now.getMonth();
          }
          todoPicker.panelMode = "cal";
        }
        renderTodoPicker();
      });
    });

    document.getElementById("todo-date-trigger")?.addEventListener("click", () => {
      todoPicker.panelMode = todoPicker.panelMode === "cal" ? "none" : "cal";
      if (todoPicker.panelMode === "cal") {
        todoPicker.viewYear = todoPicker.year;
        todoPicker.viewMonth = todoPicker.month;
      }
      renderTodoPicker();
    });

    document.getElementById("todo-time-box")?.addEventListener("click", (e) => {
      const isNumInput = e.target?.classList?.contains("todo-time-num");
      if (isNumInput && todoPicker.panelMode === "time") return;
      todoPicker.panelMode = todoPicker.panelMode === "time" ? "none" : "time";
      renderTodoPicker();
    });

    document.getElementById("todo-cal-prev")?.addEventListener("click", () => {
      todoPicker.viewMonth -= 1;
      if (todoPicker.viewMonth < 0) {
        todoPicker.viewMonth = 11;
        todoPicker.viewYear -= 1;
      }
      renderTodoPicker();
    });

    document.getElementById("todo-cal-next")?.addEventListener("click", () => {
      todoPicker.viewMonth += 1;
      if (todoPicker.viewMonth > 11) {
        todoPicker.viewMonth = 0;
        todoPicker.viewYear += 1;
      }
      renderTodoPicker();
    });

    backdrop.querySelectorAll(".todo-time-chip").forEach((chip) => {
      chip.addEventListener("click", () => {
        const val = chip.getAttribute("data-time") || "23:59";
        const [h, m] = val.split(":").map((x) => parseInt(x, 10));
        todoPicker.hour = Number.isNaN(h) ? 23 : h;
        todoPicker.minute = Number.isNaN(m) ? 59 : m;
        if (hourInput) hourInput.value = pad2(todoPicker.hour);
        if (minInput) minInput.value = pad2(todoPicker.minute);
        renderTodoPicker({ smoothWheel: true });
      });
    });

    const bindTimeNum = (input, key, maxVal) => {
      if (!input) return;
      input.addEventListener("focus", () => {
        input.select();
        if (todoPicker.panelMode !== "time") {
          todoPicker.panelMode = "time";
          renderTodoPicker();
        }
      });
      input.addEventListener("input", () => {
        const digits = input.value.replace(/\D/g, "").slice(0, 2);
        input.value = digits;
        const n = parseInt(digits, 10);
        if (!Number.isNaN(n)) {
          todoPicker[key] = Math.min(maxVal, Math.max(0, n));
        }
      });
      input.addEventListener("blur", () => {
        syncTimeInputsToState();
        renderTodoPicker();
      });
      input.addEventListener("keydown", (e) => {
        if (e.key === "ArrowUp") {
          e.preventDefault();
          todoPicker[key] = (todoPicker[key] + 1) % (maxVal + 1);
          input.value = pad2(todoPicker[key]);
          renderTodoPicker();
        } else if (e.key === "ArrowDown") {
          e.preventDefault();
          todoPicker[key] = (todoPicker[key] + maxVal) % (maxVal + 1);
          input.value = pad2(todoPicker[key]);
          renderTodoPicker();
        } else if (e.key === "Enter") {
          e.preventDefault();
          submitForm();
        }
      });
      input.addEventListener("wheel", (e) => {
        e.preventDefault();
        const delta = e.deltaY < 0 ? 1 : -1;
        todoPicker[key] = (todoPicker[key] + delta + (maxVal + 1)) % (maxVal + 1);
        input.value = pad2(todoPicker[key]);
        renderTodoPicker();
      }, { passive: false });
    };

    bindTimeNum(hourInput, "hour", 23);
    bindTimeNum(minInput, "minute", 59);
  }

  function applyTheme(themeName) {
    const mode = themeName === "dark" ? "dark" : "light";
    if (document.documentElement.getAttribute("data-theme") !== mode) {
      document.documentElement.setAttribute("data-theme", mode);
    }
  }

  function renderHeader(state) {
    const pinBtn = document.getElementById("pin-btn");
    if (state.topmost) {
      pinBtn.classList.add("pinned");
      pinBtn.setAttribute("aria-pressed", "true");
      pinBtn.title = "已置顶（点击取消置顶）";
    } else {
      pinBtn.classList.remove("pinned");
      pinBtn.setAttribute("aria-pressed", "false");
      pinBtn.title = "置顶窗口";
    }

    if (typeof window.__BOARD_UI_COMPACT__ === "function" && typeof state.compact === "boolean") {
      window.__BOARD_UI_COMPACT__(state.compact);
    }
    if (typeof window.__BOARD_SYNC_UPDATE__ === "function") {
      window.__BOARD_SYNC_UPDATE__(state);
    }

    const badge = document.getElementById("status-badge");
    const banner = document.getElementById("auth-banner");
    const bannerText = document.getElementById("banner-text");
    const bannerBtn = document.getElementById("banner-btn");

    if (state.authState === "ok") {
      badge.textContent = "已连接";
      badge.style.background = "var(--status-ok-bg)";
      badge.style.color = "var(--status-ok-fg)";
      banner.className = "auth-banner hidden";
    } else if (state.authState === "expired") {
      badge.textContent = "登录已过期";
      badge.style.background = "var(--status-err-bg)";
      badge.style.color = "var(--status-err-fg)";
      banner.className = "auth-banner expired";
      bannerText.textContent = "统一认证已过期，请点击右侧按钮在 Firefox 重新登录云邮。";
      bannerBtn.textContent = "去登录";
      bannerBtn.style.background = "var(--banner-err-btn)";
      bannerBtn.style.color = "#FFFFFF";
    } else {
      badge.textContent = "等待同步";
      badge.style.background = "var(--status-warn-bg)";
      badge.style.color = "var(--status-warn-fg)";
      banner.className = "auth-banner unconfigured";
      bannerText.textContent = "尚未检测到云邮登录态，请在 Firefox 中打开一次云邮页面。";
      bannerBtn.textContent = "打开云邮";
      bannerBtn.style.background = "var(--accent)";
      bannerBtn.style.color = "#FFFFFF";
    }

    const sub = document.getElementById("subtitle-text");
    const subCount = document.getElementById("subtitle-count");
    const subMeta = document.getElementById("subtitle-meta");
    const compactSum = document.getElementById("compact-summary");
    if (state.lastError && state.authState !== "expired") {
      if (subCount) subCount.textContent = "";
      if (subMeta) subMeta.textContent = state.shortError || state.lastError;
      sub.classList.add("error");
    } else {
      if (subCount) subCount.textContent = `待办 ${state.assignments.length} 项`;
      if (subMeta) subMeta.textContent = ` · 上次更新 ${state.lastSyncClock}`;
      sub.classList.remove("error");
    }
    if (compactSum) {
      if (state.authState === "expired") {
        compactSum.textContent = "登录已过期";
        compactSum.classList.add("error");
      } else {
        compactSum.textContent = `待办 ${state.assignments.length} 项`;
        compactSum.classList.remove("error");
      }
    }
  }

  function buildListSignature(state) {
    return (
      state.authState +
      "|" +
      state.assignments
        .map((a) => `${a.id}:${a.source || "ucloud"}:${a.course}:${a.title}:${a.deadline}:${a.note || ""}:${a.url || ""}`)
        .join(";")
    );
  }

  function getSubmissionDraft(aid) {
    let draft = submissionDrafts.get(aid);
    if (!draft) {
      draft = {
        open: false,
        text: "",
        files: [],
        confirming: false,
        submitting: false,
        status: "",
        statusType: "",
      };
      submissionDrafts.set(aid, draft);
    }
    return draft;
  }

  function findAssignment(aid) {
    if (!currentState || !Array.isArray(currentState.assignments)) return null;
    return currentState.assignments.find((a) => a.id === aid) || null;
  }

  function formatFileSize(bytes) {
    let value = Number(bytes);
    if (!Number.isFinite(value) || value < 0) value = 0;
    if (value < 1024) return `${Math.round(value)} B`;
    value /= 1024;
    if (value < 1024) return `${value.toFixed(1)} KB`;
    value /= 1024;
    if (value < 1024) return `${value.toFixed(1)} MB`;
    value /= 1024;
    return `${value.toFixed(1)} GB`;
  }

  let boardToastTimer = 0;
  function showBoardToast(message) {
    let toast = document.getElementById("board-toast");
    if (!toast) {
      toast = document.createElement("div");
      toast.id = "board-toast";
      toast.className = "board-toast";
      document.querySelector(".app-shell").appendChild(toast);
    }
    toast.textContent = message;
    toast.classList.add("show");
    window.clearTimeout(boardToastTimer);
    boardToastTimer = window.setTimeout(() => {
      toast.classList.remove("show");
    }, 3200);
  }

  function normalizePickedFile(raw) {
    if (!raw) return null;
    const path = String(raw.path || "").trim();
    if (!path) return null;
    const name = String(raw.name || path.split(/[\\/]/).pop() || "附件");
    const size = Number(raw.size);
    return {
      path,
      name,
      size: Number.isFinite(size) ? size : 0,
      sizeText: String(raw.sizeText || formatFileSize(size)),
    };
  }

  function appendFilesToDraft(aid, rawFiles, skippedDirs = 0) {
    const draft = getSubmissionDraft(aid);
    const seen = new Set(draft.files.map((f) => f.path));
    let added = 0;
    (Array.isArray(rawFiles) ? rawFiles : []).forEach((raw) => {
      const file = normalizePickedFile(raw);
      if (file && !seen.has(file.path)) {
        seen.add(file.path);
        draft.files.push(file);
        added += 1;
      }
    });
    if (skippedDirs > 0) {
      draft.status = added
        ? `已添加 ${added} 个附件（已忽略 ${skippedDirs} 个文件夹）`
        : `已忽略 ${skippedDirs} 个文件夹，仅支持拖入文件`;
      draft.statusType = added ? "" : "error";
    } else if (added > 0 && draft.statusType === "error") {
      draft.status = "";
      draft.statusType = "";
    }
    return added;
  }

  let dragDepth = 0;
  let lastDragHoverAid = null;

  function isFileDragEvent(e) {
    const types = e && e.dataTransfer && e.dataTransfer.types;
    if (!types) return false;
    return Array.from(types).includes("Files");
  }

  function clearFileDragVisuals() {
    dragDepth = 0;
    const shell = document.querySelector(".app-shell");
    if (shell) shell.classList.remove("file-dragging");
    document.querySelectorAll(".card.drop-target").forEach((el) => {
      el.classList.remove("drop-target");
    });
  }

  function updateDragHoverCard(target) {
    const card = target && target.closest ? target.closest(".card[data-aid]") : null;
    const aid = card ? card.getAttribute("data-aid") : null;
    lastDragHoverAid = aid;
    const hasOpenPanel = Boolean(document.querySelector(".submit-panel:not([hidden])"));
    document.querySelectorAll(".card.drop-target").forEach((el) => {
      if (hasOpenPanel || el !== card) el.classList.remove("drop-target");
    });
    if (!hasOpenPanel && card) {
      card.classList.add("drop-target");
    }
  }

  function bindFileDropHighlight() {
    window.addEventListener("dragenter", (e) => {
      if (!isFileDragEvent(e)) return;
      e.preventDefault();
      dragDepth += 1;
      const shell = document.querySelector(".app-shell");
      if (shell) shell.classList.add("file-dragging");
      updateDragHoverCard(e.target);
    });

    window.addEventListener("dragover", (e) => {
      if (!isFileDragEvent(e)) return;
      e.preventDefault();
      if (e.dataTransfer) e.dataTransfer.dropEffect = "copy";
      const shell = document.querySelector(".app-shell");
      if (shell) shell.classList.add("file-dragging");
      updateDragHoverCard(e.target);
    });

    window.addEventListener("dragleave", (e) => {
      if (!isFileDragEvent(e)) return;
      dragDepth = Math.max(0, dragDepth - 1);
      if (dragDepth === 0) {
        clearFileDragVisuals();
      }
    });

    window.addEventListener("drop", (e) => {
      if (!isFileDragEvent(e)) return;
      e.preventDefault();
      updateDragHoverCard(e.target);
      clearFileDragVisuals();
    });

    window.addEventListener("blur", clearFileDragVisuals);
  }

  function resolveDropTargetAid() {
    if (expandedId) {
      const expDraft = submissionDrafts.get(expandedId);
      if (expDraft && expDraft.open) return expandedId;
    }
    for (const [aid, draft] of submissionDrafts.entries()) {
      if (draft && draft.open) return aid;
    }
    if (lastDragHoverAid && findAssignment(lastDragHoverAid)) {
      return lastDragHoverAid;
    }
    if (expandedId && findAssignment(expandedId)) {
      return expandedId;
    }
    return null;
  }

  function createChevronIcon(className) {
    const ns = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(ns, "svg");
    svg.setAttribute("class", className);
    svg.setAttribute("viewBox", "0 0 16 16");
    svg.setAttribute("fill", "none");
    svg.setAttribute("aria-hidden", "true");
    const poly = document.createElementNS(ns, "polyline");
    poly.setAttribute("points", "4 6 8 10 12 6");
    poly.setAttribute("stroke", "currentColor");
    poly.setAttribute("stroke-width", "1.8");
    poly.setAttribute("stroke-linecap", "round");
    poly.setAttribute("stroke-linejoin", "round");
    svg.appendChild(poly);
    return svg;
  }

  function refreshSubmissionPanel(aid) {
    const box = document.querySelector(`.card[data-aid="${CSS.escape(aid)}"] .detail-box`);
    if (!box) return;
    const draft = getSubmissionDraft(aid);
    const toggleBtn = box.querySelector(".btn-submit-toggle");
    if (toggleBtn) {
      toggleBtn.classList.toggle("open", !!draft.open);
    }

    let wrap = box.querySelector(".submit-panel-wrap");
    if (!wrap) {
      wrap = buildSubmissionPanelWrap(aid);
      box.appendChild(wrap);
      return;
    }

    const clip = wrap.querySelector(".submit-panel-clip");
    if (!draft.open) {
      wrap.classList.remove("open");
      return;
    }

    if (clip) {
      const rendered = buildSubmissionPanel(aid);
      const old = clip.querySelector(".submit-panel");
      if (old) {
        old.replaceWith(rendered);
      } else {
        clip.appendChild(rendered);
      }
    }

    if (!wrap.classList.contains("open")) {
      requestAnimationFrame(() => {
        if (getSubmissionDraft(aid).open) {
          wrap.classList.add("open");
        }
      });
    }
  }

  function buildSubmissionPanelWrap(aid) {
    const draft = getSubmissionDraft(aid);
    const wrap = document.createElement("div");
    wrap.className = "submit-panel-wrap" + (draft.open ? " open" : "");
    const clip = document.createElement("div");
    clip.className = "submit-panel-clip";
    clip.appendChild(buildSubmissionPanel(aid));
    wrap.appendChild(clip);
    return wrap;
  }

  function buildSubmissionPanel(aid) {
    const draft = getSubmissionDraft(aid);
    const panel = document.createElement("div");
    panel.className = "submit-panel";
    panel.setAttribute("data-aid", aid);
    panel.addEventListener("click", (e) => e.stopPropagation());
    panel.addEventListener("mousedown", (e) => e.stopPropagation());

    if (!draft.open) {
      return panel;
    }

    const textarea = document.createElement("textarea");
    textarea.className = "submit-textarea";
    textarea.placeholder = "填写作答内容（可选，也可仅上传附件）";
    textarea.value = draft.text;
    textarea.disabled = draft.submitting;
    textarea.addEventListener("click", (e) => e.stopPropagation());
    textarea.addEventListener("mousedown", (e) => e.stopPropagation());
    textarea.addEventListener("input", () => {
      draft.text = textarea.value;
    });
    panel.appendChild(textarea);

    const attachRow = document.createElement("div");
    attachRow.className = "submit-attach-row";

    const addBtn = document.createElement("button");
    addBtn.type = "button";
    addBtn.className = "btn btn-ghost btn-sm";
    addBtn.textContent = "+ 添加附件";
    addBtn.disabled = draft.submitting;
    addBtn.addEventListener("click", async (e) => {
      e.stopPropagation();
      if (draft.submitting) return;
      draft.text = textarea.value;
      addBtn.disabled = true;
      try {
        const result = await window.pywebview?.api?.pick_submission_files();
        if (result && result.ok && Array.isArray(result.files)) {
          appendFilesToDraft(aid, result.files, 0);
        }
      } catch (err) {
        draft.status = `选择附件失败：${err && err.message ? err.message : err}`;
        draft.statusType = "error";
      } finally {
        addBtn.disabled = false;
        if (draft.open) refreshSubmissionPanel(aid);
      }
    });

    const count = document.createElement("span");
    count.className = "submit-attach-count";
    count.textContent = `已选 ${draft.files.length} 个附件`;

    attachRow.appendChild(addBtn);
    attachRow.appendChild(count);
    panel.appendChild(attachRow);

    const dropzone = document.createElement("div");
    dropzone.className = "submit-dropzone";
    dropzone.textContent = "拖拽文件到窗口或此处即可添加附件";
    panel.appendChild(dropzone);

    if (draft.files.length) {
      const fileList = document.createElement("div");
      fileList.className = "submit-file-list";
      draft.files.forEach((file, idx) => {
        const row = document.createElement("div");
        row.className = "submit-file-item";

        const name = document.createElement("span");
        name.className = "submit-file-name";
        name.textContent = file.name;
        name.title = file.path;

        const size = document.createElement("span");
        size.className = "submit-file-size";
        size.textContent = file.sizeText || formatFileSize(file.size);

        const removeBtn = document.createElement("button");
        removeBtn.type = "button";
        removeBtn.className = "submit-file-remove";
        removeBtn.setAttribute("aria-label", `移除附件 ${file.name}`);
        removeBtn.textContent = "×";
        removeBtn.disabled = draft.submitting;
        removeBtn.addEventListener("click", (e) => {
          e.stopPropagation();
          if (draft.submitting) return;
          draft.text = textarea.value;
          draft.files.splice(idx, 1);
          refreshSubmissionPanel(aid);
        });

        row.appendChild(name);
        row.appendChild(size);
        row.appendChild(removeBtn);
        fileList.appendChild(row);
      });
      panel.appendChild(fileList);
    }

    const status = document.createElement("div");
    status.className = "submit-status" + (draft.statusType ? ` ${draft.statusType}` : "");
    status.textContent = draft.status || "";
    panel.appendChild(status);

    if (draft.confirming && !draft.submitting) {
      const confirmBar = document.createElement("div");
      confirmBar.className = "submit-confirm";

      const confirmText = document.createElement("div");
      confirmText.className = "submit-confirm-text";
      const assignment = findAssignment(aid);
      const title = (assignment && assignment.title) || "该作业";
      confirmText.textContent = `确认向云邮提交「${title}」（含 ${draft.files.length} 个附件）？`;

      const confirmActions = document.createElement("div");
      confirmActions.className = "submit-confirm-actions";

      const backBtn = document.createElement("button");
      backBtn.type = "button";
      backBtn.className = "btn btn-ghost btn-sm";
      backBtn.textContent = "返回修改";
      backBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        draft.confirming = false;
        draft.status = "";
        draft.statusType = "";
        refreshSubmissionPanel(aid);
      });

      const confirmBtn = document.createElement("button");
      confirmBtn.type = "button";
      confirmBtn.className = "btn btn-primary btn-sm";
      confirmBtn.textContent = "确认提交";
      confirmBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        void performSubmission(aid);
      });

      confirmActions.appendChild(backBtn);
      confirmActions.appendChild(confirmBtn);
      confirmBar.appendChild(confirmText);
      confirmBar.appendChild(confirmActions);
      panel.appendChild(confirmBar);
    } else {
      const actions = document.createElement("div");
      actions.className = "submit-actions";

      const cancelBtn = document.createElement("button");
      cancelBtn.type = "button";
      cancelBtn.className = "btn btn-ghost btn-sm";
      cancelBtn.textContent = "取消";
      cancelBtn.disabled = draft.submitting;
      cancelBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        if (draft.submitting) return;
        draft.text = textarea.value;
        draft.open = false;
        draft.confirming = false;
        draft.status = "";
        draft.statusType = "";
        refreshSubmissionPanel(aid);
      });

      const submitBtn = document.createElement("button");
      submitBtn.type = "button";
      submitBtn.className = "btn btn-primary btn-sm";
      submitBtn.textContent = "提交作业";
      submitBtn.disabled = draft.submitting;
      submitBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        if (draft.submitting) return;
        draft.text = textarea.value;
        if (!draft.text.trim() && !draft.files.length) {
          draft.status = "请填写作答内容或至少添加一个附件";
          draft.statusType = "error";
          refreshSubmissionPanel(aid);
          return;
        }
        draft.confirming = true;
        draft.status = "";
        draft.statusType = "";
        refreshSubmissionPanel(aid);
      });

      actions.appendChild(cancelBtn);
      actions.appendChild(submitBtn);
      panel.appendChild(actions);
    }

    return panel;
  }

  async function performSubmission(aid) {
    const draft = getSubmissionDraft(aid);
    if (draft.submitting) return;

    const box = document.querySelector(`.card[data-aid="${CSS.escape(aid)}"] .detail-box`);
    const textarea = box ? box.querySelector(".submit-textarea") : null;
    if (textarea) draft.text = textarea.value;

    if (!draft.text.trim() && !draft.files.length) {
      draft.confirming = false;
      draft.status = "请填写作答内容或至少添加一个附件";
      draft.statusType = "error";
      refreshSubmissionPanel(aid);
      return;
    }

    draft.confirming = false;
    draft.submitting = true;
    draft.status = "正在提交作业...";
    draft.statusType = "progress";
    refreshSubmissionPanel(aid);

    try {
      const result = await window.pywebview?.api?.submit_assignment(
        aid,
        draft.text,
        draft.files.map((f) => f.path)
      );
      if (result && result.ok) {
        submissionDrafts.delete(aid);
        showBoardToast(result.message || "作业提交成功");
        const currentBox = document.querySelector(
          `.card[data-aid="${CSS.escape(aid)}"] .detail-box`
        );
        if (currentBox) renderDetailInner(aid, currentBox);
      } else {
        draft.submitting = false;
        draft.status = `提交失败：${(result && result.error) || "未知错误"}`;
        draft.statusType = "error";
        refreshSubmissionPanel(aid);
      }
    } catch (err) {
      draft.submitting = false;
      draft.status = `提交失败：${err && err.message ? err.message : err}`;
      draft.statusType = "error";
      refreshSubmissionPanel(aid);
    }
  }

  function renderDetailInner(aid, detailBox) {
    const item = findAssignment(aid);
    if (item && item.source === "custom") {
      detailBox.innerHTML = "";
      const noteEl = document.createElement("div");
      noteEl.className = "detail-text";
      noteEl.textContent = (item.note || "").trim() || "（暂无备注）";
      detailBox.appendChild(noteEl);

      const actRow = document.createElement("div");
      actRow.className = "detail-actions custom-detail-actions";

      const editBtn = document.createElement("button");
      editBtn.type = "button";
      editBtn.className = "custom-action-btn custom-edit-btn";
      editBtn.textContent = "编辑";
      editBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        openTodoModal(item);
      });

      const doneBtn = document.createElement("button");
      doneBtn.type = "button";
      doneBtn.className = "custom-action-btn custom-done-btn";
      doneBtn.textContent = "完成 ✓";
      doneBtn.addEventListener("click", async (e) => {
        e.stopPropagation();
        doneBtn.disabled = true;
        try {
          const res = await window.pywebview?.api?.delete_custom_todo(item.id);
          if (res && res.ok) {
            if (expandedId === item.id) expandedId = null;
            showBoardToast("已完成并移除待办");
          } else {
            doneBtn.disabled = false;
            showBoardToast((res && res.error) || "移除失败");
          }
        } catch (_err) {
          doneBtn.disabled = false;
          showBoardToast("移除失败");
        }
      });

      actRow.appendChild(editBtn);
      actRow.appendChild(doneBtn);
      detailBox.appendChild(actRow);
      return;
    }

    if (item && item.source === "unipus") {
      detailBox.innerHTML = "";
      const meta = document.createElement("div");
      meta.className = "unipus-meta-list";
      if (item.metaText) {
        meta.textContent = item.metaText;
      } else {
        const parts = [];
        if (item.homeworkType) parts.push(`类型：${item.homeworkType}`);
        if (item.teacher) parts.push(`教师：${item.teacher}`);
        if (item.platform) parts.push(`平台：${item.platform}`);
        meta.textContent = parts.length ? parts.join(" · ") : "来源：U校园 5.0 待办作业";
      }
      detailBox.appendChild(meta);

      const actRow = document.createElement("div");
      actRow.className = "detail-actions";
      const jumpBtn = document.createElement("button");
      jumpBtn.type = "button";
      jumpBtn.className = "unipus-jump-link";
      jumpBtn.textContent = item.itemKind === "exam" ? "去考试 ↗" : "去U校园 ↗";
      jumpBtn.title = item.url || "";
      jumpBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        if (item.url) {
          window.pywebview?.api?.open_url(item.url);
        }
      });
      actRow.appendChild(jumpBtn);
      detailBox.appendChild(actRow);
      return;
    }

    const detail = detailCache.get(aid);
    detailBox.innerHTML = "";

    const textDiv = document.createElement("div");
    textDiv.className = "detail-text";

    if (!detail) {
      textDiv.textContent = "正在加载作业详情...";
      detailBox.appendChild(textDiv);
    } else {
      const text = (detail.text || "").trim();
      const imgPaths = detail.imagePaths || [];
      const resources = detail.resources || [];

      if (text) {
        textDiv.textContent = text;
        detailBox.appendChild(textDiv);
      } else if (!imgPaths.length && !resources.length) {
        textDiv.textContent = "（该作业暂无正文要求，或接口未返回详细描述）";
        detailBox.appendChild(textDiv);
      }

      if (imgPaths.length) {
        const imgWrap = document.createElement("div");
        imgWrap.className = "detail-images";
        imgPaths.forEach((p) => {
          const item = document.createElement("div");
          item.className = "detail-img-item";
          const img = document.createElement("img");
          img.className = "detail-img";
          img.src = p.url;
          img.alt = "作业图片";
          img.addEventListener("click", (e) => {
            e.stopPropagation();
            window.pywebview?.api?.open_local_file(p.path);
          });
          const tip = document.createElement("span");
          tip.className = "detail-img-tip";
          tip.textContent = "点击图片使用默认软件打开";
          tip.addEventListener("click", (e) => {
            e.stopPropagation();
            window.pywebview?.api?.open_local_file(p.path);
          });
          item.appendChild(img);
          item.appendChild(tip);
          imgWrap.appendChild(item);
        });
        detailBox.appendChild(imgWrap);
      }

      if (resources.length) {
        const attList = document.createElement("div");
        attList.className = "att-list";
        const statusEl = document.createElement("div");
        statusEl.className = "att-status";

        resources.forEach((res, idx) => {
          const attCard = document.createElement("div");
          attCard.className = "att-card";

          const nameSpan = document.createElement("span");
          nameSpan.className = "att-name";
          nameSpan.textContent = `附件：${res.name || "附件"}`;

          const btnRow = document.createElement("div");
          btnRow.className = "att-actions";

          const viewBtn = document.createElement("button");
          viewBtn.type = "button";
          viewBtn.className = "btn btn-primary btn-sm";
          viewBtn.textContent = "直接查看";
          viewBtn.addEventListener("click", async (e) => {
            e.stopPropagation();
            statusEl.textContent = "正在获取并打开...";
            statusEl.style.color = "var(--accent-text)";
            try {
              const r = await window.pywebview.api.open_resource(aid, idx);
              if (r && r.ok) {
                statusEl.textContent = `已用默认程序打开：${r.name}`;
                statusEl.style.color = "var(--status-ok-fg)";
              } else {
                statusEl.textContent = `打开失败：${(r && r.error) || "未知错误"}`;
                statusEl.style.color = "var(--banner-err-fg)";
              }
            } catch (err) {
              statusEl.textContent = `打开失败：${err}`;
              statusEl.style.color = "var(--banner-err-fg)";
            }
          });

          const dlBtn = document.createElement("button");
          dlBtn.type = "button";
          dlBtn.className = "btn btn-neutral btn-sm";
          dlBtn.textContent = "下载";
          dlBtn.addEventListener("click", async (e) => {
            e.stopPropagation();
            statusEl.textContent = "正在保存附件...";
            statusEl.style.color = "var(--accent-text)";
            try {
              const r = await window.pywebview.api.download_resource(aid, idx);
              if (r && r.cancelled) {
                statusEl.textContent = "";
              } else if (r && r.ok) {
                statusEl.textContent = `已保存：${r.name}`;
                statusEl.style.color = "var(--status-ok-fg)";
              } else {
                statusEl.textContent = `下载失败：${(r && r.error) || "未知错误"}`;
                statusEl.style.color = "var(--banner-err-fg)";
              }
            } catch (err) {
              statusEl.textContent = `下载失败：${err}`;
              statusEl.style.color = "var(--banner-err-fg)";
            }
          });

          btnRow.appendChild(viewBtn);
          btnRow.appendChild(dlBtn);
          attCard.appendChild(nameSpan);
          attCard.appendChild(btnRow);
          attList.appendChild(attCard);
        });

        detailBox.appendChild(attList);
        detailBox.appendChild(statusEl);
      }
    }

    const draft = getSubmissionDraft(aid);
    const actRow = document.createElement("div");
    actRow.className = "detail-actions";
    const submitBtn = document.createElement("button");
    submitBtn.type = "button";
    submitBtn.className = "btn-submit-toggle" + (draft.open ? " open" : "");
    const submitLabel = document.createElement("span");
    submitLabel.textContent = "交作业";
    submitBtn.appendChild(submitLabel);
    submitBtn.appendChild(createChevronIcon("btn-chevron"));
    submitBtn.addEventListener("click", (e) => {
      e.stopPropagation();
      const curDraft = getSubmissionDraft(aid);
      curDraft.open = !curDraft.open;
      curDraft.confirming = false;
      curDraft.status = "";
      curDraft.statusType = "";
      refreshSubmissionPanel(aid);
    });
    actRow.appendChild(submitBtn);
    detailBox.appendChild(actRow);
    detailBox.appendChild(buildSubmissionPanelWrap(aid));
  }

  async function ensureDetailLoaded(aid) {
    const item = findAssignment(aid);
    if (item && (item.source === "unipus" || item.source === "custom")) return;
    if (detailCache.has(aid) || loadingIds.has(aid)) return;
    loadingIds.add(aid);
    try {
      const detail = await window.pywebview.api.fetch_detail(aid);
      if (detail) {
        detailCache.set(aid, detail);
        const box = document.querySelector(`.card[data-aid="${CSS.escape(aid)}"] .detail-box`);
        if (box) renderDetailInner(aid, box);
      }
    } catch (_e) {
    } finally {
      loadingIds.delete(aid);
    }
  }

  function setExpanded(targetAid, { scrollIntoView = true } = {}) {
    expandedId = targetAid || null;
    document.querySelectorAll(".card[data-aid]").forEach((cardEl) => {
      const aid = cardEl.getAttribute("data-aid");
      const isExp = aid === expandedId;
      cardEl.classList.toggle("expanded", isExp);
      if (isExp) {
        const box = cardEl.querySelector(".detail-box");
        if (box) renderDetailInner(aid, box);
        ensureDetailLoaded(aid);
        if (scrollIntoView) {
          setTimeout(() => {
            cardEl.scrollIntoView({ behavior: "smooth", block: "nearest" });
          }, 90);
        }
      }
    });
  }

  function updateBadgesOnly(state) {
    state.assignments.forEach((a) => {
      const cardEl = document.querySelector(`.card[data-aid="${CSS.escape(a.id)}"]`);
      if (!cardEl) return;
      const badge = cardEl.querySelector(".due-badge");
      if (badge) {
        badge.textContent = a.badgeText;
        badge.style.background = a.badgeBg;
        badge.style.color = a.badgeFg;
      }
    });
  }

  function renderCards(state) {
    const sig = buildListSignature(state);
    if (sig === lastListSignature) {
      updateBadgesOnly(state);
      return;
    }

    const scrollArea = document.getElementById("scroll-area");
    const prevScrollTop = scrollArea.scrollTop;
    lastListSignature = sig;

    const activeIds = new Set(state.assignments.map((a) => a.id));
    submissionDrafts.forEach((draft, aid) => {
      if (!activeIds.has(aid) && !draft.submitting) {
        submissionDrafts.delete(aid);
      }
    });

    const root = document.getElementById("cards-root");
    root.innerHTML = "";

    if (!state.assignments.length) {
      const empty = document.createElement("div");
      empty.className = "empty-state";
      empty.textContent = state.authState === "ok" ? "暂无未完成作业" : "等待同步云邮作业数据";
      root.appendChild(empty);
      return;
    }

    state.assignments.forEach((item) => {
      if (item.cachedDetail && !detailCache.has(item.id)) {
        detailCache.set(item.id, item.cachedDetail);
      }

      const card = document.createElement("article");
      card.className = "card" + (item.id === expandedId ? " expanded" : "");
      card.setAttribute("data-aid", item.id);

      const top = document.createElement("div");
      top.className = "card-top";

      const course = document.createElement("span");
      course.className = "course-tag";
      course.textContent = item.course || "未分类课程";
      course.title = item.course || "未分类课程";

      const badge = document.createElement("span");
      badge.className = "due-badge";
      badge.textContent = item.badgeText;
      badge.style.background = item.badgeBg;
      badge.style.color = item.badgeFg;

      top.appendChild(course);
      top.appendChild(badge);

      const title = document.createElement("h2");
      title.className = "card-title";
      title.textContent = item.title || "";

      const due = document.createElement("div");
      due.className = "card-due card-due-row";
      const dueText = document.createElement("span");
      dueText.textContent = `截止时间：${item.dueClock}`;
      due.appendChild(dueText);
      due.appendChild(createChevronIcon("card-chevron"));

      const detailWrap = document.createElement("div");
      detailWrap.className = "card-detail-wrap";
      const detailClip = document.createElement("div");
      detailClip.className = "card-detail-inner-clip";
      const detailBox = document.createElement("div");
      detailBox.className = "detail-box";
      detailBox.addEventListener("click", (e) => e.stopPropagation());
      renderDetailInner(item.id, detailBox);
      detailClip.appendChild(detailBox);
      detailWrap.appendChild(detailClip);

      card.appendChild(top);
      card.appendChild(title);
      card.appendChild(due);
      card.appendChild(detailWrap);

      card.addEventListener("click", () => {
        if (expandedId === item.id) {
          setExpanded(null, { scrollIntoView: false });
        } else {
          setExpanded(item.id, { scrollIntoView: true });
        }
      });

      root.appendChild(card);

      if (item.id === expandedId) {
        ensureDetailLoaded(item.id);
      }
    });

    if (prevScrollTop > 0) {
      scrollArea.scrollTop = prevScrollTop;
    }
  }

  window.__BOARD__ = {
    applyTheme(themeName, badgesMap) {
      applyTheme(themeName);
      if (badgesMap && typeof badgesMap === "object") {
        Object.entries(badgesMap).forEach(([aid, info]) => {
          const cardEl = document.querySelector(`.card[data-aid="${CSS.escape(aid)}"]`);
          const badge = cardEl && cardEl.querySelector(".due-badge");
          if (badge && info) {
            badge.textContent = info.badgeText;
            badge.style.background = info.badgeBg;
            badge.style.color = info.badgeFg;
          }
        });
      }
      if (currentState) {
        currentState.theme = themeName;
      }
    },
    setState(state) {
      currentState = state;
      applyTheme(state.theme);
      if (state.focusId) {
        expandedId = state.focusId;
      }
      renderHeader(state);
      renderCards(state);
      if (state.focusId) {
        setExpanded(state.focusId, { scrollIntoView: true });
      }
    },
    focusAssignment(aid) {
      setExpanded(aid, { scrollIntoView: true });
    },
    setSubmitProgress(aid, message) {
      const key = String(aid);
      const draft = submissionDrafts.get(key);
      if (!draft) return;
      draft.status = String(message || "");
      draft.statusType = "progress";
      const panel = document.querySelector(
        `.card[data-aid="${CSS.escape(key)}"] .submit-panel`
      );
      const status = panel && panel.querySelector(".submit-status");
      if (status) {
        status.textContent = draft.status;
        status.className = "submit-status progress";
      }
    },
    addDroppedFiles(files, skippedDirs) {
      clearFileDragVisuals();
      const targetAid = resolveDropTargetAid();
      lastDragHoverAid = null;
      if (!targetAid) {
        showBoardToast("请先展开或将文件拖到目标作业卡片上");
        return;
      }
      const targetItem = findAssignment(targetAid);
      if (targetItem && targetItem.source === "unipus") {
        showBoardToast("U校园作业请点击「去U校园」在网页中完成");
        return;
      }
      if (targetItem && targetItem.source === "custom") {
        showBoardToast("自定义待办不支持上传附件");
        return;
      }
      const draft = getSubmissionDraft(targetAid);
      if (draft.submitting) {
        showBoardToast("当前作业正在提交中，请稍候");
        return;
      }
      const existingBox = document.querySelector(
        `.card[data-aid="${CSS.escape(targetAid)}"] .detail-box`
      );
      const existingTextarea = existingBox && existingBox.querySelector(".submit-textarea");
      if (existingTextarea) draft.text = existingTextarea.value;

      const added = appendFilesToDraft(targetAid, files, Number(skippedDirs || 0));
      draft.open = true;
      draft.confirming = false;
      if (expandedId !== targetAid) {
        setExpanded(targetAid, { scrollIntoView: true });
      } else {
        refreshSubmissionPanel(targetAid);
      }
      if (added > 0) {
        showBoardToast(`已添加 ${added} 个附件`);
      } else if (Number(skippedDirs || 0) > 0) {
        showBoardToast("已忽略文件夹，仅支持拖入文件");
      } else if (Array.isArray(files) && files.length > 0) {
        showBoardToast("所选附件已在列表中");
      }
    },
  };

  async function init() {
    bindWindowChrome();
    bindFileDropHighlight();
    if (window.pywebview && window.pywebview.api) {
      try {
        const state = await window.pywebview.api.get_initial_state();
        if (state) window.__BOARD__.setState(state);
      } catch (_e) {}
    }
  }

  window.addEventListener("pywebviewready", init);
  if (window.pywebview && window.pywebview.api) {
    init();
  }
})();
