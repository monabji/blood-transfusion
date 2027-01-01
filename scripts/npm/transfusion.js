#!/usr/bin/env node
"use strict";

const { spawnSync } = require("node:child_process");
const crypto = require("node:crypto");
const fs = require("node:fs");
const https = require("node:https");
const os = require("node:os");
const path = require("node:path");

const LOCAL_INSTALL = path.resolve(path.dirname(fs.realpathSync(__filename)), "../../install.sh");
const REPO = "monabji/blood-transfusion";
const args = process.argv.slice(2);

// --- shared helpers -------------------------------------------------------

function runInherited(command, commandArgs, options) {
  const result = spawnSync(command, commandArgs, { stdio: "inherit", ...options });
  if (result.error) throw result.error;
  if (result.signal) console.error(`[transfusion] ${command} stopped by ${result.signal}`);
  return result.status ?? 1;
}

function httpGet(url, redirects = 5) {
  return new Promise((resolve, reject) => {
    const req = https.get(url, { headers: { "User-Agent": "blood-transfusion-npm" } }, (res) => {
      req.setTimeout(30000, () => req.destroy(new Error(`timeout fetching ${url}`)));
      if (res.statusCode >= 300 && res.statusCode < 400 && res.headers.location) {
        const location = res.headers.location;
        res.resume();
        if (redirects <= 0) {
          resolve({ status: res.statusCode, headers: res.headers, body: Buffer.alloc(0) });
        } else {
          resolve(httpGet(new URL(location, url).href, redirects - 1));
        }
        return;
      }
      const chunks = [];
      res.on("data", (chunk) => chunks.push(chunk));
      res.on("end", () => resolve({ status: res.statusCode, headers: res.headers, body: Buffer.concat(chunks) }));
      res.on("error", reject);
    });
    req.on("error", reject);
  });
}

async function download(url, dest) {
  const res = await httpGet(url);
  if (res.status !== 200) throw new Error(`${res.status} on ${url}`);
  fs.writeFileSync(dest, res.body);
}

function sha256File(file) {
  return crypto.createHash("sha256").update(fs.readFileSync(file)).digest("hex");
}

function findExe(root, name) {
  const queue = [root];
  while (queue.length > 0) {
    const dir = queue.pop();
    let entries;
    try {
      entries = fs.readdirSync(dir, { withFileTypes: true });
    } catch {
      continue;
    }
    for (const entry of entries) {
      const full = path.join(dir, entry.name);
      if (entry.isFile() && entry.name === name) return full;
      if (entry.isDirectory()) queue.push(full);
    }
  }
  return null;
}

// --- WSL installer (original path, unchanged when WSL works) --------------

function runWslInstaller() {
  // Pass the bundled script over stdin so WSL needs no Windows path translation.
  const result = spawnSync("wsl.exe", ["-e", "sh", "-s", "--", ...args], {
    input: fs.readFileSync(LOCAL_INSTALL, "utf8").replace(/\r\n/g, "\n"),
    stdio: ["pipe", "inherit", "inherit"],
  });
  if (result.error) throw result.error;
  if (result.signal) console.error(`[transfusion] Installer stopped by ${result.signal}`);
  return result.status ?? 1;
}

function wslWorks() {
  try {
    const result = spawnSync("wsl.exe", ["-e", "sh", "-c", "true"], { stdio: "ignore", timeout: 20000 });
    return !result.error && result.status === 0;
  } catch {
    return false;
  }
}

// --- native Windows fallback (no WSL install required) --------------------

function cacheDir() {
  const base = process.env.LOCALAPPDATA || path.join(os.homedir(), "AppData", "Local");
  return path.join(base, "blood-transfusion", "npm-cache");
}

function packageTag() {
  try {
    const version = JSON.parse(fs.readFileSync(path.join(__dirname, "..", "..", "package.json"), "utf8")).version;
    return version ? `v${version}` : null;
  } catch {
    return null;
  }
}

