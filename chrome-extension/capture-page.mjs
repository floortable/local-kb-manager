// Chrome serializes this function and runs it in the selected tab.
export async function readArticlePage(expected, bodySelector, productsSelector, extraExclusions) {
  const excluded = [
    "header", "footer", "nav", "aside", "form", "button", "script", "style", "noscript",
    "[hidden]", "[aria-hidden='true']", "[role='navigation']", "[role='banner']",
    "[role='complementary']", "[role='contentinfo']", extraExclusions,
  ].filter(Boolean).join(",");
  const visible = node => {
    const style = getComputedStyle(node);
    return style.display !== "none" && style.visibility === "visible" &&
      style.contentVisibility !== "hidden" && style.opacity !== "0";
  };
  const rendered = node => node.getClientRects().length > 0 && visible(node);
  let result = {code: "missing_body", matches: 0};
  for (let attempt = 0; attempt < 12; attempt++) {
    if (location.href !== expected) return {code: "navigation"};
    let matches, productNodes;
    try {
      matches = document.querySelectorAll(bodySelector);
      productNodes = productsSelector ? document.querySelectorAll(productsSelector) : [];
      document.querySelector(excluded);
    } catch {
      return {code: "invalid_selector"};
    }
    const count = matches.length;
    if (count > 1) return {code: "multiple_bodies", matches: count};
    if (document.querySelector('input[type="password"]')?.getClientRects().length) {
      return {code: "login_form", matches: count};
    }
    const root = matches[0];
    if (root === document.body || root === document.documentElement || root?.matches(excluded)) {
      return {code: "invalid_container", matches: count};
    }
    if (root && rendered(root)) {
      const validTitle = value => value && !/^(?:(?:wolken|walken)\s*(?:[|–—-]\s*support)?|support|loading[. …]*|読み込み中[. …]*)$/i.test(value);
      const cleanTitle = value => (value || "").trim()
        .replace(/\s+[|–—]\s*(?:wolken|walken)(?:\s*[|–—-]\s*support)?$/i, "").trim();
      const titleNode = [...(root.closest(".article-section") || root).querySelectorAll("h2.article_detail, h1.article_detail"),
        ...root.querySelectorAll("h1"), ...(root.closest("article, main")?.querySelectorAll("h1") || [])]
        .find(node => rendered(node) && !node.closest(excluded) && validTitle(cleanTitle(node.innerText)));
      const title = [titleNode?.innerText,
        document.querySelector('meta[property="og:title"]')?.content,
        document.title].map(cleanTitle).find(validTitle) || "";
      const lines = [];
      let line = "";
      const newline = () => {
        if (line.trim()) lines.push(line.trim().replace(/ {2,}/g, " "));
        line = "";
      };
      function collect(node) {
        if (node.nodeType === Node.TEXT_NODE) {
          line += node.data.replace(/\s+/g, " ");
          return;
        }
        if (node.nodeType !== Node.ELEMENT_NODE || node === titleNode || node.matches(excluded) ||
            !visible(node)) return;
        if (node.tagName === "PRE") {
          newline();
          lines.push(node.innerText);
          return;
        }
        const block = /^(?:P|DIV|SECTION|ARTICLE|MAIN|H[1-6]|UL|OL|LI|DL|DT|DD|TABLE|TR|BLOCKQUOTE|BR)$/
          .test(node.tagName);
        if (block) newline();
        for (const child of node.childNodes) collect(child);
        if (block) newline();
        if (node.tagName === "TD" || node.tagName === "TH") line += " ";
      }
      for (const child of root.childNodes) collect(child);
      newline();
      const body = lines.join("\n").trim();
      if (body.length > 500000 || title.length > 1024) {
        return {code: "too_large", matches: count, characters: body.length};
      }
      if (title && body && !/^(?:loading[. …]*|読み込み中[. …]*)$/i.test(body)) {
        const products = [...new Set([...productNodes].filter(rendered)
          .map(node => node.innerText?.trim()).filter(Boolean))];
        return {code: "ok", matches: count, characters: body.length, productCount: products.length,
          article: {title, body, products: products.length ? products : null}};
      }
      result = {code: title ? "empty_body" : "missing_title", matches: count, characters: body.length};
    } else if (root) {
      result = {code: "hidden_body", matches: count};
    }
    await new Promise(resolve => setTimeout(resolve, 250));
  }
  return result;
}
