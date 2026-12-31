# -*- coding: utf-8 -*-
"""模块 E · 合成完整成片（16:9 1920×1080）

用法：
    python scripts/build_video.py <知识卡片-系列> --layout 1|2 [--work <中间目录>]
                                  [--tts-dir <词时间轴 json 目录>] [--out <成片路径>] [--font <字体>]
                                  [--keep]（默认保留中间产物；--no-norm 跳过响度）
流程（与 SKILL.md 模块 E 对应）：
  E1 逐张静帧（调 layout.py，无字幕空镜）
  E2 ASS 字幕：逐句、按词时间轴对齐；布局一 一行一屏（单行、可缩放字号、双事件轻阴影）；
                 布局二 一句一块·行数按内容动态（\an7 逐行 1.5×字号定位、\fad(150,120)）
  E3 分段合成（静帧+mp3+ass，段长 = 末尾词结束 + 0.5s 缓冲，apad 补静音）
  E4 concat 拼接（-c copy，失败退回重编码）
  E5 响度标准化（loudnorm I=-16 TP=-1.5 LRA=11，视频流 copy）
  E6 核验清单（时长/流/帧率/音轨/响度/字幕可见性/无黑帧…逐条 OK/FAIL，全 OK 打印 ALL_OK）
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys

import numpy as np
from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import layout as L

try:
    import imageio_ffmpeg
    FF = imageio_ffmpeg.get_ffmpeg_exe()
except ImportError:
    sys.exit("缺少 imageio-ffmpeg：pip install imageio-ffmpeg")

SEG_BUFFER = 0.5      # 段尾缓冲（秒）
SENT_END = "。！？"
PUNCT_RE = re.compile(r"[\s，。！？、：；,.?!:;\"'“”‘’（）()《》【】—…·\-]")

ASS_HEADER = """[Script Info]
ScriptType: v4.00+
PlayResX: 1920
PlayResY: 1080
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: L1,Microsoft YaHei,62,&H00FFFFFF,&H00FFFFFF,&H00000000,&H96000000,-1,0,0,0,100,100,0,0,1,0,0,5,0,0,0,1
Style: L2,Microsoft YaHei,64,&H00000000,&H00000000,&H00000000,&H00000000,-1,0,0,0,100,100,0,0,1,0,0,7,0,0,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""


# ------------------------------------------------------------------ 工具
def clean(s):
    return PUNCT_RE.sub("", s)


def ts(t):
    """ASS 时间戳必须是 H:MM:SS.cc（少一段 libass 会 Bad timestamp 不渲染）"""
    t = max(0.0, float(t))
    h = int(t // 3600)
    m = int((t % 3600) // 60)
    s = t % 60
    return f"{h:d}:{m:02d}:{s:05.2f}"


def esc(s):
    return s.replace("{", "").replace("}", "").replace("\\", "")


def split_sentences(text):
    out, cur = [], ""
    for ch in text.strip():
        cur += ch
        if ch in SENT_END:
            out.append(cur.strip())
            cur = ""
    if cur.strip():
        out.append(cur.strip())
    return out


def display_text(sent):
    """字幕显示：去掉句末的「。」（保留 ？！）"""
    return sent.rstrip("。").strip()


def align_words(sents, words):
    """按「去标点字数」把句子和词边界对齐 → [(sent, t0, t1)]；词边界不含标点"""
    res, wi, n = [], 0, len(words)
    for s in sents:
        need = len(clean(s))
        acc, i0, last_end = 0, wi, None
        while wi < n and acc < need:
            w = words[wi]
            acc += len(clean(w["w"]))
            last_end = w["o"] + w["d"]
            wi += 1
        t0 = words[i0]["o"] if i0 < wi else (res[-1][2] if res else 0.0)
        t1 = last_end if last_end is not None else t0
        res.append((s, t0, t1))
    if wi < n:
        print(f"    注意：还有 {n - wi} 个词未对齐（文案/词边界可能不一致）")
    return res


def audio_duration(path):
    p = subprocess.run([FF, "-hide_banner", "-i", path], capture_output=True,
                       text=True, encoding="utf-8", errors="ignore")
    m = re.search(r"Duration: (\d+):(\d+):([\d.]+)", p.stderr)
    if not m:
        return None
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))


