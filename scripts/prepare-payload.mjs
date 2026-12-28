// npm prepack 钩子：把 version.py 的版本同步到 package.json，并把构建好的 exe
// 复制到 payload/ 里随 npm 包一起发布。
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const versionFile = path.join(root, 'version.py');
const pkgFile = path.join(root, 'package.json');
const exeSource = path.join(root, 'dist', 'WorkTimer.exe');
const payloadDir = path.join(root, 'payload');
const payloadExe = path.join(payloadDir, 'WorkTimer.exe');

function fail(message) {
  console.error(`[prepare-payload] ${message}`);
  process.exit(1);
}

let versionText;
try {
  versionText = fs.readFileSync(versionFile, 'utf8');
} catch (err) {
  fail(`无法读取 version.py：${err.message}`);
}
const match = versionText.match(/^\s*APP_VERSION\s*=\s*["']([^"']+)["']/m);
if (!match) fail('version.py 中未找到 APP_VERSION = "x.y.z"');
const version = match[1];

const pkg = JSON.parse(fs.readFileSync(pkgFile, 'utf8'));
if (pkg.version !== version) {
  pkg.version = version;
  fs.writeFileSync(pkgFile, `${JSON.stringify(pkg, null, 2)}\n`, 'utf8');
  console.log(`[prepare-payload] package.json 版本已同步为 ${version}`);
} else {
  console.log(`[prepare-payload] 版本 ${version}`);
}

let stat;
try {
  stat = fs.statSync(exeSource);
} catch (_) {
  stat = null;
}
if (!stat || !stat.isFile() || stat.size === 0) {
  fail(`缺少 ${exeSource}，请先运行 build.bat（或 npm run build:exe）`);
}

fs.mkdirSync(payloadDir, { recursive: true });
const tmp = `${payloadExe}.${process.pid}.tmp`;
fs.copyFileSync(exeSource, tmp);
fs.renameSync(tmp, payloadExe);
const mb = (fs.statSync(payloadExe).size / 1024 / 1024).toFixed(1);
console.log(`[prepare-payload] 已复制 WorkTimer.exe -> payload/WorkTimer.exe (${mb} MB)`);
