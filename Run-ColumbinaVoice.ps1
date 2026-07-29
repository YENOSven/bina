param(
    [ValidateSet("realtime", "balanced", "fast", "quality")]
    [string]$Profile = "realtime",
    [string]$ModelProfile = "",
    [string]$InputDevice = "9",
    [string]$OutputDevice = "",
    [int]$SampleRate = 48000,
    [string]$WhisperModel = "base.en",
    [ValidateSet("quality", "balanced", "fast")]
    [string]$GptSoVitsMode = "quality",
    [ValidateSet("auto", "after-llm", "stream")]
    [string]$TtsSchedule = "auto",
    [ValidateSet("quality", "low-latency")]
    [string]$TtsDelivery = "quality",
    [ValidateSet("auto", "wav", "sounddevice", "waveout")]
    [string]$PlaybackEngine = "auto",
    [int]$GptSoVitsStreamingMode = 1,
    [int]$GptSoVitsOverlapLength = 8,
    [int]$GptSoVitsMinChunkLength = 36,
    [double]$GptSoVitsFragmentInterval = 0.3,
    [double]$GptSoVitsSpeedFactor = 1.0,
    [int]$GptSoVitsSeed = 1234,
    [ValidateSet("", "quality-cloud", "routed", "local", "parallel-stitch")]
    [string]$ResponseFramework = "",
    [double]$CloudDialogueTimeoutSeconds = 3.0,
    [double]$ParallelCloudWaitSeconds = 1.8,
    [int]$CloudReasoningMaxTokens = 96,
    [int]$CloudResearchMaxTokens = 192,
    [double]$CloudResearchTimeoutSeconds = 5.0,
    [ValidateSet("auto", "perplexity", "off")]
    [string]$WebGroundingProvider = "off",
    [double]$WebLoreTimeoutSeconds = 3.0,
    [string]$GeminiCheckerModel = "gemini-2.5-flash-lite",
    [double]$GeminiCheckerTimeoutSeconds = 0.8,
    [string]$PerplexityModel = "sonar",
    [int]$PerplexitySearchLimit = 3,
    [ValidateSet("", "deterministic", "cloud")]
    [string]$StitcherMode = "",
    [string]$GroqResponderModel = "openai/gpt-oss-120b",
    [string]$GroqStitcherModel = "qwen/qwen3.6-27b",
    [double]$CloudStitcherTimeoutSeconds = 2.5,
    [int]$QwenVoiceMaxTokens = 96,
    [double]$QwenVoiceTemperature = 0.70,
    [double]$QwenVoiceTopP = 0.80,
    [int]$TtsMaxChars = 320,
    [int]$TtsMaxSentences = 4,
    [int]$MaxNewTokens = 144,
    [double]$LlmTemperature = 0.72,
    [int]$MaxResponseChunks = 4,
    [int]$LookaheadFirstChars = 72,
    [int]$LookaheadNextChars = 220,
    [double]$LookaheadMaxWait = 0.20,
    [double]$AudioCrossfadeMs = 16.0,
    [double]$AudioJitterBufferMs = 240.0,
    [double]$VolumeGainDb = 7.0,
    [int]$SilenceMs = 350,
    [double]$MaxRecordSeconds = 5.0,
    [switch]$NoTimings,
    [switch]$KeepServers,
    [switch]$Force,
    [switch]$Reset
)

$ErrorActionPreference = "Stop"

function Test-Port {
    param([string]$HostName, [int]$Port)
    $Client = New-Object Net.Sockets.TcpClient
    try {
        $Async = $Client.BeginConnect($HostName, $Port, $null, $null)
        $Ready = $Async.AsyncWaitHandle.WaitOne(1000)
        if ($Ready) {
            $Client.EndConnect($Async)
        }
        return [bool]$Ready
    }
    catch {
        return $false
    }
    finally {
        $Client.Close()
    }
}

function Get-ListeningProcessId {
    param([int]$Port)
    $Connection = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue |
        Select-Object -First 1
    if ($Connection) {
        return [int]$Connection.OwningProcess
    }
    return 0
}

