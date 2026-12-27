import { test } from "node:test";
import assert from "node:assert/strict";
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import {
  selectTorchVariant,
  hasNvidiaGpu,
  requestedTorchVariant,
  torchSyncArgs,
} from "../../electron/scripts/torch-variant.mjs";
import { setupApi } from "../../scripts/setup-api.mjs";
import { needsLocalBackendSetup, prepareDev } from "../../scripts/prepare-dev.mjs";
import { uvRunArgs } from "../../scripts/dev-backend.mjs";

for (const platform of ["linux", "win32"]) {
  for (const gpu of [false, true]) {
    test(`${platform} selects ${gpu ? "CUDA" : "CPU"} before torch installation`, async () => {
      const variant = await selectTorchVariant({
        env: {},
        platform,
        arch: "x64",
        nvidiaAvailable: async () => gpu,
      });
      assert.equal(variant, gpu ? "cuda" : "cpu");
      assert.deepEqual(torchSyncArgs(variant), gpu ? [] : ["--no-group", "cuda", "--group", "cpu"]);
    });
  }
}

test("macOS preserves MPS-capable native wheels without querying NVIDIA", async () => {
  assert.equal(
    await selectTorchVariant({
      env: {},
      platform: "darwin",
      arch: "arm64",
      nvidiaAvailable: () => {
        throw Error("unexpected probe");
      },
    }),
    "native",
  );
});

for (const variant of ["cpu", "cuda", "rocm"]) {
  test(`honors explicit ${variant} without probing`, async () => {
    assert.equal(
      await selectTorchVariant({
        env: { OMNIVOICE_TORCH_VARIANT: ` ${variant.toUpperCase()} ` },
        platform: "linux",
        arch: "x64",
        nvidiaAvailable: () => {
          throw Error("unexpected probe");
        },
      }),
      variant,
    );
  });
}

test("explicit compute CPU selects CPU wheels, with explicit wheel choice taking precedence", async () => {
  const options = {
    platform: "linux",
    arch: "x64",
    nvidiaAvailable: () => {
      throw Error("unexpected probe");
    },
  };
  assert.equal(await selectTorchVariant({ ...options, env: { OMNIVOICE_DEVICE: " cpu " } }), "cpu");
  assert.equal(
    await selectTorchVariant({
      ...options,
      env: { OMNIVOICE_DEVICE: "cpu", OMNIVOICE_TORCH_VARIANT: "cuda" },
    }),
    "cuda",
  );
  assert.throws(() => requestedTorchVariant({ OMNIVOICE_TORCH_VARIANT: "typo" }), /must be/);
});

test("source setup syncs the locked CPU graph and post-install cannot re-sync CUDA", async () => {
  const calls = [];
  let repaired = false;
  const env = { OMNIVOICE_TORCH_VARIANT: "cpu" };
  assert.equal(
    await setupApi({
      env,
      platform: "linux",
      arch: "x64",
      selectVariant: async () => "cpu",
      log: () => {},
      repairNativeLibraries: async () => {
        repaired = true;
      },
      run: (cmd, args, options) => {
        if (args[0] === "run") assert.equal(repaired, true);
        calls.push([cmd, args, options]);
        return { status: 0 };
      },
    }),
    0,
  );
  assert.deepEqual(
    calls.map(([cmd, args]) => [cmd, ...args]),
    [
      ["uv", "sync", "--locked", "--no-group", "cuda", "--group", "cpu"],
      ["uv", "run", "--no-sync", "python", "scripts/setup.py"],
    ],
  );
  assert.equal(calls[0][2].env, env);
  assert.equal(calls[0][2].cwd, calls[1][2].cwd);
});

test("failed dependency sync never continues into setup or reports success", async () => {
  let count = 0;
  assert.equal(
    await setupApi({
      selectVariant: async () => "cpu",
      log: () => {},
      useMirrors: async () => false,
      repairNativeLibraries: async () => {},
      run: () => {
        count++;
        return { status: 9 };
      },
    }),
    9,
  );
  assert.equal(count, 1);
  await assert.rejects(
    setupApi({
      selectVariant: async () => "cpu",
      log: () => {},
      repairNativeLibraries: async () => {},
      run: () => ({ error: Error("uv missing") }),
    }),
    /uv missing/,
  );
});

