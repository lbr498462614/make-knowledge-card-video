# -*- coding: utf-8 -*-
"""知识卡片配音生成（edge-tts，v1.2.0 默认 V2 韵律：03 云扬 −2% + 按句分级停顿）

用法：
    python scripts/tts_gen.py <知识卡片-XXX 文件夹> [--voice zh-CN-YunyangNeural] [--rate -2%]
                              [--prosody sentence|whole] [--gap-period 0.20] [--gap-excl 0.24]
                              [--gap-turn 0.28] [--only 01] [--no-concat] [--work <中间目录>]

做的事：
  1. 读 <项目>/配音文案/<编号>-<卡片名>-配音文案.txt（按编号排序）
  2. 按句合成（sentence 模式，默认）或整段合成（whole 模式，v1.1.0 兼容回退）
     - sentence：逐句 edge-tts → 按标点分级插静音（句号 0.20s / 感叹问号 0.24s /
       「接下来」「最后」转场前 0.28s）→ concat 拼成整卡 mp3；
       词边界 offset 累加每句起始时间，输出时间轴字段结构与 v1.1.0 完全一致
     - 缓存粒度到「句」：改一句只重配一句（文件名含 voice|rate|sent 的 sha1）
  3. 校验：文案去标点 == 词边界拼接去标点；结尾没截断；输出时长/字数/语速表
  4. 默认再拼一条 配音/00-全部配音连播.mp3（段间静音 0.6s），--no-concat 可关

依赖：pip install edge-tts imageio-ffmpeg
"""
import argparse
import asyncio
import hashlib
import json
import os
import re
import subprocess
import sys

try:
    import edge_tts
except ImportError:
    sys.exit("缺少 edge-tts：pip install edge-tts")
try:
    import imageio_ffmpeg
    FF = imageio_ffmpeg.get_ffmpeg_exe()
except ImportError:
    sys.exit("缺少 imageio-ffmpeg：pip install imageio-ffmpeg")

VOICE = "zh-CN-YunyangNeural"   # 03 云扬
RATE = "-2%"                    # v1.2.0：−2%（V2 韵律）
PROSODY = "sentence"            # sentence（默认，V2 韵律）| whole（v1.1.0 整段）
GAP_PERIOD = 0.20               # 句号后停顿（秒）
GAP_EXCL = 0.24                 # 感叹号/问号后停顿（秒）
GAP_TURN = 0.28                 # 「接下来…」「最后…」转场前停顿（秒）
GAP = 0.6                       # 连播段间静音（秒）
SENT_END = "。！？"
PUNCT_RE = re.compile(r"[\s，。！？、：；,.?!:;\"'“”‘’（）()《》【】—…·\-]")


def clean(s):
    return PUNCT_RE.sub("", s)


def text_hash(text):
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:16]


def sent_hash(voice, rate, sent):
    return hashlib.sha1(f"{voice}|{rate}|{sent}".encode("utf-8")).hexdigest()[:16]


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


def gap_for(sent, nxt, g_period, g_excl, g_turn):
    """按标点与语义分级停顿（秒）"""
    if nxt and (nxt.startswith("接下来") or nxt.startswith("最后")):
        return g_turn
    if sent.endswith(("！", "？")):
        return g_excl
    return g_period


def audio_duration(path):
    p = subprocess.run([FF, "-hide_banner", "-i", path], capture_output=True,
                       text=True, encoding="utf-8", errors="ignore")
    m = re.search(r"Duration: (\d+):(\d+):([\d.]+)", p.stderr)
    if not m:
        return None
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))


async def synth(text, voice, rate, mp3_path):
    """生成 mp3 + 词边界；失败重试 4 次（每次新建 Communicate）"""
    last = None
    for attempt in range(4):
        try:
            c = edge_tts.Communicate(text, voice, rate=rate, boundary="WordBoundary")
            words = []
            tmp = mp3_path + ".part"
            with open(tmp, "wb") as f:
                async for ch in c.stream():
                    if ch["type"] == "audio":
                        f.write(ch["data"])
                    elif ch["type"] == "WordBoundary":
                        words.append({"w": ch["text"], "o": ch["offset"] / 1e7, "d": ch["duration"] / 1e7})
            if os.path.getsize(tmp) < 10000 or not words:
                raise RuntimeError(f"产物异常 size={os.path.getsize(tmp)} words={len(words)}")
            os.replace(tmp, mp3_path)
            return words
        except Exception as e:          # noqa: BLE001
            last = e
            print(f"    重试 {attempt + 1}/4 失败：{e}", flush=True)
            await asyncio.sleep(1.5)
    raise RuntimeError(f"TTS 失败：{last}")


