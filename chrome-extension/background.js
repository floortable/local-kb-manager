import {articleNumber} from "./match.mjs";

const host = "org.local_kb_manager.queue";

async function check(tabId, address) {
  if (!address || !/^https?:\/\//i.test(address)) return;
  const settings = await chrome.storage.local.get("config");
  const config = settings.config;
  let number;
  try {
    if (config?.enabled) number = articleNumber(config.template, address);
  } catch {
    return;
  }
  if (!number) {
    await chrome.action.setBadgeText({tabId, text: ""}).catch(() => {});
    return;
  }
  let text, title;
  try {
    const result = await chrome.runtime.sendNativeMessage(host, {
      number, imported: config.imported, queue: config.queue,
    });
    [text, title] = {
      imported: ["OK", "取り込み済み"],
      queued: ["+", "未取り込み・追記済み"],
      pending: ["+", "未取り込み・キューに登録済み"],
      error: ["!", "ファイル確認に失敗。設定と権限を確認してください。"],
    }[result.status];
  } catch {
    [text, title] = ["!", "ローカルヘルパーに接続できません。"];
  }
  const current = await chrome.tabs.get(tabId).catch(() => null);
  if (current?.url === address) {
    await chrome.action.setBadgeText({tabId, text}).catch(() => {});
    await chrome.action.setTitle({tabId, title}).catch(() => {});
  }
}

chrome.tabs.onUpdated.addListener((id, change, tab) => {
  if (change.url || change.status === "complete") void check(id, change.url || tab.url);
});
chrome.tabs.onActivated.addListener(({tabId}) => {
  void chrome.tabs.get(tabId).then(tab => check(tabId, tab.url)).catch(() => {});
});
chrome.action.onClicked.addListener(() => chrome.runtime.openOptionsPage());
