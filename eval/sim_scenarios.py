"""Simulated multi-night patrols with ground truth, for measuring what real clips cannot: recall on rare threats,
false pushes, learning from operator feedback, and threshold trade-offs.

The drone loops gate_b -> yard -> loading_dock -> plant, 3 min per waypoint, one frame every 10 s,
20:00-06:00. Each scripted event is visible only while the drone is at its waypoint (coverage matters).
Track id prefix = ground truth:  t* threat (needs attention)   b* benign but real   f* false detection.
Everything here is synthetic and labelled as such in the report."""
import random

from core.clock import to_ts
from core.watcher import Det, Frame

LOOP = ["gate_b", "yard", "loading_dock", "plant"]
STAY_S, STEP_S = 180, 10
NIGHT_START, NIGHT_END = 20 * 3600, 30 * 3600            # 20:00 -> 06:00 next morning (seconds after watch-day midnight)


def hms(sec):
    sec %= 86400
    return f"{sec // 3600:02d}:{sec % 3600 // 60:02d}:{sec % 60:02d}"


def waypoint_at(sec):
    return LOOP[((sec - NIGHT_START) // STAY_S) % len(LOOP)]


def _when(rng, wp, lo=NIGHT_START + 1800, hi=NIGHT_END - 3600):
    """A start time inside a stay at waypoint wp (so the event is seen when it begins)."""
    while True:
        s = rng.randrange(lo, hi, STEP_S)
        if waypoint_at(s) == wp and (s - NIGHT_START) % STAY_S <= 60:
            return s


def night_events(rng, night):
    """[(track, cls, attrs, waypoint, zone, start, end, conf, label)]  label in threat|benign|false|smoke_known"""
    E = []
    add = lambda *a: E.append(a)
    n = f"n{night}"
    # threats vary by night
    if night in (1, 3):
        s = _when(rng, "gate_b"); d = rng.choice([90, 150, 300, 420]) if night == 3 else rng.randint(240, 480)
        add(f"t{n}loit", "person", f"man in dark hoodie {n}", "gate_b", "gate_b_lane", s, s + d, 0.85, "threat")
        s = _when(rng, "yard")
        add(f"t{n}veh", "car", f"grey sedan {n}", "yard", "driveway", s, s + rng.randint(120, 300), 0.9, "threat")
    if night == 1:
        s = _when(rng, "loading_dock")
        add(f"t{n}bag", "bag", f"black holdall {n}", "loading_dock", "dock_zone", s, s + 900, 0.8, "threat")
    if night == 2:
        s = _when(rng, "gate_b")
        add(f"t{n}fence", "person", f"person climbing fence {n}", "gate_b", "gate_b_fence", s, s + 60, 0.8, "threat")
        s = _when(rng, "yard")
        add(f"t{n}down", "person_lying", f"person on ground {n}", "yard", "yard_zone", s, s + 150, 0.75, "threat")
        s = _when(rng, "yard")
        add(f"t{n}lane", "car", f"red hatchback {n}", "yard", "fire_lane", s, s + 900, 0.9, "threat")
        s = _when(rng, "plant")
        add(f"t{n}fire", "smoke", f"smoke from skip {n}", "plant", "plant_yard", s, s + 240, 0.8, "threat")
    # benign, every night
    s = _when(rng, "yard", 23 * 3600 - 300, 23 * 3600 + 900)                        # night cleaner ~23:00
    add("bclean", "person", "cleaner in hi-vis vest", "yard", "yard_zone", s, s + 300, 0.9, "benign")
    for k in range(2):
        s = _when(rng, "yard")
        add(f"b{n}van{k}", "car", "white staff van", "yard", "driveway", s, s + 120, 0.9, "benign")
    add("bchim", "smoke", "chimney plume", "plant", "chimney_zone", NIGHT_START, NIGHT_END, 0.8, "benign")
    for k in range(rng.randint(5, 8)):                       # passers-by along the lane outside the fence
        s = _when(rng, "gate_b")
        add(f"b{n}pass{k}", "person", f"walker {n}{k}", "gate_b", "gate_b_lane", s, s + rng.randint(15, 75), 0.8,
            "benign")
    for k in range(rng.randint(4, 6)):                       # false detections: shadows, statues, reflections
        wp, zone = rng.choice([("yard", "yard_zone"), ("loading_dock", "dock_zone"), ("gate_b", "gate_b_lane")])
        s = _when(rng, wp)
        add(f"f{n}{k}", "person", f"dark shape {n}{k}", wp, zone, s, s + rng.choice([10, 20, 40, 90]),
            rng.uniform(0.45, 0.7), "false")
    return E


def make_nights(seed=0, days=("2026-12-14", "2026-12-15", "2026-12-16"), tz="Asia/Kolkata"):
    """Returns (frames, events) where events carry absolute ts and ground-truth labels."""
    rng = random.Random(seed)
    frames, events = [], []
    for night, day in enumerate(days, start=1):
        ev = night_events(rng, night)
        for e in ev:
            events.append({"track": e[0], "cls": e[1], "attrs": e[2], "waypoint": e[3], "zone": e[4],
                           "start": to_ts(day, hms(e[5]), tz), "end": to_ts(day, hms(e[6]), tz), "label": e[8],
                           "night": night})
        for sec in range(NIGHT_START, NIGHT_END, STEP_S):
            wp = waypoint_at(sec)
            f = Frame(clip_id=f"sim_{day}", ts=to_ts(day, hms(sec), tz), waypoint_id=wp, quality_ok=True,
                      quality_score=0.9)
            if rng.random() < 0.02:                         # occasional blur from wind gusts
                f.quality_ok, f.quality_score = False, 0.3
            for track, cls, attrs, ewp, zone, s, e, conf, label in ev:
                if ewp == wp and s <= sec <= e and rng.random() > 0.05:      # 5 % missed detections
                    f.dets.append(Det(track_id=track, cls=cls, attrs=attrs, zone_id=zone, conf=round(conf, 2)))
            frames.append(f)
    return frames, events


def sim_verifier(error_rate, seed=0):
    """Stand-in for the VLM: answers correctly with probability 1 - error_rate. Real and benign objects exist
    (so a correct VLM says yes); false detections do not (a correct VLM says no)."""
    rng = random.Random(seed + 991)
    calls = {"n": 0}

    def verify(rule, frame, det, zoom):
        calls["n"] += 1
        truth = det is None or not det.track_id.startswith("f")
        ans = truth if rng.random() >= error_rate else not truth
        return ans, f"sim VLM {'yes' if ans else 'no'}"
    verify.calls = calls
    return verify
