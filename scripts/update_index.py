# -*- coding: utf-8 -*-
"""模块 F · 生成 / 更新 目录索引.md（产物有新增/修改/删除时重跑即可同步）

用法：
    python scripts/update_index.py <知识卡片-系列> [--layout 1|2] [--work <含 manifest.json 的中间目录>]
                                [--out <索引路径，默认 <项目>/目录索引.md>]

扫描项目文件夹：成片 mp4（含布局后缀）/ 配音 / 配音文案 / 样张 / 原始素材 / 时间轴（来自 manifest.json）。
"""
import argparse
import datetime
import os
import re
import subprocess

try:
    import imageio_ffmpeg
    FF = imageio_ffmpeg.get_ffmpeg_exe()
except ImportError:
    FF = None

LAYOUT_DESC = {1: "布局一（卡片字幕上下）", 2: "布局二（卡片字幕左右）"}
VOICE_NAME = {
    "zh-CN-XiaoxiaoNeural": "晓晓", "zh-CN-XiaoyiNeural": "晓伊",
    "zh-CN-YunyangNeural": "03 云扬", "zh-CN-YunxiNeural": "04 云希",
    "zh-CN-YunjianNeural": "05 云健", "zh-CN-YunxiaNeural": "06 云夏",
    "zh-CN-liaoning-XiaobeiNeural": "07 晓北", "zh-CN-shaanxi-XiaoniNeural": "08 晓妮",
    "zh-TW-HsiaoChenNeural": "09 晓辰", "zh-TW-HsiaoYuNeural": "10 晓妁",
    "zh-TW-YunJheNeural": "11 云哲", "zh-HK-HiuMaanNeural": "12 晓曼",
    "zh-HK-HiuGaaiNeural": "13 晓佳", "zh-HK-WanLungNeural": "14 阿龙",
}
VIDEO_RE = re.compile(r".*知识卡片视频.*\.mp4$")


def dur(path):
    if not FF:
        return None
    p = subprocess.run([FF, "-hide_banner", "-i", path], capture_output=True,
                       text=True, encoding="utf-8", errors="ignore")
    m = re.search(r"Duration: (\d+):(\d+):([\d.]+)", p.stderr)
    if not m:
        return None
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))


