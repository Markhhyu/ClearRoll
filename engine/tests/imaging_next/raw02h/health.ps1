# Post-batch local check. Invoke in the test gate before diagnose.py.
[CmdletBinding()]
param([Parameter(Mandatory)][string]$Batch)
$ErrorActionPreference = 'Stop'
$start = (Get-Item -LiteralPath (Join-Path $Batch 'preflight.json')).CreationTime
$end = (Get-Item -LiteralPath (Join-Path $Batch 'completed.json')).LastWriteTime
if ($end -lt $start) { throw 'Invalid receipt interval' }
$filter = @{LogName='System'; StartTime=$start; EndTime=$end; Id=4101}
try {
    $resets = @(Get-WinEvent -FilterHashtable $filter -ErrorAction Stop).Count
} catch {
    if ($_.FullyQualifiedErrorId -notmatch '^NoMatchingEventsFound,') { throw }
    $resets = 0
}
$loss = 0
$count = 0
foreach ($mode in 'r','k','l','u') {
    foreach ($arm in 'X','U','H') {
        $path = Join-Path (Join-Path $Batch "$mode$arm") 'run.json'
        $record = Get-Content -Raw -LiteralPath $path | ConvertFrom-Json
        if ($record.label -ne "$mode$arm" -or $record.status -ne 'ok' -or $record.host_exit -ne 0) {
            throw 'Invalid host receipt'
        }
        if ($record.stderr_tail -match 'VkResult\s*(=|:)?\s*-4|device[_ ]lost|VK_ERROR_DEVICE_LOST') {
            $loss++
        }
        $count++
    }
}
$report = [ordered]@{event4101=$resets; loss=$loss; count=$count}
$report | ConvertTo-Json | Out-File -LiteralPath (Join-Path $Batch 'health.json') -NoClobber -Encoding ascii
if ($resets -or $loss) { throw 'Device failure, discard batch' }
$report
