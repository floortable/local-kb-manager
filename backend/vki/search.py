import re

from .normalize import fetched


def quote_fts(value):
    return '"' + value.replace('"', '""') + '"'


def search(db, q="", mode="auto", product="", fetched_from="", fetched_to="",
           updated_from="", updated_to="", attachment_state="", filename="", page="1", limit="50",
           prefix="0"):
    if mode not in {"auto", "kb_id", "fulltext", "substring"}:
        raise ValueError("Unknown mode")
    if prefix not in {"0", "1"}:
        raise ValueError("Invalid prefix option")
    use_prefix = prefix == "1" and bool(q) and not q[-1].isspace()
    if any(len(value) > 512 or "\0" in value for value in (q, product, filename)):
        raise ValueError("Invalid query")
    page, limit = int(page), int(limit)
    if not 1 <= page <= 10000 or not 1 <= limit <= 100:
        raise ValueError("Invalid pagination")
    q = q.strip()
    kb = re.fullmatch(r"(?:KB\s*)?([0-9]{1,32})", q, re.IGNORECASE)
    if mode == "auto":
        mode = "kb_id" if kb else "fulltext"

    joins, where, args = "", ["1=1"], []
    order = "f.fetched_at DESC, a.id DESC"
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
        parts = [quote_fts(part) for part in q.split()]
        if use_prefix and q[-1].isalnum():
            parts[-1] += "*"
        args.append(" AND ".join(parts))
        order = "bm25(article_fts, 5, 1, 2), " + order
    elif q and mode == "substring":
        if len(q) >= 3:
            joins = "JOIN article_trigram ON article_trigram.rowid=a.id"
            where.append("article_trigram MATCH ?")
            args.append(quote_fts(q))
        else:
            where.append("(instr(lower(v.title), lower(?)) OR instr(lower(v.body_text), lower(?)))")
            args.extend((q, q))
    if product:
        where.append("EXISTS (SELECT 1 FROM article_products p WHERE p.version_id=v.id AND p.product_name=?)")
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
    total_items = db.execute("SELECT count(*) " + matching, args).fetchone()[0]
    total_pages = (total_items + limit - 1) // limit
    page = min(page, max(1, total_pages))
    rows = db.execute(
        "SELECT a.article_number, v.public_id AS version_id, v.title, v.url, "
        "f.fetched_at, f.updated_at, f.updated_raw, v.attachment_state "
        + matching + f" ORDER BY {order} LIMIT ? OFFSET ?",
        (*args, *order_args, limit, (page - 1) * limit),
    )
    return {"page": page, "limit": limit, "total_items": total_items, "total_pages": total_pages,
            "has_more": page < total_pages, "items": [dict(row) for row in rows]}
