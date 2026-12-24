export function templateURL(template) {
  if (template.split("{id}").length !== 2) throw new Error("URLに {id} を1つ入れてください。");
  const sample = new URL(template.replace("{id}", "98765432109876543210"));
  if (!["https:", "http:"].includes(sample.protocol) || sample.username || sample.password ||
      sample.hash || !sample.pathname.concat(sample.search).includes("98765432109876543210") ||
      !new URL(template).pathname.concat(new URL(template).search).match(/(?:\{id\}|%7Bid%7D)/i)) {
    throw new Error("HTTP(S) URLのパスまたはクエリに {id} を指定してください。");
  }
  return sample;
}

export function articleNumber(template, address) {
  const sample = templateURL(template);
  const url = new URL(address);
  if (url.origin !== sample.origin) return null;
  const escape = text => text.replace(/[.*+?^$${}()|[\]\\]/g, "\\$&");
  const field = sample.pathname + sample.search;
  const pattern = field.split("98765432109876543210").map(escape).join("([0-9]{1,32})");
  return (url.pathname + (sample.search ? url.search : "")).match(new RegExp("^" + pattern + "$"))?.[1] ?? null;
}
