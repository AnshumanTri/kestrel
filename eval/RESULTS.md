# Kestrel evaluation results

Sections A-C are SIMULATED (synthetic frames, ground truth by construction, sim VLM with a set error rate). Section D is real footage. See eval/sim_scenarios.py.

## A. Ablations (simulated, 3 nights x seeds)

| config | threats caught | recall | pushed incidents | incident precision | notifications/night | VLM calls | median time-to-alert (s) | night-cleaner pushes (3 nights) |
|---|---|---|---|---|---|---|---|---|
| full | 9/9 | 1.0 | 16.4 | 0.634 | 5.46 | 33.4 | 32.0 | 1 |
| no_vlm | 9/9 | 1.0 | 28.6 | 0.364 | 9.54 | 0 | 12.0 | 1 |
| no_memory | 4/9 | 0.444 | 47.6 | 0.084 | 15.84 | 89.6 | 0.0 | 39.8 |
| no_feedback | 9/9 | 1.0 | 18.6 | 0.559 | 6.18 | 35.6 | 22.0 | 3 |
| naive per-detection | 9/9 | 1.0 | - | 0.05 (per push) | 1002.08 | 0 | - | - |

## B. Loitering dwell threshold (simulated)

| dwell (s) | loiterers caught | missed | passers-by flagged | precision | recall |
|---|---|---|---|---|---|
| 15 | 10 | 0 | 84 | 0.106 | 1.0 |
| 30 | 10 | 0 | 74 | 0.119 | 1.0 |
| 60 | 10 | 0 | 21 | 0.323 | 1.0 |
| 90 | 10 | 0 | 0 | 1.0 | 1.0 |
| 120 | 8 | 2 | 0 | 1.0 | 0.8 |
| 180 | 0 | 10 | 0 | 0.0 | 0.0 |

Real footage (MEVA bus loop, Sunday): vehicles counted as stopped at each threshold (watched ground truth: 2-3 stop for >= 80 s): 15s -> 6, 30s -> 4, 60s -> 4, 90s -> 2

## C. Sensitivity to VLM verification errors (simulated)

| VLM error rate | recall | incident precision | notifications/night |
|---|---|---|---|
| 0.0 | 1.0 | 0.667 | 5.2 |
| 0.1 | 1.0 | 0.634 | 5.46 |
| 0.2 | 1.0 | 0.584 | 5.92 |
| 0.3 | 0.956 | 0.551 | 5.94 |

## D. Real clips vs answer keys (written before rules/VLM ran)

9/9 clips pass; expected incidents found 2, missed 0, false pushes 0.

| clip | held out | pushed | result |
|---|---|---|---|
| yard_day | False | 0 | pass |
| depot_day | False | 0 | pass |
| plant_smoke | False | 0 | pass |
| north_works_day | False | 0 | pass |
| visitor_lot_night | False | 0 | pass |
| east_lot_night | True | 1 | pass |
| bus_loop_sunday | False | 1 | pass |
| bus_loop_mon_a | False | 0 | pass |
| bus_loop_mon_b | True | 0 | pass |

## E. Latency and cost

```
{
 "detector_ms_per_frame_1280px_cpu2": 1620,
 "vlm_caption_s": 2.44,
 "vlm_tokens_in_per_call": 1230,
 "vlm_tokens_out_per_call": 82,
 "vlm_probe_calls": 3
}
{
 "Kestrel (keyframe every 10 s + gated verify)": {
  "calls_per_hour": 366,
  "usd_per_hour": 0.2101,
  "usd_per_month_10h_nights": 63.03
 },
 "verify every detection frame at 1 fps (calculated, not run)": {
  "calls_per_hour": 3600,
  "usd_per_hour": 2.0664,
  "usd_per_month_10h_nights": 619.92
 },
 "caption every frame at 2 fps (calculated, not run)": {
  "calls_per_hour": 7200,
  "usd_per_hour": 4.1328,
  "usd_per_month_10h_nights": 1239.84
 }
}
```

## F. Detector on real thermal drone images (HIT-UAV test, IoU>=0.5)

COCO-trained RGB detector (RT-DETR r50), no thermal training. First 150 test images unless noted.

| setting | person recall | person precision | vehicle recall | vehicle precision | s/image (2 CPU) |
|---|---|---|---|---|---|
| t1_thr0.4 (150 imgs) | 0.025 | 0.444 | 0.227 | 0.759 | 0.668 |
| t1_thr0.3 (150 imgs) | 0.081 | 0.473 | 0.301 | 0.543 | 0.674 |
| t2_thr0.4 (150 imgs) | 0.065 | 0.336 | 0.275 | 0.624 | 3.316 |
| t2_thr0.3 (150 imgs) | 0.185 | 0.333 | 0.355 | 0.462 | 3.577 |
| full_579_t1_thr0.4 (579 imgs) | 0.044 | 0.625 | 0.154 | 0.794 | 1.257 |

Night top-down car park from 120 m (Pexels 5607784, hundreds of ~8 px cars): vehicles found per frame with n x n tiling: 1x1: [0, 0, 0] (0.72 s); 2x2: [0, 0, 0] (3.24 s); 3x3: [0, 0, 0] (6.68 s); 4x4: [0, 0, 0] (11.31 s)
