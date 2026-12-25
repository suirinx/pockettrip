/**
 * Shared Playwright-core & system Chromium discovery helper for export.cjs and verify_handbook.cjs.
 * Supports Windows (Program Files + user-level %LOCALAPPDATA%), macOS, Linux, and explicit env overrides.
 */
const fs = require("node:fs");
const path = require("node:path");

const APP_ROOT =
  path.basename(path.dirname(__dirname)) === "_bundled"
    ? path.resolve(__dirname, "..", "..")
    : path.resolve(__dirname, "..", "..", "..", "..");

const WORKSPACE_ROOT =
  process.env.POCKETTRIP_HOME && process.env.POCKETTRIP_HOME.trim()
    ? path.resolve(process.env.POCKETTRIP_HOME.trim())
    : APP_ROOT;

// PROJECT_ROOT aliases the active data workspace (POCKETTRIP_HOME when set, else APP_ROOT)
const PROJECT_ROOT = WORKSPACE_ROOT;

function _resolveDirectFromNodeModules(root, moduleName) {
  if (!root) return null;
  const resolvedRoot = path.resolve(root);
  const dirs =
    path.basename(resolvedRoot) === "node_modules"
      ? [resolvedRoot]
      : [path.join(resolvedRoot, "node_modules"), resolvedRoot];
  for (const nmDir of dirs) {
    const pkgDir = path.join(nmDir, moduleName);
    if (fs.existsSync(path.join(pkgDir, "package.json")) || fs.existsSync(path.join(pkgDir, "index.js"))) {
      return pkgDir;
    }
  }
  return null;
}

function playwrightRuntime() {
  // Strictly separate trusted runtime dependency discovery from the user's data workspace:
  // NEVER walk upward ancestors (Node require.resolve climbs into workspace node_modules when
  // a wheel is installed inside a workspace .venv!) and NEVER search WORKSPACE_ROOT or cwd.
  const candidates = [
    process.env.POCKETTRIP_NODE_MODULES,
    process.env.TRAVEL_NODE_MODULES,
    path.join(APP_ROOT, "node_modules"),
  ].filter(Boolean);

  for (const root of candidates) {
    for (const moduleName of ["playwright-core", "playwright"]) {
      const directPkg = _resolveDirectFromNodeModules(root, moduleName);
      if (directPkg) {
        return require(directPkg).chromium;
      }
    }
  }
  throw new Error(
    "找不到受信任的 playwright-core。请在源码仓库执行 `npm ci`，或设置 POCKETTRIP_NODE_MODULES 指向受信任的 node_modules 目录。"
  );
}

function browserLocation(chromium) {
  let bundled = "";
  try {
    bundled = chromium.executablePath() || "";
  } catch {
    bundled = "";
  }
  const candidates = [];
  for (const envVar of [process.env.POCKETTRIP_CHROMIUM, process.env.TRAVEL_CHROMIUM, process.env.CHROME_PATH]) {
    if (envVar && path.isAbsolute(envVar)) candidates.push(envVar);
  }
  if (process.platform === "win32") {
    const pf = process.env.ProgramFiles;
    const pf86 = process.env["ProgramFiles(x86)"];
    const localApp = process.env.LOCALAPPDATA;
    for (const base of [pf, pf86, localApp]) {
      if (!base) continue;
      candidates.push(path.join(base, "Google", "Chrome", "Application", "chrome.exe"));
      candidates.push(path.join(base, "Microsoft", "Edge", "Application", "msedge.exe"));
    }
  } else if (process.platform === "darwin") {
    candidates.push("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome");
    candidates.push("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge");
    candidates.push("/Applications/Chromium.app/Contents/MacOS/Chromium");
  } else {
    candidates.push("/usr/bin/google-chrome", "/usr/bin/chromium", "/usr/bin/chromium-browser", "/snap/bin/chromium");
  }
  if (bundled && path.isAbsolute(bundled)) candidates.push(bundled);
  const found = candidates.find((p) => p && path.isAbsolute(p) && fs.existsSync(p));
  if (!found) {
    throw new Error(
      "未检测到本机 Chrome/Edge/Chromium 浏览器，请设置 POCKETTRIP_CHROMIUM 环境变量指向浏览器绝对路径。"
    );
  }
  return found;
}

module.exports = { APP_ROOT, WORKSPACE_ROOT, PROJECT_ROOT, playwrightRuntime, browserLocation };