async function latestTag() {
  const res = await httpGet(`https://github.com/${REPO}/releases/latest`, 0);
  const match = (res.headers.location || "").match(/\/tag\/([^/?#]+)/);
  return match ? match[1] : null;
}

async function downloadReleaseExe(dir, tag) {
  const asset = `transfusion-${tag}-windows-x86_64.tar.gz`;
  const base = `https://github.com/${REPO}/releases/download/${tag}`;
  const sums = (await httpGet(`${base}/SHA256SUMS.txt`)).body.toString("utf8");
  const line = sums
    .split("\n")
    .map((s) => s.trim().split(/\s+/))
    .find((parts) => parts.length >= 2 && parts[1].replace(/^\*/, "") === asset);
  if (!line) throw new Error(`no Windows build in release ${tag} yet`);
  const tarball = path.join(dir, asset);
  await download(`${base}/${asset}`, tarball);
  const actual = sha256File(tarball);
  if (actual !== line[0].toLowerCase()) {
    fs.rmSync(tarball, { force: true });
    throw new Error(`SHA-256 mismatch for ${asset} (expected ${line[0]}, got ${actual})`);
  }
  const extract = path.join(dir, "extract");
  fs.rmSync(extract, { recursive: true, force: true });
  fs.mkdirSync(extract, { recursive: true });
  // tar.exe ships with Windows 10 1803 and newer.
  const tar = spawnSync("tar.exe", ["-xzf", tarball, "-C", extract], { stdio: "inherit" });
  if (tar.error) throw new Error("tar.exe not found; Windows 10 1803+ is required for the native download");
  if (tar.status !== 0) throw new Error(`tar.exe failed to extract ${asset}`);
  const found = findExe(extract, "transfusion.exe");
  if (!found) throw new Error(`no transfusion.exe inside ${asset}`);
  const exe = path.join(dir, "transfusion.exe");
  fs.copyFileSync(found, exe);
  fs.writeFileSync(path.join(dir, "version.txt"), `${tag}\n`);
  return exe;
}

function onPath(name) {
  const finder = process.platform === "win32" ? { cmd: "where.exe", args: [name] } : { cmd: "which", args: [name] };
  const result = spawnSync(finder.cmd, finder.args, { encoding: "utf8" });
  if (result.status !== 0) return null;
  return result.stdout.split(/\r?\n/).map((s) => s.trim()).find(Boolean) || null;
}

function findBlood() {
  const found = onPath("blood") || onPath("blood.exe");
  if (found) return found;
  const candidates = [
    process.env.LOCALAPPDATA && path.join(process.env.LOCALAPPDATA, "Programs", "Blood", "bin", "blood.exe"),
    path.join(os.homedir(), ".blood", "bin", "blood.exe"),
    path.join(os.homedir(), ".blood", "bin", "blood"),
  ].filter(Boolean);
  return candidates.find((p) => fs.existsSync(p)) || null;
}

function bloodIsPinned(blood) {
  // This release pins Blood v0.0.24; a newer default toolchain rejects the pin after a
  // confusing fetch failure. Refuse up front instead.
  const result = spawnSync(blood, ["--version"], { encoding: "utf8" });
  const match = (result.stdout || "").match(/(\d+\.\d+\.\d+)/);
  return match !== null && match[1] === "0.0.24";
}

function buildFromSource(dir, exe, tag) {
  const blood = findBlood();
  if (blood && !bloodIsPinned(blood)) {
    throw new Error(
      "the `blood` on PATH is not v0.0.24, which this release pins; install it from https://github.com/anomalyco/blood/releases/tag/v0.0.24"
    );
  }
  if (!blood || !onPath("git")) {
    throw new Error(
      "no prebuilt Windows binary is available for this release yet, and building from source needs " +
        "Blood v0.0.24 (https://github.com/anomalyco/blood/releases/tag/v0.0.24) and git on PATH"
    );
  }
  const src = path.join(dir, "src");
  console.error("[transfusion] building the native Windows binary from source with Blood (one-time)...");
  fs.rmSync(src, { recursive: true, force: true });
  const cloneArgs = ["clone", "--depth", "1"];
  if (tag) cloneArgs.push("--branch", tag);
  cloneArgs.push(`https://github.com/${REPO}.git`, src);
  if (runInherited("git", cloneArgs) !== 0) {
    // A missing tag must not block the fallback: build the default branch instead.
    if (!tag) throw new Error("git clone failed");
    fs.rmSync(src, { recursive: true, force: true });
    if (runInherited("git", ["clone", "--depth", "1", `https://github.com/${REPO}.git`, src]) !== 0) {
      throw new Error("git clone failed");
    }
  }
  for (const step of [["pkg", "fetch"], ["build", "--release", "--opt=s", "-o", exe]]) {
    if (runInherited(blood, step, { cwd: src }) !== 0) throw new Error(`blood ${step.join(" ")} failed`);
  }
  fs.writeFileSync(path.join(dir, "version.txt"), `${tag || "source"}\n`);
  return exe;
}

async function ensureWindowsExe() {
  const dir = cacheDir();
  fs.mkdirSync(dir, { recursive: true });
  const exe = path.join(dir, "transfusion.exe");
  const marker = path.join(dir, "version.txt");
  const pinned = packageTag();
  if (fs.existsSync(exe) && fs.existsSync(marker)) {
    const cached = fs.readFileSync(marker, "utf8").trim();
    if (cached === pinned || cached === "source") return exe;
  }
  const tags = [];
  if (pinned) tags.push(pinned);
  try {
    const latest = await latestTag();
    if (latest && !tags.includes(latest)) tags.push(latest);
  } catch {
    // Offline or GitHub unreachable: fall through to the source build.
  }
  for (const tag of tags) {
    try {
      console.error(`[transfusion] downloading the native Windows build (${tag})...`);
      return await downloadReleaseExe(dir, tag);
    } catch (error) {
      console.error(`[transfusion] prebuilt ${tag} unavailable: ${error.message}`);
    }
  }
  return buildFromSource(dir, exe, pinned);
}

// --- entry point ------------------------------------------------------------

(async () => {
  try {
    if (process.platform === "win32") {
      if (wslWorks()) {
        process.exitCode = runWslInstaller();
        return;
      }
      console.error("[transfusion] no working WSL found; using the native Windows build (no WSL install needed).");
      process.exitCode = runInherited(await ensureWindowsExe(), args);
      return;
    }
    process.exitCode = runInherited("sh", [LOCAL_INSTALL, ...args]);
  } catch (error) {
    console.error(`[transfusion] ${error.message}`);
    console.error(
      `[transfusion] Alternatives: PowerShell irm https://raw.githubusercontent.com/${REPO}/main/install.ps1 | iex, or install WSL2 with wsl --install`
    );
    process.exitCode = 1;
  }
})();
