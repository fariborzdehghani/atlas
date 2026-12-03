import { test } from "node:test";
import assert from "node:assert/strict";
import { resolveBasePath } from "../base-path.mjs";
for (const base of ["", "/atlas", "/apps/knowledge"]) {
  test(`normalize and derive ${base || "root"}`, () => {
    assert.equal(
      resolveBasePath({ RAG_PUBLIC_URL: "https://example.test" + base + "/" }),
      base,
    );
    assert.equal(
      resolveBasePath({
        RAG_BASE_PATH: base + "/",
        NEXT_PUBLIC_BASE_PATH: base,
      }),
      base,
    );
    assert.equal(
      resolveBasePath({
        RAG_PUBLIC_URL: "https://other.test:8443" + base,
        RAG_BASE_PATH: base,
      }),
      base,
    );
  });
}
for (const value of ["app", "//app", "/a//b", "/a/../b", "/a%2fb", "/a?b"])
  test(`reject ${value}`, () =>
    assert.throws(() => resolveBasePath({ RAG_BASE_PATH: value })));
test("reject inconsistent paths", () => {
  assert.throws(() =>
    resolveBasePath({
      RAG_PUBLIC_URL: "https://example.test/a",
      RAG_BASE_PATH: "/b",
    }),
  );
  assert.throws(() =>
    resolveBasePath({ RAG_BASE_PATH: "/a", NEXT_PUBLIC_BASE_PATH: "/b" }),
  );
});

test("URL-safe punctuation and raw URL validation", () => {
  assert.equal(
    resolveBasePath({ RAG_PUBLIC_URL: "https://example.test/apps/v2.0/~team" }),
    "/apps/v2.0/~team",
  );
  assert.throws(() =>
    resolveBasePath({ RAG_PUBLIC_URL: "https://example.test/a/../b" }),
  );
});
