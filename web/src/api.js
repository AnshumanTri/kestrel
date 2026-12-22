const BASE = import.meta.env.VITE_API || ''
export const url = (p) => (p && p.startsWith('/') ? BASE + p : p)
export async function get(path) {
  const r = await fetch(BASE + path)
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || r.statusText)
  return r.json()
}
export async function post(path, body, form = false) {
  const r = await fetch(BASE + path, form ? { method: 'POST', body } :
    { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
  const j = await r.json().catch(() => ({}))
  if (!r.ok) throw new Error(j.detail || r.statusText)
  return j
}
export const fmtT = (s) => { s = Math.max(0, s || 0); return `${String(Math.floor(s / 60)).padStart(2, '0')}:${(s % 60).toFixed(1).padStart(4, '0')}` }
export const clock = (ts) => new Date(ts * 1000).toLocaleTimeString('en-GB', { timeZone: 'Asia/Kolkata', hour12: false })
