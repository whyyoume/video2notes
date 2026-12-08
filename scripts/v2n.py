#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""视频转笔记 · 机械层

只做确定性工作：环境自检、转录、抽帧拼图、导出单帧。
理解与写作由 AI 完成（见 AI-PROMPT.md 与 docs/）。

命令：
    doctor                            自检，输出一行 JSON
    transcribe <视频|URL>             转录 → out/<名>.transcript.md
    frames <视频>                     抽帧拼图 → out/<名>.sheet-NN.jpg (+ .ocr.txt)
    export <视频> --times 03:20,07:45  导出全分辨率单帧 → out/<名>.images/

约定：
    - 不联网下载模型
    - 不做任何交互（不 input、不暂停）
    - 进度写 stdout，最终结果写一行 RESULT:{json}
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

KIT = Path(__file__).resolve().parent.parent
VERSION = "0.1.1"

AUDIO_EXTS = {".wav", ".mp3", ".m4a", ".flac", ".ogg", ".aac", ".opus"}
MEDIA_EXTS = {".mp4", ".mkv", ".webm", ".mov", ".flv", ".avi", ".ts", ".m4v"}


# ---------------------------------------------------------------- 基础工具

def _utf8():
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8")
        except Exception:
            pass


def out(msg: str = ""):
    print(msg, flush=True)


def result(payload: dict):
    out("RESULT:" + json.dumps(payload, ensure_ascii=False))


def fail(code: str, msg: str, exit_code: int = 2):
    out(f"ERROR:{code}:{msg}")
    result({"status": "error", "code": code, "message": msg})
    raise SystemExit(exit_code)


def _env(name: str):
    v = os.environ.get(name)
    return v.strip() if v and v.strip() else None


def find_tool(name: str) -> Path | None:
    """环境变量 → 包内 bin/ → PATH"""
    env = _env(f"V2N_{name.upper()}")
    cands = []
    if env:
        cands.append(Path(env))
    cands.append(KIT / "bin" / f"{name}.exe")
    cands.append(KIT / "bin" / name)
    w = shutil.which(name)
    if w:
        cands.append(Path(w))
    for c in cands:
        if c.exists():
            return c
    return None


def find_model() -> tuple[Path | None, str]:
    env = _env("V2N_MODEL")
    if env and Path(env).exists():
        p = Path(env)
        return p, p.name
    for name in ("large-v3-turbo", "small", "medium", "base"):
        p = KIT / "models" / name
        if p.exists():
            return p, name
    return None, ""


def _ff_path(p: Path | str) -> str:
    """ffmpeg filtergraph 路径转义：C\\:/Windows/Fonts/arial.ttf"""
    return str(p).replace("\\", "/").replace(":", "\\:")


def has_gpu() -> bool:
    smi = shutil.which("nvidia-smi")
    if not smi:
        return False
    try:
        r = subprocess.run([smi, "-L"], capture_output=True, timeout=8)
        return r.returncode == 0 and b"GPU" in r.stdout
    except Exception:
        return False


def disk_free_mb(path: Path = KIT) -> int:
    try:
        return shutil.disk_usage(str(path)).free // (1024 * 1024)
    except Exception:
        return -1


def safe_name(s: str, limit: int = 60) -> str:
    s = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", s).strip(" .")
    s = re.sub(r"\s+", " ", s)
    return (s or "untitled")[:limit]


def ts(seconds: float, bracket: bool = True) -> str:
    seconds = max(0, int(round(seconds)))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    body = f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"
    return f"[{body}]" if bracket else body


def compact_ts(seconds: float) -> str:
    seconds = max(0, int(round(seconds)))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h}h{m:02d}m{s:02d}s" if h else f"{m:02d}m{s:02d}s"


