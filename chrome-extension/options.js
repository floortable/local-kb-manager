import {templateURL} from "./match.mjs";

const form = document.querySelector("#settings");
const message = document.querySelector("#message");
const {config} = await chrome.storage.local.get("config");
for (const name of ["template", "server", "queue", "queueToken"]) {
  form.elements[name].value = config?.[name] || "";
}
form.elements.enabled.checked = config?.enabled === true;
form.addEventListener("submit", async event => {
  event.preventDefault();
  try {
    const data = new FormData(form);
    const settings = Object.fromEntries(["template", "server", "queue", "queueToken"].map(name => [name, data.get(name).trim()]));
    settings.enabled = data.has("enabled");
    templateURL(settings.template);
    if (!settings.queueToken && (!settings.queue.startsWith("/") || !settings.queue.endsWith(".txt"))) {
      throw new Error("追記先の .txt ファイルを絶対パスで指定してください。");
    }
    const server = new URL(settings.server);
    if (!["http:", "https:"].includes(server.protocol) || server.username || server.password ||
        server.pathname !== "/" || server.search || server.hash) {
      throw new Error("Local KBのURLは http(s)://ホスト:ポート の形で指定してください。");
    }
    settings.server = server.origin;
    if (settings.enabled && !await chrome.permissions.request({
      origins: [server.protocol + "//" + server.hostname + "/*"],
    })) {
      throw new Error("Local KBホストへのアクセスを許可してください。");
    }
    await chrome.storage.local.set({config: settings});
    message.textContent = "設定をこのChromeプロファイルに保存しました。";
  } catch (error) {
    message.textContent = error.message;
  }
});
