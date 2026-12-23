import { spawnSync } from "node:child_process";
import { readdirSync, readFileSync } from "node:fs";
import { homedir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { bunCommand, explainBunError } from "../electron/scripts/bun-command.mjs";
import { assertSupportedNode } from "../electron/scripts/node-version.mjs";
import {
  loadRemoteBackend,
  PYTHON_SELECTION_FILE,
  readPythonSelection,
} from "../electron/scripts/backend-selection.mjs";
import { requestedTorchVariant } from "../electron/scripts/torch-variant.mjs";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "..");

// Match app.getPath("userData") after Electron sets the product name.
function profileDirectory(home, platform, env) {
  const { productName } = JSON.parse(readFileSync(join(root, "config/app.json"), "utf8"));
  if (platform === "darwin") return join(home, "Library/Application Support", productName);
  if (platform === "win32") return join(env.APPDATA || join(home, "AppData/Roaming"), productName);
  return join(env.XDG_CONFIG_HOME || join(home, ".config"), productName);
}

// Inspect wheel metadata without importing torch or initializing the driver.
// An automatic locked sync would replace hand-installed ROCm with CPU or CUDA.
function hasRocmTorch(venv, platform) {
  const lib = join(venv, platform === "win32" ? "Lib" : "lib");
  let dirs = [""];
  if (platform === "linux") {
    try {
      dirs = readdirSync(lib).filter((name) => name.startsWith("python"));
    } catch {
      return false;
    }
  }
  return dirs.some((name) => {
    try {
      const version = readFileSync(join(lib, name, "site-packages/torch/version.py"), "utf8");
      return /^hip(?:\s*:[^=\n]+)?\s*=\s*['"][^'"]+['"]/m.test(version);
    } catch {
      return false;
    }
  });
}

export function needsLocalBackendSetup({
  env = process.env,
  platform = process.platform,
  arch = process.arch,
  home = homedir(),
  checkout = root,
} = {}) {
  if (String(env.OMNIVOICE_BACKEND_CMD ?? "").trim()) return false;
  if (env.VOICESTUDIO_SKIP_BACKEND === "1") return false;
  if (platform === "darwin" && arch === "x64") return false;
  const profile = profileDirectory(home, platform, env);
  if (loadRemoteBackend(join(profile, "remote-backend.json"))) return false;
  if (readPythonSelection(join(profile, PYTHON_SELECTION_FILE))) return false;
  if (platform !== "linux" && platform !== "win32") return true;
  const venv = resolve(checkout, env.UV_PROJECT_ENVIRONMENT || ".venv");
  let variant;
  try {
    variant = requestedTorchVariant(env);
  } catch {
    // setup:api reports invalid variants. Let the launcher's normal
    // required/optional setup policy decide whether to stop.
    return true;
  }
  return variant !== "auto" || !hasRocmTorch(venv, platform);
}

/** Validate Node before installing dependencies and preparing a local backend. */
export function prepareDev({
  nodeVersion = process.versions.node,
  env = process.env,
  platform = process.platform,
  arch = process.arch,
  home = homedir(),
  checkout = root,
  run = spawnSync,
  log = console.log,
  bun = bunCommand({ env, platform }),
  // The desktop commands still open the app when the API setup fails: it may use
  // a saved remote backend, and otherwise its setup screen names the problem.
  requireApi = true,
  install = true,
} = {}) {
  assertSupportedNode(nodeVersion);
  function execute(args) {
    const result = run(bun, args, { cwd: checkout, env, stdio: "inherit" });
    if (result.error) throw explainBunError(result.error);
    return result;
  }
  if (install) {
    const result = execute(["install"]);
    if (result.status !== 0) return result.status ?? 1;
  }
  // A running instance can change the selected interpreter during installation.
  if (!needsLocalBackendSetup({ env, platform, arch, home, checkout })) {
    log("[dev] Skipping local API setup to preserve the configured backend.");
    return 0;
  }
  const result = execute(["run", "setup:api"]);
  if (result.status !== 0) {
    if (requireApi || result.signal) return result.status ?? 1;
    log("[dev] Local API setup failed. See the error above and retry with `bun run setup:api`.");
  }
  return 0;
}

if (process.argv[1] && import.meta.url === pathToFileURL(resolve(process.argv[1])).href) {
  try {
    const apiOnly = process.argv.includes("--api-only");
    process.exitCode = prepareDev({
      install: !apiOnly,
      requireApi: !apiOnly && !process.argv.includes("--api-optional"),
    });
  } catch (error) {
    console.error(`[dev] ${error.message}`);
    process.exitCode = 1;
  }
}
