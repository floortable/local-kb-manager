const claimStates = {known: "内容あり", unknown: "不明", not_applicable: "該当なし", explicit_none: "なしと明記"};
const reviewStates = {confirmed: "確認済み", incorrect: "誤りあり", corrected: "修正済み"};
const axes = new Set(["article_types", "products", "components", "features", "technical_categories"]);
const importanceLevels = {critical: "最重要", high: "高", medium: "中", low: "低"};
const importanceReasons = {
  technical_impact: "技術的な影響", frequent_or_reliable_reproduction: "発生頻度・再現性",
  security_risk: "セキュリティリスク", support_policy: "サポートポリシー", lifecycle_change: "ライフサイクルの変更",
  licensing_or_entitlement: "契約・対象条件", migration_or_operations: "移行・運用への影響",
  time_sensitive_action: "期限付きの対応", reference_value: "参考情報としての価値", other: "その他",
};
const captions = {
  severity: "重大度", technical_effects: "技術的な影響", affected_scope: "影響範囲", business_impact: "業務影響",
  rationale: "判断理由", frequency: "頻度", description: "説明", certainty: "確度", relationship: "条件の関係",
  items: "条件", affected: "対象版", fixed: "修正済み版", excluded: "対象外の版", error_text: "エラー文字列",
  purpose: "目的", title: "タイトル", prerequisites: "前提", steps: "手順", verification: "実行後の確認",
  rollback: "戻し方", identifier: "番号", relation: "関係", type: "種別", level: "重要度", reason_codes: "評価の理由",
};
const choices = {
  level: importanceLevels, reason_codes: importanceReasons,
  severity: {critical: "重大", high: "高", medium: "中", low: "低", unknown: "不明"},
  frequency: {consistent: "条件下で毎回", intermittent: "断続的", rare: "まれ", not_reproduced: "再現できないと記載"},
  certainty: {confirmed: "確定", suspected: "原因候補"},
  relationship: {all_required: "すべて必要", any_sufficient: "いずれかで発生", unspecified: "記載なし"},
  relation: {primary: "主対象", related: "関連", mentioned: "言及"},
  purpose: {diagnosis: "診断", resolution: "解決", workaround: "回避", recovery: "復旧", validation: "確認", other: "その他"},
};

function node(tag, text, className) {
  const value = document.createElement(tag);
  if (text != null) value.textContent = text;
  if (className) value.className = className;
  return value;
}

function control(label, input = node("input")) {
  const wrapper = node("label", label);
  wrapper.append(input);
  return {wrapper, input};
}

function select(options) {
  const input = node("select");
  for (const [value, label] of Object.entries(options)) {
    const option = node("option", label);
    option.value = value;
    input.append(option);
  }
  return input;
}

function action(label, message, callback) {
  const button = node("button", label);
  button.type = "button";
  button.addEventListener("click", async () => {
    button.disabled = true;
    message.textContent = "";
    try {
      await callback();
    } catch (error) {
      message.textContent = error instanceof SyntaxError ? "入力したJSONの形式を確認してください。" : error.message;
    } finally {
      button.disabled = false;
    }
  });
  return button;
}

function feedback() {
  const message = node("p", "", "meta");
  message.setAttribute("role", "status");
  return message;
}

async function request(path, {token, method = "GET", body, rawBody, model} = {}) {
  const headers = {};
  if (token) headers.Authorization = "Bearer " + token;
  if (model) headers["X-Analysis-Model"] = model;
  if (rawBody !== undefined) headers["Content-Type"] = "text/plain; charset=utf-8";
  else if (body !== undefined) headers["Content-Type"] = "application/json";
  const response = await fetch(path, {method, headers, body: rawBody ?? (body === undefined ? undefined : JSON.stringify(body))});
  const value = await response.json();
  if (!response.ok) {
    const errors = {401: "トークンとUbuntu側の設定を確認してください。", 404: "指定した版または分析が見つかりません。"};
    const error = new Error(value.message || errors[response.status] || "分析の処理に失敗しました。");
    error.code = value.error;
    error.line = value.line;
    error.column = value.column;
    throw error;
  }
  return value;
}

function present(value, labels, key) {
  if (value == null) return node("span", "不明", "meta");
  if (Array.isArray(value)) {
    if (!value.length) return node("span", "—", "meta");
    const list = node(key === "steps" ? "ol" : "ul");
    for (const item of value) {
      const line = node("li");
      line.append(present(item, labels, key));
      list.append(line);
    }
    return list;
  }
  if (typeof value === "object") {
    const list = node("dl", null, "analysis-values");
    for (const [name, item] of Object.entries(value)) {
      const detail = node("dd");
      detail.append(present(item, labels, name));
      list.append(node("dt", captions[name] || name), detail);
    }
    return list;
  }
  return node("span", labels.get(value) || choices[key]?.[value] || value);
}

