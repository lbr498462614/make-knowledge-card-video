# -*- coding: utf-8 -*-
"""共享版式（样张 / 成片同源）——16:9 横版 1920×1080 两套布局的唯一来源。

布局一 topbottom（卡片字幕上下）：
    baseline x 不裁切的等比卡片满区域高度居中 + 虚化铺底
    + 底部居中单行白色粗体大字（无字幕条，轻阴影，底边 1%，超长自动缩字号保一行）
布局二 leftright（卡片字幕左右）【滚动窗口版】：
    白底；左半区显示「当前句 + 前后各 2 句」的 5 句窗口（当前句纯黑、已读中灰、未读浅灰，
    字号每卡固定（按该卡最挤的窗口定），整块在安全框内垂直居中，窗口随当前句滑动）；
    + 右半卡片（四边 3% 安全边距，等比自适应、不裁切、居中，四边羽化 4px）

样张脚本 make_samples.py 与成片脚本 build_video.py 都 import 本模块，改参数只改这里。
所有渲染函数都是纯函数：返回 (PIL.Image, diag dict)，不写文件。
"""
import os
import re
from PIL import Image, ImageDraw, ImageFilter, ImageFont
import numpy as np

# ---------------------------------------------------------------- 基本尺寸
W, H = 1920, 1080
HALF = W // 2

# ---------------------------------------------------------------- 布局一参数
L1_SUB_SIZE = 62            # 字幕基准字号（基准槽高 = 该字号 ascent+descent）
L1_SUB_SIZE_MIN = 28        # 超长句缩字号的下限（52 字的极端长句也能装一行）
L1_SUB_MARGIN_X = 80        # 单行左右各留 80 → 单行最大宽 1760
L1_SUB_MAX_W = W - 2 * L1_SUB_MARGIN_X
L1_BOTTOM_GAP_PCT = 0.01    # 底边安全边距 1%（1080 → 11px）
L1_SHADOW = dict(dx=2, dy=4, blur=5, alpha=150)   # 白字轻阴影（去条后保证对比度）

# ---------------------------------------------------------------- 布局二参数
L2_SUB_MARGIN_X = round(HALF * 0.10)   # 字幕左侧安全边距 10%（半区宽）→ 96
L2_SUB_MARGIN_R = round(W * 0.01)      # 字幕块右侧安全边距：距中线 1%（画面宽 1%）→ 19（中线 960，右界 941）
L2_SUB_MARGIN_Y = round(H * 0.10)      # 字幕上下安全边距 10%（画面高）→ 108
L2_SUB_SIZE = 64                       # 字幕基准字号
L2_SUB_SIZE_MIN = 36
L2_SUB_LINE_H = 1.5                    # 行高倍数（行数不定，按内容动态调整，只受安全框约束）
L2_CARD_MARGIN_X = round(HALF * 0.03)  # 卡片左右安全边距 3%（半区宽）→ 29
L2_CARD_MARGIN_Y = round(H * 0.03)     # 卡片上下安全边距 3%（画面高）→ 32
L2_FEATHER = 4                         # 卡片四边羽化 4px（满版卡内容贴边，10px 会淡化贴边文字）

# 布局二左侧字幕：滚动窗口（当前句 ± K 句）+ 三档灰度
L2_WINDOW_K = 2                        # ±2 句 → 5 句窗口（窗口始终满 5 句，首尾 clamp）
L2_CUR_COLOR = (0, 0, 0)               # 当前句：纯黑
L2_READ_COLOR = (140, 140, 140)        # 已读：中灰
L2_TODO_COLOR = (185, 185, 185)        # 未读：浅灰

PUNCT_NO_START = "，。！？、：；）》」』】”’"

try:                                # 中文分词：超宽短语按词边界断行，不拆词
    import logging
    import jieba
    jieba.setLogLevel(logging.WARNING)
    _HAS_JIEBA = True
except Exception:                  # noqa: BLE001
    _HAS_JIEBA = False


def _split_words(s):
    if _HAS_JIEBA:
        return [w for w in jieba.lcut(s) if w]
    return list(s)

_FONT_PATH = None
_FONT_CACHE = {}


