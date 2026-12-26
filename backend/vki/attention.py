"""Review of newly observed KB changes using the stored version differences."""

import json
import re
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from .search import KB_UPDATE_TIMESTAMP


RULES = (
    ("セキュリティ上の問題や対策の可能性", r"\bCVE-\d{4}-\d+\b|\b(?:security advisory|vulnerability|vulnerabilities|exploited|authentication bypass|privilege escalation)\b|脆弱性|セキュリティ勧告|不正アクセス"),
    ("データやサービスへの重大な影響の可能性", r"\b(?:data loss|data corruption|outage|unavailable|inoperable|unresponsive|failed to start|fails to start|cannot start|deployment fails|upgrade fails|upgrade failed|cannot recover|cannot access|cannot boot|panic|expired certificate|certificates? expir(?:e|es|ed|ation|y))\b|データ(?:消失|破損)|サービス停止|起動できない|アップグレード.{0,12}失敗|応答不能|証明書.{0,12}期限切れ"),
    ("サポート・適用条件・期限の変更の可能性", r"\b(?:end of (?:life|support|availability)|limited support|extended support|support policy|no longer supported|deprecat\w*|deadline|mandatory|required action|effective date|entitlement|licensing change)\b|サポート終了|提供終了|廃止|対応期限|必須の対応|契約条件|ライセンス変更"),
    ("修正策・回避策の見直しが必要な可能性", r"\b(?:withdrawn|do not (?:install|upgrade|apply|use)|must (?:upgrade|patch|update|disable)|stop using|no workaround|no fix|workaround is no longer)\b|適用しない|利用停止|回避策.{0,10}(?:撤回|無効)|修正.{0,8}取り消"),
)
RULES = tuple((reason, re.compile(pattern, re.I)) for reason, pattern in RULES)
ACTION_HEADINGS = re.compile(r"^(?:resolution|workaround|solution|fix|remediation|修正|解決策|回避策|対処)", re.I)
LABELS = {"title": "タイトル", "products": "対象製品", "url": "参照URL",
          "attachments": "添付ファイル", "attachment_state": "添付状態"}


def changed_lines(lines):
    additions, removals = [], []
    for line in lines:
        if line.startswith("+") and not line.startswith("+++ "):
            additions.append(" ".join(line[1:].split()))
        if line.startswith("-") and not line.startswith("--- "):
            removals.append(" ".join(line[1:].split()))
    added_set, removed_set = set(additions), set(removals)
    added = list(dict.fromkeys(line for line in additions if line and line not in removed_set))
    removed = list(dict.fromkeys(line for line in removals if line and line not in added_set))
    return added, removed


def brief(text, limit=180, match=None):
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    start = max(0, match.start() - 45) if match else 0
    return ("…" if start else "") + text[start:start + limit].rstrip() + "…"


def assess(kind, title, diff):
    if kind == "metadata":
        return "other", "取得情報・参照元の更新日時", "本文や添付の変更は記録されていません。"
    added, removed = changed_lines(diff.get("body", []))
    if kind == "initial" or "title" in diff:
        added.insert(0, title)
    if kind != "initial" and "title" in diff and diff["title"][0]:
        removed.insert(0, diff["title"][0])
    changes = [label for key, label in LABELS.items() if key in diff]
    if added or removed:
        changes.append("本文" if kind != "initial" else "記事を新規取り込み")
    for lines, direction in ((added, "追加"), (removed, "削除")):
        for line in lines:
            for reason, pattern in RULES:
                matched = pattern.search(line)
                if matched:
                    return "high", f"{direction}「{brief(line, match=matched)}」", reason + "。"
    if kind != "initial":
        for section in diff.get("sections", []):
            section_added, section_removed = changed_lines(section.get("lines", []))
            if ACTION_HEADINGS.match(section.get("heading") or "") and section_removed:
                return "high", f"「{section['heading']}」から削除「{brief(section_removed[0])}」", "対処手順が削除・置換されたため、従来の対応を続けられるか確認してください。"
        if "products" in diff:
            return "high", "対象製品の記載が変更されました。", "既存の環境が対象に入るか、または対象外になったか確認してください。"
    if kind == "initial" and len(added) <= 1:
        return "pending", "新着記事の判定に使える本文がありません。", "取得内容を確認してください。"
    if kind == "content" and not changes and not any(key in diff for key in ("body", "sections")):
        return "pending", "本文の差分を確認できません。", "取得内容を確認してください。"
    preview = added[0] if added else removed[0] if removed else ""
    change = "・".join(changes) or "実質的な本文差分なし"
    if preview:
        change += "　" + brief(preview)
    return "other", change, "現在の判定ルールでは、優先確認が必要な変更を検出しませんでした。"


