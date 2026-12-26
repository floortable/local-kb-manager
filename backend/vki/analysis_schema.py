"""The portable response contract and its dependency-free subset validator."""
import re

SCHEMA_VERSION = "1.3"
PROMPT_VERSIONS = {"1.0": "1", "1.1": "2", "1.2": "3", "1.3": "4"}
PROMPT_REVISION = PROMPT_VERSIONS[SCHEMA_VERSION]
AXES = ("article_types", "products", "components", "features", "technical_categories")
CORE_FIELDS = ("summary", "symptoms", "cause", "resolutions", "cautions")
DETAIL_GROUPS = {
    "classification": (*AXES, "keywords"),
    "impact": ("impact",),
    "importance": ("importance",),
    "reproducibility": ("conditions", "scope", "reproducibility"),
    "procedures": ("workarounds", "procedures"),
    "security": ("security_references",),
}
LABELS = {
    "search_terms": "検索補助", "attention": "注目理由",
    "summary": "概要", "article_types": "記事種別", "products": "関連製品", "components": "コンポーネント",
    "features": "機能", "technical_categories": "技術カテゴリ", "symptoms": "症状",
    "conditions": "発生条件", "scope": "対象・修正済みの版", "cause": "原因", "impact": "影響度",
    "reproducibility": "再現性", "importance": "記事の重要度", "resolutions": "解決策",
    "workarounds": "回避策", "procedures": "操作手順",
    "cautions": "注意事項", "keywords": "キーワード", "security_references": "セキュリティ参照",
}


class AnalysisError(ValueError):
    pass


def text(limit=500):
    return {"type": "string", "minLength": 1, "maxLength": limit}


def choices(*values):
    return {"enum": list(values)}


def sequence(items, limit=20, minimum=0):
    return {"type": "array", "items": items, "minItems": minimum, "maxItems": limit}


def structure(**fields):
    return {"type": "object", "properties": fields, "required": list(fields), "additionalProperties": False}


def response_schema(version_id, sections, categories, *, review=False, schema_version=SCHEMA_VERSION, detail=None, attention_event=None):
    if not isinstance(schema_version, str) or schema_version not in PROMPT_VERSIONS:
        raise AnalysisError("未対応の schema_version です")
    compact = schema_version in {"1.2", "1.3"}
    evidence = (sequence(structure(section_id=text(80), quote=text(400)), 4) if compact else
                sequence(structure(section_id=choices(*sections), quote=text(800)), 12))
    # Every nullable value is checked by the server's state/evidence rules as well.
    def claim(value, states=("known", "unknown", "not_applicable", "explicit_none")):
        value = dict(value)
        value["type"] = [value["type"], "null"]
        return structure(
            status=choices(*states),
            origin=choices("explicit", "inferred", "human", None) if review else choices("explicit", "inferred", None),
            value=value, evidence=evidence,
        )

    if schema_version == "1.3":
        states = ("known", "unknown", "not_applicable") if review else ("known",)
        fields = structure(
            summary=claim(text(300), states=states),
            search_terms=claim(sequence(text(65), limit=6, minimum=1), states=states),
            attention=claim(structure(
                priority=choices("high", "other"), change=text(220), audience=text(160), reason=text(220),
            ), states=states),
        )
        if attention_event is None:
            fields["properties"].pop("attention")
        fields.update(required=["summary"], minProperties=1)
        schema = structure(
            schema_version=choices(schema_version), prompt_revision=choices(PROMPT_VERSIONS[schema_version]),
            article_version_id=choices(version_id), attention_event_id=choices(attention_event), fields=fields,
        )
        return {"$schema": "https://json-schema.org/draft/2020-12/schema", **schema}

    categories_by_axis = {axis: [entry["id"] for entry in categories if entry["axis"] == axis] for axis in AXES}
    fields = {
        "summary": claim(text(1400)),
        **{axis: claim(sequence(choices(*ids)) if ids else {"type": "array", "maxItems": 0})
           for axis, ids in categories_by_axis.items()},
        "symptoms": claim(sequence(structure(description=text(), error_text=sequence(text(400))))),
        "conditions": claim(structure(
            relationship=choices("all_required", "any_sufficient", "unspecified"),
            items=sequence(text(), minimum=1),
        )),
        "scope": claim(structure(affected=sequence(text()), fixed=sequence(text()), excluded=sequence(text()))),
        "cause": claim(structure(certainty=choices("confirmed", "suspected"), description=text(1400))),
        "impact": claim(structure(
            severity=choices("critical", "high", "medium", "low", "unknown"),
            technical_effects=sequence(text()), affected_scope=text() | {"type": ["string", "null"]},
            business_impact=text() | {"type": ["string", "null"]}, rationale=text(1000),
        )),
        "reproducibility": claim(structure(
            frequency=choices("consistent", "intermittent", "rare", "not_reproduced"),
            description=text(),
        )),
        "resolutions": claim(sequence(text(1400))),
        "workarounds": claim(sequence(text(1400))),
        "procedures": claim(sequence(structure(
            purpose=choices("diagnosis", "resolution", "workaround", "recovery", "validation", "other"),
            title=text(), prerequisites=sequence(text()), steps=sequence(text(1400), minimum=1),
            verification=sequence(text()), rollback=sequence(text()),
        ), 12)),
        "cautions": claim(sequence(text(800))),
        "keywords": claim(sequence(text(160), 30)),
        "security_references": claim(sequence(structure(
            type=choices("CVE", "VMSA"), identifier=text(48),
            relation=choices("primary", "related", "mentioned"),
        ), 50)),
    }
    if schema_version != "1.0":
        fields["importance"] = claim(structure(
            level=choices("critical", "high", "medium", "low"),
            reason_codes=sequence(choices(
                "technical_impact", "frequent_or_reliable_reproduction", "security_risk",
                "support_policy", "lifecycle_change", "licensing_or_entitlement",
                "migration_or_operations", "time_sensitive_action", "reference_value", "other",
            ), limit=10, minimum=1),
            rationale=text(1000),
        ), states=("known", "unknown"))
    if compact:
        if detail is not None:
            selected = {*CORE_FIELDS, *(field for group in detail for field in DETAIL_GROUPS[group])}
            fields = {name: definition for name, definition in fields.items() if name in selected}
        # A missing field means the source did not support an answer.
        field_schema = structure(**fields)
        field_schema.update(required=[], minProperties=1)
        if not review:
            for claim_schema in fields.values():
                claim_schema["properties"]["status"]["enum"] = [
                    state for state in claim_schema["properties"]["status"]["enum"]
                    if state in {"known", "explicit_none"}
                ]
        schema = structure(
            schema_version=choices(schema_version), prompt_revision=choices(PROMPT_VERSIONS[schema_version]),
            article_version_id=choices(version_id), fields=field_schema,
        )
        if detail is None or "classification" in detail:
            schema["properties"]["category_suggestions"] = sequence(structure(
                axis=choices(*AXES), label=text(100), reason=text(), evidence=evidence,
            ), 5)
        return {"$schema": "https://json-schema.org/draft/2020-12/schema", **schema}

    schema = structure(
        schema_version=choices(schema_version), prompt_revision=choices(PROMPT_VERSIONS[schema_version]),
        article_version_id=choices(version_id),
        fields=structure(**fields),
        category_suggestions=sequence(structure(
            axis=choices(*AXES), label=text(100), reason=text(), evidence=evidence,
        ), 20),
    )
    return {"$schema": "https://json-schema.org/draft/2020-12/schema", **schema}


