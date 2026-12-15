// The humanlike visitor of tests/browser/drive.mjs: curved mouse paths with jitter, pauses, wheel scrolling, typing key
// by key; and what makes a page as slow as a slow machine for it.
//
// Playwright's mouse wheel returns before the page has scrolled. Where a page shows the scrolling only after the
// visitor's pause, a box measured then is where the element was before, and a press there lands beside it. On GitHub's
// macOS runners the walk then never reached /demo/done; locally, with the scrolling shown late, a press landed beside
// a checkout field and the checkout refused the order. So each wheel waits until the page shows its scrolling, the
// visitor presses only once the pointer is on its target, and press() says what the press came down on.
// late-scroll (test_humanlike.py): page scripts that show each wheel's scrolling LATE_SCROLL_MS after the wheel, and
// move the checkout's content down once while the pointer is on its way to a field, as a late banner does.

const LATE_SCROLL_MS = 400 // longer than any pause the humanlike visitor makes after a wheel
const SHIFT_PX = 200 // how far the checkout's content moves down, once (shiftOnce)
const LATE_SCROLLS = 'test-late-scrolls' // sessionStorage: how many wheels' scrolling scrollLate showed late
const SHOWN_WAIT_MS = 3000 // the longest a wheel waits for the page to show its scrolling
const AIMS = 3 // how many times the visitor aims at a target before giving up
const PRESS_WAIT_MS = 5000 // the longest press() waits for the page to see the press come down

const between = (low, high) => low + Math.random() * (high - low)
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms))

let mouse = { x: 0, y: 0 }

/** The pointer somewhere on the page, as a new visitor's. */
export function enter() {
  mouse = { x: between(200, 900), y: between(100, 600) }
}

async function moveTo(page, x, y) {
  const steps = Math.round(between(18, 40))
  const bend = { x: between(-120, 120), y: between(-80, 80) }
  const start = { ...mouse }
  for (let i = 1; i <= steps; i++) {
    const t = i / steps
    const ease = t * t * (3 - 2 * t)
    const cx = (start.x + x) / 2 + bend.x
    const cy = (start.y + y) / 2 + bend.y
    const px = (1 - ease) ** 2 * start.x + 2 * (1 - ease) * ease * cx + ease ** 2 * x + between(-1.5, 1.5)
    const py = (1 - ease) ** 2 * start.y + 2 * (1 - ease) * ease * cy + ease ** 2 * y + between(-1.5, 1.5)
    await page.mouse.move(px, py)
    await sleep(between(6, 22))
  }
  await page.mouse.move(x, y)
  mouse = { x, y }
}

// Page side of wheel(): true once the page has scrolled from `before`, or is at its end that way and cannot, and then
// two more frames have shown it still; false after `wait` ms without that (a page that shows no frames, or something
// under the pointer that took the wheel).
function shown([before, down, wait]) {
  return new Promise((resolve) => {
    let last = NaN
    let still = 0
    let done = false
    const finish = (seen) => {
      if (done) return
      done = true
      resolve(seen)
    }
    const look = () => {
      if (done) return
      const now = window.scrollY
      const end = down ? document.scrollingElement.scrollHeight - window.innerHeight : 0
      still = now === last ? still + 1 : 0
      last = now
      if ((now !== before || (down ? now >= end - 1 : now <= 0)) && still >= 2) finish(true)
      else requestAnimationFrame(look)
    }
    setTimeout(() => finish(false), wait)
    requestAnimationFrame(look)
  })
}

async function wheel(page, dy) {
  const before = await page.evaluate(() => window.scrollY)
  await page.mouse.wheel(0, dy)
  return page.evaluate(shown, [before, dy > 0, SHOWN_WAIT_MS])
}

// The element's box once the wheel has brought it into view, or null when it is not visible. A wheel the page did not
// show ends the scrolling there: aim() then finds whether the pointer can get on the element where it is.
async function wheelIntoView(page, locator) {
  const { height } = page.viewportSize()
  for (let i = 0; i < 30; i++) {
    const box = await locator.boundingBox()
    if (box && box.y > 40 && box.y + box.height < height - 40) return box
    if (!(await wheel(page, box && box.y < 40 ? -between(90, 140) : between(90, 140)))) break
    await sleep(between(60, 160))
  }
  return locator.boundingBox()
}

