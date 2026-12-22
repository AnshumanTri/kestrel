"""Index queries: by time, by object, keyword (FTS5). Semantic search is added in Step 4."""


def by_time(db, t0, t1):
    return db.execute("SELECT d.ts, d.cls, d.attrs, d.zone_id, d.entity_id, d.frame_id FROM detections d "
                      "WHERE d.ts BETWEEN ? AND ? ORDER BY d.ts", (t0, t1)).fetchall()


def by_object(db, text):
    q = f"%{text.lower()}%"
    return db.execute("SELECT d.ts, d.cls, d.attrs, d.zone_id, d.entity_id, d.frame_id FROM detections d "
                      "WHERE lower(d.cls) LIKE ? OR lower(d.attrs) LIKE ? ORDER BY d.ts", (q, q)).fetchall()


def keyword(db, query, limit=50):
    safe = " ".join(f'"{w}"' for w in query.replace('"', " ").split())
    return db.execute("SELECT kind, ref_id, ts, text FROM search_fts WHERE search_fts MATCH ? ORDER BY ts LIMIT ?",
                      (safe, limit)).fetchall()
