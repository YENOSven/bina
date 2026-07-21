param(
    [string]$ExpName = "columbina_v3clean",
    [int]$SovitsEpochs = 5,
    [int]$GptEpochs = 8,
    [int]$SovitsBatchSize = 1,
    [int]$GptBatchSize = 2,
    [double]$VolumeGainDb = 7.0,
    [string]$ListPath = "",
    [string]$WavDir = "",
    [switch]$Foreground,
    [switch]$SkipPreprocess,
    [switch]$NoTrainSovits,
    [switch]$NoTrainGpt,
    [switch]$NoApplyEnv,
    [switch]$NoStopApi,
    [switch]$DryRun
)

$ErrorActionPreference = "Stop"

$TtsRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$WorkspaceRoot = Split-Path -Parent $TtsRoot
$Python = Join-Path $TtsRoot "engines\gpt_sovits_v2proplus_venv\Scripts\python.exe"
$Runner = Join-Path $TtsRoot "gpt_sovits_finetune_columbina.py"
$V3DataDir = Join-Path $TtsRoot "fine_tuning\gpt_sovits_clean_v3"
$LogDir = Join-Path $V3DataDir "logs"
$Timestamp = Get-Date -Format "yyyyMMdd_HHmmss"
$Log = Join-Path $LogDir "gpt_sovits_finetune_$Timestamp.log"
$RunnerScript = Join-Path $LogDir "run_gpt_sovits_finetune_$Timestamp.ps1"

if (-not (Test-Path $Python)) {
    throw "Missing GPT-SoVITS Python environment: $Python"
}
if (-not (Test-Path $Runner)) {
    throw "Missing fine-tune runner: $Runner"
}
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null

if (-not $ListPath) {
    $ListPath = Join-Path $V3DataDir "columbina_v3_clean.list"
}
if (-not $WavDir) {
    $WavDir = Join-Path $V3DataDir "wavs"
}
if (-not (Test-Path -LiteralPath $ListPath)) {
    throw "Missing fine-tuning list: $ListPath"
}
if (-not (Test-Path -LiteralPath $WavDir)) {
    throw "Missing fine-tuning audio directory: $WavDir"
}

if (-not $NoStopApi) {
    $ApiProcesses = Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -and $_.CommandLine.Contains("api_v2.py") -and $_.CommandLine.Contains("9880") }
    foreach ($ApiProcess in $ApiProcesses) {
        Write-Host "Stopping GPT-SoVITS API process $($ApiProcess.ProcessId) to free GPU memory for training."
        Stop-Process -Id $ApiProcess.ProcessId -Force -ErrorAction SilentlyContinue
    }

    $Connections = Get-NetTCPConnection -LocalPort 9880 -ErrorAction SilentlyContinue |
        Where-Object { $_.OwningProcess -and $_.State -eq "Listen" }
    foreach ($Connection in $Connections) {
        $Process = Get-Process -Id $Connection.OwningProcess -ErrorAction SilentlyContinue
        if ($Process -and $Process.Path -and (
            $Process.Path.Contains("gpt_sovits_v2proplus_venv") -or
            $Process.Path.Contains("uv\python")
        )) {
            Write-Host "Stopping GPT-SoVITS API process $($Process.Id) to free GPU memory for training."
            Stop-Process -Id $Process.Id -Force
        }
    }
}

$ArgsList = @(
    $Runner,
    "--exp-name", $ExpName,
    "--sovits-epochs", "$SovitsEpochs",
    "--gpt-epochs", "$GptEpochs",
    "--sovits-batch-size", "$SovitsBatchSize",
    "--gpt-batch-size", "$GptBatchSize",
    "--volume-gain-db", "$VolumeGainDb"
)
if ($SkipPreprocess) { $ArgsList += "--skip-preprocess" }
if ($NoTrainSovits) { $ArgsList += "--no-train-sovits" }
if ($NoTrainGpt) { $ArgsList += "--no-train-gpt" }
if ($NoApplyEnv) { $ArgsList += "--no-apply-env" }
if ($DryRun) { $ArgsList += "--dry-run" }
$ArgsList += @("--list-path", $ListPath)
$ArgsList += @("--wav-dir", $WavDir)

if ($Foreground) {
    Write-Host "Running Columbina GPT-SoVITS fine-tune in foreground..."
    Write-Host "Log: $Log"
    Push-Location $WorkspaceRoot
    try {
        & $Python @ArgsList 2>&1 | Tee-Object -FilePath $Log
        exit $LASTEXITCODE
    }
    finally {
        Pop-Location
    }
}

function Join-QuotedArgumentList {
    param([string[]]$Values)
    return ($Values | ForEach-Object {
        '"' + ($_ -replace '"', '\"') + '"'
    }) -join " "
}

Write-Host "Starting Columbina GPT-SoVITS fine-tune in background..."
Write-Host "Log: $Log"
$ArgumentLine = Join-QuotedArgumentList $ArgsList
$RunnerText = @"
`$ErrorActionPreference = "Continue"
Set-Location "$WorkspaceRoot"
& "$Python" $ArgumentLine *>&1 | Tee-Object -FilePath "$Log"
exit `$LASTEXITCODE
"@
Set-Content -Path $RunnerScript -Value $RunnerText -Encoding UTF8

$Process = Start-Process `
    -FilePath "powershell.exe" `
    -ArgumentList "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", $RunnerScript `
    -WorkingDirectory $WorkspaceRoot `
    -WindowStyle Hidden `
    -PassThru

Write-Host "Training PID: $($Process.Id)"
Write-Host "Watch progress:"
Write-Host "Get-Content -Wait `"$Log`""
