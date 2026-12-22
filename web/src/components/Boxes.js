// Draw detection boxes on a canvas laid over an image or video. frameW = width of the frame the boxes refer to.
export function drawBoxes(canvas, dets, frameW, opts = {}) {
  const ctx = canvas.getContext('2d')
  const r = canvas.getBoundingClientRect()
  const dpr = window.devicePixelRatio || 1
  const W = Math.round(r.width * dpr), H = Math.round(r.height * dpr)
  if (!W || !H) return
  if (canvas.width !== W || canvas.height !== H) { canvas.width = W; canvas.height = H }
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
  ctx.clearRect(0, 0, r.width, r.height)
  const s = r.width / frameW
  const hot = opts.hot || new Set()
  ctx.font = '600 11px "JetBrains Mono", monospace'
  for (const d of dets) {
    if (!d.bbox || d.bbox[0] == null) continue
    const [x1, y1, x2, y2] = d.bbox.map(v => v * s)
    const isHot = hot.has(d.entity)
    const col = isHot ? '#E8392B' : d.cls === 'person' ? '#EFE7DA' : 'rgba(239,231,218,0.78)'
    ctx.lineWidth = isHot ? 2.4 : 1.4
    ctx.strokeStyle = col
    const L = Math.min(14, (x2 - x1) / 3, (y2 - y1) / 3)
    if (opts.corners !== false && !isHot) {           // corner brackets: lighter than full rectangles
      ctx.beginPath()
      ;[[x1, y1, 1, 1], [x2, y1, -1, 1], [x1, y2, 1, -1], [x2, y2, -1, -1]].forEach(([x, y, a, b]) => {
        ctx.moveTo(x + a * L, y); ctx.lineTo(x, y); ctx.lineTo(x, y + b * L) })
      ctx.stroke()
    } else ctx.strokeRect(x1, y1, x2 - x1, y2 - y1)
    const quiet = ['trailer', 'truck', 'bus'].includes(d.cls) && !isHot
    if (opts.labels !== false && (x2 - x1) > 18 && !quiet) {
      const text = (d.attrs || d.cls).replace(' clothing', '')
      const tw = ctx.measureText(text).width + 10
      ctx.fillStyle = isHot ? '#E8392B' : 'rgba(10,42,32,0.82)'
      ctx.fillRect(x1, Math.max(0, y1 - 18), tw, 17)
      ctx.fillStyle = isHot ? '#fff' : '#EFE7DA'
      ctx.fillText(text, x1 + 5, Math.max(12, y1 - 5))
    }
  }
}