def validate_shape(value, schema, path="result"):
    """Validate the keywords emitted by response_schema; do not accept arbitrary schemas."""
    if "enum" in schema and not any(type(value) is type(item) and value == item for item in schema["enum"]):
        raise AnalysisError(f"{path}: 許可された値を指定してください")
    types = schema.get("type")
    if types:
        kind = {str: "string", list: "array", dict: "object", type(None): "null"}.get(type(value))
        if kind not in (types if isinstance(types, list) else [types]):
            raise AnalysisError(f"{path}: 値の型が不正です")
    if isinstance(value, dict) and "properties" in schema:
        properties = schema["properties"]
        missing = sorted(set(schema.get("required", ())) - value.keys())
        extra = sorted(value.keys() - properties.keys())
        if missing or extra:
            description = "不足: " + ", ".join(missing) if missing else "未定義: " + ", ".join(extra)
            raise AnalysisError(f"{path}: {description[:240]}")
        if len(value) < schema.get("minProperties", 0):
            raise AnalysisError(f"{path}: 原文で確認できる項目を入力してください")
        for name, item in value.items():
            validate_shape(item, properties[name], f"{path}.{name}")
    elif isinstance(value, list):
        if not schema.get("minItems", 0) <= len(value) <= schema.get("maxItems", len(value)):
            raise AnalysisError(f"{path}: 項目数が許容範囲外です")
        if "items" in schema:
            for index, item in enumerate(value):
                validate_shape(item, schema["items"], f"{path}[{index}]")
    elif isinstance(value, str) and schema.get("minLength"):
        if not value.strip() or len(value) > schema["maxLength"]:
            raise AnalysisError(f"{path}: 空欄または長すぎるテキストです")


def check_evidence(evidence, sections, path):
    for item in evidence:
        if item["quote"] not in sections.get(item["section_id"], ""):
            raise AnalysisError(f"{path}: 引用が指定セクションの原文に見つかりません")


def check_claim(name, claim, sections):
    state, value, origin, evidence = (claim[key] for key in ("status", "value", "origin", "evidence"))
    if state in ("unknown", "not_applicable"):
        if value is not None or origin is not None or evidence:
            raise AnalysisError(f"{name}: 不明・該当なしの場合は value/origin を null、evidence を空にしてください")
        return
    if state == "explicit_none":
        if value is not None or origin not in ("explicit", "human"):
            raise AnalysisError(f"{name}: なしと明記する場合は value を null にしてください")
    elif value is None or value == [] or origin is None:
        raise AnalysisError(f"{name}: 確認した内容と出所を入力してください")
    if origin != "human" and not evidence:
        raise AnalysisError(f"{name}: 原文の根拠が必要です")
    check_evidence(evidence, sections, name)
    if name == "importance" and state == "known" and len(value["reason_codes"]) != len(set(value["reason_codes"])):
        raise AnalysisError("importance: 評価理由を重複させないでください")
    if name == "security_references" and state == "known":
        patterns = {"CVE": r"CVE-[0-9]{4}-[0-9]{4,}", "VMSA": r"VMSA-[0-9]{4}-[0-9]{4,}(?:\.[0-9]+)?"}
        identifiers = set()
        for item in value:
            identifier = item["identifier"]
            if not re.fullmatch(patterns[item["type"]], identifier) or identifier in identifiers:
                raise AnalysisError(f"{name}: 番号の形式または重複を確認してください")
            if origin != "human" and not any(identifier.casefold() in entry["quote"].casefold() for entry in evidence):
                raise AnalysisError(f"{name}: 番号 {identifier} を含む原文が必要です")
            identifiers.add(identifier)
