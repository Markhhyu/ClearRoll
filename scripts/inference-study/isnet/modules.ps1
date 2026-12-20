# Diagnostic only. Query the child module table outside the timed batch.
[CmdletBinding()]
param(
  [Parameter(Mandatory)][string]$Probe,
  [Parameter(Mandatory)][string]$Ort,
  [Parameter(Mandatory)][string]$Inputs,
  [Parameter(Mandatory)][string]$OutDir
)
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path "$PSScriptRoot/../../..").Path
$exe = (Resolve-Path -LiteralPath $Probe).Path
$runtime = (Resolve-Path -LiteralPath $Ort).Path
$expected = Join-Path $runtime 'onnxruntime.dll'
$model = Join-Path $root 'engine/resources_product/segmentation/isnet-general-use.onnx'
$images = (Resolve-Path -LiteralPath $Inputs).Path
if ((Get-FileHash $expected).Hash -ne 'e7eedec6a6f26dc39dc948276a75ef6d2bee3fff944d874ceed0bbd3b97bff40' -or
    (Get-FileHash (Join-Path $runtime 'DirectML.dll')).Hash -ne '9c9e6d822561c6c41b90e6994b3e8857cf1d66dbfb1e0c4c799c7c89b4e92da1' -or
    (Get-FileHash $model).Hash -ne '60920e99c45464f2ba57bee2ad08c919a52bbf852739e96947fbb4358c0d964a') {
  throw 'Unpinned dependency'
}
$folder = [IO.Path]::GetFullPath($OutDir)
if ($folder.StartsWith($root + '\', [StringComparison]::OrdinalIgnoreCase) -or (Test-Path -LiteralPath $folder)) {
  throw 'Use a new external output directory'
}
New-Item -ItemType Directory -Path $folder | Out-Null
foreach ($arm in 'A','B') {
  $dest = (New-Item -ItemType Directory -Path (Join-Path $folder $arm)).FullName
  $start = [Diagnostics.ProcessStartInfo]::new($exe)
  $start.WorkingDirectory = $folder
  $start.UseShellExecute = $false
  $start.CreateNoWindow = $true
  $start.RedirectStandardError = $true
  $start.Environment['CLEARROLL_ORT_EP'] = 'cpu'
  $null = $start.Environment.Remove('CLEARROLL_RETOUCH_CACHE_DIR')
  if ($arm -eq 'B') { $start.Environment['CLEARROLL_ORT_THREADS'] = '12' }
  foreach ($key in 'TEMP','TMP','APPDATA','LOCALAPPDATA','CLEARROLL_TEST_DATA_DIR','WEBVIEW2_USER_DATA_FOLDER') {
    $start.Environment[$key] = $folder
  }
  foreach ($value in $runtime,$model,$images,$dest,'01','measure') {
    $start.ArgumentList.Add($value)
  }
  $child = [Diagnostics.Process]::Start($start)
  try {
    $log = $child.StandardError.ReadToEndAsync()
    Start-Sleep -Milliseconds 400
    $loaded = @($child.Modules | Where-Object ModuleName -eq 'onnxruntime.dll')
    if ($loaded.Count -ne 1 -or $loaded[0].FileName -ne $expected) { throw 'Unexpected mapped runtime' }
    $mapped = $loaded[0].FileName
    if (!$child.WaitForExit(240000) -or $child.ExitCode -ne 0) { throw 'Probe failed or timed out' }
    $log.Result | Set-Content (Join-Path $folder "$arm.log")
    $r = Get-Content (Join-Path $dest 'report.json') -Raw | ConvertFrom-Json
    if ($r.runtime.ortApiVersion -ne 24 -or $r.runtime.ortVersion -ne '1.24.4' -or
        $r.actualRunSuccesses -ne 2 -or $r.execution.provider -ne 'CPU' -or $r.execution.fallbackUsed) {
      throw 'Unexpected runtime receipt'
    }
    [pscustomobject]@{arm=$arm; mapped=$mapped; sha256=(Get-FileHash $mapped).Hash
      threads=$r.effectiveIntraThreads; api=$r.runtime.ortApiVersion; provider=$r.execution.provider}
  } finally {
    if (!$child.HasExited) { $child.Kill($true); $null = $child.WaitForExit(5000) }
    $child.Dispose()
  }
}