def parse_times(spec: str) -> list[float]:
    items = [x for x in re.split(r"[,\s]+", spec.strip()) if x]
    vals = []
    for it in items:
        try:
            nums = [float(p) for p in it.split(":")]
        except ValueError:
            fail("E_ARG", f"时间格式不对：{it}（用 03:20 或 200）")
        sec = 0.0
        for n in nums:
            sec = sec * 60 + n
        vals.append(sec)
    if not vals:
        fail("E_ARG", "--times 为空")
    return vals


def probe_duration(ffmpeg: Path, video: Path) -> float:
    ffprobe = find_tool("ffprobe")
    if ffprobe:
        try:
            r = subprocess.run(
                [str(ffprobe), "-v", "error", "-show_entries", "format=duration",
                 "-of", "default=nw=1:nk=1", str(video)],
                capture_output=True, text=True, timeout=60)
            if r.returncode == 0 and r.stdout.strip():
                return float(r.stdout.strip())
        except Exception:
            pass
    try:
        r = subprocess.run([str(ffmpeg), "-hide_banner", "-i", str(video)],
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=60)
        m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", r.stderr or "")
        if m:
            h, mi, se = m.groups()
            return int(h) * 3600 + int(mi) * 60 + float(se)
    except Exception:
        pass
    return 0.0


def _run(cmd: list[str], timeout: int | None = None) -> subprocess.CompletedProcess:
    return subprocess.run([str(c) for c in cmd], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=timeout)


# ---------------------------------------------------------------- doctor

def cmd_doctor(_args):
    info = {
        "status": "ok",
        "code": "OK",
        "version": VERSION,
        "kit": str(KIT),
        "python": sys.version.split()[0],
        "ffmpeg": None,
        "ffprobe": None,
        "model": None,
        "model_name": None,
        "gpu": has_gpu(),
        "ocr": _ocr_paths()[1],
        "disk_free_mb": disk_free_mb(),
    }

    ffmpeg = find_tool("ffmpeg")
    info["ffmpeg"] = str(ffmpeg) if ffmpeg else None
    ffprobe = find_tool("ffprobe")
    info["ffprobe"] = str(ffprobe) if ffprobe else None

    model, model_name = find_model()
    info["model"] = str(model) if model else None
    info["model_name"] = model_name or None

    code, msg = "OK", ""
    if not (KIT / "manifest.json").exists():
        code, msg = "E_NO_KIT", "manifest.json 不在工具包根目录"
    elif not ffmpeg:
        code, msg = "E_FFMPEG", "找不到 ffmpeg（检查 bin\\ffmpeg.exe 是否被杀毒隔离）"
    elif not model:
        code, msg = "E_MODEL", "找不到模型（models\\small 或 models\\large-v3-turbo）"
    elif 0 <= info["disk_free_mb"] < 800:
        code, msg = "E_SPACE", f"磁盘剩余 {info['disk_free_mb']} MB，不够"

    info["status"] = "ok" if code == "OK" else "error"
    info["code"] = code
    if msg:
        info["message"] = msg

    out(json.dumps(info, ensure_ascii=True))
    return 0 if code == "OK" else {"E_NO_KIT": 10, "E_FFMPEG": 11,
                                    "E_MODEL": 12, "E_SPACE": 13}[code]


# ---------------------------------------------------------------- 转录

def _cuda_libs_ok() -> bool:
    """ctranslate2 在第一次编码时才加载 cublas/cudnn，必须提前判断。"""
    if not has_gpu():
        return False
    dirs = [d for d in os.environ.get("PATH", "").split(";") if d]
    for pkg in ("cublas", "cudnn"):
        d = Path(sys.prefix) / "Lib" / "site-packages" / "nvidia" / pkg / "bin"
        if d.exists():
            dirs.append(str(d))
    for d in dirs:
        try:
            names = {p.name.lower() for p in Path(d).glob("*.dll")}
        except OSError:
            continue
        if any(n.startswith("cublas64") for n in names) and \
           any(n.startswith("cudnn") for n in names):
            return True
    return False


