# -*- coding: utf-8 -*-
"""互动模式（模块 E-i）· 从卡片 HTML 导出模块包围盒 → regions.json

用法：
    python scripts/build_regions.py <cards-XXX> [--out <regions.json>] [--map <focus_map.json>]

做的事：
  1. 用 playwright 打开 cards-XXX/cardN*.html（视口 = 海报实际尺寸，读 .poster 的 rect）
  2. 收集模块元素（.chip / .metric / .panel / .final）的包围盒，归一化到 0~1（相对海报宽高）
     - 归一化后与导出 PNG 的分辨率无关（3000×2250 / 2000×1500 都通用）
  3. 若给了 --map（或默认同目录 focus_map.json 存在），把「句序 → 模块序号」映射并进 "map"
  4. 写 regions.json：{"01": {"size":[w,h], "regions":[{"box":[x0,y0,x1,y1],"kind":..,"label":..}],
                              "map":[null,0,1,...]}, ...}

依赖：pip install playwright && python -m playwright install chromium（只导出坐标时用）
注意：坐标是「海报坐标系」归一化值，layout.py 里按 card_box 换算到 1920×1080 画面坐标。
"""
import argparse
import glob
import json
import os
import re
import sys

REGION_SEL = ".chip, .metric, .panel, .final"

JS = """(sel) => {
  const poster = document.querySelector('.poster');
  const pr = poster.getBoundingClientRect();
  const nodes = [...document.querySelectorAll(sel)];
  const out = [];
  for (const el of nodes) {
    const r = el.getBoundingClientRect();
    const labelEl = el.querySelector('h2, .l, .v, .k, .ft');
    out.push({
      box: [(r.left - pr.left) / pr.width, (r.top - pr.top) / pr.height,
            (r.right - pr.left) / pr.width, (r.bottom - pr.top) / pr.height],
      kind: el.className.split(' ')[0],
      label: (labelEl ? labelEl.innerText : el.innerText || '').replace(/\\s+/g, ' ').trim().slice(0, 40),
      w: r.width, h: r.height
    });
  }
  return {size: [pr.width, pr.height], regions: out};
}"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cards_dir")
    ap.add_argument("--out", default="")
    ap.add_argument("--map", default="")
    a = ap.parse_args()

    cards_dir = os.path.abspath(a.cards_dir)
    series = os.path.basename(cards_dir).replace("cards-", "")
    proj = os.path.join(os.path.dirname(cards_dir), f"知识卡片-{series}")
    out = a.out or os.path.join(os.path.dirname(cards_dir), "_work", f"知识卡片-{series}", "regions.json")
    os.makedirs(os.path.dirname(out), exist_ok=True)

    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        sys.exit("缺少 playwright：pip install playwright && python -m playwright install chromium")

    files = sorted(glob.glob(os.path.join(cards_dir, "card*.html")))
    if not files:
        sys.exit("cards 目录里没有 card*.html")

    data = {}
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True, args=["--disable-gpu", "--no-sandbox"])
        page = b.new_page(viewport={"width": 2000, "height": 1500})
        for f in files:
            key = re.match(r"card(\d+)", os.path.basename(f)).group(1)
            key = f"{int(key):02d}"
            url = "file:///" + f.replace(os.sep, "/")
            page.goto(url, wait_until="load")
            info = page.evaluate(JS, REGION_SEL)
            data[key] = {"size": [round(info["size"][0]), round(info["size"][1])],
                         "regions": [{"box": [round(v, 4) for v in r["box"]],
                                      "kind": r["kind"], "label": r["label"]} for r in info["regions"]]}
            print(f"{key}: {len(info['regions'])} 个模块 · " +
                  " | ".join(f"{i}:{r['label']}" for i, r in enumerate(info["regions"])))
        b.close()

    # 映射：句序 → 模块序号（null = 整卡无焦点）
    map_path = a.map or os.path.join(os.path.dirname(out), "focus_map.json")
    if os.path.exists(map_path):
        mp = json.load(open(map_path, encoding="utf-8"))
        for k, v in mp.items():
            if k in data:
                data[k]["map"] = v
        print(f"已并入映射：{map_path}")

    json.dump(data, open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("regions →", out)


if __name__ == "__main__":
    main()
