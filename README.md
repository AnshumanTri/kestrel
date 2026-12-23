# Kestrel: drone security analyst agent

Kestrel watches a security drone's video and telemetry, remembers every person and vehicle it sees, and
tells the operator only about the few moments that need a person. Every frame is indexed and searchable,
and you can ask it questions in plain English.

**Live demo:** https://kestrel-q0fs.onrender.com · built for the FlytBase Agentic AI Engineer assignment.

> The demo runs on Render's free plan (512 MB). The first visit after it has been idle takes about a minute to
> wake up. Clip upload and Try-a-frame are switched off there, because the vision models need about 2 GB; run the
> full build locally (below) to use them.

![Live watch](docs/img/live-watch.jpg)

---

## What it does

| Assignment requirement | Where it is in Kestrel |
|---|---|
| Process simulated drone telemetry and video frames | Real drone footage (10 clips) plus simulated DJI-style `.SRT` telemetry, parsed through the same reader a real DJI file would use (`core/telemetry.py`). Text frames such as `00:01:00 @gate_b \| person#p1 "dark hoodie" in gate_b_lane` go through the same agent (`sim/text_sim.py`, *Try it → Typed text frames*). |
| Identify objects and events, log them with context | Detector + tracker + zones + colour attributes + entity memory. Log lines look like **"Blue Ford F150 spotted at Driveway, 12:00."** |
| Security and safety alerts from rules you define | 16 YAML rules (`rules/site_rules.yaml`): after-hours presence, fence crossing, loitering, unknown vehicle, blocked gate or fire lane, smoke/fire, unattended object, person down, a learned baseline, warehouse safety rules, and drone-health rules. Example alert: **"Person (dark hoodie) loitering at Gate B lane, 00:02"**. |
| Frame-by-frame index, queryable by time or object | SQLite tables + FTS5. *Frame index* page and `GET /api/search?q=truck` answer **"show all truck events"**; `t0`/`t1` query by time. |
| Feature spec | [`docs/SPEC.md`](docs/SPEC.md) |
| Architecture | [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) (pipeline, storage, alerting, scaling) |
| AI-generated component | Rule Studio: Gemini writes alert rules from plain English, validated and backtested on history. Gemini also verifies every alert and captions keyframes. |
| Tests | 31 pytest cases (`tests/`), e.g. `test_vehicle_logged_and_repeat_visit_counted`, `test_midnight_loitering_one_incident_and_escalation`, `test_truck_at_noon_logged_without_alert`, plus `scripts/e2e_check.py` (40 live API checks). |
| Bonus: dashboard | React dashboard: Live watch, Incidents, Frame index, Ask, Rule studio, Try it, Evidence. |
| Bonus: video summary | A one-sentence AI summary under each clip's heading, and all summaries on the *Ask* page. |
| Bonus: follow-up questions | *Ask* page: a tool-using agent (read-only SQL, search, rule hits, incidents) that cites the frames it used. |

## How it works

```
drone video + SRT telemetry
      │
  WATCHER (read-only)    quality → detector → tracker (camera motion removed) → zones → captions
      │
  ANALYST (decides)      entity memory · coverage-aware visits · rules · vision check · incidents
      │
  DISPATCHER (acts)      hold / orbit at once · speaker / guard / escalate need operator approval
      │
  SQLite index ── FastAPI + WebSocket ── React dashboard
```

- **Alerts only when they matter.** A rule match must also pass context checks: schedule, zone sensitivity,
  allow-list, dwell time, the learned baseline and past dismissals. A vision model then checks the frame, and one
  situation stays one incident.
- **Safety floor.** Dismissals teach the agent (stored per rule, zone, entity or class, hour ±1), but rules marked
  `suppressible: false`, such as fire, fence crossing or person down, can never be silenced.
- **Coverage-aware memory.** A visit ends only when a clear view shows the object gone, so a skipped patrol or a
  blurry frame doesn't reset how long someone has been loitering.
- **Site map.** For top-down footage the frames are stitched into a ground map (SIFT + RANSAC, ground straightening,
  median background), and the live view fills it in frame by frame. Oblique clips are refused by a health check.

<p><img src="docs/img/sitemap-dock.jpg" width="49%"> <img src="docs/img/sitemap-yard.jpg" width="40%"></p>

## Screens

| | |
|---|---|
| ![Incidents](docs/img/incidents.jpg) Incidents: evidence zoomed onto the object, vision model's reason, approvals, operator verdict | ![Frame index](docs/img/frame-index.jpg) Frame index: search by object, time or caption words |
| ![Ask](docs/img/ask.jpg) Ask: follow-up questions answered from the database, with cited frames | ![Rule studio](docs/img/rule-studio.jpg) Rule studio: plain English → validated rule → backtest |
| ![Try it](docs/img/try-it.jpg) Try it: upload a clip, a single frame, or typed text frames | ![Evidence](docs/img/evidence.jpg) Evidence: measured results and known limits |

