import json
import re
from datetime import date
from string import ascii_lowercase, digits
from uuid import uuid4

from .analyses import analysis_summaries
from .normalize import fetched
from .semantic import EMBEDDING_REVISION, MIN_SIMILARITY, SOURCE_KIND, SOURCE_REVISION, similarity_function


# Normalize comparable source dates for sorting without inventing a stored timezone.
KB_UPDATE_TIMESTAMP = """
    coalesce(
        julianday(f.updated_at),
        CASE
            WHEN trim(f.updated_raw) GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]*'
                THEN julianday(trim(f.updated_raw))
            WHEN trim(f.updated_raw) GLOB '[0-9][0-9]-[0-9][0-9]-[0-9][0-9][0-9][0-9] [0-9][0-9]:[0-9][0-9]'
                THEN julianday(substr(trim(f.updated_raw), 7, 4) || '-' ||
                    substr(trim(f.updated_raw), 1, 2) || '-' ||
                    substr(trim(f.updated_raw), 4, 2) || substr(trim(f.updated_raw), 11))
        END
    )
"""
KB_UPDATE_ORDER = KB_UPDATE_TIMESTAMP + " DESC, f.fetched_at DESC, a.id DESC"
KB_UPDATE_DAY = """
    coalesce(
        CASE
            WHEN trim(f.updated_raw) GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]*'
                THEN date(substr(trim(f.updated_raw), 1, 10))
            WHEN trim(f.updated_raw) GLOB '[0-9][0-9]-[0-9][0-9]-[0-9][0-9][0-9][0-9] [0-9][0-9]:[0-9][0-9]'
                THEN date(substr(trim(f.updated_raw), 7, 4) || '-' ||
                    substr(trim(f.updated_raw), 1, 2) || '-' || substr(trim(f.updated_raw), 4, 2))
        END,
        date(f.updated_at)
    )
"""


def quote_fts(value):
    return '"' + value.replace('"', '""') + '"'


def nearby_terms(db, word):
    alphabet = ascii_lowercase + digits
    candidates = set()
    for index, char in enumerate(word):
        before, after = word[:index], word[index + 1:]
        candidates.add(before + after)
        candidates.update(before + letter + after for letter in alphabet if letter != char)
        if after and after[0] != char:
            candidates.add(before + after[0] + char + after[1:])
    for index in range(len(word) + 1):
        before, after = word[:index], word[index:]
        candidates.update(before + letter + after for letter in alphabet)
    candidates.discard(word)
    ordered = sorted(candidates)
    matches = []
    for offset in range(0, len(ordered), 400):
        batch = ordered[offset:offset + 400]
        placeholders = ",".join("?" for _ in batch)
        matches.extend(db.execute(f"""
            SELECT term, doc FROM article_terms WHERE term IN ({placeholders})
            ORDER BY doc DESC, term LIMIT 6
        """, batch))
    return [term for term, _ in sorted(matches, key=lambda row: (-row[1], row[0]))[:6]]


def approximate_match(db, query, exact_parts):
    words = query.lower().split()
    if not 1 <= len(words) <= 6 or not all(re.fullmatch(r"[a-z0-9]+", word) for word in words):
        return None
    alternatives = []
    for index, word in enumerate(words):
        if not 4 <= len(word) <= 24 or word.isdigit():
            continue
        nearby = nearby_terms(db, word)
        if nearby:
            parts = list(exact_parts)
            parts[index] = "(" + " OR ".join(map(quote_fts, nearby)) + ")"
            alternatives.append("(" + " AND ".join(parts) + ")")
    return " OR ".join(alternatives) or None


def highlighted_parts(text, start, end):
    parts = []
    remainder = text or ""
    while start in remainder:
        plain, _, match = remainder.partition(start)
        match, marker, remainder = match.partition(end)
        if not marker:
            parts.append({"text": plain + match, "match": False})
            break
        if plain:
            parts.append({"text": plain, "match": False})
        parts.append({"text": match, "match": True})
    if remainder:
        parts.append({"text": remainder, "match": False})
    return parts if any(part["match"] for part in parts) else []


