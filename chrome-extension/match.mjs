const placeholder = "{id}";
const marker = "local-kb-number-marker";
const aliases = ["articleId", "articleNumber"];
const validNumber = /^[0-9]{1,32}$/;
const escape = text => text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
const capture = text => new RegExp("^" + text.split(marker).map(escape).join("([0-9]{1,32})") + "$");
const pathWithoutTrailingSlash = path => path.replace(/\/$/, "") || "/";

export function compileTemplates(value) {
  const lines = value.split(/\r?\n/).map(line => line.trim()).filter(Boolean);
  if (!lines.length) throw new Error("ドメイン名またはURLテンプレートを入力してください。");
  return lines.map((line, index) => {
    try {
      return compileTemplate(line);
    } catch (error) {
      throw new Error((index + 1) + "行目: " + error.message);
    }
  });
}

function compileTemplate(template) {
  if (!template.includes(placeholder)) return compileDomain(template);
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

function compileDomain(value) {
  const bare = !value.includes("://");
  if (bare && /[\s:/?#@*\\]/.test(value)) {
    throw new Error("ドメイン名だけを入力するか、URLに {id} を指定してください。");
  }
  const url = new URL(bare ? "https://" + value : value);
  if (!["https:", "http:"].includes(url.protocol) || url.username || url.password ||
      url.pathname !== "/" || url.search || url.hash || url.hostname.includes("*")) {
    throw new Error("ドメイン名だけを入力するか、URLに {id} を指定してください。");
  }
  return {url, domain: true, bare};
}

export function targetOrigins(rules) {
  return rules.flatMap(({url, bare}) => (bare ? ["https:", "http:"] : [url.protocol])
    .map(protocol => protocol + "//" + url.hostname + "/*"));
}

export function articleNumber(templates, address) {
  const url = new URL(address);
  if (!["https:", "http:"].includes(url.protocol) || url.username || url.password) return null;
  const path = pathWithoutTrailingSlash(url.pathname);
  const matches = new Set();
  for (const rule of compileTemplates(templates)) {
    if (rule.domain) {
      if (rule.bare ? url.hostname !== rule.url.hostname : url.origin !== rule.url.origin) continue;
      const values = aliases.flatMap(key => url.searchParams.getAll(key));
      if (values.some(value => !validNumber.test(value))) return null;
      for (const value of values) matches.add(value);
      for (const [, number] of path.matchAll(/\/(?:kb|articles?)\/(?:kb[-_]?)?([0-9]{1,32})(?=\/|$)/gi)) {
        matches.add(number);
      }
      continue;
    }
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

export function articleSourceURL(templates, address, number) {
  if (articleNumber(templates, address) !== number) return null;
  let url = new URL(address);
  url.hash = "";
  for (const key of new Set(url.searchParams.keys())) {
    const candidate = new URL(url);
    candidate.searchParams.delete(key);
    if (articleNumber(templates, candidate.href) === number) url = candidate;
  }
  return url.href;
}
