import {compileTemplates, targetOrigins} from "./match.mjs";
import {drawIcon, states} from "./icons.mjs";

const form = document.querySelector("#settings");
const message = document.querySelector("#message");
const {config} = await chrome.storage.local.get("config");
const fields = ["template", "server", "queue", "queueToken", "updatedSelector", "nickname",
  "bodySelector", "productsSelector", "excludeSelector"];
for (const name of fields) {
  form.elements[name].value = config?.[name] || "";
}
form.elements.enabled.checked = config?.enabled === true;
form.elements.autoQueue.checked = config?.autoQueue !== false;
form.elements.debug.checked = config?.debug === true;
form.elements.captureMode.value = !config || config.captureMode === "body" ? "body" : "queue";
if (!config) form.elements.bodySelector.value = "article";
const legend = document.querySelector("#legend");
for (const [state, {label}] of Object.entries(states)) {
  const item = document.createElement("li");
  const canvas = document.createElement("canvas");
  canvas.width = canvas.height = 24;
  canvas.setAttribute("aria-hidden", "true");
  canvas.getContext("2d").putImageData(drawIcon(state, 24), 0, 0);
  item.append(canvas, " " + label);
  legend.append(item);
}
form.addEventListener("submit", async event => {
  event.preventDefault();
  try {
    const data = new FormData(form);
    const settings = Object.fromEntries(fields.map(name => [name, data.get(name).trim()]));
    settings.enabled = data.has("enabled");
    settings.autoQueue = data.has("autoQueue");
    settings.debug = data.has("debug");
    settings.captureMode = data.get("captureMode") === "body" ? "body" : "queue";
    const targets = compileTemplates(settings.template);
    for (const selector of [settings.bodySelector, settings.productsSelector, settings.updatedSelector,
      settings.excludeSelector]) {
      if (selector) document.querySelector(selector);
    }
    if (settings.captureMode === "body" && (!settings.bodySelector || !settings.queueToken)) {
      throw new Error("本文の自動連携には本文のCSSセレクターと共有キューのトークンが必要です。");
    }
    if (settings.updatedSelector) {
      if (!settings.queueToken) throw new Error("更新確認には共有キューのトークンが必要です。");
    }
    if (!settings.queueToken && (!settings.queue.startsWith("/") || !settings.queue.endsWith(".txt"))) {
      throw new Error("追記先の .txt ファイルを絶対パスで指定してください。");
    }
    const server = new URL(settings.server);
    if (!["http:", "https:"].includes(server.protocol) || server.username || server.password ||
        server.pathname !== "/" || server.search || server.hash) {
      throw new Error("Local KBのURLは http(s)://ホスト:ポート の形で指定してください。");
    }
    settings.server = server.origin;
    const origin = url => url.protocol + "//" + url.hostname + "/*";
    const origins = new Set([origin(server), ...targetOrigins(targets)]);
    if (settings.enabled && !await chrome.permissions.request({
      origins: [...origins],
    })) {
      throw new Error("設定したホストへのアクセスを許可してください。");
    }
    await chrome.storage.local.set({config: settings});
    const current = await chrome.permissions.getAll();
    const obsolete = (current.origins || []).filter(pattern => !settings.enabled || !origins.has(pattern));
    if (obsolete.length) await chrome.permissions.remove({origins: obsolete});
    message.textContent = "設定をこのChromeプロファイルに保存しました。";
  } catch (error) {
    message.textContent = error.message;
  }
});