# ---------------------------------------------------------------- 字体
def resolve_font(font_path=None):
    """找中文粗体字体：参数 → 环境变量 → 技能包 fonts/ → 系统常见路径"""
    if font_path and os.path.exists(font_path):
        return font_path
    here = os.path.dirname(os.path.abspath(__file__))
    cands = [
        os.environ.get("KNOWLEDGE_CARD_FONT"),
        os.path.join(here, "..", "fonts", "msyhbd.ttc"),
        os.path.join(here, "..", "fonts", "NotoSansCJK-Bold.ttc"),
        r"C:\Windows\Fonts\msyhbd.ttc",
        r"C:\Windows\Fonts\msyh.ttc",
        r"C:\Windows\Fonts\simhei.ttf",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
        "/usr/share/fonts/truetype/noto/NotoSansCJK-Bold.ttc",
        "/System/Library/Fonts/PingFang.ttc",
    ]
    for c in cands:
        if c and os.path.exists(c):
            return c
    raise FileNotFoundError("找不到中文粗体字体，请用 --font 指定（如 C:/Windows/Fonts/msyhbd.ttc）")


def font_at(size, font_path=None):
    global _FONT_PATH
    if font_path:
        _FONT_PATH = resolve_font(font_path)
    if _FONT_PATH is None:
        _FONT_PATH = resolve_font()
    key = (int(size), _FONT_PATH)
    if key not in _FONT_CACHE:
        _FONT_CACHE[key] = ImageFont.truetype(_FONT_PATH, int(size))
    return _FONT_CACHE[key]


# ---------------------------------------------------------------- 通用几何
def contain(im, mw, mh):
    """等比缩放塞进 mw×mh，不裁切（round 避免浮点截断差 1px）"""
    r = min(mw / im.width, mh / im.height)
    return im.resize((max(1, round(im.width * r)), max(1, round(im.height * r))), Image.LANCZOS)


def blur_bg(card_path, blur=72, dark=0.48):
    """同一张卡片放大铺满 + 强高斯模糊 + 压暗，作虚化铺底（无黑边）"""
    im = Image.open(card_path).convert("RGB")
    s = max(W / im.width, H / im.height)
    im = im.resize((int(im.width * s) + 2, int(im.height * s) + 2), Image.LANCZOS)
    x = (im.width - W) // 2
    y = (im.height - H) // 2
    im = im.crop((x, y, x + W, y + H)).filter(ImageFilter.GaussianBlur(blur))
    return Image.blend(im, Image.new("RGB", (W, H), (0, 0, 0)), dark)


def feather_alpha(w, h, f=L2_FEATHER):
    """四边 f px 渐变羽化遮罩"""
    xs = np.arange(w)
    ys = np.arange(h)
    ax = np.clip(np.minimum(xs, w - 1 - xs) / float(f), 0, 1)
    ay = np.clip(np.minimum(ys, h - 1 - ys) / float(f), 0, 1)
    return Image.fromarray((np.outer(ay, ax) * 255).astype(np.uint8), "L")


# ---------------------------------------------------------------- 文本换行
def _fit_words(words, font, max_w):
    """单个词就超宽 → 逐字拆成 ≤max_w 的块"""
    out = []
    for wd in words:
        if font.getlength(wd) <= max_w:
            out.append(wd)
            continue
        cur = ""
        for ch in wd:
            if font.getlength(cur + ch) > max_w and cur:
                out.append(cur)
                cur = ch
            else:
                cur += ch
        if cur:
            out.append(cur)
    return out


def _pack_words_balanced(words, font, max_w):
    """超宽短语：按词均分断行（二分最小行宽，避免末尾只剩一两个字）；标点挂行尾"""
    words = _fit_words(words, font, max_w)

    def pack(limit):
        lines, cur = [], ""
        for wd in words:
            if not cur or font.getlength(cur + wd) <= limit:
                cur += wd
            elif wd[0] in PUNCT_NO_START:
                cur += wd
            else:
                lines.append(cur)
                cur = wd
        if cur:
            lines.append(cur)
        return lines

    n = len(pack(max_w))
    lo, hi = 1, max_w
    while lo < hi:
        mid = (lo + hi) // 2
        if len(pack(mid)) <= n:
            hi = mid
        else:
            lo = mid + 1
    return pack(lo)


def _wrap_one(sentence, font, max_w):
    """单句内按标点短语断行；超长短语先用分词按词边界切（jieba），单词仍超宽才逐字切；标点不落行首"""
    toks = re.findall(r"[^，。！？、：；]*[，。！？、：；]?", sentence)
    toks = [t for t in toks if t]
    lines, cur = [], ""
    for tk in toks:
        if font.getlength(cur + tk) <= max_w:
            cur += tk
            continue
        if cur:
            lines.append(cur)
            cur = ""
        if font.getlength(tk) <= max_w:
            cur = tk
            continue
        plines = _pack_words_balanced(_split_words(tk), font, max_w)
        lines.extend(plines[:-1])
        cur = plines[-1]
    if cur:
        lines.append(cur)
    return lines


