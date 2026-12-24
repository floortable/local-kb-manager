import {articleNumber} from "./match.mjs";

const host = "org.local_kb_manager.queue";

async function lookup(server, number) {
  const url = new URL("/api/v1/inventory", server);
  url.searchParams.set("number", number);
  const response = await fetch(url, {cache: "no-store", redirect: "error", signal: AbortSignal.timeout(5000)});
  if (!response.ok) throw new Error("Inventory request failed");
  const data = await response.json();
  if (data.article_number !== number ||
      !(data.imported === true ? data.item?.article_number === number : data.imported === false && data.item === null)) {
    throw new Error("Invalid inventory response");
  }
  return data;
}

async function appendShared(config, number, updatedAt) {
  const url = new URL("/api/v1/queue", config.server);
  const response = await fetch(url, {
    method: "POST", cache: "no-store", redirect: "error", signal: AbortSignal.timeout(5000),
    headers: {"Content-Type": "application/json", Authorization: "Bearer " + config.queueToken},
    body: JSON.stringify({number, updated_at: updatedAt}),
  });
  if (!response.ok) throw new Error("Queue request failed");
  return response.json();
}

async function readPageUpdate(tabId, address, selector) {
  const [injection] = await chrome.scripting.executeScript({
    target: {tabId},
    args: [address, selector],
    func: async (expectedAddress, dateSelector) => {
      for (let attempt = 0; attempt < 12 && location.href === expectedAddress; attempt++) {
        const matches = document.querySelectorAll(dateSelector);
        if (matches.length === 1) {
          const node = matches[0];
          const value = (node.getAttribute("datetime") || node.textContent).trim()
            .replace(/^(?:last updated|updated time|updated at|更新日時)\s*[:：]\s*/i, "")
            .replace(/\s+/g, " ");
          if (value && value.length <= 128) return value;
        }
        await new Promise(resolve => setTimeout(resolve, 250));
      }
      return null;
    },
  });
  return injection?.result ?? null;
}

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
    const data = await lookup(config.server, number);
    if (data.imported) {
      const updated = data.item.updated_at || data.item.updated_raw || "不明";
      [text, title] = ["OK", "取り込み済み・KB更新 " + updated];
      if (config.queueToken && config.updatedSelector) {
        try {
          const pageUpdated = await readPageUpdate(tabId, address, config.updatedSelector);
          if (!pageUpdated) {
            [text, title] = ["?", "ページの更新日時を確認できません。"];
          } else {
            const result = await appendShared(config, number, pageUpdated);
            [text, title] = {
              imported: [text, title],
              not_comparable: ["?", "更新日時を比較できません。日付形式とタイムゾーンを確認してください。"],
              refresh_queued: ["↻", "更新あり・再取得を依頼済み"],
              refresh_pending: ["↻", "更新あり・再取得キューに登録済み"],
            }[result.status];
          }
        } catch {
          [text, title] = ["!", "更新確認に失敗しました。ページのアクセス許可と共有キュー設定を確認してください。"];
        }
      }
    } else {
      try {
        const result = config.queueToken ? await appendShared(config, number) :
          await chrome.runtime.sendNativeMessage(host, {number, queue: config.queue});
        [text, title] = {
          imported: ["OK", "取り込み済み"],
          queued: ["+", "未取り込み・追記済み"],
          pending: ["+", "未取り込み・キューに登録済み"],
          error: ["!", "追記に失敗。ファイルの設定と権限を確認してください。"],
        }[result.status];
      } catch {
        [text, title] = ["!", config.queueToken ? "共有キューへの追記に失敗しました。" :
          "ローカルヘルパーに接続できません。"];
      }
    }
  } catch {
    [text, title] = ["!", "Local KBに照会できません。接続先とアクセス許可を確認してください。"];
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
