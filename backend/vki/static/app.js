"use strict";

const view = document.querySelector("#view");
const kinds = {initial: "初回取得", content: "内容変更", metadata: "取得・メタデータ更新"};
const states = {confirmed: "添付あり", unreported: "記載なし（未確認）", partial: "解析不完全"};
const importErrors = {
  unsuccessful_scrape: "取得・解析が成功していません",
  invalid_article: "記事番号・タイトル・本文・URLを確認してください",
  invalid_products: "製品の形式が不正です",
  suspected_fallback: "本文がログイン画面やエラー応答の可能性があります",
  invalid_json: "JSONを解析できません",
  unreadable_file: "ファイルを読み取れません",
};
let navigation = 0;
let workspaceLifetime;
const searchClient = Array.from(crypto.getRandomValues(new Uint8Array(16)),
  byte => byte.toString(16).padStart(2, "0")).join("");
let searchSequence = 0;

function invalidateSearch(notify) {
  const query = new URLSearchParams({search_client: searchClient, search_sequence: ++searchSequence});
  if (!notify) return;
  void fetch("/api/v1/search/cancel?" + query, {method: "POST", keepalive: true}).catch(() => {});
}
let lastHome = "#overview";
let recaptureToken = "";

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text != null) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function link(text, href) {
  const node = element("a", text);
  node.href = href;
  return node;
}

function articleLink(number, title, version) {
  const query = new URLSearchParams({number});
  if (version) query.set("version", version);
  return link(title, "#article?" + query);
}

function panel(title) {
  const node = element("section", null, "panel");
  node.append(element("h2", title));
  return node;
}

function listing(items, render, empty) {
  if (!items.length) return element("p", empty, "meta");
  const list = element("ul");
  for (const item of items) {
    const line = element("li");
    line.append(render(item));
    list.append(line);
  }
  return list;
}

async function api(path, signal) {
  const response = await fetch("/api/v1/" + path, {signal});
  if (!response.ok) {
    const messages = {400: "検索条件を確認してください。", 404: "対象のKBまたは版が見つかりません。"};
    throw new Error(messages[response.status] || "データを取得できませんでした。");
  }
  return response.json();
}

async function overviewScreen(root, params) {
  lastHome = "#overview" + (params.size ? "?" + params : "");
  const home = element("div", null, "home-content");
  const overview = api("overview");
  root.classList.add("knowledge-workspace");
  searchScreen(root, params, home, overview);
  root.append(home);
  homeContents(home, await overview);
}

async function attentionScreen(root, params, signal) {
  const heading = element("h1", "注目KB");
  const explanation = element("p", "取り込んだ新着・更新を、原文と版の差分から自動判定します。表示順はKB更新日時の新しい順です。", "meta");
  const controls = element("div", null, "attention-controls");
  const priority = field(controls, "priority", "表示", params, {
    high: "重要度 高", all: "すべて", pending: "未判定を含むKB",
  });
  const days = field(controls, "days", "取り込み期間", params, {
    7: "直近7日", 30: "直近30日", 90: "直近90日",
  });
  priority.setAttribute("aria-label", "表示");
  days.setAttribute("aria-label", "取り込み期間");
  priority.value = params.get("priority") || "high";
  days.value = params.get("days") || "30";
  const selected = new URLSearchParams({priority: priority.value, days: days.value, page: params.get("page") || "1"});
  const status = element("p", "判定結果を取得しています…", "meta");
  status.setAttribute("role", "status");
  function select() {
    location.hash = "#attention?" + new URLSearchParams({priority: priority.value, days: days.value});
  }
  priority.addEventListener("change", select);
  days.addEventListener("change", select);
  root.append(heading, explanation, controls, status);
  const data = await api("attention?" + selected, signal);
  if (signal.aborted) return;
  status.textContent = `対象 ${data.total_kbs}件 · 判定済み ${data.judged}件 · 未判定 ${data.counts.pending}件 · 重要度 高 ${data.counts.high}件`;
  if (data.counts.pending) {
    status.append("　", link("未判定の内容を見る", "#attention?" +
      new URLSearchParams({days: days.value, priority: "pending"})));
    root.append(element("p", "未判定の取得や差分があります。一部の変更が判定済みでも、確認できない変更が残るKBを含みます。", "meta"));
  }
  const results = element("section", null, "attention-results");
  results.setAttribute("aria-label", "注目KB一覧");
  for (const item of data.items) {
    const card = element("article", null, "panel attention-card");
    const info = element("p", null, "attention-meta meta");
    if (item.article_number) info.append(element("span", "KB " + item.article_number, "kb-id"));
    if (item.priority === "high") info.append(element("span", "重要度 高", "attention-priority"));
    if (item.priority_source === "analysis") info.append(element("span", "AI分析による判定", "activity-kind"));
    if (item.pending) info.append(element("span", "未判定あり", "activity-kind"));
    const when = item.sorts_by_observed ? formatTime(item.observed_at) :
      item.updated_at ? formatTime(item.updated_at) : item.updated_raw;
    info.append(element("span", (item.sorts_by_observed ? "取り込み " : "KB更新 ") + when));
    const title = element("h2");
    if (item.version_id) title.append(articleLink(item.article_number, item.title, item.version_id));
    else title.textContent = item.title || "取得に失敗したKB";
    const details = element("dl");
    for (const [label, value] of [["何が変わったか", item.change], ["影響を受ける対象", item.impact], ["確認が必要な理由", item.reason]]) {
      details.append(element("dt", label), element("dd", value));
    }
    card.append(info, title, details);
    results.append(card);
  }
  if (!data.items.length) results.append(element("p", data.counts.pending
    ? "表示対象はありません。未判定のKBがあります。"
    : "表示対象はありません。"));
  root.append(results);
  const pages = Math.ceil(data.matching / 25);
  if (pages > 1) {
    const navigation = element("nav", null, "pagination");
    navigation.setAttribute("aria-label", "注目KBのページ");
    const pageLink = (label, page) => {
      const query = new URLSearchParams(selected);
      query.set("page", page);
      return link(label, "#attention?" + query);
    };
    if (data.page > 1) navigation.append(pageLink("前へ", data.page - 1));
    navigation.append(element("span", `${data.page} / ${pages} ページ`));
    if (data.page < pages) navigation.append(pageLink("次へ", data.page + 1));
    root.append(navigation);
  }
}

function homeContents(root, {metrics, recent, products, import_issues: issues, sources, update_activity: updates, update_dates: updateDates}) {
  const grid = element("div", null, "grid home-metrics");
  for (const [key, label] of Object.entries({
    articles: "登録KB", versions: "保存済みの版", changes: "内容変更",
  })) {
    const card = element("div", null, "metric");
    card.append(element("span", label, "metric-label"));
    card.append(element("strong", metrics[key]?.toLocaleString("ja-JP") ?? "確認不可"));
    grid.append(card);
  }
  const activity = panel("更新が新しいKB");
  activity.classList.add("dashboard-activity");
  const activityItem = item => {
    const row = element("div", null, "activity-row");
    const meta = element("div", null, "activity-meta");
    const time = element("time", "KB更新 " + (item.updated_raw || (item.updated_at ? formatTime(item.updated_at) : "不明")));
    if (item.updated_at) time.dateTime = item.updated_at;
    meta.append(element("span", "KB " + item.article_number, "kb-id"));
    if (kinds[item.kind]) meta.append(element("span", kinds[item.kind], "activity-kind"));
    meta.append(time);
    row.append(articleLink(item.article_number, item.title, item.version_id), meta);
    return row;
  };
  activity.append(listing(recent.slice(0, 6), activityItem, "登録済みのKBはありません。"));
  if (recent.length > 6) {
    const more = element("details", null, "activity-more");
    more.append(element("summary", "さらに表示"), listing(recent.slice(6), activityItem, ""));
    activity.append(more);
  }
  root.append(grid, updateActivityPanel(updates, updateDates), topicTrendPanel());
  const primary = element("div", null, "dashboard-columns");
  primary.append(activity, productPanel(products));

  const maintenance = element("section", null, "dashboard-maintenance");
  const maintenanceTitle = element("h2", "取り込み状況");
  maintenanceTitle.id = "dashboard-maintenance-title";
  maintenance.setAttribute("aria-labelledby", maintenanceTitle.id);
  const actions = element("div", null, "dashboard-columns support-columns");
  actions.append(recapturePanel(metrics.chrome_pending), issuePanel(issues, metrics.last_file_check));
  const support = element("div", null, "dashboard-columns support-columns");
  support.append(sourcePanel(sources), extensionPanel());
  maintenance.append(maintenanceTitle, actions, support);
  root.append(primary, maintenance);
}

