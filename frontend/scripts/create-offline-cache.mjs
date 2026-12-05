import { createHash } from "node:crypto";
import { access, mkdir, readFile, rm, writeFile } from "node:fs/promises";
import { spawnSync } from "node:child_process";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const frontendRoot = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const lockPath = resolve(frontendRoot, "package-lock.json");
const offlineDir = resolve(frontendRoot, "offline");
const archivePath = resolve(offlineDir, "npm-cache.tar.gz");
const manifestPath = resolve(offlineDir, "manifest.json");
const cacheDir = resolve(frontendRoot, ".offline-npm-cache-build");
const force = process.argv.includes("--force");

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

const lockBytes = await readFile(lockPath);
const lock = JSON.parse(lockBytes.toString("utf8"));
const packages = Object.entries(lock.packages ?? {}).filter(
  ([path, item]) => path.startsWith("node_modules/") && item.version,
);
const unsupported = packages.filter(
  ([, item]) =>
    !item.resolved?.startsWith("https://registry.npmjs.org/") || !item.integrity,
);
if (unsupported.length > 0) {
  const names = unsupported.map(([path]) => path).join(", ");
  throw new Error(
    `离线缓存只接受带 integrity 的 npm 官方 registry tarball；以下依赖需要单独处理：${names}`,
  );
}

const packageUrls = [...new Set(packages.map(([, item]) => item.resolved))];
const supportedPlatforms = ["linux-x64", "windows-x64"];
const supportedPlatformPackages = new Set([
  "@esbuild/linux-x64",
  "@esbuild/win32-x64",
  "@rollup/rollup-linux-x64-gnu",
  "@rollup/rollup-linux-x64-musl",
  "@rollup/rollup-win32-x64-gnu",
  "@rollup/rollup-win32-x64-msvc",
]);
function packageNameFromLockPath(path) {
  const marker = path.lastIndexOf("node_modules/");
  return path.slice(marker + "node_modules/".length);
}
const platformUrls = [...new Set(
  packages
    .filter(([path, item]) => (item.os || item.cpu) && supportedPlatformPackages.has(packageNameFromLockPath(path)))
    .map(([, item]) => item.resolved),
)];

if (packageUrls.length === 0) {
  throw new Error("package-lock.json 中没有可打包的 npm 依赖。");
}

const nodeMajor = Number(process.versions.node.split(".")[0]);
const npmCommand = process.platform === "win32" ? "npm.cmd" : "npm";
const npmVersion = commandOutput(npmCommand, ["--version"]);
const npmMajor = Number(npmVersion.split(".")[0]);
const packageLockSha256 = sha256(lockBytes.toString("utf8").replace(/\r\n/g, "\n"));

if (!force) {
  try {
    const [manifestBytes, archiveBytes] = await Promise.all([
      readFile(manifestPath),
      readFile(archivePath),
    ]);
    const manifest = JSON.parse(manifestBytes.toString("utf8"));
    const archiveMatches =
      manifest.archive_sha256 === sha256(archiveBytes) &&
      manifest.archive_size_bytes === archiveBytes.length;
    if (
      manifest.package_lock_sha256 === packageLockSha256 &&
      manifest.package_count === packageUrls.length &&
      manifest.platform_package_count === platformUrls.length &&
      JSON.stringify(manifest.supported_platforms) === JSON.stringify(supportedPlatforms) &&
      manifest.node_major === nodeMajor &&
      manifest.npm_major === npmMajor &&
      archiveMatches
    ) {
      console.log(
        `前端离线 npm 缓存已是最新：${packageUrls.length} 个锁定依赖，${archiveBytes.length} bytes。`,
      );
      process.exit(0);
    }
  } catch {
    // Missing or invalid bundle: regenerate it below.
  }
}

console.log(`准备缓存 ${packageUrls.length} 个锁定的 npm 包，目标平台：${supportedPlatforms.join(" / ")}……`);
await rm(cacheDir, { recursive: true, force: true });
await mkdir(cacheDir, { recursive: true });
await mkdir(offlineDir, { recursive: true });

console.log("先缓存当前平台的完整依赖树……");
run(npmCommand, [
  "ci",
  "--ignore-scripts",
  "--cache",
  cacheDir,
  "--no-audit",
  "--no-fund",
]);

// npm ci primarily consumes lockfile tarballs. npm on Windows may still
// request the full package packument (not the version-specific metadata URL)
// when resolving direct dependencies in offline mode. Cache each root
// dependency's packument explicitly so the portable cache works cross-platform.
const rootPackage = lock.packages?.[""] ?? {};
const directDependencies = [
  ...Object.keys(rootPackage.dependencies ?? {}),
  ...Object.keys(rootPackage.devDependencies ?? {}),
];
for (const name of [...new Set(directDependencies)].sort()) {
  commandOutput(npmCommand, [
    "view",
    name,
    "versions",
    "--json",
    "--cache",
    cacheDir,
    "--no-audit",
    "--no-fund",
  ]);
}

for (let index = 0; index < platformUrls.length; index += 1) {
  console.log(`缓存跨平台可选依赖 ${index + 1}/${platformUrls.length}`);
  run(npmCommand, [
    "cache",
    "add",
    platformUrls[index],
    "--cache",
    cacheDir,
    "--no-audit",
    "--no-fund",
    "--loglevel=error",
  ]);
}

await access(resolve(cacheDir, "_cacache"));
await rm(archivePath, { force: true });
run("tar", ["-czf", archivePath, "-C", cacheDir, "_cacache"]);

const archiveBytes = await readFile(archivePath);
const maxArchiveBytes = 90 * 1024 * 1024;
if (archiveBytes.length > maxArchiveBytes) {
  throw new Error(
    `离线 npm 缓存压缩后为 ${archiveBytes.length} bytes，超过仓库单文件建议上限 ${maxArchiveBytes} bytes。`,
  );
}

const manifest = {
  format_version: 1,
  package_lock_sha256: packageLockSha256,
  package_count: packageUrls.length,
  platform_package_count: platformUrls.length,
  supported_platforms: supportedPlatforms,
  node_major: nodeMajor,
  npm_major: npmMajor,
  archive: "npm-cache.tar.gz",
  archive_sha256: sha256(archiveBytes),
  archive_size_bytes: archiveBytes.length,
};
await writeFile(manifestPath, `${JSON.stringify(manifest, null, 2)}\n`, "utf8");
await rm(cacheDir, { recursive: true, force: true });

console.log(
  `前端离线 npm 缓存已生成：${archivePath}（${archiveBytes.length} bytes）。`,
);
