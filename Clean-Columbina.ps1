param(
    [switch]$DryRun,
    [switch]$Force
)

$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$RootFull = [System.IO.Path]::GetFullPath($Root).TrimEnd('\')
$RootPrefix = "$RootFull\"

function Resolve-SafeChildPath {
    param([string]$RelativePath)

    $Target = Join-Path $Root $RelativePath
    $FullTarget = [System.IO.Path]::GetFullPath($Target)
    if (-not $FullTarget.StartsWith($RootPrefix, [System.StringComparison]::OrdinalIgnoreCase)) {
        throw "Refusing to touch path outside project root: $FullTarget"
    }
    return $FullTarget
}

function Remove-SafeTree {
    param([string]$RelativePath)

    $Target = Resolve-SafeChildPath -RelativePath $RelativePath
    if (-not (Test-Path -LiteralPath $Target)) {
        return
    }
    if ($DryRun) {
        Write-Host "Would remove $Target"
        return
    }
    Remove-Item -LiteralPath $Target -Recurse -Force
    Write-Host "Removed $Target"
}

function Test-SkippedCachePath {
    param([string]$FullName)

    $SkippedRoots = @(
        (Resolve-SafeChildPath -RelativePath "columbina_chat\.venv"),
        (Resolve-SafeChildPath -RelativePath "TTS\engines\gpt_sovits_v2proplus_venv"),
        (Resolve-SafeChildPath -RelativePath "TTS\engines\GPT-SoVITS")
    )
    foreach ($SkippedRoot in $SkippedRoots) {
        $SkippedPrefix = $SkippedRoot.TrimEnd('\') + '\'
        if ($FullName.StartsWith($SkippedPrefix, [System.StringComparison]::OrdinalIgnoreCase)) {
            return $true
        }
    }
    return $false
}

function Remove-ProjectPythonCaches {
    $CacheNames = @("__pycache__", ".pytest_cache", ".ruff_cache", ".mypy_cache")
    $Candidates = Get-ChildItem -LiteralPath $Root -Force -Recurse -Directory -ErrorAction SilentlyContinue |
        Where-Object {
            $CacheNames -contains $_.Name -and -not (Test-SkippedCachePath -FullName $_.FullName)
        } |
        Sort-Object { $_.FullName.Length } -Descending

    foreach ($Candidate in $Candidates) {
        $Relative = $Candidate.FullName.Substring($RootPrefix.Length)
        Remove-SafeTree -RelativePath $Relative
    }
}

function Get-ActiveVoiceChatProcesses {
    Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
        Where-Object {
            $_.ProcessId -ne $PID -and
            [string]$_.CommandLine -match "realtime_voice_chat\.py|Run-ColumbinaVoice\.ps1"
        } |
        Select-Object ProcessId, Name, CommandLine
}

Write-Host "Cleaning Columbina runtime outputs and first-party caches..."

$ActiveVoiceChatProcesses = @(Get-ActiveVoiceChatProcesses)
if ($ActiveVoiceChatProcesses.Count -gt 0 -and -not $Force) {
    Write-Warning "Voice chat appears to be running. Stop it first, or rerun with -Force."
    foreach ($Process in $ActiveVoiceChatProcesses) {
        Write-Host "Active: PID $($Process.ProcessId) $($Process.Name)"
    }
    exit 1
}

Remove-SafeTree -RelativePath "columbina_chat\outputs\realtime_voice_chat"
Remove-SafeTree -RelativePath "columbina_chat\debug_prompts"
Remove-SafeTree -RelativePath "columbina_chat\transcripts"
Remove-SafeTree -RelativePath "columbina_chat\logs"
Remove-SafeTree -RelativePath "TTS\outputs"
Remove-SafeTree -RelativePath "TTS\fine_tuning\piper_cache"
Remove-SafeTree -RelativePath "TTS\fine_tuning\piper_logs"
Remove-ProjectPythonCaches

if ($DryRun) {
    Write-Host "Dry run complete. No files were removed."
}
else {
    Write-Host "Cleanup complete."
}