function evidenceBlock(evidence) {
  const details = node("details");
  details.append(node("summary", "原文の根拠 (" + evidence.length + ")"));
  for (const entry of evidence) {
    const quote = node("blockquote", entry.quote);
    quote.title = "セクションID " + entry.section_id;
    details.append(quote);
  }
  return details;
}

function presentClaim(claim, labels) {
  const root = node("div", null, "analysis-claim");
  root.append(claim.status === "known" ? present(claim.value, labels) : node("p", claimStates[claim.status], "meta"));
  if (claim.origin) root.append(node("p", {explicit: "原文に明記", inferred: "原文からの推定", human: "人による修正"}[claim.origin], "meta"));
  if (claim.evidence.length) root.append(evidenceBlock(claim.evidence));
  return root;
}

function resultForm(base, version, reload) {
  const box = node("details", null, "analysis-exchange");
  const token = control("分析登録トークン");
  token.input.type = "password";
  token.input.autocomplete = "off";
  const model = control("使用したモデル名（任意）");
  const prompt = control("AIに渡すプロンプト・記事・回答Schema", node("textarea"));
  prompt.input.readOnly = true;
  prompt.input.rows = 7;
  prompt.wrapper.hidden = true;
  const response = control("AIの回答JSON", node("textarea"));
  response.input.rows = 7;
  const repair = control("AIに渡す修復依頼", node("textarea"));
  repair.input.readOnly = true;
  repair.input.rows = 7;
  repair.wrapper.hidden = true;
  let responseSchema;
  const message = feedback();
  const detail = node("details", null, "analysis-detail-options");
  detail.append(node("summary", "詳細分析の項目を選ぶ"));
  const options = node("div", null, "analysis-detail-choices");
  const groups = [
    ["classification", "分類"], ["impact", "影響度"], ["importance", "重要度"],
    ["reproducibility", "再現性・発生条件"], ["procedures", "詳細手順・回避策"],
    ["security", "セキュリティ参照"],
  ];
  const selections = groups.map(([key, label]) => {
    const wrapper = node("label");
    const checkbox = node("input");
    checkbox.type = "checkbox";
    checkbox.value = key;
    wrapper.append(checkbox, label);
    options.append(wrapper);
    return checkbox;
  });
  detail.append(options);
  async function prepareKit(selected) {
    const params = new URLSearchParams({version});
    if (selected.length) params.set("detail", selected.join(","));
    const pack = await request(base + "-kit?" + params, {token: token.input.value.trim()});
    responseSchema = pack.response_schema;
    prompt.input.value = pack.prompt_text;
    prompt.wrapper.hidden = false;
    prompt.input.focus();
    prompt.input.select();
    message.textContent = "選択したテキストをコピーし、利用を許可されたAIに貼り付けてください。";
  }
  const prepare = action("分析用データを取得", message, () =>
    prepareKit(selections.filter(input => input.checked).map(input => input.value)));
  const prepareRatings = action("分類・影響度・重要度・再現性付きで取得", message, () => {
    const selected = ["classification", "impact", "importance", "reproducibility"];
    return prepareKit(selected);
  });
  const prepareActions = node("div", null, "analysis-actions");
  prepareActions.append(prepare, prepareRatings);
  const save = action("分析結果を取り込む", message, async () => {
    const raw = response.input.value;
    repair.wrapper.hidden = true;
    if (!raw.trim()) throw new Error("AIの回答を貼り付けてください。");
    let result;
    try {
      result = await request(base + "?" + new URLSearchParams({version}), {
        token: token.input.value.trim(), method: "POST", rawBody: raw, model: model.input.value.trim(),
      });
    } catch (error) {
      if (error.code === "invalid_analysis_json" || error.code === "invalid_analysis") {
        const position = error.line ? error.line + "行 " + error.column + "列: " : "";
        const diagnostic = position + error.message;
        repair.input.value =
          "以下のKB分析回答を、元のKBと同じ回答Schemaに従う有効なJSONオブジェクトに直してください。\n" +
          "版ID・原文引用・技術情報は根拠なしに書き換えず、欠けた内容は元のKBから確認してください。" +
          "内容を確認できない項目はSchemaに従って省略するか、不明として扱ってください。返答はJSONだけにしてください。\n" +
          "Local KBのエラー: " + diagnostic + "\n" +
          (responseSchema ? "\n回答Schema:\n" + JSON.stringify(responseSchema) + "\n" : "") +
          "\n修復対象の回答:\n" + raw;
        repair.wrapper.hidden = false;
        throw new Error(diagnostic + " 下の修復依頼をAIに返せます。");
      }
      throw error;
    }
    message.textContent = result.duplicate ? "同じ分析結果が既にあります。" : "分析結果を取り込みました。";
    const labels = {utf8_bom: "UTF-8 BOM", markdown_fence: "Markdownの囲み",
      trailing_commas: "末尾カンマ", literal_string_whitespace: "文字列内の改行・タブ"};
    if (result.normalizations?.length) {
      message.textContent += " 取り込み時に補正: " + result.normalizations.map(key => labels[key] || key).join("、");
    }
    response.input.value = "";
    await reload(result.analysis_id);
  });
  box.append(node("summary", "分析用データの取得と回答の取り込み"), token.wrapper,
    node("p", "通常分析は概要・症状・原因・対処・注意点のうち、本文で確認できる項目を回答します。", "meta"),
    prepareActions, detail, prompt.wrapper, model.wrapper, response.wrapper, save, message, repair.wrapper);
  return box;
}

