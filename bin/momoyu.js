#!/usr/bin/env node
'use strict';

/**
 * momoyu CLI：启动 / 更新 / 重新安装 WorkTimer。
 *
 * 设计：
 * - npm 包内直接携带 payload/WorkTimer.exe；
 * - 启动时把 exe 复制到 %LOCALAPPDATA%\momoyu\app\<version>\ 再运行，
 *   这样 npm 包目录可随时被更新替换，运行中的旧 exe 不被锁定；
 * - 用环境变量把配置 / AI 记忆 / 皮肤固定到 %LOCALAPPDATA%\momoyu\data，
 *   更新、重装都不会丢数据。
 */

const fs = require('fs');
const os = require('os');
const path = require('path');
const { spawn, spawnSync } = require('child_process');

const PKG = require('../package.json');
const EXE_NAME = 'WorkTimer.exe';
const PKG_ROOT = path.resolve(__dirname, '..');
const PAYLOAD_EXE = path.join(PKG_ROOT, 'payload', EXE_NAME);

const HELP = `momoyu v${PKG.version} —— WorkTimer 启动与更新工具

用法：
  momoyu                   启动 WorkTimer
  momoyu --version         查看版本
  momoyu update            更新到 npm 最新版本（其余参数透传给 npm install）
  momoyu reinstall         重新释放本地 exe；安装包不完整时从 npm 重装
  momoyu import-data <dir> 从旧便携版目录迁移配置 / 记忆 / 皮肤
  momoyu --help            显示帮助

数据目录：%LOCALAPPDATA%\\momoyu\\data
安装根目录可用环境变量 MOMOYU_HOME 覆盖。`;

function appRoot() {
  if (process.env.MOMOYU_HOME) return path.resolve(process.env.MOMOYU_HOME);
  const base = process.env.LOCALAPPDATA || path.join(os.homedir(), 'AppData', 'Local');
  return path.join(base, 'momoyu');
}

function dataDir() {
  return path.join(appRoot(), 'data');
}

function versionDir(ver = PKG.version) {
  return path.join(appRoot(), 'app', ver);
}

function exePath(ver = PKG.version) {
  return path.join(versionDir(ver), EXE_NAME);
}

function ensureDir(dir) {
  fs.mkdirSync(dir, { recursive: true });
}

function copyFileAtomic(src, dst) {
  ensureDir(path.dirname(dst));
  const tmp = `${dst}.${process.pid}.tmp`;
  try {
    fs.copyFileSync(src, tmp);
    fs.renameSync(tmp, dst);
  } finally {
    try {
      if (fs.existsSync(tmp)) fs.unlinkSync(tmp);
    } catch (_) {
      /* 清理失败忽略 */
    }
  }
}

function cleanupOldVersions(current = PKG.version) {
  const dir = path.join(appRoot(), 'app');
  let entries;
  try {
    entries = fs.readdirSync(dir, { withFileTypes: true });
  } catch (_) {
    return;
  }
  for (const ent of entries) {
    if (!ent.isDirectory() || ent.name === current) continue;
    try {
      fs.rmSync(path.join(dir, ent.name), { recursive: true, force: true });
    } catch (_) {
      /* 旧版本可能仍在运行（Windows 锁定 exe），忽略，下次再清 */
    }
  }
}

function payloadAvailable() {
  try {
    const st = fs.statSync(PAYLOAD_EXE);
    return st.isFile() && st.size > 0;
  } catch (_) {
    return false;
  }
}

function ensureExe({ force = false } = {}) {
  if (process.platform !== 'win32') {
    throw new Error('momoyu 仅支持 Windows（WorkTimer 依赖 Windows 桌面环境）');
  }
  const target = exePath();
  let needCopy = force;
  if (!needCopy) {
    try {
      const st = fs.statSync(target);
      needCopy = !st.isFile() || st.size === 0;
    } catch (_) {
      needCopy = true;
    }
  }
  if (needCopy) {
    if (!payloadAvailable()) {
      throw new Error(
        `安装包缺少可执行文件：${PAYLOAD_EXE}\n` +
        `请重新安装：npm install -g ${PKG.name}@latest --force`);
    }
    copyFileAtomic(PAYLOAD_EXE, target);
  }
  cleanupOldVersions();
  return target;
}

function launch(args = []) {
  const exe = ensureExe();
  const data = dataDir();
  ensureDir(data);
  const env = { ...process.env };
  const defaults = {
    WORKTIMER_CONFIG_PATH: path.join(data, 'worktimer_config.json'),
    WORKTIMER_AI_CACHE_DIR: path.join(data, 'ai_cache'),
    WORKTIMER_SKINS_DIR: path.join(data, 'assets', 'pets'),
    WORKTIMER_VERSION: PKG.version,
  };
  for (const [key, value] of Object.entries(defaults)) {
    if (!env[key]) env[key] = value;
  }
  return new Promise((resolve) => {
    let settled = false;
    const finish = (code) => {
      if (!settled) {
        settled = true;
        resolve(code);
      }
    };
    const child = spawn(exe, args, {
      detached: true,
      stdio: 'ignore',
      env,
      cwd: data,
    });
    child.on('error', (err) => {
      console.error(`[momoyu] 启动失败：${err.message}`);
      finish(1);
    });
    child.on('spawn', () => {
      console.log(`momoyu v${PKG.version} 已启动`);
      child.unref();
      finish(0);
    });
  });
}

