# Windows 组件选型（M5 P1 调研，2026-12-16）

目标：在 Windows 10/11 x64 上达到与 macOS 相当的效果。排序依据：效果优先，其次速度和安装体积。每个组件都必须允许商用分发（项目为 AGPL-3.0 + 商业授权）。

标注：**[官方]** 来自模型卡、LICENSE 或官方文档；**[二手]** 来自第三方文章；**[估]** 是估算，算法写在表下。

## 一、结论

| 能力 | macOS | Windows 推荐 | 运行时 |
|---|---|---|---|
| 韩文对白 OCR | Apple Vision | 先测 Windows.Media.Ocr（已接入）；效果不够就换 PaddleOCR-VL-1.6 | WinRT / llama.cpp |
| 日文竖排 OCR（M7） | — | Baberu OCR（ONNX），备选 manga-ocr ONNX | onnxruntime |
| 手写拟声词 | ko-hand-ocr-vl（mlx-vlm） | 同一模型的官方 GGUF，用 llama.cpp 跑 | llama.cpp |
| 本地初译 | Hy-MT2-7B 8bit（MLX） | Hy-MT2-7B GGUF Q4_K_M / Q8_0；同时评测 Hy-MT3-7B | llama.cpp |
| 生成式重画 | FLUX.2 Klein 4B 4bit（mflux） | 同一模型，用 diffusers + CUDA，只支持 NVIDIA | torch CUDA |
| 普通修补、检测 | LaMa / RT-DETR（ONNX） | 不变，用 DirectML / WindowsML，任何显卡都能用 | onnxruntime |

**关键架构决定（建议）：** 安装包里自带一个 llama.cpp 的 `llama-server.exe`（MIT 许可），初译、手写拟声词识别、VLM OCR 共用这一个服务，走 OpenAI 兼容接口，与现在 Mac 上的 omlx 接法一致。

- NVIDIA 用 CUDA 版，AMD / Intel 用 Vulkan 版。
- 用户已经装了 Ollama 的，可以直接连过去用。
- LM Studio 是闭源软件，不能内置，只能作为"用户自己装的后端"。

这样一来，torch 只有生成式重画需要，可以做成按需下载的「GPU 加速组件」，Windows 的基础安装包就不用带 torch。

## 二、OCR

| 候选 | 许可（已核实） | 韩文 | 日文竖排 | 结论 |
|---|---|---|---|---|
| Windows.Media.Ocr | 系统自带 | 需要 ko-KR 语言包，没有公开评测 | 应该不支持（待实机确认） | 韩文的基线 |
| PaddleOCR-VL-1.6（0.9B，有官方 GGUF） | Apache-2.0 | v1 论文里韩文编辑距离 0.052，是测试中最低 [官方] | 支持 | **韩文高质量首选候选** |
| Qota-OCR（基于 PP-OCRv6 small 加韩文） | Apache-2.0 | 合成数据上字符 F1 0.976 [官方] | 也能读日文 | 只有 13–27MB，值得一测；训练数据用了 AI-Hub，要核对其条款 |
| PP-OCRv5 韩文模型（RapidOCR） | Apache-2.0 | 第 1 话实测丢字多 | — | 备选 |
| DeepSeek-OCR-2（3B） | Apache-2.0 | 第三方韩文测试 CER 0.017 [二手] | — | 需约 8GB 显存，偏重 |
| Baberu OCR v1.2（115M） | Apache-2.0 | 不支持 | JMangaBench 94.94%，manga-ocr 90.27% [官方] | **日文首选** |
| manga-ocr（ONNX 版） | Apache-2.0 | — | 支持 | 日文备选 |
| Windows AI TextRecognizer | 系统 | — | — | 只能在带 NPU 的 Copilot+ PC 上跑，不作为主方案 |
| Surya | 代码 GPL-3.0；权重对年收入超过 500 万美元的商用有限制 | | | **排除** |
| HunyuanOCR | 许可的适用地区排除韩国、欧盟、英国 | | | **排除** |
| MAT、FLUX.1 Kontext/Fill dev、FLUX.2 Klein 9B | 仅研究或非商用 | | | **排除** |

