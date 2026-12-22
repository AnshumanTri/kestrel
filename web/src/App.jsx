import { useEffect, useState } from 'react'
import { NavLink, Route, Routes } from 'react-router-dom'
import Backdrop from './components/Backdrop.jsx'
import Watch from './pages/Watch.jsx'
import Incidents from './pages/Incidents.jsx'
import IndexPage from './pages/IndexPage.jsx'
import Ask from './pages/Ask.jsx'
import Rules from './pages/Rules.jsx'
import Try from './pages/Try.jsx'
import Evidence from './pages/Evidence.jsx'
import { get } from './api.js'

export default function App() {
  const [open, setOpen] = useState(null)
  const [health, setHealth] = useState(null)
  useEffect(() => {
    const load = () => { get('/api/incidents?status=open&include_info=false').then(r => setOpen(r.length)).catch(() => {}); get('/api/health').then(setHealth).catch(() => setHealth(false)) }
    load(); const id = setInterval(load, 15000); return () => clearInterval(id)
  }, [])
  const L = (to, label, extra) => <NavLink to={to} end={to === '/'}>{label}{extra}</NavLink>
  return (<>
    <Backdrop />
    <div className="shell">
      <header className="mast">
        <div className="brand"><span className="mark" />Kestrel<small>drone security analyst</small></div>
        <nav className="nav">
          {L('/', 'Live watch')}
          {L('/incidents', 'Incidents', open ? <span className="count">{open}</span> : null)}
          {L('/index', 'Frame index')}
          {L('/ask', 'Ask')}
          {L('/rules', 'Rule studio')}
          {L('/try', 'Try it')}
          {L('/evidence', 'Evidence')}
        </nav>
        <div className="mast-right">{health === false ? <span className="err">backend offline</span> : <><span className="live-dot" />{health ? `${health.frames} frames indexed` : '…'}</>}</div>
      </header>
      <Routes>
        <Route path="/" element={<Watch />} />
        <Route path="/incidents" element={<Incidents />} />
        <Route path="/index" element={<IndexPage />} />
        <Route path="/ask" element={<Ask />} />
        <Route path="/rules" element={<Rules />} />
        <Route path="/try" element={<Try />} />
        <Route path="/evidence" element={<Evidence />} />
      </Routes>
    </div>
  </>)
}
