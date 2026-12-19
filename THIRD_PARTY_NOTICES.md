# Third-party notices / 第三方声明

Kutoon is licensed under AGPL-3.0. It uses the following third-party components under their own licenses.

## Models / 模型

Downloaded on request from the sources below (checksums pinned in `engine/src/kutoon_engine/assets/models.lock.json`); none is bundled.

| Component | License | Source |
|---|---|---|
| 气泡与文字检测 | Apache-2.0 | https://huggingface.co/ogkalu/comic-text-and-bubble-detector |
| 气泡与文字检测（轻量） | Apache-2.0 | https://huggingface.co/ogkalu/comic-text-and-bubble-detector |
| 去字修补（LaMa） | Apache-2.0 | https://huggingface.co/Carve/LaMa-ONNX |
| 手写拟声词识别 | Apache-2.0 | https://huggingface.co/localdeel/ko-hand-ocr-vl-GGUF |
| 生成式重画（FLUX.2 Klein）（darwin） | Apache-2.0 | https://huggingface.co/Runpod/FLUX.2-klein-4B-mflux-4bit |
| 文字分割（去字质量检查） | MIT | https://huggingface.co/TareHimself/comic-text-mask |
| 高精度文字识别（PaddleOCR-VL）（win32） | Apache-2.0 | https://huggingface.co/PaddlePaddle/PaddleOCR-VL-1.6-GGUF |
| 本地初译 Hy-MT3-7B（Q8，高性能） | Apache-2.0 | https://huggingface.co/tencent/Hy-MT3-7B-GGUF |
| 本地初译 Hy-MT3-7B（Q4，标准） | Apache-2.0 | https://huggingface.co/tencent/Hy-MT3-7B-GGUF |

## Runtime / 运行时

| Component | License | Source |
|---|---|---|
| llama.cpp b13435 (llama-server; downloaded with a model that needs it) | MIT | https://github.com/ggml-org/llama.cpp |

## Fonts / 字体

No fonts are bundled. Open fonts (SIL OFL 1.1) are downloaded on request from their official releases: LXGW Yozai, LXGW Xiaolai (kose-font), Long Cang, Zhi Mang Xing, Ma Shan Zheng, Liu Jian Mao Cao. Other fonts are imported by the user.

## Python packages (engine) / Python 依赖

| Package | Version | License |
|---|---|---|
| annotated-doc | 0.0.5 | MIT |
| annotated-types | 0.8.0 | MIT |
| anyio | 4.16.0 | MIT |
| certifi | 2026.10.23 | Mozilla Public License 2.0 (MPL 2.0) |
| charset-normalizer | 3.5.2 | MIT |
| click | 8.5.0 | BSD-3-Clause |
| contourpy | 1.4.0 | BSD-3-Clause |
| cycler | 0.12.1 | BSD License |
| fastapi | 0.162.0 | MIT |
| filelock | 4.2.9 | MIT |
| flatbuffers | 25.12.19 | Apache Software License |
| fonttools | 4.68.0 | MIT |
| fsspec | 2026.7.0 | BSD-3-Clause |
| h11 | 0.16.0 | MIT License |
| hf-xet | 1.8.0 | Apache-2.0 |
| hf_transfer | 0.1.9 | see package |
| httpcore | 1.0.9 | BSD-3-Clause |
| httpx | 0.28.1 | BSD License |
| huggingface_hub | 1.33.0 | Apache Software License |
| idna | 3.20 | BSD-3-Clause |
| jieba | 0.42.1 | MIT License |
| Jinja2 | 3.1.6 | BSD License |
| kiwisolver | 1.5.1 | BSD License |
| markdown-it-py | 4.2.0 | MIT License |
| MarkupSafe | 3.0.4 | BSD-3-Clause |
| matplotlib | 3.11.2 | Python Software Foundation License |
| mdurl | 0.1.2 | MIT License |
| mflux | 0.24.0 | MIT License |
| mlx | 0.32.4 | MIT |
| mlx-metal | 0.32.4 | MIT |
| mpmath | 1.3.0 | BSD License |
| networkx | 3.7 | BSD-3-Clause |
| numpy | 2.5.4 | BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0 |
| onnxruntime | 1.31.1 | MIT License |
| opencc-python-reimplemented | 0.1.7 | Apache Software License |
| opencv-python | 5.0.0.93 | Apache Software License |
| opencv-python-headless | 5.0.0.93 | Apache Software License |
| opentelemetry-api | 1.45.2 | Apache-2.0 |
| packaging | 26.3 | Apache-2.0 OR BSD-2-Clause |
| piexif | 1.1.3 | MIT License |
| pillow | 13.0.0 | MIT-CMU |
| platformdirs | 4.14.5 | MIT |
| protobuf | 7.36.2 | 3-Clause BSD License |
| psutil | 7.2.2 | BSD-3-Clause |
| pybind11 | 3.1.0 | BSD-3-Clause |
| pydantic | 2.14.2 | MIT |
| pydantic_core | 2.50.2 | MIT |
| Pygments | 2.21.0 | BSD-2-Clause |
| pyobjc-core | 13.0 | MIT |
| pyobjc-framework-Cocoa | 13.0 | MIT |
| pyobjc-framework-CoreML | 13.0 | MIT |
| pyobjc-framework-Quartz | 13.0 | MIT |
| pyobjc-framework-Vision | 13.0 | MIT |
| pyparsing | 3.3.3 | MIT |
| python-dateutil | 4.0.0 | BSD-3-Clause |
| PyYAML | 6.0.3 | MIT License |
| regex | 2026.9.29 | Apache-2.0 AND CNRI-Python |
| requests | 2.34.2 | Apache Software License |
| rich | 15.0.0 | MIT License |
| safetensors | 0.8.0 | Apache Software License |
| sentencepiece | 0.2.3 | Apache-2.0 |
| setuptools | 84.2.1 | MIT |
| shellingham | 1.5.4 | ISC License (ISCL) |
| skia-python | 144.1 | BSD License |
| starlette | 1.10.0 | BSD-3-Clause |
| sympy | 1.14.0 | BSD License |
| tokenizers | 0.23.3 | Apache Software License |
| toml | 0.10.2 | MIT License |
| torch | 2.15.0 | Apache-2.0 AND Apache-2.0 WITH LLVM-exception AND BSD-2-Clause AND BSD-3-Clause AND BSL-1.0 AND ISC AND MIT AND Zlib |
| tqdm | 4.70.1 | MPL-2.0 AND MIT |
| transformers | 5.22.1 | Apache 2.0 License |
| typer | 0.27.3 | MIT |
| typing-inspection | 0.4.4 | MIT |
| typing_extensions | 4.16.0 | PSF-2.0 |
| tzdata | 2026.6 | Apache-2.0 |
| urllib3 | 2.8.0 | MIT |
| uvicorn | 0.54.0 | BSD-3-Clause |

Windows only: winrt-runtime and the winrt-Windows.* projections (MIT).

## macOS app (Swift)

Apple system frameworks only (SwiftUI, CoreText, Vision, Security); no third-party Swift packages.
