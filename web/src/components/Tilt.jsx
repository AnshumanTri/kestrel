import { useRef } from 'react'
// Subtle 3D tilt toward the pointer, with a light sheen. Disabled for reduced motion and touch.
export default function Tilt({ children, className = '', max = 5, ...rest }) {
  const ref = useRef(null)
  const still = typeof window !== 'undefined' && window.matchMedia('(prefers-reduced-motion: reduce)').matches
  const move = (e) => {
    if (still || e.pointerType === 'touch') return
    const el = ref.current, r = el.getBoundingClientRect()
    const x = (e.clientX - r.left) / r.width - 0.5, y = (e.clientY - r.top) / r.height - 0.5
    el.style.transform = `perspective(1100px) rotateX(${(-y * max).toFixed(2)}deg) rotateY(${(x * max).toFixed(2)}deg) translateZ(0)`
    el.style.setProperty('--mx', `${(x + 0.5) * 100}%`); el.style.setProperty('--my', `${(y + 0.5) * 100}%`)
  }
  const leave = () => { if (ref.current) ref.current.style.transform = '' }
  return <div ref={ref} className={`tilt-card ${className}`} onPointerMove={move} onPointerLeave={leave} {...rest}>{children}</div>
}
