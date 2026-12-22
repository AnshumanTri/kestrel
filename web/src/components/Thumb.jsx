import { useEffect, useRef } from 'react'
import { drawBoxes } from './Boxes.js'
import { url } from '../api.js'
// zoom: scale the frame around the flagged object so small vehicles in wide aerial shots stay readable
export default function Thumb({ frame, frameW = 1280, hot, tag, onClick, zoom = false }) {
  const c = useRef(null)
  const dets = (frame.detections || frame.dets || []).map(d => d.bbox ? d : { ...d, entity: d.entity_id, bbox: d.x1 != null ? [d.x1, d.y1, d.x2, d.y2] : null })
  const redraw = () => c.current && drawBoxes(c.current, dets, frameW, { hot, labels: false, corners: false })
  useEffect(() => { redraw() })
  let style = null
  const h = zoom && hot && dets.find(d => hot.has(d.entity) && d.bbox)
  if (h) {
    const b = h.bbox, fh = frameW * 9 / 16
    const k = Math.max(1, Math.min(4, 0.3 * frameW / Math.max(20, b[2] - b[0])))
    const cx = ((b[0] + b[2]) / 2) / frameW * 100, cy = ((b[1] + b[3]) / 2) / fh * 100
    style = { transform: `scale(${k})`, transformOrigin: `${cx}% ${cy}%` }
  }
  return (
    <div className="thumb" onClick={onClick} style={onClick ? { cursor: 'pointer' } : null}>
      <div style={{ ...style, position: 'relative' }}>
        <img src={url(frame.image_url)} alt={frame.caption || `frame ${frame.id}`} loading="lazy" onLoad={redraw} />
        <canvas ref={c} />
      </div>
      {tag && <span className="chip tag" style={{ background: 'rgba(6,28,21,.8)' }}>{tag}</span>}
    </div>)
}