def short_literal_excerpt(text, query, start, end):
    match = re.search(re.escape(query), text, flags=re.IGNORECASE)
    if not match:
        return ""
    left = max(0, match.start() - 70)
    right = min(len(text), match.end() + 110)
    return ("…" if left else "") + text[left:match.start()] + start + match[0] + end + (
        text[match.end():right]) + ("…" if right < len(text) else "")


# Only apply these gates to articles contributed solely by the semantic channel.
SEMANTIC_ONLY_MIN_SIMILARITY = 0.82
SEMANTIC_ONLY_MAX_GAP = 0.02


def semantic_candidates(db, matching, args, similarity):
    db.create_function("embedding_similarity", 1, similarity, deterministic=True)
    return db.execute(f"""
        WITH scores AS MATERIALIZED (
            SELECT d.version_id, p.document_id, p.position,
                   embedding_similarity(p.vector) AS score
            FROM search_passages p JOIN search_documents d ON d.id=p.document_id
            JOIN (SELECT v.id {matching}) filtered ON filtered.id=d.version_id
            WHERE d.source_kind=? AND d.source_revision=? AND d.embedding_revision=?
        ), best AS (
            SELECT *, row_number() OVER (
                PARTITION BY version_id ORDER BY score DESC, position
            ) AS passage_rank
            FROM scores WHERE score>=?
        )
        , top AS MATERIALIZED (
            SELECT version_id, document_id, position, score
            FROM best WHERE passage_rank=1
            ORDER BY score DESC, version_id DESC LIMIT 100
        )
        SELECT top.version_id, p.excerpt, top.score
        FROM top JOIN search_passages p
          ON p.document_id=top.document_id AND p.position=top.position
        ORDER BY top.score DESC, top.version_id DESC
    """, (*args, SOURCE_KIND, SOURCE_REVISION, EMBEDDING_REVISION, MIN_SIMILARITY)).fetchall()