# ------------------------------------------------------------------ E2 ASS
def build_ass(key, layout_no, timed, dur, font_path):
    """timed: [(sent, t0, t1)]  →  (ass_text, events_manifest)"""
    ev = []
    manifest = []
    if layout_no == 1:
        g = L.geom_topbottom()
        cy = g["sub_center_y"]
        for sent, t0, t1 in timed:
            disp = display_text(sent)
            if not disp:
                continue
            _f, size = L.fit_one_line(disp, font_path)
            txt = esc(disp)
            # 层0 轻阴影（黑、alpha 150、blur 5、偏移 +2/+4）→ 复刻样张
            ev.append(f"Dialogue: 0,{ts(t0)},{ts(min(t1, dur))},L1,,0,0,0,,"
                      f"{{\\an5\\pos({L.W // 2 + L.L1_SHADOW['dx']},{cy + L.L1_SHADOW['dy']})"
                      f"\\fs{size}\\1c&H000000&\\1a&H96&\\blur{L.L1_SHADOW['blur']}}}{txt}")
            # 层1 白字
            ev.append(f"Dialogue: 1,{ts(t0)},{ts(min(t1, dur))},L1,,0,0,0,,"
                      f"{{\\an5\\pos({L.W // 2},{cy})\\fs{size}}}{txt}")
            manifest.append(dict(kind="line", text=disp, t0=t0, t1=min(t1, dur), size=size,
                                 x=L.W // 2, y=cy))
    else:
        # 布局二滚动窗口版：窗口 = 当前句 ± L2_WINDOW_K 句；事件从本句 t0 持续到下一句 t0（句间停顿也不空）
        x0 = L.L2_SUB_MARGIN_X
        sents = [s for s, _t0, _t1 in timed]
        n = len(sents)
        f, size, line_h = L.fit_window_card(sents, font_path)
        for i in range(n):
            lo, hi = L.window_of(n, i, L.L2_WINDOW_K)
            lines, lidx, line_h = L._wrap_window(sents[lo:hi], f, size)
            block_h = len(lines) * line_h
            top = L.L2_SUB_MARGIN_Y + (L.H - 2 * L.L2_SUB_MARGIN_Y - block_h) // 2
            # libass \an7 的顶与 PIL 的 la 锚点有度量差 → 线性校准（实测 0.75×字号−34）
            y_off = round(0.75 * size - 34)
            t0 = timed[i][1]
            t1 = timed[i + 1][1] if i + 1 < n else dur          # 最后一句留到段尾（句尾停顿也不空）
            fade = "\\fad(200,0)" if i == 0 else ("\\fad(0,200)" if i == n - 1 else "")
            for j, ln in enumerate(lines):
                s = lo + lidx[j]
                col = "\\1c&H000000&" if s == i else ("\\1c&H8C8C8C&" if s < i else "\\1c&HB9B9B9&")
                y = top + j * line_h + y_off
                ev.append(f"Dialogue: 1,{ts(t0)},{ts(min(t1, dur))},L2,,0,0,0,,"
                          f"{{\\an7\\pos({x0},{y})\\fs{size}{col}{fade}}}{esc(ln)}")
            manifest.append(dict(kind="window", cur=i, t0=t0, t1=min(t1, dur), size=size,
                                 lines=lines, line_idx=lidx, line_h=line_h, top=top,
                                 window=[lo, hi], block_h=block_h))
    ass = ASS_HEADER + "\n".join(ev) + "\n"
    return ass, manifest


# ------------------------------------------------------------------ E3 分段
def rel(p, cwd):
    return os.path.relpath(p, cwd).replace("\\", "/")


def build_segment(frame, mp3, ass_path, fonts_dir, seg_out, seg_dur, cwd):
    vf = f"ass={rel(ass_path, cwd)}:fontsdir={rel(fonts_dir, cwd)}"
    cmd = [FF, "-y", "-hide_banner", "-loglevel", "error",
           "-loop", "1", "-framerate", "30", "-i", frame,
           "-i", mp3,
           "-vf", vf, "-af", "apad",
           "-c:v", "libx264", "-preset", "medium", "-crf", "20",
           "-pix_fmt", "yuv420p", "-r", "30",
           "-c:a", "aac", "-b:a", "160k", "-ar", "48000",
           "-t", f"{seg_dur:.2f}", seg_out]
    r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True,
                       encoding="utf-8", errors="ignore")
    if r.returncode != 0:
        return False, r.stderr[-600:]
    return True, ""


def build_segment_seq(frame_list, mp3, ass_path, fonts_dir, seg_out, seg_dur, cwd):
    """互动模式分段：frame_list = [(png, start_sec), ...]，末帧持续到 seg_dur。
    用 concat demuxer 串图（每张 duration = 下一张 start − 本张 start），再 fps=30 → ass → 配音。"""
    lst = os.path.splitext(seg_out)[0] + "_frames.txt"
    n = len(frame_list)
    with open(lst, "w", encoding="utf-8") as f:
        for i, (fp, st) in enumerate(frame_list):
            end = frame_list[i + 1][1] if i + 1 < n else seg_dur
            f.write(f"file '{fp.replace(os.sep, '/')}'\n")
            f.write(f"duration {max(0.04, end - st):.3f}\n")
        f.write(f"file '{frame_list[-1][0].replace(os.sep, '/')}'\n")  # 重复末帧：最后一段 duration 才生效
    vf = f"fps=30,ass={rel(ass_path, cwd)}:fontsdir={rel(fonts_dir, cwd)}"
    cmd = [FF, "-y", "-hide_banner", "-loglevel", "error",
           "-f", "concat", "-safe", "0", "-i", lst,
           "-i", mp3,
           "-vf", vf, "-af", "apad",
           "-c:v", "libx264", "-preset", "medium", "-crf", "20",
           "-pix_fmt", "yuv420p", "-r", "30",
           "-c:a", "aac", "-b:a", "160k", "-ar", "48000",
           "-t", f"{seg_dur:.2f}", seg_out]
    r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True,
                       encoding="utf-8", errors="ignore")
    if r.returncode != 0:
        return False, r.stderr[-600:]
    return True, ""