test("an Intel Mac stops before syncing and names the remote-backend path (#3584)", async () => {
  let ran = false;
  await assert.rejects(
    setupApi({
      platform: "darwin",
      arch: "x64",
      selectVariant: async () => "native",
      log: () => {},
      repairNativeLibraries: async () => {},
      run: () => {
        ran = true;
        return { status: 0 };
      },
    }),
    /Intel Macs cannot install the local backend[\s\S]*backend on another computer/,
  );
  assert.equal(ran, false);
});

function sourceFixture(t) {
  const checkout = mkdtempSync(join(tmpdir(), "vs-source-"));
  t.after(() => rmSync(checkout, { recursive: true, force: true }));
  return { home: checkout, checkout, env: {}, platform: "linux", arch: "x64" };
}

test("root dev prepares the API before launch", (t) => {
  const pkg = JSON.parse(readFileSync(new URL("../../package.json", import.meta.url), "utf8"));
  assert.equal(pkg.scripts["setup:api"], "node scripts/setup-api.mjs");
  // Without this a fresh checkout opens to "the Python environment is
  // incomplete" (#4947). `start` only runs an app that was already built.
  assert.equal(pkg.scripts.predev, "node scripts/prepare-dev.mjs");
  assert.equal(pkg.scripts.predesktop, "node scripts/prepare-dev.mjs --api-optional");
  for (const name of ["dev:desktop", "desktop-prod"])
    assert.equal(pkg.scripts[`pre${name}`], "node scripts/prepare-dev.mjs --api-only", name);

  const calls = [];
  assert.equal(
    prepareDev({
      ...sourceFixture(t),
      run(command, args) {
        calls.push([command, ...args]);
        return { status: 0 };
      },
    }),
    0,
  );
  assert.deepEqual(calls, [
    ["bun", "install"],
    ["bun", "run", "setup:api"],
  ]);
});

test("a failed API setup stops dev but not a desktop launch", (t) => {
  const opts = sourceFixture(t);
  const prepare = (requireApi, failing, signal = null) =>
    prepareDev({
      ...opts,
      requireApi,
      log() {},
      run: (_command, args) => ({ status: args.includes(failing) ? (signal ? null : 3) : 0, signal }),
    });
  assert.equal(prepare(true, "setup:api"), 3);
  assert.equal(prepare(false, "setup:api"), 0);
  assert.equal(prepare(false, "install"), 3);
  assert.equal(prepare(false, "setup:api", "SIGINT"), 1); // Ctrl+C still stops
});

test("source launch honors a Python selection made during bun install", (t) => {
  const opts = sourceFixture(t);
  const profile = join(opts.home, ".config", "VoiceStudio");
  const commands = [];
  prepareDev({
    ...opts,
    log() {},
    run(_command, args) {
      commands.push(args);
      mkdirSync(profile, { recursive: true });
      writeFileSync(join(profile, "python-runtime-selection.json"),
        JSON.stringify({ pythonPath: join(opts.checkout, ".venv/bin/python") }));
      return { status: 0 };
    },
  });
  assert.deepEqual(commands, [["install"]]);
});

test("API-only desktop hooks leave existing JavaScript dependencies alone", (t) => {
  const commands = [];
  prepareDev({
    ...sourceFixture(t),
    install: false,
    run(_command, args) {
      commands.push(args);
      return { status: 0 };
    },
  });
  assert.deepEqual(commands, [["run", "setup:api"]]);
});

test("the setup command handles an unsupported inherited PyTorch variant", (t) => {
  const opts = sourceFixture(t);
  opts.env.OMNIVOICE_TORCH_VARIANT = "cu126";
  for (const requireApi of [true, false]) {
    const status = prepareDev({
      ...opts,
      install: false,
      requireApi,
      log() {},
      run: () => ({ status: 1 }),
    });
    assert.equal(status, requireApi ? 1 : 0);
  }
});

