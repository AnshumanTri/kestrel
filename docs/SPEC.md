# Kestrel: feature spec

## The problem
A docked drone patrolling a warehouse or industrial site records hours of video every day. The owner doesn't
want to watch any of it. They want to hear about the few minutes that need a person, and they want to be able
to ask questions about the rest later.

## Value to a property owner
- **Fewer, better alerts.** On the simulated nights, Kestrel pushed about **5.5 alerts a night**, against about 1,000 if
  every detection raised an alert, and it still caught every scripted threat. Each alert has already been checked by
  a vision model, and the drone has already started the safe actions (hold position, orbit).
- **Context, not just boxes.** Every person and vehicle is remembered across the patrol: when it came, how long it
  stayed, and whether it came back. Rules can therefore use dwell time, repeat visits, schedules, zones, allow-lists
  and the site's normal pattern.
- **Searchable history.** Every frame is indexed by time, object, zone and caption, so "show all truck events"
  or "what happened at the bus loop on Sunday?" returns frames as evidence.
- **The owner stays in control.** Talking to people (speaker, guard, escalation) needs the operator's approval.
  Dismissing a false alarm teaches the agent, but safety rules can never be silenced.

## Key requirements
1. **Alert only on what needs attention.** A rule match alone is not enough. An alert needs context (schedule, zone
   sensitivity, allow-list, dwell, learned baseline, past dismissals) and a vision-model check. One situation gives one
   incident, which later evidence updates or escalates.
   *Check:* the 9 real clips match answer keys written before tuning (0 false alerts). The ablation table shows
   what each part contributes.
2. **Log and index every frame with context.** Each detection is stored with its timestamp, waypoint, zone, entity id,
   colour attributes and frame image, and can be queried by time, by object and by keyword.
   *Check:* `test_queries_by_time_object_and_keyword` and the `/api/search` endpoint.
3. **Explain every decision.** Each alert shows its rule, the vision model's reason, the evidence frames and the
   actions taken. Watcher → Analyst → Dispatcher handoffs are written to an agent trace.
   *Check:* the Incidents page and `agent_trace`.

## Out of scope for the prototype
Live drone control, a real dock and RTSP streams, multi-site tenancy, and user accounts. Telemetry is simulated
(DJI-style SRT), and so are the patrol route and mission times. The video is real public footage.
