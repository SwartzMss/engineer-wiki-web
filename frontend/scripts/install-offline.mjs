import { createHash } from "node:crypto";
import { mkdir, readFile, rm } from "node:fs/promises";
import { spawnSync } from "node:child_process";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const frontendRoot = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const archivePath = resolve(frontendRoot, "offline", "npm-cache.tar.gz");
const manifestPath = resolve(frontendRoot, "offline", "manifest.json");
const lockPath = resolve(frontendRoot, "package-lock.json");
const cacheDir = resolve(frontendRoot, ".npm-offline-cache");

function sha256(value) {
  return createHash("sha256").update(value).digest("hex");
}

function run(command, args, options = {}) {
  const result = spawnSync(command, args, {
    cwd: frontendRoot,
    stdio: "inherit",
    shell: process.platform === "win32" && command.toLowerCase().endsWith(".cmd"),
    ...options,
  });
  if (result.error) {
    throw new Error(`无法执行 ${command}：${result.error.message}`);
  }
  if (result.status !== 0) {
    throw new Error(`${command} 执行失败，退出码：${result.status ?? "unknown"}`);
  }
  return result;
}

function commandOutput(command, args) {
  const result = spawnSync(command, args, {
    cwd: frontendRoot,
    encoding: "utf8",
    shell: process.platform === "win32" && command.toLowerCase().endsWith(".cmd"),
  });
  if (result.error || result.status !== 0) {
    throw new Error(`无法获取 ${command} 版本：${result.error?.message ?? result.stderr}`);
  }
  return result.stdout.trim();
}

const manifest = JSON.parse(await readFile(manifestPath, "utf8"));
const lockBytes = await readFile(lockPath);
const archiveBytes = await readFile(archivePath);
const nodeMajor = Number(process.versions.node.split(".")[0]);
const npmCommand = process.platform === "win32" ? "npm.cmd" : "npm";
const npmMajor = Number(commandOutput(npmCommand, ["--version"]).split(".")[0]);

if (manifest.package_lock_sha256 !== sha256(lockBytes.toString("utf8").replace(/\r\n/g, "\n"))) {
  throw new Error(
    "离线 npm 包与当前 package-lock.json 不匹配。请在可联网环境运行 node scripts/create-offline-cache.mjs，并同步提交 frontend/offline/。",
  );
}
if (manifest.archive_size_bytes !== archiveBytes.length || manifest.archive_sha256 !== sha256(archiveBytes)) {
  throw new Error("离线 npm 缓存压缩包校验失败，请重新生成离线缓存。");
}
if (manifest.node_major !== nodeMajor || manifest.npm_major !== npmMajor) {
  throw new Error(
    `离线缓存由 Node.js ${manifest.node_major} / npm ${manifest.npm_major} 生成，当前为 Node.js ${nodeMajor} / npm ${npmMajor}；请使用匹配版本。`,
  );
}

const listing = commandOutput("tar", ["-tzf", archivePath]);
const entries = listing.split(/\r?\n/).filter(Boolean);
if (
  entries.length === 0 ||
  entries.some(
    (entry) =>
      !(entry === "_cacache" || entry.startsWith("_cacache/")) ||
      entry.split("/").includes("..") ||
      entry.startsWith("/"),
  )
) {
  throw new Error("离线 npm 缓存包含无效路径，拒绝解压。");
}

await rm(cacheDir, { recursive: true, force: true });
await mkdir(cacheDir, { recursive: true });
run("tar", ["-xzf", archivePath, "-C", cacheDir]);

console.log("正在使用仓库内的 npm 缓存离线安装前端依赖……");
run(npmCommand, [
  "ci",
  "--offline",
  "--cache",
  cacheDir,
  "--no-audit",
  "--no-fund",
], {
  env: { ...process.env, PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD: "1", npm_config_offline: "true" },
});

await rm(cacheDir, { recursive: true, force: true });
console.log("前端依赖安装完成；安装过程未访问 npm registry。");