def _load_whisper(model_dir: Path, device: str | None):
    # 与 video2md 一致：把 pip 装的 CUDA 运行库目录塞进 PATH
    dll_dirs = []
    for pkg in ("cublas", "cudnn", "cuda_nvrtc"):
        d = Path(sys.prefix) / "Lib" / "site-packages" / "nvidia" / pkg / "bin"
        if d.exists():
            dll_dirs.append(str(d))
    if dll_dirs:
        os.environ["PATH"] = ";".join(dll_dirs) + ";" + os.environ.get("PATH", "")

    try:
        from faster_whisper import WhisperModel
    except ImportError:
        fail("E_DEPS", "没装 faster-whisper。请在包内 Python 里 pip install -r requirements.txt")

    dev = (device or _env("V2N_DEVICE") or ("cuda" if _cuda_libs_ok() else "cpu")).lower()
    if dev == "cuda" and not _cuda_libs_ok():
        out("没找到 CUDA 运行库（cublas/cudnn），改用 CPU。想用显卡见 README。")
        dev = "cpu"
    if dev == "cuda":
        compute = _env("V2N_COMPUTE") or "float16"
    else:
        dev, compute = "cpu", (_env("V2N_COMPUTE") or "int8")

    out(f"加载模型：{model_dir.name}（device={dev}, compute={compute}）")
    try:
        return WhisperModel(str(model_dir), device=dev, compute_type=compute)
    except Exception as e:
        if dev != "cuda":
            raise
        # 大多数机器没有 cuDNN，GPU 会加载失败；退回 CPU 也要能跑完
        out(f"GPU 不可用（{type(e).__name__}），改用 CPU。"
            f"想用显卡请装 nvidia-cublas-cu12 和 nvidia-cudnn-cu12。")
        return WhisperModel(str(model_dir), device="cpu", compute_type="int8")


def _download(url: str, dest_dir: Path) -> Path:
    if "douyin.com" in url or "iesdouyin.com" in url:
        fail("E_DOUYIN", "抖音链接暂不支持，请先保存到本地再转（v0.2 会补）")
    ytdlp = find_tool("yt-dlp")
    if not ytdlp:
        fail("E_YTDLP", "这个链接需要 yt-dlp：把 yt-dlp.exe 放进 bin\\ 或加进 PATH")
    dest_dir.mkdir(parents=True, exist_ok=True)
    out(f"下载中：{url}")
    r = _run([ytdlp, "-o", dest_dir / "%(title)s.%(ext)s", "--no-playlist",
              "--merge-output-format", "mp4", url], timeout=1800)
    if r.returncode != 0:
        fail("E_DOWNLOAD", "下载失败（链接失效 / 需要登录 / 站点不支持）")
    files = sorted([p for p in dest_dir.iterdir() if p.is_file()],
                   key=lambda p: p.stat().st_mtime, reverse=True)
    for f in files:
        if f.suffix.lower() in MEDIA_EXTS | AUDIO_EXTS:
            return f
    fail("E_DOWNLOAD", "下载完成但没找到视频文件")