function updateActivityPanel({days}, distribution) {
  const today = new Date(days.at(-1).date + "T00:00:00Z");
  const counts = new Map(distribution.map(({date, count}) => [date, count]));
  const day = date => date.toISOString().slice(0, 10);
  const offset = amount => new Date(+today + amount * 86400000);
  const daily = length => Array.from({length}, (_, index) => {
    const date = day(offset(index - length + 1));
    return {date, end: date, count: counts.get(date) || 0};
  });
  function group(items, key) {
    const groups = new Map();
    for (const [index, item] of items.entries()) {
      const id = key(item, index);
      if (!groups.has(id)) groups.set(id, {date: item.date, end: item.date, count: 0});
      const bucket = groups.get(id);
      bucket.end = item.end;
      bucket.count += item.count;
    }
    return [...groups.values()];
  }
  function results(period) {
    return "#overview?" + new URLSearchParams({
      updated_date_from: period.date, updated_date_to: period.end,
    });
  }
  const section = panel("KBの最終更新日");
  const header = element("div", null, "pace-header");
  const periods = element("div", null, "pace-periods");
  periods.setAttribute("role", "group");
  periods.setAttribute("aria-label", "集計期間");
  const total = element("p", null, "pace-total");
  const chart = element("div", null, "pace-chart");
  const detail = element("p", null, "meta pace-detail");
  detail.setAttribute("aria-live", "polite");
  header.append(section.firstElementChild, periods);
  section.append(header, total, chart, detail);
  const buttons = new Map();
  for (const [length, label] of [[30, "30日"], [91, "13週"], [365, "12か月"], [0, "全期間"], [-1, "カレンダー"]]) {
    const button = element("button", label);
    button.type = "button";
    button.addEventListener("click", () => display(length));
    buttons.set(length, button);
    periods.append(button);
  }

  function display(length) {
    for (const [period, button] of buttons) button.setAttribute("aria-pressed", String(period === length));
    if (length === -1) {
      const calendar = element("div", null, "pace-calendar");
      calendar.setAttribute("aria-label", "直近365日の更新日カレンダー");
      const dates = daily(365);
      const maximum = Math.max(1, ...dates.map(item => item.count));
      for (let index = 0; index < new Date(dates[0].date + "T00:00:00Z").getUTCDay(); index++) {
        calendar.append(element("span"));
      }
      for (const item of dates) {
        const cell = link("", results(item));
        const label = item.date + " · " + item.count.toLocaleString("ja-JP") + "件";
        cell.title = label;
        cell.setAttribute("aria-label", label);
        cell.style.setProperty("--heat", (item.count ? 24 + 76 * Math.sqrt(item.count / maximum) : 0) + "%");
        for (const event of ["focus", "mouseenter"]) {
          cell.addEventListener(event, () => { detail.textContent = label; });
        }
        calendar.append(cell);
      }
      total.textContent = "直近365日 · 日曜始まり · 淡い色 0件 → 濃い色 多い日";
      detail.textContent = "日付を選ぶと、その日のKBを表示します。";
      chart.replaceChildren(calendar);
      chart.classList.add("pace-calendar-view");
      return;
    }
    chart.classList.remove("pace-calendar-view");
    const monthStart = new Date(Date.UTC(today.getUTCFullYear(), today.getUTCMonth() - 11, 1));
    const visible = length === 0
      ? group(distribution.map(item => ({...item, end: item.date})), item => item.date.slice(0, 4))
      : length === 365
        ? group(daily(Math.round((today - monthStart) / 86400000) + 1), item => item.date.slice(0, 7))
        : length === 91 ? group(daily(91), (_, index) => Math.floor(index / 7)) : daily(length);
    const sum = visible.reduce((result, day) => result + day.count, 0);
    const largest = Math.max(1, ...visible.map(day => day.count));
    total.replaceChildren(element("strong", sum.toLocaleString("ja-JP")), " 件 · 参照元の更新日で集計");
    const axis = element("div", null, "pace-axis meta");
    axis.setAttribute("aria-hidden", "true");
    axis.append(element("span", largest.toLocaleString("ja-JP")), element("span", "0"));
    const bars = element("div", null, "pace-bars");
    if (length === 91) {
      bars.classList.add("pace-with-average");
      const line = element("canvas", null, "pace-average");
      line.width = 1040;
      line.height = 240;
      line.setAttribute("role", "img");
      line.setAttribute("aria-label", "4週移動平均");
      const pen = line.getContext("2d");
      pen.strokeStyle = "#777a83";
      pen.lineWidth = 4;
      pen.beginPath();
      for (let i = 3; i < visible.length; i++) {
        const average = visible.slice(i - 3, i + 1).reduce((sum, item) => sum + item.count, 0) / 4;
        const x = (i + .5) / visible.length * line.width;
        const y = line.height - 2 - average / largest * (line.height - 4);
        if (i === 3) pen.moveTo(x, y);
        else pen.lineTo(x, y);
      }
      pen.stroke();
      bars.append(line);
      total.append(" · 線は4週移動平均");
    }
    const describe = item => (item.date === item.end ? item.date : item.date + " 〜 " + item.end) +
      " · " + item.count.toLocaleString("ja-JP") + "件";
    visible.forEach((day, index) => {
      const current = day.end === days.at(-1).date;
      const column = element("div", null, "pace-column");
      const button = link("", results(day));
      button.className = "pace-bar";
      const label = describe(day);
      button.title = label;
      button.setAttribute("aria-label", label);
      if (current) button.classList.add("pace-today");
      const fill = element("span");
      fill.className = day.count ? "pace-fill" : "pace-zero";
      fill.style.height = (day.count * 100 / largest) + "%";
      button.append(fill);
      for (const event of ["mouseenter", "focus"]) {
        button.addEventListener(event, () => { detail.textContent = label; });
      }
      const tick = index === 0 || index === visible.length - 1 ||
        (index < visible.length - 2 && index % Math.max(1, Math.ceil(visible.length / 5)) === 0);
      column.append(button, element("span", tick ? (length === 0 ? day.date.slice(0, 4) : length === 365 ? day.date.slice(5, 7) + "月" : day.date.slice(5).replace("-", "/")) : "", "pace-tick"));
      bars.append(column);
      if (index === visible.length - 1) detail.textContent = label;
    });
    if (!visible.length) detail.textContent = "更新日が記録されたKBはありません。";
    chart.replaceChildren(axis, bars);
  }

  display(91);
  return section;
}

function topicTrendPanel() {
  const section = panel("更新が増えたテーマ");
  const status = element("p", "意味検索の集計を読み込み中…", "meta");
  section.append(status, link("製品別の推移とテーマの地図を開く", "#insights"));
  void api("trends").then(({status: state, items, totals, indexed, start, middle, end}) => {
    if (!totals) {
      status.textContent = state === "limit" ? "集計対象が上限を超えています。" : "意味検索の集計は利用できません。";
      return;
    }
    status.textContent = start + " 〜 " + middle + " 未満 ／ " + middle + " 〜 " + end +
      " 未満 · 索引済み " + indexed[0] + "/" + totals[0] + "件 → " +
      indexed[1] + "/" + totals[1] + "件";
    if (state !== "ready" || !items.length) {
      section.append(element("p", state === "insufficient" ? "集計に必要な索引済みKBが不足しています。" :
        "件数と構成比がともに増えたテーマはありません。", "meta"));
      return;
    }
    const percent = value => (value * 100).toFixed(1) + "%";
    section.append(element("p", "直近4週と前4週を比較 · 類似KBのまとまりを代表記事名で表示", "meta"));
    const list = element("div", null, "trend-list");
    for (const item of items) {
      const topic = element("details", null, "trend-item");
      const summary = element("summary");
      const spark = element("span", null, "trend-spark");
      spark.setAttribute("aria-label", "週別件数 " + item.weeks.join("、"));
      spark.setAttribute("role", "img");
      for (const count of item.weeks) {
        const bar = element("span");
        bar.style.height = Math.max(3, count / Math.max(...item.weeks) * 100) + "%";
        spark.append(bar);
      }
      summary.append(element("span", item.examples[0].title), spark,
        element("strong", item.before + " → " + item.after + "件（+" + (item.after - item.before) + "）"));
      topic.append(summary, element("p", "構成比 " + percent(item.share_before) + " → " +
        percent(item.share_after) + " · 週別 " + item.weeks.join(" / ") + " 件", "meta"),
        listing(item.examples, example => articleLink(example.article_number, example.title, example.version_id), ""));
      list.append(topic);
    }
    section.append(list);
  }).catch(() => { status.textContent = "テーマ集計を読み込めませんでした。"; });
  return section;
}

function insightsDateLabel(date) {
  return date.slice(5).replace("-", "/");
}