function Test-ColumbinaTtsProcess {
    param([int]$ProcessId)
    if (-not $ProcessId) {
        return $false
    }
    $ProcessInfo = Get-CimInstance Win32_Process -Filter "ProcessId = $ProcessId" -ErrorAction SilentlyContinue
    if (-not $ProcessInfo) {
        return $false
    }
    $CommandLine = [string]$ProcessInfo.CommandLine
    return (
        $CommandLine -match "api_v2\.py" -and
        ($CommandLine -match "GPT-SoVITS" -or $CommandLine -match "tts_infer_columbina")
    )
}

function Get-ActiveVoiceChatProcesses {
    Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
        Where-Object {
            $_.ProcessId -ne $PID -and
            [string]$_.CommandLine -match "realtime_voice_chat\.py"
        } |
        Select-Object ProcessId, Name, CommandLine
}

function Stop-ActiveVoiceChatProcesses {
    $Processes = @(Get-ActiveVoiceChatProcesses)
    foreach ($Process in $Processes) {
        Write-Host "Stopping existing Columbina voice chat PID $($Process.ProcessId) ($($Process.Name))..."
        Stop-Process -Id $Process.ProcessId -Force -ErrorAction SilentlyContinue
    }
}

function Stop-ColumbinaTtsServer {
    param([int]$Port)
    $ProcessId = Get-ListeningProcessId -Port $Port
    if (-not $ProcessId) {
        return
    }
    if (-not (Test-ColumbinaTtsProcess -ProcessId $ProcessId)) {
        Write-Warning "Port $Port is in use by PID $ProcessId, but it does not look like Columbina GPT-SoVITS. Leaving it running."
        return
    }
    Write-Host "Stopping Columbina GPT-SoVITS server on 127.0.0.1:$Port (PID $ProcessId)..."
    Stop-Process -Id $ProcessId -Force -ErrorAction SilentlyContinue
    for ($Index = 0; $Index -lt 50; $Index++) {
        if (-not (Test-Port -HostName "127.0.0.1" -Port $Port)) {
            return
        }
        Start-Sleep -Milliseconds 100
    }
    throw "GPT-SoVITS PID $ProcessId stopped, but port $Port did not close within 5 seconds."
}

$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$Project = Join-Path $Root "columbina_chat"
$Python = Join-Path $Project ".venv\Scripts\python.exe"
$TtsLauncher = Join-Path $Root "Start-ColumbinaTTS.ps1"
$StopLauncher = Join-Path $Root "Stop-ColumbinaServers.ps1"
$TtsPort = 9880
$StartedTtsServer = $false

if (-not (Test-Path $Python)) {
    throw "Missing Python venv: $Python"
}

