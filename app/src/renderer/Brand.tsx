// The logo in the top bar. When the app starts it plays the opening over the whole window: hydra opens to hiredra while the
// Python service starts, closes again and moves to its place. After that it opens while the mouse is on it.

import { useLayoutEffect, useRef } from 'react'
import { CLOSE_FROM, LETTER_PATHS, LINE, VIEW, logoFrame, openingFrame } from './logo'

const FIRST = logoFrame(0)
const RUNNER = (LINE.right - LINE.left) * 0.3
const calm = () => window.matchMedia('(prefers-reduced-motion: reduce)').matches

/** `started`: the service is ready, or has failed. `onDone`: the opening is over and the app can be used. */
export function Brand({ started, onDone }: { started: boolean; onDone: () => void }) {
  const box = useRef<HTMLDivElement>(null)
  const svg = useRef<SVGSVGElement>(null)
  const veil = useRef<HTMLDivElement>(null)
  const startedNow = useRef(started)
  startedNow.current = started
  const done = useRef(onDone)
  done.current = onDone
  const open = useRef(0) // how far the word is open now, 0 to 1
  const loop = useRef(0)
  const playing = useRef(true)

  const draw = (p: number, load: number | null = null) => {
    const f = logoFrame(p)
    const part = (name: string) => svg.current!.querySelector(`[data-part=${name}]`)!
    for (const name of ['i', 'r', 'e', 'y'] as const) part(name).setAttribute('d', f[name])
    part('d2').setAttribute('transform', `translate(${f.d})`)
    part('r2').setAttribute('transform', `translate(${f.rAt})`)
    part('a2').setAttribute('transform', `translate(${f.a})`)
    part('load').setAttribute('opacity', load === null ? '0' : '1')
    if (load !== null) part('load').setAttribute('x', String(LINE.left + (LINE.right - LINE.left - RUNNER) * load))
    open.current = p
    return f
  }

  useLayoutEffect(() => {
    const finish = () => {
      playing.current = false
      draw(0)
      svg.current!.style.transform = svg.current!.style.opacity = ''
      veil.current!.hidden = true
      done.current()
    }
    if (calm()) {
      finish()
      return
    }
    playing.current = true
    let from: number | null = null
    let closeAt: number | null = null
    const step = (now: number) => {
      from ??= now
      const t = now - from
      if (closeAt === null && startedNow.current) closeAt = Math.max(t, CLOSE_FROM)
      const o = openingFrame(t, closeAt)
      if (o.done) {
        finish()
        return
      }
      const f = draw(o.p, o.load)
      const at = box.current!.getBoundingClientRect()
      const unit = at.height / VIEW.height
      const large = Math.min(4.2, (window.innerWidth * 0.72) / at.width)
      const size = (large * (0.97 + 0.03 * o.seen)) * (1 - o.fly) + o.fly
      const x = (window.innerWidth / 2 - (f.width * unit * size) / 2 - at.left) * (1 - o.fly)
      const y = (window.innerHeight / 2 - (at.height * size) / 2 - at.top) * (1 - o.fly)
      svg.current!.style.transform = `translate(${x}px, ${y}px) scale(${size})`
      svg.current!.style.opacity = String(o.seen)
      veil.current!.style.opacity = String(1 - Math.max(0, (o.fly - 0.72) / 0.28))
      loop.current = requestAnimationFrame(step)
    }
    loop.current = requestAnimationFrame(step)
    return () => cancelAnimationFrame(loop.current)
  }, [])

  const hover = (to: 0 | 1) => {
    if (playing.current) return
    cancelAnimationFrame(loop.current)
    if (calm()) {
      draw(to)
      return
    }
    let last = performance.now()
    const step = (now: number) => {
      const moved = Math.max(0, now - last) / (to ? 620 : 460)
      last = now
      const p = Math.min(1, Math.max(0, open.current + (to ? moved : -moved)))
      draw(p)
      if (p !== to) loop.current = requestAnimationFrame(step)
    }
    loop.current = requestAnimationFrame(step)
  }

  return (
    <>
      <div className="veil" ref={veil} />
      <div className="brand" ref={box} onPointerEnter={() => hover(1)} onPointerLeave={() => hover(0)}>
        <svg ref={svg} viewBox={`${VIEW.left} ${VIEW.top} ${VIEW.width} ${VIEW.height}`} role="img" aria-label="Hiredra">
          <path d={LETTER_PATHS.h} />
          <path data-part="d2" d={LETTER_PATHS.d} transform={`translate(${FIRST.d})`} />
          <path data-part="r2" d={LETTER_PATHS.r} transform={`translate(${FIRST.rAt})`} />
          <path data-part="a2" d={LETTER_PATHS.a} transform={`translate(${FIRST.a})`} />
          <path data-part="y" d={FIRST.y} />
          <g className="ire" fillRule="evenodd">
            <rect data-part="load" x={LINE.left} y={LINE.top} width={RUNNER} height={LINE.bottom - LINE.top} opacity="0" />
            <path data-part="i" d={FIRST.i} />
            <path data-part="r" d={FIRST.r} />
            <path data-part="e" d={FIRST.e} />
          </g>
        </svg>
      </div>
    </>
  )
}
