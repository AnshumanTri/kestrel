"""Entity memory, coverage-aware visits, waypoint changes and the learned zone/hour baseline."""
import numpy as np
from . import clock


class Memory:
    def __init__(self, db, site, reid_threshold=0.85, visit_gap_s=120):
        self.db, self.site, self.thr, self.gap = db, site, reid_threshold, visit_gap_s
        self.zone_wp = {z.id: w.id for w in site.waypoints for z in w.zones}
        self.allow = {a.lower() for a in site.allowlist}
        self.n = db.execute("SELECT COUNT(*) FROM entities").fetchone()[0]
        self.track_entity = {}
        self.last_clean = {}         # waypoint -> (frame_id, ts, set of (entity, cls))

    # ---------- entity re-identification ----------
    def resolve(self, det, ts, clip_id=""):
        """Track -> persistent entity. Uses a CLIP embedding when present, else the description (simulator)."""
        key = (clip_id, det.track_id)
        if key in self.track_entity:
            eid = self.track_entity[key]
        else:
            eid = self._match(det)
            if eid is None:
                self.n += 1
                eid = f"E-{self.n}"
                self.db.execute("INSERT INTO entities(id, cls, attrs, embedding, first_ts, last_ts, on_allowlist)"
                                " VALUES (?,?,?,?,?,?,?)", (eid, det.cls, det.attrs, det.embedding, ts, ts,
                                                           int(det.attrs.lower() in self.allow)))
            self.track_entity[key] = eid
        self.db.execute("UPDATE entities SET last_ts=? WHERE id=?", (ts, eid))
        return eid

    def _match(self, det):
        rows = self.db.execute("SELECT id, attrs, embedding FROM entities WHERE cls=?", (det.cls,)).fetchall()
        if det.embedding is not None:
            # CLIP on 20-60 px crops is not a person re-ID model: people keep their tracker identity only.
            # Vehicles must also agree on colour, since many cars look alike to CLIP.
            if det.cls == "person":
                return None
            rows = [r for r in rows if (r["attrs"] or "").lower() == (det.attrs or "").lower()]
            q = np.frombuffer(det.embedding, np.float32)
            best, bid = 0.0, None
            for r in rows:
                if r["embedding"] is None:
                    continue
                e = np.frombuffer(r["embedding"], np.float32)
                s = float(q @ e / (np.linalg.norm(q) * np.linalg.norm(e) + 1e-9))
                if s > best:
                    best, bid = s, r["id"]
            return bid if best >= self.thr else None
        for r in rows:
            if det.attrs and r["attrs"] and r["attrs"].lower() == det.attrs.lower():
                return r["id"]
        return None

    def allowlisted(self, eid):
        return bool(self.db.execute("SELECT on_allowlist FROM entities WHERE id=?", (eid,)).fetchone()[0])

    # ---------- coverage-aware visits ----------
    def update_visits(self, frame, frame_id, present):
        """present: {(entity, zone)}. Called only for frames that PASS the quality check.
        A visit closes only when this waypoint is seen clearly and the entity is no longer there;
        skipped patrols and blurry/dark frames never close a visit. A visit also survives a short detection
        dropout: it closes only once the entity has been missing from clean views for >= visit_gap_s."""
        tz = self.site.timezone
        wd = clock.watch_day(frame.ts, tz)
        opened = []
        for eid, zid in present:
            v = self.db.execute("SELECT id FROM visits WHERE entity_id=? AND zone_id=? AND end_ts IS NULL",
                                (eid, zid)).fetchone()
            if v:
                self.db.execute("UPDATE visits SET last_seen_ts=? WHERE id=?", (frame.ts, v["id"]))
            else:
                self.db.execute("INSERT INTO visits(entity_id, waypoint_id, zone_id, watch_day, start_ts, last_seen_ts)"
                                " VALUES (?,?,?,?,?,?)", (eid, frame.waypoint_id, zid, wd, frame.ts, frame.ts))
                opened.append((eid, zid))
        for v in self.db.execute("SELECT id, entity_id, zone_id, last_seen_ts FROM visits WHERE waypoint_id=? "
                                 "AND end_ts IS NULL", (frame.waypoint_id,)).fetchall():
            if (v["entity_id"], v["zone_id"]) not in present and frame.ts - v["last_seen_ts"] >= self.gap:
                self.db.execute("UPDATE visits SET end_ts=?, closed_by_frame=? WHERE id=?",
                                (frame.ts, frame_id, v["id"]))
        return opened

    def dwell(self, eid, zid, now):
        v = self.db.execute("SELECT start_ts FROM visits WHERE entity_id=? AND zone_id=? AND end_ts IS NULL",
                            (eid, zid)).fetchone()
        return now - v["start_ts"] if v else 0.0

    def visit_count(self, eid, ts):
        wd = clock.watch_day(ts, self.site.timezone)
        return self.db.execute("SELECT COUNT(*) FROM visits WHERE entity_id=? AND watch_day=?", (eid, wd)).fetchone()[0]

    # ---------- waypoint change tracker ----------
    def update_changes(self, frame, frame_id, seen):
        """seen: {(entity, cls)} in this clean frame vs the previous clean frame of the same waypoint."""
        prev = self.last_clean.get(frame.waypoint_id)
        rows = []
        if prev:
            pid, _, pseen = prev
            for kind, items in (("appeared", seen - pseen), ("gone", pseen - seen)):
                for eid, cls in items:
                    rows.append((frame.waypoint_id, frame.ts, kind, cls, eid, f"{cls} {kind}", pid, frame_id))
            self.db.executemany("INSERT INTO changes(waypoint_id, ts, kind, cls, entity_id, detail, prev_frame, frame)"
                                " VALUES (?,?,?,?,?,?,?,?)", rows)
        self.last_clean[frame.waypoint_id] = (frame_id, frame.ts, seen)
        return rows

    # ---------- learned baseline ----------
    def unusual(self, cls, zid, ts):
        """True if this zone's waypoint was clearly observed on earlier watch days (so a baseline exists) and
        none of those days had a visit of this class in this zone within +/-1 h."""
        tz = self.site.timezone
        wd, h = clock.watch_day(ts, tz), clock.hour(ts, tz)
        prior = self.db.execute("SELECT DISTINCT watch_day FROM frames WHERE watch_day < ? AND waypoint_id=? "
                                "AND quality_ok=1", (wd, self.zone_wp.get(zid))).fetchall()
        if not prior:
            return False
        for r in self.db.execute("SELECT v.start_ts FROM visits v JOIN entities e ON e.id=v.entity_id "
                                 "WHERE e.cls=? AND v.zone_id=? AND v.watch_day < ?", (cls, zid, wd)):
            if min(abs(clock.hour(r["start_ts"], tz) - h), 24 - abs(clock.hour(r["start_ts"], tz) - h)) <= 1:
                return False
        return True