function importanceEditor(value) {
  const wrapper = node("div", null, "analysis-correction");
  const level = control("記事の重要度", select({"": "選択してください", ...importanceLevels}));
  level.input.value = value?.level || "";
  const reasons = node("fieldset", null, "filter-block");
  reasons.append(node("legend", "評価の理由"));
  const checkboxes = [];
  for (const [key, label] of Object.entries(importanceReasons)) {
    const row = node("label", null, "product-choice");
    const checkbox = node("input");
    checkbox.type = "checkbox";
    checkbox.value = key;
    checkbox.checked = value?.reason_codes?.includes(key) || false;
    row.append(checkbox, node("span", label));
    checkboxes.push(checkbox);
    reasons.append(row);
  }
  const rationale = control("判断理由", node("textarea"));
  rationale.input.value = value?.rationale || "";
  rationale.input.rows = 3;
  wrapper.append(level.wrapper, reasons, rationale.wrapper);
  return {wrapper, read: () => ({
    level: level.input.value,
    reason_codes: checkboxes.filter(item => item.checked).map(item => item.value),
    rationale: rationale.input.value,
  })};
}

function fieldCard(base, analysis, name, label, reviewToken, reload) {
  const info = analysis.fields[name];
  const labels = new Map(analysis.categories.map(category => [category.id, category.label]));
  const card = node("section", null, "analysis-field");
  const heading = node("div", null, "analysis-field-title");
  const reviewed = info.review?.status;
  heading.append(node("h3", label), node("span", reviewStates[reviewed] || "未確認", reviewed === "incorrect" ? "error" : "meta"));
  card.append(heading, presentClaim(info.value, labels));
  if (info.review?.note) card.append(node("p", info.review.note, "analysis-note"));
  if (JSON.stringify(info.value) !== JSON.stringify(info.original)) {
    const original = node("details");
    original.append(node("summary", "元のAI回答"), presentClaim(info.original, labels));
    card.append(original);
  }
  const review = node("details", null, "analysis-review");
  const judgment = control("確認結果", select(reviewStates));
  const note = control("理由・メモ", node("textarea"));
  note.input.rows = 2;
  const correction = node("div", null, "analysis-correction");
  const importance = name === "importance";
  const state = control("内容の状態", select(importance ? {known: "評価あり", unknown: "不明"} : claimStates));
  state.input.value = info.value.status;
  const axis = axes.has(name);
  const simple = name === "summary";
  const edit = importance ? importanceEditor(info.value.value) :
    control(axis ? "登録済みカテゴリ（複数選択可）" : simple ? "修正内容" : "修正内容（JSON）",
      node(axis ? "select" : "textarea"));
  if (axis) {
    edit.input.multiple = true;
    for (const item of analysis.categories.filter(item => item.axis === name)) {
      const option = node("option", item.label);
      option.value = item.id;
      option.selected = info.value.value?.includes(item.id);
      edit.input.append(option);
    }
  } else if (!importance) {
    edit.input.rows = 4;
    edit.input.value = simple ? (info.value.value || "") : JSON.stringify(info.value.value, null, 2);
  }
  const showEditor = () => {
    correction.hidden = judgment.input.value !== "corrected";
    edit.wrapper.hidden = state.input.value !== "known";
  };
  correction.append(state.wrapper, edit.wrapper);
  judgment.input.addEventListener("change", showEditor);
  state.input.addEventListener("change", showEditor);
  showEditor();
  const message = feedback();
  const save = action("確認結果を保存", message, async () => {
    const status = judgment.input.value;
    let replacement = null;
    if (status === "corrected") {
      const key = state.input.value;
      const value = key !== "known" ? null : importance ? edit.read() :
        axis ? [...edit.input.selectedOptions].map(option => option.value) :
          simple ? edit.input.value : JSON.parse(edit.input.value);
      replacement = {status: key, origin: ["unknown", "not_applicable"].includes(key) ? null : "human", value, evidence: []};
    }
    await request(base + "/review", {token: reviewToken.value.trim(), method: "POST",
      body: {analysis_id: analysis.analysis_id, field: name, status, note: note.input.value,
        base_review_id: info.review?.id ?? null, replacement}});
    await reload(analysis.analysis_id);
  });
  review.append(node("summary", "確認・修正"), judgment.wrapper, correction, note.wrapper, save, message);
  card.append(review);
  return card;
}