def wrap_lines(text, font, max_w):
    """按句分块再按短语断行（每句另起行）"""
    sents = re.findall(r"[^。！？]*[。！？]?", text)
    sents = [x.strip() for x in sents if x.strip()]
    out = []
    for s in sents:
        out += _wrap_one(s, font, max_w)
    return out


def fit_one_line(text, font_path=None):
    """布局一：单行放得下的最大字号（基准 62，最小 36）；返回 (font, size)"""
    size = L1_SUB_SIZE
    while size > L1_SUB_SIZE_MIN:
        f = font_at(size, font_path)
        if f.getlength(text) <= L1_SUB_MAX_W:
            return f, size
        size -= 2
    return font_at(L1_SUB_SIZE_MIN, font_path), L1_SUB_SIZE_MIN


def fit_leftright(text, font_path=None):
    """布局二：左半区一块字幕（行数不限、按内容动态；宽 ≤ 941-96=845、高 ≤ 864）
    基准字号 64，装不下就逐级 −2，最小 36；返回 (font, size, lines, line_h)"""
    text_w = HALF - L2_SUB_MARGIN_X - L2_SUB_MARGIN_R
    avail_h = H - 2 * L2_SUB_MARGIN_Y
    size = L2_SUB_SIZE
    while size > L2_SUB_SIZE_MIN:
        f = font_at(size, font_path)
        lines = wrap_lines(text, f, text_w)
        line_h = round(size * L2_SUB_LINE_H)
        if (len(lines) * line_h <= avail_h
                and max(f.getlength(x) for x in lines) <= text_w):
            return f, size, lines, line_h
        size -= 2
    f = font_at(L2_SUB_SIZE_MIN, font_path)
    lines = wrap_lines(text, f, text_w)
    return f, L2_SUB_SIZE_MIN, lines, round(L2_SUB_SIZE_MIN * L2_SUB_LINE_H)


# ---------------------------------------------------------------- 布局二：滚动窗口
# 窗口 = 当前句 + 前后各 L2_WINDOW_K 句；窗口始终满 2K+1 句，首尾 clamp。
def split_sents(text):
    out, cur = [], ""
    for ch in text.strip():
        cur += ch
        if ch in "。！？":
            out.append(cur.strip()); cur = ""
    if cur.strip():
        out.append(cur.strip())
    return [s for s in out if s]


def window_of(n, i, k=None):
    """当前句 i 的窗口 [lo, hi)（满 2k+1 句；靠近首/尾时 clamp）"""
    k = L2_WINDOW_K if k is None else k
    nwin = 2 * k + 1
    if n <= nwin:
        return 0, n
    lo = max(0, i - k)
    hi = lo + nwin
    if hi > n:
        hi = n
        lo = hi - nwin
    return lo, hi


def _wrap_window(win_sents, font, size):
    """窗口内句子 → (lines, line_idx, line_h)；line_idx 是该行属于窗口内第几句"""
    line_h = round(size * L2_SUB_LINE_H)
    lines, idx = [], []
    for si, s in enumerate(win_sents):
        for ln in _wrap_one(s, font, _L2_TEXT_W):
            lines.append(ln); idx.append(si)
    return lines, idx, line_h


_L2_TEXT_W = HALF - L2_SUB_MARGIN_X - L2_SUB_MARGIN_R   # 845
_L2_AVAIL_H = H - 2 * L2_SUB_MARGIN_Y                   # 864


def fit_window_card(sents, font_path=None, k=None):
    """整张卡定一个字号：该卡所有窗口都能装进安全框（宽 ≤ 845、高 ≤ 864）的最大字号
    （每卡固定，逐句切换时不会一句大一句小）；返回 (font, size, line_h)"""
    k = L2_WINDOW_K if k is None else k
    size = L2_SUB_SIZE
    while size > L2_SUB_SIZE_MIN:
        f = font_at(size, font_path)
        ok = True
        for i in range(len(sents)):
            lo, hi = window_of(len(sents), i, k)
            lines, _idx, lh = _wrap_window(sents[lo:hi], f, size)
            if len(lines) * lh > _L2_AVAIL_H or max((f.getlength(x) for x in lines), default=0) > _L2_TEXT_W:
                ok = False
                break
        if ok:
            return f, size, round(size * L2_SUB_LINE_H)
        size -= 2
    f = font_at(L2_SUB_SIZE_MIN, font_path)
    return f, L2_SUB_SIZE_MIN, round(L2_SUB_SIZE_MIN * L2_SUB_LINE_H)