test("Windows source ZIP repairs a partial environment in its own folder (#4947)", (t) => {
  const opts = sourceFixture(t);
  const checkout = join(opts.home, "Téléchargements", "VoiceStudio-main", "VoiceStudio-main");
  const scripts = join(checkout, ".venv", "Scripts");
  mkdirSync(scripts, { recursive: true });
  writeFileSync(join(scripts, "python.exe"), "");
  const commands = [];
  const status = prepareDev({
    ...opts,
    checkout,
    platform: "win32",
    bun: "bun.exe",
    run(command, args, { cwd }) {
      assert.equal(cwd, checkout);
      commands.push([command, ...args]);
      return { status: 0 };
    },
  });
  assert.equal(status, 0);
  assert.deepEqual(commands, [["bun.exe", "install"], ["bun.exe", "run", "setup:api"]]);
});

test("root dev leaves external-backend and Intel Mac launches usable", () => {
  assert.equal(needsLocalBackendSetup({ env: { VOICESTUDIO_SKIP_BACKEND: "1" } }), false);
  assert.equal(needsLocalBackendSetup({ env: { OMNIVOICE_BACKEND_CMD: '["python"]' } }), false);
  assert.equal(needsLocalBackendSetup({ env: {}, platform: "darwin", arch: "x64" }), false);
});

for (const [platform, profile] of [
  ["darwin", "Library/Application Support"],
  ["win32", "Roaming"],
  ["linux", "config"],
]) {
  test(`source launch respects saved remote and interpreter choices on ${platform}`, (t) => {
    const opts = sourceFixture(t);
    opts.platform = platform;
    opts.arch = platform === "darwin" ? "arm64" : "x64";
    const base = join(opts.home, profile);
    if (platform === "win32") opts.env.APPDATA = base;
    if (platform === "linux") opts.env.XDG_CONFIG_HOME = base;
    const dir = join(base, "VoiceStudio");
    mkdirSync(dir, { recursive: true });
    const remote = join(dir, "remote-backend.json");
    const selection = join(dir, "python-runtime-selection.json");
    const commands = () => {
      const calls = [];
      prepareDev({
        ...opts,
        log() {},
        run(_command, args) {
          calls.push(args);
          return { status: 0 };
        },
      });
      return calls;
    };
    writeFileSync(remote, JSON.stringify({ url: "https://gpu-box:3900" }));
    assert.deepEqual(commands(), [["install"]]);
    writeFileSync(remote, JSON.stringify({ url: null }));
    writeFileSync(selection, JSON.stringify({ pythonPath: join(opts.checkout, ".venv/bin/python") }));
    assert.deepEqual(commands(), [["install"]]);
    writeFileSync(selection, "{");
    writeFileSync(remote, JSON.stringify({ url: "file:///invalid" }));
    assert.deepEqual(commands(), [["install"], ["run", "setup:api"]]);
  });
}

for (const [platform, lib] of [["linux", "lib/python3.11"], ["win32", "Lib"]]) {
  test(`automatic source launch preserves installed ROCm on ${platform}`, (t) => {
    const opts = { ...sourceFixture(t), platform };
    const torch = join(opts.checkout, ".venv", lib, "site-packages/torch");
    mkdirSync(torch, { recursive: true });
    writeFileSync(join(torch, "version.py"), "hip: Optional[str] = '7.1.0'");
    assert.equal(needsLocalBackendSetup(opts), false);
    assert.equal(needsLocalBackendSetup({ ...opts, env: { OMNIVOICE_TORCH_VARIANT: "cpu" } }), true);
    writeFileSync(join(torch, "version.py"), "hip: Optional[str] = None");
    assert.equal(needsLocalBackendSetup(opts), true);
  });
}

test("every backend restart preserves the chosen CPU environment", () => {
  for (const variant of ["", "auto", "cpu", "cuda", "rocm"]) {
    assert.ok(uvRunArgs({ OMNIVOICE_TORCH_VARIANT: variant }).includes("--no-sync"));
  }
});

