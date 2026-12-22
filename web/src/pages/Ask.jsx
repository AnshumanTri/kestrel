import { useEffect, useRef, useState } from 'react'
import { get, post } from '../api.js'
import Thumb from '../components/Thumb.jsx'

const SUGGEST = ['What objects were in the video?', 'Show all truck events at the North dock.',
  "Why wasn't the person in the truck yard alerted?", 'What happened at the bus loop on Sunday?', 'Which vehicles were seen more than once?']
export default function Ask() {
  const [thread, setThread] = useState([]), [q, setQ] = useState(''), [busy, setBusy] = useState(false), [sums, setSums] = useState([])
  const end = useRef(null)
  useEffect(() => { get('/api/clips').then(cs => Promise.all(cs.map(c => get(`/api/clips/${c.id}/summary`).then(s => ({ ...c, s: s.summary })).catch(() => null)))).then(r => setSums(r.filter(Boolean))) }, [])
  useEffect(() => { end.current?.scrollIntoView({ behavior: 'smooth', block: 'end' }) }, [thread])
  const ask = async (text) => {
    if (!text.trim() || busy) return
    setBusy(true); setQ('')
    const history = thread.filter(m => m.a).map(m => [m.q, m.a.answer])
    setThread(t => [...t, { q: text }])
    try { const a = await post('/api/chat', { question: text, history }); setThread(t => t.map((m, i) => i === t.length - 1 ? { ...m, a } : m)) }
    catch (e) { setThread(t => t.map((m, i) => i === t.length - 1 ? { ...m, err: e.message } : m)) }
    finally { setBusy(false) }
  }
  return (<>
    <section className="page-head"><div className="rise"><h1 className="display">Ask about <em>anything</em> it saw.</h1>
      <p className="dek" style={{ marginTop: 12 }}>Answers come from the patrol database, with the frames to prove them.</p></div></section>
    <section className="ask-grid">
      <div className="panel rise d1" style={{ display: 'flex', flexDirection: 'column' }}>
        <div className="thread">
          {thread.length === 0 && <p className="dek">Try one of the questions on the right, or type your own.</p>}
          {thread.map((m, i) => <div key={i} style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
            <div className="msg-q">{m.q}</div>
            {!m.a && !m.err && <div className="msg-a"><p style={{ color: 'var(--bone-3)' }}>Looking through the footage…</p></div>}
            {m.err && <p className="err">{m.err}</p>}
            {m.a && <div className="msg-a"><p>{m.a.answer}</p>
              {m.a.frames?.length > 0 && <div className="cites">{m.a.frames.map(f => <Thumb key={f.id} frame={f} frameW={f.frame_w} tag={`${f.time} · #${f.id}`} />)}</div>}
              <div className="how"><span className="chip">{m.a.mode === 'agent' ? 'agent' : 'offline parser'}</span>{m.a.steps?.map((s, n) => <span className="chip" key={n}>{s.call.tool}</span>)}</div></div>}
          </div>)}
          <div ref={end} />
        </div>
        <form className="composer" onSubmit={e => { e.preventDefault(); ask(q) }}>
          <input className="input" value={q} onChange={e => setQ(e.target.value)} placeholder="What objects were in the video?" aria-label="Question" />
          <button className="btn primary" disabled={busy}>Ask<span className="ic">↗</span></button>
        </form>
      </div>
      <aside className="side rise d2">
        <div className="panel"><div className="panel-head"><span className="h2">Try asking</span></div>
          <div className="suggest">{SUGGEST.map(s => <button key={s} onClick={() => ask(s)}>{s}</button>)}</div></div>
        <div className="panel"><div className="panel-head"><span className="h2">One-line summaries</span><span className="label">per clip</span></div>
          {sums.map(c => <div className="summary-row" key={c.id}><b>{c.day_name} {c.start} · {c.waypoint_name}</b>{c.s}</div>)}</div>
      </aside>
    </section>
  </>)
}
