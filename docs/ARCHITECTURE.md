# Kestrel: architecture

```mermaid
flowchart LR
  subgraph Drone["Drone patrol (simulated)"]
    V[Video frames] --- T[SRT telemetry<br/>time · GPS · alt · gimbal · battery · wind · waypoint]
  end
  subgraph Watcher["Watcher · read-only"]
    Q[Quality check<br/>blur · brightness · contrast]
    D[Detector<br/>RT-DETR, or Gemini for top-down]
    K[Tracker in reference-frame coords<br/>SIFT homography]
    C[Keyframe caption<br/>Gemini, checked by CLIP]
  end
  subgraph Analyst["Analyst · decides"]
    M[Entity memory<br/>re-ID, visits, dwell, changes]
    R[Rule engine<br/>16 YAML rules, safety floor]
    VF[Vision check<br/>+ second look]
    I[Incidents<br/>fold · escalate · cross-reference]
  end
  subgraph Dispatcher["Dispatcher · acts"]
    A1[Drone actions<br/>hold · orbit · second look]
    A2[Needs approval<br/>speaker · guard · escalate]
  end
  DB[(SQLite<br/>frames · detections · entities · visits<br/>rule_hits · incidents · actions · trace<br/>FTS5 search · VLM cache)]
  UI[Dashboard + API<br/>React · FastAPI · WebSocket]
  V --> Q --> D --> K --> M
  T --> M
  C --> DB
  M --> R --> VF --> I --> A1 & A2
  Watcher & Analyst & Dispatcher --> DB --> UI
  UI -- approve / dismiss / new rule --> Analyst
```

## Data pipeline
1. **Ingest.** Frames are sampled at 1-2 fps. Telemetry is written as a DJI-style `.SRT` file and parsed back with the
   same reader a real DJI file would use, so the real-drone path is the tested path.
2. **Watcher** (cannot change anything): quality check, object detection, tracking with camera motion removed,
   zone lookup (point in polygon on the waypoint's reference frame), colour attributes, and a vision-model caption on a
   keyframe every 10 s, kept only if CLIP agrees it matches the image better than captions of other scenes.
3. **Analyst:** resolves each track to a remembered entity. Visits close only when a clean view of the waypoint no
   longer shows the entity for at least 120 s, so skipped patrols and blurry frames don't reset dwell time. It then
   evaluates the rules. A match is checked by the vision model (a red box on the full frame plus a zoomed crop) and
   folded into an existing incident, or opens a new one.
4. **Dispatcher:** starts safe drone actions at once and queues anything that reaches people for operator approval.

## Storage
One SQLite database: plain tables for the frame index, FTS5 for keyword search, and CLIP vectors stored as blobs.
Every model call is cached by a hash of its prompt and image, so replays, ablations and the demo cost nothing and
always give the same result.

## Alerting
Three tiers: **log** (every sighting) → **notice** (info, not pushed) → **warning / critical** (pushed).
Critical alerts are pushed immediately with a "verifying" badge, then confirmed or withdrawn. Every rule declares
`suppressible`. Safety rules must declare `false`, and the validator enforces this. A dismissal stores a lesson
(rule, zone, entity or class, hour ±1) that only silences suppressible rules inside that window.

## How it would scale
- **Model calls are the cost.** Gating keeps it to about 366 calls per patrol hour (one keyframe every 10 s, plus
  verifications), which is about $63 a month per drone for 10-hour nights at Gemini 3.5 Flash-Lite list price. Checking
  every frame at 1 fps would be about $620 a month.
- **Per-drone work is independent:** one Watcher/Analyst process per drone, with incidents, memory and the index
  sharded by site. SQLite → Postgres, with pgvector for embeddings and a queue (Redis or NATS) between Watcher and
  Analyst.
- **Detection runs at the edge** (on the dock or the drone's companion computer). Only crops and keyframes go to
  the vision model.
- **Known gaps:** thermal footage needs a thermal-trained detector (4% of people found on HIT-UAV with the colour
  model), and tiny top-down objects need an aerial-trained detector.

## How AI was used
The design came out of research and iteration with Claude (Anthropic), which also wrote most of the code and tests
under the candidate's direction, with every decision logged. Gemini runs inside the product: keyframe captions,
alert verification, open-vocabulary detection for top-down footage, Rule Studio drafting and the Q&A agent.
Groq (Qwen 3.8 vision) is the fallback.
