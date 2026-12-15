// The production build (vite.config.ts, as `npm run build` runs it) shows no warning, and no script it writes is
// larger than Vite's own chunk size warning limit (build.chunkSizeWarningLimit at Vite's default: raising it in the
// config would only hide the warning, so the scripts are measured against the default). A warning can reach the
// terminal three ways, and the test keeps each: Vite's logger, which takes Vite's own warnings, its config loader's,
// and Rolldown's and the plugins' logs (vite's onRollupLog); Node's warnings of the process; and whatever is written
// straight to stderr while the build runs, as console.warn and console.error are: Rolldown's own check of its options
// warns that way, and so may any plugin. Usage: node --test tests/   (npm test)
import assert from "node:assert/strict"
import { mkdtempSync, rmSync } from "node:fs"
import { tmpdir } from "node:os"
import path from "node:path"
import { after, test } from "node:test"
import { fileURLToPath } from "node:url"
import { stripVTControlCharacters } from "node:util"

// Node's warnings from here on, the import of Vite's included (each deprecation is told once a process).
const nodeWarnings = []
process.on("warning", (warning) => nodeWarnings.push(`${warning.name}: ${warning.message}`))
const { build, createLogger, resolveConfig } = await import("vite")

const web = path.join(path.dirname(fileURLToPath(import.meta.url)), "..")
const BYTES_PER_KB = 1000 // Vite's kB, the unit of chunkSizeWarningLimit and of its build report (1,082.04 kB = 1,082,041 bytes)

const dirs = []
after(() => dirs.forEach((dir) => rmSync(dir, { recursive: true, force: true })))

/** A Vite logger that keeps each warning and error it is given, without its colours, instead of printing it. */
function keepingLogger(kept) {
  const keep = (message) => { kept.push(stripVTControlCharacters(message)) }
  return { ...createLogger("silent"), warn: keep, warnOnce: keep, error: keep, get hasWarned() { return kept.length > 0 } }
}

/** run()'s result, with what is written to stderr meanwhile kept, without its colours, and still written. Only stderr:
 *  node --test reads this process's stdout for its own reports. */
async function keepingStderr(kept, run) {
  const write = process.stderr.write
  process.stderr.write = function (chunk, ...rest) {
    kept.push(stripVTControlCharacters(String(chunk)))
    return write.call(this, chunk, ...rest)
  }
  try {
    return await run()
  } finally {
    process.stderr.write = write
  }
}

test("the build shows no warning and writes no script over Vite's chunk size warning limit", async () => {
  const out = mkdtempSync(path.join(tmpdir(), "cake-build-"))
  dirs.push(out)
  const said = [], printed = []
  const result = await keepingStderr(printed, async () => {
    const output = await build({
      root: web, configFile: path.join(web, "vite.config.ts"), logLevel: "silent", customLogger: keepingLogger(said),
      build: { outDir: out, emptyOutDir: true },
    })
    await new Promise((resolve) => setImmediate(resolve)) // a warning the build's last step told is emitted on a later tick
    return output
  })
  const viteDefault = (await resolveConfig({ root: web, configFile: false, logLevel: "silent" }, "build")).build.chunkSizeWarningLimit
  const scripts = [result].flat().flatMap((output) => output.output).filter((file) => file.type === "chunk")
  assert.ok(scripts.length, "the build wrote scripts")
  const sizes = scripts.map((chunk) => [chunk.fileName, Buffer.byteLength(chunk.code)])
  const over = sizes.filter(([, bytes]) => bytes > viteDefault * BYTES_PER_KB)
  assert.deepEqual({ vite: said, node: nodeWarnings, stderr: printed, [`over ${viteDefault} kB`]: over },
    { vite: [], node: [], stderr: [], [`over ${viteDefault} kB`]: [] }, `the scripts' sizes in bytes: ${JSON.stringify(sizes)}`)
})
