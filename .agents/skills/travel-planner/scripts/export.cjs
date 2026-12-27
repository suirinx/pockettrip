/**
 * Project-local Playwright-core PDF & PNG rasterizer.
 * Uses local node_modules/playwright-core + system Chrome/Edge.
 * Blocks external HTTP(S) during local rendering to guarantee offline determinism.
 */
const crypto = require("node:crypto");
const fs = require("node:fs");
const path = require("node:path");
const { WORKSPACE_ROOT, playwrightRuntime, browserLocation } = require("./playwright_env.cjs");

let _cachedRealWorkspaceRoot = null;
function getRealWorkspaceRoot() {
  if (_cachedRealWorkspaceRoot) return _cachedRealWorkspaceRoot;
  _cachedRealWorkspaceRoot = fs.realpathSync(WORKSPACE_ROOT);
  return _cachedRealWorkspaceRoot;
}

function _normCase(p) {
  return process.platform === "win32" ? p.toLowerCase() : p;
}

function _isWithin(child, parent) {
  const rel = path.relative(_normCase(parent), _normCase(child));
  return rel === "" || (!rel.startsWith("..") && !path.isAbsolute(rel));
}

function _sleepSync(ms) {
  const arr = new Int32Array(new SharedArrayBuffer(4));
  Atomics.wait(arr, 0, 0, ms);
}

function _renameWithRetry(src, dst) {
  const retryCodes = new Set(["EPERM", "EBUSY", "EACCES"]);
  for (let attempt = 0; attempt < 10; attempt++) {
    try {
      fs.renameSync(src, dst);
      return;
    } catch (err) {
      if (!err || !retryCodes.has(err.code) || attempt === 9) throw err;
      _sleepSync(40 * (attempt + 1));
    }
  }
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
  const realWorkspaceRoot = getRealWorkspaceRoot();
  const allowedRoot = path.resolve(allowedRootRaw || WORKSPACE_ROOT);
  const realAllowedRoot = fs.realpathSync(allowedRoot);
  if (!_isWithin(realAllowedRoot, realWorkspaceRoot)) {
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
    if (!_isWithin(realParent, realAllowedRoot) || !_isWithin(realParent, realWorkspaceRoot)) {
      throw new Error(`导出父目录解析后越出项目边界：${path.basename(targetAbs)}`);
    }
  }
  return { targetAbs, parentDir, realAllowedRoot };
}

