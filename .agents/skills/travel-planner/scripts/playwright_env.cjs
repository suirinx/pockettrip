/**
 * Shared Playwright-core & system Chromium discovery helper for export.cjs and verify_handbook.cjs.
 * Supports Windows (Program Files + user-level %LOCALAPPDATA%), macOS, Linux, and explicit env overrides.
 */
const fs = require("node:fs");
const os = require("node:os");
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

function _trustedUserRendererNodeModules() {
  let base;
  if (process.platform === "win32") {
    const raw = (process.env.LOCALAPPDATA || "").trim();
    base = raw ? path.resolve(raw) : path.join(os.homedir(), "AppData", "Local");
  } else {
    const xdg = (process.env.XDG_CACHE_HOME || "").trim();
    base = xdg ? path.resolve(xdg) : path.join(os.homedir(), ".cache");
  }
  const nm = path.join(base, "pockettrip", "renderer", "node_modules");
  try {
    if (!fs.statSync(nm).isDirectory()) return null;
    return fs.realpathSync(nm);
  } catch {
    return null;
  }
}

function trustedUserRendererDir() {
  if (process.platform === "win32") {
    const raw = (process.env.LOCALAPPDATA || "").trim();
    const base = raw ? path.resolve(raw) : path.join(os.homedir(), "AppData", "Local");
    return path.join(base, "pockettrip", "renderer");
  }
  const xdg = (process.env.XDG_CACHE_HOME || "").trim();
  const base = xdg ? path.resolve(xdg) : path.join(os.homedir(), ".cache");
  return path.join(base, "pockettrip", "renderer");
}

function _resolveDirectFromNodeModules(root, moduleName) {
  if (!root || typeof root !== "string") return null;
  const trimmed = root.trim();
  if (!trimmed) return null;
  const resolvedRoot = path.resolve(trimmed);
  try {
    if (!fs.statSync(resolvedRoot).isDirectory()) return null;
  } catch {
    return null;
  }
  const dirs =
    path.basename(resolvedRoot) === "node_modules"
      ? [resolvedRoot]
      : [path.join(resolvedRoot, "node_modules"), resolvedRoot];
  for (const nmDir of dirs) {
    try {
      if (!fs.statSync(nmDir).isDirectory()) continue;
    } catch {
      continue;
    }
    const pkgDir = path.join(nmDir, moduleName);
    if (!fs.existsSync(path.join(pkgDir, "package.json")) && !fs.existsSync(path.join(pkgDir, "index.js"))) {
      continue;
    }
    try {
      return fs.realpathSync(pkgDir);
    } catch {
      return pkgDir;
    }
  }
  return null;
}

function playwrightRuntime() {
  // Strictly separate trusted runtime dependency discovery from the user's data workspace:
  // NEVER walk upward ancestors (Node require.resolve climbs into workspace node_modules when
  // a wheel is installed inside a workspace .venv!) and NEVER search WORKSPACE_ROOT or cwd.
  const trustedUserNm = _trustedUserRendererNodeModules();
  const candidates = [
    process.env.POCKETTRIP_NODE_MODULES,
    process.env.TRAVEL_NODE_MODULES,
    path.join(APP_ROOT, "node_modules"),
    trustedUserNm,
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
    "找不到受信任的 playwright-core。请在源码仓库执行 `npm ci`，运行 `pockettrip setup-renderer --apply` 安装到用户级缓存，或设置 POCKETTRIP_NODE_MODULES 指向受信任的 node_modules 目录。"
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
    if (envVar && String(envVar).trim()) candidates.push(path.resolve(String(envVar).trim()));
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
  if (bundled && String(bundled).trim()) candidates.push(path.resolve(String(bundled).trim()));
  const found = candidates.find((p) => p && fs.existsSync(p));
  if (!found) {
    throw new Error(
      "未检测到本机 Chrome/Edge/Chromium 浏览器，请设置 POCKETTRIP_CHROMIUM 环境变量指向浏览器路径。"
    );
  }
  return found;
}

module.exports = { APP_ROOT, WORKSPACE_ROOT, PROJECT_ROOT, trustedUserRendererDir, playwrightRuntime, browserLocation };