def window_lines(sents, cur, font_path=None, k=None):
    """当前句 cur 的窗口状态 → (font, size, line_h, lines, line_idx, lo, hi, top, block_h)"""
    k = L2_WINDOW_K if k is None else k
    f, size, line_h = fit_window_card(sents, font_path, k)
    lo, hi = window_of(len(sents), cur, k)
    lines, idx, line_h = _wrap_window(sents[lo:hi], f, size)
    block_h = len(lines) * line_h
    top = L2_SUB_MARGIN_Y + (_L2_AVAIL_H - block_h) // 2
    return f, size, line_h, lines, idx, lo, hi, top, block_h


def line_color(sent_index, cur):
    """三档灰度：当前句纯黑、已读中灰、未读浅灰"""
    if sent_index == cur:
        return L2_CUR_COLOR
    return L2_READ_COLOR if sent_index < cur else L2_TODO_COLOR


def fit_leftright(text, font_path=None):
    """（旧单句版保留备用）布局二：左半区一块字幕（行数不限、宽 ≤ 845、高 ≤ 864）
    基准字号 64，装不下就逐级 −2，最小 36；返回 (font, size, lines, line_h)"""
    text_w = HALF - L2_SUB_MARGIN_X - L2_SUB_MARGIN_R
    avail_h = H - 2 * L2_SUB_MARGIN_Y
    size = L2_SUB_SIZE
    while size > L2_SUB_SIZE_MIN:
        f = font_at(size, font_path)
        lines = wrap_lines(text, f, text_w)
        line_h = round(size * L2_SUB_LINE_H)
        if (len(lines) * line_h <= avail_h
                and max(f.getlength(x) for x in lines) <= text_w):
            return f, size, lines, line_h
        size -= 2
    f = font_at(L2_SUB_SIZE_MIN, font_path)
    lines = wrap_lines(text, f, text_w)
    return f, L2_SUB_SIZE_MIN, lines, round(L2_SUB_SIZE_MIN * L2_SUB_LINE_H)


