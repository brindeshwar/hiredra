// The logo as numbers: hydra, whose y is a cube holding I, R and E, opens to hiredra. Pure, so it can be tested; Brand.tsx
// draws it. Units: the letters at size 100, the baseline at y = 0, up is negative.

type Point = [number, number]
type Shape = Point[]

// h, d, r and a from Archivo (width 125, weight 900; SIL Open Font License 1.1), kept as outlines so that the logo never waits
// for a font.
const LETTERS = {
  h: { width: 78.8, path: 'M6 0V-72.5H28.4V-46.7H29.2Q31.9 -49.3 35.1 -50.9Q38.3 -52.5 41.9 -53.2Q45.5 -54 49.2 -54Q57.1 -54 62.4 -51.5Q67.6 -48.9 70.2 -43.8Q72.9 -38.7 72.9 -31.2V0H50.5V-28.5Q50.5 -30.6 49.9 -32.5Q49.3 -34.3 48.1 -35.6Q46.9 -36.9 45.1 -37.7Q43.2 -38.4 40.6 -38.4Q37 -38.4 34.2 -37Q31.5 -35.5 30 -33Q28.4 -30.4 28.4 -27.1V0Z' },
  d: { width: 79.5, path: 'M31.9 1.2Q24 1.2 17.6 -1.8Q11.2 -4.7 7.4 -10.8Q3.6 -16.9 3.6 -26.4Q3.6 -35.9 7.4 -42Q11.2 -48.1 17.6 -51Q24 -54 31.9 -54Q34.8 -54 38.2 -53.4Q41.6 -52.7 44.8 -51.2Q48 -49.6 50.2 -47H51.1V-72.5H73.5V0H55.3L53.6 -8.2H52.7Q48.6 -2.9 43.2 -0.9Q37.7 1.2 31.9 1.2ZM38.8 -14.4Q43.2 -14.4 46 -16Q48.7 -17.6 50 -20.3Q51.2 -23 51.2 -26.1V-26.7Q51.2 -29.1 50.5 -31.2Q49.8 -33.3 48.3 -34.9Q46.8 -36.5 44.5 -37.5Q42.1 -38.4 38.8 -38.4Q34.4 -38.4 31.6 -36.9Q28.9 -35.3 27.6 -32.8Q26.3 -30.3 26.3 -27.3V-25.5Q26.3 -22.5 27.6 -20Q28.9 -17.4 31.6 -15.9Q34.4 -14.4 38.8 -14.4Z' },
  r: { width: 51.5, path: 'M6 0V-52.8H24.2L25.7 -44.2H26.6Q28.5 -47.7 31.2 -49.9Q33.9 -52.1 37 -53.1Q40.1 -54.1 43.2 -54.1Q45.4 -54.1 47.2 -53.8Q49.1 -53.5 50.9 -52.8V-36.2H40.6Q37.5 -36.2 35.2 -35.2Q32.9 -34.3 31.4 -32.7Q29.9 -31 29.2 -28.8Q28.4 -26.5 28.4 -23.8V0Z' },
  a: { width: 80.8, path: 'M27 1.2Q21.9 1.2 17.5 0.5Q13.1 -0.2 9.9 -2Q6.6 -3.7 4.8 -6.8Q3 -9.8 3 -14.6Q3 -20.9 6.4 -24.6Q9.7 -28.2 15.9 -30Q22.1 -31.7 30.7 -32.2Q39.2 -32.7 49.7 -32.7V-33.8Q49.7 -36.5 48.3 -38.2Q46.9 -39.8 44.4 -40.6Q41.8 -41.3 38.3 -41.3Q36.2 -41.3 33.6 -41Q31 -40.6 29.1 -39.7Q27.2 -38.7 27.2 -36.8V-36.4H4.4Q4.3 -36.8 4.3 -37.1Q4.3 -37.3 4.3 -37.7Q4.3 -42.4 8.2 -46.1Q12.2 -49.8 20 -51.9Q27.8 -54 39.2 -54Q49.7 -54 57.1 -52.2Q64.4 -50.5 68.2 -46.7Q72.1 -42.9 72.1 -36.5V-16.8Q72.1 -15.2 72.9 -14.1Q73.7 -12.9 75.3 -12.9H80.8V-0.8Q79 -0.1 75.6 0.6Q72.1 1.2 68.3 1.2Q62.9 1.2 59.5 0.3Q56.1 -0.7 54.3 -2.3Q52.5 -3.9 51.7 -5.8H50.9Q48 -3.7 44.5 -2.1Q40.9 -0.5 36.6 0.4Q32.3 1.2 27 1.2ZM33.7 -11.4Q35.2 -11.4 37.8 -11.8Q40.4 -12.1 43.2 -13Q45.9 -13.9 47.8 -15.4Q49.7 -16.9 49.7 -19.3V-22.6Q41 -22.6 35.5 -21.8Q30.1 -20.9 27.6 -19.4Q25.1 -17.9 25.1 -15.8Q25.1 -13.9 26.4 -12.9Q27.6 -12 29.6 -11.7Q31.6 -11.4 33.7 -11.4Z' }
}
export const LETTER_PATHS = { h: LETTERS.h.path, d: LETTERS.d.path, r: LETTERS.r.path, a: LETTERS.a.path }

