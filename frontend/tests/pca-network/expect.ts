/**
 * The handful of vitest `expect` matchers the Manus tests use, on node:assert —
 * so the ORIGINAL test bodies run unchanged under `node --test` and Space needs
 * no JS test runner (scripts/run-node-tests.cjs).
 */
import assert from "node:assert/strict"

import { it as nodeIt } from "node:test"

export { describe } from "node:test"

type TestFn = () => void | Promise<void>

/** node:test `it` plus vitest's `it.each(values)(name with %s, fn)`. */
export const it = Object.assign((name: string, fn: TestFn) => nodeIt(name, fn), {
  each:
    <T>(values: readonly T[]) =>
    (name: string, fn: (value: T) => void | Promise<void>) => {
      for (const value of values) nodeIt(name.replace("%s", String(value)), () => fn(value))
    },
})

function matchers(actual: unknown, negate: boolean) {
  const check = (ok: boolean, message: string) =>
    assert.ok(negate ? !ok : ok, negate ? `NOT ${message}` : message)
  const fmt = (v: unknown) => JSON.stringify(v)?.slice(0, 200)
  return {
    toBe: (expected: unknown) =>
      check(Object.is(actual, expected), `expected ${fmt(actual)} to be ${fmt(expected)}`),
    toEqual: (expected: unknown) => {
      let equal = true
      try {
        assert.deepStrictEqual(actual, expected)
      } catch {
        equal = false
      }
      check(equal, `expected ${fmt(actual)} to equal ${fmt(expected)}`)
    },
    toContain: (item: unknown) => {
      const has =
        typeof actual === "string"
          ? actual.includes(String(item))
          : Array.isArray(actual) && actual.includes(item)
      check(has, `expected ${fmt(actual)} to contain ${fmt(item)}`)
    },
    toHaveLength: (length: number) => {
      const got = (actual as { length?: number } | null)?.length
      check(got === length, `expected length ${length}, got ${got}`)
    },
    toBeGreaterThan: (n: number) => check((actual as number) > n, `expected ${fmt(actual)} > ${n}`),
    toBeLessThan: (n: number) => check((actual as number) < n, `expected ${fmt(actual)} < ${n}`),
  }
}

export function expect(actual: unknown) {
  return { ...matchers(actual, false), not: matchers(actual, true) }
}