def cmd_transcribe(a):
    ffmpeg = find_tool("ffmpeg") or fail("E_FFMPEG", "找不到 ffmpeg")
    model_dir, model_name = find_model()
    if not model_dir:
        fail("E_MODEL", "找不到模型（models\\small）")

    src = a.src
    out_dir = Path(a.out).resolve() if a.out else (KIT / "out")
    out_dir.mkdir(parents=True, exist_ok=True)

    if re.match(r"^https?://", src, re.I):
        video = _download(src, out_dir / "raw")
    else:
        video = Path(src)
        if not video.is_absolute():
            video = (Path.cwd() / video).resolve()
        if not video.exists():
            fail("E_PATH", f"找不到视频：{video}")

    name = safe_name(video.stem)
    final = out_dir / f"{name}.transcript.md"
    done = out_dir / f"{name}.transcript.done"

    if done.exists() and final.exists() and not a.force:
        out(f"跳过：已有完整转录 {final}")
        result({"status": "ok", "skipped": True, "transcript": str(final)})
        return 0

    duration = probe_duration(ffmpeg, video)
    out(f"视频：{video.name}（{ts(duration, False)}）")

    # 用 ffmpeg 直接解成 16k 单声道 float32，喂给 faster-whisper。
    # 不走 av 解码：新版 av 去掉了 metadata_errors，会直接报错，而且多一层解码更慢。
    out("抽取音轨…")
    pcm = out_dir / f".{name}.audio.f32"
    r = _run([ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
              "-i", video, "-vn", "-ac", "1", "-ar", "16000",
              "-f", "f32le", "-acodec", "pcm_f32le", pcm])
    if r.returncode != 0 or not pcm.exists() or pcm.stat().st_size < 32000:
        fail("E_NOAUDIO", "这个视频没有可用音轨（或是加密视频）")

    import numpy as np
    audio = np.fromfile(pcm, dtype=np.float32)

    # 失败时也要清掉临时音轨，否则 out\ 里会留一个几十 MB 的 .f32
    import atexit
    atexit.register(lambda: pcm.unlink(missing_ok=True))

    model = _load_whisper(model_dir, a.device)
    out("转录中…（长视频会很久，中途不要重复启动）")
    kwargs = dict(beam_size=a.beam, vad_filter=True, language=(a.lang or None))
    if a.terms:
        # 用专有名词做初始提示，能显著减少「拾用 → 使用」这类错字
        kwargs["initial_prompt"] = "、".join(
            x.strip() for x in re.split(r"[,，、\s]+", a.terms) if x.strip())
    segments, info = model.transcribe(audio, **kwargs)

    total = float(getattr(info, "duration", 0) or duration or 0)
    started = time.time()
    count = 0
    chars = 0
    with open(final, "w", encoding="utf-8", newline="\n") as f:
        f.write(f"# {video.stem}\n\n")
        f.write(f"> 源文件：{video.name} ｜ 时长：{ts(duration, False)} ｜ 模型：{model_name}\n\n")
        for seg in segments:
            text = seg.text.strip()
            if not text:
                continue
            f.write(f"{ts(seg.start)} {text}\n\n")
            f.flush()
            count += 1
            chars += len(text)
            if count % 25 == 0:
                pct = f"{seg.end / total * 100:5.1f}%" if total else "   ? "
                out(f"  {pct}  {ts(seg.end, False)}")
    elapsed = time.time() - started

    try:
        pcm.unlink()
    except Exception:
        pass

    done.write_text(json.dumps({"segments": count, "chars": chars,
                                "duration": duration, "model": model_name,
                                "version": VERSION}, ensure_ascii=False),
                    encoding="utf-8")
    out(f"完成：{final}")
    result({"status": "ok", "transcript": str(final), "segments": count,
            "chars": chars, "duration": int(duration), "seconds": round(elapsed, 1)})
    return 0


# ---------------------------------------------------------------- 抽帧拼图

def _ocr_paths():
    op = _env("V2N_OCR_PY")
    py = _env("V2N_OCR_PYTHON")
    if op and py and Path(op).exists() and Path(py).exists():
        return (Path(py), Path(op)), True
    kit_py = KIT / "tools" / "ocr" / "ocr.py"
    if kit_py.exists():
        p = find_tool("python")
        if p:
            return (p, kit_py), True
    return None, False


