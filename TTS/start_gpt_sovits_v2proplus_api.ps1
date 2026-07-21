param(
    [int]$Port = 9880,
    [string]$HostAddress = "127.0.0.1",
    [string]$ModelDir = "",
    [string]$GptWeights = "",
    [string]$SoVitsWeights = ""
)

$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$WorkspaceRoot = Split-Path -Parent $Root
$Repo = Join-Path $Root "engines\GPT-SoVITS"
$Python = Join-Path $Root "engines\gpt_sovits_v2proplus_venv\Scripts\python.exe"
$Config = Join-Path $Repo "GPT_SoVITS\configs\tts_infer_columbina_v2proplus.yaml"
$RuntimeConfig = Join-Path $Repo "GPT_SoVITS\configs\tts_infer_columbina_runtime.yaml"
$DefaultModelDir = "C:\Models\GPT-SoVITS-v2pro-20250604"

if (-not (Test-Path $Python)) {
    throw "GPT-SoVITS venv is missing. Run .\TTS\setup_gpt_sovits_v2proplus.ps1 first."
}
if (-not (Test-Path $Config)) {
    throw "GPT-SoVITS v2ProPlus config is missing: $Config"
}

function Import-DotEnv {
    param([string]$Path)
    if (-not (Test-Path $Path)) {
        return
    }
    foreach ($Line in Get-Content $Path) {
        $Trimmed = $Line.Trim()
        if (-not $Trimmed -or $Trimmed.StartsWith("#") -or -not $Trimmed.Contains("=")) {
            continue
        }
        $Parts = $Trimmed.Split("=", 2)
        $Name = $Parts[0].Trim()
        $Value = $Parts[1].Trim().Trim('"').Trim("'")
        if ($Name -and -not [Environment]::GetEnvironmentVariable($Name, "Process")) {
            [Environment]::SetEnvironmentVariable($Name, $Value, "Process")
        }
    }
}

Import-DotEnv (Join-Path $WorkspaceRoot ".env")
Import-DotEnv (Join-Path (Join-Path $WorkspaceRoot "columbina_mistral") ".env")
Import-DotEnv (Join-Path $Root ".env")

function Convert-ToYamlPath {
    param([string]$PathValue)
    return ($PathValue -replace "\\", "/")
}

function Find-FirstModelFile {
    param(
        [string]$Directory,
        [string[]]$Patterns
    )
    if (-not $Directory -or -not (Test-Path $Directory)) {
        return ""
    }
    foreach ($Pattern in $Patterns) {
        $Match = Get-ChildItem -Path $Directory -Recurse -File -Filter $Pattern -ErrorAction SilentlyContinue |
            Sort-Object LastWriteTime -Descending |
            Select-Object -First 1
        if ($Match) {
            return $Match.FullName
        }
    }
    return ""
}

function Find-PreferredModelFile {
    param(
        [string]$Directory,
        [string[]]$RelativePaths,
        [string[]]$Patterns
    )
    if (-not $Directory -or -not (Test-Path $Directory)) {
        return ""
    }
    foreach ($RelativePath in $RelativePaths) {
        $Candidate = Join-Path $Directory $RelativePath
        if (Test-Path $Candidate) {
            return (Resolve-Path $Candidate).Path
        }
    }
    return Find-FirstModelFile -Directory $Directory -Patterns $Patterns
}

if (-not $ModelDir) {
    $ModelDir = $env:GPT_SOVITS_MODEL_DIR
}
if (-not $ModelDir) {
    if (Test-Path $DefaultModelDir) {
        $ModelDir = $DefaultModelDir
    }
    else {
        $ModelDir = "C:\Models"
    }
}
if (-not $GptWeights) {
    $GptWeights = $env:GPT_SOVITS_GPT_WEIGHTS
}
if (-not $SoVitsWeights) {
    $SoVitsWeights = $env:GPT_SOVITS_SOVITS_WEIGHTS
}
if (-not $GptWeights) {
    $GptWeights = Find-PreferredModelFile `
        -Directory $ModelDir `
        -RelativePaths @(
            "GPT_SoVITS\pretrained_models\s1v3.ckpt",
            "GPT_SoVITS\pretrained_models\gsv-v2final-pretrained\s1bert25hz-5kh-longer-epoch=12-step=369668.ckpt",
            "GPT_SoVITS\pretrained_models\s1bert25hz-2kh-longer-epoch=68e-step=50232.ckpt"
        ) `
        -Patterns @("*s1v3.ckpt", "*s1bert25hz*.ckpt", "*gpt*.ckpt", "*.ckpt")
}
if (-not $SoVitsWeights) {
    $SoVitsWeights = Find-PreferredModelFile `
        -Directory $ModelDir `
        -RelativePaths @(
            "GPT_SoVITS\pretrained_models\v2Pro\s2Gv2ProPlus.pth",
            "GPT_SoVITS\pretrained_models\v2Pro\s2Gv2Pro.pth",
            "GPT_SoVITS\pretrained_models\gsv-v2final-pretrained\s2G2333k.pth"
        ) `
        -Patterns @("*s2Gv2ProPlus.pth", "*s2Gv2Pro.pth", "*s2G2333k.pth", "*s2G*.pth", "*sovits*.pth")
}

$ConfigText = Get-Content $Config -Raw
if ($GptWeights) {
    $ConfigText = $ConfigText -replace "(?m)^  t2s_weights_path: .*$", "  t2s_weights_path: $(Convert-ToYamlPath $GptWeights)"
    Write-Host "Using GPT-SoVITS GPT weights: $GptWeights"
}
else {
    Write-Host "Using bundled GPT-SoVITS GPT weights. Put a .ckpt in $ModelDir or set GPT_SOVITS_GPT_WEIGHTS to override."
}
if ($SoVitsWeights) {
    $ConfigText = $ConfigText -replace "(?m)^  vits_weights_path: .*$", "  vits_weights_path: $(Convert-ToYamlPath $SoVitsWeights)"
    Write-Host "Using GPT-SoVITS SoVITS weights: $SoVitsWeights"
}
else {
    Write-Host "Using bundled GPT-SoVITS SoVITS weights. Put a .pth in $ModelDir or set GPT_SOVITS_SOVITS_WEIGHTS to override."
}
Set-Content -Path $RuntimeConfig -Value $ConfigText -Encoding UTF8

Set-Location $Repo
$env:version = "v2ProPlus"
$env:is_half = "True"
$env:CUDA_VISIBLE_DEVICES = "0"
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"
$Ffmpeg = Get-ChildItem "$env:LOCALAPPDATA\Microsoft\WinGet\Packages" -Recurse -Filter ffmpeg.exe -ErrorAction SilentlyContinue |
    Where-Object { $_.FullName -like "*full_build-shared*bin*ffmpeg.exe" } |
    Select-Object -First 1
if ($Ffmpeg) {
    $env:PATH = "$($Ffmpeg.DirectoryName);$env:PATH"
}
& $Python api_v2.py -a $HostAddress -p $Port -c "GPT_SoVITS/configs/tts_infer_columbina_runtime.yaml"
