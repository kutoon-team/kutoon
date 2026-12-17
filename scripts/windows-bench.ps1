<#
.SYNOPSIS
  Kutoon Windows 实测：OCR、手写拟声词、本地初译、生成式重画（可选），结果打包成 zip。

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts\windows-bench.ps1 -Pack D:\bench.zip
  powershell -ExecutionPolicy Bypass -File scripts\windows-bench.ps1 -Pack D:\bench.zip -Redraw

.NOTES
  不需要管理员权限。下载内容（约 15-25GB）放在 %LOCALAPPDATA%\Kutoon\bench，可随时删除。
  测试包里是漫画页面，只在自己的电脑之间拷贝，不要上传。
#>
param(
    [Parameter(Mandatory = $true)] [string] $Pack,
    [string] $Out = "",
    [string] $Stages = "hw,ocr,hand,llm",
    [string] $Models = "",
    [switch] $Redraw
)

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [Text.UTF8Encoding]::new()
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"

$Repo = Split-Path -Parent $PSScriptRoot
$Engine = Join-Path $Repo "engine"
$Pack = (Resolve-Path $Pack).Path
if (-not $Out) { $Out = Join-Path (Split-Path -Parent $Pack) ("kutoon-bench-" + $env:COMPUTERNAME) }
$Cache = Join-Path $env:LOCALAPPDATA "Kutoon\bench"
New-Item -ItemType Directory -Force -Path $Cache | Out-Null

function Step($text) { Write-Host ""; Write-Host "==> $text" -ForegroundColor Cyan }

Step "检查 uv（Python 环境管理工具）"
if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    Write-Host "未安装，正在安装 uv（只装到当前用户）…"
    powershell -ExecutionPolicy Bypass -NoProfile -Command "irm https://astral.sh/uv/install.ps1 | iex"
    $env:Path = (Join-Path $env:USERPROFILE ".local\bin") + ";" + $env:Path
}
uv --version

Step "准备引擎环境"
Push-Location $Engine
try {
    uv sync --locked
    if ($LASTEXITCODE -ne 0) { throw "uv sync 失败" }

    Step "运行实测：$Stages（第一次会下载 llama.cpp 和模型，时间较长）"
    $cmd = @("run", "--with", "rapidocr", "--with", "onnxruntime", "python", "-m", "kutoon_engine.eval.windows_bench",
              "run", $Pack, "-o", $Out, "--stages", $Stages, "--cache", $Cache)
    if ($Models) { $cmd += @("--models", $Models) }
    uv @cmd
    if ($LASTEXITCODE -ne 0) { throw "实测中断（代码 $LASTEXITCODE），已完成的部分保存在 $Out" }

    if ($Redraw) {
        Step "生成式重画：准备 CUDA 版 PyTorch 环境（约 3-5GB）"
        $Venv = Join-Path $Cache "redraw-venv"
        if (-not (Test-Path (Join-Path $Venv "Scripts\python.exe"))) { uv venv $Venv --python 3.12 }
        # The engine first (it pulls the CPU torch from PyPI), then the CUDA build replaces it.
        uv pip install --python $Venv -e . diffusers transformers accelerate sentencepiece
        uv pip install --python $Venv --reinstall-package torch torch --index-url https://download.pytorch.org/whl/cu128
        if ($LASTEXITCODE -ne 0) { throw "CUDA 版 PyTorch 安装失败" }
        $env:HF_HOME = Join-Path $Cache "hf"
        & (Join-Path $Venv "Scripts\python.exe") -m kutoon_engine.eval.windows_bench run $Pack -o $Out --stages redraw --no-llama --cache $Cache
        if ($LASTEXITCODE -ne 0) { Write-Warning "生成式重画没有跑完，其它结果不受影响" }
    }
}
finally {
    Pop-Location
}

Step "打包结果"
$Zip = "$Out.zip"
if (Test-Path $Zip) { Remove-Item $Zip }
Compress-Archive -Path (Join-Path $Out "*") -DestinationPath $Zip
Write-Host ""
Write-Host "完成。结果摘要：$Out\report.md" -ForegroundColor Green
Write-Host "请把这个文件发回 Mac：$Zip" -ForegroundColor Green
