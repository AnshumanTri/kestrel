"""Dispatcher role (act): drone actions run at once (simulated); speaker warnings, guard notifications and
escalations wait in pending_approval until an operator approves or rejects them."""
from .rules import APPROVAL_ACTIONS
from .trace import trace


class Dispatcher:
    def __init__(self, db, events):
        self.db, self.events = db, events

    def recommend(self, incident_id, actions, ts):
        made = []
        for kind in actions:
            if self.db.execute("SELECT 1 FROM actions WHERE incident_id=? AND kind=?", (incident_id, kind)).fetchone():
                continue
            needs = kind in APPROVAL_ACTIONS
            status = "pending_approval" if needs else "done"
            cur = self.db.execute("INSERT INTO actions(incident_id, kind, needs_approval, status, created_ts)"
                                  " VALUES (?,?,?,?,?)", (incident_id, kind, int(needs), status, ts))
            trace(self.db, ts, "dispatcher", f"action:{kind}", incident_id, None, {"status": status})
            made.append((cur.lastrowid, kind, status))
            if needs:
                self.events.append({"type": "approval_needed", "incident_id": incident_id, "action": kind, "ts": ts})
        return made

    def second_look(self, incident_id, ts, why):
        trace(self.db, ts, "dispatcher", "action:second_look", incident_id, {"why": why},
              {"status": "done", "note": "crop-zoom re-check on next clean frame"})

    def decide(self, action_id, approve: bool, by: str, ts: float):
        row = self.db.execute("SELECT incident_id, kind, status FROM actions WHERE id=?", (action_id,)).fetchone()
        if row is None or row["status"] != "pending_approval":
            raise ValueError("action is not waiting for approval")
        status = "approved" if approve else "rejected"
        self.db.execute("UPDATE actions SET status=?, decided_by=?, decided_ts=? WHERE id=?",
                        (status, by, ts, action_id))
        trace(self.db, ts, "dispatcher", f"decision:{row['kind']}", row["incident_id"], {"by": by}, {"status": status})
        return status
