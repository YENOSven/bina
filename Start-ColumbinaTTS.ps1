param(
    [int]$Port = 9880,
    [string]$HostAddress = "127.0.0.1",
    [string]$ModelDir = "",
    [string]$GptWeights = "",
    [string]$SoVitsWeights = ""
)

$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$Launcher = Join-Path $Root "TTS\start_gpt_sovits_v2proplus_api.ps1"

if (-not (Test-Path $Launcher)) {
    throw "Missing GPT-SoVITS launcher: $Launcher"
}

& $Launcher `
    -Port $Port `
    -HostAddress $HostAddress `
    -ModelDir $ModelDir `
    -GptWeights $GptWeights `
    -SoVitsWeights $SoVitsWeights
