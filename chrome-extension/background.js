import {articleNumber, articleSourceURL} from "./match.mjs";
import {drawIcon, states} from "./icons.mjs";

const host = "org.local_kb_manager.queue";

const checkGeneration = new Map();
const iconData = state => ({16: drawIcon(state, 16), 32: drawIcon(state, 32)});
let installation;

function getInstallation() {
  installation ??= (async () => {
    const {installationId} = await chrome.storage.local.get("installationId");
    if (installationId) return installationId;
    const id = crypto.randomUUID();
    await chrome.storage.local.set({installationId: id});
    return id;
  })();
  return installation;
}

void chrome.action.setIcon({imageData: iconData("inactive")}).catch(() => {});

async function show(tabId, state, detail = "", number = null) {
  const title = states[state].label + (detail ? " · " + detail : "");
  await Promise.allSettled([
    chrome.action.setBadgeText({tabId, text: ""}),
    chrome.action.setIcon({tabId, imageData: iconData(state)}),
    chrome.action.setTitle({tabId, title}),
    chrome.storage.session.set({["kb-status-" + tabId]: {state, detail, number}}),
  ]);
}

async function lookup(server, number, updatedAt) {
  const url = new URL("/api/v1/inventory", server);
  url.searchParams.set("number", number);
  if (updatedAt) url.searchParams.set("source_updated", updatedAt);
  const response = await fetch(url, {cache: "no-store", redirect: "error", signal: AbortSignal.timeout(5000)});
  if (!response.ok) throw new Error("Inventory request failed");
  const data = await response.json();
  if (data.article_number !== number || !Object.hasOwn(states, data.status) ||
      !(data.imported === true ? data.item?.article_number === number : data.imported === false && data.item === null)) {
    throw new Error("Invalid inventory response");
  }
  return data;
}

async function sendShared(config, path, article) {
  const url = new URL(path, config.server);
  const response = await fetch(url, {
    method: "POST", cache: "no-store", redirect: "error", signal: AbortSignal.timeout(10000),
    headers: {"Content-Type": "application/json", Authorization: "Bearer " + config.queueToken},
    body: JSON.stringify({
      ...article, installation_id: await getInstallation(), nickname: config.nickname || "",
      extension_version: chrome.runtime.getManifest().version,
    }),
  });
  if (!response.ok) throw new Error(response.status === 401 ?
    "共有キューのトークンを確認してください" : "Local KBが連携を受け付けませんでした");
  return response.json();
}