function productInsights(data) {
  const section = panel("製品別のKB更新推移");
  section.append(element("p", "直近13週 · 更新件数上位8製品 · 複数製品を持つKBは各製品で集計", "meta"));
  if (!data.products.length) {
    section.append(element("p", "対象期間の製品別データがありません。"));
    return section;
  }
  const grid = element("div", null, "insight-products");
  const maximum = Math.max(...data.products.flatMap(item => item.counts));
  for (const {name, counts} of data.products) {
    const card = element("section", null, "insight-product");
    const bars = element("div", null, "insight-week-bars");
    const title = element("h3", name);
    const total = counts.reduce((sum, count) => sum + count, 0);
    counts.forEach((count, index) => {
      const start = data.weeks[index];
      const end = new Date(Date.parse(start + "T00:00:00Z") + 6 * 86400000).toISOString().slice(0, 10);
      const bar = link("", "#overview?" + new URLSearchParams({
        product: name, updated_date_from: start, updated_date_to: end,
      }));
      bar.title = start + " 〜 " + end + " · " + count.toLocaleString("ja-JP") + "件";
      bar.setAttribute("aria-label", name + " · " + bar.title);
      const fill = element("span");
      fill.style.height = (count ? Math.max(4, count / maximum * 100) : 2) + "%";
      bars.append(bar);
      bar.append(fill);
    });
    const axis = element("div", null, "insight-axis meta");
    axis.append(element("span", insightsDateLabel(data.weeks[0])),
      element("span", insightsDateLabel(data.weeks.at(-1)) + "の週"));
    card.append(title, element("strong", total.toLocaleString("ja-JP") + " 件"), bars, axis);
    grid.append(card);
  }
  section.append(grid);
  return section;
}

function returnInsights(data) {
  const section = panel("長期間を経て再更新されたKB");
  section.append(element("p", data.returns_start + " 〜 " + data.end +
    " 未満 · 保存済みの取得履歴で確認できる更新日の間隔が3年以上", "meta"));
  section.append(listing(data.returns, item => {
    const entry = element("div");
    entry.append(articleLink(item.article_number, item.title, item.version_id),
      element("div", item.previous_day + " → " + item.day, "meta"));
    return entry;
  }, "条件に該当するKBはありません。"));
  return section;
}

function productThemeInsights({topics, matrix}) {
  const section = panel("製品 × テーマ");
  section.append(element("p", "直近4週の件数を色で表示 · 各セルは前4週 → 直近4週 · テーマ名は代表KBのタイトル", "meta"));
  if (!matrix?.length) {
    section.append(element("p", "製品とテーマを比較できるデータがありません。"));
    return section;
  }
  const scroll = element("div", null, "insight-matrix-scroll");
  scroll.tabIndex = 0;
  scroll.setAttribute("role", "region");
  scroll.setAttribute("aria-label", "製品 × テーマの集計表");
  const table = element("table", null, "insight-matrix");
  const headings = element("tr");
  headings.append(element("th", "製品"));
  for (const name of topics) {
    const header = element("th", name);
    header.scope = "col";
    headings.append(header);
  }
  const head = element("thead");
  head.append(headings);
  const body = element("tbody");
  const maximum = Math.max(1, ...matrix.flatMap(row => row.counts.map(pair => pair[1])));
  for (const {name, counts} of matrix) {
    const row = element("tr");
    const heading = element("th", name);
    heading.scope = "row";
    row.append(heading);
    for (const [before, after] of counts) {
      const cell = element("td", before + " → " + after);
      cell.style.setProperty("--intensity", 28 * Math.sqrt(after / maximum) + "%");
      row.append(cell);
    }
    body.append(row);
  }
  table.append(head, body);
  scroll.append(table);
  section.append(scroll);
  return section;
}

function semanticMap({map, topics, middle}) {
  const section = panel("KBの意味的な地図");
  section.append(element("p", "直近8週の索引済みKBから各テーマ最大40件。位置は内容の類似性を2次元に近似したものです。", "meta"));
  if (!map?.length) {
    section.append(element("p", "地図に表示できるテーマがありません。"));
    return section;
  }
  const pickTheme = element("select");
  const pickPeriod = element("select");
  const pickArticle = element("select");
  const filters = element("div", null, "insight-map-filters");
  for (const [name, control] of [["テーマ", pickTheme], ["期間", pickPeriod], ["KB", pickArticle]]) {
    const label = element("label", name);
    label.append(control);
    filters.append(label);
  }
  function option(label, value) {
    const item = element("option", label);
    item.value = value;
    return item;
  }
  pickTheme.append(option("すべて", ""));
  pickPeriod.append(option("8週間", ""), option("直近4週", "recent"), option("前4週", "previous"));
  topics.forEach((name, index) => pickTheme.append(option(name, index)));
  const plot = element("div", null, "insight-map");
  const detail = element("p", null, "insight-map-detail");
  detail.setAttribute("aria-live", "polite");
  const position = (value, low, high) => low === high ? 50 : 5 + 90 * (value - low) / (high - low);
  const points = map.map(point => {
    const mark = element("button", null, "insight-point");
    mark.type = "button";
    mark.dataset.topic = point.topic;
    if (point.day >= middle) mark.classList.add("insight-point-recent");
    mark.title = point.title;
    mark.setAttribute("aria-label", point.title + " · " + point.day);
    mark.addEventListener("click", () => select(point));
    plot.append(mark);
    return {...point, mark};
  });
  function select(point) {
    const entry = points.find(item => item.article_number === point.article_number);
    for (const item of points) item.mark.setAttribute("aria-pressed", String(item === entry));
    pickArticle.value = point.article_number;
    detail.replaceChildren(articleLink(point.article_number, point.title, point.version_id),
      " · " + point.day + " · " + topics[point.topic]);
  }
  function filter() {
    const themePoints = points.filter(point => pickTheme.value === "" || +pickTheme.value === point.topic);
    const visible = themePoints.filter(point => !pickPeriod.value ||
      (pickPeriod.value === "recent" ? point.day >= middle : point.day < middle));
    const bounds = key => [Math.min(...themePoints.map(point => point[key])),
      Math.max(...themePoints.map(point => point[key]))];
    const [minX, maxX] = bounds("x");
    const [minY, maxY] = bounds("y");
    const visibleSet = new Set(visible);
    for (const point of points) {
      point.mark.hidden = !visibleSet.has(point);
      if (!point.mark.hidden) {
        point.mark.style.left = position(point.x, minX, maxX) + "%";
        point.mark.style.bottom = position(point.y, minY, maxY) + "%";
      }
    }
    pickArticle.replaceChildren(...visible.map(point =>
      option(point.article_number + " · " + point.title, point.article_number)));
    pickArticle.disabled = !visible.length;
    if (visible.length) select(visible[0]);
    else detail.textContent = "選択した期間に表示できるKBがありません。";
  }
  pickTheme.addEventListener("change", filter);
  pickPeriod.addEventListener("change", filter);
  pickArticle.addEventListener("change", () => select(points.find(point => point.article_number === pickArticle.value)));
  filter();
  section.append(filters, element("p", "色はテーマ · 大きな点は直近4週に更新されたKB", "meta"), plot, detail);
  return section;
}

async function insightsScreen(root, signal) {
  lastHome = "#insights";
  const heading = panel("KBの傾向分析");
  heading.append(link("検索・ダッシュボードへ", "#overview"));
  root.append(heading);
  const data = await api("insights", signal);
  if (signal.aborted) return;
  root.append(productInsights(data), returnInsights(data));
  if (data.semantic.status === "ready") {
    root.append(productThemeInsights(data.semantic), semanticMap(data.semantic));
  } else {
    const section = panel("製品 × テーマとKBの意味的な地図");
    const labels = {
      unavailable: "意味検索の集計を利用できません。",
      insufficient: "傾向を表示するための索引済みKBが不足しています。",
      limit: "意味検索の集計対象が上限を超えています。",
    };
    section.append(element("p", labels[data.semantic.status] || "テーマ情報を表示できません。"));
    root.append(section);
  }
}

function formatTime(value) {
  const date = value && new Date(value);
  return date && !Number.isNaN(date.getTime()) ?
    new Intl.DateTimeFormat("ja-JP", {dateStyle: "short", timeStyle: "short"}).format(date) : "未確認";
}

function extensionPanel() {
  const section = panel("Chrome拡張機能");
  section.classList.add("extension-panel");
  const actions = element("div", null, "extension-actions");
  const download = link("拡張機能をダウンロード（ZIP）", "/downloads/local-kb-queue.zip");
  download.classList.add("download-button");
  const version = element("span", "", "meta");
  actions.append(download, version);
  const help = element("details", null, "extension-help");
  const instructions = element("ol");
  for (const step of [
    "ZIPをWindows PCの固定の場所に展開します。",
    "Chromeで chrome://extensions/ を開き、デベロッパー モードをオンにします。",
    "「パッケージ化されていない拡張機能を読み込む」から、manifest.json がある chrome-extension フォルダを選びます。",
    "フクロウのアイコンから「設定」を開き、対象KBサイトのドメイン名、このLocal KBのURL、共有キューのトークンを設定します。",
    "「KB番号のみ」または「タイトルと本文も直接登録」を選び、自動確認と自動連携を有効にします。本文モードでは本文のCSSセレクターも設定します。",
    "必要に応じてこのChromeのニックネームを入力して保存し、Chromeが示すサイトへのアクセスを許可します。",
  ]) instructions.append(element("li", step));
  help.append(element("summary", "Windowsでのインストール・更新方法"), instructions,
    element("p", "共有キューのトークンはLocal KBの管理者から受け取ってください。Windowsではローカルヘルパーの登録は不要です。", "meta"),
    element("h3", "インストール済みの拡張機能を更新する"),
    element("p", "新しいZIPを展開し、現在Chromeに読み込ませている同じ chrome-extension フォルダへ上書きします。chrome://extensions/ で Local KB Queue を再読み込みすると、同じ設定を引き継げます。"));
  const icons = element("details", null, "extension-help");
  const legend = element("ul", null, "extension-legend");
  icons.append(element("summary", "アイコンの意味"), legend);
  section.append(actions, help, icons);
  void api("extension").then(info => {
    version.textContent = "配布バージョン " + info.version;
  }).catch(() => {
    version.textContent = "配布版を確認できません。";
  });
  void import("/extension-icons.mjs").then(({drawIcon, states}) => {
    for (const [state, {mark, label}] of Object.entries(states)) {
      const item = element("li");
      if (typeof OffscreenCanvas !== "undefined") {
        const canvas = element("canvas");
        canvas.width = canvas.height = 24;
        canvas.setAttribute("aria-hidden", "true");
        canvas.getContext("2d").putImageData(drawIcon(state, 24), 0, 0);
        item.append(canvas);
      } else {
        item.append(element("span", mark || "–"));
      }
      item.append(element("span", label));
      legend.append(item);
    }
  }).catch(() => {
    legend.append(element("li", "アイコン一覧を読み込めませんでした。"));
  });
  return section;
}