# ------------------------------------------------------------------ E6 核验
def probe(path):
    p = subprocess.run([FF, "-hide_banner", "-i", path], capture_output=True,
                       text=True, encoding="utf-8", errors="ignore")
    s = p.stderr
    d = re.search(r"Duration: (\d+):(\d+):([\d.]+)", s)
    dur = int(d.group(1)) * 3600 + int(d.group(2)) * 60 + float(d.group(3)) if d else None
    v = re.search(r"Video: (\w+) .*?(\d{3,5})x(\d{3,5}).*?([\d.]+) fps", s)
    a = re.search(r"Audio: (\w+) .*?(\d+) Hz, (\w+)", s)
    return dict(dur=dur, vcodec=v.group(1) if v else None,
                w=int(v.group(2)) if v else None, h=int(v.group(3)) if v else None,
                fps=float(v.group(4)) if v else None,
                acodec=a.group(1) if a else None, asr=int(a.group(2)) if a else None)


def volume(path):
    p = subprocess.run([FF, "-hide_banner", "-i", path, "-af", "volumedetect",
                        "-vn", "-f", "null", "-"], capture_output=True,
                       text=True, encoding="utf-8", errors="ignore")
    mean = re.search(r"mean_volume: ([-\d.]+) dB", p.stderr)
    mx = re.search(r"max_volume: ([-\d.]+) dB", p.stderr)
    return (float(mean.group(1)) if mean else None, float(mx.group(1)) if mx else None)


def extract_frame(video, t, out_png):
    subprocess.run([FF, "-y", "-hide_banner", "-loglevel", "error", "-ss", f"{t:.2f}",
                    "-i", video, "-frames:v", "1", out_png], capture_output=True)


