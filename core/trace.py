"""Audit trail: every handoff between Watcher, Analyst and Dispatcher is logged."""
import json


def trace(db, ts, role, step, incident_id=None, inp=None, out=None):
    db.execute("INSERT INTO agent_trace(ts, role, step, incident_id, input_json, output_json) VALUES (?,?,?,?,?,?)",
               (ts, role, step, incident_id, json.dumps(inp, default=str), json.dumps(out, default=str)))
