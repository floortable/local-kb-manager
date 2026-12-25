import {states} from "./icons.mjs";

const number = document.querySelector("#number");
const status = document.querySelector("#status");
const detail = document.querySelector("#detail");
const recapture = document.querySelector("#recapture");
const refresh = document.querySelector("#refresh");
const {config} = await chrome.storage.local.get("config");
const [tab] = await chrome.tabs.query({active: true, currentWindow: true});

const localKB = document.querySelector("#local-kb");
try {
  const server = new URL(config?.server);
  if (["http:", "https:"].includes(server.protocol) && !server.username && !server.password) {
    localKB.href = new URL("/", server);
    localKB.hidden = false;
  }
} catch {
  // The link appears when the connection has been configured.
}

function display(value) {
  number.textContent = value?.number ? "KB " + value.number : "Local KB Queue";
  status.textContent = states[value?.state]?.label || "照会中";
  detail.textContent = value?.detail || "";
  recapture.hidden = config?.captureMode !== "body" || !value?.number;
  recapture.disabled = value?.state === "checking";
}

if (tab?.id == null) {
  refresh.disabled = true;
  display({state: "inactive"});
} else {
  const key = "kb-status-" + tab.id;
  const traceKey = "kb-debug-" + tab.id;
  const debug = document.querySelector("#debug");
  const trace = document.querySelector("#trace");
  debug.hidden = config?.debug !== true;
  const displayTrace = value => {
    trace.value = value ? JSON.stringify(value, null, 2) : "再確認すると診断結果が表示されます。";
    document.querySelector("#copy-trace").disabled = !value;
  };
  const refreshStatus = () => {
    void chrome.runtime.sendMessage({type: "refresh", tabId: tab.id}).catch(() => {});
  };
  chrome.storage.session.onChanged.addListener(changes => {
    if (changes[key]) display(changes[key].newValue);
    if (!debug.hidden && changes[traceKey]) displayTrace(changes[traceKey].newValue);
  });
  const session = await chrome.storage.session.get(debug.hidden ? key : [key, traceKey]);
  display(session[key]);
  if (!debug.hidden) displayTrace(session[traceKey]);
  document.querySelector("#copy-trace").addEventListener("click", async event => {
    const button = event.currentTarget;
    try {
      await navigator.clipboard.writeText(trace.value);
      button.textContent = "コピー済み";
    } catch {
      trace.select();
    }
  });
  refresh.addEventListener("click", refreshStatus);
  recapture.addEventListener("click", () => {
    recapture.disabled = true;
    void chrome.runtime.sendMessage({type: "recapture", tabId: tab.id}).catch(() => {
      recapture.disabled = false;
      detail.textContent = "再取得を開始できませんでした";
    });
  });
  refreshStatus();
}
document.querySelector("#settings").addEventListener("click", () => chrome.runtime.openOptionsPage());

function newer(candidate, installed) {
  if (typeof candidate !== "string" || !/^\d{1,5}(?:\.\d{1,5}){0,3}$/.test(candidate)) return false;
  const a = candidate.split(".").map(Number);
  const b = installed.split(".").map(Number);
  for (let i = 0; i < 4; i++) {
    const difference = (a[i] || 0) - (b[i] || 0);
    if (difference) return difference > 0;
  }
  return false;
}

async function checkRelease() {
  const version = document.querySelector("#version");
  const download = document.querySelector("#download");
  const installed = chrome.runtime.getManifest().version;
  version.textContent = "インストール済み " + installed;
  if (!config?.server) return;
  try {
    const server = new URL(config.server);
    const response = await fetch(new URL("/api/v1/extension", server), {
      cache: "no-store", redirect: "error", signal: AbortSignal.timeout(3000),
    });
    if (!response.ok) throw new Error("Version check failed");
    const {version: available} = await response.json();
    if (newer(available, installed)) {
      version.textContent += " · 新しい版 " + available;
      download.href = new URL("/downloads/local-kb-queue.zip", server);
      download.hidden = false;
    }
  } catch {
    version.textContent += " · 配布版を確認できません";
  }
}

void checkRelease();
