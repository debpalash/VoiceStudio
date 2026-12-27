import { test } from "node:test";
import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import { join, resolve } from "node:path";
import { blockedHosts, syncFromMirrors } from "../../electron/scripts/source-mirrors.mjs";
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

const origins = [
  "download-r2.pytorch.org",
  "files.pythonhosted.org",
  "github.com",
  "pypi.org",
];
const blocked = async (get) => [...(await blockedHosts(lock, get))].sort();

test("only servers that do not answer are replaced", async () => {
  assert.deepEqual(await blocked(network(...origins, ...mirrors).get), []);
  assert.deepEqual(await blocked(network(...mirrors).get), origins);
  assert.deepEqual(await blocked(network().get), [], "no internet at all");
  assert.deepEqual(
    await blocked(network("mirrors.aliyun.com").get),
    origins,
    "a mirror that failed the check still beats a blocked server",
  );
  // Each alone, also the index and either PyTorch host.
  for (const host of origins)
    assert.deepEqual(
      await blocked(network(...origins.filter((name) => name !== host), ...mirrors).get),
      [host],
    );
});

test("each PyTorch host counts for itself", async () => {
  const wheel = (host) => `{ url = "https://${host}/whl/cpu/torch-1-py3-none-any.whl", size = 999999 }\n`;
  const both = wheel("download-r2.pytorch.org") + wheel("download.pytorch.org");
  const { get } = network("download-r2.pytorch.org", "pypi.org", ...mirrors);
  assert.deepEqual([...(await blockedHosts(both, get))], ["download.pytorch.org"]);
});

test("a slow server is kept unless its mirror is fast", async () => {
  const slow = (...hosts) => async (url) => {
    if (!hosts.includes(new URL(url).host)) return new Response(new Uint8Array(300 * 1024));
    let sent = false;
    const body = new ReadableStream({
      pull(controller) {
        if (sent) controller.error(new DOMException("timed out", "TimeoutError"));
        else controller.enqueue(new Uint8Array(64 * 1024));
        sent = true;
      },
    });
    return new Response(body);
  };
  assert.deepEqual(await blocked(slow("github.com")), ["github.com"]);
  assert.deepEqual(await blocked(slow("github.com", "gh-proxy.com")), []);
});

const attempt = (get, { failing, ...options } = {}) => {
  const calls = [];
  const result = syncFromMirrors({
    root,
    syncArgs: ["--no-group", "cuda"],
    env: {},
    log: () => {},
    get,
    run: (_command, args) => {
      calls.push(args[0]);
      return { status: args[0] === failing ? 1 : 0 };
    },
    ...options,
  });
  return { calls, result };
};

test("a mirror cannot deliver a changed build tool", async () => {
  // The right servers answer, with bytes that are not the pinned files.
  const { calls, result } = attempt(network(...mirrors).get);
  assert.equal(await result, false);
  assert.deepEqual(calls, ["lock"]);
});

test("a lock that no longer fits pyproject.toml is not installed", async () => {
  const { calls, result } = attempt(network(...mirrors).get, { failing: "lock" });
  assert.equal(await result, false);
  assert.deepEqual(calls, ["lock"]);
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
      if (args[0] === "lock") {
        assert.deepEqual(args.slice(0, 2), ["lock", "--check"]);
        assert.equal(
          readFileSync(join(copy, ".python-version"), "utf8"),
          readFileSync(join(root, ".python-version"), "utf8"),
        );
        assert.match(
          readFileSync(join(copy, "pyproject.toml"), "utf8"),
          /kittentts @ https:\/\/gh-proxy\.com\/https:\/\/github\.com/,
        );
      }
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
    ["lock", "--check", "--project"],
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
  const online = network(...mirrors);
  await attempt(online.get, { env: { UV_OFFLINE: "0" } }).result;
  assert.notDeepEqual(online.asked, [], "0 means online");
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
