"""Parse a short labelled answer without making the model generate JSON."""
import re

from .analysis_schema import AnalysisError


LABELS = {
    "kb": "number", "kb番号": "number", "記事番号": "number",
    "概要": "summary", "検索補助": "terms", "検索補助語": "terms",
    "重要度": "priority", "変更": "change", "何が変わったか": "change",
    "対象": "audience", "影響を受ける対象": "audience",
    "注目理由": "reason", "確認が必要な理由": "reason",
    "根拠": "quote", "原文引用": "quote", "タイトル": "title",
}
LABEL_LINE = re.compile(r"^(?:#{1,6}\s*|[-*]\s+)?(?:\*\*)?([^:：*]+?)(?:\*\*)?\s*[:：]\s*(?:\*\*)?\s*(.*)$")
FENCE = re.compile(r"\A[ \t]*\x60{3,}(?:text|plaintext|markdown)?[ \t]*\r?\n(.*?)\r?\n[ \t]*\x60{3,}\s*\Z",
                   re.IGNORECASE | re.DOTALL)


def parse_answer(text, number):
    text = text.strip()
    fence = FENCE.fullmatch(text)
    if fence:
        text = fence[1]
    fields = {}
    current = None
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        match = LABEL_LINE.fullmatch(line)
        name = LABELS.get(match[1].strip().casefold()) if match else None
        if name:
            current = name
            fields.setdefault(name, []).append(match[2].removesuffix("**").strip())
        elif match is None and (name := LABELS.get(line.lstrip("# ").strip("* ").casefold())):
            current = name
            fields.setdefault(name, [])
        elif current:
            fields[current].append(line)
    numbers = [value.strip(" `*") for value in fields.get("number", [])]
    if not numbers:
        raise AnalysisError("回答に「KB: 番号」を入れてください。")
    if numbers != [number]:
        raise AnalysisError("回答のKB番号が開いている記事と一致しません。")
    values = {key: "\n".join(part for part in parts if part) for key, parts in fields.items()}
    if not values.get("summary"):
        raise AnalysisError("回答に「概要:」と短い概要を入れてください。")
    if not values.get("quote"):
        raise AnalysisError("回答に「根拠:」と原文の短い一節を入れてください。")
    return values


def locate_quote(quote, sources):
    quote = quote.strip()
    if len(quote) > 400:
        return None
    candidates = [quote]
    for opening, closing in (('"', '"'), ("“", "”"), ("「", "」"), ("`", "`")):
        if quote.startswith(opening) and quote.endswith(closing):
            candidates.append(quote[1:-1].strip())
            break
    for candidate in candidates:
        if len(candidate) < 8:
            continue
        pattern = re.compile(r"\s+".join(re.escape(part) for part in candidate.split()))
        for key, source in sources.items():
            match = pattern.search(source)
            if match and len(match[0]) <= 400:
                return {"section_id": key, "quote": match[0]}
    return None