function candidatePanel(analysis, labels, reviewToken, reload) {
  const panel = node("section", null, "analysis-field");
  panel.append(node("h3", "新しい分類の候補"));
  for (const item of analysis.category_candidates) {
    const candidate = node("div", null, "analysis-candidate");
    const states = {pending: "承認待ち", accepted: "登録済み", merged: "統合済み", rejected: "却下済み"};
    candidate.append(node("strong", item.label + " · " + labels[item.axis]),
      node("p", states[item.status] + " · " + item.suggestion.reason, "meta"), evidenceBlock(item.suggestion.evidence));
    if (item.status === "pending") {
      const method = select({accept: "新規登録", merge: "既存カテゴリへ統合", reject: "却下"});
      method.setAttribute("aria-label", item.label + "の扱い");
      const id = control("カテゴリID");
      id.input.placeholder = "feature.example";
      const existing = select(Object.fromEntries(analysis.categories.filter(category => category.axis === item.axis)
        .map(category => [category.id, category.label])));
      existing.setAttribute("aria-label", "統合先カテゴリ");
      existing.hidden = true;
      method.addEventListener("change", () => {
        id.wrapper.hidden = method.value !== "accept";
        existing.hidden = method.value !== "merge";
      });
      const message = feedback();
      const apply = action("反映", message, async () => {
        await request("/api/v1/analysis/categories", {token: reviewToken.value.trim(), method: "POST",
          body: {action: method.value, candidate_id: item.id, category_id: method.value === "merge" ? existing.value : id.input.value.trim()}});
        await reload(analysis.analysis_id);
      });
      const tools = node("div", null, "analysis-actions");
      tools.append(method, id.wrapper, existing, apply);
      candidate.append(tools, message);
    }
    panel.append(candidate);
  }
  return panel;
}

export async function mountAnalysis(panel, number, version) {
  const base = "/api/v1/articles/" + encodeURIComponent(number) + "/analysis";
  const review = control("レビュートークン（確認・修正・分類候補の管理用）");
  review.input.type = "password";
  review.input.autocomplete = "off";
  const result = node("div", null, "analysis-results");
  const chooser = node("div", null, "analysis-actions");
  function showError(error) {
    result.replaceChildren(node("p", error.message, "error"));
  }
  async function load(id) {
    const params = new URLSearchParams({version});
    if (id) params.set("id", id);
    const {analysis, runs, field_labels: labels} = await request(base + "?" + params);
    chooser.replaceChildren();
    if (!analysis) {
      result.replaceChildren(node("p", "このKBの版には分析結果がありません。", "meta"));
      return;
    }
    const versions = select({});
    for (const run of runs) {
      const option = node("option", run.analyzed_at + (run.model ? " · " + run.model : ""));
      option.value = run.analysis_id;
      versions.append(option);
    }
    versions.setAttribute("aria-label", "表示する分析結果");
    versions.value = analysis.analysis_id;
    versions.addEventListener("change", () => void load(versions.value).catch(showError));
    chooser.append(versions, review.wrapper);
    const fields = Object.values(analysis.fields);
    const count = fields.filter(item => item.review).length;
    const errors = fields.filter(item => item.review?.status === "incorrect").length;
    const state = node("p", "Schema " + analysis.schema_version + " · 形式・引用照合済み · " +
      (fields.length - count) + "項目未確認" + (errors ? " · " + errors + "項目に誤りあり" : ""), "meta");
    const grid = node("div", null, "analysis-grid");
    for (const [name, label] of Object.entries(labels)) {
      if (analysis.fields[name]) grid.append(fieldCard(base, analysis, name, label, review.input, load));
    }
    result.replaceChildren(state, grid);
    if (!analysis.fields.importance) {
      result.insertBefore(node("p", "この回答には重要度が含まれていません。評価を依頼するには「分類・影響度・重要度・再現性付きで取得」で再分析してください。根拠が見つからない項目は省略されます。", "meta"), grid);
    }
    if (analysis.category_candidates.length) result.append(candidatePanel(analysis, labels, review.input, load));
  }
  panel.append(resultForm(base, version, load), chooser, result);
  await load().catch(showError);
}
