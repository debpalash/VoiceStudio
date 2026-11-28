import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import { join } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

import { bunCommand } from "../../electron/scripts/bun-command.mjs";
import { prepareDev } from "../../scripts/prepare-dev.mjs";

const npmBun = "C:\\Users\\me\\AppData\\Roaming\\npm\\node_modules\\bun\\bin\\bun.exe";

test("scripts started by bun run spawn that Bun, not the PATH shim", () => {
  assert.equal(bunCommand({ env: { npm_execpath: npmBun }, versions: {} }), npmBun);
  assert.equal(
    bunCommand({ env: { npm_execpath: "/home/me/.bun/bin/bun" }, versions: {} }),
    "/home/me/.bun/bin/bun",
  );
});

test("a script running inside Bun spawns its own executable", () => {
  assert.equal(bunCommand({ env: {}, versions: { bun: "1.4.2" }, execPath: npmBun }), npmBun);
});

test("other package runners and direct node launches fall back to PATH", () => {
  for (const npm_execpath of [
    undefined,
    "",
    "C:\\Program Files\\nodejs\\node_modules\\npm\\bin\\npm-cli.js",
    "/usr/lib/node_modules/pnpm/bin/pnpm.cjs",
    "C:\\bun\\bunx.exe",
  ]) {
    assert.equal(bunCommand({ env: { npm_execpath }, versions: {} }), "bun");
  }
});

test("dev setup runs the Bun that started it", () => {
  const calls = [];
  prepareDev({
    env: { npm_execpath: npmBun },
    platform: "linux",
    arch: "x64",
    run(command, args) {
      calls.push([command, ...args]);
      return { status: 0 };
    },
  });
  assert.deepEqual(calls, [
    [npmBun, "install"],
    [npmBun, "run", "setup:api"],
  ]);
});

test("a missing Bun explains how to install it", () => {
  const error = Object.assign(new Error("spawnSync bun ENOENT"), { code: "ENOENT" });
  assert.throws(
    () => prepareDev({ env: {}, platform: "linux", arch: "x64", run: () => ({ error }) }),
    /Bun was not found\. Install it from https:\/\/bun\.sh/,
  );
});

test("no script spawns a bare bun or bunx", () => {
  const root = fileURLToPath(new URL("../../", import.meta.url));
  const bare = /\b(?:spawn|spawnSync|execFile|execFileSync|run)\(\s*['"]bunx?['"]/;
  const offenders = [];
  const walk = (dir) => {
    for (const entry of readdirSync(join(root, dir), { withFileTypes: true })) {
      const path = join(dir, entry.name);
      if (entry.isDirectory()) {
        if (entry.name !== "node_modules") walk(path);
      } else if (/\.(?:mjs|cjs|js|ts)$/.test(entry.name) && !/\.test\./.test(entry.name)) {
        if (bare.test(readFileSync(join(root, path), "utf8"))) offenders.push(path);
      }
    }
  };
  for (const dir of ["scripts", "electron/scripts"]) walk(dir);
  assert.deepEqual(offenders, [], "spawn bunCommand() from electron/scripts/bun-command.mjs");
});
