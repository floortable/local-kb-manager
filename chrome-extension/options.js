import {templateURL} from "./match.mjs";

const form = document.querySelector("#settings");
const message = document.querySelector("#message");
const {config} = await chrome.storage.local.get("config");
for (const name of ["template", "imported", "queue"]) {
  form.elements[name].value = config?.[name] || "";
}
form.elements.enabled.checked = config?.enabled === true;
form.addEventListener("submit", async event => {
  event.preventDefault();
  try {
    const data = new FormData(form);
    const settings = Object.fromEntries(["template", "imported", "queue"].map(name => [name, data.get(name).trim()]));
    settings.enabled = data.has("enabled");
    templateURL(settings.template);
    if (![settings.imported, settings.queue].every(path => path.startsWith("/") && path.endsWith(".txt")) ||
        settings.imported === settings.queue) {
      throw new Error("異なる2つの .txt ファイルを絶対パスで指定してください。");
    }
    await chrome.storage.local.set({config: settings});
    message.textContent = "設定をこのChromeプロファイルに保存しました。";
  } catch (error) {
    message.textContent = error.message;
  }
});