# ---------------------------------------------------------------- 布局一：上下
def geom_topbottom():
    f0 = font_at(L1_SUB_SIZE)
    asc, desc = f0.getmetrics()
    slot_h = asc + desc
    gap = round(H * L1_BOTTOM_GAP_PCT)
    slot_bottom = H - gap
    return dict(slot_top=slot_bottom - slot_h, slot_bottom=slot_bottom, slot_h=slot_h,
                gap=gap, sub_center_y=slot_bottom - slot_h // 2)


def render_topbottom(card_path, subtitle=None, font_path=None):
    """布局一静帧：虚化底 + 卡片（不裁切、满区域高度、居中）+ 白色单行字幕（带轻阴影）"""
    g = geom_topbottom()
    canvas = blur_bg(card_path).convert("RGB")

    im = Image.open(card_path).convert("RGB")
    card = contain(im, W, g["slot_top"])
    cx = (W - card.width) // 2
    cy = g["slot_top"] - card.height          # 卡片下沿 = 字幕槽上沿
    canvas.paste(card, (cx, cy))

    size = None
    lines = []
    if subtitle:
        f, size = fit_one_line(subtitle, font_path)
        # 轻阴影层：黑色、偏移 2,4、高斯模糊 5、alpha 150
        sh = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        ImageDraw.Draw(sh).text((W // 2 + L1_SHADOW["dx"], g["sub_center_y"] + L1_SHADOW["dy"]),
                                subtitle, font=f, fill=(0, 0, 0, L1_SHADOW["alpha"]), anchor="mm")
        sh = sh.filter(ImageFilter.GaussianBlur(L1_SHADOW["blur"]))
        canvas = Image.alpha_composite(canvas.convert("RGBA"), sh).convert("RGB")
        ImageDraw.Draw(canvas).text((W // 2, g["sub_center_y"]), subtitle, font=f,
                                    fill=(255, 255, 255), anchor="mm")
        lines = [subtitle]

    diag = dict(layout="topbottom", subtitle=subtitle, font_size=size, lines=lines,
                card_box=[cx, cy, cx + card.width, cy + card.height],
                card_natural=[im.width, im.height],
                card_ratio_diff=round(abs(card.width / card.height - im.width / im.height), 4),
                slot_top=g["slot_top"], slot_bottom=g["slot_bottom"], slot_h=g["slot_h"],
                bottom_gap_px=g["gap"], bottom_gap_pct=round(g["gap"] / H * 100, 2),
                side_margins=[cx, W - cx - card.width],
                sub_text_w=round(font_at(size or L1_SUB_SIZE, font_path).getlength(subtitle)) if subtitle else 0)
    return canvas, diag


# ---------------------------------------------------------------- 布局二：左右
def geom_leftright():
    text_x0, text_x1 = L2_SUB_MARGIN_X, HALF - L2_SUB_MARGIN_R
    rx0, rx1 = HALF + L2_CARD_MARGIN_X, W - L2_CARD_MARGIN_X
    ry0, ry1 = L2_CARD_MARGIN_Y, H - L2_CARD_MARGIN_Y
    return dict(text_x=[text_x0, text_x1], text_y=[L2_SUB_MARGIN_Y, H - L2_SUB_MARGIN_Y],
                card_zone=[rx0, ry0, rx1, ry1])


def _paste_card_leftright(canvas, card_path):
    """右半卡片：安全框内等比自适应、不裁切、居中 + 四边羽化 → 返回 diag 片段"""
    g = geom_leftright()
    rx0, ry0, rx1, ry1 = g["card_zone"]
    im = Image.open(card_path).convert("RGB")
    card = contain(im, rx1 - rx0, ry1 - ry0)
    cx = rx0 + (rx1 - rx0 - card.width) // 2
    cy = ry0 + (ry1 - ry0 - card.height) // 2
    canvas.paste(card, (cx, cy), feather_alpha(card.width, card.height, L2_FEATHER))
    return dict(card_box=[cx, cy, cx + card.width, cy + card.height],
                card_zone=g["card_zone"], card_natural=[im.width, im.height],
                card_ratio_diff=round(abs(card.width / card.height - im.width / im.height), 4),
                feather=L2_FEATHER,
                card_margins=dict(top=cy - ry0, bottom=ry1 - (cy + card.height),
                                  left=cx - rx0, right=rx1 - (cx + card.width)))


def render_leftright_window(card_path, sents, cur, font_path=None, k=None):
    """布局二（滚动窗口版）样张：白底 + 左半 5 句窗口（当前句黑/已读中灰/未读浅灰，整块垂直居中）
    + 右半羽化卡片"""
    canvas = Image.new("RGB", (W, H), (255, 255, 255))
    f, size, line_h, lines, idx, lo, hi, top, block_h = window_lines(sents, cur, font_path, k)
    d = ImageDraw.Draw(canvas)
    x0 = L2_SUB_MARGIN_X
    for i, ln in enumerate(lines):
        si = lo + idx[i]
        d.text((x0, top + i * line_h), ln, font=f, fill=line_color(si, cur))
    cd = _paste_card_leftright(canvas, card_path)
    diag = dict(layout="leftright_window", cur=cur, window=[lo, hi], window_size=hi - lo,
                sents_count=len(sents), font_size=size, lines=lines, line_idx=idx,
                line_h=line_h, text_x=[L2_SUB_MARGIN_X, HALF - L2_SUB_MARGIN_R],
                text_y=[L2_SUB_MARGIN_Y, H - L2_SUB_MARGIN_Y],
                top=top, block_h=block_h, **cd)
    return canvas, diag


def render_leftright(card_path, subtitle=None, font_path=None):
    """布局二无字幕静帧（成片 E1 用）：白底 + 右半羽化卡片"""
    canvas = Image.new("RGB", (W, H), (255, 255, 255))
    g = geom_leftright()

    size = None
    lines = []
    line_h = 0
    if subtitle:
        f, size, lines, line_h = fit_leftright(subtitle, font_path)
        total = len(lines) * line_h
        top = (H - total) // 2
        d = ImageDraw.Draw(canvas)
        for i, ln in enumerate(lines):
            d.text((g["text_x"][0], top + i * line_h), ln, font=f, fill=(0, 0, 0))

    # 右半卡片：区域内等比自适应、不裁切、居中 + 四边羽化
    rx0, ry0, rx1, ry1 = g["card_zone"]
    im = Image.open(card_path).convert("RGB")
    card = contain(im, rx1 - rx0, ry1 - ry0)
    cx = rx0 + (rx1 - rx0 - card.width) // 2
    cy = ry0 + (ry1 - ry0 - card.height) // 2
    canvas.paste(card, (cx, cy), feather_alpha(card.width, card.height, L2_FEATHER))

    diag = dict(layout="leftright", subtitle=subtitle, font_size=size, lines=lines,
                line_h=line_h, text_x=g["text_x"], text_y=g["text_y"],
                card_box=[cx, cy, cx + card.width, cy + card.height],
                card_zone=g["card_zone"], card_natural=[im.width, im.height],
                card_ratio_diff=round(abs(card.width / card.height - im.width / im.height), 4),
                feather=L2_FEATHER,
                card_margins=dict(top=cy - ry0, bottom=ry1 - (cy + card.height),
                                  left=cx - rx0, right=rx1 - (cx + card.width)))
    return canvas, diag

# ---------------------------------------------------------------- 互动模式：焦点高亮（布局二）
# 逐句点亮：字幕讲到哪，卡片上对应的模块框就亮起来，其余模块压暗降饱和。
# 模块框来自 regions.json（build_regions.py 从卡片 HTML 导出的归一化坐标 0~1）。
FOCUS_DIM = 0.62            # 非焦点区亮度系数（1 = 不变）
FOCUS_DESAT = 0.55          # 非焦点区饱和度系数（1 = 不变）
FOCUS_PAD = 10              # 焦点框外扩（画面像素，1920×1080 坐标系）
FOCUS_LINE = 4              # 金线粗细
FOCUS_RADIUS = 14           # 圆角
FOCUS_COLOR = (232, 197, 106)   # 金 #e8c56a
FOCUS_GLOW = 16             # 柔光模糊半径
FOCUS_FEATHER = 12          # 压暗区外圈羽化（过渡更软）


def region_to_frame(card_box, box_norm, pad=FOCUS_PAD):
    """归一化模块框 → 画面坐标焦点框（外扩 pad，裁在卡片框内）"""
    x0, y0, x1, y1 = card_box
    cw, ch = x1 - x0, y1 - y0
    return [max(x0, round(x0 + box_norm[0] * cw) - pad),
            max(y0, round(y0 + box_norm[1] * ch) - pad),
            min(x1, round(x0 + box_norm[2] * cw) + pad),
            min(y1, round(y0 + box_norm[3] * ch) + pad)]


def apply_focus(canvas, card_box, focus_box):
    """已贴好卡片的画布上叠「焦点高亮」：焦点外压暗降饱和 + 焦点金线柔光。
    focus_box=None → 原样返回（整卡无焦点）。返回 (image, diag)。"""
    if not focus_box:
        return canvas, dict(focus=None)
    x0, y0, x1, y1 = card_box
    card = canvas.crop((x0, y0, x1, y1)).convert("RGB")
    w, h = card.size
    arr = np.asarray(card).astype(np.float32)

    fx0, fy0, fx1, fy1 = focus_box[0] - x0, focus_box[1] - y0, focus_box[2] - x0, focus_box[3] - y0
    mask = np.ones((h, w), np.float32)
    mask[max(0, fy0):fy1, max(0, fx0):fx1] = 0.0
    m_img = Image.fromarray((mask * 255).astype(np.uint8), "L").filter(
        ImageFilter.GaussianBlur(FOCUS_FEATHER))
    m = np.asarray(m_img).astype(np.float32) / 255.0

    lum = arr.mean(axis=2, keepdims=True)
    desat = lum + (arr - lum) * FOCUS_DESAT
    dim = desat * FOCUS_DIM
    out = arr * (1 - m[..., None]) + dim * m[..., None]
    canvas.paste(Image.fromarray(np.clip(out, 0, 255).astype(np.uint8), "RGB"), (x0, y0))

    layer = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    ImageDraw.Draw(layer).rounded_rectangle(focus_box, radius=FOCUS_RADIUS,
                                            outline=FOCUS_COLOR + (255,), width=FOCUS_LINE)
    glow = layer.filter(ImageFilter.GaussianBlur(FOCUS_GLOW))
    canvas = Image.alpha_composite(canvas.convert("RGBA"), glow).convert("RGB")
    canvas = Image.alpha_composite(canvas.convert("RGBA"), layer).convert("RGB")
    return canvas, dict(focus=list(focus_box))


def render_leftright_focus(card_path, focus_box=None, font_path=None):
    """布局二静帧 + 焦点高亮（互动模式逐句帧用）：白底 + 右半羽化卡片 + 焦点高亮。"""
    canvas, diag = render_leftright(card_path, None, font_path)
    if focus_box:
        canvas, fd = apply_focus(canvas, diag["card_box"], focus_box)
        diag.update(fd)
    return canvas, diag
