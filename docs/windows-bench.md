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

## Windows 实测结果（第01话，2026-12-18）

测试机：Windows 11，AMD Ryzen 7 3700X，32GB 内存，NVIDIA GTX 1650（4GB 显存，驱动支持到 CUDA 12.1，所以用 Vulkan 版 llama.cpp）。程序推荐「轻量」档。没有测生成式重画：显存太小，显卡也不支持 bf16。

### 韩文对白 OCR（75 句，先按 App 的规范化处理再比较）

| 方案 | Windows | Mac |
|---|---|---|
| 系统自带 OCR | 48/75，错误率 15.8%，1.9s | 71/75，3.0%，3.6s（Apple Vision） |
| RapidOCR PP-OCRv5 韩文 | 47/75，19.0%，24s | 47/75，19.0%，4s |
| PaddleOCR-VL-1.6 | **62/75，7.3%**，115s（每句约 1.5s） | 62/75，7.3%，12s |

- 各方案在两边的识别结果完全相同，只是速度不同。
- Windows 自带 OCR 有三类问题：
  - 把省略号读成一个「•」（已修复：App 统一规范成「…」，修复后从 43 提高到 48）；
  - 字母读错，例如 미도야→미도아、잘 기억해→자기역해；
  - 整行读成乱码，例如「숨길 수 없는」。
- PaddleOCR-VL 的问题：很短、字体很花的气泡会被它读成日文或乱码，例如 하…→`\(5k\)`、아후.→「ひなえ…」。
- 「审核原文」本身是 Apple Vision 识别后再经人工审核的，所以对 Vision 有利。

### 手写拟声词（28 个）

Windows 上读对 21 个，字母相似度 92%，与 Mac 上的 mlx-vlm 版完全相同。耗时 27s（Mac 2.3s）。

### 本地初译（40 句，GTX 1650 只能放下一部分层）

| 模型 | 生成速度 | 读入速度 | 显存 | 40 句耗时 |
|---|---|---|---|---|
| Hy-MT2-7B Q4_K_M | 8.8 tok/s | 58.5 tok/s | 2.5GB | 151s |
| Hy-MT2-7B Q8_0 | 4.3 tok/s | 42.3 tok/s | 2.6GB | 233s |
| Hy-MT3-7B Q4_K_M | 7.4 tok/s | 51.1 tok/s | 2.4GB | 172s |

译文对比（与 Mac 上 Hy-MT2 8bit 的初译、以及润色后的最终译文逐句对照）：
- **Hy-MT3 明显更好：**
  - 「좆이 서거든요」Hy-MT2 两个版本都误译成「被操/插进」，Hy-MT3 译对了（与最终译文一致）。
  - 「눈 밑이 퀭해서는」译成「眼下都发黑了」，比 Hy-MT2 的「眼袋」更贴近原意。
  - 遇到 OCR 乱码「항%.」时，Hy-MT3 给出「啊…」，Hy-MT2 照抄成「靠%。」。
  - Hy-MT3 更守原文的分行。
- **Hy-MT3 的不足：**
  - 「그만 좀… 빨아」译反了，成了「别再……吸了」。
  - 有时省略「씨」，把「美度小姐」译成「美度」。
  - 省略号有时只用一个「…」。
- **Hy-MT2 Q4 和 Q8 几乎一样**（与 Mac 的 8bit 版也基本一致），Q4 个别句子略差（수고하셨습니다→「干得不错啊」），Q8 慢一倍。

### 结论

1. **OCR：** Windows 默认用 PaddleOCR-VL-1.6，作为可选组件。它比系统自带 OCR 多对 14 句。
   - 对非韩文的结果（日文、乱码）要拦截，并回退到系统 OCR。
   - 没装这个组件，或机器太慢时，用系统自带 OCR。
   - 在 GTX 1650 上一话约 150 个区域，识别要 4 分钟左右，需要在界面上显示进度。
2. **手写拟声词：** Windows 用 GGUF 版，效果与 Mac 相同。
3. **本地初译：** 建议换成 Hy-MT3-7B，Mac 也要评测 MLX 版；量化用 Q4_K_M 即可。
   - 4GB 显卡上一话约 5–6 分钟，太慢，所以「轻量」档默认直接用 DeepSeek，与推荐一致。
   - 8GB 以上显卡全部放得下，速度应能到 40 tok/s 以上，还需在中高端显卡上验证。
4. **生成式重画：** 需要在 8GB 以上的 NVIDIA 显卡上另测。

## 后续验证（2026-12-18）

### PaddleOCR-VL 组件在 Windows 上实机运行

在测试机上，用正式流程跑了一遍第01话的副本：
- 通过引擎接口安装组件：下载 1.8GB 模型，并按显卡自动装上 Vulkan 版 llama.cpp，共 68 秒。
- 识别任务里自动启用；任务结束后 llama-server 退出。

| | 对白完全一致 | 错误率 | 整话 152 个区域耗时 |
|---|---|---|---|
| PaddleOCR-VL 组件 | 62/75 | 7.3% | 169s |
| Windows 自带 OCR | 48/75 | 15.8% | 5s |

在 Mac 上用同样流程测，结果是 65/75、3.3%，30 秒；读不出韩文的区域改用 Apple Vision 的结果，所以更高。

### Hy-MT3 在 Mac 上（llama.cpp Metal，Apple M5 Pro，40 句）

| 模型 | 生成速度 | 40 句耗时 |
|---|---|---|
| Hy-MT2-7B Q8_0（现在用的） | 28.7 tok/s | 18.6s |
| Hy-MT3-7B Q8_0 | 27.7 tok/s | 19.2s |
| Hy-MT3-30B-A3B Q4_K_M（19.5GB） | 63.4 tok/s | 11.9s |

- **30B-A3B 每次只激活 3B 参数，所以反而最快。**
- 关键句「좆이 서거든요」：
  - 30B-A3B 译对了，与最终译文一致；
  - Hy-MT3-7B 这次译错了，在 Windows 上用 Q4 时译对了；
  - Hy-MT2 两次都错。
- 30B-A3B 「美度小姐」的称呼最稳定，但也有误译：「갈 거 같아요」译成「感觉能走吗」，「무식하게 큰」译成「蠢得离谱」。整体语气偏口语。
- 采样温度为 0.7，同一句每次的结果可能不同。40 句、只跑一次，只能看出方向。要定下来，需要在整话或多话上做盲评。