function sourcePanel(sources) {
  const section = panel("KBの登録経路");
  const cards = element("div", null, "grid source-metrics");
  for (const [key, label] of Object.entries({
    chrome_matched: "Chromeの直接登録・取得依頼",
    other_or_unknown: "その他・経路不明",
  })) {
    const card = element("div", label, "metric");
    card.append(element("strong", sources[key].toLocaleString("ja-JP")));
    cards.append(card);
  }
  const admin = element("details", null, "source-admin");
  admin.append(element("summary", "通知履歴とIPニックネーム"));
  const access = element("form");
  const label = element("label", "管理トークン");
  const token = element("input");
  token.type = "password";
  token.required = true;
  label.append(token);
  access.append(label, element("button", "履歴を開く"));
  const feedback = element("p", "", "meta");
  feedback.setAttribute("role", "status");
  const results = element("div");
  let sessionToken = "";

  async function request(path, payload) {
    const headers = {Authorization: "Bearer " + sessionToken};
    const options = {headers};
    if (payload) {
      headers["Content-Type"] = "application/json";
      options.method = "POST";
      options.body = JSON.stringify(payload);
    }
    const response = await fetch("/api/v1/sources" + path, options);
    if (!response.ok) {
      if (response.status === 401) throw new Error("管理トークンを確認してください。");
      if (response.status === 404) throw new Error("通知履歴の管理機能が有効になっていません。");
      throw new Error("通知履歴の操作に失敗しました。");
    }
    return response.json();
  }

  async function showNotices(before = "") {
    try {
      const {items, next_before: next} = await request(before ? "?before=" + encodeURIComponent(before) : "");
      const editor = element("form");
      field(editor, "ip", "IPアドレス", new URLSearchParams());
      field(editor, "nickname", "ニックネーム（空欄で解除）", new URLSearchParams());
      editor.append(element("button", "保存"));
      editor.addEventListener("submit", async event => {
        event.preventDefault();
        try {
          await request("/nickname", Object.fromEntries(new FormData(editor)));
          await showNotices(before);
          feedback.textContent = "ニックネームを保存しました。";
        } catch (error) {
          feedback.textContent = error.message;
        }
      });
      const list = listing(items, item => {
        const entry = element("div", null, "notice-row");
        const label = item.nickname ? item.nickname + " · " + item.peer_ip : item.peer_ip;
        const edit = element("button", label, "text-button");
        edit.type = "button";
        edit.addEventListener("click", () => {
          editor.elements.ip.value = item.peer_ip;
          editor.elements.nickname.value = item.nickname || "";
          editor.elements.nickname.focus();
        });
        const installation = item.installation_id ?
          "Chrome " + (item.extension_version || "") + " · " + item.installation_id : "クライアントIDなし";
        const status = {queued: "新規依頼", pending: "依頼済み", refresh_queued: "再取得依頼",
          refresh_pending: "再取得依頼済み", imported: "取得済み", not_comparable: "日時比較不可",
          capture_initial: "本文を直接登録", capture_updated: "本文の更新を登録",
          capture_unchanged: "同一内容", capture_historical: "本文を履歴に保存"};
        entry.append(element("strong", "KB " + item.article_number), " · ", edit,
          element("div", (item.client_nickname ? "拡張の申告名 " + item.client_nickname + " · " : "") +
            installation + " · " + (status[item.status] || item.status) +
            " · " + item.received_at, "meta"));
        return entry;
      }, "通知履歴はまだありません。");
      results.replaceChildren(editor, list);
      if (next) {
        const button = element("button", "以前の通知");
        button.addEventListener("click", () => void showNotices(next));
        results.append(button);
      }
      if (before) {
        const button = element("button", "最新の通知");
        button.addEventListener("click", () => void showNotices());
        results.append(button);
      }
    } catch (error) {
      results.replaceChildren();
      feedback.textContent = error.message;
    }
  }

  access.addEventListener("submit", event => {
    event.preventDefault();
    sessionToken = token.value.trim();
    token.value = "";
    feedback.textContent = "";
    void showNotices();
  });
  admin.addEventListener("toggle", () => {
    if (!admin.open) {
      sessionToken = "";
      results.replaceChildren();
      feedback.textContent = "";
    }
  });
  admin.append(access, feedback, results);
  section.append(cards, element("p", "初回取り込みより前に届いた同じKB番号のChrome依頼を照合しています。", "meta"), admin);
  return section;
}

function issuePanel(issues, lastFileCheck) {
  const section = panel("要対応の入力ファイル");
  section.id = "import-issues";
  const status = element("p", issues.length ? issues.length.toLocaleString("ja-JP") + "件が要対応" :
    "要対応の入力ファイルはありません。", issues.length ? "maintenance-alert" : "meta");
  const lastCheck = element("p", "最終ファイル確認 " + formatTime(lastFileCheck), "meta");
  if (lastFileCheck) lastCheck.title = lastFileCheck;
  section.append(status, lastCheck);
  const renderIssue = issue => {
    const row = element("div", null, "issue-row");
    const number = issue.article_number ? "KB " + issue.article_number : "KB番号不明";
    const label = issue.has_article ? articleLink(issue.article_number, number) : element("strong", number);
    row.append(label, element("span", importErrors[issue.error] || issue.error),
      element("span", issue.filename, "meta"));
    return row;
  };
  const renderList = items => {
    const list = listing(items, renderIssue, "");
    list.classList.add("issue-list");
    return list;
  };
  if (issues.length) section.append(renderList(issues.slice(0, 8)));
  if (issues.length > 8) {
    const more = element("details");
    more.append(element("summary", "残り " + (issues.length - 8) + "件を表示"), renderList(issues.slice(8)));
    section.append(more);
  }
  return section;
}

function productPanel(products) {
  const section = panel("製品別の登録KB");
  if (!products.length) {
    section.append(element("p", "製品データはまだありません。", "meta"));
    return section;
  }
  const max = products[0].articles;
  const renderProducts = items => {
    const list = listing(items, item => {
      const row = element("div", null, "product-row");
      const label = link(item.name, "#overview?" + new URLSearchParams({product: item.name}));
      const bar = element("meter");
      bar.min = 0;
      bar.max = max;
      bar.value = item.articles;
      bar.setAttribute("aria-hidden", "true");
      row.append(label, element("strong", item.articles.toLocaleString("ja-JP") + "件"), bar);
      return row;
    }, "一致する製品がありません。");
    list.classList.add("product-list");
    return list;
  };
  const top = 6;
  const leading = renderProducts(products.slice(0, top));
  section.append(leading);
  if (products.length > top) {
    const more = element("details", null, "product-more");
    const label = element("label", "製品名で絞り込み");
    const input = element("input");
    input.type = "search";
    label.append(input);
    const results = element("div");
    results.append(renderProducts(products));
    input.addEventListener("input", () => {
      const query = input.value.trim().toLocaleLowerCase();
      results.replaceChildren(renderProducts(products.filter(item => item.name.toLocaleLowerCase().includes(query))));
    });
    more.append(element("summary", "全 " + products.length + " 製品を表示"), label, results);
    more.addEventListener("toggle", () => {
      leading.hidden = more.open;
      more.querySelector("summary").textContent = more.open ? "上位6製品に戻す" : "全 " + products.length + " 製品を表示";
    });
    section.append(more);
  }
  return section;
}

function field(form, name, text, params, options) {
  const label = element("label", text, name === "q" ? "wide" : "");
  const control = element(options ? "select" : "input");
  control.name = name;
  if (options) {
    for (const [value, caption] of Object.entries(options)) {
      const option = element("option", caption);
      option.value = value;
      control.append(option);
    }
  }
  control.value = params.get(name) || (name === "mode" ? "auto" : "");
  label.append(control);
  form.append(label);
  return control;
}

