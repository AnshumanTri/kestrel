import { useEffect, useRef } from 'react'
// Background: slow topographic contour lines (a survey drone's world), drawn once per ~66 ms; static if reduced motion.
export default function Contours() {
  const ref = useRef(null)
  useEffect(() => {
    const c = ref.current, ctx = c.getContext('2d')
    const still = window.matchMedia('(prefers-reduced-motion: reduce)').matches
    let raf, last = 0, w, h
    const size = () => { w = c.width = innerWidth; h = c.height = innerHeight }
    size(); addEventListener('resize', size)
    const draw = (now) => {
      raf = requestAnimationFrame(draw)
      if (now - last < 66 && !still) return
      last = now
      const t = still ? 0 : now / 9000
      ctx.clearRect(0, 0, w, h)
      const n = 22
      for (let k = 0; k < n; k++) {
        const base = (k / n) * h * 1.25 - h * 0.1
        ctx.beginPath()
        for (let x = -20; x <= w + 20; x += 18) {
          const y = base + 34 * Math.sin(x / 260 + k * 0.45 + t) + 22 * Math.sin(x / 113 - k * 0.3 - t * 1.6)
            + 60 * Math.exp(-(((x - w * 0.72) / 380) ** 2)) * Math.cos(k * 0.5 + t * 0.7)
          x < 0 ? ctx.moveTo(x, y) : ctx.lineTo(x, y)
        }
        ctx.strokeStyle = k % 6 === 3 ? 'rgba(15,55,43,0.17)' : 'rgba(15,55,43,0.075)'
        ctx.lineWidth = 1
        ctx.stroke()
      }
      if (still) cancelAnimationFrame(raf)
    }
    raf = requestAnimationFrame(draw)
    return () => { cancelAnimationFrame(raf); removeEventListener('resize', size) }
  }, [])
  return <canvas id="contours" ref={ref} aria-hidden="true" />
}
