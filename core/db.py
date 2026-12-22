"""SQLite schema and connection. Times are unix epoch seconds; watch_day = date of (local time - 6 h)."""
import sqlite3

SCHEMA = """
CREATE TABLE IF NOT EXISTS waypoints (id TEXT PRIMARY KEY, name TEXT, ref_frame TEXT);
CREATE TABLE IF NOT EXISTS zones (id TEXT PRIMARY KEY, waypoint_id TEXT, name TEXT,
  sensitivity TEXT CHECK(sensitivity IN ('public','restricted','perimeter')), polygon_json TEXT);
CREATE TABLE IF NOT EXISTS clips (id TEXT PRIMARY KEY, path TEXT, source TEXT, license TEXT, fps REAL,
  duration_s REAL, telemetry_kind TEXT CHECK(telemetry_kind IN ('real','simulated')));
CREATE TABLE IF NOT EXISTS telemetry (clip_id TEXT, ts REAL, lat REAL, lon REAL, rel_alt REAL, gimbal_pitch REAL,
  battery REAL, wind REAL, waypoint_id TEXT, PRIMARY KEY (clip_id, ts));
CREATE TABLE IF NOT EXISTS frames (id INTEGER PRIMARY KEY, clip_id TEXT, ts REAL, watch_day TEXT, waypoint_id TEXT,
  quality_ok INTEGER, quality_score REAL, blur REAL, brightness REAL, is_keyframe INTEGER DEFAULT 0,
  caption TEXT, caption_clip_score REAL, image_path TEXT);
CREATE INDEX IF NOT EXISTS frames_ts ON frames(ts);
CREATE TABLE IF NOT EXISTS entities (id TEXT PRIMARY KEY, cls TEXT, attrs TEXT, embedding BLOB,
  first_ts REAL, last_ts REAL, on_allowlist INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS tracks (id TEXT PRIMARY KEY, clip_id TEXT, cls TEXT, entity_id TEXT, first_ts REAL, last_ts REAL);
CREATE TABLE IF NOT EXISTS detections (id INTEGER PRIMARY KEY, frame_id INTEGER, track_id TEXT, entity_id TEXT,
  cls TEXT, attrs TEXT, conf REAL, x1 REAL, y1 REAL, x2 REAL, y2 REAL, zone_id TEXT, ts REAL);
CREATE INDEX IF NOT EXISTS det_cls ON detections(cls);
CREATE TABLE IF NOT EXISTS visits (id INTEGER PRIMARY KEY, entity_id TEXT, waypoint_id TEXT, zone_id TEXT,
  watch_day TEXT, start_ts REAL, last_seen_ts REAL, end_ts REAL, closed_by_frame INTEGER);
CREATE TABLE IF NOT EXISTS changes (id INTEGER PRIMARY KEY, waypoint_id TEXT, ts REAL,
  kind TEXT CHECK(kind IN ('appeared','gone')), cls TEXT, entity_id TEXT, detail TEXT, prev_frame INTEGER, frame INTEGER);
CREATE TABLE IF NOT EXISTS rule_hits (id INTEGER PRIMARY KEY, rule_id TEXT, ts REAL, entity_id TEXT, zone_id TEXT,
  frame_id INTEGER, severity TEXT, verdict TEXT CHECK(verdict IN
  ('pending','confirmed','rejected','suppressed','second_look','appended')), reason TEXT, incident_id INTEGER);
CREATE TABLE IF NOT EXISTS incidents (id INTEGER PRIMARY KEY, group_key TEXT, category TEXT, zone_id TEXT,
  entity_id TEXT, severity TEXT CHECK(severity IN ('info','warning','critical')),
  status TEXT CHECK(status IN ('open','acked','closed')), verified INTEGER DEFAULT 0, opened_ts REAL, updated_ts REAL,
  watch_day TEXT, summary TEXT, xref_json TEXT DEFAULT '[]');
CREATE TABLE IF NOT EXISTS incident_evidence (incident_id INTEGER, rule_hit_id INTEGER, frame_id INTEGER);
CREATE TABLE IF NOT EXISTS actions (id INTEGER PRIMARY KEY, incident_id INTEGER, kind TEXT, needs_approval INTEGER,
  status TEXT CHECK(status IN ('queued','pending_approval','approved','rejected','done')),
  decided_by TEXT, decided_ts REAL, created_ts REAL);
CREATE TABLE IF NOT EXISTS feedback (id INTEGER PRIMARY KEY, incident_id INTEGER,
  verdict TEXT CHECK(verdict IN ('confirm','dismiss')), reason TEXT, ts REAL);
CREATE TABLE IF NOT EXISTS site_memory (id INTEGER PRIMARY KEY, rule_id TEXT, zone_id TEXT, entity_id TEXT,
  entity_cls TEXT, hour_start INTEGER, hour_end INTEGER, count INTEGER, reason TEXT, last_ts REAL,
  UNIQUE(rule_id, zone_id, entity_id, entity_cls, hour_start, hour_end));
CREATE TABLE IF NOT EXISTS agent_trace (id INTEGER PRIMARY KEY, ts REAL,
  role TEXT CHECK(role IN ('watcher','analyst','dispatcher')), step TEXT, incident_id INTEGER,
  input_json TEXT, output_json TEXT);
CREATE TABLE IF NOT EXISTS vlm_cache (key TEXT PRIMARY KEY, model TEXT, prompt TEXT, response TEXT,
  tokens_in INTEGER, tokens_out INTEGER);
CREATE VIRTUAL TABLE IF NOT EXISTS search_fts USING fts5(kind, ref_id UNINDEXED, ts UNINDEXED, text);
"""


def connect(path=":memory:"):
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn
