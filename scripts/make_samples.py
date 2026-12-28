# -*- coding: utf-8 -*-
"""版式样张 + 程序化核验（模块 D）

用法：
    python scripts/make_samples.py <知识卡片-XXX 文件夹> --layout 1|2 [--out 样张目录] [--font <字体路径>]

做三张单图 + 一张总览图（1920×1080 原尺寸）：
  代表 A：卡片里比例最宽的卡，字幕 = 该卡文案的最长句
  代表 B：卡片里比例最窄/方形的卡，字幕 = 该卡文案的最长句
  长句压力：全系列最长的一句（验「一行装不下自动缩字号保一行、卡片区不动」）
  总览：A + B + 压力样张拼 2×2
全部过程序化核验才打印 ALL_OK；有任何 FAIL 退出码 1。
"""
import os
import re
import sys
import json
import argparse
import numpy as np
from PIL import Image, ImageDraw

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import layout as L


# ------------------------------------------------------------------- 读素材
def list_cards(project):
    cards = []
    for f in sorted(os.listdir(project)):
        if f.lower().endswith(".png") and re.match(r"^\d+", f):
            im = Image.open(os.path.join(project, f))
            cards.append(dict(key=f.split("-")[0], name=f, path=os.path.join(project, f),
                              w=im.width, h=im.height, ratio=im.width / im.height))
    return cards


def sentences_of(project, key):
    """读 配音文案/<编号>-*.txt，返回句子列表"""
    d = os.path.join(project, "配音文案")
    if not os.path.isdir(d):
        return []
    for f in sorted(os.listdir(d)):
        if f.startswith(key + "-") and f.endswith(".txt"):
            t = open(os.path.join(d, f), encoding="utf-8").read().strip()
            t = re.sub(r"\s+", "", t)
            ss = [x for x in re.findall(r"[^。！？]*[。！？]?", t) if x.strip()]
            return ss
    return []


def longest_sentence(sents):
    return max(sents, key=lambda s: len(re.sub(r"[，。！？、：；《》]", "", s))) if sents else ""


# ---------------------------------------------------------------- 核验工具
def lum(img):
    a = np.asarray(img.convert("RGB")).astype(float) / 255.0
    a = np.where(a <= 0.03928, a / 12.92, ((a + 0.055) / 1.055) ** 2.4)
    return 0.2126 * a[:, :, 0] + 0.7152 * a[:, :, 1] + 0.0722 * a[:, :, 2]


def check_report(name, checks):
    """checks: list of (desc, ok, detail)"""
    ok_all = all(c[1] for c in checks)
    print(f"\n=== {name} ===  {'OK' if ok_all else 'FAIL'}")
    for desc, ok, detail in checks:
        print(f"  [{'OK' if ok else 'FAIL'}] {desc}{('：' + detail) if detail else ''}")
    return ok_all


def verify_topbottom(png_path, diag, expect_shrink=False):
    img = Image.open(png_path).convert("RGB")
    a = np.asarray(img).astype(int)
    g = L.geom_topbottom()
    slot_top, slot_h = diag["slot_top"], diag["slot_h"]
    cb = diag["card_box"]
    slot = a[slot_top:diag["slot_bottom"]]
    white = (slot.min(axis=2) >= 235)
    # 背景亮度：字幕槽里非白像素中位亮度 → 白字对比度
    Lm = lum(img)
    m = (~white)
    bg_l = float(np.median(Lm[slot_top:diag["slot_bottom"]][m])) if m.any() else 0.0
    contrast = round(1.05 / (bg_l + 0.05), 2)
    side = diag["side_margins"]
    checks = [
        ("尺寸 1920×1080", img.size == (1920, 1080), str(img.size)),
        ("卡片高度 = 可用高（满区域高度、不裁切）", cb[3] - cb[1] == slot_top, f"{cb[3]-cb[1]} / {slot_top}"),
        ("卡片等比（比例误差 <0.5%）", diag["card_ratio_diff"] < 0.005, str(diag["card_ratio_diff"])),
        ("卡片下沿 == 字幕槽上沿（零缝零压盖）", cb[3] == slot_top == g["slot_top"], f"{cb[3]} == {slot_top}"),
        ("底边安全边距 = 1%（11px）", diag["bottom_gap_px"] == 11, f'{diag["bottom_gap_px"]}px {diag["bottom_gap_pct"]}%'),
        ("左右留白对称（差 ≤1px）", abs(side[0] - side[1]) <= 1, str(side)),
        ("字幕单行宽 ≤ 1760px", diag["sub_text_w"] <= 1760, str(diag["sub_text_w"])),
        ("字幕槽内有白字像素", int(white.sum()) > 500, f"{int(white.sum())} px"),
        ("白字对背景对比度 ≥ 3:1（含轻阴影）", contrast >= 3.0, f"{contrast}:1"),
        ("字幕 1 行", len(diag["lines"]) == 1, str(len(diag["lines"]))),
    ]
    if expect_shrink:
        checks.append(("长句压力：字号 < 62 且卡片高度不变（画面不跳）",
                       diag["font_size"] < 62 and cb[3] - cb[1] == slot_top,
                       f'字号 {diag["font_size"]}，卡高 {cb[3]-cb[1]}'))
    return check_report(os.path.basename(png_path), checks)


def verify_leftright(png_path, diag):
    """布局二（滚动窗口版）核验"""
    img = Image.open(png_path).convert("RGB")
    a = np.asarray(img).astype(int)
    W, H = L.W, L.H
    luma = np.asarray(img.convert("L")).astype(int)
    sub = luma[:, :L.HALF]
    ys, xs = np.where(sub < 245)                       # 全部字幕墨迹（含灰）
    ink_ok = len(ys) > 500
    cy = (ys.min() + ys.max()) // 2 if ink_ok else -1
    x0, x1 = (xs.min(), xs.max()) if ink_ok else (-1, -1)
    y0, y1 = (ys.min(), ys.max()) if ink_ok else (-1, -1)
    dark = int((sub < 80).sum())                       # 当前句纯黑
    mid = int(((sub >= 100) & (sub <= 175)).sum())     # 已读中灰
    light = int(((sub >= 175) & (sub <= 235)).sum())   # 未读浅灰
    bad_start = [ln for ln in diag["lines"] if ln[:1] in L.PUNCT_NO_START]
    cb = diag["card_box"]
    z = diag["card_zone"]
    m = diag["card_margins"]
    corners = [tuple(a[0, 0]), tuple(a[0, W - 1]), tuple(a[H - 1, 0]), tuple(a[H - 1, W - 1])]
    win_n = diag["window"][1] - diag["window"][0]
    checks = [
        ("尺寸 1920×1080", img.size == (1920, 1080), str(img.size)),
        ("四角为纯白背景", all(c == (255, 255, 255) for c in corners), str(corners[0])),
        (f"墨迹在安全框内（x {L.L2_SUB_MARGIN_X}~{L.HALF - L.L2_SUB_MARGIN_R}，y {L.L2_SUB_MARGIN_Y}~{H - L.L2_SUB_MARGIN_Y}）",
         ink_ok and x0 >= L.L2_SUB_MARGIN_X and x1 <= L.HALF - L.L2_SUB_MARGIN_R
         and y0 >= L.L2_SUB_MARGIN_Y and y1 <= H - L.L2_SUB_MARGIN_Y, f"x {x0}~{x1} y {y0}~{y1}"),
        ("墨迹块中心 y ≈ 540 (±6)", abs(cy - 540) <= 6, str(cy)),
        ("行首无标点", not bad_start, str(bad_start)),
        (f"窗口 = {2 * L.L2_WINDOW_K + 1} 句（当前句 ± {L.L2_WINDOW_K}）",
         win_n == 2 * L.L2_WINDOW_K + 1, f'窗口 {diag["window"]} / 当前第 {diag["cur"]+1} 句'),
        ("当前句有纯黑字（luma<80）", dark > 500, f"{dark} px"),
        ("三档灰：已读中灰 + 未读浅灰都在", mid > 500 and light > 500, f"中灰 {mid} / 浅灰 {light}"),
        ("字幕块在安全框内（高 ≤ 864）", diag["block_h"] <= L.H - 2 * L.L2_SUB_MARGIN_Y,
         f'{len(diag["lines"])} 行 × {diag["line_h"]} = {diag["block_h"]}'),
        ("卡片在右半区安全框内（四边 3%）", cb[0] >= z[0] and cb[2] <= z[2] and cb[1] >= z[1] and cb[3] <= z[3],
         f"框 {z} / 卡 {cb}"),
        ("卡片等比（比例误差 <0.5%）", diag["card_ratio_diff"] < 0.005, str(diag["card_ratio_diff"])),
        ("卡片居中（四周余量差 ≤1px）",
         max(m.values()) - min(m.values()) <= 1 or (abs(m["left"] - m["right"]) <= 1 and abs(m["top"] - m["bottom"]) <= 1),
         str(m)),
        ("块至 = {L.L2_FEATHER}px", diag["feather"] == L.L2_FEATHER, str(diag["feather"])),
    ]
    return check_report(os.path.basename(png_path), checks)