async function run() {
  if (process.argv[2] === "--check") {
    const chromium = playwrightRuntime();
    const exe = browserLocation(chromium);
    console.log(JSON.stringify({ ok: true, browser: exe }));
    return;
  }
  if (process.argv[2] === "--smoke") {
    const chromium = playwrightRuntime();
    const executablePath = browserLocation(chromium);
    const launchArgs = ["--disable-gpu"];
    if (process.platform === "linux") launchArgs.push("--no-sandbox");
    const browser = await chromium.launch({ executablePath, headless: true, args: launchArgs });
    try {
      const ctx = await browser.newContext({ viewport: { width: 390, height: 600 } });
      const page = await ctx.newPage();
      await page.setContent("<!doctype html><html><head><title>PocketTrip Smoke</title></head><body><h1>OK</h1></body></html>");
      const title = await page.title();
      await ctx.close();
      console.log(JSON.stringify({ ok: title === "PocketTrip Smoke", browser: executablePath, smoke: true, title }));
    } finally {
      await browser.close();
    }
    return;
  }

  const jobs = JSON.parse(fs.readFileSync(process.argv[2], "utf8"));
  const envConc = Number.parseInt(String(process.env.POCKETTRIP_EXPORT_CONCURRENCY || "2"), 10);
  const rawConcurrency = Number.isFinite(envConc) && envConc >= 1 ? Math.min(4, envConc) : 2;
  // Pre-validate job targets BEFORE launching Chromium (fail fast & zero leaked browser processes).
  const preparedJobs = jobs.map((job, jobIdx) => {
    if (!job || typeof job.url !== "string" || !/^file:\/\//i.test(job.url)) {
      throw new Error("导出任务仅允许本地 file:// URL。");
    }
    const { targetAbs, parentDir } = assertSafeTarget(job.target, job.allowedRoot);
    const scale = Number.isFinite(Number(job.scale)) && Number(job.scale) > 0 ? Number(job.scale) : 1;
    const locale = typeof job.locale === "string" && job.locale.trim() ? job.locale.trim() : "zh-CN";
    return { job, jobIdx, targetAbs, parentDir, scale, locale };
  });
  const seenTargets = new Set();
  let hasDuplicateTargets = false;
  for (const item of preparedJobs) {
    const k = _normCase(item.targetAbs);
    if (seenTargets.has(k)) {
      hasDuplicateTargets = true;
      break;
    }
    seenTargets.add(k);
  }
  const concurrency = hasDuplicateTargets ? 1 : Math.min(rawConcurrency, Math.max(1, preparedJobs.length));

  const chromium = playwrightRuntime();
  const executablePath = browserLocation(chromium);
  const launchArgs = ["--disable-gpu"];
  if (process.platform === "linux") launchArgs.push("--no-sandbox");
  const browser = await chromium.launch({
    executablePath,
    headless: true,
    args: launchArgs,
  });

  const contexts = new Map();
  async function acquirePageFor(scale, locale) {
    const key = `${scale}|${locale}`;
    let entry = contexts.get(key);
    if (!entry) {
      const contextPromise = browser.newContext({
        deviceScaleFactor: scale,
        locale,
      });
      entry = { contextPromise, context: null, idlePages: [] };
      contexts.set(key, entry);
      entry.context = await contextPromise;
    } else if (!entry.context) {
      entry.context = await entry.contextPromise;
    }
    if (entry.idlePages.length > 0) {
      return { key, page: entry.idlePages.pop() };
    }
    const page = await entry.context.newPage();
    await page.route(/^https?:\/\//i, (route) => route.abort());
    return { key, page };
  }
  function releasePageFor(key, page) {
    const entry = contexts.get(key);
    if (entry && page) entry.idlePages.push(page);
  }

  async function executeJob(item) {
    const { job, jobIdx, targetAbs, parentDir, scale, locale } = item;
    fs.mkdirSync(parentDir, { recursive: true });
    // Re-verify parent & target after mkdir (blocks race / pre-existing symlink)
    assertSafeTarget(targetAbs, job.allowedRoot);

    const acquired = await acquirePageFor(scale, locale);
    const page = acquired.page;
    const ext = job.kind === "pdf" ? "pdf" : "png";
    const uniq = crypto.randomBytes(6).toString("hex");
    const tmpTarget = path.join(parentDir, `.export-${process.pid}-${jobIdx}-${uniq}.tmp.${ext}`);
    let tmpCreated = false;
    try {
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
      assertSafeTarget(tmpTarget, job.allowedRoot);
      if (job.kind === "pdf") {
        tmpCreated = true;
        await page.pdf({
          path: tmpTarget,
          format: "A4",
          printBackground: true,
          preferCSSPageSize: true,
        });
      } else {
        tmpCreated = true;
        await page.screenshot({
          path: tmpTarget,
          type: "png",
          fullPage: job.kind === "map" || job.kind === "poster",
          animations: "disabled",
        });
      }
      // Final check right before atomic swap (Windows AV/indexer retry)
      assertSafeTarget(targetAbs, job.allowedRoot);
      _renameWithRetry(tmpTarget, targetAbs);
      tmpCreated = false;
    } catch (err) {
      if (tmpCreated) {
        try { fs.unlinkSync(tmpTarget); } catch {}
      }
      throw err;
    } finally {
      releasePageFor(acquired.key, page);
    }
  }

  try {
    let cursor = 0;
    let firstErr = null;
    async function worker() {
      while (!firstErr) {
        const myIdx = cursor++;
        if (myIdx >= preparedJobs.length) return;
        try {
          await executeJob(preparedJobs[myIdx]);
        } catch (err) {
          if (!firstErr) firstErr = err;
          return;
        }
      }
    }
    const workers = Array.from({ length: concurrency }, () => worker());
    await Promise.all(workers);
    if (firstErr) throw firstErr;
  } finally {
    for (const entry of contexts.values()) {
      try {
        const c = entry.context || (await entry.contextPromise);
        if (c) await c.close();
      } catch {}
    }
    await browser.close();
  }
}

run().catch((err) => {
  console.error(err.message || err);
  process.exitCode = 1;
});
