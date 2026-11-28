$ErrorActionPreference = "Stop"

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
        if ($Name) {
            [Environment]::SetEnvironmentVariable($Name, $Value, "Process")
        }
    }
}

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

function Add-Check {
    param(
        [System.Collections.Generic.List[object]]$Rows,
        [string]$Name,
        [bool]$Ok,
        [string]$Detail = ""
    )
    $Rows.Add([pscustomobject]@{
        Check = $Name
        OK = if ($Ok) { "yes" } else { "no" }
        Detail = $Detail
    })
}

function Get-ActiveVoiceChatProcesses {
    Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
        Where-Object {
            $_.ProcessId -ne $PID -and
            [string]$_.CommandLine -match "realtime_voice_chat\.py"
        } |
        Select-Object ProcessId, Name
}

$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$EnvPath = Join-Path $Root ".env"
Import-DotEnv $EnvPath

$Rows = [System.Collections.Generic.List[object]]::new()
$Project = Join-Path $Root "columbina_chat"
$Python = Join-Path $Project ".venv\Scripts\python.exe"
$TtsLauncher = Join-Path $Root "TTS\start_gpt_sovits_v2proplus_api.ps1"
$RefAudio = Join-Path $Root "TTS\voice_refs\columbina_core_10s.wav"
$DefaultGptDir = "C:\Models\GPT-SoVITS-v2pro-20250604"
$GptDir = if ($env:GPT_SOVITS_MODEL_DIR) { $env:GPT_SOVITS_MODEL_DIR } else { $DefaultGptDir }
$GptWeights = if ($env:GPT_SOVITS_GPT_WEIGHTS) { $env:GPT_SOVITS_GPT_WEIGHTS } else { Join-Path $GptDir "GPT_SoVITS\pretrained_models\s1v3.ckpt" }
$SoVitsWeights = if ($env:GPT_SOVITS_SOVITS_WEIGHTS) { $env:GPT_SOVITS_SOVITS_WEIGHTS } else { Join-Path $GptDir "GPT_SoVITS\pretrained_models\v2Pro\s2Gv2ProPlus.pth" }
$LlamaBackend = ""
if (Test-Path $Python) {
    $PreviousErrorActionPreference = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        $LlamaBackend = (& $Python -c "import llama_cpp; print(llama_cpp.llama_print_system_info().decode(errors='ignore'))" 2>&1) -join "`n"
    }
    finally {
        $ErrorActionPreference = $PreviousErrorActionPreference
    }
}
$TtsApiStatus = if (Test-Port -HostName "127.0.0.1" -Port 9880) {
    "running on 127.0.0.1:9880"
}
else {
    "not running; Run-ColumbinaVoice.ps1 starts and stops it"
}
$VoiceProcesses = @(Get-ActiveVoiceChatProcesses)
$CloudResponderKey = if ($env:GROK_API_KEY) { $env:GROK_API_KEY } elseif ($env:GROQ_RESPONDER_API_KEY) { $env:GROQ_RESPONDER_API_KEY } else { $env:GROQ_API_KEY }
$CloudStitcherKey = if ($env:GROK_API_KEY2) { $env:GROK_API_KEY2 } elseif ($env:GROQ_STITCHER_API_KEY) { $env:GROQ_STITCHER_API_KEY } else { $env:GROQ_API_KEY2 }
$CloudProvider = if ($CloudResponderKey -like "xai-*") { "xAI" } elseif ($CloudResponderKey -like "gsk_*") { "Groq" } else { "unknown" }
$CloudModel = if ($CloudProvider -eq "xAI") {
    $env:GROK_MODEL
}
elseif ($env:CLOUD_RESPONDER_MODEL) {
    $env:CLOUD_RESPONDER_MODEL
}
elseif ($env:GROQ_RESPONDER_MODEL) {
    $env:GROQ_RESPONDER_MODEL
}
else {
    $env:GROQ_MODEL
}
$QuestCanon = Join-Path $Root "columbina_chat\data\canon\yatta_columbina_dialogue.jsonl"
$VoiceProcessDetail = if ($VoiceProcesses.Count -eq 0) {
    "none running"
}
elseif ($VoiceProcesses.Count -eq 1) {
    "one running: PID $($VoiceProcesses[0].ProcessId)"
}
else {
    "$($VoiceProcesses.Count) running; use Stop-ColumbinaServers.ps1 -IncludeVoiceChat"
}

Add-Check $Rows "root .env" (Test-Path $EnvPath) ".env values are loaded without printing secrets"
Add-Check $Rows "chat venv" (Test-Path $Python) $Python
Add-Check $Rows "llama backend CUDA" ($LlamaBackend -match "CUDA") "llama-cpp-python should use CUDA, not Vulkan/CPU"
Add-Check $Rows "chat model" ($env:COLUMBINA_MODEL_PATH -and (Test-Path $env:COLUMBINA_MODEL_PATH)) ($env:COLUMBINA_MODEL_PATH)
Add-Check $Rows "quest canon index source" (Test-Path $QuestCanon) $QuestCanon
if ($env:COLUMBINA_LORA_PATH) {
    Add-Check $Rows "Columbina LoRA adapter" (Test-Path $env:COLUMBINA_LORA_PATH) $env:COLUMBINA_LORA_PATH
}
Add-Check $Rows "GPT-SoVITS launcher" (Test-Path $TtsLauncher) $TtsLauncher
Add-Check $Rows "GPT-SoVITS model folder" (Test-Path $GptDir) $GptDir
Add-Check $Rows "GPT weights" (Test-Path $GptWeights) $GptWeights
Add-Check $Rows "SoVITS weights" (Test-Path $SoVitsWeights) $SoVitsWeights
Add-Check $Rows "reference voice" (Test-Path $RefAudio) $RefAudio
Add-Check $Rows "TTS stable seed" ($env:GPT_SOVITS_SEED -and $env:GPT_SOVITS_SEED -ne "-1") "seed=$($env:GPT_SOVITS_SEED); -1 enables variable prosody"
Add-Check $Rows "TTS natural speed" ($env:GPT_SOVITS_SPEED_FACTOR -eq "1.0") "speed=$($env:GPT_SOVITS_SPEED_FACTOR)"
Add-Check $Rows "TTS PCM transport" ($env:GPT_SOVITS_MEDIA_TYPE -eq "raw") "media_type=$($env:GPT_SOVITS_MEDIA_TYPE)"
Add-Check $Rows "Firecrawl key present" ([bool]$env:FIRECRAWL_API_KEY) "value hidden"
Add-Check $Rows "cloud responder key" ([bool]$CloudResponderKey) "provider=$CloudProvider; value hidden"
Add-Check $Rows "cloud stitcher key (legacy optional)" $true ($(if ($CloudStitcherKey) { "present" } else { "not needed by quality-cloud" }))
Add-Check $Rows "cloud model" ([bool]$CloudModel) "$CloudProvider model=$CloudModel"
Add-Check $Rows "response framework" ($env:RESPONSE_FRAMEWORK -eq "quality-cloud") "framework=$($env:RESPONSE_FRAMEWORK)"
Add-Check $Rows "TTS delivery" ($env:TTS_DELIVERY -eq "quality") "delivery=$($env:TTS_DELIVERY)"
Add-Check $Rows "Windows playback recovery" $true "default launcher backend=waveout; WAV fallback remains available"
Add-Check $Rows "GPT-SoVITS API port" $true $TtsApiStatus
Add-Check $Rows "voice chat process count" ($VoiceProcesses.Count -le 1) $VoiceProcessDetail

$Rows | Format-Table -AutoSize
