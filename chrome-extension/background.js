import {articleNumber, articleSourceURL} from "./match.mjs";
import {drawIcon, states} from "./icons.mjs";
import {readArticlePage} from "./capture-page.mjs";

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
  if (!response.ok) throw httpError(response, "Local KBの照会に失敗しました");
  const data = await response.json();
  if (data.article_number !== number || !Object.hasOwn(states, data.status) ||
      !(data.imported === true ? data.item?.article_number === number : data.imported === false && data.item === null)) {
    throw new Error("Invalid inventory response");
  }
  return data;
}

function httpError(response, message) {
  const error = new Error(message);
  error.httpStatus = response.status;
  return error;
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
  if (!response.ok) throw httpError(response, response.status === 401 ?
    "共有キューのトークンを確認してください" : "Local KBが連携を受け付けませんでした");
  return response.json();
}

async function capturePage(tabId, address, config, debug) {
  const [injection] = await chrome.scripting.executeScript({
    target: {tabId},
    args: [address, config.bodySelector, config.productsSelector || "", config.excludeSelector || ""],
    func: readArticlePage,
  });
  const {code, matches, characters, productCount, article} = injection?.result || {code: "no_result"};
  debug("extract", {code, matches, characters, productCount});
  if (article) return article;
  const messages = {
    multiple_bodies: "本文のCSSセレクターが複数の要素に一致しています",
    invalid_container: "ページ全体ではなく記事本文の要素を指定してください",
    invalid_selector: "CSSセレクターの書式を確認してください",
    login_form: "ログインを完了してから記事を開き直してください",
    missing_title: "記事の見出しを取得できませんでした",
    too_large: "タイトルまたは本文が送信上限を超えています",
  };
  throw new Error(messages[code] || "記事本文が見つかりません。本文のCSSセレクターを確認してください");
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

async function check(tabId, address, recapture = false) {
  const generation = Symbol();
  checkGeneration.set(tabId, generation);
  if (!address || !/^https?:\/\//i.test(address)) {
    await Promise.allSettled([chrome.storage.session.remove("kb-debug-" + tabId), show(tabId, "inactive")]);
    return;
  }
  const settings = await chrome.storage.local.get("config");
  const config = settings.config;
  const trace = config?.debug === true ? {
    at: new Date().toISOString(), mode: config.captureMode === "body" ? "body" : "queue",
    automatic: config.autoQueue !== false, stages: [],
  } : null;
  const debug = (stage, data) => trace?.stages.push({stage, ...data});
  const saveTrace = () => trace && chrome.storage.session.set({["kb-debug-" + tabId]: trace});
  let number;
  try {
    if (config?.enabled) number = articleNumber(config.template, address);
  } catch {
    number = null;
  }
  if (!number) {
    if (checkGeneration.get(tabId) === generation) {
      debug("match", {matched: false});
      await Promise.allSettled([saveTrace(), show(tabId, "inactive")]);
    }
    return;
  }
  let state = "error";
  let detail = "";
  let phase = "inventory";
  try {
    if (checkGeneration.get(tabId) !== generation) return;
    debug("match", {matched: true});
    await show(tabId, "checking", "", number);
    let data = await lookup(config.server, number);
    let pageUpdated;
    state = data.status;
    debug("inventory", {status: state});
    if (data.imported && config.updatedSelector) {
      phase = "update";
      pageUpdated = await readPageUpdate(tabId, address, config.updatedSelector);
      state = data.recapture_requested ? "update_queued" : pageUpdated ? (await lookup(config.server, number, pageUpdated)).status : "update_unknown";
      debug("update", {found: Boolean(pageUpdated), status: state});
    }
    if (checkGeneration.get(tabId) !== generation) return;
    const needsArticle = state === "missing" || state === "update_available";
    if (config.captureMode === "body" &&
        (recapture || ((config.autoQueue !== false || data.recapture_requested) &&
          (needsArticle || state === "queued" || state === "update_queued")))) {
      phase = "extract";
      if (!config.bodySelector || !config.queueToken) {
        throw new Error("本文のCSSセレクターと共有キューのトークンを設定してください");
      }
      const tab = await chrome.tabs.get(tabId);
      if (tab.url !== address || tab.status === "loading" || checkGeneration.get(tabId) !== generation) return;
      await show(tabId, "checking", "記事本文を確認して登録中", number);
      const article = await capturePage(tabId, address, config, debug);
      if (!pageUpdated && config.updatedSelector) {
        phase = "update";
        pageUpdated = await readPageUpdate(tabId, address, config.updatedSelector);
        debug("update", {found: Boolean(pageUpdated)});
      }
      const current = await chrome.tabs.get(tabId);
      if (current.url !== address || checkGeneration.get(tabId) !== generation) return;
      phase = "capture";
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
      debug("capture", {status: state});
    } else if (config.autoQueue !== false && needsArticle) {
      phase = "queue";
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
      debug("queue", {status: state});
    }
    if (!detail && data.item) detail = "保存版のKB更新 " + (data.item.updated_at || data.item.updated_raw || "不明");
  } catch (error) {
    debug("error", {phase, httpStatus: error?.httpStatus});
    state = "error";
    detail = error.message || "Local KBへの接続先、ページのアクセス許可、連携設定を確認してください";
  }
  const current = await chrome.tabs.get(tabId).catch(() => null);
  if (current?.url === address && checkGeneration.get(tabId) === generation) {
    debug("done", {status: state});
    await Promise.allSettled([saveTrace(), show(tabId, state, detail, number)]);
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
  if (sender.url !== chrome.runtime.getURL("popup.html") || !["refresh", "recapture"].includes(message?.type) ||
      !Number.isInteger(message.tabId)) return;
  void chrome.tabs.get(message.tabId).then(tab => check(tab.id, tab.url, message.type === "recapture")).catch(() => {});
  respond({ok: true});
});
chrome.tabs.onRemoved.addListener(id => {
  checkGeneration.delete(id);
  void chrome.storage.session.remove(["kb-status-" + id, "kb-debug-" + id]);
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
  if (area !== "local" || !changes.config) return;
  if (changes.config.oldValue?.debug && !changes.config.newValue?.debug) {
    void chrome.storage.session.get(null).then(items =>
      chrome.storage.session.remove(Object.keys(items).filter(key => key.startsWith("kb-debug-"))));
  }
  void refreshOpenTabs();
});