// Page side of aim(): whether what is under the pointer at (x, y) is the target, inside it, or in a label of it.
function under(target, [x, y]) {
  const hit = document.elementFromPoint(x, y)
  const label = hit && hit.closest('label')
  return !!hit && (target.contains(hit) || (!!label && (label.control === target || label.contains(target))))
}

// Page side of press(): `on` resolves, once the next press has come down, whether it came down on the target, as
// under() judges a point; false if none came within `wait` ms.
function watchPress(target, wait) {
  const press = {}
  press.on = new Promise((resolve) => {
    document.addEventListener('pointerdown', (event) => {
      const hit = event.target
      const label = hit.closest && hit.closest('label')
      resolve(target.contains(hit) || (!!label && (label.control === target || label.contains(target))))
    }, { capture: true, once: true })
    setTimeout(() => resolve(false), wait)
  })
  return press
}

/** Wheels the target into view and moves the pointer onto it along a curved path; aims again when it is not visible
 *  or the pointer is not on it then (the page moved meanwhile), AIMS times at most. Returns how many times it aimed;
 *  throws, naming selector, when the pointer never got on the target. */
export async function aim(page, locator, selector) {
  for (let tries = 1; tries <= AIMS; tries++) {
    const box = await wheelIntoView(page, locator)
    if (box) {
      await moveTo(page, box.x + box.width * between(0.25, 0.75), box.y + box.height * between(0.3, 0.7))
      await sleep(between(150, 600))
      if (await locator.evaluate(under, [mouse.x, mouse.y])) return tries
    } else {
      await sleep(between(150, 600))
    }
  }
  throw new Error(`the pointer was not on ${selector} after ${AIMS} tries: not visible, or it moved each time`)
}

/** Presses the button where the pointer is, as a person does; whether the press came down on the target (read before
 *  the release, which may open another page). */
export async function press(page, locator) {
  const seen = await locator.evaluateHandle(watchPress, PRESS_WAIT_MS)
  await page.mouse.down()
  const on = await seen.evaluate((press) => press.on)
  await seen.dispose()
  await sleep(between(60, 140))
  await page.mouse.up()
  return on
}

export async function humanType(page, text) {
  for (const ch of text) {
    await page.keyboard.type(ch)
    await sleep(between(50, 170))
  }
}

// Page script: the page scrolls by each wheel `late` ms after it, and counts the wheels so shown in sessionStorage
// (`key`), which every page of the visit's tab sees. A wheel the page may not cancel is left as it is, and not counted.
function scrollLate({ late, key }) {
  window.addEventListener('wheel', (event) => {
    if (!event.isTrusted || !event.cancelable) return
    event.preventDefault()
    const dy = event.deltaY
    setTimeout(() => {
      window.scrollBy(0, dy)
      sessionStorage.setItem(key, String(Number(sessionStorage.getItem(key) || 0) + 1))
    }, late)
  }, { capture: true, passive: false })
}

// Page script: on the checkout, the first time the pointer moves over a field, the content under the header moves down
// by `px`, as a late banner does: a box measured before is no longer the element's, and the visitor has to aim again.
// Moves where the pointer was when the page came are left out: the browser sends those itself, after a scroll too,
// while the visitor is still measuring.
function shiftOnce(px) {
  if (location.pathname !== '/demo/checkout') return
  let first
  const shift = (event) => {
    const at = `${event.clientX},${event.clientY}`
    first ??= at
    if (at === first || event.target.tagName !== 'INPUT') return
    document.removeEventListener('pointermove', shift, true)
    const banner = document.createElement('div')
    banner.style.height = `${px}px`
    document.getElementById('app').prepend(banner)
  }
  document.addEventListener('pointermove', shift, true)
}

/** What the late-scroll scenario needs in its browser context before its page opens. */
export async function slowPages(context) {
  await context.addInitScript(scrollLate, { late: LATE_SCROLL_MS, key: LATE_SCROLLS })
  await context.addInitScript(shiftOnce, SHIFT_PX)
}

/** How many wheels' scrolling the pages of this tab showed late (slowPages). */
export function lateScrolls(page) {
  return page.evaluate((key) => Number(sessionStorage.getItem(key) || 0), LATE_SCROLLS)
}
