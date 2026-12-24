"""Conservative parsing of JSON copied from a model response."""
import json
import re

FENCE = re.compile(r"\A\s*\x60{3,}(?:json)?[ \t]*\r?\n(?P<body>.*?)\r?\n[ \t]*\x60{3,}[ \t]*\s*\Z",
                   re.IGNORECASE | re.DOTALL)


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
    """Replace trailing commas with whitespace so error positions stay aligned."""
    chars = list(text)
    in_string = escaping = trailing_commas = literal_whitespace = False
    previous = None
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
            if char == "," and previous is not None and previous not in "[{,:":
                # Only scan over the whitespace immediately after a comma.
                following = index + 1
                while following < len(text) and text[following] in " \t\r\n":
                    following += 1
                if following < len(text) and text[following] in "]}":
                    chars[index] = " "
                    trailing_commas = True
            previous = char
    return "".join(chars), trailing_commas, literal_whitespace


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
    text, commas, whitespace = normalize_delimiters(text, source, offset)
    try:
        result = json.loads(text, strict=not whitespace, object_pairs_hook=unique_object,
                            parse_constant=reject_constant)
    except json.JSONDecodeError as exc:
        if "escape" in exc.msg:
            message = "文字列に無効なエスケープがあります。バックスラッシュやUnicodeエスケープを確認してください。"
        elif "Unterminated string" in exc.msg or exc.pos >= len(text.rstrip()):
            message = "JSONが途中で切れたか、文字列・括弧が閉じられていません。"
        else:
            message = "JSONの構文を読み取れません。引用符、カンマ、括弧を確認してください。"
        raise error_at(source, offset + exc.pos, message) from exc
    if commas:
        fixes.append("trailing_commas")
    if whitespace:
        fixes.append("literal_string_whitespace")
    return result, fixes
