import assert from "node:assert/strict";
import {test} from "node:test";
import {articleNumber, compileTemplates} from "../chrome-extension/match.mjs";

const template = "https://example.org/kb?articleId={id}&view=article";

test("query aliases work with reordered parameters, extra parameters and fragments", () => {
  for (const key of ["articleId", "articleNumber"]) {
    assert.equal(articleNumber(template,
      "https://example.org/kb?view=article&" + key + "=123&lang=en#resolution"), "123");
  }
  assert.equal(articleNumber("https://example.org/kb?articleNumber={id}",
    "https://example.org/kb?articleId=123"), "123");
});

test("host, article path, required query and unique numeric value are enforced", () => {
  for (const url of [
    "https://example.net/kb?view=article&articleId=123",
    "https://example.org/non-kb?view=article&articleId=123",
    "https://example.org/kb?view=other&articleId=123",
    "https://example.org/kb?view=article&articleId=123&articleNumber=456",
    "https://example.org/kb?view=article&articleId=123&articleId=456",
    "https://example.org/kb?view=article&articleId=123x",
  ]) assert.equal(articleNumber(template, url), null, url);
});

test("legacy path templates and multiple configured patterns", () => {
  const templates = "https://example.net/articles/KB-{id}\n" + template;
  assert.equal(compileTemplates(templates).length, 2);
  assert.equal(articleNumber(templates, "https://example.net/articles/KB-00123/?q=other"), "00123");
  assert.equal(articleNumber(templates, "https://example.org/kb?view=article&articleNumber=456"), "456");
  assert.equal(articleNumber("https://example.org/kb?ref=KB-{id}",
    "https://example.org/kb?extra=1&ref=KB-123"), "123");
});