const X_HEIGHT = 52.8
const TOP = -72.5
const DEPTH = 0.34 * X_HEIGHT // how far the cube hangs below the line
const TRACK = -3 // the space between letters

// The cube: 346.4 wide and 400 high in its own units. Its edges are the Y; its sides start E0 away from them.
const SIDE = 173.2
const SLOPE = 0.57735
const Y_HALF = 43
const E0 = 53
const SCALE = (DEPTH - TOP) / 400
const CUBE_WIDTH = 2 * SIDE * SCALE + 5.5
const START = LETTERS.h.width + TRACK // where the y begins
const place = (x: number, y: number): Point => [START + CUBE_WIDTH / 2 + x * SCALE, TOP + (200 + y) * SCALE]
const topFace = (edge: number) => {
  const half = (200 - edge * 1.1547) / 2
  return { half, wide: half / SLOPE, middle: half - 200 }
}

// R and E inside a unit square; the second shape of R is its hole.
const R: Shape[] = [
  [[0, 0], [0.74, 0], [1, 0.15], [1, 0.47], [0.86, 0.6], [1, 1], [0.62, 1], [0.5, 0.7], [0.4, 0.7], [0.4, 1], [0, 1]],
  [[0.4, 0.24], [0.4, 0.46], [0.62, 0.46], [0.62, 0.24]]
]
const E: Shape[] = [
  [[0, 0], [1, 0], [1, 0.25], [0.42, 0.25], [0.42, 0.375], [0.92, 0.375], [0.92, 0.625], [0.42, 0.625], [0.42, 0.75], [1, 0.75], [1, 1], [0, 1]]
]
const side = (from: number, slope: number) => ([u, v]: Point): Point => {
  const x = from + (SIDE - E0) * u
  return place(x, slope * x + E0 * 1.1547 + (200 - E0 * 1.1547) * v)
}

// The same three letters standing between h and d.
const GAP = 4.5
const I_AT = START + GAP + 1
const I_WIDE = 0.72 * X_HEIGHT
const R_AT = I_AT + I_WIDE + GAP
const R_WIDE = 1.02 * X_HEIGHT
const E_AT = R_AT + R_WIDE + GAP
const E_WIDE = 0.92 * X_HEIGHT
const IRE_END = E_AT + E_WIDE
const D_CLOSED = START + CUBE_WIDTH + TRACK
const D_OPEN = IRE_END + 0.9 * GAP
const standing = (at: number, wide: number) => ([u, v]: Point): Point => [at + wide * u, X_HEIGHT * (v - 1)]

const mirror = (right: Shape): Shape => [...right, ...right.slice(1, -1).reverse().map(([x, y]): Point => [-x, y])]
const top = topFace(E0)
const I_CLOSED = mirror([[0, -1], [0.3, -0.7], [0.5, -0.5], [0.8, -0.2], [1, 0], [0.8, 0.2], [0.5, 0.5], [0.3, 0.7], [0, 1]])
  .map(([x, y]) => place(x * top.wide, top.middle + y * top.half))
const I_OPEN = mirror([[0, 0], [0.5, 0], [0.5, 0.28], [0.28, 0.28], [0.28, 0.5], [0.28, 0.72], [0.5, 0.72], [0.5, 1], [0, 1]])
  .map(([x, y]): Point => [I_AT + I_WIDE * (x + 0.5), X_HEIGHT * (y - 1)])
// The I is a hole in the top of the cube, so it always shows the background.
const I_HOLE = mirror([[0, -0.5], [0.375, -0.5], [0.375, -0.23], [0.145, -0.23], [0.145, 0.23], [0.375, 0.23], [0.375, 0.5], [0, 0.5]])
  .map(([x, y]): Point => [x * top.wide * SCALE, y * top.half * SCALE])

const bend = Y_HALF * 1.1547
const arm = topFace(Y_HALF)
const foot = 200 - SLOPE * Y_HALF
const Y_CLOSED = ([[-arm.wide, arm.middle], [0, -bend], [arm.wide, arm.middle], [SIDE, -100], [SIDE, bend - 100], [Y_HALF, bend - SLOPE * Y_HALF], [Y_HALF, foot], [0, 200], [-Y_HALF, foot], [-Y_HALF, bend - SLOPE * Y_HALF], [-SIDE, bend - 100], [-SIDE, -100]] as Shape)
  .map(([x, y]) => place(x, y))
