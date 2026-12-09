(function () {
  "use strict";

  let currentState = null;
  let expandedId = null;
  let lastListSignature = "";
  const detailCache = new Map();
  const loadingIds = new Set();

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

    const header = document.getElementById("board-header");
    header.addEventListener("mousedown", (e) => {
      if (e.button !== 0) return;
      if (e.target.closest("button, a, input")) return;
      e.preventDefault();
      if (window.pywebview && window.pywebview.api) {
        window.pywebview.api.start_drag();
      }
    });

    document.getElementById("pin-btn").addEventListener("click", () => {
      window.pywebview?.api?.toggle_pin();
    });
    document.getElementById("min-btn").addEventListener("click", () => {
      window.pywebview?.api?.minimize_board();
    });
    document.getElementById("close-btn").addEventListener("click", () => {
      window.pywebview?.api?.hide_board();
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
    document.getElementById("settings-btn").addEventListener("click", () => {
      window.pywebview?.api?.open_settings();
    });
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
      pinBtn.textContent = "已置顶";
    } else {
      pinBtn.classList.remove("pinned");
      pinBtn.textContent = "置顶";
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
    if (state.lastError && state.authState !== "expired") {
      sub.textContent = state.shortError || state.lastError;
      sub.classList.add("error");
    } else {
      sub.textContent = `待办 ${state.assignments.length} 项 · 上次更新 ${state.lastSyncClock}`;
      sub.classList.remove("error");
    }
  }

  function buildListSignature(state) {
    return (
      state.authState +
      "|" +
      state.assignments.map((a) => `${a.id}:${a.course}:${a.title}:${a.deadline}`).join(";")
    );
  }

  function renderDetailInner(aid, detailBox) {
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

    const actRow = document.createElement("div");
    actRow.className = "detail-actions";
    const openBtn = document.createElement("button");
    openBtn.type = "button";
    openBtn.className = "btn btn-primary btn-sm";
    openBtn.textContent = "打开云邮";
    openBtn.addEventListener("click", (e) => {
      e.stopPropagation();
      window.pywebview?.api?.open_ucloud();
    });
    actRow.appendChild(openBtn);
    detailBox.appendChild(actRow);
  }

  async function ensureDetailLoaded(aid) {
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
      due.className = "card-due";
      due.textContent = `截止时间：${item.dueClock}`;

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
  };

  async function init() {
    bindWindowChrome();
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
