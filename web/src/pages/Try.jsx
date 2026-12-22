import { useEffect, useState } from 'react'
import { get, post, url } from '../api.js'

const SIM = `12:00:00 @yard bat=88 | truck#t1 "blue Ford F150" in driveway
00:01:00 @gate_b bat=61 | person#p1 "dark hoodie" in gate_b_lane
00:01:30 @gate_b | person#p1 "dark hoodie" in gate_b_lane
00:02:10 @gate_b | person#p1 "dark hoodie" in gate_b_lane
00:03:00 @gate_b | person#p1 "dark hoodie" in gate_b_lane`
export default function Try() {
  const [site, setSite] = useState(null)
  const [file, setFile] = useState(null), [wp, setWp] = useState('yard'), [zone, setZone] = useState(''), [day, setDay] = useState('2026-12-21'), [st, setSt] = useState('23:40:00')
  const [job, setJob] = useState(null), [err, setErr] = useState('')
  const [img, setImg] = useState(null), [ft, setFt] = useState('23:30'), [fr, setFr] = useState(null), [fbusy, setFbusy] = useState(false)
  const [sim, setSim] = useState(SIM), [simRes, setSimRes] = useState(null)
  const [lite, setLite] = useState(null)
  useEffect(() => { get('/api/site').then(setSite); get('/api/health').then(h => setLite(h.lite ? h.lite_note : null)).catch(() => {}) }, [])
  useEffect(() => { if (!job || ['done', 'error'].includes(job.status)) return; const id = setTimeout(() => get(`/api/upload/${job.id}`).then(setJob), 3000); return () => clearTimeout(id) }, [job])
  const zones = site?.waypoints.find(w => w.id === wp)?.zones || []
  const upload = async () => { setErr(''); const f = new FormData(); f.append('file', file); f.append('waypoint', wp); if (zone) f.append('zone', zone); f.append('day', day); f.append('start_time', st)
    try { setJob(await post('/api/upload', f, true)) } catch (e) { setErr(e.message) } }
  const tryFrame = async () => { setFbusy(true); setErr(''); const f = new FormData(); f.append('file', img); f.append('waypoint', wp); if (zone) f.append('zone', zone); f.append('time_hhmm', ft); f.append('day', day)
    try { setFr(await post('/api/try-frame', f, true)) } catch (e) { setErr(e.message) } finally { setFbusy(false) } }
  const runSim = async () => { setErr(''); try { setSimRes(await post('/api/simulate', { text: sim })) } catch (e) { setErr(e.message) } }
  const wpSelect = <div className="row2"><div className="field"><span className="label">waypoint</span><select className="input" value={wp} onChange={e => { setWp(e.target.value); setZone('') }}>{site?.waypoints.map(w => <option key={w.id} value={w.id}>{w.name}</option>)}</select></div>
    <div className="field"><span className="label">zone</span><select className="input" value={zone} onChange={e => setZone(e.target.value)}>{zones.map(z => <option key={z.id} value={z.id}>{z.name} ({z.sensitivity})</option>)}</select></div></div>
  return (<>
    <section className="page-head"><div className="rise"><h1 className="display">Bring <em>your own</em> footage.</h1>
      <p className="dek" style={{ marginTop: 12 }}>Run the agent on a new clip, a still, or typed text frames.</p></div></section>
    {err && <p className="err" style={{ marginBottom: 12 }}>{err}</p>}
    <section className="try-grid">
      <div className="panel try-card rise d1"><div className="h2">Upload a clip</div><p className="note">Up to 30 s, sampled at 0.5 fps. Takes a few minutes on the free CPU server.</p>
        {lite && <p className="lite-note"><b>Switched off on this free server.</b> {lite}</p>}
        <input type="file" accept="video/*" onChange={e => setFile(e.target.files[0])} className="input" />
        {wpSelect}
        <div className="row2"><div className="field"><span className="label">watch day</span><input className="input" value={day} onChange={e => setDay(e.target.value)} /></div><div className="field"><span className="label">start time</span><input className="input" value={st} onChange={e => setSt(e.target.value)} /></div></div>
        <div><button className="btn bone" disabled={!!lite || !file || (job && !['done', 'error'].includes(job.status))} onClick={upload}>Analyse clip<span className="ic">↗</span></button></div>
        {job && <div className="note">Job {job.id}: {job.status}{job.error ? ` — ${job.error}` : ''}</div>}
        {job?.status === 'done' && <><p style={{ fontFamily: 'var(--serif)', fontSize: 17 }}>{job.summary}</p>
          {job.incidents.map(i => <div key={i.id} style={{ display: 'grid', gridTemplateColumns: '110px 1fr', gap: 10, alignItems: 'center' }}>{i.image_url && <img src={url(i.image_url)} alt="" style={{ width: 110, borderRadius: 8 }} />}<span><span className={`chip ${i.severity === 'info' ? '' : 'v'}`}>{i.severity}</span> {i.summary}</span></div>)}
          {job.logs.slice(0, 8).map((l, n) => <div className="logline" key={n} style={{ padding: '2px 0' }}><span>·</span><span>{l}</span></div>)}</>}
      </div>
      <div className="panel try-card rise d2"><div className="h2">Try a single frame</div><p className="note">Detector + vision-model caption + the site's rules on one image.</p>
        {lite && <p className="lite-note"><b>Switched off on this free server.</b> {lite}</p>}
        <input type="file" accept="image/*" onChange={e => setImg(e.target.files[0])} className="input" />
        {wpSelect}
        <div className="field"><span className="label">time seen</span><input className="input" value={ft} onChange={e => setFt(e.target.value)} /></div>
        <div><button className="btn bone" disabled={!!lite || !img || fbusy} onClick={tryFrame}>{fbusy ? 'Looking…' : 'Analyse frame'}<span className="ic">↗</span></button></div>
        {fr && <><img src={url(fr.image_url)} alt="" style={{ width: '100%', borderRadius: 10 }} />
          <p style={{ fontFamily: 'var(--serif)', fontSize: 17 }}>{fr.caption?.caption}</p>
          <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>{fr.detections.map((d, n) => <span className="chip" key={n}>{d.cls} {d.conf}</span>)}</div>
          {fr.rule_hits.map((h, n) => <div className="note" key={n}>{h.rule_id}: {h.verdict} {h.reason || ''}</div>)}<p className="note">{fr.note}</p></>}
      </div>
      <div className="panel try-card rise d3"><div className="h2">Typed text frames</div><p className="note">The assignment's prototype input: one line per frame with time, waypoint and telemetry.</p>
        <textarea className="input" rows={9} value={sim} onChange={e => setSim(e.target.value)} aria-label="Text frames" />
        <div><button className="btn bone" onClick={runSim}>Run the agent<span className="ic">↗</span></button></div>
        {simRes && <>{simRes.alerts.map((a, n) => <div key={n} className="alert-row" style={{ padding: '8px 0' }}><span className="sev" /><div><b>{a.message}</b><span className="label">{a.type.replace('_', ' ')} · {a.severity}</span></div></div>)}
          {simRes.logs.map((l, n) => <div className="logline" key={n} style={{ padding: '2px 0' }}><span>log</span><span>{l}</span></div>)}</>}
      </div>
    </section>
  </>)
}
