const placeholder = "{id}";
const marker = "local-kb-number-marker";
const aliases = ["articleId", "articleNumber"];
const escape = text => text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
const capture = text => new RegExp("^" + text.split(marker).map(escape).join("([0-9]{1,32})") + "$");
const pathWithoutTrailingSlash = path => path.replace(/\/$/, "") || "/";

export function compileTemplates(value) {
  const lines = value.split(/\r?\n/).map(line => line.trim()).filter(Boolean);
  if (!lines.length) throw new Error("URLテンプレートを1行以上入力してください。");
  return lines.map((line, index) => {
    try {
      return compileTemplate(line);
    } catch (error) {
      throw new Error((index + 1) + "行目: " + error.message);
    }
  });
}

function compileTemplate(template) {
  if (template.split(placeholder).length !== 2 || template.includes(marker)) {
    throw new Error("URLに {id} を1つ入れてください。");
  }
  const url = new URL(template.replace(placeholder, marker));
  if (!["https:", "http:"].includes(url.protocol) || url.username || url.password || url.hash) {
    throw new Error("HTTP(S) URLを指定してください。");
  }
  const rules = [...url.searchParams];
  const queryCapture = rules.find(([, value]) => value.includes(marker));
  if (!queryCapture && !url.pathname.includes(marker)) {
    throw new Error("パスまたはクエリの値に {id} を指定してください。");
  }
  if (rules.some(([key]) => key.includes(marker)) || url.host.includes(marker)) {
    throw new Error("ホスト名やクエリのキーには {id} を指定できません。");
  }
  const path = pathWithoutTrailingSlash(url.pathname);
  const required = rules.filter(([, value]) => !value.includes(marker));
  if (!queryCapture) return {url, required, pathPattern: capture(path)};

  const [key, value] = queryCapture;
  const keys = aliases.includes(key) ? aliases : [key];
  if (required.some(([name]) => keys.includes(name))) {
    throw new Error("KB番号を指定するクエリ項目は重複できません。");
  }
  return {url, required, path, keys, queryPattern: capture(value)};
}

export function articleNumber(templates, address) {
  const url = new URL(address);
  if (url.username || url.password) return null;
  const path = pathWithoutTrailingSlash(url.pathname);
  const matches = new Set();
  for (const rule of compileTemplates(templates)) {
    if (url.origin !== rule.url.origin ||
        !rule.required.every(([key, value]) => url.searchParams.getAll(key).includes(value))) continue;
    if (rule.pathPattern) {
      const number = path.match(rule.pathPattern)?.[1];
      if (number) matches.add(number);
      continue;
    }
    if (path !== rule.path) continue;
    const values = rule.keys.flatMap(key => url.searchParams.getAll(key));
    if (!values.length) continue;
    const numbers = values.map(value => value.match(rule.queryPattern)?.[1]);
    if (!numbers[0] || !numbers.every(number => number === numbers[0])) return null;
    matches.add(numbers[0]);
  }
  return matches.size === 1 ? [...matches][0] : null;
}
