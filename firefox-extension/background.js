const DEFAULT_DESKTOP_URL = "http://127.0.0.1:28765";
const UCLOUD_ENTRY_URL = "https://ucloud.bupt.edu.cn/";
const RENEW_COOLDOWN_MS = 3 * 60 * 1000;

let lastTokenSignature = "";
let lastSyncAtMs = 0;
let cachedHomeUrl = "";
let renewInProgress = false;
let lastRenewAttemptMs = 0;
let activeRenewResolve = null;

async function getDesktopUrl() {
  const res = await browser.storage.local.get(["desktopUrl", "cachedHomeUrl"]);
  if (res.cachedHomeUrl) {
    cachedHomeUrl = res.cachedHomeUrl;
  }
  return (res.desktopUrl || DEFAULT_DESKTOP_URL).replace(/\/+$/, "");
}

async function setState(patch) {
  await browser.storage.local.set(patch);
}

async function fetchJsonWithTimeout(url, options = {}, timeoutMs = 4000) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const resp = await fetch(url, { ...options, signal: controller.signal });
    const data = await resp.json().catch(() => ({}));
    return { ok: resp.ok, status: resp.status, data };
  } finally {
    clearTimeout(timer);
  }
}

function hasUserToken(authorization, bladeAuth) {
  if (bladeAuth && bladeAuth.trim()) return true;
  return Boolean(authorization && authorization.trim().toLowerCase().startsWith("bearer "));
}

async function pushTokenToDesktop(authorization, bladeAuth, source) {
  if (!hasUserToken(authorization, bladeAuth)) {
    return false;
  }
  const signature = `${authorization || ""}||${bladeAuth || ""}`;
  const now = Date.now();
  if (signature === lastTokenSignature && now - lastSyncAtMs < 15000) {
    if (activeRenewResolve) {
      activeRenewResolve({ ok: true, reason: "synced" });
    }
    return true;
  }

  const desktopUrl = await getDesktopUrl();
  try {
    const res = await fetchJsonWithTimeout(
      `${desktopUrl}/api/sync-token`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          authorization: authorization || "",
          bladeAuth: bladeAuth || "",
          homeUrl: cachedHomeUrl || "",
          source: source || "firefox",
          timestamp: now,
        }),
      },
      4000
    );

    if (res.ok) {
      lastTokenSignature = signature;
      lastSyncAtMs = now;
      await setState({
        desktopOnline: true,
        lastSyncAt: new Date(now).toLocaleString("zh-CN", { hour12: false }),
        lastSyncError: "",
      });
      if (activeRenewResolve) {
        activeRenewResolve({ ok: true, reason: "synced" });
      }
      return true;
    }
    await setState({
      desktopOnline: false,
      lastSyncError: `HTTP ${res.status}`,
    });
    return false;
  } catch (err) {
    await setState({
      desktopOnline: false,
      lastSyncError: String(err && err.message ? err.message : err),
    });
    return false;
  }
}

browser.webRequest.onBeforeSendHeaders.addListener(
  (details) => {
    if (!details.requestHeaders) return;
    let authorization = "";
    let bladeAuth = "";
    for (const h of details.requestHeaders) {
      const name = (h.name || "").toLowerCase();
      if (name === "authorization" && h.value) {
        authorization = h.value;
      } else if (name === "blade-auth" && h.value) {
        bladeAuth = h.value;
      }
    }
    if (!hasUserToken(authorization, bladeAuth)) return;
    pushTokenToDesktop(authorization, bladeAuth, "firefox-webrequest");
  },
  { urls: ["https://apiucloud.bupt.edu.cn/*"] },
  ["requestHeaders"]
);

browser.tabs.onUpdated.addListener((tabId, changeInfo, tab) => {
  const url = changeInfo.url || (tab && tab.url) || "";
  if (url.startsWith("https://ucloud.bupt.edu.cn/uclass/#/student/homePage") && url.includes("roleId=")) {
    cachedHomeUrl = url;
    setState({ cachedHomeUrl: url });
  }
});