function productFilters(overview, initial, changed) {
  const wrapper = element("fieldset", null, "filter-block product-filter");
  wrapper.append(element("legend", "製品"));
  const input = element("input");
  input.type = "search";
  input.placeholder = "製品名の一部で候補を絞り込み";
  input.setAttribute("aria-label", "製品候補を検索");
  const count = element("span", "", "meta");
  const top = element("div", null, "product-filter-tools");
  top.append(input, count);
  const list = element("div", null, "product-choices");
  list.append(element("p", "製品を読み込み中…", "meta"));
  wrapper.append(top, list);
  const fold = value => value.normalize("NFKC").toLocaleLowerCase();
  const selected = new Set(initial);
  let catalog = [];
  let loaded = false;
  function selectionChanged() {
    count.textContent = selected.size ? selected.size + "件選択中" : "指定なし";
    for (const control of list.querySelectorAll("input")) {
      control.checked = selected.has(control.value);
      control.disabled = selected.size >= 100 && !control.checked;
    }
  }

  function refresh() {
    if (!loaded) return;
    const query = fold(input.value.trim());
    const matches = catalog.filter(item => item.key.includes(query)).sort((a, b) =>
      Number(b.key.startsWith(query)) - Number(a.key.startsWith(query)) || a.name.localeCompare(b.name, "ja"));
    list.replaceChildren();
    if (!matches.length) list.append(element("p", query ? "一致する製品がありません。" : "登録済みの製品がありません。", "meta"));
    for (const {name} of matches) {
      const label = element("label", null, "product-choice");
      const checkbox = element("input");
      checkbox.type = "checkbox";
      checkbox.value = name;
      checkbox.addEventListener("change", () => {
        if (checkbox.checked) selected.add(name);
        else selected.delete(name);
        selectionChanged();
        changed();
      });
      label.append(checkbox, element("span", name));
      list.append(label);
    }
    selectionChanged();
  }

  input.addEventListener("input", event => {
    if (!event.isComposing) refresh();
  });
  input.addEventListener("compositionend", refresh);
  input.addEventListener("keydown", event => {
    if (event.key === "Enter" && !event.isComposing) event.preventDefault();
  });
  void overview.then(({products}) => {
    catalog = products.map(({name}) => ({name, key: fold(name)}));
    loaded = true;
    refresh();
  }).catch(() => list.replaceChildren(element("p", "製品一覧を読み込めませんでした。", "meta")));
  selectionChanged();
  return {
    wrapper, selected,
    remove(name) { selected.delete(name); selectionChanged(); },
    clear() { selected.clear(); input.value = ""; selectionChanged(); refresh(); },
  };
}

function dateRangeFilter(section, dateFields, startDate, endDate, overview) {
  const millisecondsPerDay = 86_400_000;
  const dayNumber = value => Date.parse(value + "T00:00:00Z") / millisecondsPerDay;
  const dateString = day => new Date(day * millisecondsPerDay).toISOString().slice(0, 10);
  const number = new Intl.NumberFormat("ja-JP");
  const total = element("p", "更新日を読み込み中…", "update-range-total");
  const chart = element("div", null, "update-range-histogram");
  const detail = element("p", "", "meta update-bucket-detail");
  detail.setAttribute("aria-live", "polite");
  const graphic = element("div", null, "update-range-graphic");
  graphic.hidden = true;
  const track = element("div", null, "update-range-track");
  const fill = element("div", null, "update-range-fill");
  track.append(fill);
  const handles = ["開始日", "終了日"].map(label => {
    const input = element("input");
    input.type = "range";
    input.step = "1";
    input.setAttribute("aria-label", "KB更新日の" + label);
    track.append(input);
    return input;
  });
  const ends = element("div", null, "meta update-range-ends");
  const tableDetails = element("details", null, "update-range-table");
  const table = element("table");
  const headers = element("tr");
  for (const heading of ["更新期間", "登録KB"]) {
    const cell = element("th", heading);
    cell.scope = "col";
    headers.append(cell);
  }
  const body = element("tbody");
  const head = element("thead");
  head.append(headers);
  table.append(head, body);
  tableDetails.append(element("summary", "期間別の件数一覧"), table);
  const zoom = element("div", null, "pace-periods update-range-zoom");
  zoom.setAttribute("role", "group");
  zoom.setAttribute("aria-label", "シークバーの表示範囲");
  const zoomButtons = new Map();
  for (const [length, label] of [[30, "30日"], [90, "90日"], [365, "1年"], [1095, "3年"], [0, "全期間"]]) {
    const button = element("button", label);
    button.type = "button";
    button.addEventListener("click", () => showRange(length));
    zoomButtons.set(length, button);
    zoom.append(button);
  }
  const presets = element("div", null, "pace-periods update-range-zoom");
  presets.setAttribute("role", "group");
  presets.setAttribute("aria-label", "検索期間の指定");
  for (const [length, label] of [[7, "直近7日"], [30, "直近30日"], [90, "直近90日"], [0, "指定なし"]]) {
    const button = element("button", label);
    button.type = "button";
    button.addEventListener("click", () => {
      const today = Math.floor(Date.now() / millisecondsPerDay);
      startDate.value = length ? dateString(today - length + 1) : "";
      endDate.value = length ? dateString(today) : "";
      startDate.dispatchEvent(new Event("input", {bubbles: true}));
    });
    presets.append(button);
  }
  graphic.append(zoom, chart, track, ends, detail, tableDetails, presets);
  section.append(total, graphic, dateFields);
  let points = [];
  let first, last;
  let buckets = [];

  function paint() {
    if (!points.length) return;
    const start = startDate.value ? dayNumber(startDate.value) : points[0].day;
    const end = endDate.value ? dayNumber(endDate.value) : points.at(-1).day;
    const clamp = day => Math.min(last, Math.max(first, day));
    const ratio = day => last === first ? 0 : (clamp(day) - first) * 100 / (last - first);
    handles[0].value = String(clamp(start));
    handles[1].value = String(clamp(end));
    handles[0].setAttribute("aria-valuetext", dateString(start));
    handles[1].setAttribute("aria-valuetext", dateString(end));
    fill.style.left = Math.min(ratio(start), ratio(end)) + "%";
    fill.style.right = 100 - Math.max(ratio(start), ratio(end)) + "%";
    const count = points.reduce((sum, item) => sum + (item.day >= start && item.day <= end ? item.count : 0), 0);
    total.replaceChildren("選択期間の登録KB ", element("strong", number.format(count) + "件"));
    if (start < first || end > last) {
      total.append(" · 選択期間の一部は表示範囲外");
    }
    for (const bucket of buckets) {
      bucket.button.classList.toggle("outside-range", bucket.end < start || bucket.start > end);
    }
  }

  function pick(index) {
    const value = Number(handles[index].value);
    const otherField = index === 0 ? endDate : startDate;
    const other = otherField.value ? dayNumber(otherField.value) :
      (index === 0 ? points.at(-1).day : points[0].day);
    const day = index === 0 ? Math.min(value, other) : Math.max(value, other);
    if (day < first || day > last) {
      paint();
      return;
    }
    const field = index === 0 ? startDate : endDate;
    const bound = index === 0 ? points[0].day : points.at(-1).day;
    field.value = day === bound ? "" : dateString(day);
    field.dispatchEvent(new Event("input", {bubbles: true}));
  }

  handles.forEach((input, index) => input.addEventListener("input", event => {
    event.stopPropagation();
    pick(index);
  }));
  track.addEventListener("click", event => {
    if (event.target !== track || !points.length || first === last) return;
    const {left, width} = track.getBoundingClientRect();
    const fraction = Math.min(1, Math.max(0, (event.clientX - left) / width));
    const day = Math.round(first + fraction * (last - first));
    const low = Number(handles[0].value);
    const high = Number(handles[1].value);
    const index = low === high ? Number(day > high) : Number(day - low > high - day);
    handles[index].value = String(day);
    handles[index].focus();
    pick(index);
  });
  startDate.addEventListener("input", paint);
  endDate.addEventListener("input", paint);
  void overview.then(({update_dates: distribution}) => {
    points = distribution.map(item => ({day: dayNumber(item.date), count: item.count}));
    if (!points.length) {
      total.textContent = "更新日が記録されたKBはありません。";
      return;
    }
    const zoomStart = points.at(-1).day - 364;
    const includesOlderDate = [startDate, endDate].some(field => field.value && dayNumber(field.value) < zoomStart);
    showRange(includesOlderDate ? 0 : 365);
  }).catch(() => { total.textContent = "更新日分布を読み込めませんでした。"; });

  function showRange(length) {
    last = points.at(-1).day;
    first = length ? Math.max(points[0].day, last - length + 1) : points[0].day;
    for (const [period, button] of zoomButtons) {
      button.setAttribute("aria-pressed", String(period === length));
    }
    chart.replaceChildren();
    body.replaceChildren();
    ends.replaceChildren();
    for (const input of handles) {
      input.min = String(first);
      input.max = String(last);
      input.disabled = first === last;
    }
    ends.append(element("span", dateString(first)), element("span", dateString(last)));
    const span = last - first + 1;
    const bucketCount = Math.min(24, span);
    buckets = Array.from({length: bucketCount}, (_, index) => {
      const start = first + Math.floor(index * span / bucketCount);
      const end = first + Math.floor((index + 1) * span / bucketCount) - 1;
      const count = points.reduce((sum, item) => sum + (item.day >= start && item.day <= end ? item.count : 0), 0);
      const period = start === end ? dateString(start) : dateString(start) + " 〜 " + dateString(end);
      return {start, end, period, count};
    });
    const largest = Math.max(1, ...buckets.map(bucket => bucket.count));
    for (const bucket of buckets) {
      const button = element("button", null, "update-bucket");
      button.type = "button";
      const caption = bucket.period + "：" + number.format(bucket.count) + "件";
      button.setAttribute("aria-label", caption);
      button.title = caption;
      const bar = element("span", null, "update-bucket-bar");
      const plot = element("span", null, "update-bucket-plot");
      bar.style.height = (bucket.count ? Math.max(3, bucket.count * 100 / largest) : 0) + "%";
      plot.append(bar);
      button.append(element("span", number.format(bucket.count), "update-bucket-count"), plot);
      for (const event of ["mouseenter", "focus", "click"]) {
        button.addEventListener(event, () => { detail.textContent = caption; });
      }
      chart.append(button);
      bucket.button = button;
      const row = element("tr");
      row.append(element("td", bucket.period), element("td", number.format(bucket.count) + "件"));
      body.append(row);
    }
    detail.textContent = "表示範囲を切り替えても検索条件は維持されます。日付は直接入力できます。";
    graphic.hidden = false;
    paint();
  }
  return paint;
}

