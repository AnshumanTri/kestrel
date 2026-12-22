import { useEffect, useRef } from 'react'
import { url } from '../api.js'

// The site map, revealed footprint by footprint as the drone's video plays. Built offline from the real frames
// (perception/sitemap.py): registered, ground-straightened, median-filtered so moving objects drop out.
export default function SiteMap({ map, t, hot, box = [330, 286] }) {
  const ref = useRef(null)
  const img = useRef(null)
  useEffect(() => {
    if (!map) return
    const im = new Image(); im.src = url(map.image_url); im.onload = () => { img.current = im; draw() }
    img.current = null
  }, [map?.image_url])
  const draw = () => {
    const c = ref.current
    if (!c || !map) return
    const [mw, mh] = map.size
    const s = Math.min(box[0] / mw, box[1] / mh)
    const W = Math.round(mw * s), H = Math.round(mh * s), dpr = window.devicePixelRatio || 1
    if (c.width !== W * dpr) { c.width = W * dpr; c.height = H * dpr; c.style.width = W + 'px'; c.style.height = H + 'px' }
    const ctx = c.getContext('2d')
    ctx.setTransform(dpr * s, 0, 0, dpr * s, 0, 0)
    ctx.clearRect(0, 0, mw, mh)
    ctx.fillStyle = 'rgba(15,55,43,0.07)'; ctx.fillRect(0, 0, mw, mh)
    ctx.strokeStyle = 'rgba(15,55,43,0.16)'; ctx.lineWidth = 1 / s
    for (let x = 0; x < mw; x += 60) { ctx.beginPath(); ctx.moveTo(x, 0); ctx.lineTo(x, mh); ctx.stroke() }
    for (let y = 0; y < mh; y += 60) { ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(mw, y); ctx.stroke() }
    const seen = map.frames.filter(f => f.t <= t + 0.01)
    if (img.current && seen.length) {
      ctx.save(); ctx.beginPath()
      for (const f of seen) { f.footprint.forEach(([x, y], i) => i ? ctx.lineTo(x, y) : ctx.moveTo(x, y)); ctx.closePath() }
      ctx.clip('nonzero'); ctx.globalAlpha = 0.92; ctx.drawImage(img.current, 0, 0); ctx.restore()
    }
    const cur = seen[seen.length - 1]
    if (!cur) return
    ctx.setLineDash([10 / s * 0.6, 8 / s * 0.6]); ctx.strokeStyle = '#0F372B'; ctx.lineWidth = 2.2 / s
    ctx.beginPath(); cur.footprint.forEach(([x, y], i) => i ? ctx.lineTo(x, y) : ctx.moveTo(x, y)); ctx.closePath(); ctx.stroke()
    ctx.setLineDash([])
    // trails of people
    const trails = {}
    for (const f of seen) for (const d of f.dets) if (d.cls === 'person') (trails[d.track] ||= []).push([d.x, d.y])
    for (const [k, pts] of Object.entries(trails)) {
      if (pts.length < 2) continue
      ctx.strokeStyle = 'rgba(239,231,218,0.6)'; ctx.lineWidth = 2 / s
      ctx.beginPath(); pts.forEach(([x, y], i) => i ? ctx.lineTo(x, y) : ctx.moveTo(x, y)); ctx.stroke()
    }
    for (const d of cur.dets) {
      const r = Math.max(5 / s, Math.min(d.r, 40))
      if (d.cls === 'person') {
        ctx.fillStyle = hot?.has(d.entity) ? '#E8392B' : '#EFE7DA'
        ctx.beginPath(); ctx.arc(d.x, d.y, 6.5 / s, 0, 7); ctx.fill()
        ctx.strokeStyle = 'rgba(232,57,43,0.45)'; ctx.lineWidth = 2 / s
        if (hot?.has(d.entity)) { ctx.beginPath(); ctx.arc(d.x, d.y, 14 / s, 0, 7); ctx.stroke() }
      } else if (hot?.has(d.entity)) {
        ctx.fillStyle = '#E8392B'; ctx.fillRect(d.x - r * 0.5, d.y - r * 0.5, r, r)
        ctx.strokeStyle = 'rgba(232,57,43,0.5)'; ctx.lineWidth = 3 / s
        ctx.beginPath(); ctx.arc(d.x, d.y, r * 1.3, 0, 7); ctx.stroke()
      } else {
        ctx.strokeStyle = 'rgba(239,231,218,0.9)'; ctx.lineWidth = 1.6 / s
        ctx.strokeRect(d.x - r * 0.5, d.y - r * 0.5, r, r)
      }
    }
  }
  useEffect(draw)
  return <canvas ref={ref} />
}
