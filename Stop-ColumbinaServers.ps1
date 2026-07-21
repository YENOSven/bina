param(
    [int]$TtsPort = 9880,
    [switch]$IncludeVoiceChat
)

$ErrorActionPreference = "Stop"

function Get-ListeningProcessId {
    param([int]$Port)
    $Connection = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue |
        Select-Object -First 1
    if ($Connection) {
        return [int]$Connection.OwningProcess
    }
    return 0
}

function Get-ProcessSnapshot {
    @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue)
}

function Test-ColumbinaTtsCommandLine {
    param([string]$CommandLine)
    if (-not $CommandLine) {
        return $false
    }
    $IsApi = $CommandLine -match "api_v2\.py" -and (
        $CommandLine -match "GPT-SoVITS" -or
        $CommandLine -match "tts_infer_columbina" -or
        $CommandLine -match "columbina_runtime"
    )
    $IsLauncher = $CommandLine -match (
        "(?:Start-ColumbinaTTS|start_gpt_sovits_v2proplus_api)\.ps1"
    )
    return $IsApi -or $IsLauncher
}

function Get-DescendantProcessIds {
    param(
        [int[]]$RootIds,
        [object[]]$Snapshot
    )
    $Children = @{}
    foreach ($Process in $Snapshot) {
        $ParentId = [int]$Process.ParentProcessId
        if (-not $Children.ContainsKey($ParentId)) {
            $Children[$ParentId] = [System.Collections.Generic.List[int]]::new()
        }
        $Children[$ParentId].Add([int]$Process.ProcessId)
    }
    $Depth = @{}
    $Queue = [System.Collections.Generic.Queue[object]]::new()
    foreach ($RootId in $RootIds) {
        if ($RootId -and $RootId -ne $PID) {
            $Queue.Enqueue(@([int]$RootId, 0))
        }
    }
    while ($Queue.Count -gt 0) {
        $Item = $Queue.Dequeue()
        $ProcessId = [int]$Item[0]
        $ProcessDepth = [int]$Item[1]
        if ($Depth.ContainsKey($ProcessId) -and $Depth[$ProcessId] -ge $ProcessDepth) {
            continue
        }
        $Depth[$ProcessId] = $ProcessDepth
        if ($Children.ContainsKey($ProcessId)) {
            foreach ($ChildId in $Children[$ProcessId]) {
                $Queue.Enqueue(@([int]$ChildId, $ProcessDepth + 1))
            }
        }
    }
    @($Depth.GetEnumerator() | Sort-Object Value -Descending | ForEach-Object { [int]$_.Key })
}

function Stop-ColumbinaProcessTrees {
    param(
        [object[]]$Roots,
        [object[]]$Snapshot,
        [string]$Label
    )
    $RootIds = @($Roots | ForEach-Object { [int]$_.ProcessId } | Sort-Object -Unique)
    if ($RootIds.Count -eq 0) {
        return 0
    }
    $Ids = @(Get-DescendantProcessIds -RootIds $RootIds -Snapshot $Snapshot)
    foreach ($ProcessId in $Ids) {
        $Info = $Snapshot | Where-Object { [int]$_.ProcessId -eq $ProcessId } | Select-Object -First 1
        $Name = if ($Info) { [string]$Info.Name } else { "process" }
        Write-Host "Stopping $Label PID $ProcessId ($Name)..."
        Stop-Process -Id $ProcessId -Force -ErrorAction SilentlyContinue
    }
    return $Ids.Count
}

$Snapshot = Get-ProcessSnapshot
$Stopped = 0

if ($IncludeVoiceChat) {
    $VoiceRoots = @($Snapshot | Where-Object {
        $_.ProcessId -ne $PID -and [string]$_.CommandLine -match "realtime_voice_chat\.py"
    })
    $Stopped += Stop-ColumbinaProcessTrees -Roots $VoiceRoots -Snapshot $Snapshot -Label "Columbina voice chat"
    if ($VoiceRoots.Count -eq 0) {
        Write-Host "No Columbina voice chat processes are running."
    }
}

$TtsRoots = @($Snapshot | Where-Object {
    $_.ProcessId -ne $PID -and (Test-ColumbinaTtsCommandLine -CommandLine ([string]$_.CommandLine))
})
$PortOwner = Get-ListeningProcessId -Port $TtsPort
if ($PortOwner -and -not ($TtsRoots | Where-Object { [int]$_.ProcessId -eq $PortOwner })) {
    $Owner = $Snapshot | Where-Object { [int]$_.ProcessId -eq $PortOwner } | Select-Object -First 1
    if (-not $Owner -or -not (Test-ColumbinaTtsCommandLine -CommandLine ([string]$Owner.CommandLine))) {
        Write-Warning "Port $TtsPort is used by non-Columbina PID $PortOwner; it will not be stopped."
    }
}
$Stopped += Stop-ColumbinaProcessTrees -Roots $TtsRoots -Snapshot $Snapshot -Label "Columbina GPT-SoVITS"

for ($Index = 0; $Index -lt 50; $Index++) {
    $RemainingTts = @(Get-ProcessSnapshot | Where-Object {
        $_.ProcessId -ne $PID -and (Test-ColumbinaTtsCommandLine -CommandLine ([string]$_.CommandLine))
    })
    if ($RemainingTts.Count -eq 0) {
        break
    }
    Start-Sleep -Milliseconds 100
}

$RemainingTts = @(Get-ProcessSnapshot | Where-Object {
    $_.ProcessId -ne $PID -and (Test-ColumbinaTtsCommandLine -CommandLine ([string]$_.CommandLine))
})
if ($RemainingTts.Count -gt 0) {
    $Ids = ($RemainingTts | ForEach-Object { $_.ProcessId }) -join ", "
    throw "Columbina GPT-SoVITS processes did not stop cleanly: $Ids"
}

$RemainingPortOwner = Get-ListeningProcessId -Port $TtsPort
if ($RemainingPortOwner -and $RemainingPortOwner -eq $PortOwner) {
    throw "Columbina GPT-SoVITS stopped, but port $TtsPort is still held by PID $RemainingPortOwner."
}

if ($Stopped -eq 0 -and -not $RemainingPortOwner) {
    Write-Host "No Columbina GPT-SoVITS server is running on 127.0.0.1:$TtsPort."
}
