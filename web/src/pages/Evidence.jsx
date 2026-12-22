import { useEffect, useState } from 'react'
import { get } from '../api.js'
import Tilt from '../components/Tilt.jsx'

const LABEL = { full: 'Kestrel', no_vlm: 'Without the vision check', no_feedback: 'Without operator feedback', no_memory: 'Without memory' }
export default function Evidence() {
  const [e, setE] = useState(null)
  useEffect(() => { get('/api/eval').then(setE) }, [])
  if (!e) return <h1 className="display" style={{ padding: '30px 0' }}>Loading results…</h1>
  const R = e.eval_results, K = e.eval_keys, H = e.eval_hituav
  const ab = R.ablations, naive = ab.naive_per_detection.notifications_per_night.mean
  const full = ab.full
  const cost = Object.values(R.cost || {})
  const rows = [['naive', 'Alert on every detection', naive], ...['no_memory', 'no_vlm', 'no_feedback', 'full'].map(k => [k, LABEL[k], ab[k].notifications_per_night.mean])]
  return (<>
    <section className="page-head"><div className="rise"><h1 className="display">Measured, <em>not promised</em>.</h1>
      <p className="dek" style={{ marginTop: 12 }}>Real clips scored against answer keys written before tuning; rare events measured on simulated nights with known truth.</p></div></section>
    <section className="ev-hero">
      <Tilt className="panel stat rise d1"><span className="label">real footage</span><div className="bignum">{K.clips_passed}<small>/{K.clips_total}</small></div><p>clips behave exactly as the answer keys said — including the held-out ones. 0 false alerts.</p></Tilt>
      <Tilt className="panel stat hot rise d2"><span className="label">alerts per night</span><div className="bignum">{full.notifications_per_night.mean.toFixed(1)}<small> vs {Math.round(naive).toLocaleString('en')}</small></div><p>pushed to the operator, against alerting on every detection — with every threat still caught.</p></Tilt>
      <Tilt className="panel stat rise d3"><span className="label">threats caught · simulated</span><div className="bignum">{Math.round(full.recall * 100)}<small>%</small></div><p>{Math.round(full.incident_precision * 100)}% of pushed alerts were real. The vision check alone doubles that rate.</p></Tilt>
    </section>
    <section className="ev-row">
      <div className="panel rise d2" style={{ padding: '22px 24px' }}>
        <div className="h2" style={{ marginBottom: 14 }}>What each part of the agent is worth</div>
        {rows.map(([k, label, v]) => <div className={`hbar ${k === 'naive' ? 'v' : ''}`} key={k}><span>{label}</span>
          <div className="t"><i style={{ width: `${Math.max(2, Math.log10(1 + v) / Math.log10(1 + naive) * 100)}%`, ...(k === 'full' ? { background: 'var(--ok)' } : {}) }} /></div><b>{v >= 100 ? Math.round(v).toLocaleString('en') : v.toFixed(1)}</b></div>)}
        <p className="note" style={{ marginTop: 10 }}>alerts per night · simulated 3-night patrols × 5 seeds · log scale</p>
      </div>
      <div className="panel rise d3" style={{ padding: '22px 24px' }}>
        <div className="h2" style={{ marginBottom: 6 }}>Known limits</div>
        <div className="limit"><b>{Math.round(H['full_579_t1_thr0.4'].person.recall * 100)}%</b><span>of people found in thermal night images — a colour-trained detector needs thermal training.</span></div>
        <div className="limit"><b>0</b><span>cars found in a 120 m top-down night car park; tiny objects need an aerial detector.</span></div>
        {cost[0] && <div className="limit"><b style={{ color: 'var(--bone)' }}>${Math.round(cost[0].usd_per_month_10h_nights)}</b><span>model cost per drone per month (10 h nights), vs ${Math.round(cost[1].usd_per_month_10h_nights)} checking every frame.</span></div>}
      </div>
    </section>
  </>)
}
