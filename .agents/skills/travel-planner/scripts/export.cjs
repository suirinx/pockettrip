/**
 * Project-local Playwright-core PDF & PNG rasterizer.
 * Uses local node_modules/playwright-core + system Chrome/Edge.
 * Blocks external HTTP(S) during local rendering to guarantee offline determinism.
 */
const fs = require("node:fs");
const path = require("node:path");

const PROJECT_ROOT = path.resolve(__dirname, "..", "..", "..", "..");
const REAL_PROJECT_ROOT = fs.realpathSync(PROJECT_ROOT);

function _normCase(p) {
  return process.platform === "win32" ? p.toLowerCase() : p;
}

function _isWithin(child, parent) {
  const rel = path.relative(_normCase(parent), _normCase(child));
  return rel === "" || (!rel.startsWith("..") && !path.isAbsolute(rel));
}

function _lstatOrNull(p) {
  try {
    return fs.lstatSync(p);
  } catch (err) {
    if (err && (err.code === "ENOENT" || err.code === "ENOTDIR")) return null;
    throw err;
  }
}

/**
 * P0-G2 target boundary check:
 * - Target must stay inside allowedRoot (and inside PROJECT_ROOT).
 * - Neither the target file itself nor any ancestor inside allowedRoot may be a symlink/junction.
 * - Target must not be an existing directory.
 */
function assertSafeTarget(targetRaw, allowedRootRaw) {
  if (!targetRaw || typeof targetRaw !== "string") {
    throw new Error("导出目标路径无效。");
  }
  const allowedRoot = path.resolve(allowedRootRaw || PROJECT_ROOT);
  const realAllowedRoot = fs.realpathSync(allowedRoot);
  if (!_isWithin(realAllowedRoot, REAL_PROJECT_ROOT)) {
    throw new Error("导出根目录越出项目工作区，拒绝写入。");
  }
  const targetAbs = path.resolve(targetRaw);
  const rel = path.relative(allowedRoot, targetAbs);
  if (!rel || rel.startsWith("..") || path.isAbsolute(rel)) {
    throw new Error(`导出目标越出允许目录：${path.basename(targetAbs)}`);
  }

  // Walk every component from allowedRoot -> targetAbs (including dangling symlink targets)
  const parts = rel.split(path.sep).filter(Boolean);
  let cur = allowedRoot;
  for (let idx = 0; idx < parts.length; idx++) {
    cur = path.join(cur, parts[idx]);
    const st = _lstatOrNull(cur);
    if (!st) continue;
    if (st.isSymbolicLink()) {
      throw new Error(`拒绝写入符号链接或联接路径：${parts[idx]}`);
    }
    const isFinal = idx === parts.length - 1;
    if (isFinal && st.isDirectory()) {
      throw new Error(`导出目标是目录而非文件：${parts[idx]}`);
    }
    if (!isFinal && !st.isDirectory()) {
      throw new Error(`导出路径父级不是目录：${parts[idx]}`);
    }
  }

  const parentDir = path.dirname(targetAbs);
  if (fs.existsSync(parentDir)) {
    const realParent = fs.realpathSync(parentDir);
    if (!_isWithin(realParent, realAllowedRoot) || !_isWithin(realParent, REAL_PROJECT_ROOT)) {
      throw new Error(`导出父目录解析后越出项目边界：${path.basename(targetAbs)}`);
    }
  }
  return { targetAbs, parentDir, realAllowedRoot };
}