def search(db, q="", mode="auto", product="", fetched_from="", fetched_to="",
           updated_from="", updated_to="", attachment_state="", filename="", page="1", limit="50",
           prefix="0", updated_date_from="", updated_date_to="", *, semantic_cache=None):
    if mode not in {"auto", "kb_id", "fulltext", "substring", "hybrid"}:
        raise ValueError("Unknown mode")
    if prefix not in {"0", "1"}:
        raise ValueError("Invalid prefix option")
    use_prefix = prefix == "1" and bool(q) and not q[-1].isspace() and not q.endswith('"')
    product_values = product if isinstance(product, list) else [product]
    if len(product_values) > 100 or any(len(value) > 512 or "\0" in value
                                       for value in (q, filename, *product_values)):
        raise ValueError("Invalid query")
    page, limit = int(page), int(limit)
    if not 1 <= page <= 10000 or not 1 <= limit <= 100:
        raise ValueError("Invalid pagination")
    q = q.strip()
    phrases = []
    if mode != "kb_id":
        def extract_phrase(match):
            if not match[1].strip():
                return match[0]
            phrases.append(match[1])
            return " "

        q = re.sub(r'"([^"]*)"', extract_phrase, q).strip()
        if phrases and not q:
            mode = "fulltext"
    kb = None if phrases else re.fullmatch(r"(?:KB\s*)?([0-9]{1,32})", q, re.IGNORECASE)
    semantic_status = None
    similarity = None
    if mode == "hybrid":
        if q and kb is None:
            indexed = db.execute("""
                SELECT 1 FROM search_documents WHERE source_kind=? AND source_revision=?
                  AND embedding_revision=? LIMIT 1
            """, (SOURCE_KIND, SOURCE_REVISION, EMBEDDING_REVISION)).fetchone()
            similarity = similarity_function(q) if indexed else None
            semantic_status = "active" if similarity else "unavailable"
        if similarity is None:
            mode = "auto"
    allow_approximate = mode == "auto" and bool(q) and kb is None
    if mode == "auto":
        mode = "kb_id" if kb else "fulltext"

    if q and mode in {"fulltext", "hybrid"}:
        parts = [quote_fts(part) for part in q.split()]
        if use_prefix and q[-1].isalnum():
            parts[-1] += "*"
    assist_query = quote_fts(" ".join(q.split())) if len(q) >= 3 and mode in {"fulltext", "hybrid"} else None
    joins, where, args = "", ["1=1"], []
    order = KB_UPDATE_ORDER
    order_args = []
    if q and mode == "kb_id":
        if use_prefix and kb:
            number = kb.group(1)
            where.append("a.article_number>=? AND a.article_number<?")
            args.extend((number, number + ":"))
            order = "(a.article_number=?) DESC, " + order
            order_args.append(number)
        else:
            where.append("a.article_number=?")
            args.append(kb.group(1) if kb else q)
    elif q and mode == "fulltext":
        joins = "JOIN article_fts ON article_fts.rowid=a.id"
        where.append("article_fts MATCH ?")
        args.append(" AND ".join(parts))
    elif q and mode == "substring":
        if len(q) >= 3:
            joins = "JOIN article_trigram ON article_trigram.rowid=a.id"
            where.append("article_trigram MATCH ?")
            args.append(quote_fts(q))
        else:
            where.append("(instr(lower(v.title), lower(?)) OR instr(lower(v.body_text), lower(?)))")
            args.extend((q, q))
    for phrase in phrases:
        where.append("(instr(lower(v.title), lower(?)) OR instr(lower(v.body_text), lower(?)))")
        args.extend((phrase, phrase))
    if isinstance(product, list):
        products = list(dict.fromkeys(value.strip() for value in product if value.strip()))
        if products:
            placeholders = ",".join("?" for _ in products)
            where.append("EXISTS (SELECT 1 FROM article_products p WHERE p.version_id=v.id "
                         f"AND p.origin='official' AND p.product_name IN ({placeholders}))")
            args.extend(products)
    elif product := product.strip():
        exact_product = db.execute("""
            SELECT 1 FROM article_products p JOIN articles a ON a.current_version_id=p.version_id
            WHERE p.product_name=? AND p.origin='official' LIMIT 1
        """, (product,)).fetchone()
        comparison = "p.product_name=?" if exact_product else "instr(lower(p.product_name), lower(?)) > 0"
        where.append("EXISTS (SELECT 1 FROM article_products p WHERE p.version_id=v.id "
                     f"AND p.origin='official' AND {comparison})")
        args.append(product)
    if attachment_state:
        if attachment_state not in {"confirmed", "unreported", "partial"}:
            raise ValueError("Invalid attachment state")
        where.append("v.attachment_state=?")
        args.append(attachment_state)
    if filename:
        where.append("EXISTS (SELECT 1 FROM article_attachments t WHERE t.version_id=v.id "
                     "AND instr(lower(t.filename),lower(?)))")
        args.append(filename)
    if updated_date_from and updated_date_to and updated_date_from > updated_date_to:
        raise ValueError("Update date range is reversed")
    for operator, value in ((">=", updated_date_from), ("<=", updated_date_to)):
        if value:
            day = date.fromisoformat(value)
            if day.isoformat() != value:
                raise ValueError("Expected a calendar date")
            where.append(f"{KB_UPDATE_DAY}{operator}?")
            args.append(value)
    for column, operator, value in (
        ("f.fetched_at", ">=", fetched_from), ("f.fetched_at", "<", fetched_to),
        ("f.updated_at", ">=", updated_from), ("f.updated_at", "<", updated_to),
    ):
        if value:
            normalized = fetched(value)
            if not normalized:
                raise ValueError("Expected a timestamp with offset")
            where.append(f"{column}{operator}?")
            args.append(normalized)
    matching = f"""
        FROM articles a JOIN article_versions v ON v.id=a.current_version_id
        JOIN fetch_events f ON f.id=a.current_fetch_id {joins}
        WHERE {' AND '.join(where)}
    """
    nonce = uuid4().hex
    start, end = f"[hit-{nonce}]", f"[/hit-{nonce}]"
    cte, cte_args = "", ()
    approximate = False
    assist_only = False
    if mode == "hybrid":
        def compare_passages():
            return [tuple(row) for row in semantic_candidates(db, matching, args, similarity)]

        candidates = semantic_cache(compare_passages) if semantic_cache else compare_passages()
        keyword_query = " AND ".join(parts)
        any_keyword = "SELECT 1 " + matching + """
            AND a.id IN (SELECT rowid FROM article_fts WHERE article_fts MATCH ?) LIMIT 1
        """
        if not db.execute(any_keyword, (*args, keyword_query)).fetchone():
            fallback = approximate_match(db, q, parts)
            if fallback and db.execute(any_keyword, (*args, fallback)).fetchone():
                keyword_query = fallback
                approximate = True
        cte = f"""
            WITH eligible AS MATERIALIZED (SELECT a.id AS article_id, v.id AS version_id {matching}),
            keyword AS MATERIALIZED (
                SELECT e.version_id, bm25(article_fts) AS score
                FROM article_fts JOIN eligible e ON e.article_id=article_fts.rowid
                WHERE article_fts MATCH ?
            ), lexical AS (
                SELECT *, row_number() OVER (ORDER BY score, version_id DESC) AS rank FROM keyword
            ), semantic AS (
                SELECT json_extract(value,'$[0]') AS version_id,
                       json_extract(value,'$[1]') AS excerpt,
                       json_extract(value,'$[2]') AS similarity, key+1 AS rank
                FROM json_each(?)
            ), assist AS (
                SELECT rowid AS version_id FROM analyzed_terms WHERE analyzed_terms MATCH ?
            ), hits AS (
                SELECT version_id FROM lexical
                UNION
                SELECT e.version_id FROM eligible e JOIN assist t ON t.version_id=e.version_id
                UNION
                SELECT version_id FROM semantic
                WHERE similarity >= ? AND similarity >= (SELECT max(similarity) FROM semantic) - ?
            )
        """
        cte_args = (*args, keyword_query,
                    json.dumps(candidates), assist_query or quote_fts(""), SEMANTIC_ONLY_MIN_SIMILARITY, SEMANTIC_ONLY_MAX_GAP)
        matching = """
            FROM hits h JOIN article_versions v ON v.id=h.version_id
            JOIN articles a ON a.id=v.article_id JOIN fetch_events f ON f.id=a.current_fetch_id
            LEFT JOIN lexical l ON l.version_id=v.id LEFT JOIN semantic s ON s.version_id=v.id
            LEFT JOIN assist t ON t.version_id=v.id
        """
        args = []
        order = "(coalesce(1.2/(60+l.rank), 0) + coalesce(1.0/(60+s.rank), 0)) DESC, " + order
    total_items = db.execute(cte + "SELECT count(*) " + matching, (*cte_args, *args)).fetchone()[0]
    if total_items == 0 and allow_approximate:
        fallback = approximate_match(db, q, parts)
        if fallback:
            args[0] = fallback
            total_items = db.execute("SELECT count(*) " + matching, args).fetchone()[0]
            approximate = total_items > 0
    if total_items == 0 and allow_approximate and assist_query:
        matching = matching.replace(joins, "JOIN analyzed_terms ON analyzed_terms.rowid=v.id").replace(
            "article_fts MATCH ?", "analyzed_terms MATCH ?")
        args[0] = assist_query
        total_items = db.execute("SELECT count(*) " + matching, args).fetchone()[0]
        assist_only = True
    total_pages = (total_items + limit - 1) // limit
    page = min(page, max(1, total_pages))
    select_args = ()
    body_hit, title_hit, literal_body = "NULL", "NULL", "NULL"
    if phrases:
        literal_body = "v.body_text"
    semantic_excerpt = "NULL"
    assist_hit = "1" if assist_only else "0"
    if joins and mode == "fulltext" and not assist_only:
        body_hit = "snippet(article_fts, 1, ?, ?, ' … ', 26)"
        title_hit = "highlight(article_fts, 0, ?, ?)"
        select_args = (start, end, start, end)
    elif q and mode == "substring":
        literal_body = "v.body_text"
    elif mode == "hybrid":
        semantic_excerpt = "s.excerpt"
        assist_hit = "t.version_id IS NOT NULL AND l.version_id IS NULL"
    rows = db.execute(
        cte + "SELECT a.article_number, v.public_id AS version_id, v.title, v.url, "
        "f.fetched_at, f.updated_at, f.updated_raw, v.attachment_state, "
        """coalesce((
            SELECT substr(s.text, 1, 360) FROM article_sections s
            WHERE s.version_id=v.id AND lower(s.heading) IN ('issue','introduction','issue/introduction','issue / introduction')
            AND length(trim(s.text)) > 0 ORDER BY s.position LIMIT 1
        ), substr(v.body_text, 1, 360)) AS summary, """
        + f"{body_hit} AS body_hit, {title_hit} AS title_hit, {literal_body} AS literal_body, "
        + f"{semantic_excerpt} AS semantic_excerpt, ({assist_hit}) AS analysis_match "
        + matching + f" ORDER BY {order} LIMIT ? OFFSET ?",
        (*cte_args, *select_args, *args, *order_args, limit, (page - 1) * limit),
    )
    rows = rows.fetchall()
    hybrid_excerpts = {}
    if mode == "hybrid" and rows:
        numbers = [row["article_number"] for row in rows]
        placeholders = ",".join("?" for _ in numbers)
        hybrid_excerpts = {
            row["article_number"]: (row["body_hit"], row["title_hit"])
            for row in db.execute(f"""
                SELECT a.article_number,
                       snippet(article_fts, 1, ?, ?, ' … ', 26) AS body_hit,
                       highlight(article_fts, 0, ?, ?) AS title_hit
                FROM articles a
                JOIN article_fts ON article_fts.rowid=a.id
                WHERE a.article_number IN ({placeholders}) AND article_fts MATCH ?
            """, (start, end, start, end, *numbers, keyword_query))
        }
    summaries = analysis_summaries(db, [row["version_id"] for row in rows])
    items = []
    for row in rows:
        item = dict(row)
        item["analysis_match"] = bool(item["analysis_match"])
        original_summary = item.pop("summary")
        analyzed_summary = summaries.get(item["version_id"])
        summary = " ".join((analyzed_summary or original_summary or "").split())
        if analyzed_summary:
            item["summary_source"] = "analysis"
        item["summary"] = summary if len(summary) <= 260 else summary[:259].rstrip() + "…"
        excerpt = item.pop("body_hit")
        title_excerpt = item.pop("title_hit")
        if mode == "hybrid":
            excerpt, title_excerpt = hybrid_excerpts.get(item["article_number"], (None, None))
        literal_text = item.pop("literal_body")
        if phrases:
            if not excerpt:
                excerpt = next((hit for phrase in phrases
                                if (hit := short_literal_excerpt(literal_text or "", phrase, start, end))), None)
            if not title_excerpt:
                title_excerpt = re.sub("|".join(map(re.escape, phrases)),
                                       lambda match: start + match[0] + end,
                                       item["title"], flags=re.IGNORECASE)
        elif literal_text is not None:
            excerpt = short_literal_excerpt(literal_text, q, start, end)
            title_excerpt = re.sub(re.escape(q), lambda match: start + match[0] + end,
                                   item["title"], flags=re.IGNORECASE)
        item["body_match"] = highlighted_parts(excerpt, start, end)
        item["title_match"] = highlighted_parts(title_excerpt, start, end)
        if item["semantic_excerpt"] is None:
            item.pop("semantic_excerpt")
        items.append(item)
    return {"page": page, "limit": limit, "total_items": total_items, "total_pages": total_pages,
            "has_more": page < total_pages, "approximate": approximate, "items": items,
            **({"semantic_status": semantic_status} if semantic_status else {})}
