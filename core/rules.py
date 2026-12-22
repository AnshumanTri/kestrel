"""Rule and site schemas (pydantic). Rule Studio validates LLM-written rules with the same models."""
from typing import Literal
import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

Severity = Literal["info", "warning", "critical"]
SEV_RANK = {"info": 0, "warning": 1, "critical": 2}
DRONE_ACTIONS = {"hold", "orbit", "switch_to_thermal", "second_look", "return_to_dock"}
APPROVAL_ACTIONS = {"speaker_warning", "notify_guard", "escalate"}   # need an operator's Approve
Action = Literal["hold", "orbit", "switch_to_thermal", "second_look", "return_to_dock",
                 "speaker_warning", "notify_guard", "escalate"]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ZoneSel(Strict):
    sensitivity: list[Literal["public", "restricted", "perimeter"]] = []
    ids: list[str] = []


class When(Strict):
    classes: list[str] = []
    zones: ZoneSel | None = None
    schedule: Literal["after_hours", "business_hours", "always"] = "always"
    dwell_s_gte: float | None = None          # continuous presence in the zone (coverage-aware visit)
    visits_gte: int | None = None             # visits by this entity in the watch day
    count_gte: int | None = None              # entities of these classes in the zone, this frame
    allowlisted: bool | None = None           # False = only unknown entities
    absent_classes: list[str] = []            # e.g. no person near an unattended bag
    with_classes: list[str] = []              # e.g. a person on foot while a truck is in the same zone
    exclude_known_sources: bool = False       # e.g. chimney smoke
    unusual: bool = False                     # learned baseline: no such visit at this zone/hour on prior days
    battery_lt: float | None = None
    wind_gt: float | None = None
    waypoint_unseen_s_gte: float | None = None
    bad_quality_s_gte: float | None = None

    @property
    def is_system(self) -> bool:
        return any(v is not None for v in (self.battery_lt, self.wind_gt, self.waypoint_unseen_s_gte,
                                           self.bad_quality_s_gte))


class SecondLook(Strict):
    conf_lt: float | None = None
    quality_lt: float | None = None


class Verify(Strict):
    vlm: bool = False
    question: str | None = None
    second_look_if: SecondLook | None = None


class Group(Strict):
    by: list[Literal["entity", "zone", "category"]] = ["category", "zone"]
    window_min: float = 30


class Rule(Strict):
    id: str
    name: str
    category: Literal["perimeter", "behaviour", "vehicle", "safety", "learned", "system"]
    severity: Severity
    suppressible: bool                         # required: no default on purpose (safety floor)
    when: When
    verify: Verify = Field(default_factory=Verify)
    group: Group = Field(default_factory=Group)
    critical_if_dwell_s_gte: float | None = None
    recommend: list[Action] = []
    message: str = "{entity} {name} at {zone}, {time}"

    @model_validator(mode="after")
    def _check(self):
        if self.when.is_system and self.when.classes:
            raise ValueError("system rules (battery, wind, unseen waypoint, quality) take no classes")
        if not self.when.is_system and not self.when.classes:
            raise ValueError("object rules need at least one class")
        if self.category in ("safety",) and self.suppressible:
            raise ValueError("safety rules must be suppressible: false")
        return self


class Zone(Strict):
    id: str
    name: str
    sensitivity: Literal["public", "restricted", "perimeter"]
    polygon: list[list[float]] | None = None   # reference-frame pixels


class Waypoint(Strict):
    id: str
    name: str
    zones: list[Zone]


class KnownSource(Strict):
    zone: str
    cls: str


class Site(Strict):
    name: str
    timezone: str = "Asia/Kolkata"
    business_hours: list[str] = ["08:00", "20:00"]
    closed_days: list[Literal["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]] = []   # whole day counts as after hours
    waypoints: list[Waypoint]
    allowlist: list[str] = []                  # entity descriptions treated as known (e.g. staff vehicles)
    known_sources: list[KnownSource] = []
    patrol_waypoints: list[str] = []           # waypoints the 'not seen' rule watches

    def zone(self, zid):
        for w in self.waypoints:
            for z in w.zones:
                if z.id == zid:
                    return z
        return None


def load_rules(text: str) -> list[Rule]:
    return [Rule.model_validate(r) for r in yaml.safe_load(text)]


def load_site(text: str) -> Site:
    return Site.model_validate(yaml.safe_load(text))
