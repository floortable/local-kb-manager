import {states} from "./icons.mjs";

const number = document.querySelector("#number");
const status = document.querySelector("#status");
const detail = document.querySelector("#detail");
const refresh = document.querySelector("#refresh");
const [tab] = await chrome.tabs.query({active: true, currentWindow: true});

function display(value) {
  number.textContent = value?.number ? "KB " + value.number : "Local KB Queue";
  status.textContent = states[value?.state]?.label || "照会中";
  detail.textContent = value?.detail || "";
}

if (tab?.id == null) {
  refresh.disabled = true;
  display({state: "inactive"});
} else {
  const key = "kb-status-" + tab.id;
  const refreshStatus = () => {
    void chrome.runtime.sendMessage({type: "refresh", tabId: tab.id}).catch(() => {});
  };
  chrome.storage.session.onChanged.addListener(changes => {
    if (changes[key]) display(changes[key].newValue);
  });
  display((await chrome.storage.session.get(key))[key]);
  refresh.addEventListener("click", refreshStatus);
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
  const {config} = await chrome.storage.local.get("config");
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