async function reportRenewResult(status, detail) {
  const desktopUrl = await getDesktopUrl();
  try {
    await fetchJsonWithTimeout(
      `${desktopUrl}/api/renew-result`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ status, detail, timestamp: Date.now() }),
      },
      4000
    );
  } catch (_) {
    // Ignore when desktop app is offline.
  }
}

async function attemptSilentRenew(manual = false) {
  if (renewInProgress) {
    return { ok: false, reason: "already_running" };
  }
  const now = Date.now();
  if (!manual && now - lastRenewAttemptMs < RENEW_COOLDOWN_MS) {
    return { ok: false, reason: "cooldown" };
  }

  renewInProgress = true;
  lastRenewAttemptMs = now;
  let renewTabId = null;

  try {
    const targetUrl = cachedHomeUrl || UCLOUD_ENTRY_URL;
    const tab = await browser.tabs.create({ url: targetUrl, active: false });
    renewTabId = tab.id;

    const outcome = await new Promise((resolve) => {
      let settled = false;
      let authSeenAt = 0;

      const finish = (result) => {
        if (settled) return;
        settled = true;
        clearTimeout(overallTimer);
        clearInterval(pollTimer);
        activeRenewResolve = null;
        resolve(result);
      };

      activeRenewResolve = finish;

      const overallTimer = setTimeout(() => {
        finish({ ok: false, reason: "timeout" });
      }, 15000);

      const pollTimer = setInterval(async () => {
        try {
          const currentTab = await browser.tabs.get(renewTabId);
          const curUrl = currentTab.url || "";
          if (curUrl.startsWith("https://auth.bupt.edu.cn/") && currentTab.status === "complete") {
            if (!authSeenAt) {
              authSeenAt = Date.now();
            } else if (Date.now() - authSeenAt > 1800) {
              // Stayed on CAS login page after load -> SSO expired, manual login required.
              finish({ ok: false, reason: "cas_login_required", url: curUrl });
            }
          } else {
            authSeenAt = 0;
          }
        } catch (_) {
          finish({ ok: false, reason: "tab_closed" });
        }
      }, 600);
    });

    if (renewTabId !== null) {
      await browser.tabs.remove(renewTabId).catch(() => {});
      renewTabId = null;
    }

    if (outcome.ok) {
      await reportRenewResult("renewed", "Silent renewal succeeded");
    } else if (outcome.reason === "cas_login_required") {
      await reportRenewResult("cas_login_required", outcome.url || "CAS login required");
    } else {
      await reportRenewResult(outcome.reason || "error", "Silent renewal did not complete");
    }

    return outcome;
  } finally {
    if (renewTabId !== null) {
      await browser.tabs.remove(renewTabId).catch(() => {});
    }
    activeRenewResolve = null;
    renewInProgress = false;
  }
}

async function pollDesktopStatus() {
  const desktopUrl = await getDesktopUrl();
  try {
    const res = await fetchJsonWithTimeout(`${desktopUrl}/api/status`, { method: "GET" }, 3000);
    if (!res.ok) {
      await setState({ desktopOnline: false });
      return;
    }
    await setState({ desktopOnline: true });
    if (res.data && res.data.needRenew) {
      await attemptSilentRenew(Boolean(res.data.forceRenew));
    }
  } catch (_) {
    await setState({ desktopOnline: false });
  }
}

browser.alarms.create("pollDesktopStatus", { periodInMinutes: 1 });
browser.alarms.onAlarm.addListener((alarm) => {
  if (alarm.name === "pollDesktopStatus") {
    pollDesktopStatus();
  }
});

browser.runtime.onMessage.addListener((msg) => {
  if (!msg || !msg.type) return;
  if (msg.type === "manualRenew") {
    return attemptSilentRenew(true);
  }
  if (msg.type === "checkDesktop") {
    return pollDesktopStatus().then(() => browser.storage.local.get(null));
  }
  if (msg.type === "openUcloud") {
    return browser.tabs.create({ url: cachedHomeUrl || UCLOUD_ENTRY_URL, active: true });
  }
});

pollDesktopStatus();
