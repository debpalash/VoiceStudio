import { spawnSync } from "node:child_process";
import { dirname, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { bunCommand, explainBunError } from "../electron/scripts/bun-command.mjs";
import { assertSupportedNode } from "../electron/scripts/node-version.mjs";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "..");

export function needsLocalBackendSetup({
  env = process.env,
  platform = process.platform,
  arch = process.arch,
} = {}) {
  if (String(env.OMNIVOICE_BACKEND_CMD ?? "").trim()) return false;
  if (env.VOICESTUDIO_SKIP_BACKEND === "1") return false;
  return platform !== "darwin" || arch !== "x64";
}

/** Validate Node before installing dependencies and preparing a local backend. */
export function prepareDev({
  nodeVersion = process.versions.node,
  env = process.env,
  platform = process.platform,
  arch = process.arch,
  run = spawnSync,
  log = console.log,
  bun = bunCommand({ env, platform }),
  // The desktop commands still open the app when the API setup fails: it may use
  // a saved remote backend, and otherwise its setup screen names the problem.
  requireApi = true,
} = {}) {
  assertSupportedNode(nodeVersion);
  const commands = [["install"]];
  if (needsLocalBackendSetup({ env, platform, arch })) {
    commands.push(["run", "setup:api"]);
  } else {
    log("[dev] Skipping local API setup; Electron will use the configured external backend.");
  }

  for (const args of commands) {
    const result = run(bun, args, { cwd: root, env, stdio: "inherit" });
    if (result.error) throw explainBunError(result.error);
    if (result.status !== 0) {
      if (requireApi || args[0] === "install" || result.signal) return result.status ?? 1;
      log(
        "[dev] Local API setup failed; the error is above. Opening the app anyway: a saved remote backend works, a local one needs `bun run setup:api` to finish.",
      );
    }
  }
  return 0;
}

if (process.argv[1] && import.meta.url === pathToFileURL(resolve(process.argv[1])).href) {
  try {
    process.exitCode = prepareDev({ requireApi: !process.argv.includes("--api-optional") });
  } catch (error) {
    console.error(`[dev] ${error.message}`);
    process.exitCode = 1;
  }
}