def silence(sec, path):
    """生成指定时长的 24kHz mono 静音 mp3（带缓存由调用方控制）"""
    subprocess.run([FF, "-y", "-hide_banner", "-loglevel", "error", "-f", "lavfi",
                    "-t", f"{sec:.3f}", "-i", "anullsrc=r=24000:cl=mono",
                    "-c:a", "libmp3lame", "-b:a", "96k", "-ar", "24000", "-ac", "1", path],
                   check=True)


def concat(parts, out):
    """同参数 24k mono mp3 拼接（重编码，避免接缝 click）"""
    cmd = [FF, "-y", "-hide_banner", "-loglevel", "error"]
    for p in parts:
        cmd += ["-i", p]
    filt = ";".join(f"[{i}:a]aresample=24000,aformat=channel_layouts=mono[a{i}]"
                    for i in range(len(parts)))
    filt += ";" + "".join(f"[a{i}]" for i in range(len(parts))) + \
            f"concat=n={len(parts)}:v=0:a=1[out]"
    cmd += ["-filter_complex", filt, "-map", "[out]", "-c:a", "libmp3lame",
            "-b:a", "96k", "-ar", "24000", "-ac", "1", out]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="ignore")
    if r.returncode != 0:
        raise RuntimeError(f"拼接失败：{r.stderr[-400:]}")


async def synth_sentence_prosody(text, voice, rate, mp3, work, key,
                                 g_period, g_excl, g_turn):
    """V2 韵律：按句合成 + 分级停顿 → 整卡 mp3 + 累加后的词时间轴"""
    sents = split_sentences(text)
    sdir = os.path.join(work, "sents")
    os.makedirs(sdir, exist_ok=True)
    parts, words_all, t = [], [], 0.0

    for i, s in enumerate(sents):
        sh = sent_hash(voice, rate, s)
        sp = os.path.join(sdir, f"{key}_{i:02d}_{sh}.mp3")
        sj = sp + ".json"
        if os.path.exists(sp) and os.path.exists(sj):
            ws = json.load(open(sj, encoding="utf-8"))
        else:
            ws = await synth(s, voice, rate, sp)
            json.dump(ws, open(sj, "w", encoding="utf-8"), ensure_ascii=False)
        parts.append(sp)
        for w in ws:
            words_all.append({"w": w["w"], "o": round(w["o"] + t, 4), "d": w["d"]})
        sd = audio_duration(sp)
        if sd is None:
            raise RuntimeError(f"句音频时长读取失败：{sp}")
        t += sd
        if i < len(sents) - 1:
            g = gap_for(s, sents[i + 1], g_period, g_excl, g_turn)
            gp = os.path.join(sdir, f"sil_{int(round(g * 1000)):04d}.mp3")
            if not os.path.exists(gp):
                silence(g, gp)
            parts.append(gp)
            t += g

    concat(parts, mp3)
    return words_all