风险：VLM 类 OCR 会把短词"改通顺"，论文测到的改写率最高约 10%。拟声词和人名受影响最大，要用低温度解码，并保留规则校验。

## 三、手写拟声词

- 作者在 `localdeel/ko-hand-ocr-vl-GGUF` 发布了官方 GGUF：Q8_0 约 570MB，Apache-2.0，可以用 llama.cpp 跑，0.8B 模型在 CPU 上也行。
- 所以计划里"Windows 上交给 Gemini"改为**本地 llama.cpp**，Gemini 仍然负责看图翻译。
- 要验证的一点：GGUF 版在第 1 话 31 个拟声词上，能不能达到 mlx-vlm 的 17 个全对 / 82%。

## 四、本地初译

| 模型 | Q4_K_M | Q8_0 | 质量 [官方，论文] |
|---|---|---|---|
| Hy-MT2-7B（官方 GGUF） | 4.62GB | 7.98GB | BF16 得 89.17，Q4 得 88.96，几乎不掉分 |
| Hy-MT2-1.8B | 1.13GB | 1.91GB | BF16 得 83.49，Q4 得 82.22，明显低一档 |
| **Hy-MT3-7B**（2026-11 发布） | 5.15GB | 8.73GB | 官方说误译少 43%、漏译或多译少 74%，并增强了对 OCR 错误的容错 |

均为 Apache-2.0，Hy-MT3 的 LICENSE 已读，没有附加限制。

生成速度 [估：显存带宽 × 约 70% 的效率]：

| 量化 | RTX 4060 8GB | RTX 3060 12GB | RTX 4070 12GB | 纯 CPU（DDR5） |
|---|---|---|---|---|
| Q4_K_M | 约 40 tok/s | 约 55 | 约 75 | 约 10–14 |
| Q8_0 | 显存不够，要部分放到内存 | 约 30–35 | 约 45 | 约 6 |

档位：

- 8GB 显存：Q4_K_M。
- 12GB 及以上：Q8_0，对应 Mac 上的 8bit。
- 没有独立显卡：直接用 DeepSeek（轻量档的默认做法）。

**Hy-MT3 值得在 Mac 和 Windows 上同时评测**，两个平台最好用同一代模型。

## 五、生成式重画（NVIDIA）

- **许可已核实**：FLUX.2 Klein 4B 是原样的 Apache-2.0 许可；它的文本编码器是 Qwen3-4B，也是 Apache-2.0。Klein 9B 是非商用许可，不能用。
- 用 diffusers 的 `Flux2KleinPipeline`，4 步出图。

| 方案 | 显存 [估] | 说明 |
|---|---|---|
| bf16 + 模型部分放到内存 | 峰值约 9–10GB | 最稳，作为 12GB 显卡的基线 |
| **提前算好提示词编码，运行时不加载文本编码器** | bf16 约 8GB，fp8 约 4GB | 我们的提示词基本固定，这是最大的省显存手段 |
| GGUF Q4（unsloth 发布，Apache） | 约 2.5GB | diffusers 要单独加载主模型 |
| bitsandbytes NF4 | 约 2.5GB | 有 Windows 安装包 |
| Nunchaku INT4 | 能再省一半 | 只有社区分支支持，太脆弱，不上线 |

速度：1024px 文生图在 3060 上约 5.8 秒、4070 上约 3.2 秒 [二手]。带参考图的编辑估计 3060 约 9–12 秒/次、4070 约 5–6 秒/次 [估]；我们的去字窗口多数比 1024px 小，会更快。

更大显存（16GB 以上）可以考虑 LongCat-Image-Edit（Apache）。Qwen-Image-Edit（20B）太重，不考虑。

## 六、打包与签名（P3 用）