function searchScreen(root, params, home, overview) {
  const form = element("form", null, "panel kb-search");
  form.setAttribute("role", "search");
  const primary = element("div", null, "search-primary");
  field(primary, "q", "キーワード / KB番号", params);
  primary.querySelector("label").classList.add("search-input");
  primary.querySelector("label").firstChild.replaceWith(element("span", "キーワード / KB番号", "sr-only"));
  const input = primary.querySelector("input");
  input.type = "search";
  input.placeholder = "例：KB 123、エラーメッセージ、ファイルパス";
  const button = element("button", "検索");
  button.type = "submit";
  primary.append(button);
  const summary = element("button", "詳細条件", "filter-toggle");
  summary.type = "button";
  summary.setAttribute("aria-expanded", "false");
  summary.setAttribute("aria-controls", "search-filters");
  const filters = element("div", null, "advanced-filters");
  filters.id = "search-filters";
  filters.hidden = true;
  summary.addEventListener("click", () => {
    filters.hidden = !filters.hidden;
    summary.setAttribute("aria-expanded", String(!filters.hidden));
  });
  const picker = productFilters(overview, params.getAll("product"), () => schedule(0));
  const groups = element("div", null, "filter-blocks");
  const dates = element("fieldset", null, "filter-block updated-date-filter");
  dates.append(element("legend", "KB更新日"));
  const dateFields = element("div", null, "filter-field-row");
  const startDate = field(dateFields, "updated_date_from", "開始日", params);
  const endDate = field(dateFields, "updated_date_to", "終了日", params);
  startDate.type = endDate.type = "date";
  const updateDateRange = dateRangeFilter(dates, dateFields, startDate, endDate, overview);
  const attachments = element("fieldset", null, "filter-block");
  attachments.append(element("legend", "添付ファイル"));
  const attachFields = element("div", null, "filter-field-row");
  const filename = field(attachFields, "filename", "ファイル名", params);
  const attachment = field(attachFields, "attachment_state", "添付状態", params, {"": "すべて", ...states});
  attachments.append(attachFields);
  const display = element("fieldset", null, "filter-block");
  display.append(element("legend", "検索と表示"));
  const displayFields = element("div", null, "filter-field-row");
  const modeLabels = {hybrid: "キーワード＋意味検索", auto: "キーワード／KB番号", kb_id: "KB番号", fulltext: "全文", substring: "部分一致"};
  const mode = field(displayFields, "mode", "検索方式", params, modeLabels);
  if (!params.has("mode") || !mode.value) mode.value = "hybrid";
  const limit = field(displayFields, "limit", "1ページの表示件数", params, {20: "20件", 25: "25件", 50: "50件", 100: "100件"});
  limit.value = params.get("limit") || "20";
  display.append(displayFields);
  groups.append(dates, attachments, display);
  filters.append(picker.wrapper, groups);
  const chips = element("div", null, "filter-chips");
  chips.setAttribute("aria-label", "適用中の詳細条件");
  function selectedFilters(query) {
    const result = query.getAll("product").map(name => [name, () => picker.remove(name)]);
    if (query.has("updated_date_from") || query.has("updated_date_to")) {
      result.push(["KB更新日 " + (query.get("updated_date_from") || "") + " 〜 " +
        (query.get("updated_date_to") || ""), () => {
          startDate.value = endDate.value = "";
          updateDateRange();
        }]);
    }
    if (query.get("filename")) result.push(["ファイル名 " + query.get("filename"), () => { filename.value = ""; }]);
    if (query.get("attachment_state")) result.push([
      states[query.get("attachment_state")] || "添付状態", () => { attachment.value = ""; },
    ]);
    if (query.get("mode") && query.get("mode") !== "hybrid") result.push([
      modeLabels[query.get("mode")] || "検索方式", () => { mode.value = "hybrid"; },
    ]);
    return result;
  }
  const updateSummary = query => {
    const active = selectedFilters(query);
    summary.textContent = active.length ? "詳細条件（" + active.length + "）" : "詳細条件";
    chips.replaceChildren();
    chips.hidden = !active.length;
    if (!active.length) return;
    for (const [label, remove] of active) {
      const chip = element("button", null, "filter-chip");
      chip.type = "button";
      chip.setAttribute("aria-label", label + "を解除");
      const mark = element("span", "×");
      mark.setAttribute("aria-hidden", "true");
      chip.append(element("span", label), mark);
      chip.addEventListener("click", () => {
        remove();
        summary.focus();
        schedule(0);
      });
      chips.append(chip);
    }
    const clear = element("button", "詳細条件をクリア", "text-button");
    clear.type = "button";
    clear.addEventListener("click", () => {
      for (const [, remove] of active) remove();
      picker.clear();
      summary.focus();
      schedule(0);
    });
    chips.append(clear);
  };
  updateSummary(params);
  primary.append(summary);
  form.append(primary, chips, filters);
  const status = element("div", null, "meta result-status");
  status.setAttribute("role", "status");
  const statusText = element("span");
  const progress = element("span", null, "search-progress");
  progress.setAttribute("aria-hidden", "true");
  progress.hidden = true;
  status.append(progress, statusText);
  const results = element("section");
  results.setAttribute("aria-label", "検索結果");
  const workspace = element("div", null, "knowledge-columns");
  const list = element("div", null, "knowledge-list");
  const preview = element("aside", null, "knowledge-preview");
  preview.setAttribute("aria-label", "記事プレビュー");
  preview.hidden = true;
  list.append(status, results);
  workspace.append(list, preview);
  root.append(form, workspace);
  let selectedLink;
  let previewRequest;
  function closePreview(restoreFocus = true) {
    previewRequest?.abort();
    preview.hidden = true;
    preview.replaceChildren();
    selectedLink?.removeAttribute("aria-current");
    if (restoreFocus) selectedLink?.focus();
    selectedLink = null;
  }
  results.addEventListener("click", async event => {
    const target = event.target.closest("h2 a");
    if (!target || !matchMedia("(min-width: 960px)").matches ||
        event.metaKey || event.ctrlKey || event.altKey || event.shiftKey) return;
    event.preventDefault();
    closePreview(false);
    selectedLink = target;
    target.setAttribute("aria-current", "true");
    previewRequest = new AbortController();
    const {signal} = previewRequest;
    const close = element("button", "閉じる");
    close.addEventListener("click", () => closePreview());
    const actions = element("div", null, "preview-actions");
    actions.append(close, link("単独で開く", target.getAttribute("href")));
    const content = element("div");
    preview.append(actions, content);
    preview.hidden = false;
    content.setAttribute("aria-busy", "true");
    try {
      await articleScreen(content, new URLSearchParams(target.hash.split("?")[1]), signal);
    } catch (error) {
      if (!signal.aborted) content.append(element("p", error.message, "error"));
    } finally {
      content.removeAttribute("aria-busy");
    }
  });
  root.addEventListener("keydown", event => {
    if (event.key === "Escape" && !preview.hidden) closePreview();
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      const links = [...results.querySelectorAll("h2 a")];
      const index = links.indexOf(document.activeElement);
      if (index < 0) return;
      event.preventDefault();
      links[index + (event.key === "ArrowDown" ? 1 : -1)]?.focus();
    }
  });
  const apply = element("button", "統合結果を表示");
  apply.hidden = true;
  status.append(apply);
  let interacted = false;
  results.addEventListener("focusin", () => { interacted = true; });
  window.addEventListener("scroll", () => {
    if (root.isConnected && !results.hidden) interacted = true;
  }, {signal: workspaceLifetime.signal});
  let pending;
  workspaceLifetime.signal.addEventListener("abort", () => {
    cancelPendingSearch();
    previewRequest?.abort();
    clearTimeout(timer);
  });
  let timer;
  function cancelPendingSearch() {
    const active = pending && !pending.signal.aborted;
    pending?.abort();
    pending = null;
    invalidateSearch(active);
  }
  let composing = false;
  const formQuery = () => {
    const query = new URLSearchParams(params);
    query.delete("page");
    query.delete("product");
    for (const product of picker.selected) query.append("product", product);
    for (const [name, value] of new FormData(form)) {
      const isDefault = (name === "mode" && value === "hybrid") || (name === "limit" && value === "20");
      if (value.trim() && !isDefault) query.set(name, value);
      else query.delete(name);
    }
    return query;
  };
  async function update(query) {
    if (!root.isConnected) return;
    const text = query.get("q")?.trim() || "";
    apply.hidden = true;
    interacted = false;
    const hasQuery = text || selectedFilters(query).length ||
      ["fetched_from", "fetched_to", "updated_from", "updated_to"].some(key => query.has(key));
    home.hidden = Boolean(hasQuery);
    status.hidden = results.hidden = !hasQuery;
    root.classList.toggle("has-search-results", Boolean(hasQuery));
    if (!hasQuery) {
      closePreview(false);
      results.replaceChildren();
      results.removeAttribute("aria-busy");
      return;
    }
    pending = new AbortController();
    const {signal} = pending;
    const searchMode = query.get("mode") || "hybrid";
    const useHybrid = searchMode === "hybrid";
    const request = new URLSearchParams(query);
    request.set("mode", useHybrid ? "auto" : searchMode);
    request.set("prefix", "1");
    request.set("search_client", searchClient);
    request.set("search_sequence", String(searchSequence));
    request.set("limit", query.get("limit") || "20");
    const isCurrent = () => !signal.aborted && root.isConnected;
    const countText = result => "全 " + result.total_items.toLocaleString("ja-JP") +
      " 件・全 " + result.total_pages.toLocaleString("ja-JP") + " ページ" +
      (result.approximate ? " · 表記が近い語で検索" : "");
    statusText.textContent = "キーワードを検索中…";
    progress.hidden = false;
    results.setAttribute("aria-busy", "true");
    try {
      if (query.has("updated_date_from") && query.has("updated_date_to") &&
          query.get("updated_date_from") > query.get("updated_date_to")) {
        throw new Error("KB更新日の終了日を開始日以降にしてください。");
      }
      const started = performance.now();
      const keyword = await api("search?" + request, signal);
      if (!isCurrent()) return;
      const enrich = useHybrid && keyword.semantic_enabled && text && !/^(?:KB\s*)?[0-9]{1,32}$/i.test(text);
      const requestedPage = Number(query.get("page") || "1");
      renderResults(results, query, keyword, {provisional: enrich, requestedPage});
      results.inert = false;
      statusText.textContent = countText(keyword);
      results.removeAttribute("aria-busy");
      if (!enrich) return;

      statusText.textContent = "キーワード " + keyword.total_items.toLocaleString("ja-JP") +
        " 件 · 意味が近いKBを検索中…";
      request.set("mode", "hybrid");
      await new Promise(resolve => setTimeout(resolve, Math.max(0, 50 - (performance.now() - started))));
      if (!isCurrent()) return;
      const semanticRequest = new AbortController();
      const cancelSemantic = () => semanticRequest.abort();
      signal.addEventListener("abort", cancelSemantic, {once: true});
      const deadline = setTimeout(cancelSemantic, 1500);
      try {
        const merged = await api("search?" + request, semanticRequest.signal);
        if (!isCurrent()) return;
        if (merged.semantic_status === "active") {
          const show = () => {
            if (!isCurrent()) return;
            const selected = selectedLink?.getAttribute("href");
            renderResults(results, query, merged);
            selectedLink = [...results.querySelectorAll("h2 a")].find(a => a.getAttribute("href") === selected);
            selectedLink?.setAttribute("aria-current", "true");
            statusText.textContent = "統合 · " + countText(merged);
            apply.hidden = true;
          };
          if (interacted || results.matches(":hover") || !preview.hidden) {
            apply.textContent = `統合結果 ${merged.total_items.toLocaleString("ja-JP")}件を表示`;
            apply.onclick = () => {
              show();
              (selectedLink || results.querySelector("h2 a") || input).focus({preventScroll: true});
            };
            apply.hidden = false;
            statusText.textContent = "語句 · " + countText(keyword);
          } else show();
          return;
        }
      } catch {
        if (!isCurrent()) return;
      } finally {
        clearTimeout(deadline);
        signal.removeEventListener("abort", cancelSemantic);
      }
      if (!interacted && !results.matches(":hover") && preview.hidden) {
        renderResults(results, query, keyword);
      }
      statusText.textContent = countText(keyword) + " · キーワード検索結果を表示中";
      apply.textContent = "意味検索を再試行";
      apply.onclick = () => {
        cancelPendingSearch();
        void update(query);
      };
      apply.hidden = false;
    } catch (error) {
      if (!isCurrent()) return;
      results.replaceChildren();
      statusText.textContent = error.message;
    } finally {
      if (isCurrent()) {
        pending = null;
        progress.hidden = true;
        results.removeAttribute("aria-busy");
      }
    }
  }
  function schedule(delay) {
    clearTimeout(timer);
    cancelPendingSearch();
    results.inert = true;
    apply.hidden = true;
    progress.hidden = true;
    const query = formQuery();
    updateSummary(query);
    lastHome = "#overview" + (query.size ? "?" + query : "");
    history.replaceState(null, "", lastHome);
    timer = setTimeout(() => update(query), delay);
  }
  form.addEventListener("compositionstart", event => {
    if (picker.wrapper.contains(event.target)) return;
    composing = true;
    clearTimeout(timer);
    cancelPendingSearch();
    results.inert = true;
    apply.hidden = true;
    progress.hidden = true;
    if (!status.hidden) statusText.textContent = "入力中…";
  });
  form.addEventListener("compositionend", event => {
    if (picker.wrapper.contains(event.target)) return;
    composing = false;
    schedule(150);
  });
  form.addEventListener("input", event => {
    if (picker.wrapper.contains(event.target)) return;
    if (!composing && !event.isComposing) {
      schedule(event.target.tagName === "SELECT" ? 0 : 150);
    }
  });
  form.addEventListener("submit", event => {
    event.preventDefault();
    if (!composing) schedule(0);
  });
  void update(params);
}

