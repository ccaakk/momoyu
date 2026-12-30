# momoyu 发布与下载手册（命令行）

面向维护者：如何把 momoyu 发到 npm、如何在本机或别人机器上安装/升级。
发布包 = `bin/` + `payload/WorkTimer.exe`（Windows 单文件 exe）+ `README.md` + `docs/screenshots/`。

## 0. 名词与前提

- npm 包名：`momoyu`（`package.json` 的 `name`，未加 scope）。
- 版本号只有两处：`version.py` 的 `APP_VERSION` 和 `package.json` 的 `version`，两者必须一致
  （`scripts/prepare-payload.mjs` 会读取 `version.py` 并同步/校验 `package.json`）。
- 本机 npm 默认 registry 可能是国内镜像（`npm config get registry` 若为
  `https://registry.npmmirror.com`），**镜像只能读不能发**；所有发布/查询命令都要显式带
  `--registry=https://registry.npmjs.org`。
- 发布环境：Node.js 18+、Python 3.11（PyInstaller 6.x + `requirements.txt` 的 Pillow / Pygments）。
- npm 账号需开启 2FA 时，用于发布的令牌必须满足下面任一条：
  1. **Granular Access Token**，Packages 选 *All packages*、权限 *Read and write*，并勾选
     **Bypass two-factor authentication (2FA)**（npm 站点 Account → Access Tokens → Generate New Token）；
  2. 没勾 Bypass 2FA 的令牌发布时加 `--otp=<6 位验证码>`（验证器 App 的当前码）。
  网页登录（`npm login` 浏览器授权）拿到的会话令牌**不能**直接发布，会报 403。

## 1. 升级版本号

编辑两个文件，改成同一个新版本（以 `0.2.1` 为例）：

- `version.py`：`APP_VERSION = "0.2.1"`
- `package.json`：`"version": "0.2.1"`

```bash
git add version.py package.json README.md docs
git commit -m "版本升至 0.2.1（这次改动的一句话说明）"
git push origin main
```

发出去的版本号**不能被覆盖**：同一版本重复 `npm publish` 会报 403 EPUBLISHCONFLICT，
任何一点改动都要重新升版本号再发。

## 2. 发布前本地检查

```bash
# 1) 版本一致
PYTHONIOENCODING=utf-8 python -c "import version, json; print(version.APP_VERSION, json.load(open('package.json', encoding='utf-8'))['version'])"

# 2) 全量测试（Windows 有桌面环境时 Tk 用例会真跑，无显示环境自动跳过）
PYTHONIOENCODING=utf-8 python -m unittest discover -s tests

# 3) 本地重建 exe（产物 dist/、build/、payload/ 都在 .gitignore，不会入库）
npm run build:exe
# 等价于：py -3.11 -m PyInstaller --clean WorkTimer.spec（或双击 build.bat）
ls -la dist/WorkTimer.exe

# 4) 看看这次到底会打包哪些文件（prepack 会自动跑：把 dist/WorkTimer.exe 复制到 payload/）
npm pack --dry-run --registry=https://registry.npmjs.org
```

## 3. 发布方式 A：本机命令行直接发布（推荐应急/首次）

```bash
# 3.1 配置发布令牌（只需一次；换成你自己的令牌，注意不要再手动多写 npm_ 前缀）
npm config set //registry.npmjs.org/:_authToken npm_你的granular令牌

# 3.2 确认身份（应输出你的 npm 用户名）
npm whoami --registry=https://registry.npmjs.org

# 3.3 发布（prepack 自动校验版本并把 dist/WorkTimer.exe 复制到 payload/ 再打包上传）
npm publish --registry=https://registry.npmjs.org
#     没勾 Bypass 2FA 的令牌：npm publish --registry=https://registry.npmjs.org --otp=123456

# 3.4 验证上架（registry 有几分钟处理/缓存延迟，可重复执行）
npm view momoyu version dist.tarball --registry=https://registry.npmjs.org
curl -sI https://registry.npmjs.org/momoyu/-/momoyu-0.2.1.tgz | head -1   # 应为 200 OK
```

注意：`npm run release` 等价于 `npm run build:exe && npm publish`，后者用的是默认 registry，
若默认是 npmmirror 会发布失败——所以本机请直接用上面的 `npm publish --registry=...`。

## 4. 发布方式 B：打 tag 交给 GitHub Actions 自动发布

仓库自带 `.github/workflows/publish.yml`：push `v*` tag（或在 Actions 页
`workflow_dispatch` 手动触发）时，在 windows-latest 上依次执行：
装依赖 → 全量 `python -m unittest discover -s tests -v` → `python -m PyInstaller --clean WorkTimer.spec`
→ 校验 tag 名与 `version.py` 一致（`v0.2.1` ↔ `0.2.1`）→ `npm publish`（用仓库密钥 `NPM_TOKEN`）。

```bash
# 前提：GitHub 仓库 Settings → Secrets and variables → Actions 里配置了 NPM_TOKEN
#       （内容为上面那种 Granular 发布令牌；令牌失效/没勾 Bypass 2FA 时工作流会在发布步失败）
git tag -a v0.2.1 -m "v0.2.1"
git push origin v0.2.1
```

- tag 名必须是 `v` + `version.py` 的版本号，否则工作流校验步骤直接失败。
- 打错 tag：删远端 tag 后重打即可：`git push origin :refs/tags/v0.2.1`，再 `git tag -a ...`、`git push origin v0.2.1`。
- 不想打 tag 也可以在 GitHub 仓库 Actions 页选 “Publish npm package” → Run workflow（用当前 main 的版本发布）。
- 本机没有 `gh` CLI 且仓库是私有的，命令行看不了工作流日志；到网页 Actions 页查看。

