import assert from "node:assert/strict";
import { test } from "node:test";

import { bundledOnlyRuntimeBlockers } from "./validate_store_foundation.mjs";

test("bundled-only rejects executable runtime downloads regardless of approval status", () => {
  const blockers = bundledOnlyRuntimeBlockers(
    [
      { id: "review", delivery: "runtime-download", status: "needs-review" },
      { id: "approved-download", delivery: "runtime-download", status: "approved" },
      { id: "excluded-model", delivery: "runtime-download", status: "not-bundled" },
      { id: "approved-bundle", delivery: "bundled", status: "approved" },
    ],
    "mac-app-store",
  );
  assert.deepEqual(
    blockers.map((component) => component.id),
    ["review", "approved-download"],
  );
});

test("bundled-only rejects bundled components that are not approved", () => {
  const blockers = bundledOnlyRuntimeBlockers(
    [
      { id: "unreviewed", delivery: "bundled", status: "needs-review" },
      { id: "blocked", delivery: "bundled", status: "blocked" },
      { id: "approved", delivery: "bundled", status: "approved" },
    ],
    "mac-app-store",
  );
  assert.deepEqual(
    blockers.map((component) => component.id),
    ["unreviewed", "blocked"],
  );
});

test("components scoped to other distributions do not block", () => {
  const blockers = bundledOnlyRuntimeBlockers(
    [
      { id: "direct-only", delivery: "runtime-download", status: "needs-review", distributions: ["direct"] },
      { id: "mas", delivery: "bundled", status: "needs-review", distributions: ["mac-app-store"] },
    ],
    "mac-app-store",
  );
  assert.deepEqual(
    blockers.map((component) => component.id),
    ["mas"],
  );
});