switch ($Profile) {
    "realtime" {
        if (-not $PSBoundParameters.ContainsKey("WhisperModel")) { $WhisperModel = "base.en" }
        if (-not $PSBoundParameters.ContainsKey("GptSoVitsMode")) { $GptSoVitsMode = "quality" }
        # low-latency lets TTS start synthesizing/playing as soon as the first
        # clause of text is ready instead of waiting for the full LLM reply to
        # finish generating -- the single biggest time-to-first-audio lever
        # (see realtime_voice_chat.py's _should_stream_tts). Previously left
        # at the "quality" default because a failed live-PCM preflight used to
        # silently downgrade the whole session to a less reliable playback
        # engine (winsound) on any failure; that fallback now only disables
        # live streaming itself and leaves normal playback on the reliable
        # waveout engine, so it's safe to default on here.
        if (-not $PSBoundParameters.ContainsKey("TtsDelivery")) { $TtsDelivery = "low-latency" }
        if (-not $PSBoundParameters.ContainsKey("TtsSchedule")) { $TtsSchedule = "auto" }
        if (-not $PSBoundParameters.ContainsKey("PlaybackEngine")) { $PlaybackEngine = "waveout" }
        if (-not $PSBoundParameters.ContainsKey("GptSoVitsStreamingMode")) { $GptSoVitsStreamingMode = 1 }
        if (-not $PSBoundParameters.ContainsKey("GptSoVitsOverlapLength")) { $GptSoVitsOverlapLength = 8 }
        if (-not $PSBoundParameters.ContainsKey("GptSoVitsMinChunkLength")) { $GptSoVitsMinChunkLength = 48 }
        if (-not $PSBoundParameters.ContainsKey("TtsMaxChars")) { $TtsMaxChars = 320 }
        if (-not $PSBoundParameters.ContainsKey("TtsMaxSentences")) { $TtsMaxSentences = 4 }
        if (-not $PSBoundParameters.ContainsKey("MaxNewTokens")) { $MaxNewTokens = 144 }
        if (-not $PSBoundParameters.ContainsKey("MaxResponseChunks")) { $MaxResponseChunks = 4 }
        if (-not $PSBoundParameters.ContainsKey("LookaheadFirstChars")) { $LookaheadFirstChars = 48 }
        if (-not $PSBoundParameters.ContainsKey("LookaheadMaxWait")) { $LookaheadMaxWait = 0.20 }
        # Trimmed from 120ms/350ms 2026-07-28 as part of a latency pass.
        # Both are fixed per-turn costs paid regardless of model/TTS speed --
        # AudioJitterBufferMs delays the first byte ever written to the
        # output device; SilenceMs is how long you must pause before
        # end-of-speech is declared. Kept conservative (not pushed to the
        # floor) since neither has been tested by ear for underrun/crackle
        # (jitter) or clipped trailing words (silence) at more aggressive
        # values -- revert toward 120.0/350 first if either shows up.
        if (-not $PSBoundParameters.ContainsKey("AudioJitterBufferMs")) { $AudioJitterBufferMs = 80.0 }
        if (-not $PSBoundParameters.ContainsKey("SilenceMs")) { $SilenceMs = 280 }
    }
    "fast" {
        if (-not $PSBoundParameters.ContainsKey("WhisperModel")) { $WhisperModel = "tiny.en" }
        if (-not $PSBoundParameters.ContainsKey("GptSoVitsMode")) { $GptSoVitsMode = "balanced" }
        if (-not $PSBoundParameters.ContainsKey("TtsSchedule")) { $TtsSchedule = "auto" }
        if (-not $PSBoundParameters.ContainsKey("GptSoVitsStreamingMode")) { $GptSoVitsStreamingMode = 1 }
        if (-not $PSBoundParameters.ContainsKey("TtsMaxChars")) { $TtsMaxChars = 240 }
        if (-not $PSBoundParameters.ContainsKey("TtsMaxSentences")) { $TtsMaxSentences = 3 }
        if (-not $PSBoundParameters.ContainsKey("MaxNewTokens")) { $MaxNewTokens = 48 }
        if (-not $PSBoundParameters.ContainsKey("MaxResponseChunks")) { $MaxResponseChunks = 2 }
        if (-not $PSBoundParameters.ContainsKey("AudioJitterBufferMs")) { $AudioJitterBufferMs = 120.0 }
    }
    "quality" {
        if (-not $PSBoundParameters.ContainsKey("WhisperModel")) { $WhisperModel = "base.en" }
        if (-not $PSBoundParameters.ContainsKey("GptSoVitsMode")) { $GptSoVitsMode = "quality" }
        if (-not $PSBoundParameters.ContainsKey("TtsSchedule")) { $TtsSchedule = "after-llm" }
        if (-not $PSBoundParameters.ContainsKey("GptSoVitsStreamingMode")) { $GptSoVitsStreamingMode = 0 }
        if (-not $PSBoundParameters.ContainsKey("TtsMaxChars")) { $TtsMaxChars = 420 }
        if (-not $PSBoundParameters.ContainsKey("TtsMaxSentences")) { $TtsMaxSentences = 5 }
        if (-not $PSBoundParameters.ContainsKey("MaxNewTokens")) { $MaxNewTokens = 160 }
        if (-not $PSBoundParameters.ContainsKey("MaxResponseChunks")) { $MaxResponseChunks = 6 }
        if (-not $PSBoundParameters.ContainsKey("AudioJitterBufferMs")) { $AudioJitterBufferMs = 260.0 }
    }
    "balanced" {
        if (-not $PSBoundParameters.ContainsKey("WhisperModel")) { $WhisperModel = "base.en" }
        if (-not $PSBoundParameters.ContainsKey("GptSoVitsMode")) { $GptSoVitsMode = "quality" }
        if (-not $PSBoundParameters.ContainsKey("TtsSchedule")) { $TtsSchedule = "auto" }
        if (-not $PSBoundParameters.ContainsKey("GptSoVitsStreamingMode")) { $GptSoVitsStreamingMode = 1 }
        if (-not $PSBoundParameters.ContainsKey("TtsMaxChars")) { $TtsMaxChars = 320 }
        if (-not $PSBoundParameters.ContainsKey("TtsMaxSentences")) { $TtsMaxSentences = 4 }
        if (-not $PSBoundParameters.ContainsKey("MaxNewTokens")) { $MaxNewTokens = 64 }
        if (-not $PSBoundParameters.ContainsKey("MaxResponseChunks")) { $MaxResponseChunks = 4 }
        if (-not $PSBoundParameters.ContainsKey("AudioJitterBufferMs")) { $AudioJitterBufferMs = 240.0 }
    }
}

