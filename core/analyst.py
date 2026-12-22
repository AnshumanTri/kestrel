"""Analyst role (reason and decide): memory, rules, verification, incidents. Never moves the drone or
contacts anyone; it hands recommended actions to the Dispatcher."""
from . import clock
from .dispatcher import Dispatcher
from .incidents import IncidentManager
from .memory import Memory
from .rules import SEV_RANK
from .trace import trace


def always_confirm(rule, frame, det, zoom):
    return True, "no verifier configured"


class Analyst:
    def __init__(self, db, site, rules, verifier=always_confirm, use_vlm=True, use_memory=True,
                 use_feedback=True, reject_cooldown_s=60):
        self.db, self.site, self.rules, self.verifier = db, site, rules, verifier
        self.use_vlm, self.use_memory, self.use_feedback = use_vlm, use_memory, use_feedback
        self.events, self.logs, self.known_noted = [], [], set()
        self.memory = Memory(db, site)
        self.incidents = IncidentManager(db, site, self.events)
        self.dispatcher = Dispatcher(db, self.events)
        self.allow = {a.lower() for a in site.allowlist}
        self.bad_since, self.last_seen_wp, self.start_ts = None, {}, None
        self.pending_second_look, self.rejected, self.cooldown = {}, {}, reject_cooldown_s
        self.verify_calls = 0

    # ---------------- main entry ----------------
    def process(self, f):
        tz, db = self.site.timezone, self.db
        self.start_ts = self.start_ts or f.ts
        n_events = len(self.events)
        cur = db.execute("INSERT INTO frames(clip_id, ts, watch_day, waypoint_id, quality_ok, quality_score, caption,"
                         " image_path) VALUES (?,?,?,?,?,?,?,?)", (f.clip_id, f.ts, clock.watch_day(f.ts, tz),
                         f.waypoint_id, int(f.quality_ok), f.quality_score, f.caption, f.image_path))
        fid = cur.lastrowid
        db.execute("INSERT OR REPLACE INTO telemetry VALUES (?,?,?,?,?,?,?,?,?)", (f.clip_id, f.ts, f.lat, f.lon,
                   f.rel_alt, f.gimbal_pitch, f.battery, f.wind, f.waypoint_id))
        if f.caption:
            db.execute("INSERT INTO search_fts(kind, ref_id, ts, text) VALUES ('caption',?,?,?)", (fid, f.ts, f.caption))
        if f.dets or not f.quality_ok:
            trace(db, f.ts, "watcher", "frame", None, {"frame": fid, "waypoint": f.waypoint_id},
                  {"quality_ok": f.quality_ok, "dets": [(d.cls, d.attrs, d.zone_id, d.conf) for d in f.dets]})
        # quality and coverage bookkeeping
        if f.quality_ok:
            self.bad_since = None
            if f.waypoint_id:
                self.last_seen_wp[f.waypoint_id] = f.ts
        elif self.bad_since is None:
            self.bad_since = f.ts
        # entities, detections, visits, changes
        dets, present, seen = [], set(), set()
        for d in f.dets:
            eid = self.memory.resolve(d, f.ts, f.clip_id) if self.use_memory else f"{d.track_id}@{fid}"
            zone = self.site.zone(d.zone_id) if d.zone_id else None
            bb = tuple(d.bbox) if d.bbox else (None,) * 4
            dcur = db.execute("INSERT INTO detections(frame_id, track_id, entity_id, cls, attrs, conf, x1, y1, x2, y2,"
                              " zone_id, ts) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                              (fid, d.track_id, eid, d.cls, d.attrs, d.conf, *bb, d.zone_id, f.ts))
            db.execute("INSERT INTO search_fts(kind, ref_id, ts, text) VALUES ('detection',?,?,?)",
                       (dcur.lastrowid, f.ts, f"{d.cls} {d.attrs} {zone.name if zone else ''}".strip()))
            dets.append((d, eid))
            if f.quality_ok and d.zone_id:
                present.add((eid, d.zone_id))
                seen.add((eid, d.cls))
        if f.quality_ok and self.use_memory and f.waypoint_id:
            for eid, zid in self.memory.update_visits(f, fid, present):
                d = next(x for x, e in dets if e == eid)
                line = f"{self._label(d)} spotted at {self.site.zone(zid).name}, {clock.hhmm(f.ts, tz)}."
                self.logs.append(line)
                db.execute("INSERT INTO search_fts(kind, ref_id, ts, text) VALUES ('log',?,?,?)", (eid, f.ts, line))
            self.memory.update_changes(f, fid, seen)
        # rules
        for rule in self.rules:
            if rule.when.is_system:
                for place in self._system_hits(rule, f):
                    self._handle(rule, f, fid, None, None, place)
            elif f.quality_ok:                       # never decide on a frame that failed the quality check
                for d, eid in dets:
                    if self._match(rule, f, d, eid, dets):
                        self._handle(rule, f, fid, d, eid, d.zone_id)
        db.commit()
        return self.events[n_events:]

    # ---------------- rule matching ----------------
    def _match(self, rule, f, d, eid, dets):
        w, tz = rule.when, self.site.timezone
        if d.cls not in w.classes:
            return False
        zone = self.site.zone(d.zone_id) if d.zone_id else None
        if w.zones:
            if zone is None or (w.zones.ids and zone.id not in w.zones.ids) or \
               (w.zones.sensitivity and zone.sensitivity not in w.zones.sensitivity):
                return False
        if w.schedule != "always":
            bh = clock.in_business_hours(f.ts, tz, *self.site.business_hours, self.site.closed_days)
            if (w.schedule == "after_hours") == bh:
                return False
        if w.allowlisted is not None and (d.attrs.lower() in self.allow) != w.allowlisted:
            return False
        if w.exclude_known_sources and any(k.zone == d.zone_id and k.cls == d.cls for k in self.site.known_sources):
            note = (rule.id, d.zone_id, clock.watch_day(f.ts, self.site.timezone))
            if note not in self.known_noted:             # explain the non-alert once per zone per watch day
                self.known_noted.add(note)
                line = f"{d.cls.capitalize()} at {self.site.zone(d.zone_id).name}: listed known source, no alert."
                self.logs.append(line)
                trace(self.db, f.ts, "analyst", "known_source", None, {"rule": rule.id, "zone": d.zone_id},
                      {"decision": "no alert", "reason": line})
            return False
        if w.absent_classes and any(x.cls in w.absent_classes and x.zone_id == d.zone_id for x, _ in dets):
            return False
        if w.with_classes and not any(x.cls in w.with_classes and x.zone_id == d.zone_id for x, _ in dets):
            return False
        if w.count_gte and sum(x.cls in w.classes and x.zone_id == d.zone_id for x, _ in dets) < w.count_gte:
            return False
        if w.dwell_s_gte is not None and self._dwell(eid, d.zone_id, f.ts) < w.dwell_s_gte:
            return False
        if w.visits_gte is not None:
            n = self.memory.visit_count(eid, f.ts) if self.use_memory else 1
            if n < w.visits_gte:
                return False
        if w.unusual and not (self.use_memory and self.memory.unusual(d.cls, d.zone_id, f.ts)):
            return False
        return True

    def _dwell(self, eid, zid, ts):
        return self.memory.dwell(eid, zid, ts) if self.use_memory else 0.0

    def _system_hits(self, rule, f):
        w, places = rule.when, []
        where = f.waypoint_id or "drone"
        if w.battery_lt is not None and f.battery is not None and f.battery < w.battery_lt:
            places.append("drone")
        if w.wind_gt is not None and f.wind is not None and f.wind > w.wind_gt:
            places.append("drone")
        if w.bad_quality_s_gte is not None and self.bad_since is not None and f.ts - self.bad_since >= w.bad_quality_s_gte:
            places.append(where)
        if w.waypoint_unseen_s_gte is not None:
            for wp in self.site.patrol_waypoints:
                if f.ts - self.last_seen_wp.get(wp, self.start_ts) >= w.waypoint_unseen_s_gte:
                    places.append(wp)
        return places

    # ---------------- decide ----------------
    def _label(self, d):
        if d is None:
            return "Drone"
        if d.cls == "person":
            return "Person" + (f" ({d.attrs})" if d.attrs else "")
        s = d.attrs or d.cls.replace("_", " ")
        return s[0].upper() + s[1:]

    def _place_name(self, place):
        z = self.site.zone(place)
        if z:
            return z.name
        for w in self.site.waypoints:
            if w.id == place:
                return w.name
        return place

    def _handle(self, rule, f, fid, d, eid, place):
        db, ts = self.db, f.ts
        severity = rule.severity
        if rule.critical_if_dwell_s_gte and d and self._dwell(eid, place, ts) >= rule.critical_if_dwell_s_gte:
            severity = "critical"
        summary = rule.message.format(entity=self._label(d), name=rule.name, zone=self._place_name(place),
                                      time=clock.hhmm(ts, self.site.timezone))
        hid = db.execute("INSERT INTO rule_hits(rule_id, ts, entity_id, zone_id, frame_id, severity, verdict)"
                         " VALUES (?,?,?,?,?,?,'pending')", (rule.id, ts, eid, place, fid, severity)).lastrowid
        verdict = lambda v, why=None: db.execute("UPDATE rule_hits SET verdict=?, reason=? WHERE id=?", (v, why, hid))
        # 1) safety-floor suppression from operator lessons
        if self.use_feedback:
            why = self.incidents.suppressed_by_lesson(rule, place, eid, d.cls if d else None, ts)
            if why:
                verdict("suppressed", why)
                trace(db, ts, "analyst", "suppressed", None, {"rule": rule.id, "entity": eid}, {"lesson": why})
                return
        # 2) same or lower severity on an open incident: just add evidence, no new notification
        key = self.incidents.group_key(rule, eid, place)
        inc = self.incidents.find_open(key, ts, rule.group.window_min)
        if inc is not None and SEV_RANK[severity] <= SEV_RANK[inc["severity"]]:
            verdict("appended")
            self.incidents.fold(rule, hid, eid, place, fid, ts, severity, summary)
            return
        # 3) new incident or escalation: verify first (with an optional second look)
        verified = 0
        why = None
        if inc is not None and inc["verified"]:
            verified = 1                       # escalating an incident already confirmed: no second VLM call
        elif self.use_vlm and rule.verify.vlm:
            k = (rule.id, eid, place)
            if k in self.rejected and ts - self.rejected[k] < self.cooldown:
                verdict("rejected", "cooldown after VLM rejection")
                return
            sl = rule.verify.second_look_if
            borderline = bool(sl and d and ((sl.conf_lt is not None and d.conf < sl.conf_lt) or
                                            (sl.quality_lt is not None and f.quality_score < sl.quality_lt)))
            if borderline and k not in self.pending_second_look:
                self.pending_second_look[k] = ts
                verdict("second_look", f"borderline (conf {d.conf:.2f}, quality {f.quality_score:.2f})")
                trace(db, ts, "analyst", "hypothesis", None, {"rule": rule.id, "summary": summary},
                      {"next": "second_look"})
                self.dispatcher.second_look(None, ts, "borderline detection")
                return
            zoom = self.pending_second_look.pop(k, None) is not None
            if severity == "critical":
                self.events.append({"type": "incident_verifying", "rule": rule.id, "severity": severity,
                                    "message": summary, "ts": ts})
            self.verify_calls += 1
            ok, why = self.verifier(rule, f, d, zoom)
            trace(db, ts, "analyst", "vlm_verify", None, {"rule": rule.id, "question": rule.verify.question,
                                                         "second_look": zoom}, {"confirmed": ok, "reason": why})
            if not ok:
                self.rejected[k] = ts
                verdict("rejected", why)
                if severity == "critical":
                    self.events.append({"type": "incident_withdrawn", "rule": rule.id, "message": summary, "ts": ts})
                return
            verified = 1
        verdict("confirmed", why)
        iid, kind = self.incidents.fold(rule, hid, eid, place, fid, ts, severity, summary)
        if verified:
            db.execute("UPDATE incidents SET verified=1 WHERE id=?", (iid,))
        if kind in ("opened", "escalated"):
            self.dispatcher.recommend(iid, rule.recommend, ts)

    # ---------------- operator ----------------
    def feedback(self, incident_id, verdict, reason, ts):
        out = self.incidents.feedback(incident_id, verdict, reason, ts)
        self.db.commit()
        return out