def check_video(video, layout_no, cards_manifest, total_expected, frame_dir):
    """返回 (rows, ok_all)；rows: [(项目, ok, 说明)]"""
    rows = []
    info = probe(video)
    ok = info["dur"] is not None and abs(info["dur"] - total_expected) <= 0.3
    rows.append(("时长 = 各段之和（±0.3s）", ok, f'{info["dur"]} vs {total_expected:.2f}'))
    rows.append(("视频流 1920×1080", info["w"] == 1920 and info["h"] == 1080,
                 f'{info["w"]}×{info["h"]} {info["vcodec"]}'))
    rows.append(("帧率 30fps", info["fps"] is not None and abs(info["fps"] - 30) < 0.1,
                 str(info["fps"])))
    rows.append(("音频流 AAC 48kHz", info["acodec"] == "aac" and info["asr"] == 48000,
                 f'{info["acodec"]} {info["asr"]}'))
    mean, mx = volume(video)
    rows.append(("响度 mean ≈ -19dB（±3）", mean is not None and -22 <= mean <= -16,
                 f"{mean} dB"))
    rows.append(("峰值不超过 -1dB", mx is not None and mx <= -0.5, f"{mx} dB"))

    os.makedirs(frame_dir, exist_ok=True)
    ok_sub, bad = True, []
    for c in cards_manifest:
        off = c["offset"]
        for j, item in enumerate([c["manifest"][0], c["manifest"][len(c["manifest"]) // 2]]):
            t = off + (item["t0"] + item["t1"]) / 2
            png = os.path.join(frame_dir, f'sub_{c["key"]}_{j}.png')
            extract_frame(video, t, png)
            img = Image.open(png).convert("RGB")
            a = np.asarray(img).astype(int)
            if layout_no == 1:
                g = L.geom_topbottom()
                slot = a[g["slot_top"]:g["slot_bottom"]]
                white = int((slot.min(axis=2) >= 200).sum())
                good = white > 500
                if not good:
                    bad.append(f'{c["key"]} t={t:.1f} 槽内白字像素={white}')
            else:
                luma = np.asarray(img.convert("L")).astype(int)
                sub = luma[:, :L.HALF]
                ys, xs = np.where(sub < 245)          # 全部字幕墨迹（含三档灰）
                dark = int((sub < 80).sum())          # 当前句纯黑
                if len(ys) < 500:
                    good = False
                    bad.append(f'{c["key"]} t={t:.1f} 左半字幕墨迹不足')
                else:
                    cy = (ys.min() + ys.max()) // 2
                    good = bool(xs.min() >= L.L2_SUB_MARGIN_X and xs.max() <= L.HALF - L.L2_SUB_MARGIN_R
                                and ys.min() >= L.L2_SUB_MARGIN_Y and ys.max() <= L.H - L.L2_SUB_MARGIN_Y
                                and abs(cy - 540) <= 8 and dark > 500)
                    if not good:
                        bad.append(f'{c["key"]} t={t:.1f} ink x {xs.min()}~{xs.max()} y {ys.min()}~{ys.max()} cy {cy} dark {dark}')
            ok_sub = ok_sub and good
    rows.append(("字幕可见性（每卡 2 个时点抽帧）", ok_sub, "全部命中" if ok_sub else "; ".join(bad[:4])))

    # E6b 互动高亮核验（仅互动模式）：焦点框内=基础帧（几乎不变）、框外显著压暗、框缘有金线
    fc_list = [c for c in cards_manifest if c.get("focus")]
    if fc_list:
        ok_f, bad_f = True, []
        for c in fc_list:
            fc = c["focus"]
            png = os.path.join(frame_dir, f'focus_{c["key"]}.png')
            extract_frame(video, c["offset"] + fc["t"], png)
            fimg = np.asarray(Image.open(png).convert("RGB")).astype(float)
            bimg = np.asarray(Image.open(fc["frame"]).convert("RGB")).astype(float)
            x0, y0, x1, y1 = fc["card_box"]
            bx0, by0, bx1, by1 = fc["box"]
            d_in = float(np.abs(fimg[by0 + 14:by1 - 14, bx0 + 14:bx1 - 14]
                               - bimg[by0 + 14:by1 - 14, bx0 + 14:bx1 - 14]).mean())
            mask = np.zeros(fimg.shape[:2], bool)
            mask[y0:y1, x0:x1] = True
            mask[by0 - 10:by1 + 10, bx0 - 10:bx1 + 10] = False
            ratio = float(fimg[mask].mean() / max(1e-6, bimg[mask].mean()))
            ring = np.zeros(fimg.shape[:2], bool)
            ring[by0 - 6:by1 + 6, bx0 - 6:bx1 + 6] = True
            ring[by0 + 8:by1 - 8, bx0 + 8:bx1 - 8] = False
            gold = int(((fimg[..., 0] > 150) & (fimg[..., 1] > 120) &
                        (fimg[..., 0] - fimg[..., 2] > 50) & ring).sum())
            good = d_in < 8.0 and ratio < 0.80 and gold > 300
            if not good:
                bad_f.append(f'{c["key"]} 框内差={d_in:.1f} 框外亮度比={ratio:.2f} 金线={gold}px')
            ok_f = ok_f and good
        rows.append(("互动高亮：焦点框金线 + 非焦点压暗（每卡 1 个时点）", ok_f,
                     f"{len(fc_list)} 张卡全部命中" if ok_f else "; ".join(bad_f[:4])))
    # 黑帧检查
    png = os.path.join(frame_dir, "mid.png")
    extract_frame(video, total_expected / 2, png)
    lum = float(np.asarray(Image.open(png).convert("L")).mean()) if os.path.exists(png) else 0
    rows.append(("画面非空（中段平均亮度 > 20）", lum > 20, f"{lum:.1f}"))
    return [(n, bool(o), s) for n, o, s in rows], all(bool(r[1]) for r in rows)


# ------------------------------------------------------------------ main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("proj", help="知识卡片-<系列名> 文件夹")
    ap.add_argument("--layout", type=int, choices=[1, 2], required=True)
    ap.add_argument("--work", default="")
    ap.add_argument("--tts-dir", default="")
    ap.add_argument("--out", default="")
    ap.add_argument("--font", default="")
    ap.add_argument("--no-norm", action="store_true")
    ap.add_argument("--focus", choices=["auto", "off"], default="auto",
                    help="互动模式（逐句点亮，两套布局通用）：auto=有 regions.json 就开，off=关")
    ap.add_argument("--regions", default="", help="regions.json 路径（默认搜 _work/<系列>/regions.json）")
    a = ap.parse_args()

    proj = os.path.abspath(a.proj)
    series = os.path.basename(proj).replace("知识卡片-", "")
    work = os.path.abspath(a.work) if a.work else os.path.join(
        os.path.dirname(proj), "_work", os.path.basename(proj), "video")
    for d in ("frames", "ass", "seg", "chi"):
        os.makedirs(os.path.join(work, d), exist_ok=True)

    # 词时间轴目录：显式 --tts-dir → <parent>/_work/<项目名>/tts → <项目>/_work/tts
    tts_dirs = [os.path.abspath(a.tts_dir)] if a.tts_dir else []
    tts_dirs += [os.path.join(os.path.dirname(proj), "_work", os.path.basename(proj), "tts"),
                 os.path.join(proj, "_work", "tts")]
    tts_dir = next((d for d in tts_dirs if d and os.path.isdir(d)), None)
    if not tts_dir:
        sys.exit("找不到词时间轴 json 目录（先跑 tts_gen.py，或用 --tts-dir 指定）")

    font_path = L.resolve_font(a.font or None)
    # 互动模式：regions.json（build_regions.py 产物：模块包围盒 + 句→模块 map）
    regions, regions_path = None, ""
    if a.focus != "off":
        cands = [os.path.abspath(a.regions)] if a.regions else []
        cands += [os.path.join(os.path.dirname(proj), "_work", os.path.basename(proj), "regions.json"),
                  os.path.join(proj, "_work", "regions.json")]
        regions_path = next((c for c in cands if c and os.path.exists(c)), "")
        if regions_path:
            regions = json.load(open(regions_path, encoding="utf-8"))
    focus_on = bool(regions) and a.layout in (1, 2)
    if regions_path:
        print(f"互动模式：{os.path.basename(regions_path)}（{'开' if focus_on else '关'}）")
    fonts_dir = os.path.join(work, "fonts")
    os.makedirs(fonts_dir, exist_ok=True)
    fname = os.path.basename(font_path)
    if not os.path.exists(os.path.join(fonts_dir, fname)):
        shutil.copyfile(font_path, os.path.join(fonts_dir, fname))
    font_use = os.path.join(fonts_dir, fname)

    cards = sorted(f for f in os.listdir(proj)
                   if re.match(r"^\d+-.*\.(png|jpg|jpeg|webp)$", f, re.I))
    if not cards:
        sys.exit("项目里没有 01-xxx.png 这样的卡片图")

    out = a.out or os.path.join(proj, f"{series}-知识卡片视频-布局{('一' if a.layout == 1 else '二')}.mp4")
    cwd = os.path.commonpath([proj, work])

    segs, manifest_all = [], []
    total = 0.0
    for cf in cards:
        key = cf.split("-")[0]
        base = os.path.splitext(cf)[0]
        card_path = os.path.join(proj, cf)
        txt_path = os.path.join(proj, "配音文案", f"{base}-配音文案.txt")
        mp3 = os.path.join(proj, "配音", f"{base}-配音.mp3")
        jp = os.path.join(tts_dir, f"{key}.json")
        if not (os.path.exists(txt_path) and os.path.exists(mp3) and os.path.exists(jp)):
            sys.exit(f"缺文件：{base}（文案/配音/词时间轴）")
        text = open(txt_path, encoding="utf-8").read().strip()
        raw = json.load(open(jp, encoding="utf-8"))
        words = raw if isinstance(raw, list) else raw.get("words", [])

        print(f"== {key} {base} ==")
        # E1 静帧（同源 layout.py，无字幕）
        frame = os.path.join(work, "frames", f"{key}.png")
        if a.layout == 1:
            img, _d = L.render_topbottom(card_path, None, font_use)
        else:
            img, _d = L.render_leftright(card_path, None, font_use)
        img.save(frame)

        # E2 ASS
        timed = align_words(split_sentences(text), words)
        adur = audio_duration(mp3) or timed[-1][2]
        dur = max(adur, timed[-1][2]) + SEG_BUFFER
        ass_txt, man = build_ass(key, a.layout, timed, dur, font_use)
        ass_path = os.path.join(work, "ass", f"{key}.ass")
        open(ass_path, "w", encoding="utf-8").write(ass_txt)

        # E1b 互动模式：逐句焦点帧（两套布局通用 + regions.json：句序 → 模块序号 → 金线高亮帧）
        frame_seq, focus_check = None, None
        if focus_on and key in regions and regions[key].get("regions"):
            rgs = regions[key]["regions"]
            mp = regions[key].get("map") or []
            cache, seq = {}, []
            for i in range(len(timed)):
                ri = mp[i] if i < len(mp) else None
                if not (isinstance(ri, int) and 0 <= ri < len(rgs)):
                    ri = None
                if ri not in cache:
                    if ri is None:
                        cache[ri] = frame
                    else:
                        fb = L.region_to_frame(_d["card_box"], rgs[ri]["box"])
                        fimg, _fd = L.apply_focus(img.copy(), _d["card_box"], fb)
                        fp = os.path.join(work, "frames", f"{key}_f{ri}.png")
                        fimg.save(fp)
                        cache[ri] = fp
                seq.append((cache[ri], ri))
            starts = [0.0] + [t[1] for t in timed[1:]]
            for i in range(1, len(starts)):
                starts[i] = max(starts[i], starts[i - 1] + 0.05)
            frame_seq = [(seq[i][0], starts[i]) for i in range(len(timed))]
            cand = [i for i, (_p, r) in enumerate(seq) if r is not None]
            if cand:
                ci = cand[len(cand) // 2]
                t_chk = (starts[ci] + (starts[ci + 1] if ci + 1 < len(starts) else dur)) / 2
                focus_check = dict(i=ci, region=seq[ci][1], t=round(t_chk, 2),
                                   box=L.region_to_frame(_d["card_box"], rgs[seq[ci][1]]["box"]),
                                   card_box=list(_d["card_box"]), frame=frame)

        # E3 分段
        seg = os.path.join(work, "seg", f"{key}.mp4")
        if frame_seq:
            ok, err = build_segment_seq(frame_seq, mp3, ass_path, fonts_dir, seg, dur, cwd)
        else:
            ok, err = build_segment(frame, mp3, ass_path, fonts_dir, seg, dur, cwd)
        if not ok:
            sys.exit(f"分段失败 {key}: {err}")
        segs.append(seg)
        manifest_all.append(dict(key=key, name=base.split("-", 1)[-1], offset=total,
                                 seg_dur=round(dur, 2), manifest=man, focus=focus_check))
        fn = f" | 焦点帧 {len(cache)} 张/{len(timed)} 句" if frame_seq else ""
        print(f"  段长 {dur:.2f}s（音频 {adur:.2f}s + 缓冲 {SEG_BUFFER}）| 句 {len(timed)} | 事件 {len(man)}{fn}")
        total += dur

    # E4 concat
    lst = os.path.join(work, "concat.txt")
    with open(lst, "w", encoding="utf-8") as f:
        for s in segs:
            f.write(f"file '{os.path.abspath(s)}'\n")
    joined = os.path.join(work, "joined.mp4")
    r = subprocess.run([FF, "-y", "-hide_banner", "-loglevel", "error", "-f", "concat",
                        "-safe", "0", "-i", lst, "-c", "copy", joined],
                       capture_output=True, text=True, encoding="utf-8", errors="ignore")
    if r.returncode != 0:
        print("concat copy 失败，退回重编码…")
        r = subprocess.run([FF, "-y", "-hide_banner", "-loglevel", "error", "-f", "concat",
                            "-safe", "0", "-i", lst, "-c:v", "libx264", "-preset", "medium",
                            "-crf", "20", "-c:a", "aac", "-b:a", "160k", joined],
                           capture_output=True, text=True, encoding="utf-8", errors="ignore")
        if r.returncode != 0:
            sys.exit("concat 失败：" + r.stderr[-400:])

    # E5 响度标准化（视频流 copy）
    final = out
    if not a.no_norm:
        r = subprocess.run([FF, "-y", "-hide_banner", "-loglevel", "error", "-i", joined,
                            "-af", "loudnorm=I=-16:TP=-1.5:LRA=11",
                            "-c:v", "copy", "-c:a", "aac", "-b:a", "160k", "-ar", "48000",
                            "-movflags", "+faststart", final],
                           capture_output=True, text=True, encoding="utf-8", errors="ignore")
        if r.returncode != 0:
            sys.exit("响度标准化失败：" + r.stderr[-400:])
    else:
        shutil.copyfile(joined, final)

    # E6 核验
    print(f"\n成片：{final}（{os.path.getsize(final) / 1e6:.1f} MB）")
    rows, ok_all = check_video(final, a.layout, manifest_all, total,
                                 os.path.join(work, "chk"))
    print("\n=== E6 核验 ===")
    for name, ok, note in rows:
        print(f"[{'OK' if ok else 'FAIL'}] {name}{('：' + note) if note else ''}")
    json.dump(dict(out=final, layout=a.layout, total=round(total, 2), cards=manifest_all,
                   checks=[dict(item=n, ok=o, note=s) for n, o, s in rows]),
              open(os.path.join(work, "manifest.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)
    print("ALL_OK" if ok_all else "HAS_FAIL")
    sys.exit(0 if ok_all else 1)


if __name__ == "__main__":
    main()
