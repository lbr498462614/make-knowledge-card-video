# -*- coding: utf-8 -*-
"""配音文案自检：字数、句数、最长句（>26 字警告）、预估时长。

用法：
    python scripts/check_copy.py <文案目录或单个txt文件> [--max-sent 26] [--min 140] [--max 220] [--rate 3.8]

输出每份文案的一行摘要 + 问题清单；全部合格时结尾打印 ALL_OK。
"""
import os
import re
import sys
import argparse

SENT_END = "。！？"


def split_sentences(text):
    sents, cur = [], ""
    for ch in text:
        cur += ch
        if ch in SENT_END:
            sents.append(cur.strip())
            cur = ""
    if cur.strip():
        sents.append(cur.strip())
    return [s for s in sents if s]


def check_one(path, max_sent, lo, hi, rate):
    text = open(path, encoding="utf-8").read().strip()
    body = re.sub(r"\s+", "", text)
    sents = split_sentences(body)
    lens = [len(re.sub(r"[，、：；。！？]", "", s)) for s in sents]  # 汉字口径（不计句中标点）
    longest = max(lens) if lens else 0
    est = len(re.sub(r"[，、：；。！？]", "", body)) / rate
    problems = []
    for s, n in zip(sents, lens):
        if n > max_sent:
            problems.append(f"超长句 {n} 字：{s}")
    if len(body) < lo:
        problems.append(f"总字数偏少：{len(body)} < {lo}")
    if len(body) > hi:
        problems.append(f"总字数偏多：{len(body)} > {hi}")
    return {
        "file": os.path.basename(path),
        "chars": len(body),
        "sents": len(sents),
        "longest": longest,
        "est": est,
        "problems": problems,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("path")
    ap.add_argument("--max-sent", type=int, default=26)
    ap.add_argument("--min", dest="lo", type=int, default=140)
    ap.add_argument("--max", dest="hi", type=int, default=220)
    ap.add_argument("--rate", type=float, default=3.8, help="去标点字数/秒（V2 韵律：云扬 −2% + 按句停顿，实测 3.7~4.0，均值 3.8）")
    a = ap.parse_args()

    p = a.path
    files = []
    if os.path.isdir(p):
        files = sorted(os.path.join(p, f) for f in os.listdir(p) if f.lower().endswith(".txt"))
    else:
        files = [p]
    if not files:
        print("没有找到 .txt 文案文件：", p)
        sys.exit(1)

    bad = 0
    for f in files:
        r = check_one(f, a.max_sent, a.lo, a.hi, a.rate)
        flag = "OK " if not r["problems"] else "WARN"
        print(f"{flag} {r['file']} | 字数 {r['chars']} | 句数 {r['sents']} | 最长句 {r['longest']} | 预估 {r['est']:.1f}s")
        for pr in r["problems"]:
            print("     - " + pr)
        bad += len(r["problems"])
    print("ALL_OK" if bad == 0 else f"{bad} 处需要调整")


if __name__ == "__main__":
    main()
