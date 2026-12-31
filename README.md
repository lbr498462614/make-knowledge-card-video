# make-knowledge-card-video · 知识卡片配音成片

> 版本 1.2.1 ｜ Loomy 技能 ｜ 把「知识卡片-系列」里的卡片图，逐张配语音说明 + 烧录字幕，合成一条 16:9 知识讲解视频

## 一、这是什么

一个 Loomy 技能：输入一个 `知识卡片-<系列名>` 文件夹（若干张卡片图 + 可选的一本拆解文档），输出：

- 每张卡片一段配音（mp3，可单独用）
- 每条配音对应的文稿（txt）
- 版式样张（png）
- **一条完整成片**（1920×1080 · 30fps · MP4，字幕已烧录）

能力要点：

- 两套版式可选：**布局一**（卡片字幕上下）／**布局二**（卡片字幕左右 · 5 句滚动窗口）
- 默认配音 **03 云扬**（`zh-CN-YunyangNeural`）· 语速 −2% · **V2 韵律**（按句合成 + 分级停顿，更接近真人呼吸感）
- 两套布局都支持 **互动模式**（逐句点亮）：字幕讲到哪，卡片上对应模块就金线高亮、其余压暗（见下）
- 全流程 6 步，**每一步停下等你确认**再往下走

| 步骤 | 做什么 |
|---|---|
| 1 素材盘点 | 列出卡片清单 / 尺寸比例 / 文档要点，确认画幅、布局、声线 |
| 2 配音文案 | 每张一段 140~220 字，单句 ≤26 字，自动自检 |
| 3 生成配音 | 逐张 mp3 + 全部连播 + 时长表 |
| 4 版式样张 | 3 张样张 + 总览，程序化核验 + 识图目检，确认后才进合成 |
| 5 合成成片 | 静帧 → 字幕 → 分段 → 拼接 → 响度 → 8 项核验（ALL_OK） |
| 6 交付索引 | 目录索引.md + 交付前核对 |

## 二、仓库结构

```
make-knowledge-card-video/
├── README.md      ← 本文件（使用说明）
├── SKILL.md       ← 技能说明（给 Loomy 读）
└── scripts/
    ├── check_copy.py    ← 文案自检（字数/句数/最长句/预估时长）
    ├── tts_gen.py       ← 批量配音 + 词级时间轴 + 连播
    ├── layout.py        ← 唯一版式来源（两套布局，样张/成片同源）
    ├── make_samples.py  ← 版式样张 + 程序化核验
    ├── build_video.py   ← 合成成片 + 核验
    ├── build_regions.py ← 互动模式：导出卡片 HTML 模块坐标 → regions.json
    └── update_index.py  ← 生成/更新 目录索引.md
```

## 三、安装（3 步）

1. **获取技能**：点右上角 `Code` → `Download ZIP` 并解压；或 `git clone https://github.com/lbr498462614/make-knowledge-card-video.git`
2. 把 **`make-knowledge-card-video` 文件夹**放进你的 Loomy 工作目录（工作区根目录下）
3. 对 Loomy 说一句：**「安装 make-knowledge-card-video 这个技能」** — Loomy 会读取该目录的 `SKILL.md` 并安装；装好后下一轮可用。

### 首次使用前装依赖

```
pip install edge-tts imageio-ffmpeg pillow numpy jieba
```

- ffmpeg 由 `imageio-ffmpeg` 自带，**不需要另装**
- **中文字体**：默认用系统「微软雅黑粗体」（Windows 自带）；没有的话用 `--font <粗体字体路径>`，或设环境变量 `KNOWLEDGE_CARD_FONT`
- **配音要联网**（edge-tts 在线合成）

## 四、素材准备

在 Loomy 工作目录下建一个文件夹，名字形如 `知识卡片-<系列名>`：

```
知识卡片-聪明的投资者/
├── 01-聪明的投资者.png
├── 02-投资还是投机.png
├── ……
└── 《聪明的投资者》深度拆解.docx   ← 可选：作文案素材
```

- 图片名以**两位序号开头**（01-、02-…），后缀 png / jpg 都行
- 横图、竖图、方图都可以（版式会自动适配）
- 文档可选，有的话文案更贴合原书

## 五、怎么用

### 方式 A：直接对 Loomy 说（推荐）

> 用 make-knowledge-card-video 技能，把 `知识卡片-聪明的投资者` 做成视频，用布局二

Loomy 会按 6 步推进，每步停下问你「这一步满足要求吗？」，你说继续才往下走。

### 方式 B：自己敲命令

在工作目录下依次执行：

```
python make-knowledge-card-video/scripts/check_copy.py  知识卡片-XXX/配音文案
python make-knowledge-card-video/scripts/tts_gen.py      知识卡片-XXX
python make-knowledge-card-video/scripts/make_samples.py 知识卡片-XXX --layout 2
python make-knowledge-card-video/scripts/build_video.py  知识卡片-XXX --layout 2
python make-knowledge-card-video/scripts/update_index.py 知识卡片-XXX --layout 2
```

