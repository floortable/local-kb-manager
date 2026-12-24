import assert from "node:assert/strict";
import {test} from "node:test";
import {articleNumber, articleSourceURL, compileTemplates, targetOrigins} from "../chrome-extension/match.mjs";

const template = "https://example.org/kb?articleId={id}&view=article";

test("capture URLs retain only identifiers and template parameters", () => {
  assert.equal(articleSourceURL(template,
    "https://example.org/kb?view=article&articleNumber=123&tracking=abc#token", "123"),
    "https://example.org/kb?view=article&articleNumber=123");
  assert.equal(articleSourceURL("example.org", "https://example.org/kb/123?tracking=abc", "123"),
    "https://example.org/kb/123");
  assert.equal(articleSourceURL("example.org", "https://example.net/kb/123", "123"), null);
});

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

test("hostname rules detect documented KB identifiers without a template", () => {
  const target = "kb.example.org";
  assert.equal(articleNumber(target, "https://kb.example.org/help/show?lang=ja&articleId=123"), "123");
  assert.equal(articleNumber(target, "http://kb.example.org/latest?articleNumber=456#body"), "456");
  assert.equal(articleNumber(target, "https://kb.example.org/support/articles/KB-00123/details"), "00123");
  assert.equal(articleNumber(target, "https://kb.example.org/kb/123?articleNumber=123"), "123");
  assert.deepEqual(targetOrigins(compileTemplates(target)), ["https://kb.example.org/*", "http://kb.example.org/*"]);
});

test("hostname rules reject unconfigured hosts, ambiguous numbers and unrelated URLs", () => {
  const target = "kb.example.org";
  for (const url of [
    "https://sub.kb.example.org/kb/123",
    "https://example.org/kb/123",
    "https://kb.example.org/users/123?id=456",
    "https://kb.example.org/kb/123?articleId=456",
    "https://kb.example.org/kb?articleId=123&articleNumber=456",
    "https://kb.example.org/kb?articleNumber=123x",
  ]) assert.equal(articleNumber(target, url), null, url);
  assert.equal(articleNumber("https://kb.example.org:444", "https://kb.example.org/kb/123"), null);
  assert.equal(articleNumber("https://kb.example.org:444", "https://kb.example.org:444/kb/123"), "123");
  assert.throws(() => compileTemplates("https://kb.example.org/kb?articleId=123"));
});