def make_concat(proj_dir, items):
    """拼一条 00-全部配音连播.mp3（段间静音 0.6s）"""
    out = os.path.join(proj_dir, "配音", "00-全部配音连播.mp3")
    parts = [os.path.join(proj_dir, "配音", f) for f in items]
    if len(parts) < 2:
        return None
    cmd = [FF, "-y", "-hide_banner", "-loglevel", "error"]
    filt = []
    idx = 0
    for i, p in enumerate(parts):
        cmd += ["-i", p]
        filt.append(f"[{idx}:a]aresample=24000,aformat=channel_layouts=mono[a{idx}]")
        idx += 1
    # 静音
    cmd += ["-f", "lavfi", "-t", f"{GAP}", "-i", "anullsrc=r=24000:cl=mono"]
    sil = idx
    filt.append(f"[{sil}:a]atrim=0:{GAP}[s]")
    # 同一个 [s] 不能多次引用 → asplit 拆成 n_gaps 份
    n_gaps = len(parts) - 1
    if n_gaps > 1:
        filt.append(f"[s]asplit={n_gaps}" + "".join(f"[s{i}]" for i in range(n_gaps)))
        gap_labels = [f"[s{i}]" for i in range(n_gaps)]
    else:
        gap_labels = ["[s]"]
    seq = []
    for i in range(len(parts)):
        seq.append(f"[a{i}]")
        if i < len(parts) - 1:
            seq.append(gap_labels[i])
    filt.append("".join(seq) + f"concat=n={len(seq)}:v=0:a=1[out]")
    cmd += ["-filter_complex", ";".join(filt), "-map", "[out]",
            "-c:a", "libmp3lame", "-b:a", "96k", "-ar", "24000", "-ac", "1", out]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="ignore")
    if r.returncode != 0:
        print("  连播拼接失败：", r.stderr[-300:])
        return None
    return out


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("proj", help="知识卡片-<系列名> 文件夹")
    ap.add_argument("--voice", default=VOICE)
    ap.add_argument("--rate", default=RATE)
    ap.add_argument("--prosody", choices=["sentence", "whole"], default=PROSODY,
                    help="sentence=V2 按句分级停顿（默认）；whole=v1.1.0 整段合成")
    ap.add_argument("--gap-period", type=float, default=GAP_PERIOD)
    ap.add_argument("--gap-excl", type=float, default=GAP_EXCL)
    ap.add_argument("--gap-turn", type=float, default=GAP_TURN)
    ap.add_argument("--only", default="", help="只重配某个编号，如 01")
    ap.add_argument("--no-concat", action="store_true")
    ap.add_argument("--work", default="")
    a = ap.parse_args()

    proj = os.path.abspath(a.proj)
    copy_dir = os.path.join(proj, "配音文案")
    out_dir = os.path.join(proj, "配音")
    work = a.work or os.path.join(os.path.dirname(proj), "_work", os.path.basename(proj), "tts")
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(work, exist_ok=True)

    txts = sorted(f for f in os.listdir(copy_dir) if f.endswith("-配音文案.txt"))
    if not txts:
        sys.exit("配音文案/ 里没有 *-配音文案.txt")
    print(f"声线 {a.voice} | 语速 {a.rate} | 韵律 {a.prosody}"
          + (f" | 停顿 {a.gap_period}/{a.gap_excl}/{a.gap_turn}s" if a.prosody == "sentence" else "")
          + f" | 共 {len(txts)} 张卡片\n")

    rows, items = [], []
    for tf in txts:
        base = tf[: -len("-配音文案.txt")]
        key = base.split("-")[0]
        if a.only and key != a.only:
            continue
        text = open(os.path.join(copy_dir, tf), encoding="utf-8").read().strip()
        mp3 = os.path.join(out_dir, base + "-配音.mp3")
        jp = os.path.join(work, key + ".json")
        h = text_hash(text)
        prosody_tag = a.prosody if a.prosody == "whole" else \
            f"sentence:{a.gap_period}/{a.gap_excl}/{a.gap_turn}"

        old = None
        if os.path.exists(jp):
            try:
                old = json.load(open(jp, encoding="utf-8"))
            except Exception:  # noqa: BLE001
                old = None
        fresh = (os.path.exists(mp3) and old and old.get("hash") == h
                 and old.get("voice") == a.voice and old.get("rate") == a.rate
                 and old.get("prosody", "whole") == prosody_tag)

        if fresh:
            words = old["words"]
            print(f"[{key}] {base} 跳过（文案与韵律参数未变）")
        else:
            print(f"[{key}] {base} 生成中…", flush=True)
            if a.prosody == "sentence":
                words = await synth_sentence_prosody(text, a.voice, a.rate, mp3, work, key,
                                                     a.gap_period, a.gap_excl, a.gap_turn)
            else:
                words = await synth(text, a.voice, a.rate, mp3)
            json.dump({"hash": h, "voice": a.voice, "rate": a.rate, "prosody": prosody_tag,
                       "text": text, "words": words},
                      open(jp, "w", encoding="utf-8"), ensure_ascii=False)
            print(f"      完成 words={len(words)}")

        # ---- 校验 ----
        dur = audio_duration(mp3)
        joined = "".join(w["w"] for w in words)
        same = clean(joined) == clean(text)
        end = words[-1]["o"] + words[-1]["d"] if words else 0
        tail_ok = dur is not None and abs(dur - end) <= 1.5
        nchar = len(clean(text))
        cps = nchar / end if end else 0
        flag = "OK" if (same and tail_ok) else "FAIL"
        print(f"      时长 {dur:.2f}s | 字数 {nchar} | 语速 {cps:.2f}字/s | 内容一致={same} | 结尾完整={tail_ok} | {flag}")
        print(f"      → {mp3}")
        rows.append((key, base, dur, nchar, cps, flag))
        items.append((key, base + "-配音.mp3"))

    if not rows:
        sys.exit("没有匹配的卡片（--only 指定错了？）")

    print("\n| 编号 | 卡片 | 音频时长 | 字数 | 语速 | 校验 |")
    print("|---|---|---|---|---|---|")
    for key, base, dur, nchar, cps, flag in rows:
        print(f"| {key} | {base[len(key)+1:]} | {dur:.1f}s | {nchar} | {cps:.1f}字/s | {flag} |")
    total = sum(r[2] for r in rows)
    print(f"\n合计 {total:.1f}s（{int(total // 60)}分{int(total % 60)}秒）")

    if not a.no_concat and len(items) >= 2:
        items_all = sorted(f for f in os.listdir(out_dir) if re.match(r"^\d+-.*-配音\.mp3$", f))
        c = make_concat(proj, items_all)
        if c:
            print(f"连播：{c}（{audio_duration(c):.1f}s）")

    bad = [r for r in rows if r[5] != "OK"]
    if bad:
        sys.exit(f"有 {len(bad)} 条校验未通过，请检查")


if __name__ == "__main__":
    asyncio.run(main())
