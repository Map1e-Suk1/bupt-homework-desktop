// ==UserScript==
// @name         BUPT 云邮作业同步助手 (油猴备选版)
// @namespace    http://127.0.0.1:28765/
// @version      1.0.0
// @description  在 Firefox/Chrome 中访问云邮时自动将 authorization 和 blade-auth 同步到本地桌面作业看板
// @match        https://ucloud.bupt.edu.cn/*
// @grant        GM_xmlhttpRequest
// @connect      127.0.0.1
// @run-at       document-start
// ==/UserScript==

(function () {
  "use strict";

  const DESKTOP_URL = "http://127.0.0.1:28765/api/sync-token";
  let lastSig = "";
  let lastSentAt = 0;

  function syncHeaders(authorization, bladeAuth) {
    if (!authorization && !bladeAuth) return;
    const sig = `${authorization || ""}||${bladeAuth || ""}`;
    const now = Date.now();
    if (sig === lastSig && now - lastSentAt < 15000) return;
    lastSig = sig;
    lastSentAt = now;

    const payload = JSON.stringify({
      authorization: authorization || "",
      bladeAuth: bladeAuth || "",
      homeUrl: location.href.includes("roleId=") ? location.href : "",
      source: "firefox-userscript",
      timestamp: now,
    });

    if (typeof GM_xmlhttpRequest === "function") {
      GM_xmlhttpRequest({
        method: "POST",
        url: DESKTOP_URL,
        headers: { "Content-Type": "application/json" },
        data: payload,
      });
    } else {
      fetch(DESKTOP_URL, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: payload,
      }).catch(() => {});
    }
  }

  const origFetch = window.fetch;
  window.fetch = function (input, init) {
    try {
      const headers = new Headers((init && init.headers) || (input && input.headers) || {});
      const auth = headers.get("authorization") || headers.get("Authorization") || "";
      const blade = headers.get("blade-auth") || headers.get("Blade-Auth") || "";
      if (auth || blade) syncHeaders(auth, blade);
    } catch (_) {}
    return origFetch.apply(this, arguments);
  };

  const origSetHeader = XMLHttpRequest.prototype.setRequestHeader;
  XMLHttpRequest.prototype.setRequestHeader = function (key, value) {
    try {
      if (!this._buptHeaders) this._buptHeaders = {};
      const low = String(key || "").toLowerCase();
      if (low === "authorization" || low === "blade-auth") {
        this._buptHeaders[low] = String(value || "");
        syncHeaders(this._buptHeaders["authorization"], this._buptHeaders["blade-auth"]);
      }
    } catch (_) {}
    return origSetHeader.apply(this, arguments);
  };
})();