# ----------------------------------------------------------------- 总览图
def make_sheet(items, out_path, cell_w=960, cap_h=44):
    """items: [(png_path, caption)] → 2×2 总览（每格 960×540 + 题注条）"""
    img_h = int(cell_w * L.H / L.W)
    rows = (len(items) + 1) // 2
    sheet = Image.new("RGB", (cell_w * 2, (img_h + cap_h) * rows), (24, 26, 30))
    d = ImageDraw.Draw(sheet)
    f = L.font_at(26)
    for i, (p, cap) in enumerate(items):
        r, c = divmod(i, 2)
        x, y = c * cell_w, r * (img_h + cap_h)
        sheet.paste(Image.open(p).convert("RGB").resize((cell_w, img_h), Image.LANCZOS), (x, y))
        d.text((x + 14, y + img_h + 8), cap, font=f, fill=(235, 235, 235))
    sheet.save(out_path)
    return out_path


# ----------------------------------------------------------------- 主流程
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("project", help="知识卡片-XXX 文件夹")
    ap.add_argument("--layout", type=int, choices=[1, 2], required=True, help="1=上下布局 2=左右布局")
    ap.add_argument("--out", default=None, help="样张输出目录（默认 <project>/样张）")
    ap.add_argument("--font", default=None, help="中文粗体字体路径（默认自动找微软雅黑粗体）")
    a = ap.parse_args()
    if a.font:
        L.resolve_font(a.font)

    project = a.project.rstrip("/\\")
    out = a.out or os.path.join(project, "样张")
    os.makedirs(out, exist_ok=True)

    cards = list_cards(project)
    if not cards:
        print("没找到卡片图（01-xxx.png 这类）"); return 1
    widest = max(cards, key=lambda c: c["ratio"])
    narrow = min(cards, key=lambda c: c["ratio"])
    sents_all = []
    for c in cards:
        c["sents"] = sentences_of(project, c["key"])
        c["longest"] = longest_sentence(c["sents"])
        for s in c["sents"]:
            sents_all.append((c, s))
    if not sents_all:
        print("没找到 配音文案/*.txt，先写文案（模块 B）再来出样张"); return 1
    pc, ptext = max(sents_all, key=lambda t: len(re.sub(r"[，。！？、：；《》]", "", t[1])))

    jobs = [
        (widest, "代表A", widest["longest"] or ptext, False),
        (narrow, "代表B", narrow["longest"] or ptext, False),
        (pc, "长句压力", ptext, True),
    ]
    if ptext in (widest["longest"], narrow["longest"]):
        print(f"提示：全系列最长句与代表样张同句（卡 {pc['key']}），长句压力样张为同一张的另存，已覆盖。")
    out_paths, diags, all_ok = [], [], True
    for card, tag, text, press in jobs:
        if not text:
            print(f"跳过 {tag}：没有文案句子"); continue
        if a.layout == 1:
            img, dg = L.render_topbottom(card["path"], text, a.font)
        else:
            ss = card["sents"] or L.split_sents(text)
            idx = next((i for i, s in enumerate(ss) if s.strip() == text.strip()), 0)
            img, dg = L.render_leftright_window(card["path"], ss, idx, a.font)
        name = f'样张-布局{"一" if a.layout==1 else "二"}-{tag}-{card["key"]}-{card["name"].split("-",1)[1].rsplit(".",1)[0]}.png'
        p = os.path.join(out, name)
        img.save(p)
        cap = f'{tag} · {card["key"]} {card["name"].split("-",1)[1].rsplit(".",1)[0]} · {len(text)}字'
        if a.layout == 2:
            cap += f' · 窗口{ dg["window"][0]+1 }-{ dg["window"][1] }句 / 当前第{dg["cur"]+1}句'
        out_paths.append((p, cap))
        diags.append(dg)
        ok = verify_topbottom(p, dg, press) if a.layout == 1 else verify_leftright(p, dg)
        all_ok = all_ok and ok

    sheet = make_sheet(out_paths, os.path.join(out, "样张-总览.png"))
    json.dump(diags, open(os.path.join(out, "diag.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("\n总览：", sheet)
    print("ALL_OK" if all_ok else "HAS_FAIL")
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())