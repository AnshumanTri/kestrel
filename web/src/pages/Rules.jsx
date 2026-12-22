import { useEffect, useState } from 'react'
import { get, post, url } from '../api.js'

const EXAMPLE = 'Warn me if any car stays in the North dock truck court for more than 3 seconds, at any time of day'
const when = (w) => [w.classes?.join('/'), w.zones?.ids?.length ? `in ${w.zones.ids.join(', ')}` : w.zones?.sensitivity?.length ? `in ${w.zones.sensitivity.join('/')} zones` : '',
  w.schedule !== 'always' ? w.schedule.replace('_', ' ') : '', w.dwell_s_gte ? `≥ ${w.dwell_s_gte}s` : '', w.with_classes?.length ? `with ${w.with_classes.join('/')}` : '',
  w.battery_lt ? `battery < ${w.battery_lt}%` : '', w.wind_gt ? `wind > ${w.wind_gt}` : '', w.unusual ? 'unusual for this hour' : ''].filter(Boolean).join(' · ')
export default function Rules() {
  const [rules, setRules] = useState([]), [req, setReq] = useState(EXAMPLE), [yaml, setYaml] = useState(''), [ass, setAss] = useState([])
  const [bt, setBt] = useState(null), [err, setErr] = useState(''), [busy, setBusy] = useState(''), [ok, setOk] = useState('')
  const load = () => get('/api/rules').then(setRules)
  useEffect(() => { load() }, [])
  const act = async (kind, fn) => { setBusy(kind); setErr(''); setOk(''); try { await fn() } catch (e) { setErr(e.message) } finally { setBusy('') } }
  const draft = () => act('draft', async () => { setBt(null); const r = await post('/api/rules/draft', { request: req }); setYaml(r.yaml); setAss(r.assumptions || []); if (!r.valid) setErr(r.errors.join('; ')) })
  const backtest = () => act('bt', async () => setBt(await post('/api/rules/backtest', { yaml })))
  const enable = () => act('en', async () => { const r = await post('/api/rules/enable', { yaml }); setOk(`Enabled — ${r.rules} rules active. ${r.note}.`); load() })
  return (<>
    <section className="page-head"><div className="rise"><h1 className="display">Write a rule in <em>plain English</em>.</h1>
      <p className="dek" style={{ marginTop: 12 }}>Draft it, test it on past footage, then switch it on.</p></div></section>
    <section className="rules-grid">
      <div className="panel studio rise d1">
        <div className="h2">Rule studio</div>
        <textarea className="input" rows={3} value={req} onChange={e => setReq(e.target.value)} aria-label="Rule in plain English" style={{ fontFamily: 'var(--ui)', fontSize: 15 }} />
        <div><button className="btn bone" onClick={draft} disabled={busy === 'draft'}>{busy === 'draft' ? 'Drafting…' : 'Draft rule'}<span className="ic">↗</span></button></div>
        {yaml && <>
          <div className="label">Draft — edit if needed</div>
          <textarea className="input" rows={14} value={yaml} onChange={e => setYaml(e.target.value)} aria-label="Rule YAML" />
          {ass.length > 0 && <div className="note">Assumed: {ass.join(' · ')}</div>}
          <div style={{ display: 'flex', gap: 8 }}><button className="btn" onClick={backtest} disabled={!!busy}>{busy === 'bt' ? 'Replaying…' : 'Backtest on history'}<span className="ic">↺</span></button>
            <button className="btn primary" onClick={enable} disabled={!bt || !!busy}>Enable<span className="ic">✓</span></button></div>
        </>}
        {err && <p className="err">{err}</p>}{ok && <p className="note">{ok}</p>}
        {bt && <>
          <div className="bt-stats"><div><b>{bt.frames}</b><span className="label">frames replayed</span></div><div><b>{bt.hits}</b><span className="label">rule hits</span></div><div><b>{bt.pushes}</b><span className="label">would be pushed</span></div></div>
          <p className="note">VLM check not applied in backtest, so pushes are an upper bound — verification only removes alerts.</p>
          {bt.incidents.slice(0, 4).map(i => <div key={i.id} style={{ display: 'grid', gridTemplateColumns: '120px 1fr', gap: 12, alignItems: 'center' }}>
            {i.image_url && <img src={url(i.image_url)} alt="" style={{ width: 120, borderRadius: 8 }} />}<span><span className="chip">{i.severity}</span> <span style={{ fontSize: 13 }}>{i.summary}</span></span></div>)}
        </>}
      </div>
      <div className="panel rise d2">
        <div className="panel-head"><span className="h2">Active rules</span><span className="label">{rules.length}</span></div>
        {rules.map(r => <div className="rule-row" key={r.id}><div><b>{r.name}</b><small>{when(r.when)}</small></div>
          <div style={{ display: 'flex', gap: 6, alignItems: 'start' }}><span className={`chip ${r.severity === 'critical' ? 'v' : r.severity === 'warning' ? 'outline-v' : ''}`}>{r.severity}</span>{!r.suppressible && <span className="chip" title="cannot be silenced by dismissals">locked</span>}</div></div>)}
      </div>
    </section>
  </>)
}