def _ocr_frames(ocr_cfg, frames: list[Path], every: float, ocr_txt: Path):
    """一次调用识别全部帧（模型只加载一次），输出带 [mm:ss] 的纯文本。"""
    py, ocr_py = ocr_cfg
    raw = ocr_txt.with_suffix(".raw.txt")
    r = _run([py, ocr_py, "-o", raw, *frames], timeout=3600)
    if r.returncode != 0 or not raw.exists():
        ocr_txt.write_text("[OCR 失败] 请直接看拼图（每格左上角是时间戳）。\n",
                           encoding="utf-8")
        return

    lines = []
    cur_idx = None
    buf: list[str] = []

    def flush():
        if cur_idx is None:
            return
        if buf:
            t = (cur_idx - 1) * every
            lines.append(f"[t={ts(t, False)}] " + " | ".join(buf))

    for ln in raw.read_text(encoding="utf-8", errors="replace").splitlines():
        if ln.startswith("### "):
            flush()
            buf = []
            m = re.search(r"f-(\d+)\.", ln)
            cur_idx = int(m.group(1)) if m else None
        elif ln.strip():
            buf.append(re.sub(r"\t\([\d.]+\)\s*$", "", ln).strip())
    flush()
    raw.unlink(missing_ok=True)
    ocr_txt.write_text("\n".join(lines) + "\n", encoding="utf-8")