if (
    $Profile -eq "realtime" -and
    $PlaybackEngine -in @("auto", "wav") -and
    -not $PSBoundParameters.ContainsKey("GptSoVitsStreamingMode")
) {
    $GptSoVitsStreamingMode = 1
}

if ($Reset) {
    & $StopLauncher -TtsPort $TtsPort -IncludeVoiceChat
}

$ActiveVoiceChatProcesses = @(Get-ActiveVoiceChatProcesses)
if ($ActiveVoiceChatProcesses.Count -gt 0 -and -not $Force) {
    Write-Warning "A Columbina voice chat process is already running. Close it first, or rerun with -Force."
    foreach ($Process in $ActiveVoiceChatProcesses) {
        Write-Host "Active: PID $($Process.ProcessId) $($Process.Name)"
    }
    exit 1
}

if (-not (Test-Port -HostName "127.0.0.1" -Port $TtsPort)) {
    if (-not (Test-Path $TtsLauncher)) {
        throw "Missing GPT-SoVITS launcher: $TtsLauncher"
    }
    Write-Host "Starting Columbina GPT-SoVITS server on 127.0.0.1:$TtsPort..."
    Start-Process `
        -FilePath "powershell.exe" `
        -ArgumentList @("-NoProfile", "-ExecutionPolicy", "Bypass", "-File", $TtsLauncher, "-Port", "$TtsPort", "-HostAddress", "127.0.0.1") `
        -WorkingDirectory $Root `
        -WindowStyle Hidden | Out-Null
    $StartedTtsServer = $true
    $Ready = $false
    for ($Index = 0; $Index -lt 480; $Index++) {
        if (Test-Port -HostName "127.0.0.1" -Port $TtsPort) {
            $Ready = $true
            break
        }
        Start-Sleep -Milliseconds 250
    }
    if (-not $Ready) {
        throw "GPT-SoVITS did not open 127.0.0.1:$TtsPort within 120 seconds."
    }
}

$FrameworkLabel = if ($ResponseFramework -and $ResponseFramework.Trim()) { $ResponseFramework } else { "(from .env)" }
$StitcherLabel = if ($StitcherMode -and $StitcherMode.Trim()) { $StitcherMode } else { "(from .env)" }
Write-Host "Using profile '$Profile' with Whisper=$WhisperModel, GPT-SoVITS=$GptSoVitsMode, delivery=$TtsDelivery, schedule=$TtsSchedule, streaming_mode=$GptSoVitsStreamingMode, framework=$FrameworkLabel, stitcher=$StitcherLabel, web=$WebGroundingProvider, cloud_dialogue=$GroqResponderModel."

