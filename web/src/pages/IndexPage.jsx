import { useEffect, useState } from 'react'
import { get } from '../api.js'
import Thumb from '../components/Thumb.jsx'

const EXAMPLES = ['truck', 'person', 'trailer', 'white car', 'smoke', 'chimney']
export default function IndexPage() {
  const [q, setQ] = useState('truck'), [t0, setT0] = useState(''), [t1, setT1] = useState(''), [day, setDay] = useState('2026-12-21')
  const [res, setRes] = useState(null), [err, setErr] = useState('')
  const run = (qq = q) => { setErr(''); const p = new URLSearchParams({ q: qq }); if (t0) { p.set('t0', t0); p.set('t1', t1 || t0); p.set('day', day) }
    get('/api/search?' + p).then(setRes).catch(e => setErr(e.message)) }
  useEffect(() => { run() }, [])
  return (<>
    <section className="page-head"><div className="rise"><h1 className="display">Every frame, <em>indexed</em>.</h1>
      <p className="dek" style={{ marginTop: 12 }}>Search the patrol by object, time or caption words.</p></div></section>
    <div className="panel rise d1" style={{ padding: 16 }}>
      <form className="searchbar" onSubmit={e => { e.preventDefault(); run() }}>
        <input className="input" value={q} onChange={e => setQ(e.target.value)} placeholder="show all truck events…" aria-label="Object or keyword" />
        <input className="input" value={t0} onChange={e => setT0(e.target.value)} placeholder="from 11:50" aria-label="From time" />
        <input className="input" value={t1} onChange={e => setT1(e.target.value)} placeholder="to 12:01" aria-label="To time" />
        <button className="btn bone" type="submit">Search<span className="ic">↗</span></button>
      </form>
      <div style={{ display: 'flex', gap: 6, marginTop: 12, flexWrap: 'wrap' }}>{EXAMPLES.map(x => <button key={x} className="chip" style={{ cursor: 'pointer', background: 'none' }} onClick={() => { setQ(x); run(x) }}>{x}</button>)}
        <span className="label" style={{ marginLeft: 'auto' }}>watch day <input className="input" style={{ width: 130, padding: '4px 8px', display: 'inline' }} value={day} onChange={e => setDay(e.target.value)} /></span></div>
    </div>
    {err && <p className="err" style={{ marginTop: 12 }}>{err}</p>}
    {res && <>
      <p className="label" style={{ marginTop: 18 }}>{res.frames_total} matching frames · {res.counts.by_object} object detections · {res.counts.keyword} log/caption hits{res.by_time ? ` · ${res.counts.by_time} detections in the time range` : ''}{res.frames_total > 48 ? ' · showing 48 spread across the patrol' : ''}</p>
      <div className="results">{res.frames.map(f => (
        <div key={f.id} className="rise"><Thumb frame={f} frameW={f.frame_w} />
          <div className="result-meta"><span>{f.time} · {f.clip_id.replaceAll('_', ' ')}</span><span>{f.matched.slice(0, 2).join(', ')}</span></div></div>))}</div>
      {res.keyword?.length > 0 && <div className="panel" style={{ marginTop: 22 }}><div className="panel-head"><span className="h2">Log and caption matches</span></div>
        {res.keyword.slice(0, 14).map((k, n) => <div className="logline" key={n}><span>{k.time}</span><span>{k.kind} · {k.text}</span></div>)}</div>}
    </>}
  </>)
}