## Results

| | |
|---|---|
| Real clips vs answer keys written before tuning | **9 / 9 pass**, 2 held out, 0 false alerts |
| Alerts per night (simulated, 5 seeds) | **5.5** vs 1,002 when every detection raises an alert |
| Threats caught (simulated) | **100%**; 63% of pushed alerts real (36% without the vision check) |
| Detector on real thermal images (HIT-UAV) | 4% of people found: thermal needs its own model |
| Cost | ~366 model calls per patrol hour ≈ $63/month per drone (10 h nights) |

Full tables (ablations, dwell sweep, vision-model error sensitivity, latency): [`eval/RESULTS.md`](eval/RESULTS.md).
The simulated results are labelled as simulated everywhere.

## Run it locally

```bash
pip install -r requirements.txt
python -m pytest -q                         # 31 tests
uvicorn backend.app:app --port 8000         # open http://localhost:8000
```
For the live model features (chat, Rule Studio drafting, upload, Try-a-Frame), put keys in `.env`:
```
GEMINI_API_KEY=...
GROQ_API_KEY=...        # fallback
```
Without keys, everything precomputed still works and chat falls back to a rule-based parser.

Frontend development: `cd web && npm install && npm run dev` (Vite on :5173, proxied to :8000).
Full live check against a running server: `python scripts/e2e_check.py`.

### Rebuild from video
```bash
python -m perception.run --only dock_north       # detector + tracker + zones -> data/perception/
python -m perception.sitemap dock_north yard_day  # ground maps for top-down clips
python scripts/web_video.py                       # web MP4s, same timeline as perception
python scripts/precompute.py                      # telemetry, captions, verification, analyst -> data/patrolmind.db
python eval/check_keys.py && python eval/evaluate.py --price-in 0.30 --price-out 2.50
```

## Project layout
| Path | Role |
|---|---|
| `core/` | db schema, telemetry (SRT), rules + validator, watcher types, memory, incidents, dispatcher, analyst, agent, rule studio, search, VLM client |
| `perception/` | RT-DETR detector, Gemini detector for top-down footage, tracker, CLIP, site map, ingest |
| `backend/app.py` | FastAPI: REST, WebSocket replay, approvals, feedback, chat, Rule Studio, upload, Try-a-Frame, text simulator, rate limits |
| `web/` | React + Vite dashboard (built into `web/dist`, served by the API) |
| `rules/`, `sim/` | site rules, site definitions, text simulator |
| `eval/` | answer keys, simulator with ground truth, evaluation scripts, results |
| `docs/` | feature spec, architecture, screenshots |
| `data/` | precomputed patrol (database, frames, maps, web video, model cache) |

## Deployment
- **Live (Render free plan):** `Dockerfile.render` builds a slim image from `requirements-lite.txt` with no torch,
  and sets `KESTREL_LITE=1`. This serves the precomputed patrol: dashboard, video, frame index, Ask, Rule Studio,
  text-frame simulator and Evidence. Clip upload and Try-a-frame return a note instead. Peak memory is about 95 MB.
  Render redeploys on every push to `main`. `GEMINI_API_KEY` and `GROQ_API_KEY` are Render environment variables.
- **Full build:** `Dockerfile` (port 7860) includes torch, RT-DETR and CLIP, so upload and Try-a-frame work. It
  needs about 2 GB of memory. `.github/workflows/deploy-hf.yml` can push it to a Hugging Face Space, but new free
  Hugging Face accounts currently have a CPU quota of 0, so that Space does not start.

## Data, models and licences
- Footage: Mixkit 30453 "Trailers parked outside a warehouse" (Mixkit free licence), Pexels 13450403, 20654633,
  12638395, 14566096, 5607784, 12374854 (Pexels licence), and MEVA KF1 UAV clips (Kitware/IARPA, CC BY 4.0). No
  AI-generated images or video.
- HIT-UAV thermal dataset (CC0) for measuring the detector.
- Models: RT-DETR `PekingU/rtdetr_r50vd` (Apache-2.0), OpenCLIP ViT-B-32 `laion2b_s34b_b79k` (MIT), Gemini API
  (3.5 Flash-Lite, 3.8 Flash), Groq Qwen 3.8 (fallback).
- Patrol route, mission times and telemetry are simulated and labelled as such.

Built with help from Claude (Anthropic) under the author's direction; decisions and AI usage are recorded in the
project log.
