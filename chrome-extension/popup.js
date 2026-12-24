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
