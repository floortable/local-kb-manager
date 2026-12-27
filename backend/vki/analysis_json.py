"""Conservative parsing of JSON copied from a model response."""
import json
import re

FENCE = re.compile(r"\A\s*\x60{3,}(?:json)?[ \t]*\r?\n(?P<body>.*?)\r?\n[ \t]*\x60{3,}[ \t]*\s*\Z",
                   re.IGNORECASE | re.DOTALL)


# Repair only an evidence quote on its own line. JSON escaping elsewhere is strict.
QUOTE_LINE = re.compile(r'(?m)^[ \t]*"quote"[ \t]*:[ \t]*"(?P<value>[^\r\n]*)"[ \t]*,?[ \t]*\\?[ \t]*\r?$')
STRING_TOKEN = re.compile(r'\\.|"')
STRUCTURAL_QUOTE = re.compile(r'"[ \t]*[,}:\]][ \t]*"')


class AnalysisJSONError(ValueError):
    def __init__(self, message, *, line=None, column=None):
        super().__init__(message)
        self.line = line
        self.column = column


def error_at(text, index, message):
    return AnalysisJSONError(message, line=text.count("\n", 0, index) + 1,
                             column=index - text.rfind("\n", 0, index))


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise AnalysisJSONError(f"同じJSONキーが複数あります: {key[:80]}")
        result[key] = value
    return result


def reject_constant(value):
    raise AnalysisJSONError(f"{value} はJSONの値として使用できません。")


def normalize_delimiters(text, source, offset):
    """Replace copy artifacts with whitespace while keeping original offsets."""
    chars = list(text)
    in_string = escaping = trailing_commas = literal_whitespace = line_continuations = False
    previous = None
    trailing_candidate = None
    for index, char in enumerate(text):
        if in_string:
            if ord(char) < 32:
                if escaping or char not in "\r\n\t":
                    raise error_at(source, offset + index, "文字列内に無効な制御文字があります。")
                literal_whitespace = True
            if escaping:
                escaping = False
            elif char == "\\":
                escaping = True
            elif char == '"':
                in_string = False
                previous = '"'
        elif char == '"':
            in_string = True
        elif char not in " \t\r\n":
            if char == "\\" and previous is not None:
                following = index + 1
                while following < len(text) and text[following] in " \t":
                    following += 1
                if following < len(text) and text[following] in "\r\n":
                    chars[index] = " "
                    line_continuations = True
                    continue
            if char in "]}" and previous == "," and trailing_candidate is not None:
                chars[trailing_candidate] = " "
                trailing_commas = True
            if char == ",":
                trailing_candidate = index if previous is not None and previous not in "[{,:" else None
            previous = char
    return "".join(chars), trailing_commas, literal_whitespace, line_continuations


def escape_evidence_quotes(text):
    def repair(line):
        value = line["value"]
        if STRUCTURAL_QUOTE.search(value):
            return line[0]
        quotes = [match.start() for match in STRING_TOKEN.finditer(value) if match[0] == '"']
        if not quotes or len(quotes) % 2 or any(b <= a + 1 for a, b in zip(quotes[::2], quotes[1::2])):
            return line[0]
        repaired = STRING_TOKEN.sub(lambda token: '\\"' if token[0] == '"' else token[0], value)
        start = line.start("value") - line.start()
        return line[0][:start] + repaired + line[0][start + len(value):]
    return QUOTE_LINE.sub(repair, text)


def decode(text, source, offset):
    text, commas, whitespace, continuations = normalize_delimiters(text, source, offset)
    result = json.loads(text, strict=not whitespace, object_pairs_hook=unique_object,
                        parse_constant=reject_constant)
    return result, commas, whitespace, continuations


def parse_analysis_json(raw):
    try:
        source = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise AnalysisJSONError("回答はUTF-8で送信してください。") from exc
    fixes = ["utf8_bom"] if raw.startswith(b"\xef\xbb\xbf") else []
    wrapper = FENCE.fullmatch(source)
    offset = wrapper.start("body") if wrapper else 0
    text = wrapper["body"] if wrapper else source
    if wrapper:
        fixes.append("markdown_fence")
    try:
        result, commas, whitespace, continuations = decode(text, source, offset)
    except (json.JSONDecodeError, AnalysisJSONError) as exc:
        repaired = escape_evidence_quotes(text)
        if repaired != text:
            try:
                result, commas, whitespace, continuations = decode(repaired, source, offset)
            except (json.JSONDecodeError, AnalysisJSONError):
                pass
            else:
                return result, normalization_flags(fixes, commas, whitespace, continuations) + [
                    "unescaped_evidence_quotes",
                ]
        if isinstance(exc, AnalysisJSONError):
            raise
        if "escape" in exc.msg:
            message = "文字列に無効なエスケープがあります。バックスラッシュやUnicodeエスケープを確認してください。"
        elif "Unterminated string" in exc.msg or exc.pos >= len(text.rstrip()):
            message = "JSONが途中で切れたか、文字列・括弧が閉じられていません。"
        else:
            message = "JSONの構文を読み取れません。引用符、カンマ、括弧を確認してください。"
        raise error_at(source, offset + exc.pos, message) from exc
    return result, normalization_flags(fixes, commas, whitespace, continuations)


def normalization_flags(fixes, commas, whitespace, continuations):
    if commas:
        fixes.append("trailing_commas")
    if whitespace:
        fixes.append("literal_string_whitespace")
    if continuations:
        fixes.append("line_continuations")
    return fixes