for (const platform of ["darwin", "linux"]) {
  for (const variant of ["auto", "cpu", "cuda"]) {
    test(`${platform} ARM64 keeps native wheels with ${variant}`, async () => {
      assert.equal(
        await selectTorchVariant({
          env: { OMNIVOICE_TORCH_VARIANT: variant },
          platform,
          arch: "arm64",
          nvidiaAvailable: () => {
            throw Error("unexpected probe");
          },
        }),
        "native",
      );
    });
  }
}

test("Windows ROCm opt-in preserves the explicit recipe regardless of NVIDIA", async () => {
  for (const hasGpu of [false, true]) {
    assert.equal(
      await selectTorchVariant({
        env: { OMNIVOICE_TORCH_VARIANT: "rocm" },
        platform: "win32",
        arch: "x64",
        nvidiaAvailable: async () => hasGpu,
      }),
      "rocm",
    );
  }
  assert.equal(requestedTorchVariant({ OMNIVOICE_TORCH_VARIANT: "default" }), "cuda");
});

test("Windows ARM64 selects CPU wheels and an emulated x64 Python", async () => {
  assert.equal(
    await selectTorchVariant({
      env: {},
      platform: "win32",
      arch: "arm64",
      nvidiaAvailable: () => {
        throw Error("unexpected probe");
      },
    }),
    "cpu",
  );
  const calls = [];
  await setupApi({
    env: {},
    platform: "win32",
    arch: "arm64",
    log: () => {},
    repairNativeLibraries: async () => {},
    run: (_command, args) => {
      calls.push(args);
      return { status: 0 };
    },
  });
  assert.deepEqual(calls[0], [
    "sync",
    "--locked",
    "--no-group",
    "cuda",
    "--group",
    "cpu",
    "--python",
    "cpython-3.11-windows-x86_64",
  ]);
  assert.deepEqual(calls[1], ["run", "--no-sync", "python", "scripts/setup.py"]);
});

test("native library repair failure stops before Python post-install", async () => {
  const calls = [];
  await assert.rejects(
    setupApi({
      selectVariant: async () => "cpu",
      log: () => {},
      repairNativeLibraries: async () => {
        throw Error("native repair failed");
      },
      run: (_command, args) => {
        calls.push(args);
        return { status: 0 };
      },
    }),
    /native repair failed/,
  );
  assert.equal(calls.length, 1);
});

test("an installed NVIDIA driver preserves CUDA when nvidia-smi is not on PATH", async () => {
  for (const platform of ["linux", "win32"]) {
    assert.equal(
      await hasNvidiaGpu({
        platform,
        exists: () => true,
        run: () => {
          throw Error("driver paths already proved NVIDIA");
        },
      }),
      true,
    );
  }
});

test("NVIDIA probe errors and empty GPU lists fall back to CPU", async () => {
  for (const [error, stdout, expected] of [
    [null, "NVIDIA test GPU\n", true],
    [null, "\n", false],
    [Error("not installed"), "", false],
    [Error("timed out"), "partial output", false],
  ]) {
    assert.equal(
      await hasNvidiaGpu({
        platform: "linux",
        exists: () => false,
        run: (_command, _args, _options, callback) => callback(error, stdout),
      }),
      expected,
    );
  }
});

test("setup heals the checkout .venv before every uv call and survives a failed heal (#1783)", async () => {
  const order = [];
  let heals = 0;
  assert.equal(
    await setupApi({
      platform: "linux",
      arch: "x64",
      selectVariant: async () => "cpu",
      log: () => {},
      repairNativeLibraries: async () => {},
      healPthFiles: async (venv) => {
        assert.match(venv, /[\\/]\.venv$/);
        order.push("heal");
        if (++heals === 2) throw new Error("read-only");
        return [];
      },
      run: (_cmd, args) => {
        order.push(args[0]);
        return { status: 0 };
      },
    }),
    0,
  );
  assert.deepEqual(order, ["heal", "sync", "heal", "run"]);
});
