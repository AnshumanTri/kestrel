import { useEffect, useState } from 'react'
import { get, post } from '../api.js'
import Thumb from '../components/Thumb.jsx'

export default function Incidents() {
  const [list, setList] = useState([])
  const [sel, setSel] = useState(null)
  const [d, setD] = useState(null)
  const [showInfo, setShowInfo] = useState(false)
  const [reason, setReason] = useState('')
  const [msg, setMsg] = useState('')
  const loadList = () => get(`/api/incidents?include_info=${showInfo}`).then(r => { setList(r); if (!sel && r.length) setSel(r.find(x => x.severity !== 'info')?.id ?? r[0].id) })
  useEffect(() => { loadList() }, [showInfo])
  const loadOne = () => sel && get(`/api/incidents/${sel}`).then(setD)
  useEffect(() => { setD(null); setMsg(''); loadOne() }, [sel])

  const decide = async (aid, approve) => { await post(`/api/actions/${aid}/decide`, { approve, by: 'operator' }); loadOne() }
  const feedback = async (verdict) => {
    const r = await post(`/api/incidents/${sel}/feedback`, { verdict, reason })
    setMsg(verdict === 'dismiss' ? `Dismissed. ${r.result ? 'Lesson stored: similar alerts at this zone and hour will be suppressed (safety rules excepted).' : ''}` : 'Confirmed.')
    setReason(''); loadOne(); loadList()
  }
  const pushed = list.filter(i => i.severity !== 'info').length

  return (<>
    <section className="page-head">
      <div className="rise"><h1 className="display">{pushed} incident{pushed !== 1 ? 's' : ''} needed <em>a person</em>.</h1>
        <p className="dek" style={{ marginTop: 12 }}>Checked by a vision model before reaching you. Dismissals teach the agent; safety rules stay locked.</p></div>
      <label className="label rise d1" style={{ display: 'flex', gap: 8, alignItems: 'center', cursor: 'pointer' }}>
        <input type="checkbox" checked={showInfo} onChange={e => setShowInfo(e.target.checked)} /> include notices (not pushed)</label>
    </section>
    <section className="inc-grid">
      <div className="panel rise d1">
        <div className="panel-head"><span className="h2">Queue</span><span className="label">{list.length} total</span></div>
        {list.map(i => (
          <button key={i.id} className={`inc-item ${i.id === sel ? 'on' : ''}`} onClick={() => setSel(i.id)}>
            <div style={{ display: 'flex', gap: 6 }}><span className={`chip ${i.severity === 'info' ? '' : 'v'}`}>{i.severity}</span><span className="chip">{i.status}</span><span className="chip">{i.opened}</span></div>
            <b>{i.summary}</b><span className="label">#{i.id} · {i.evidence_count} evidence frames{i.verified ? ' · verified' : ''}</span>
          </button>))}
      </div>
      {d && <div className="panel inc-detail rise d2">
        <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
          <span className={`chip ${d.severity === 'info' ? '' : 'v'}`}>{d.severity}</span><span className="chip">{d.category}</span><span className="chip">{d.status}</span>
          {d.verified ? <span className="chip ok">vision model: confirmed</span> : <span className="chip">not verified</span>}<span className="chip">opened {d.opened}</span><span className="chip">watch day {d.watch_day}</span></div>
        <h2 className="display">{d.summary}</h2>
        {d.xref?.length > 0 && <p className="dek">Same entity as {d.xref.map(x => `#${x.incident_id ?? x}`).join(', ')} earlier today.</p>}
        <div className="evidence">{d.evidence.map((f, n) => <Thumb key={f.id} frame={f} frameW={f.frame_w} hot={new Set([d.entity_id])} zoom={n === 0} tag={`${f.time} · frame ${f.id}${n === 0 ? ' · zoomed' : ''}`} />)}</div>
        <p className="label">{d.evidence_total} frames folded into this incident · {d.evidence.length} shown</p>
        <div className="cols2" style={{ marginTop: 22 }}>
          <div>
            <div className="h2" style={{ marginBottom: 8 }}>Why it fired</div>
            {d.rule_hits.slice(0, 6).map((h, n) => <div className="decision" key={n}><span className="chip">{h.rule_id}</span> <span className="chip">{h.verdict}</span>{h.reason && <q>{h.reason.replace(/^VLM (yes|no|unsure) \([\d.]+\): /, '')}</q>}</div>)}
          </div>
          <div>
            <div className="h2" style={{ marginBottom: 8 }}>What the drone did</div>
            {d.actions.map(a => <div className="action" key={a.id}><span><span className="mono">{a.kind.replaceAll('_', ' ')}</span> <span className="chip">{a.status.replace('_', ' ')}</span></span>
              {a.status === 'pending_approval' && <span style={{ display: 'flex', gap: 6 }}><button className="btn primary" onClick={() => decide(a.id, true)}>Approve<span className="ic">↗</span></button><button className="btn" onClick={() => decide(a.id, false)}>Reject<span className="ic">✕</span></button></span>}</div>)}
            <div className="h2" style={{ margin: '20px 0 8px' }}>Your verdict</div>
            <input className="input" placeholder="Reason (e.g. contractor's car, expected)" value={reason} onChange={e => setReason(e.target.value)} />
            <div style={{ display: 'flex', gap: 8, marginTop: 10 }}><button className="btn bone" onClick={() => feedback('confirm')}>Confirm real<span className="ic">✓</span></button><button className="btn" onClick={() => feedback('dismiss')}>Dismiss as false alarm<span className="ic">✕</span></button></div>
            {msg && <p className="note" style={{ marginTop: 10 }}>{msg}</p>}
            {d.feedback.map(f => <p className="note" key={f.id}>{f.verdict}: {f.reason || '—'}</p>)}
          </div>
        </div>
        <details style={{ marginTop: 24 }}><summary className="h2" style={{ cursor: 'pointer' }}>Agent trace</summary>
        {d.trace.map((x, n) => <div className="trace-row" key={n} style={{ padding: '7px 0' }}><span className="label">{new Date(x.ts * 1000).toLocaleTimeString('en-GB', { timeZone: 'Asia/Kolkata' })}</span><span className={`who ${x.role}`}>{x.role}</span><span className="what">{x.step} · {x.output_json?.slice(0, 160)}</span></div>)}</details>
      </div>}
    </section>
  </>)
}
