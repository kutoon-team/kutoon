# Windows 实测

在 Windows 电脑上对比 OCR、手写拟声词、本地初译和生成式重画的效果与速度，用结果决定 Windows 用哪套方案（候选见 `docs/windows-backends.md`）。

## 1. Mac：导出测试包

```sh
cd engine
uv run python -m kutoon_engine.eval.windows_bench pack "../samples/<作品>/<章节>/raw" -o ~/Desktop/bench.zip
```

章节需要已经识别、审核、初译、去字。测试包里有：
- 对白裁图和审核过的原文，最多 80 个；
- 手写拟声词裁图和润色后的读音，最多 60 个；
- 40 句对白的翻译提示词，以及 Mac 上的初译结果；
- 8 处画面字的重画窗口，以及 Mac 上去字后的结果。

**包里是漫画页面，只在自己的电脑之间拷贝，不要上传，也不要放进仓库。**

## 2. Windows：运行

1. 取得代码：在 GitHub 上用 kutoon-team 账号登录，下载分支 `m5/p1-engine-cross-platform` 的 zip 并解压；或者用 `git clone`。
2. 把 `bench.zip` 拷到这台电脑。
3. 打开 PowerShell（不需要管理员），进入代码目录，运行：

```powershell
powershell -ExecutionPolicy Bypass -File scripts\windows-bench.ps1 -Pack D:\bench.zip
# 有 NVIDIA 显卡时，加上 -Redraw 测生成式重画（多下载约 15GB）
powershell -ExecutionPolicy Bypass -File scripts\windows-bench.ps1 -Pack D:\bench.zip -Redraw
```

脚本会自动完成这些事：
- 安装 uv（只装到当前用户）和引擎环境；
- 按显卡下载固定版本的 llama.cpp：NVIDIA 用 CUDA 版，其它显卡用 Vulkan 版；
- 第一次运行时下载模型，约 15GB。

下载的文件放在 `%LOCALAPPDATA%\Kutoon\bench`，用完可以删除。

中途中断也没关系：已完成的项目会保存下来，可以用 `-Stages` 只重跑某几项，例如 `-Stages llm`。

## 3. 把结果发回来

脚本最后会生成 `kutoon-bench-<电脑名>.zip`，和测试包放在同一目录。里面有：
- `report.md`：摘要；
- `report.json`：逐条结果；
- `logs/`：llama-server 日志；
- `redraw/`：重画前、Mac 去字、Windows 重画三张图并排对比。

把这个 zip 拷回 Mac 就行。

## 测什么

| 项目 | 内容 | 指标 |
|---|---|---|
| hw | 系统、CPU、内存、显卡，推荐档位 | — |
| ocr | Windows 自带 OCR、RapidOCR（PP-OCRv5 韩文）、PaddleOCR-VL-1.6 | 与审核原文完全一致的数量、字符错误率、耗时 |
| hand | ko-hand-ocr-vl GGUF | 完全读对的数量、字母相似度 |
| llm | Hy-MT2-7B Q4_K_M / Q8_0、Hy-MT3-7B Q4_K_M | 生成速度和读入速度（tok/s）、显存占用、译文（与 Mac 初译、最终译文对照） |
| redraw | FLUX.2 Klein 4B（diffusers，bf16，分别测部分放到内存和全放显卡） | 每处耗时、显存峰值、出图 |

## Mac 上的参照（第01话，2026-12-17，Apple M5 Pro）

| 项目 | 结果 |
|---|---|
| 系统 OCR（Apple Vision） | 59/75 完全一致，错误率 7.4%，3.6s |
| RapidOCR PP-OCRv5 韩文 | 47/75，19.0%，4.0s |
| PaddleOCR-VL-1.6（llama.cpp，Metal） | **62/75，7.3%**，11.6s |
| 手写拟声词 GGUF（llama.cpp） | 21/28 完全对，字母相似度 92%，2.3s；与 mlx-vlm 版完全相同（21/28、92%，4.9s） |
| Hy-MT2-1.8B Q4_K_M（只用来验证流程） | 生成 148 tok/s，40 句 4.3s |

几点说明：
- 「审核原文」本身是 Apple Vision 识别后再经人工审核的，所以对 Vision 略微有利。
- 比较时忽略空格和省略号的写法差异。
