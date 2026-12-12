(function () {
  "use strict";

  let themeChoice = "system";
  let closeActionChoice = "ask";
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

  function updateCloseActionSeg(val) {
    closeActionChoice = val === "tray" || val === "exit" ? val : "ask";
    document.querySelectorAll("#close-action-seg .seg-btn").forEach((b) => {
      b.classList.toggle("active", b.getAttribute("data-close-val") === closeActionChoice);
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

    document.querySelectorAll("#close-action-seg .seg-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        updateCloseActionSeg(btn.getAttribute("data-close-val"));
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

    ["tog-autostart", "tog-visible-start", "tog-topmost", "tog-hotkey", "tog-check-updates", "tog-new-hw", "tog-cas", "tog-noproxy"].forEach(bindToggle);

    const githubBtn = document.getElementById("github-link-btn");
    if (githubBtn) {
      githubBtn.addEventListener("click", () => {
        window.pywebview?.api?.open_github();
      });
    }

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

    document.getElementById("cas-login-btn").addEventListener("click", doCasLogin);
    document.getElementById("cas-clear-btn").addEventListener("click", doCasClear);
    document.getElementById("unipus-login-btn").addEventListener("click", doUnipusLogin);
    document.getElementById("unipus-clear-btn").addEventListener("click", doUnipusClear);

    document.getElementById("save-btn").addEventListener("click", saveAll);
  }

  function updateCasUi(data, statusText, isError) {
    const userEl = document.getElementById("cas-username");
    const pwdEl = document.getElementById("cas-password");
    const statusEl = document.getElementById("cas-status-line");
    const clearBtn = document.getElementById("cas-clear-btn");
    const loginBtn = document.getElementById("cas-login-btn");

    if (data) {
      if (userEl && typeof data.cas_username === "string") {
        userEl.value = data.cas_username;
      }
      if (pwdEl) {
        pwdEl.value = "";
        pwdEl.placeholder = data.cas_has_password
          ? "已加密保存（留空则使用已保存密码）"
          : "统一认证密码";
      }
      if (clearBtn) {
        clearBtn.style.display = data.cas_has_password ? "inline-flex" : "none";
      }
      if (loginBtn) {
        loginBtn.textContent = data.cas_auto_login ? "重新验证并更新" : "登录并启用自动续期";
      }
      if (data.syncStatusText) {
        const syncEl = document.getElementById("sync-status-line");
        if (syncEl) syncEl.textContent = data.syncStatusText;
      }
    }

    if (statusEl) {
      if (statusText) {
        statusEl.textContent = statusText;
      } else if (data && data.cas_auto_login) {
        statusEl.textContent = `已加密保存学号 ${data.cas_username}，支持自动静默续期`;
      } else {
        statusEl.textContent = "未配置自动续期账密（可继续使用 Firefox 扩展同步）";
      }
      statusEl.style.color = isError ? "var(--banner-err-fg)" : "";
    }
  }

  async function doCasLogin() {
    const userEl = document.getElementById("cas-username");
    const pwdEl = document.getElementById("cas-password");
    const loginBtn = document.getElementById("cas-login-btn");
    const username = (userEl?.value || "").trim();
    const password = pwdEl?.value || "";

    if (!username) {
      updateCasUi(null, "请先输入北邮学号", true);
      return;
    }

    const prevLabel = loginBtn ? loginBtn.textContent : "登录并启用自动续期";
    if (loginBtn) {
      loginBtn.disabled = true;
      loginBtn.textContent = "登录中...";
    }
    updateCasUi(null, "正在连接北邮统一认证...", false);

    try {
      const res = await window.pywebview.api.cas_login(username, password);
      if (res && res.ok) {
        updateCasUi(res.data, res.message || "统一认证登录成功", false);
      } else {
        updateCasUi(res?.data || null, res?.message || res?.error || "登录失败", true);
        if (!res?.data && loginBtn) loginBtn.textContent = prevLabel;
      }
    } catch (e) {
      updateCasUi(null, `登录失败：${String(e)}`, true);
      if (loginBtn) loginBtn.textContent = prevLabel;
    } finally {
      if (loginBtn) loginBtn.disabled = false;
    }
  }

  async function doCasClear() {
    try {
      const res = await window.pywebview.api.cas_clear();
      if (res && res.ok) {
        updateCasUi(res.data, res.message || "已清除已保存账密", false);
      }
    } catch (e) {
      updateCasUi(null, `清除失败：${String(e)}`, true);
    }
  }

  function updateUnipusUi(data, statusText, isError) {
    const userEl = document.getElementById("unipus-username");
    const pwdEl = document.getElementById("unipus-password");
    const statusEl = document.getElementById("unipus-status-line");
    const clearBtn = document.getElementById("unipus-clear-btn");
    const loginBtn = document.getElementById("unipus-login-btn");

    if (data) {
      if (userEl && typeof data.unipus_username === "string") {
        userEl.value = data.unipus_username;
      }
      if (pwdEl) {
        pwdEl.value = "";
        pwdEl.placeholder = data.unipus_has_password
          ? "已加密保存（留空则使用已保存密码）"
          : "U校园密码";
      }
      if (clearBtn) {
        clearBtn.style.display = data.unipus_has_password ? "inline-flex" : "none";
      }
      if (loginBtn) {
        loginBtn.textContent = data.unipus_auto_login ? "重新验证并更新" : "登录并接入 U校园";
      }
    }

    if (statusEl) {
      if (statusText) {
        statusEl.textContent = statusText;
        statusEl.style.color = isError ? "var(--banner-err-fg)" : "";
      } else if (data && data.unipus_auto_login) {
        if (data.unipus_auth_state === "expired" && data.unipus_last_error) {
          statusEl.textContent = `U校园登录异常：${data.unipus_last_error}`;
          statusEl.style.color = "var(--banner-err-fg)";
        } else {
          statusEl.textContent = `已接入 U校园账号 ${data.unipus_username}，支持自动静默续期`;
          statusEl.style.color = "";
        }
      } else {
        statusEl.textContent = "未接入 U校园（配置后将自动合并至待办看板）";
        statusEl.style.color = "";
      }
    }
  }

  async function doUnipusLogin() {
    const userEl = document.getElementById("unipus-username");
    const pwdEl = document.getElementById("unipus-password");
    const loginBtn = document.getElementById("unipus-login-btn");
    const username = (userEl?.value || "").trim();
    const password = pwdEl?.value || "";

    if (!username) {
      updateUnipusUi(null, "请先输入 U校园账号或手机号", true);
      return;
    }

    const prevLabel = loginBtn ? loginBtn.textContent : "登录并接入 U校园";
    if (loginBtn) {
      loginBtn.disabled = true;
      loginBtn.textContent = "登录中...";
    }
    updateUnipusUi(null, "正在连接 U校园认证...", false);

    try {
      const res = await window.pywebview.api.unipus_login(username, password);
      if (res && res.ok) {
        updateUnipusUi(res.data, res.message || "U校园登录成功", false);
      } else {
        updateUnipusUi(res?.data || null, res?.message || res?.error || "登录失败", true);
        if (!res?.data && loginBtn) loginBtn.textContent = prevLabel;
      }
    } catch (e) {
      updateUnipusUi(null, `登录失败：${String(e)}`, true);
      if (loginBtn) loginBtn.textContent = prevLabel;
    } finally {
      if (loginBtn) loginBtn.disabled = false;
    }
  }

  async function doUnipusClear() {
    try {
      const res = await window.pywebview.api.unipus_clear();
      if (res && res.ok) {
        updateUnipusUi(res.data, res.message || "已清除 U校园账密", false);
      }
    } catch (e) {
      updateUnipusUi(null, `清除失败：${String(e)}`, true);
    }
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
      close_action: closeActionChoice,
      check_updates: getToggle("tog-check-updates"),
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
      updateCloseActionSeg(data.close_action || "ask");
      setToggle("tog-check-updates", data.check_updates !== false);
      const updDesc = document.getElementById("update-desc");
      if (updDesc && data.app_version) {
        updDesc.textContent = `检测到 GitHub 新版本时推送桌面通知（当前版本 v${data.app_version}）`;
      }
      setToggle("tog-new-hw", !!data.notify_new_homework);
      document.getElementById("reminder-input").value = data.reminder_spec || "48h, 24h, 6h, 1h";
      setToggle("tog-cas", !!data.notify_auth_expired);
      setToggle("tog-noproxy", !!data.disable_system_proxy);

      const mins = String(data.refresh_interval_minutes || 30);
      document.getElementById("poll-input").value = mins;
      updatePollChips(mins);

      document.getElementById("sync-status-line").textContent = data.syncStatusText || "";
      updateCasUi(data, "", false);
      updateUnipusUi(data, "", false);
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