function renderResults(root, params, {items, page, has_more: hasMore, total_pages: totalPages},
                       {provisional = false, requestedPage = 1} = {}) {
  const focus = root.contains(document.activeElement) && document.activeElement.getAttribute("href");
  root.replaceChildren();
  if (provisional && (!items.length || page !== requestedPage)) return;
  if (!items.length) root.append(element("p", "該当するKBはありません。"));
  for (const item of items) {
    const card = element("article", null, "panel search-result");
    card.append(element("div", "KB " + item.article_number, "kb-id"));
    const title = element("h2");
    const match = item.body_match?.length || item.title_match?.length;
    if (match || item.semantic_excerpt) {
      card.append(element("span", match && item.semantic_excerpt ? "語句＋意味" :
        match ? "語句一致" : "意味が近い", "match-label"));
    }
    if (item.analysis_match) card.append(element("span", "検索補助一致", "match-label"));
    const titleLink = articleLink(item.article_number, item.title, item.version_id);
    if (item.title_match?.length) {
      titleLink.replaceChildren();
      appendMatches(titleLink, item.title_match);
    }
    title.append(titleLink);
    card.append(title);
    const excerpt = item.body_match || [];
    if (item.summary) {
      const summary = element("p", null, "result-summary");
      if (item.summary_source === "analysis") {
        summary.append(element("span", "AI分析の概要", "analysis-summary-label"), " ");
      }
      summary.append(item.summary);
      card.append(summary);
    }
    if (excerpt.length) {
      const context = element("div", null, "result-context");
      const passage = element("p");
      appendMatches(passage, excerpt);
      context.append(element("span", "本文の一致箇所", "meta"), passage);
      card.append(context);
    } else if (item.semantic_excerpt) {
      const context = element("div", null, "result-context");
      context.append(element("span", "意味が近い本文", "meta"), element("p", item.semantic_excerpt));
      card.append(context);
    }
    root.append(card);
  }
  const controls = element("div", null, "pagination");
  const pageLink = (label, target) => {
    const query = new URLSearchParams(params);
    query.set("page", target);
    return link(label, "#overview?" + query);
  };
  if (page > 1) controls.append(pageLink("前へ", page - 1));
  controls.append(element("span", page + " / " + totalPages + " ページ"));
  if (hasMore) controls.append(pageLink("次へ", page + 1));
  if (totalPages) root.append(controls);
  if (focus) {
    [...root.querySelectorAll("a")].find(item => item.getAttribute("href") === focus)?.focus({preventScroll: true});
  }
}