function runNpmInstall(extraArgs) {
  const npmArgs = ['install', '-g', `${PKG.name}@latest`, ...extraArgs];
  const npmCmd = process.platform === 'win32' ? 'npm.cmd' : 'npm';
  const result = spawnSync(npmCmd, npmArgs, {
    stdio: 'inherit',
    shell: process.platform === 'win32',
  });
  if (result.error) {
    console.error(`[momoyu] 无法运行 npm：${result.error.message}`);
    return 1;
  }
  return result.status === null ? 1 : result.status;
}

function cmdUpdate(args) {
  console.log(`正在更新 ${PKG.name}（npm install -g ${PKG.name}@latest）…`);
  const status = runNpmInstall(args);
  if (status !== 0) {
    console.error(`[momoyu] 更新失败。可手动执行：npm install -g ${PKG.name}@latest`);
    return status || 1;
  }
  console.log('[momoyu] 更新完成。重新运行 momoyu 即可启动新版本（数据会保留）。');
  return 0;
}

function cmdReinstall(args) {
  const useNpm = args.includes('--npm');
  if (!useNpm && payloadAvailable()) {
    const targetDir = versionDir();
    try {
      fs.rmSync(targetDir, { recursive: true, force: true });
    } catch (err) {
      console.error(`[momoyu] 无法删除当前版本目录（可能 WorkTimer 仍在运行）：${targetDir}`);
      console.error('请先退出 WorkTimer 再执行 momoyu reinstall。');
      return 1;
    }
    try {
      const exe = ensureExe({ force: true });
      console.log(`[momoyu] 已重新释放 v${PKG.version}：${exe}`);
      return 0;
    } catch (err) {
      console.error(`[momoyu] 释放失败：${err.message}`);
      return 1;
    }
  }
  console.log('[momoyu] 本地安装包不完整，改为从 npm 重新安装…');
  const status = runNpmInstall(['--force']);
  if (status !== 0) return status || 1;
  console.log('[momoyu] 重新安装完成。运行 momoyu 启动应用。');
  return 0;
}

function copyPath(from, to) {
  const st = fs.statSync(from);
  ensureDir(path.dirname(to));
  if (st.isDirectory()) {
    fs.cpSync(from, to, { recursive: true });
  } else {
    fs.copyFileSync(from, to);
  }
}

function cmdImportData(args) {
  const srcRoot = args[0];
  if (!srcRoot) {
    console.error('用法：momoyu import-data <旧版 WorkTimer.exe 所在目录>');
    return 1;
  }
  const src = path.resolve(srcRoot);
  let st;
  try {
    st = fs.statSync(src);
  } catch (_) {
    st = null;
  }
  if (!st || !st.isDirectory()) {
    console.error(`[momoyu] 目录不存在：${src}`);
    return 1;
  }
  const data = dataDir();
  ensureDir(data);
  const copyIfMissing = (rel) => {
    const from = path.join(src, rel);
    const to = path.join(data, rel);
    if (!fs.existsSync(from)) return;
    if (fs.existsSync(to)) {
      console.log(`跳过（已存在）：${to}`);
      return;
    }
    try {
      copyPath(from, to);
      console.log(`已复制：${from} -> ${to}`);
    } catch (err) {
      console.error(`[momoyu] 复制失败：${from}：${err.message}`);
    }
  };
  copyIfMissing('worktimer_config.json');
  copyIfMissing('ai_cache');
  copyIfMissing(path.join('assets', 'pets'));
  console.log('[momoyu] 数据迁移完成。');
  return 0;
}

async function main(argv) {
  const [cmd, ...rest] = argv;
  if (!cmd) return launch();
  switch (cmd) {
    case 'start':
    case 'launch':
      return launch(rest);
    case '--version':
    case '-v':
    case 'version':
      console.log(PKG.version);
      return 0;
    case '--help':
    case '-h':
    case 'help':
      console.log(HELP);
      return 0;
    case 'update':
    case 'upgrade':
      return cmdUpdate(rest);
    case 'reinstall':
      return cmdReinstall(rest);
    case 'import-data':
      return cmdImportData(rest);
    default:
      console.error(`[momoyu] 未知命令：${cmd}\n`);
      console.error(HELP);
      return 1;
  }
}

if (require.main === module) {
  Promise.resolve()
    .then(() => main(process.argv.slice(2)))
    .then((code) => {
      process.exitCode = typeof code === 'number' ? code : 0;
    })
    .catch((err) => {
      console.error(`[momoyu] ${err && err.message ? err.message : err}`);
      process.exitCode = 1;
    });
}

module.exports = {
  PKG,
  appRoot,
  dataDir,
  versionDir,
  exePath,
  ensureExe,
  launch,
};
