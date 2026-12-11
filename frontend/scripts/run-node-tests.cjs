/**
 * Runs the frontend's plain unit tests (tests/**\/*.test.ts[x]) with node's own
 * test runner — Space has no JS test runner, and these are the Manus PCA Network
 * tests ported as-is. sucrase (devDependency) strips TypeScript/JSX on require;
 * the `@/` alias resolves to the frontend root like tsconfig's `paths`.
 *
 *   node scripts/run-node-tests.cjs          (also run by backend pytest:
 *                                             tests/test_pca_network.py)
 */
const fs = require("node:fs")
const path = require("node:path")
const Module = require("node:module")
const { addHook } = require("sucrase/dist/register")

const root = path.resolve(__dirname, "..")
const resolveFilename = Module._resolveFilename
Module._resolveFilename = function (request, ...rest) {
  const mapped = request.startsWith("@/") ? path.join(root, request.slice(2)) : request
  return resolveFilename.call(this, mapped, ...rest)
}
addHook(".ts", { transforms: ["imports", "typescript"] })
addHook(".tsx", { transforms: ["imports", "typescript", "jsx"], jsxRuntime: "automatic", production: true })

function collect(dir) {
  return fs.readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const full = path.join(dir, entry.name)
    if (entry.isDirectory()) return collect(full)
    return /\.test\.tsx?$/.test(entry.name) ? [full] : []
  })
}

const files = collect(path.join(root, "tests"))
if (!files.length) {
  console.error("no tests found under frontend/tests")
  process.exit(1)
}
for (const file of files) require(file)
