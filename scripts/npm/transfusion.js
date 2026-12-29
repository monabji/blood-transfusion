#!/usr/bin/env node
"use strict";

const { spawnSync } = require("node:child_process");
const fs = require("node:fs");
const path = require("node:path");

const LOCAL_INSTALL = path.resolve(path.dirname(fs.realpathSync(__filename)), "../../install.sh");
const args = process.argv.slice(2);

try {
  // Pass the bundled script over stdin so WSL needs no Windows path translation.
  const result = process.platform === "win32"
    ? spawnSync("wsl.exe", ["-e", "sh", "-s", "--", ...args], {
        input: fs.readFileSync(LOCAL_INSTALL, "utf8").replace(/\r\n/g, "\n"),
        stdio: ["pipe", "inherit", "inherit"],
      })
    : spawnSync("sh", [LOCAL_INSTALL, ...args], { stdio: "inherit" });

  if (result.error) throw result.error;
  if (result.signal) console.error(`[transfusion] Installer stopped by ${result.signal}`);
  process.exitCode = result.status ?? 1;
} catch (error) {
  console.error(error.code === "ENOENT" && error.path === "wsl.exe"
    ? "[transfusion] WSL was not found. Install it with: wsl --install"
    : `[transfusion] Cannot run installer: ${error.message}`);
  process.exitCode = 1;
}