## 5. 本地（自己机器）怎么下载安装

### 5.1 从已发布的 npm 包安装

```bash
npm install -g momoyu                       # 或 npm install -g momoyu@0.2.1 指定版本
momoyu --version                            # 应输出 0.2.1
```

国内网络慢可加镜像（镜像同步官方源有延迟，刚发的版本可能还没同步）：

```bash
npm install -g momoyu --registry=https://registry.npmmirror.com
```

### 5.2 从本地源码目录打包安装（发版前自测，不经过 npm 仓库）

```bash
npm run build:exe                           # 先生成 dist/WorkTimer.exe
npm pack                                    # 触发 prepack（版本同步 + 复制 exe 到 payload/）并生成 momoyu-0.2.1.tgz
npm install -g ./momoyu-0.2.1.tgz --force   # --force 保证同版本号也会重新展开
momoyu --version
momoyu                                      # 启动 WorkTimer
```

### 5.3 直接跑 exe（完全不装 npm 包）

```bash
dist\WorkTimer.exe
```

或从 registry 下载 tarball 后手动解压：`npm install -g ./momoyu-0.2.1.tgz`（会同时装好 `momoyu` 命令）。

### 5.4 卸载 / 换目录 / 数据位置

- 卸载：`npm uninstall -g momoyu`。数据不在 npm 包里，卸载不会删数据。
- `momoyu` 首次启动会把 `payload/WorkTimer.exe` 复制到
  `%LOCALAPPDATA%\momoyu\app\<版本>\WorkTimer.exe` 再运行（旧版本目录会自动清理），
  配置 / AI 记忆 / 皮肤固定在 `%LOCALAPPDATA%\momoyu\data`；可用环境变量 `MOMOYU_HOME`
  覆盖安装根目录。
- `momoyu update`：等价 `npm install -g momoyu@latest`（其余参数透传给 npm）。
- `momoyu reinstall`：重新释放当前版本的 exe；本地包不完整时加 `--npm` 从 npm 重装。
- `momoyu import-data <旧版 WorkTimer.exe 所在目录>`：迁移旧便携版的配置 / AI 记忆 / 桌宠皮肤。
- 查看已装版本：`momoyu --version`；查看 npm 上的最新版：`npm view momoyu version --registry=https://registry.npmjs.org`。

## 6. 别人机器怎么下载安装

对方需要 **Windows + Node.js 18+**，一条命令即可（不需要源码或 Python）：

```bash
npm install -g momoyu        # 从 npm 官方源安装（国内可加 --registry=https://registry.npmmirror.com）
momoyu                       # 首次运行会释放 exe 到 %LOCALAPPDATA%\momoyu\app\<版本>\ 并启动
momoyu --version             # 确认版本
```

后续升级：`momoyu update`（或 `npm install -g momoyu@latest`）。应用内「设置 → 关于」的「检查更新」
只在点击时查询 `https://registry.npmjs.org/momoyu/latest`。

## 7. 常见报错对照

| 报错 / 现象 | 原因 | 处理 |
| --- | --- | --- |
| `403 ... Two-factor authentication or granular access token with bypass 2fa enabled is required to publish` | 用的是网页登录会话令牌，或 granular 令牌没勾 Bypass 2FA | 重新生成 Granular 令牌并勾选 Bypass 2FA；或用 `--otp=<6 位码>` |
| `401 Unauthorized`（`npm whoami` / `npm publish`） | 令牌写错（复制少字符、多写了一个 `npm_` 前缀）、已撤销或过期 | 重新 `npm config set //registry.npmjs.org/:_authToken npm_令牌`（只写一次 `npm_`），再 `npm whoami --registry=https://registry.npmjs.org` |
| `404 Not Found - PUT .../momoyu` | 令牌 Packages 权限只选了 *Only select packages*（新包名无法创建） | 令牌权限改选 *All packages*（Read and write） |
| `403 ... cannot publish over previously published version` / EPUBLISHCONFLICT | 该版本号已存在 | 升版本号（见第 1 步）再发 |
| `npm ERR! 404` 查询 `momoyu` 但刚发布成功 | 默认 registry 是镜像，或 registry 还在处理/缓存 | 加 `--registry=https://registry.npmjs.org`，等 1–5 分钟重查 |
| 发布时报 `缺少 dist/WorkTimer.exe` | 没先构建 exe（`prepack` 找不到 `dist/WorkTimer.exe`） | 先 `npm run build:exe` |
| 工作流在 “Verify tag matches version.py” 失败 | tag 名与 `version.py` 不一致 | 删远端 tag 重打与版本号一致的 `vX.Y.Z` |
| 工作流在 “Publish to npm” 失败 | 仓库 secret `NPM_TOKEN` 缺失/过期/没有 Bypass 2FA | 更新该 secret 后重新触发（打新 tag 或 `workflow_dispatch`） |
| 发布成功但 `npm install -g momoyu` 拿不到新版本 | 本机 registry 是镜像未同步，或本地 npm 缓存 | 用官方源安装或清缓存：`npm cache clean --force` |

## 8. 当前状态备忘（2026-12-30）

- 首个公开版本 `momoyu@0.2.0` 已发布（维护者账号 `cailk-demo`），tag `v0.2.0` 已推送。
- 发 0.2.0 时本机 `~/.npmrc` 里 `//registry.npmjs.org/:_authToken` 配的是带 Bypass 2FA 的
  granular 令牌；npm 已提示 bypass-2FA 令牌直发后续将被限制，令牌到期/失效后按第 3 节重新配置。
- GitHub 仓库 secret `NPM_TOKEN` 尚未验证是否有效，走第 4 节前先确认或更新它。