import { test } from "node:test";
import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import { join, resolve } from "node:path";
import { blockedFamilies, syncFromMirrors } from "../../electron/scripts/source-mirrors.mjs";
import { setupApi } from "../../scripts/setup-api.mjs";

const root = resolve(import.meta.dirname, "../..");
const lock = readFileSync(join(root, "uv.lock"), "utf8");
const pins = readFileSync(join(root, "electron/scripts/build-tools.json"), "utf8");

/** Servers that answer with enough bytes; every other host refuses. */
const network = (...up) => {
  const asked = [];
  const get = async (url) => {
    const host = new URL(url).host;
    asked.push(host);
    if (!up.includes(host)) throw new TypeError("fetch failed");
    return new Response(new Uint8Array(300 * 1024));
  };
  return { asked, get };
};
const mirrors = ["mirrors.aliyun.com", "gh-proxy.com"];

test("only servers that do not answer are replaced", async () => {
  const all = ["files.pythonhosted.org", "download-r2.pytorch.org", "download.pytorch.org", "github.com"];
  assert.deepEqual([...(await blockedFamilies(lock, network(...all, ...mirrors).get))], []);
  assert.deepEqual([...(await blockedFamilies(lock, network(...mirrors).get))].sort(), [
    "github",
    "pypi",
    "pytorch",
  ]);
  assert.deepEqual(
    [...(await blockedFamilies(lock, network(...all.slice(1), ...mirrors).get))],
    ["pypi"],
  );
  assert.deepEqual([...(await blockedFamilies(lock, network().get))], [], "no internet at all");
  assert.deepEqual(
    [...(await blockedFamilies(lock, network("mirrors.aliyun.com").get))].sort(),
    ["github", "pypi", "pytorch"],
    "a mirror too slow for the check still beats a blocked server",
  );
});

const attempt = (get, options = {}) => {
  const calls = [];
  const result = syncFromMirrors({
    root,
    syncArgs: ["--no-group", "cuda"],
    env: {},
    log: () => {},
    get,
    run: (_command, args, { env }) => {
      const copy = args[args.indexOf("--project") + 1];
      calls.push({ args, env, lock: args[0] === "sync" && readFileSync(join(copy, "uv.lock"), "utf8"), copy });
      return { status: 0 };
    },
    ...options,
  });
  return { calls, result };
};

test("a mirror cannot deliver a changed build tool", async () => {
  // The right servers answer, with bytes that are not the pinned files.
  const { calls, result } = attempt(network(...mirrors).get);
  assert.equal(await result, false);
  assert.deepEqual(calls, []);
});

test("the locked files come from the mirrors and uv.lock stays as it is", async (t) => {
  const { createHash } = process.getBuiltinModule("node:crypto");
  const body = Buffer.alloc(300 * 1024, 7);
  const digest = createHash("sha256").update(body).digest("hex");
  const { syncFromMirrors: sync } = await withPins(t, digest);
  const calls = [];
  const done = await sync({
    root,
    syncArgs: ["--no-group", "cuda"],
    env: {},
    log: () => {},
    get: async (url) => {
      if (!mirrors.includes(new URL(url).host)) throw new TypeError("fetch failed");
      return new Response(body);
    },
    run: (_command, args, { env }) => {
      const copy = args[args.indexOf("--project") + 1];
      if (args[0] === "sync") {
        const staged = readFileSync(join(copy, "uv.lock"), "utf8");
        assert.doesNotMatch(staged, /url = "https:\/\/(files\.pythonhosted\.org|github\.com)/);
        assert.equal(env.UV_PROJECT_ENVIRONMENT, join(root, ".venv"));
        assert.match(env.UV_PYTHON_INSTALL_MIRROR, /^https:\/\/gh-proxy\.com\//);
      }
      calls.push([args.slice(0, 5), copy]);
      return { status: 0 };
    },
  });
  assert.equal(done, true);
  assert.deepEqual(calls.map(([args]) => args.slice(0, 3)), [
    ["sync", "--frozen", "--no-install-project"],
    ["pip", "install", "--no-deps"],
  ]);
  assert.equal(existsSync(calls[0][1]), false, "the copy is removed");
  assert.equal(readFileSync(join(root, "uv.lock"), "utf8"), lock);
});

/** The module next to a pin list whose files are the ones the test serves. */
async function withPins(t, sha256) {
  const { mkdtempSync, rmSync, writeFileSync } = process.getBuiltinModule("node:fs");
  const { tmpdir } = process.getBuiltinModule("node:os");
  const { pathToFileURL } = process.getBuiltinModule("node:url");
  const folder = mkdtempSync(join(tmpdir(), "vs-pins-"));
  t.after(() => rmSync(folder, { recursive: true, force: true }));
  writeFileSync(
    join(folder, "build-tools.json"),
    JSON.stringify(JSON.parse(pins).map((pin) => ({ ...pin, sha256 }))),
  );
  const source = readFileSync(join(root, "electron/scripts/source-mirrors.mjs"), "utf8");
  writeFileSync(join(folder, "source-mirrors.mjs"), source);
  return import(pathToFileURL(join(folder, "source-mirrors.mjs")).href);
}

test("nothing is asked when the user works offline", async () => {
  const { asked, get } = network(...mirrors);
  assert.equal(await attempt(get, { env: { UV_OFFLINE: "1" } }).result, false);
  assert.deepEqual(asked, []);
});

for (const helped of [true, false])
  test(`setup ${helped ? "goes on" : "stops"} when the mirrors ${helped ? "helped" : "did not help"}`, async () => {
    const commands = [];
    const code = await setupApi({
      env: {},
      platform: "linux",
      arch: "x64",
      selectVariant: async () => "cpu",
      log: () => {},
      repairNativeLibraries: async () => {},
      healPthFiles: async () => [],
      useMirrors: async ({ syncArgs }) => {
        commands.push(["mirrors", ...syncArgs]);
        return helped;
      },
      run: (_command, args) => {
        commands.push(args.slice(0, 1));
        return { status: args[0] === "sync" ? 2 : 0 };
      },
    });
    assert.equal(code, helped ? 0 : 2);
    assert.deepEqual(commands, [
      ["sync"],
      ["mirrors", "--no-group", "cuda", "--group", "cpu"],
      ...(helped ? [["run"]] : []),
    ]);
  });
