import { describe, expect, it } from 'vitest'
import { existsSync, readFileSync } from 'node:fs'
import { join } from 'node:path'
import { CLOSE_FROM, LINE, VIEW, logoFrame, openingFrame } from '../src/renderer/logo'

const box = (path: string) => {
  const points = [...path.matchAll(/(-?[\d.]+) (-?[\d.]+)/g)].map((m) => [Number(m[1]), Number(m[2])])
  const xs = points.map((p) => p[0])
  const ys = points.map((p) => p[1])
  return { left: Math.min(...xs), right: Math.max(...xs), top: Math.min(...ys), bottom: Math.max(...ys) }
}

describe('the logo', () => {
  it('is a cube with a hole for the I when closed', () => {
    const f = logoFrame(0)
    expect(f.i.match(/M/g)).toHaveLength(2) // the top and its hole
    const y = box(f.y)
    expect(y.right).toBeLessThan(f.d + 4) // the cube ends before the d
    expect(y.bottom).toBeCloseTo(VIEW.top + VIEW.height, 1)
    expect(box(f.r).right).toBeLessThan(box(f.e).left)
    expect(box(f.i).top).toBeCloseTo(VIEW.top, 1)
  })

  it('stands as I, R, E on one line when open, with the Y as the line under them', () => {
    const f = logoFrame(1)
    const [i, r, e] = [box(f.i), box(f.r), box(f.e)]
    expect(f.i.match(/M/g)).toHaveLength(1)
    expect(i.right).toBeLessThan(r.left)
    expect(r.right).toBeLessThan(e.left)
    expect(e.right).toBeLessThan(f.d + 4)
    for (const b of [i, r, e]) expect([b.top, b.bottom]).toEqual([i.top, 0])
    expect(box(f.y)).toEqual({ left: expect.closeTo(LINE.left, 1), right: expect.closeTo(LINE.right, 1), top: LINE.top, bottom: LINE.bottom })
    expect(f.width).toBeCloseTo(VIEW.width, 5)
  })
})

describe('the opening', () => {
  it('stays open, with the loading line, for as long as the app needs to start', () => {
    for (const t of [2000, 10_000, 60_000]) {
      const o = openingFrame(t, null)
      expect([o.p, o.fly, o.done]).toEqual([1, 0, false])
      expect(o.load).not.toBeNull()
    }
  })

  it('closes, moves to the top bar and ends once the app is ready', () => {
    expect(openingFrame(0, CLOSE_FROM)).toMatchObject({ seen: 0, p: 0, load: null })
    expect(openingFrame(CLOSE_FROM + 400, CLOSE_FROM)).toMatchObject({ load: null, fly: 0, done: false })
    expect(openingFrame(CLOSE_FROM + 800, CLOSE_FROM)).toMatchObject({ p: 0, fly: 0 })
    expect(openingFrame(4000, CLOSE_FROM)).toMatchObject({ p: 0, fly: 1, done: true }) // under 4 s in all
  })
})

describe('the icon', () => {
  it('is a Windows icon with nine sizes', () => {
    const file = join(__dirname, '../brand/hydra.ico')
    expect(existsSync(file)).toBe(true)
    const bytes = readFileSync(file)
    expect([bytes.readUInt16LE(2), bytes.readUInt16LE(4)]).toEqual([1, 9])
  })
})