/** The line under I, R and E that the Y turns into: the loading bar. */
export const LINE = { left: I_AT, right: IRE_END, top: 11.5, bottom: 20 }
const mid = (LINE.left + LINE.right) / 2
const Y_OPEN: Shape = [[LINE.left + 2, LINE.top], [mid, LINE.top], [LINE.right - 2, LINE.top], [LINE.right, LINE.top], [LINE.right, LINE.bottom], [mid + 4, LINE.bottom], [mid + 4, LINE.bottom], [mid, LINE.bottom], [mid - 4, LINE.bottom], [mid - 4, LINE.bottom], [LINE.left, LINE.bottom], [LINE.left, LINE.top]]

const clamp = (v: number) => Math.min(1, Math.max(0, v))
const mix = (a: number, b: number, t: number) => a + (b - a) * t
const morph = (from: Shape, to: Shape, t: number): Shape => from.map(([x, y], i) => [mix(x, to[i][0], t), mix(y, to[i][1], t)])
const path = (shape: Shape) => `M${shape.map(([x, y]) => `${x.toFixed(2)} ${y.toFixed(2)}`).join('L')}Z`
export const smooth = (t: number) => (t < 0.5 ? 4 * t ** 3 : 1 - (2 - 2 * t) ** 3 / 2)
/** Goes a little past the end and comes back: the pop. */
const pop = (t: number) => 1 + 2.35 * (t - 1) ** 3 + 1.35 * (t - 1) ** 2

const LEFT = 6 // the h has empty space before it
const TAIL = LETTERS.d.width + LETTERS.r.width + LETTERS.a.width + 2 * TRACK + 2
export const VIEW = { left: LEFT, top: TOP, width: D_OPEN + TAIL - LEFT, height: DEPTH - TOP }

export type LogoFrame = { i: string; r: string; e: string; y: string; d: number; rAt: number; a: number; width: number }

/** The logo at one moment: 0 is hydra, 1 is hiredra. */
export function logoFrame(p: number): LogoFrame {
  const step = (delay: number, length: number) => (p <= 0 ? 0 : p >= 1 ? 1 : pop(clamp((p - delay) / length)))
  // The word makes room first, then E, R and I leave in that order, so that they never pile up on each other.
  const space = step(0, 0.6)
  const e = step(0.02, 0.6)
  const r = step(0.14, 0.62)
  const i = step(0.38, 0.62)
  const y = smooth(clamp((p - 0.04) / 0.62))
  const face = morph(I_CLOSED, I_OPEN, i)
  const hole = clamp(1 - i * 2.2)
  const cx = (face[0][0] + face[8][0]) / 2
  const cy = (face[0][1] + face[8][1]) / 2
  const d = mix(D_CLOSED, D_OPEN, space)
  const rAt = d + LETTERS.d.width + TRACK
  const letter = (shapes: Shape[], from: (q: Point) => Point, to: (q: Point) => Point, t: number) =>
    shapes.map((s) => path(morph(s.map(from), s.map(to), t))).join('')
  return {
    i: path(face) + (hole > 0 ? path(I_HOLE.map(([x, v]) => [cx + x * hole, cy + v * mix(0.6, 1, hole)])) : ''),
    r: letter(R, side(-SIDE, SLOPE), standing(R_AT, R_WIDE), r),
    e: letter(E, side(E0, -SLOPE), standing(E_AT, E_WIDE), e),
    y: path(morph(Y_CLOSED, Y_OPEN, y)),
    d,
    rAt,
    a: rAt + LETTERS.r.width + TRACK + 2,
    width: d + TAIL - LEFT
  }
}

// ---------- the opening ----------

const PART = { appear: 350, rest: 450, open: 900, read: 250, close: 750, hold: 200, fly: 600 }
const OPENED = PART.appear + PART.rest + PART.open
/** The earliest moment the word may close again: once it has been open long enough to read. */
export const CLOSE_FROM = OPENED + PART.read

/** The opening at `t` ms. `closeAt` is when it starts to close (the app is ready), or null while the app is still starting. */
export function openingFrame(t: number, closeAt: number | null) {
  const part = (from: number, length: number) => clamp((t - from) / length)
  const closing = closeAt === null ? 0 : part(closeAt, PART.close)
  const flyAt = (closeAt ?? Infinity) + PART.close + PART.hold
  return {
    seen: part(0, PART.appear),
    p: clamp(part(PART.appear + PART.rest, PART.open) - closing),
    /** Where the red piece of the loading line is, 0 to 1; null when there is no loading line. */
    load: t >= OPENED && closing === 0 ? 0.5 - 0.5 * Math.cos(((t - OPENED) / 1250) * Math.PI * 2) : null,
    /** 0: large, in the middle of the window. 1: in its place in the top bar. */
    fly: closeAt === null ? 0 : smooth(part(flyAt, PART.fly)),
    done: closeAt !== null && t >= flyAt + PART.fly
  }
}
