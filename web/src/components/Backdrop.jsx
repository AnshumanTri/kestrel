import Contours from './Contours.jsx'
// Layered, fixed background: gradient field + glows, a receding 3D survey grid, contour lines and film grain.
export default function Backdrop() {
  return (<div className="backdrop" aria-hidden="true">
    <div className="glow g1" /><div className="glow g2" /><div className="glow g3" />
    <div className="floor"><div className="floor-grid" /></div>
    <Contours />
    <div className="grain" />
  </div>)
}
