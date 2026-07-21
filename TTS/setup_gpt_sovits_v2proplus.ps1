param(
    [string]$PythonVersion = "3.10",
    [ValidateSet("cu126", "cu128", "cpu")]
    [string]$TorchBuild = "cu126"
)

$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$Repo = Join-Path $Root "engines\GPT-SoVITS"
$Venv = Join-Path $Root "engines\gpt_sovits_v2proplus_venv"
$Python = Join-Path $Venv "Scripts\python.exe"

function Invoke-Checked {
    param(
        [Parameter(Mandatory=$true)]
        [string]$FilePath,
        [Parameter(ValueFromRemainingArguments=$true)]
        [string[]]$Arguments
    )
    & $FilePath @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "Command failed with exit code ${LASTEXITCODE}: $FilePath $($Arguments -join ' ')"
    }
}

if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    throw "uv is required. It is installed on this machine as a user Python script, but it was not found on PATH."
}

if (-not (Test-Path $Repo)) {
    New-Item -ItemType Directory -Force (Join-Path $Root "engines") | Out-Null
    Invoke-Checked git clone --depth 1 https://github.com/RVC-Boss/GPT-SoVITS $Repo
}

Invoke-Checked uv python install $PythonVersion
if (-not (Test-Path $Python)) {
    Invoke-Checked uv venv $Venv --python $PythonVersion
} else {
    Write-Host "Reusing existing venv: $Venv"
}

$TorchIndex = switch ($TorchBuild) {
    "cu126" { "https://download.pytorch.org/whl/cu126" }
    "cu128" { "https://download.pytorch.org/whl/cu128" }
    "cpu" { "https://download.pytorch.org/whl/cpu" }
}

Invoke-Checked uv pip install --python $Python torch torchaudio torchcodec --index-url $TorchIndex
Invoke-Checked uv pip install --python $Python huggingface_hub
Invoke-Checked uv pip install --python $Python -r (Join-Path $Repo "extra-req.txt") --no-deps
$Requirements = Join-Path $Root "requirements_gpt_sovits_windows_english.txt"
if (-not (Test-Path $Requirements)) {
    $Requirements = Join-Path $Repo "requirements.txt"
}
Invoke-Checked uv pip install --python $Python -r $Requirements --extra-index-url $TorchIndex --index-strategy unsafe-best-match

$DownloadScript = @'
from pathlib import Path
from huggingface_hub import snapshot_download

root = Path(r"__REPO__")
target = root / "GPT_SoVITS" / "pretrained_models"
target.mkdir(parents=True, exist_ok=True)

snapshot_download(
    repo_id="lj1995/GPT-SoVITS",
    local_dir=str(target),
    local_dir_use_symlinks=False,
    allow_patterns=[
        "s1v3.ckpt",
        "v2Pro/s2Gv2ProPlus.pth",
        "v2Pro/s2Dv2ProPlus.pth",
        "sv/pretrained_eres2netv2w24s4ep4.ckpt",
        "chinese-hubert-base/**",
        "chinese-roberta-wwm-ext-large/**",
    ],
)
print(target)
'@.Replace("__REPO__", ($Repo -replace "\\", "\\"))

$TempDownload = Join-Path $Root "download_gpt_sovits_v2proplus_models.py"
Set-Content -LiteralPath $TempDownload -Value $DownloadScript -Encoding UTF8
try {
    Invoke-Checked $Python $TempDownload
}
finally {
    Remove-Item -LiteralPath $TempDownload -Force -ErrorAction SilentlyContinue
}

Write-Host ""
Write-Host "GPT-SoVITS v2ProPlus setup complete." -ForegroundColor Green
Write-Host "Start API:"
Write-Host "  .\TTS\start_gpt_sovits_v2proplus_api.ps1"
Write-Host "Then benchmark:"
Write-Host "  .\TTS\benchmark_gpt_sovits_v2proplus.ps1"
