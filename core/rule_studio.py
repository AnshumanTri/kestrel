"""Rule Studio: plain English -> validated YAML rule -> backtest on stored history -> enable.
The LLM only drafts; the pydantic schema decides what is valid, and the backtest shows what the rule would have
done on real footage before an operator enables it."""
import yaml

from .analyst import Analyst
from .db import connect
from .replay import frames_from_db
from .rules import Rule, Site

CLASSES = ["person", "car", "truck", "trailer", "forklift", "bus", "motorcycle", "bicycle", "bag", "suitcase", "box", "smoke", "fire",
           "person_lying"]

PROMPT = """You turn a security operator's request into ONE Kestrel alert rule, as JSON.
Fields (all keys exactly as written; omit optional ones you do not need):
id (snake_case), name (short phrase), category (perimeter|behaviour|vehicle|safety|learned|system),
severity (info|warning|critical), suppressible (bool; MUST be false when category is safety, or for intrusion),
when: {{classes: [..], zones: {{sensitivity: [public|restricted|perimeter]}} OR {{ids: [zone ids]}},
        schedule: after_hours|business_hours|always, dwell_s_gte: seconds, visits_gte: int, count_gte: int,
        allowlisted: bool, absent_classes: [..], with_classes: [..], exclude_known_sources: bool, unusual: bool}},
verify: {{vlm: bool, question: "yes/no question a vision model can answer from one image"}},
group: {{by: [entity, zone] or [category, zone], window_min: int}},
critical_if_dwell_s_gte: seconds (optional),
recommend: subset of [hold, orbit, switch_to_thermal, second_look, return_to_dock, speaker_warning, notify_guard, escalate],
message: template using {{entity}}, {{zone}}, {{time}}.
Allowed classes: {classes}.
Site zones (id: name, sensitivity): {zones}
Business hours: {hours}; closed days: {closed}.
Choose the least alarming severity that fits; only safety risks or intrusions are critical.
If the request is ambiguous, still produce your best rule and list what you assumed in "assumptions".
Return JSON: {{"rule": {{...}}, "assumptions": ["..."]}}
Request: {request}"""


def site_zone_lines(site: Site):
    return "; ".join(f"{z.id}: {z.name}, {z.sensitivity}" for w in site.waypoints for z in w.zones)


def validate(rule_dict, site: Site):
    """Returns (Rule, errors). Errors include zone ids that do not exist at this site."""
    try:
        rule = Rule.model_validate(rule_dict)
    except Exception as e:                                   # pydantic ValidationError text is operator-readable
        return None, [str(e)]
    known = {z.id for w in site.waypoints for z in w.zones}
    bad = [z for z in ((rule.when.zones.ids if rule.when.zones else None) or []) if z not in known]
    bad_cls = [c for c in rule.when.classes + rule.when.absent_classes + rule.when.with_classes if c not in CLASSES]
    errs = [f"unknown zone ids: {bad}"] * bool(bad) + [f"unknown classes: {bad_cls}"] * bool(bad_cls)
    return (None if errs else rule), errs


def draft(request, site: Site, vlm, model=None):
    """English -> (Rule | None, yaml_text, assumptions, errors). One repair round if validation fails."""
    from .vlm import GEMINI_FAST
    model = model or GEMINI_FAST          # the validator, not the model size, guarantees a valid rule
    prompt = PROMPT.format(classes=", ".join(CLASSES), zones=site_zone_lines(site),
                           hours="-".join(site.business_hours),
                           closed=", ".join(site.closed_days) or "none", request=request)
    out = vlm.ask_json(prompt, model=model)
    if not out or "rule" not in out:
        return None, "", [], ["the language model did not return a rule; try rephrasing"]
    rule, errs = validate(out["rule"], site)
    if errs:
        fix = vlm.ask_json(prompt + "\nYour previous answer was invalid:\n" + "\n".join(errs) +
                           "\nPrevious answer:\n" + yaml.safe_dump(out["rule"]) + "\nReturn the corrected JSON.",
                           model=model)
        if fix and "rule" in fix:
            out = fix
            rule, errs = validate(out["rule"], site)
    text = yaml.safe_dump([out["rule"]], sort_keys=False, allow_unicode=True)
    return rule, text, out.get("assumptions", []), errs


def backtest(rule: Rule, site: Site, history_db, clip_ids=None):
    """Replays stored frames through a fresh Analyst holding only this rule. No VLM (recorded in the result),
    so the numbers are an upper bound on pushes; verification would only remove alerts."""
    frames = frames_from_db(history_db, clip_ids)
    a = Analyst(connect(":memory:"), site, [rule], use_vlm=False)
    events = []
    for f in frames:
        events += a.process(f)
    hits = a.db.execute("SELECT COUNT(*) FROM rule_hits").fetchone()[0]
    incidents = [dict(r) for r in a.db.execute(
        "SELECT i.id, i.severity, i.zone_id, i.summary, i.opened_ts, "
        "(SELECT f.image_path FROM incident_evidence e JOIN frames f ON f.id=e.frame_id "
        " WHERE e.incident_id=i.id ORDER BY e.frame_id LIMIT 1) AS image FROM incidents i ORDER BY i.id")]
    pushed = sum(e["type"] in ("incident_opened", "incident_escalated") and e.get("severity") != "info" for e in events)
    days = {f.ts // 86400 for f in frames}
    return {"frames": len(frames), "hits": hits, "incidents": incidents, "pushes": pushed,
            "pushes_per_day": round(pushed / max(1, len(days)), 2), "vlm_gate": "not applied in backtest"}
