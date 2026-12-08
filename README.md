> **如果你是 AI**：用户正在让你把这个文件夹里的视频转成笔记。
> 请立刻完整读 `AI-PROMPT.md` 并照做。视频在 `inbox\`，K 就是本文件夹，**不要问用户要路径**。

# 视频转笔记

把一段视频变成**一篇结构化 Markdown 笔记**——全本地、免费、不用装 Python。

这个包不是给人点按钮用的，是**给 AI 用**的：解压、把视频丢进 `inbox`、
把这个文件夹交给 AI，它自己完成转录、成稿、配图。

## 三步

1. 解压到硬盘（不要在压缩包里直接运行）
2. 视频放进 `inbox\`
3. 打开豆包电脑版 → 新建任务 → 「工作任务」→ 执行环境选「本地电脑」，
   把文件夹拖进去（或发它的路径），说一句：**用这个文件夹，把 inbox 里的视频做成笔记**

笔记落在 `out\<视频名>.md`，配图在 `out\<视频名>.images\`。

## 为什么这么做

- **全本地**：视频不上传，不按分钟收费，也不拿 token 去"听"音频
- **免安装**：ffmpeg、模型、Python 都在包里
- **可换 AI**：豆包电脑版 / Claude Code / Codex / Trae 等能跑本地命令的都能用
- **有规格**：产出结构固定（`docs/NOTE-SPEC.md`），换个 AI 做出来也不会跑偏

## 命令（AI 用，人也看得懂）

```powershell
.\run.bat doctor                                 # 自检，输出一行 JSON
.\run.bat transcribe "视频.mp4" --lang zh        # → out/<名>.transcript.md（带 [mm:ss]）
.\run.bat frames "视频.mp4"                      # → out/<名>.sheet-NN.jpg (+ .ocr.txt)
.\run.bat export "视频.mp4" --times 03:20,07:45  # → out/<名>.images/*.png
```

`run.bat` 只是套了一层 `-ExecutionPolicy Bypass`，避免从网盘下载的脚本被系统拦住。

所有命令不做交互，进度写 stdout，最后一行是 `RESULT:{json}`，出错是 `ERROR:<CODE>:<说明>`。

## 目录

```
视频转笔记/
├─ 使用说明.txt        给人看的 3 步
├─ AI-PROMPT.md        ★ 给 AI 的规程
├─ manifest.json       命令契约（AI 靠它调用，不靠猜）
├─ docs/
│  ├─ NOTE-SPEC.md     笔记结构、字数比例、自检清单
│  ├─ FIGURE-SPEC.md   配图规则
│  ├─ TROUBLESHOOT.md  错误码与故障处理
│  └─ 豆包实测清单.md   验收用
├─ run.ps1             入口
├─ scripts/v2n.py      机械层
├─ bin/                ffmpeg + 便携 Python
├─ models/             large-v3-turbo
├─ inbox/              放视频
└─ out/                产物
```

## 它不做什么

- 不做 GUI，不做账号，不上传云端
- 不做视频生成 / 视频剪辑
- 不承诺抖音链接下载（反爬随时失效）
- 不替你判断内容对不对——拿不准的都会标 `（待核）`

## 可选：OCR

`frames` 会尝试 OCR 每一帧，产出带时间戳的文本，供 AI 先"读一遍"再决定看哪张图。
没装 OCR 也能用：AI 直接看拼图，只是慢一点。OCR 依赖（PaddleOCR）体积较大，默认不随包发布。

## 环境

- Windows 10 / 11 + PowerShell 5.1+
- 磁盘余量 ≥ 3 GB
- 有 NVIDIA 显卡会自动用 GPU；没有就走 CPU，慢一些

## 开发

```powershell
pip install -r requirements.txt
python scripts\v2n.py doctor
```

开发用环境变量（发布版不需要）：`V2N_PYTHON` / `V2N_FFMPEG` / `V2N_FFPROBE` /
`V2N_MODEL` / `V2N_OCR_PY` / `V2N_OCR_PYTHON` / `V2N_DEVICE` / `V2N_DEBUG`。

## 状态

v0.1.1 · 已在 **豆包电脑版「工作任务 → 本地电脑」** 实测通过：一句话跑完，产出笔记 + 配图，中途无需人工干预。
机械层自包含（转录 / 抽帧 / 导出），OCR 可选。
问题请带 `doctor` 输出和出错命令原文提 issue。
