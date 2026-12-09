const desktopBadge = document.getElementById("desktopBadge");
const lastSyncEl = document.getElementById("lastSync");
const desktopUrlInput = document.getElementById("desktopUrlInput");
const msgEl = document.getElementById("msg");

function renderState(state) {
  const online = Boolean(state && state.desktopOnline);
  desktopBadge.textContent = online ? "已连接" : "未启动/未连接";
  desktopBadge.className = `badge ${online ? "ok" : "off"}`;
  lastSyncEl.textContent = (state && state.lastSyncAt) || "尚未同步";
  desktopUrlInput.value = (state && state.desktopUrl) || "http://127.0.0.1:28765";
}

async function init() {
  const state = await browser.runtime.sendMessage({ type: "checkDesktop" });
  renderState(state);
}

document.getElementById("openUcloudBtn").addEventListener("click", async () => {
  await browser.runtime.sendMessage({ type: "openUcloud" });
  window.close();
});

document.getElementById("renewBtn").addEventListener("click", async () => {
  msgEl.textContent = "正在后台尝试静默续期...";
  const res = await browser.runtime.sendMessage({ type: "manualRenew" });
  if (res && res.ok) {
    msgEl.textContent = "续期并同步成功！";
  } else if (res && res.reason === "cas_login_required") {
    msgEl.textContent = "统一认证已过期，请点「打开云邮同步」登录。";
  } else {
    msgEl.textContent = `未完成：${(res && res.reason) || "请打开云邮页面"}`;
  }
  const state = await browser.runtime.sendMessage({ type: "checkDesktop" });
  renderState(state);
});

document.getElementById("saveUrlBtn").addEventListener("click", async () => {
  const val = desktopUrlInput.value.trim() || "http://127.0.0.1:28765";
  await browser.storage.local.set({ desktopUrl: val });
  msgEl.textContent = "地址已保存";
  const state = await browser.runtime.sendMessage({ type: "checkDesktop" });
  renderState(state);
});

init();
