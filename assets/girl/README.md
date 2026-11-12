# 小鲸娘素材目录

把生成的透明底 PNG 放在本目录，桌宠会自动从大肥鱼切换成女孩。
素材没到位时程序会临时回退到大肥鱼，不影响计时功能。

## 最低要求（4 张即可跑完整动画）

| 文件 | 内容 |
|---|---|
| `idle_0.png` | 正面全身、睁眼、中性表情（必需） |
| `idle_1.png` | 呼吸帧（可与 idle_0 只有 1–2% 差异） |
| `blink_half.png` | 半闭眼 |
| `blink_closed.png` | 闭眼 |

按压与跳跃帧会自动由 `idle_0` 做仿射变换生成；想更自然可继续补：

`press_1.png`、`press_2.png`、`press_rebound.png`、`jump_stretch.png`、`jump_land.png`、
`idle_sway_l.png`、`idle_sway_r.png`、`mini.png`（20px 主窗图标，可选）。

## 图片规格

- 画布：**480×640**，RGBA，所有帧尺寸必须完全一致
- 角色：正脸、全身、2.5–3 头身，脚底落在 `y=600`
- 水平居中，角色宽度约 `x=100..380`
- 顶部留白 `y=0..120`（气泡和跳跃用），底部留白 `y=600..640`
- 背景完全透明，无投影、无地面、无文字、无水印
- 不要逐帧裁掉透明边，否则脚底基线会漂移
- 描边建议深藏青 `#0B1B2E`；避免使用 `#010203`（透明色键）

## 关于生成图

生成工具常把"透明"棋盘格直接烘进 PNG/JPG。本目录现有的运行帧已经统一抠图、
按脚底基线归一化；原始大图保存在 `docs/girl_ref/source/`。
后续补图如果仍带棋盘格，需要先抠图并放到 480×640 画布，否则加载器会忽略该帧并回退到形变帧。

## 替换流程

1. 四视图与提示词见 `docs/girl_character.md`
2. 生成图片后放进本目录，按下表命名
3. 运行 `python tools/preview_skin.py --skin assets/girl --out preview_girl --bg checker --gif`
4. Checker 联系图确认无毛边、基线一致后，打开 WorkTimer 点"桌宠"
5. 头部位置/气泡不合适当，只改 `pet.json` 的 `head_box`、`anchor.bottom_y`、`outline.threshold`

参考图与四视图请放到 `docs/girl_ref/`，不要放进本目录，避免被打包进 exe。

## 从 petdex 安装的皮肤

右键菜单「桌宠库…」可以直接搜索、筛选并安装 [petdex.dev](https://petdex.dev/) 上的桌宠。
下载的皮肤保存在 exe 同级的 `assets/pets/petdex-<slug>/`，本目录（`assets/girl`）仍是内置皮肤，
不会被桌宠库修改或删除。

桌宠开着时，**右键桌宠**会弹出菜单：可在「切换桌宠」里快速切换内置小鲸娘和已安装皮肤，
或选「退出桌宠」只收起桌宠（WorkTimer 继续运行，可从主窗口桌宠按钮重新打开）。

### petdex 素材格式

petdex 每个宠物是一个包：`pet.json` + `spritesheet.webp`（也可能是 `.png`）。
spritesheet 固定 **8 列**，行数 9（v1）或 11（v2，后两行预留、忽略），单元格 192×208
（允许整体等比放大）。每行一个状态，帧数固定：idle 6、run-right 8、run-left 8、
waving 4、jumping 5、failed 8、waiting 6、running 6、review 6。

安装时会切出**全部 9 行动作**，用全部非空帧的并集 bbox 统一缩放、平移，贴到 480×640
画布，脚底对齐 `y=600`。**所有帧共用同一变换**，所以待机与动作之间不会抖动、也不会被裁剪。

### 生成目录结构

```
assets/pets/petdex-<slug>/
├── pet.json            # schema 1，含 idle_cycle / actions
├── idle_0.png … idle_5.png
├── run_right_0.png … # 动作帧，命名 <action>_<原列号>
├── mini.png            # 状态栏图标（从头肩区域裁出）
├── thumb.png           # 桌宠库列表用的 80×80 缩略图（可选）
└── source/
    ├── sprite.webp|png # 原始 spritesheet，保留出处
    └── petdex_meta.json
```

`pet.json` 里与内置皮肤不同的字段：

```json
{
  "idle_cycle": ["idle_0", "idle_1", "idle_2", "idle_3", "idle_4", "idle_5"],
  "actions": {
    "waving": ["waving_0", "waving_1", "waving_2", "waving_3"],
    "run_right": ["run_right_0", "...", "run_right_7"]
  },
  "action_steps_ms": {"waving": 150, "run_right": 90},
  "motion": {"idle_step_ms": 183, "action_step_ms": 140, "bob_px": 0},
  "source": {"provider": "petdex", "slug": "...", "page": "...", "author": "..."}
}
```

- `idle_cycle`：待机时按顺序轮播的帧；为空则退回默认呼吸帧。
- `actions`：除 idle 外的动作组，键为 `run_right / run_left / waving / jumping /
  failed / waiting / running / review`，值为帧名顺序列表。
- `action_steps_ms`：每个动作的帧间隔；缺省用 `motion.action_step_ms`，clamp 到 40–1000ms。
- `motion.idle_step_ms`：待机轮播间隔，clamp 到 80–1000ms。
- `motion.bob_px`：为 0 时关闭额外上下浮动（petdex 帧本身已有位移动画）。
- 没有 `actions` 的旧皮肤（以及内置小鲸娘 / 大肥鱼）只播放待机与按压/跳跃，不影响使用。

旧版本安装的 petdex 皮肤只切了 idle 帧；第一次打开或切换该皮肤时，程序会自动用
`source/sprite.webp|png` 离线补全全部动作，无需重新联网安装。

### 说明

- 只允许从 `petdex.dev` / `assets.petdex.dev` 下载，只写入 `assets/pets`。
- 删除只对带 `source.provider == "petdex"` 的目录生效。
- 桌宠库离线时仍可浏览、使用、删除已安装的皮肤。
- 请遵守 petdex 上作者的授权与署名要求；详情页链接保存在 `pet.json` 的 `source.page`。