def cmd_frames(a):
    ffmpeg = find_tool("ffmpeg") or fail("E_FFMPEG", "找不到 ffmpeg")
    video = Path(a.video)
    if not video.is_absolute():
        video = (Path.cwd() / video).resolve()
    if not video.exists():
        fail("E_PATH", f"找不到视频：{video}")

    out_dir = Path(a.out).resolve() if a.out else (KIT / "out")
    out_dir.mkdir(parents=True, exist_ok=True)
    name = safe_name(video.stem)

    duration = probe_duration(ffmpeg, video)
    every = float(a.every) if (a.every and a.every > 0) else \
        max(5.0, min(120.0, math.ceil((duration or 60) / 60)))
    cols, rows = 5, 4
    stride = cols * rows

    font = Path(_env("V2N_FONT") or
                (Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts" / "arial.ttf"))
    if not font.exists():
        font = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts" / "msyh.ttc"

    tmp = out_dir / f".frames-{name}"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True, exist_ok=True)

    # 第一步：按固定间隔抽帧（960 宽，烧上时间戳）。用 960 是为了 OCR 能认出小字
    out(f"抽帧：每 {every:g} 秒一格（960px）")
    vf = (f"fps=1/{every},scale=960:-2,"
          f"drawtext=fontfile='{_ff_path(font)}':text='%{{pts\\:hms}}':"
          f"x=10:y=10:fontsize=26:fontcolor=yellow:box=1:boxcolor=black@0.65")
    r = _run([ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
              "-i", video, "-vf", vf, tmp / "f-%05d.jpg"])
    if r.returncode != 0:
        fail("E_FRAMES", f"抽帧失败：{(r.stderr or '').strip()[:300]}")

    frames = sorted(tmp.glob("f-*.jpg"))
    if not frames:
        fail("E_FRAMES", "没有抽到帧（视频可能太短或解码失败）")

    # 第二步：每 20 帧拼一张 5×4（先缩小再拼，避免超大图）
    out(f"拼图：共 {len(frames)} 帧 → {-(-len(frames) // stride)} 张")
    sheets = []
    for c in range(0, len(frames), stride):
        idx = c // stride + 1
        sheet = out_dir / f"{name}.sheet-{idx:02d}.jpg"
        rr = _run([ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
                   "-start_number", c + 1, "-i", tmp / "f-%05d.jpg",
                   "-vf", f"scale=320:-2,tile={cols}x{rows}:padding=3:margin=3",
                   "-frames:v", "1", "-q:v", "3", sheet])
        if rr.returncode == 0 and sheet.exists():
            sheets.append(sheet)
    if not sheets:
        fail("E_FRAMES", "拼图失败（ffmpeg tile 没产出）")

    # 第三步：OCR 全部帧（一次加载模型），输出带时间戳的纯文本
    ocr_txt = out_dir / f"{name}.sheet.ocr.txt"
    ocr_cfg, ocr_ok = _ocr_paths()
    if ocr_ok:
        out(f"OCR {len(frames)} 帧…（可选步骤，慢一点）")
        _ocr_frames(ocr_cfg, frames, every, ocr_txt)
    else:
        ocr_txt.write_text(
            "[OCR 未安装] 请直接看拼图；每格左上角是时间戳。\n"
            "安装方式见 README 的「可选：OCR」。\n", encoding="utf-8")

    shutil.rmtree(tmp, ignore_errors=True)

    result({"status": "ok", "sheets": [str(s) for s in sheets],
            "ocr": str(ocr_txt), "every": every, "frames": len(frames),
            "grid": f"{cols}x{rows}", "duration": int(duration)})
    return 0


# ---------------------------------------------------------------- 导出单帧

def cmd_export(a):
    ffmpeg = find_tool("ffmpeg") or fail("E_FFMPEG", "找不到 ffmpeg")
    video = Path(a.video)
    if not video.is_absolute():
        video = (Path.cwd() / video).resolve()
    if not video.exists():
        fail("E_PATH", f"找不到视频：{video}")

    out_dir = Path(a.out).resolve() if a.out else (KIT / "out")
    name = safe_name(video.stem)
    img_dir = out_dir / f"{name}.images"
    img_dir.mkdir(parents=True, exist_ok=True)

    made = []
    for idx, t in enumerate(parse_times(a.times), 1):
        dest = img_dir / f"{idx:02d}-{compact_ts(t)}.png"
        r = _run([ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
                  "-ss", f"{t:.3f}", "-i", video, "-frames:v", "1",
                  "-q:v", "2", dest])
        if r.returncode != 0 or not dest.exists():
            out(f"  失败：{ts(t)} {(r.stderr or '').strip()[:150]}")
            continue
        made.append({"time": ts(t, False), "file": str(dest)})
        out(f"  {ts(t)} → {dest.name}")

    if not made:
        fail("E_EXPORT", "一帧也没导出来（时间点超出视频长度？）")
    result({"status": "ok", "images": made, "dir": str(img_dir)})
    return 0


# ---------------------------------------------------------------- 入口

def build_parser():
    p = argparse.ArgumentParser(prog="run.ps1", description="视频转笔记 · 机械层")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("doctor", help="环境自检").set_defaults(func=cmd_doctor)

    t = sub.add_parser("transcribe", help="转录")
    t.add_argument("src", help="视频路径或 URL")
    t.add_argument("--out", help="输出目录（默认 <工具包>\\out）")
    t.add_argument("--lang", help="语言，默认自动识别（中文建议 zh）")
    t.add_argument("--terms", help="专有名词，逗号分隔（如 拾用,透视错觉,豆包），用于纠错")
    t.add_argument("--beam", type=int, default=1)
    t.add_argument("--device", help="cuda / cpu，默认自动")
    t.add_argument("--force", action="store_true", help="忽略已完成标记，重跑")
    t.set_defaults(func=cmd_transcribe)

    f = sub.add_parser("frames", help="抽帧拼图")
    f.add_argument("video")
    f.add_argument("--out")
    f.add_argument("--every", type=float, default=0, help="每几秒一格；0=自动")
    f.set_defaults(func=cmd_frames)

    e = sub.add_parser("export", help="导出单帧")
    e.add_argument("video")
    e.add_argument("--times", required=True, help="03:20,07:45 或秒数")
    e.add_argument("--out")
    e.set_defaults(func=cmd_export)

    return p


def main():
    _utf8()
    args = build_parser().parse_args()
    try:
        raise SystemExit(args.func(args))
    except SystemExit:
        raise
    except Exception as e:  # 不给用户看 traceback，给 AI 一个能处理的错误码
        if _env("V2N_DEBUG"):
            raise
        name = type(e).__name__
        out(f"ERROR:E_UNEXPECTED:{name}: {e}")
        result({"status": "error", "code": "E_UNEXPECTED", "message": str(e)})
        raise SystemExit(2)


if __name__ == "__main__":
    main()