def mmss(t):
    m = int(t // 60)
    return f"{m:02d}:{t - m * 60:05.2f}"


def img_size(path):
    try:
        from PIL import Image
        w, h = Image.open(path).size
        return f"{w}×{h}"
    except Exception:  # noqa: BLE001
        return ""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("proj", help="知识卡片-<系列名> 文件夹")
    ap.add_argument("--layout", type=int, choices=[1, 2])
    ap.add_argument("--work", default="")
    ap.add_argument("--out", default="")
    a = ap.parse_args()

    proj = os.path.abspath(a.proj)
    series = os.path.basename(proj).replace("知识卡片-", "")
    work = os.path.abspath(a.work) if a.work else os.path.join(
        os.path.dirname(proj), "_work", os.path.basename(proj), "video")
    out = os.path.abspath(a.out) if a.out else os.path.join(proj, "目录索引.md")

    files = os.listdir(proj)
    cards = sorted(f for f in files if re.match(r"^\d+-.*\.(png|jpg|jpeg|webp)$", f, re.I))
    videos = sorted(f for f in files if VIDEO_RE.match(f))
    docs = sorted(f for f in files if f.lower().endswith((".docx", ".pdf", ".md")) and f != "目录索引.md")

    dub_dir = os.path.join(proj, "配音")
    copy_dir = os.path.join(proj, "配音文案")
    sample_dir = os.path.join(proj, "样张")
    dubs = sorted(f for f in os.listdir(dub_dir) if f.endswith(".mp3")) if os.path.isdir(dub_dir) else []
    copies = sorted(f for f in os.listdir(copy_dir) if f.endswith(".txt")) if os.path.isdir(copy_dir) else []
    samples = sorted(f for f in os.listdir(sample_dir) if f.endswith(".png")) if os.path.isdir(sample_dir) else []

    # 声线（从 tts json 读；找不到用默认）
    voice, rate = "zh-CN-YunyangNeural", "-2%"
    tts_dirs = [os.path.join(os.path.dirname(proj), "_work", os.path.basename(proj), "tts"),
                os.path.join(proj, "_work", "tts")]
    for d in tts_dirs:
        js = [f for f in os.listdir(d) if f.endswith(".json")] if os.path.isdir(d) else []
        if js:
            import json
            try:
                j = json.load(open(os.path.join(d, js[0]), encoding="utf-8"))
                if isinstance(j, dict):
                    voice, rate = j.get("voice", voice), j.get("rate", rate)
                    break
            except Exception:  # noqa: BLE001
                pass

    # 时间轴：优先 manifest.json（build_video.py 产出）
    timeline = []
    mf = os.path.join(work, "manifest.json")
    if os.path.exists(mf):
        import json
        m = json.load(open(mf, encoding="utf-8"))
        for c in m.get("cards", []):
            o, d = c["offset"], c["seg_dur"]
            timeline.append((c["key"], c["name"], f"{mmss(o)} – {mmss(o + d)}"))
        if not a.layout and m.get("layout") in (1, 2):
            a.layout = m["layout"]

    L = []
    L.append(f"# 《{series}》知识卡片视频 · 目录索引\n")
    L.append(f"- 系列文件夹：`知识卡片-{series}`（{len(cards)} 张卡片）")
    L.append("- 成片规格：16:9 横版 · 1920×1080 · 30fps · MP4 (H.264 / AAC)")
    if a.layout:
        L.append(f"- 版式：{LAYOUT_DESC[a.layout]}")
    vname = VOICE_NAME.get(voice, voice)
    L.append(f"- 配音声线：{vname}（{voice}） · 语速 {rate}")
    L.append(f"- 最后更新：{datetime.date.today().isoformat()}\n")

    L.append("## 成片\n")
    L.append("| 文件 | 时长 | 说明 |")
    L.append("|---|---|---|")
    for v in videos:
        d = dur(os.path.join(proj, v))
        L.append(f"| {v} | {mmss(d) if d else '—'} | 卡片画面 + 配音 + 字幕 完整成片 |")
    if not videos:
        L.append("| — | — | 还没有成片 |")
    L.append("")

    L.append("## 配音\n")
    L.append("| 序号 | 卡片 | 时长 | 文件 |")
    L.append("|---|---|---|---|")
    for f in dubs:
        if f.startswith("00-"):        # 连播单列
            continue
        d = dur(os.path.join(dub_dir, f))
        parts = f[:-4].split("-")
        key, name = parts[0], "-".join(parts[1:]).replace("-配音", "")
        L.append(f"| {key} | {name} | {d:.1f}s | 配音/{f} |" if d else f"| {key} | {name} | — | 配音/{f} |")
    for f in dubs:
        if f.startswith("00-"):
            d = dur(os.path.join(dub_dir, f))
            L.append(f"| — | 全部配音连播 | {d:.1f}s | 配音/{f} |" if d else f"| — | 全部配音连播 | — | 配音/{f} |")
    L.append("")

    L.append("## 配音文案\n")
    L.append("| 序号 | 卡片 | 文件 |")
    L.append("|---|---|---|")
    for f in copies:
        key = f.split("-")[0]
        name = f[:-len("-配音文案.txt")].split("-", 1)[-1] if "-配音文案.txt" in f else f
        L.append(f"| {key} | {name} | 配音文案/{f} |")
    L.append("")

    L.append("## 版式样张\n")
    L.append("| 文件 | 说明 |")
    L.append("|---|---|")
    for f in samples:
        L.append(f"| 样张/{f} | 版式样张（1920×1080） |")
    if not samples:
        L.append("| — | 暂无样张 |")
    L.append("")

    L.append("## 原始素材\n")
    L.append("| 文件 | 说明 |")
    L.append("|---|---|")
    for c in cards:
        L.append(f"| {c} | 卡片原图 {img_size(os.path.join(proj, c))} |")
    for d in docs:
        L.append(f"| {d} | 内容来源文档 |")
    L.append("")

    if timeline:
        L.append("## 时间轴\n")
        L.append("| 序号 | 卡片 | 时间轴 |")
        L.append("|---|---|---|")
        for key, name, span in timeline:
            L.append(f"| {key} | {name} | {span} |")
        L.append("")

    txt = "\n".join(L) + "\n"
    open(out, "w", encoding="utf-8").write(txt)
    print(f"目录索引已更新：{out}")
    print(f"  成片 {len(videos)} 个 | 配音 {len(dubs)} 条 | 文案 {len(copies)} 份 | 样张 {len(samples)} 张 | 时间轴 {len(timeline)} 段")


if __name__ == "__main__":
    main()