function appendMatches(node, parts) {
  for (const part of parts) node.append(part.match ? element("mark", part.text) : part.text);
}

function recapturePanel(pendingCount) {
  const section = panel("Chromeで再取得するKB");
  const content = element("div");
  const refresh = element("button", "一覧を更新");
  const update = async () => {
    refresh.disabled = true;
    try {
      const {items} = await api("recapture");
      const renderItem = item => {
        const row = element("span");
        const source = sourceLink(item.url);
        if (source) source.textContent = "Chromeで原文を開く";
        row.append(articleLink(item.article_number, "KB " + item.article_number + " · " + item.title));
        if (source) row.append(" · ", source);
        return row;
      };
      content.replaceChildren(listing(items.slice(0, 6), renderItem, "再取得待ちのKBはありません。"));
      if (items.length > 6) {
        const more = element("details");
        more.append(element("summary", "残り " + (items.length - 6) + "件を表示"),
          listing(items.slice(6), renderItem, ""));
        content.append(more);
      }
    } catch (error) {
      content.textContent = error.message;
    } finally {
      refresh.disabled = false;
    }
  };
  refresh.addEventListener("click", update);
  section.append(element("p", "取得・再取得待ちの候補 " +
    (pendingCount == null ? "確認不可" : pendingCount.toLocaleString("ja-JP") + "件"), "meta"),
    element("p", "原文を開くと、本文取得モードのChrome拡張が取り込みます。", "meta"),
    content, refresh);
  void update();
  return section;
}

function recaptureControl(number) {
  const container = element("div", null, "recapture-control");
  const open = element("button", "再取得");
  const form = element("form");
  form.hidden = true;
  const token = field(form, "token", "共有キューのトークン", new URLSearchParams());
  token.type = "password";
  token.required = true;
  token.autocomplete = "off";
  const submit = element("button", "再取得を依頼");
  const status = element("p", null, "meta");
  status.setAttribute("role", "status");
  form.append(submit);
  open.addEventListener("click", () => {
    form.hidden = !form.hidden;
    if (!form.hidden) {
      token.value = recaptureToken;
      (token.value ? submit : token).focus();
    }
  });
  form.addEventListener("submit", async event => {
    event.preventDefault();
    submit.disabled = true;
    try {
      const response = await fetch("/api/v1/recapture", {
        method: "POST",
        headers: {"Content-Type": "application/json", Authorization: "Bearer " + token.value.trim()},
        body: JSON.stringify({number}),
      });
      if (response.status === 401) throw new Error("共有キューのトークンを確認してください。");
      if (response.status === 404) throw new Error("共有キューの設定を確認してください。");
      if (!response.ok) throw new Error("再取得を依頼できませんでした。");
      recaptureToken = token.value.trim();
      token.value = "";
      form.hidden = true;
      status.textContent = "再取得待ちに追加しました。Chromeで記事の原文を開いてください。";
      open.focus();
    } catch (error) {
      status.textContent = error.message;
    } finally {
      submit.disabled = false;
    }
  });
  container.append(open, form, status);
  return container;
}

function sourceLink(url) {
  try {
    const target = new URL(url);
    if (["https:", "http:"].includes(target.protocol)) {
      const source = link("記事の参照元を開く（新しいタブ）", target.href);
      source.target = "_blank";
      source.rel = "noopener noreferrer";
      return source;
    }
  } catch {
    return null;
  }
  return null;
}

async function articleScreen(root, params, signal) {
  const number = params.get("number") || "";
  const versionId = params.get("version");
  const data = await api("articles/" + encodeURIComponent(number) +
    (versionId ? "?" + new URLSearchParams({version: versionId}) : ""), signal);
  if (signal?.aborted) return;
  const {version, fetch: dates} = data;
  const back = link("← " + (lastHome.startsWith("#attention") ? "注目KBに戻る" : lastHome.includes("?") ? "検索結果に戻る" : "トップページに戻る"), lastHome);
  back.classList.add("back-link");
  const heading = element("div", null, "panel article-heading");
  heading.append(element("span", "KB " + number, "kb-id"),
    element("span", version.public_id === data.current_version_id ? "現行版" : "過去版", "activity-kind"),
    element("h1", version.title));
  const source = sourceLink(version.url);
  if (source) heading.append(source);
  heading.append(recaptureControl(number));
  heading.append(element("p", (data.products.join(" / ") || "製品記載なし") +
    " · KB更新 " + (dates.updated_raw || "不明") +
    " · 取得 " + (dates.fetched_at || "不明"), "meta"));
  if (!signal) root.append(back);
  root.append(heading);
  const body = panel("本文");
  if (data.analysis_summary) {
    const summary = element("section", null, "article-analysis-summary");
    summary.append(element("h3", "AI分析の概要"), element("p", data.analysis_summary));
    body.append(summary);
  }
  for (const section of data.sections) {
    if (section.heading) body.append(element("h3", section.heading));
    body.append(element("pre", section.text));
  }
  const attachments = panel("添付情報");
  attachments.append(element("p", states[version.attachment_state]));
  if (data.attachments.length) attachments.append(listing(data.attachments, item =>
    element("span", (item.filename || "ファイル名不明") +
      (item.display_updated_time ? " · " + item.display_updated_time : "")), ""));
  const versions = panel("保存済みの版");
  versions.append(listing(data.versions, item =>
    articleLink(number,
      (item.fetched_at || item.ingested_at) + (item.version_id === data.current_version_id ? " · 現行版" : ""),
      item.version_id), "保存済みの版はありません。"));
  const history = panel("変更履歴");
  history.append(listing(data.changes, change => {
    const detail = element("details");
    detail.append(element("summary", kinds[change.kind] + " · " + (change.fetched_at || change.ingested_at)),
      articleLink(number, "変更後の版", change.to_version_id));
    if (change.from_version_id) {
      detail.append(" · ", articleLink(number, "変更前の版", change.from_version_id));
    }
    const labels = {title: "タイトル", url: "URL", products: "製品", attachments: "添付情報",
      attachment_state: "添付状態", updated_time: "KB更新日時"};
    for (const [key, caption] of Object.entries(labels)) {
      if (change.diff[key]) {
        const [before, after] = change.diff[key];
        const display = value => value == null ? "—" : typeof value === "string" ? value : JSON.stringify(value);
        detail.append(element("p", caption + "　" + display(before) + " → " + display(after)));
      }
    }
    if (change.diff.body?.length) detail.append(element("pre", change.diff.body.join("\n"), "diff"));
    return detail;
  }, "変更履歴はありません。"));
  const analysis = element("details", null, "panel analysis-panel");
  analysis.append(element("summary", "AI分析"));
  if (signal) {
    const tabs = element("div", null, "preview-tabs");
    tabs.setAttribute("aria-label", "表示内容");
    const sections = [["本文", body], ["AI分析", analysis], ["変更履歴", history], ["添付", attachments], ["保存済みの版", versions]];
    for (const [label, section] of sections) {
      const tab = element("button", label);
      tab.setAttribute("aria-pressed", String(section === body));
      section.hidden = section !== body;
      tab.addEventListener("click", () => {
        for (const [, item] of sections) item.hidden = item !== section;
        for (const button of tabs.children) button.setAttribute("aria-pressed", String(button === tab));
        if (section === analysis) analysis.open = true;
      });
      tabs.append(tab);
    }
    root.append(tabs, ...sections.map(([, section]) => section));
  } else root.append(versions, body, analysis, attachments, history);
  analysis.addEventListener("toggle", () => {
    if (!analysis.open || analysis.dataset.loaded) return;
    analysis.dataset.loaded = "true";
    void import("/analysis-ui.mjs").then(module => module.mountAnalysis(analysis, number, version.public_id))
      .catch(() => analysis.append(element("p", "AI分析を表示できませんでした。", "error")));
  });
}

async function render() {
  workspaceLifetime?.abort();
  workspaceLifetime = new AbortController();
  const generation = ++navigation;
  const [screen, query] = location.hash.slice(1).split("?", 2);
  const root = element("div");
  view.replaceChildren(root);
  root.setAttribute("aria-busy", "true");
  try {
    if (screen === "article") await articleScreen(root, new URLSearchParams(query));
    else if (screen === "insights") await insightsScreen(root, workspaceLifetime.signal);
    else if (screen === "attention") {
      lastHome = location.hash;
      await attentionScreen(root, new URLSearchParams(query), workspaceLifetime.signal);
    } else await overviewScreen(root, new URLSearchParams(query));
  } catch (error) {
    root.append(element("p", error.message || "読み込みに失敗しました。", "error"));
  } finally {
    root.removeAttribute("aria-busy");
    if (generation === navigation) window.scrollTo(0, 0);
  }
}

window.addEventListener("keydown", event => {
  if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
    const search = view.querySelector(".kb-search input[name=q]");
    if (search) {
      event.preventDefault();
      search.focus();
      search.select();
    }
  }
});
window.addEventListener("hashchange", render);
render();