def attention_changes(db, days="30", priority="high", page="1", *, now=None):
    days, page = int(days), int(page)
    if days not in {7, 30, 90} or not 1 <= page <= 10000 or priority not in {"high", "all", "pending"}:
        raise ValueError("Invalid attention review parameters")
    end = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    start = end - timedelta(days=days)
    window = (start.isoformat(), end.isoformat())
    grouped = defaultdict(list)
    for row in db.execute(f"""
        SELECT f.id, f.article_number, f.ingested_at, f.error, c.kind, c.diff_json, v.public_id, v.title,
               f.updated_at, f.updated_raw,
               {KB_UPDATE_TIMESTAMP} AS updated_sort_date, julianday(f.ingested_at) AS observed_sort_date,
               CASE WHEN f.error IS NOT NULL THEN EXISTS(
                   SELECT 1 FROM fetch_events later
                   WHERE later.article_number=f.article_number AND later.id>f.id
                     AND later.error IS NULL AND later.ingested_at<?
               ) ELSE 0 END AS recovered,
               (SELECT group_concat(p.product_name, '、') FROM article_products p
                WHERE p.version_id=v.id AND p.origin='official') AS products,
               CASE WHEN (SELECT r.status FROM kb_analysis_reviews r WHERE r.analysis_id=k.id
                           AND r.field='attention' ORDER BY r.id DESC LIMIT 1) IS NOT 'incorrect'
                 THEN coalesce(
                     (SELECT r.replacement_json FROM kb_analysis_reviews r WHERE r.analysis_id=k.id
                      AND r.field='attention' AND r.replacement_json IS NOT NULL ORDER BY r.id DESC LIMIT 1),
                     json_extract(k.result_json, '$.fields.attention')
                 ) END AS ai_attention,
               (SELECT substr(s.text, 1, 240) FROM article_sections s WHERE s.version_id=v.id
                 AND lower(s.heading) IN ('environment', '環境', '対象環境')
                 AND length(trim(s.text)) > 0 ORDER BY s.position LIMIT 1) AS environment
        FROM fetch_events f LEFT JOIN article_changes c ON c.fetch_id=f.id
        LEFT JOIN article_versions v ON v.id=c.to_version_id
        LEFT JOIN kb_analyses k ON k.id=(
            SELECT analysis.id FROM kb_analyses analysis
            WHERE analysis.version_id=c.to_version_id AND analysis.schema_version='1.3'
              AND json_extract(analysis.result_json, '$.attention_event_id')=cast(c.id AS TEXT)
              AND json_type(analysis.result_json, '$.fields.attention')='object'
            ORDER BY analysis.id DESC LIMIT 1
        )
        WHERE f.ingested_at>=? AND f.ingested_at<? AND ((c.id IS NOT NULL AND (c.kind <> 'metadata' OR c.diff_json <> '{{}}')) OR f.error IS NOT NULL)
        ORDER BY f.ingested_at DESC, f.id DESC
    """, (window[1], *window)):
        if row["error"] and row["recovered"]:
            continue
        grouped[row["article_number"] or ("failed", row["id"])].append(row)

    items = []
    counts = {"high": 0, "other": 0, "pending": 0}
    for events in grouped.values():
        latest = events[0]
        current = next((row for row in events if row["public_id"]), latest)
        possible = []
        ai_high = {}
        for row in events:
            if row["error"]:
                continue
            try:
                assessment = assess(row["kind"], row["title"], json.loads(row["diff_json"]))
            except (ValueError, TypeError, AttributeError):
                assessment = ("pending", "保存済み差分を読めませんでした。", "差分を確認してください。")
            if row["ai_attention"]:
                claim = json.loads(row["ai_attention"])
                if claim.get("status") == "known" and claim["value"].get("priority") == "high":
                    ai_high[row["id"]] = claim["value"]
                    assessment = ("high", claim["value"]["change"], claim["value"]["reason"])
            possible.append((assessment, row))
        unresolved = bool(latest["error"]) or any(result[0] == "pending" for result, _ in possible)
        marked = next((pair for pair in possible if pair[0][0] == "high"), None)
        fallback = ("pending", "取り込みに失敗しました。", "再取得できるまで重要性を判定できません。")
        if unresolved:
            counts["pending"] += 1
        if marked:
            counts["high"] += 1
            assessment, evidence = marked
        elif unresolved:
            assessment, evidence = (fallback, latest) if latest["error"] else next(
                pair for pair in possible if pair[0][0] == "pending"
            )
        else:
            counts["other"] += 1
            assessment, evidence = possible[0]
        state, change, reason = assessment
        ai = ai_high.get(evidence["id"])
        if priority == "all" or priority == state or (priority == "pending" and unresolved):
            items.append({
                "article_number": current["article_number"], "version_id": evidence["public_id"] or current["public_id"],
                "title": evidence["title"] or current["title"], "kind": evidence["kind"], "priority": state,
                "change": change, "priority_source": "analysis" if ai else "rules",
                "impact": (ai["audience"] if ai else None) or " / ".join(filter(None, (
                    evidence["products"], brief(evidence["environment"]) if evidence["environment"] else None,
                ))) or "対象を特定できません",
                "reason": reason, "observed_at": evidence["ingested_at"], "pending": unresolved,
                "updated_at": evidence["updated_at"], "updated_raw": evidence["updated_raw"],
                "_sort_date": evidence["updated_sort_date"] or evidence["observed_sort_date"],
                "sorts_by_observed": evidence["updated_sort_date"] is None,
            })
    items.sort(key=lambda item: (item["_sort_date"] or 0, item["observed_at"], item["article_number"] or ""),
               reverse=True)
    for item in items:
        item.pop("_sort_date")
    total = len(items)
    return {"start": window[0], "end": window[1], "total_kbs": len(grouped),
            "judged": len(grouped) - counts["pending"], "counts": counts,
            "matching": total, "page": page, "items": items[(page - 1) * 25:page * 25]}