async function capturePage(tabId, address, config) {
  const [injection] = await chrome.scripting.executeScript({
    target: {tabId},
    args: [address, config.bodySelector, config.productsSelector || ""],
    func: async (expected, bodySelector, productsSelector) => {
      for (let attempt = 0; attempt < 12 && location.href === expected; attempt++) {
        const nodes = document.querySelectorAll(bodySelector);
        const root = nodes.length === 1 ? nodes[0] : null;
        if (root && root !== document.body && root !== document.documentElement &&
            root.getClientRects().length && getComputedStyle(root).visibility === "visible" &&
            !document.querySelector('input[type="password"]')) {
          const body = root.innerText?.trim();
          const title = (root.querySelector("h1")?.innerText ||
            document.querySelector("h1")?.innerText || document.title).trim();
          if (title && body && !/^(?:loading[. …]*|読み込み中[. …]*)$/i.test(body)) {
            if (body.length > 500000 || title.length > 1024) return {tooLarge: true};
            const products = productsSelector
              ? [...new Set([...document.querySelectorAll(productsSelector)]
                  .map(node => node.innerText?.trim()).filter(Boolean))]
              : [];
            return {title, body, products: products.length ? products : null};
          }
        }
        await new Promise(resolve => setTimeout(resolve, 250));
      }
      return null;
    },
  });
  if (injection?.result?.tooLarge) throw new Error("タイトルまたは本文が送信上限を超えています");
  if (!injection?.result) throw new Error("記事本文が見つかりません。本文のCSSセレクターを確認してください");
  return injection.result;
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
  const generation = Symbol();
  checkGeneration.set(tabId, generation);
  if (!address || !/^https?:\/\//i.test(address)) return show(tabId, "inactive");
  const settings = await chrome.storage.local.get("config");
  const config = settings.config;
  let number;
  try {
    if (config?.enabled) number = articleNumber(config.template, address);
  } catch {
    number = null;
  }
  if (!number) {
    if (checkGeneration.get(tabId) === generation) await show(tabId, "inactive");
    return;
  }
  let state = "error";
  let detail = "";
  try {
    if (checkGeneration.get(tabId) !== generation) return;
    await show(tabId, "checking", "", number);
    let data = await lookup(config.server, number);
    let pageUpdated;
    state = data.status;
    if (data.imported && config.updatedSelector) {
      pageUpdated = await readPageUpdate(tabId, address, config.updatedSelector);
      state = pageUpdated ? (await lookup(config.server, number, pageUpdated)).status : "update_unknown";
    }
    if (checkGeneration.get(tabId) !== generation) return;
    const needsArticle = state === "missing" || state === "update_available";
    if (config.autoQueue !== false && config.captureMode === "body" &&
        (needsArticle || state === "queued" || state === "update_queued")) {
      if (!config.bodySelector || !config.queueToken) {
        throw new Error("本文のCSSセレクターと共有キューのトークンを設定してください");
      }
      const tab = await chrome.tabs.get(tabId);
      if (tab.url !== address || tab.status === "loading" || checkGeneration.get(tabId) !== generation) return;
      await show(tabId, "checking", "記事本文を確認して登録中", number);
      const article = await capturePage(tabId, address, config);
      if (!pageUpdated && config.updatedSelector) {
        pageUpdated = await readPageUpdate(tabId, address, config.updatedSelector);
      }
      const current = await chrome.tabs.get(tabId);
      if (current.url !== address || checkGeneration.get(tabId) !== generation) return;
      const result = await sendShared(config, "/api/v1/extension/capture", {
        ...article, number, updated_at: pageUpdated, url: articleSourceURL(config.template, address, number),
      });
      state = {initial: "imported", updated: "imported", unchanged: "imported", stale: "imported",
        historical: "imported", unverified_update: "update_unknown"}[result.status] || "error";
      detail = {
        initial: "本文をLocal KBに登録しました", updated: "変更をLocal KBに登録しました",
        unchanged: "同じ内容が保存済みです", stale: "Local KBには新しい版があります",
        historical: "本文を履歴に保存しました",
        unverified_update: "更新日時を確認できないため保存済みの版を保持しました",
      }[result.status] || "Local KBの登録結果を確認してください";
    } else if (config.autoQueue !== false && needsArticle) {
      await show(tabId, state, "", number);
      if (checkGeneration.get(tabId) !== generation) return;
      const result = config.queueToken ? await sendShared(config, "/api/v1/queue", {
        number, updated_at: pageUpdated,
      }) :
        await chrome.runtime.sendNativeMessage(host, {number, queue: config.queue});
      state = {
        imported: "imported", queued: "queued", pending: "queued",
        refresh_queued: "update_queued", refresh_pending: "update_queued",
        not_comparable: "update_unknown",
      }[result.status] || "error";
    }
    if (!detail && data.item) detail = "保存版のKB更新 " + (data.item.updated_at || data.item.updated_raw || "不明");
  } catch (error) {
    state = "error";
    detail = error.message || "Local KBへの接続先、ページのアクセス許可、連携設定を確認してください";
  }
  const current = await chrome.tabs.get(tabId).catch(() => null);
  if (current?.url === address && checkGeneration.get(tabId) === generation) {
    await show(tabId, state, detail, number);
  }
}

chrome.tabs.onUpdated.addListener((id, change, tab) => {
  if (change.url || change.status === "complete") void check(id, change.url || tab.url);
  else if (change.status === "loading") void check(id, tab.pendingUrl);
});
chrome.tabs.onActivated.addListener(({tabId}) => {
  void chrome.tabs.get(tabId).then(tab => check(tabId, tab.url)).catch(() => {});
});
chrome.runtime.onMessage.addListener((message, sender, respond) => {
  if (sender.url !== chrome.runtime.getURL("popup.html") || message?.type !== "refresh" ||
      !Number.isInteger(message.tabId)) return;
  void chrome.tabs.get(message.tabId).then(tab => check(tab.id, tab.url)).catch(() => {});
  respond({ok: true});
});
chrome.tabs.onRemoved.addListener(id => {
  checkGeneration.delete(id);
  void chrome.storage.session.remove("kb-status-" + id);
});

async function refreshOpenTabs() {
  for (const tab of await chrome.tabs.query({})) {
    if (Number.isInteger(tab.id)) void check(tab.id, tab.active ? tab.url : undefined);
  }
}

chrome.runtime.onInstalled.addListener(() => void refreshOpenTabs());
chrome.runtime.onStartup.addListener(() => void refreshOpenTabs());
chrome.permissions.onRemoved.addListener(() => void refreshOpenTabs());
chrome.storage.onChanged.addListener((changes, area) => {
  if (area === "local" && changes.config) void refreshOpenTabs();
});
