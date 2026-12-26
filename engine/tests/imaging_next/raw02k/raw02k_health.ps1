# Read the local device event log before signing the sealed K batch.
[CmdletBinding()]
param([Parameter(Mandatory)][string]$Batch)
$ErrorActionPreference = 'Stop'
$start = (Get-Item -LiteralPath (Join-Path $Batch 'preflight.json')).CreationTime
$finish = Get-Item -LiteralPath (Join-Path $Batch 'completed.json')
$end = $finish.LastWriteTime
if ($end -lt $start) { throw 'Invalid receipt interval' }
try {
    $resets = @(Get-WinEvent -FilterHashtable @{LogName='System'; StartTime=$start; EndTime=$end; Id=4101} -ErrorAction Stop).Count
} catch {
    if ($_.FullyQualifiedErrorId -notmatch '^NoMatchingEventsFound,') { throw }
    $resets = 0
}
$data = Get-Content -LiteralPath $finish.FullName -Raw | ConvertFrom-Json
$labels = @($data.rows.PSObject.Properties.Name)
if ($labels.Count -eq 0) { throw 'Empty batch' }
$loss = 0
foreach ($id in $labels) {
    if ($id -notmatch '^[a-zA-Z0-9_-]+$') { throw 'Bad label' }
    $record = Get-Content -LiteralPath (Join-Path $Batch "$id/run.json") -Raw | ConvertFrom-Json
    if ($record.label -cne $id -or $record.status -ne 'ok' -or $record.host_exit -ne 0) {
        throw 'Invalid host receipt'
    }
    if ($record.stderr_tail -match 'VkResult\s*(=|:)?\s*-4|device[_ ]lost|VK_ERROR_DEVICE_LOST') {
        $loss++
    }
}
$report = [ordered]@{event4101=$resets; loss=$loss; count=$labels.Count}
$report | ConvertTo-Json | Out-File -LiteralPath (Join-Path $Batch 'health.json') -NoClobber -Encoding ascii
if ($resets -or $loss) { throw 'Device failure, discard batch' }
$report