- **Python 运行时**：用 python-build-standalone（Astral 维护）。路径能随意搬动，和 uv 配合好，Mac 与 Windows 一致。不用 PyInstaller，它的单文件模式要先解压出几个 GB，杀毒软件也容易误报。
- **Tauri 启动引擎**：Python 运行时放进 `bundle.resources`，由 Rust 启动 `python.exe -m kutoon_engine`。
  - 启动时加 `CREATE_NO_WINDOW`，不弹黑窗口。
  - 用 Windows Job Object（`KILL_ON_JOB_CLOSE`）保证 App 退出时，引擎和 llama-server 一起退出。
  - 端口用 0 让系统分配，引擎通过 stdout 回报端口（现有握手协议就是这样）。
- **安装**：装到 `%LOCALAPPDATA%`，不需要管理员；安装路径要短，避免 260 字符的路径长度限制。NSIS 安装包有单文件约 2GB 的上限，所以模型和 GPU 组件只能按需下载，与「可选组件」机制一致。
- **torch**：CPU 版 132MB；CUDA 版连同依赖要好几 GB，只放进「GPU 加速组件」。onnxruntime-gpu 可以复用 torch 已带的 CUDA DLL，不用再下一份。
- **AMD / Intel 显卡**：
  - onnxruntime-directml 已进入只做维护的阶段，新方向是 onnxruntime-windowsml。
  - 同一个环境里只能装一个 onnxruntime 系列的包。
- **代码签名（必须）**：Windows 11 的 Smart App Control 会拦截没签名的 `.pyd` 和 DLL，Anki 等软件已有实际案例。
  - 发布前要给 python.exe、全部 DLL 和 `.pyd`、llama-server 签名，然后再给安装包签名。
  - Azure Artifact Signing 每月 9.99 美元，个人申请只限美国和加拿大，中国大陆主体不符合条件 [二手]。如果以你的美国公司申请，可能符合条件，具体要以微软的申请页为准；否则就买普通 OV 证书（密钥放在云端硬件里，例如 SSL.com eSigner、Certum）。
  - EV 证书已经不能立即获得 SmartScreen 信誉，信誉要靠下载量慢慢积累。

## 七、硬件检测（改进 `runtime/hardware.py`）

- **NVIDIA**：用 `nvidia-ml-py`（BSD 许可，NVIDIA 官方）直接读 NVML，拿到显卡名、总显存和空闲显存、驱动版本。读不到时再回退到 `System32\nvidia-smi.exe`。
- **所有厂商**：用 DXGI 的 `EnumAdapters1` 读独立显存（64 位）和厂商 ID，跳过软件渲染器（0x1414）。
- **不要用** WMI 的 `AdapterRAM`：它是 32 位整数，显存最多只能显示 4GB。
- **最终校验**：实际加载一次模型，失败就自动降档。笔记本的双显卡（Optimus）要单独测。

## 八、在 Windows 测试机上要先做的原型（按优先级）

1. **韩文 OCR 对比**：用第 1 话的 153 个区域，比较 Windows.Media.Ocr、PaddleOCR-VL-1.6、Qota-OCR、RapidOCR，以 Apple Vision 的结果为基准。这一项决定 OCR 主方案。
2. **llama-server**（CUDA 版和 Vulkan 版）：
   - Hy-MT2-7B Q4/Q8 和 Hy-MT3-7B 的翻译质量、速度和显存；
   - 手写拟声词 GGUF 在 31 个拟声词上的读对率。
3. **FLUX.2 Klein 用 diffusers 跑**：分别在 12GB 和 8GB 显卡上测每次耗时和显存，并在 115 例去字回归集上与 Mac 的 mflux 结果对比。
4. **签名与 Smart App Control**：在全新安装的 Windows 11 上测；Smart App Control 只能在全新安装时开启。
5. **硬件检测**：在 NVIDIA 台式机、双显卡笔记本、AMD / Intel 核显机器上分别验证。
6. **日文 OCR**（M7）：Baberu 和 manga-ocr 对比。