常用参数：

| 脚本 | 参数 |
|---|---|
| `check_copy.py` | `--max-sent 26` 单句上限 · `--min 140 --max 220` 字数 · `--rate 3.8` 预估语速 |
| `tts_gen.py` | `--voice` `--rate` `--prosody sentence\|whole` `--gap-period` `--gap-excl` `--gap-turn` `--only 01` 单张重录 · `--no-concat` 不出连播 · `--work` |
| `make_samples.py` | `--layout 1\|2` · `--out` 输出目录 · `--font` |
| `build_video.py` | `--layout 1\|2` · `--work` · `--tts-dir` · `--out` · `--font` · `--focus auto\|off`（互动模式）· `--regions` |
| `build_regions.py` | `<cards-XXX>` · `--out` · `--map`（互动模式：模块坐标 + 句→模块映射） |
| `update_index.py` | `--layout 1\|2` · `--work` · `--out` |

## 六、两套版式

### 配音韵律（V2，v1.2.0 起）

默认按 `。！？` 切句逐句合成，句间插分级静音（句号 0.20s / 感叹问号 0.24s / 「接下来」「最后」转场前 0.28s），再拼成整卡 mp3。语速 −2%，实测约 3.8 字/秒，比 v1.1.0 的整段 +4%（4.4 字/秒）更像真人讲述。词级时间轴字段与旧版一致，字幕与互动高亮零改动；缓存粒度到句，改一句只重配一句。

### 互动模式（逐句点亮 · 两套布局通用）

字幕讲到「≥ 1 亿」时，卡片上「≥ 1 亿」那个模块框就亮起来（金色圆角描边 + 柔光），其余模块压暗降饱和；下一句换到「上百亿」，高亮也跟着换。

三步开启（`build_video.py` 自动检测，有 regions.json 就开）：

1. `python scripts/build_regions.py cards-XXX`（用 playwright 打开卡片 HTML，导出 `.chip/.metric/.panel/.final` 模块包围盒）
2. 写 `_work/知识卡片-XXX/focus_map.json`：每张卡一个数组，按句序给模块序号（`null` = 整卡无焦点）
3. `python scripts/build_video.py 知识卡片-XXX --layout 1`（或 `--layout 2`）

没 regions.json 时行为与旧版完全一致。详细规则见 `SKILL.md` 模块 E-i。

### 两套版式对比

| | 布局一 · 卡片字幕上下 | 布局二 · 卡片字幕左右 |
|---|---|---|
| 画面 | 虚化背景 + 卡片居中满高 | 纯白底，左半字幕 / 右半卡片 |
| 字幕 | 底部居中**单行白字**（带轻阴影，无字幕条），底边 1% | 左半**5 句滚动窗口**：当前句纯黑、已读中灰、未读浅灰 |
| 字号 | 62 起，一行放不下自动缩（下限 28） | 每卡固定（52~64，按该卡最挤的窗口定） |
| 卡片 | 满区域高度、不裁切、两侧虚化铺底 | 四边 3% 安全边距、等比不裁切、居中、羽化 4px |
| 适合 | 横版卡、信息量少的卡 | 竖版卡、想让字幕区更饱满 |

## 七、产物长什么样

以 `知识卡片-聪明的投资者` 为例（布局二）：

```
知识卡片-聪明的投资者/
├── 聪明的投资者-知识卡片视频-布局二.mp4   ← 成片（带布局后缀）
├── 目录索引.md                            ← 总索引（成片/配音/文案/样张/时间轴）
├── 配音/  01-…-配音.mp3 …  00-全部配音连播.mp3
├── 配音文案/  01-…-配音文案.txt …（7 份）
└── 样张/  样张-布局二-代表A-…png 等 4 张
```

中间文件（词时间轴、ASS 字幕、静帧、分段）放在 `_work/`，不会混进交付文件夹。

## 八、常见问题

| 现象 | 处理 |
|---|---|
| 报「找不到字体」 | 加 `--font C:\Windows\Fonts\msyhbd.ttc`，或设 `KNOWLEDGE_CARD_FONT` |
| 配音报错 / 断线 | 脚本会自动重试 4 次；仍失败就重跑一次（已成功的会跳过） |
| 改了文案但配音没变 | 不会——文案 sha1 变了会自动重配（没变才跳过） |
| `build_video.py` 说找不到词时间轴 | 先跑 `tts_gen.py`，或用 `--tts-dir` 指定 json 目录 |
| 文案里出现「超长句警告」 | 把该句按逗号拆成两句，保证单句 ≤26 字 |
| 想换声线 / 语速 / 韵律 | `tts_gen.py --voice <名字> --rate -2%`（默认 03 云扬 + V2 按句停顿）；`--prosody whole` 回退 v1.1.0 整段合成 |

## License

MIT（可自由使用、修改、分发；使用前请自行确认 edge-tts 服务条款及所用语音的合规要求）