$ChatArgs = @(
    "examples\realtime_voice_chat.py",
    "--input-device", $InputDevice,
    "--sample-rate", "$SampleRate",
    "--whisper-model", $WhisperModel,
    "--silence-ms", "$SilenceMs",
    "--max-record-seconds", "$MaxRecordSeconds",
    "--tts-engine", "gpt-sovits",
    "--tts-delivery", $TtsDelivery,
    "--tts-schedule", $TtsSchedule,
    "--playback-engine", $PlaybackEngine,
    "--wait-for-playback",
    "--gpt-sovits-mode", $GptSoVitsMode,
    "--gpt-sovits-streaming-mode", "$GptSoVitsStreamingMode",
    "--gpt-sovits-overlap-length", "$GptSoVitsOverlapLength",
    "--gpt-sovits-min-chunk-length", "$GptSoVitsMinChunkLength",
    "--gpt-sovits-fragment-interval", "$GptSoVitsFragmentInterval",
    "--gpt-sovits-speed-factor", "$GptSoVitsSpeedFactor",
    "--gpt-sovits-seed", "$GptSoVitsSeed",
    "--cloud-dialogue-timeout-seconds", "$CloudDialogueTimeoutSeconds",
    "--parallel-cloud-wait-seconds", "$ParallelCloudWaitSeconds",
    "--cloud-reasoning-max-tokens", "$CloudReasoningMaxTokens",
    "--cloud-research-max-tokens", "$CloudResearchMaxTokens",
    "--cloud-research-timeout-seconds", "$CloudResearchTimeoutSeconds",
    "--web-grounding-provider", $WebGroundingProvider,
    "--web-lore-timeout-seconds", "$WebLoreTimeoutSeconds",
    "--gemini-checker-model", $GeminiCheckerModel,
    "--gemini-checker-timeout-seconds", "$GeminiCheckerTimeoutSeconds",
    "--perplexity-model", $PerplexityModel,
    "--perplexity-search-limit", "$PerplexitySearchLimit",
    "--groq-responder-model", $GroqResponderModel,
    "--groq-stitcher-model", $GroqStitcherModel,
    "--cloud-stitcher-timeout-seconds", "$CloudStitcherTimeoutSeconds",
    "--qwen-voice-max-tokens", "$QwenVoiceMaxTokens",
    "--qwen-voice-temperature", "$QwenVoiceTemperature",
    "--qwen-voice-top-p", "$QwenVoiceTopP",
    "--tts-max-chars", "$TtsMaxChars",
    "--tts-max-sentences", "$TtsMaxSentences",
    "--max-new-tokens", "$MaxNewTokens",
    "--llm-temperature", "$LlmTemperature",
    "--max-response-chunks", "$MaxResponseChunks",
    "--lookahead-first-chars", "$LookaheadFirstChars",
    "--lookahead-next-chars", "$LookaheadNextChars",
    "--lookahead-max-wait", "$LookaheadMaxWait",
    "--gpt-sovits-volume-gain-db", "$VolumeGainDb",
    "--audio-crossfade-ms", "$AudioCrossfadeMs",
    "--audio-jitter-buffer-ms", "$AudioJitterBufferMs"
)

if ($OutputDevice -and $OutputDevice.Trim()) {
    $ChatArgs += @("--output-device", $OutputDevice)
}

if ($ModelProfile -and $ModelProfile.Trim()) {
    $ChatArgs += @("--model-profile", $ModelProfile)
}

if ($ResponseFramework -and $ResponseFramework.Trim()) {
    $ChatArgs += @("--response-framework", $ResponseFramework)
}

if ($StitcherMode -and $StitcherMode.Trim()) {
    $ChatArgs += @("--stitcher-mode", $StitcherMode)
}

if (-not $NoTimings) {
    $ChatArgs += "--show-timings"
}

$ChatExitCode = 0
try {
    Set-Location $Project
    & $Python @ChatArgs
    $ChatExitCode = $LASTEXITCODE
}
finally {
    Set-Location $Root
    if (-not $KeepServers) {
        & $StopLauncher -TtsPort $TtsPort
    }
    elseif ($StartedTtsServer) {
        Write-Host "Keeping GPT-SoVITS server running because -KeepServers was used."
    }
}

if ($ChatExitCode -ne 0) {
    exit $ChatExitCode
}