function playwrightRuntime() {
  const candidates = [
    path.join(PROJECT_ROOT, "node_modules"),
    process.env.TRAVEL_NODE_MODULES,
  ].filter(Boolean);

  for (const root of [...candidates, undefined]) {
    for (const moduleName of ["playwright-core", "playwright"]) {
      try {
        const opts = root ? { paths: [root, path.dirname(root)] } : undefined;
        return require(require.resolve(moduleName, opts)).chromium;
      } catch (err) {
        if (err.code !== "MODULE_NOT_FOUND") throw err;
      }
    }
  }
  throw new Error(
    "找不到项目本地 playwright-core。请在项目根目录执行 `npm install`。"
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
    if (pf) {
      candidates.push(path.join(pf, "Google", "Chrome", "Application", "chrome.exe"));
      candidates.push(path.join(pf, "Microsoft", "Edge", "Application", "msedge.exe"));
    }
    if (pf86) {
      candidates.push(path.join(pf86, "Google", "Chrome", "Application", "chrome.exe"));
      candidates.push(path.join(pf86, "Microsoft", "Edge", "Application", "msedge.exe"));
    }
  } else if (process.platform === "darwin") {
    candidates.push("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome");
    candidates.push("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge");
  } else {
    candidates.push("/usr/bin/google-chrome", "/usr/bin/chromium", "/usr/bin/chromium-browser");
  }
  if (bundled && path.isAbsolute(bundled)) candidates.push(bundled);
  const found = candidates.find((p) => p && path.isAbsolute(p) && fs.existsSync(p));
  if (!found) {
    throw new Error("未检测到本机 Chrome/Edge/Chromium 浏览器，请设置 POCKETTRIP_CHROMIUM 环境变量指向浏览器绝对路径。");
  }
  return found;
}

async function run() {
  if (process.argv[2] === "--check") {
    const chromium = playwrightRuntime();
    const exe = browserLocation(chromium);
    console.log(JSON.stringify({ ok: true, browser: exe }));
    return;
  }

  const jobs = JSON.parse(fs.readFileSync(process.argv[2], "utf8"));
  const chromium = playwrightRuntime();
  const executablePath = browserLocation(chromium);
  const launchArgs = ["--disable-gpu"];
  if (process.platform === "linux") launchArgs.push("--no-sandbox");
  const browser = await chromium.launch({
    executablePath,
    headless: true,
    args: launchArgs,
  });

  try {
    const context = await browser.newContext({
      deviceScaleFactor: 1,
      locale: "zh-CN",
    });
    const page = await context.newPage();
    await page.route(/^https?:\/\//i, (route) => route.abort());

    for (let jobIdx = 0; jobIdx < jobs.length; jobIdx++) {
      const job = jobs[jobIdx];
      if (!job || typeof job.url !== "string" || !/^file:\/\//i.test(job.url)) {
        throw new Error("导出任务仅允许本地 file:// URL。");
      }
      const { targetAbs, parentDir } = assertSafeTarget(job.target, job.allowedRoot);
      fs.mkdirSync(parentDir, { recursive: true });
      // Re-verify parent & target after mkdir (blocks race / pre-existing symlink)
      assertSafeTarget(targetAbs, job.allowedRoot);

      const scale = job.scale || 1;
      if (scale !== 1) {
        // Re-create page only when DPR changes
      }
      await page.setViewportSize({ width: job.width, height: job.height });
      await page.goto(job.url, { waitUntil: "load" });
      await page.evaluate(async () => {
        if (document.fonts && document.fonts.ready) await document.fonts.ready;
        await Promise.all(
          [...document.images].map((img) =>
            img.complete ? img.decode().catch(() => {}) : new Promise((r) => { img.onload = img.onerror = r; })
          )
        );
        await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)));
      });
      const ext = job.kind === "pdf" ? "pdf" : "png";
      const tmpTarget = path.join(parentDir, `.export-${process.pid}-${jobIdx}.tmp.${ext}`);
      assertSafeTarget(tmpTarget, job.allowedRoot);
      try {
        if (job.kind === "pdf") {
          await page.pdf({
            path: tmpTarget,
            format: "A4",
            printBackground: true,
            preferCSSPageSize: true,
          });
        } else {
          await page.screenshot({
            path: tmpTarget,
            type: "png",
            fullPage: job.kind === "map" || job.kind === "poster",
            animations: "disabled",
          });
        }
        // Final check right before atomic swap
        assertSafeTarget(targetAbs, job.allowedRoot);
        fs.renameSync(tmpTarget, targetAbs);
      } catch (err) {
        try { fs.unlinkSync(tmpTarget); } catch {}
        throw err;
      }
    }
  } finally {
    await browser.close();
  }
}

run().catch((err) => {
  console.error(err.message || err);
  process.exitCode = 1;
});
