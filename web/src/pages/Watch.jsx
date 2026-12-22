import { useEffect, useMemo, useRef, useState } from 'react'
import { get, post, url } from '../api.js'
import { drawBoxes } from '../components/Boxes.js'
import SiteMap from '../components/SiteMap.jsx'
import Thumb from '../components/Thumb.jsx'
import Tilt from '../components/Tilt.jsx'

const lastIdx = (arr, t) => { let i = -1; for (let k = 0; k < arr.length; k++) { if (arr[k].t <= t + 1e-6) i = k; else break } return i }

function interpDets(frames, t) {
  const k = lastIdx(frames, t)
  if (k < 0) return []
  const a = frames[k], b = frames[k + 1]
  if (!b || b.t - a.t > 3) return a.dets
  const al = (t - a.t) / (b.t - a.t)
  const nb = Object.fromEntries(b.dets.map(d => [d.entity, d]))
  return a.dets.map(d => {
    const e = nb[d.entity]
    if (!e || !d.bbox || !e.bbox) return d
    return { ...d, bbox: d.bbox.map((v, i) => v + (e.bbox[i] - v) * al) }
  })
}

export default function Watch() {
  const [clips, setClips] = useState([])
  const [cid, setCid] = useState(null)
  const [tl, setTl] = useState(null)
  const [summary, setSummary] = useState('')
  const [t, setT] = useState(0)
  const [playing, setPlaying] = useState(true)
  const [speed, setSpeed] = useState(1)
  const [busy, setBusy] = useState(null)
  const vid = useRef(null), cv = useRef(null)

  useEffect(() => { get('/api/clips').then(c => { setClips(c); setCid((c.find(x => x.id === 'dock_north') || c[0])?.id) }) }, [])
  const load = (id) => get(`/api/clips/${id}/timeline`).then(setTl)
  useEffect(() => {
    if (!cid) return
    setTl(null); setSummary(''); setT(0)
    load(cid)
    get(`/api/clips/${cid}/summary`).then(r => setSummary(r.summary)).catch(() => {})
  }, [cid])

  useEffect(() => {                                   // video clock -> UI clock
    let raf
    const tick = () => { if (vid.current) setT(vid.current.currentTime); raf = requestAnimationFrame(tick) }
    raf = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(raf)
  }, [tl])
  useEffect(() => { if (vid.current) vid.current.playbackRate = speed }, [speed, tl])

  const hotEntities = useMemo(() => new Set((tl?.rule_hits || []).filter(h => h.incident_id && h.t <= t + 0.01 &&
    ['confirmed', 'second_look'].includes(h.verdict)).map(h => h.entity_id)), [tl, t])
  const dets = useMemo(() => tl ? interpDets(tl.frames, t) : [], [tl, t])
  useEffect(() => { if (cv.current && tl) drawBoxes(cv.current, dets, tl.frame_w, { hot: hotEntities }) }, [dets, tl, hotEntities])

  if (!tl) return <div className="watch-head"><h1 className="display">Loading the patrol…</h1></div>
  const clip = clips.find(c => c.id === cid) || {}
  const dur = tl.frames.length ? tl.frames[tl.frames.length - 1].t + 0.5 : 1
  const k = lastIdx(tl.frames, t), fr = tl.frames[Math.max(0, k)]
  const tel = tl.telemetry[Math.max(0, lastIdx(tl.telemetry, t))] || {}
  const incs = tl.incidents.filter(i => i.t <= t + 0.01 && i.severity !== 'info')
  const notices = tl.incidents.filter(i => i.t <= t + 0.01 && i.severity === 'info')
  const rejected = tl.rule_hits.filter(h => h.t <= t + 0.01 && h.verdict === 'rejected' && !/cooldown/.test(h.reason || '')).length
  const flash = tl.incidents.find(i => i.severity !== 'info' && t >= i.t && t - i.t < 4)
  const logs = tl.logs.filter(l => l.t <= t + 0.01)
  const uniq = []; for (const l of logs.slice().reverse()) { if (!uniq.find(u => u.text === l.text)) uniq.push(l); if (uniq.length >= 8) break }
  const counts = dets.reduce((m, d) => (m[d.cls] = (m[d.cls] || 0) + 1, m), {})
  const clock = (sec) => { const d = new Date((tl.start_ts + sec) * 1000); return d.toLocaleTimeString('en-GB', { timeZone: 'Asia/Kolkata', hour12: false }) }
  const seek = (e) => { const r = e.currentTarget.getBoundingClientRect(); vid.current.currentTime = ((e.clientX - r.left) / r.width) * dur }
  const decide = async (aid, approve) => { setBusy(aid); try { await post(`/api/actions/${aid}/decide`, { approve, by: 'operator' }); await load(cid) } finally { setBusy(null) } }
  const toggle = () => { const v = vid.current; v.paused ? v.play() : v.pause(); setPlaying(!v.paused) }

  return (<>
    <section className="watch-hero">
      <div className="hero-meta rise">
        <span className={`pill ${incs.length ? 'hot' : ''}`}>{incs.length ? <><span className="pulse" />live alert</> : <><span className="okdot" />all clear</>}</span>
        <span>{clip.day_name} {tl.watch_day} · {tl.start} · {tl.detector}</span>
      </div>
      <h1 className="hero-title rise">{incs.length ? <>{['', 'One thing needs', 'Two things need', 'Three things need'][incs.length] || `${incs.length} things need`} you at {clip.waypoint_name}<em>.</em></> : <>Nothing at {clip.waypoint_name} needs <em>you</em>.</>}</h1>
      <p className="hero-sum rise d1">{summary || ' '}</p>
      <div className="route rise d1" aria-label="Patrol route">
        {clips.map(c => (
          <button key={c.id} className={`stop ${c.id === cid ? 'on' : ''} ${c.pushed ? 'alert' : ''}`} onClick={() => setCid(c.id)} title={`${c.waypoint_name} · ${tl.source}`}>
            <img src={url(c.ref_image_url)} alt="" /><span>{c.pushed ? '● ' : ''}{c.day_name} {c.start} · {c.waypoint_name}</span>
          </button>))}
      </div>
    </section>

    <section className="watch-grid">
      <div className="rise d1">
        <div className={`stage ${incs.length ? 'alerting' : ''}`}>
          <video ref={vid} key={tl.video_url} src={url(tl.video_url)} autoPlay muted loop playsInline onPlay={() => setPlaying(true)} onPause={() => setPlaying(false)} />
          <canvas ref={cv} />
          <div className="sweep" /><div className="frame-corners"><i /><i /><i /><i /></div>
          <div className="hud">
            <span className="chip">● replay {speed}×</span>
            <span className="chip">{clock(t)}</span>
            <span className="chip">detector · {tl.detector}</span>
            {!fr?.quality_ok && <span className="chip outline-v">poor image quality</span>}
          </div>
          {flash && <div className="incident-flash">{flash.summary}<small>{flash.verified ? 'verified by vision model' : 'verifying'} · drone holding position</small></div>}
        </div>
        <div className="transport">
          <button className="play" onClick={toggle} aria-label={playing ? 'Pause' : 'Play'}>{playing ? '❚❚' : '▶'}</button>
          <div className="scrub" onClick={seek} role="slider" aria-valuemin={0} aria-valuemax={dur} aria-valuenow={t}>
            <div className="density">{tl.frames.map(f => <i key={f.id} style={{ height: `${Math.min(100, f.dets.length * 6)}%` }} />)}</div>
            <div className="track" /><div className="fill" style={{ width: `${(t / dur) * 100}%` }} />
            {tl.incidents.filter(i => i.severity !== 'info').map(i => <div key={i.id} className="tick v" style={{ left: `${(i.t / dur) * 100}%` }} title={i.summary} />)}
          </div>
          <div className="speed">{[0.5, 1, 2].map(s => <button key={s} className={s === speed ? 'on' : ''} onClick={() => setSpeed(s)}>{s}×</button>)}</div>
        </div>
        <div className="telemetry">
          <div><small>site time</small>{clock(t)}</div>
          <div><small>GPS</small>{tel.lat != null ? `${tel.lat.toFixed(4)}, ${tel.lon.toFixed(4)}` : '—'}</div>
          <div><small>altitude · gimbal</small>{tel.rel_alt != null ? `${tel.rel_alt} m · ${tel.gimbal_pitch}°` : '—'}</div>
          <div><small>battery</small>{tel.battery != null ? `${tel.battery}%` : '—'}</div>
          <div><small>in view</small>{Object.entries(counts).map(([c, n]) => `${n} ${c}`).join(' · ') || 'nothing'}</div>
        </div>
        <div className="panel logs" style={{ marginTop: 18 }}>
          <div className="panel-head"><span className="h2">Log</span><span className="label">{logs.length} lines</span></div>
          {uniq.slice(0, 4).map(l => <div key={l.t + l.text} className={`logline ${/alert|known source/.test(l.text) ? 'v' : ''}`}><span>{clock(l.t).slice(0, 5)}</span><span>{l.text}</span></div>)}
        </div>
      </div>

      <aside className="side rise d2">
        <div className={`panel ${incs.length ? 'hot' : ''}`}>
          <div className="att-head"><span className="h2">{incs.length ? <><span className="pulse" />Needs attention</> : 'Needs attention'}</span><span className="label">{incs.length ? `${incs.length} open` : 'all clear'}</span></div>
          {incs.length === 0 && <div className="allclear"><span className="ring">✓</span><span className="why">Nothing here needs a person{notices.length ? ` — ${notices.length} notice${notices.length > 1 ? 's' : ''} logged` : ''}. {rejected ? `${rejected} hit${rejected > 1 ? 's were' : ' was'} withdrawn by the vision check.` : ''}</span></div>}
          {incs.map(i => { const hit = tl.rule_hits.find(h => h.incident_id === i.id && h.verdict === 'confirmed') || tl.rule_hits.find(h => h.incident_id === i.id)
            const ev = hit && tl.frames.find(f => f.t >= hit.t - 0.01 && f.dets.some(d => d.entity === hit.entity_id))
            return (
            <Tilt className="att-card" key={i.id} max={3}>
              {ev && <Thumb frame={ev} frameW={tl.frame_w} hot={new Set([hit.entity_id])} zoom />}
              <b>{i.summary}</b>
              {hit?.reason && <span className="why">“{hit.reason.replace(/^VLM (yes|no|unsure) \([\d.]+\): /, '')}”</span>}
              <div className="meta" style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}><span className="chip v">{i.severity}</span>{i.verified ? <span className="chip ok">vision verified</span> : <span className="chip">verifying</span>}
                {i.actions.filter(a => a.status === 'done').map(a => <span className="chip" key={a.id}>{a.kind.replace('_', ' ')} ✓</span>)}
                {i.actions.filter(a => ['approved', 'rejected'].includes(a.status)).map(a => <span className="chip" key={a.id}>{a.kind.replace('_', ' ')} {a.status}</span>)}</div>
              {i.actions.filter(a => a.status === 'pending_approval').map(a => (
                <div className="acts" key={a.id}>
                  <button className="btn primary" disabled={busy === a.id} onClick={() => decide(a.id, true)}>Approve {a.kind.replace('_', ' ')}<span className="ic">↗</span></button>
                  <button className="btn" disabled={busy === a.id} onClick={() => decide(a.id, false)}>Reject<span className="ic">✕</span></button>
                </div>))}
            </Tilt>) })}
        </div>
        <div className="panel mapcard">
          <div className="panel-head"><span className="h2">Site map</span><span className="label">{tl.map ? `${tl.map.frames.filter(f => f.t <= t).length}/${tl.map.frames.length} frames mapped` : 'camera view'}</span></div>
          {tl.map ? <div className="mapwrap"><div className="tilt"><SiteMap map={tl.map} t={t} hot={hotEntities} box={[340, 240]} /></div></div>
            : <div className="nomap"><img src={url(clip.ref_image_url)} alt="" /><span className="note">Oblique footage — maps are built only from near top-down video.</span></div>}
        </div>
      </aside>
    </section>

  </>)
}
