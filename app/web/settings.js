(function () {
  "use strict";

  let themeChoice = "system";
  let originalThemeChoice = "system";
  let originalOpacity = 0.98;

  function setToggle(id, val) {
    const el = document.getElementById(id);
    if (el) el.setAttribute("aria-checked", val ? "true" : "false");
  }

  function getToggle(id) {
    const el = document.getElementById(id);
    return el ? el.getAttribute("aria-checked") === "true" : false;
  }

  function bindToggle(id) {
    const el = document.getElementById(id);
    if (!el) return;
    el.addEventListener("click", () => {
      const next = el.getAttribute("aria-checked") !== "true";
      el.setAttribute("aria-checked", next ? "true" : "false");
    });
  }

  function updateThemeSeg(val) {
    themeChoice = val || "system";
    document.querySelectorAll("#theme-seg .seg-btn").forEach((b) => {
      b.classList.toggle("active", b.getAttribute("data-theme-val") === themeChoice);
    });
  }

  function updatePollChips(mins) {
    document.querySelectorAll("#poll-chips .chip-btn").forEach((b) => {
      b.classList.toggle("active", String(b.getAttribute("data-min")) === String(mins));
    });
  }

  function applyResolvedTheme(themeName) {
    const mode = themeName === "dark" ? "dark" : "light";
    if (document.documentElement.getAttribute("data-theme") !== mode) {
      document.documentElement.setAttribute("data-theme", mode);
    }
  }

  function bindChrome() {
    document.querySelectorAll("[data-edge]").forEach((el) => {
      el.addEventListener("mousedown", (e) => {
        if (e.button !== 0) return;
        e.preventDefault();
        e.stopPropagation();
        window.pywebview?.api?.start_resize(el.getAttribute("data-edge"));
      });
    });

    const header = document.getElementById("settings-header");
    header.addEventListener("mousedown", (e) => {
      if (e.button !== 0) return;
      if (e.target.closest("button")) return;
      e.preventDefault();
      window.pywebview?.api?.start_drag();
    });

    document.getElementById("close-btn").addEventListener("click", cancelAndHide);
    document.getElementById("cancel-btn").addEventListener("click", cancelAndHide);

    document.querySelectorAll("#theme-seg .seg-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const val = btn.getAttribute("data-theme-val");
        updateThemeSeg(val);
        window.pywebview?.api?.preview_theme(val);
      });
    });

    const slider = document.getElementById("opacity-slider");
    const opVal = document.getElementById("opacity-val");
    slider.addEventListener("input", () => {
      const pct = Number(slider.value || 98);
      opVal.textContent = `${pct}%`;
      window.pywebview?.api?.preview_opacity(pct / 100);
    });

    document.getElementById("reset-pos-btn").addEventListener("click", () => {
      window.pywebview?.api?.reset_board_position();
    });

    ["tog-autostart", "tog-visible-start", "tog-topmost", "tog-hotkey", "tog-new-hw", "tog-cas", "tog-noproxy"].forEach(bindToggle);

    const pollInput = document.getElementById("poll-input");
    pollInput.addEventListener("input", () => updatePollChips(pollInput.value.trim()));
    document.querySelectorAll("#poll-chips .chip-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const m = btn.getAttribute("data-min");
        pollInput.value = m;
        updatePollChips(m);
      });
    });

    document.getElementById("open-ucloud-btn").addEventListener("click", () => {
      window.pywebview?.api?.open_ucloud();
    });

    document.getElementById("save-btn").addEventListener("click", saveAll);
  }

  function cancelAndHide() {
    window.pywebview?.api?.cancel_preview(originalThemeChoice, originalOpacity);
  }

  async function saveAll() {
    const errEl = document.getElementById("form-err");
    errEl.style.display = "none";

    const payload = {
      theme_mode: themeChoice,
      board_opacity: Number(document.getElementById("opacity-slider").value || 98) / 100,
      autostart: getToggle("tog-autostart"),
      board_visible_on_start: getToggle("tog-visible-start"),
      board_topmost: getToggle("tog-topmost"),
      hotkey_enabled: getToggle("tog-hotkey"),
      notify_new_homework: getToggle("tog-new-hw"),
      reminder_spec: document.getElementById("reminder-input").value,
      notify_auth_expired: getToggle("tog-cas"),
      disable_system_proxy: getToggle("tog-noproxy"),
      refresh_interval_minutes: document.getElementById("poll-input").value,
    };

    try {
      const res = await window.pywebview.api.save_settings(payload);
      if (res && !res.ok) {
        errEl.textContent = res.error || "保存失败";
        errEl.style.display = "block";
      }
    } catch (e) {
      errEl.textContent = String(e);
      errEl.style.display = "block";
    }
  }

  window.__SETTINGS__ = {
    applyTheme(themeName) {
      applyResolvedTheme(themeName);
    },
    loadData(data) {
      applyResolvedTheme(data.resolvedTheme);
      originalThemeChoice = data.theme_mode || "system";
      originalOpacity = Number(data.board_opacity || 0.98);
      updateThemeSeg(originalThemeChoice);

      const sysLabel = data.systemIsDark ? "深色" : "浅色";
      document.getElementById("theme-caption").textContent =
        `界面及托盘右键菜单配色（当前系统为${sysLabel}主题）`;

      const pct = Math.round(originalOpacity * 100);
      document.getElementById("opacity-slider").value = String(pct);
      document.getElementById("opacity-val").textContent = `${pct}%`;

      setToggle("tog-autostart", !!data.autostart);
      setToggle("tog-visible-start", !!data.board_visible_on_start);
      setToggle("tog-topmost", !!data.board_topmost);
      setToggle("tog-hotkey", !!data.hotkey_enabled);
      setToggle("tog-new-hw", !!data.notify_new_homework);
      document.getElementById("reminder-input").value = data.reminder_spec || "48h, 24h, 6h, 1h";
      setToggle("tog-cas", !!data.notify_auth_expired);
      setToggle("tog-noproxy", !!data.disable_system_proxy);

      const mins = String(data.refresh_interval_minutes || 30);
      document.getElementById("poll-input").value = mins;
      updatePollChips(mins);

      document.getElementById("sync-status-line").textContent = data.syncStatusText || "";
      const errEl = document.getElementById("form-err");
      errEl.style.display = "none";
    },
  };

  async function init() {
    bindChrome();
    if (window.pywebview && window.pywebview.api) {
      try {
        const data = await window.pywebview.api.get_settings_data();
        if (data) window.__SETTINGS__.loadData(data);
      } catch (_e) {}
    }
  }

  window.addEventListener("pywebviewready", init);
  if (window.pywebview && window.pywebview.api) {
    init();
  }
})();
