# A one-off acceptance test for the f31ebe02 Windows installer.
# A local invocation only checks hashes. Installation requires a fresh
# GitHub-hosted Windows runner and an explicit switch.
[CmdletBinding()]
param(
    [Parameter(Mandatory)][ValidateSet('4.0.1', '4.0.2')][string]$From,
    [Parameter(Mandatory)][string]$Old,
    [Parameter(Mandatory)][string]$Candidate,
    [switch]$RunOnHostedRunner,
    [switch]$CheckDesktop
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

# Check versions and installed bytes for both releases and the 4.1.0 candidate.
$expected = @{
    '4.0.1' = @{
        setup = '30f9794ee64e98c17a869f688a7a3d7a31707af80d6d524bb087c6b00a11130c'
        app   = '52F9E6129EB961AE412BEF6747D7662D38A4CC1BC7C582AC69565E806458C914'
        host  = '0D21BC3113021987948AE9241F560101A588CF3B6A7DA23CFDDAF2CF0B37792F'
        cli   = 'A14C96350BBAE407FFE90A2C68CD32768FB6BC25D16C0F5B8DAA90C45C192CFB'
    }
    '4.0.2' = @{
        setup = 'ae61e1c0db5834d1910f2a2db753c6c121d5251dd9d258587f1088d5b95e55a0'
        app   = 'B10EFA52D31BA0F8BDD6F9A6049C6DA1253F21F09FE67E43B2B937CA09819845'
        host  = '2D41065AB7452683C5932D060FDBFD52AA1204FF393128297F3E0A4BF46A051D'
        cli   = '8663788CB089C8EFD04419716CF74B74025A0F11710079D4942ED8883FA5AF6D'
    }
    'f31ebe02' = @{
        setup = '9ebcd20c9813da47f8be66367049aa7041ba035d7497dcc6fea67605f0b20618'
        app   = 'BCAC146D7B432066903424DE823FAC12DC7325BD627CE76EE41BC262A2662468'
        host  = '739BAA01D77574B30918D444D373808770D7308596BBD8AF05E37BABF5ECF453'
        cli   = 'C68B96F4C0947AB6120BC304214E928BFB7656BFC82D804B364D92E890300A2E'
    }
}

function Assert-Digest([string]$File, [string]$Digest) {
    $item = Get-Item -LiteralPath $File
    if ($item.PSIsContainer -or $item.LinkType -or (Get-FileHash -LiteralPath $File).Hash -ne $Digest) {
        throw "Unexpected file or digest at $File"
    }
}

Assert-Digest $Old $expected[$From].setup
Assert-Digest $Candidate $expected['f31ebe02'].setup
Assert-Digest "$Candidate.sha256" '71EF7AAEF333179D6B0ABA15AE59ED3138D41652F80092C80AFFE46DAAEA5327'
if (!$RunOnHostedRunner) {
    Write-Host "Digest check only for $From and f31ebe02. No installer launched."
    return
}
if (!$IsWindows -or $env:UPGRADE_RUNNER_KIND -cne 'github-hosted' -or
    $env:GITHUB_ACTIONS -cne 'true' -or $env:GITHUB_EVENT_NAME -cne 'pull_request' -or
    $env:GITHUB_REPOSITORY -cne 'Markhhyu/ClearRoll' -or $env:GITHUB_HEAD_REF -cne 'test/rc-windows-upgrade-0b79') {
    throw 'Installation is restricted to the isolated upgrade PR on a GitHub-hosted Windows runner'
}

$roots = @("$env:LOCALAPPDATA\ClearRoll", "$env:ProgramFiles\ClearRoll")
$data = "$env:APPDATA\app.clearroll.desktop"
$keys = @(
    'HKLM:\Software\Microsoft\Windows\CurrentVersion\Uninstall\ClearRoll'
    'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\ClearRoll'
    'HKLM:\Software\Wow6432Node\Microsoft\Windows\CurrentVersion\Uninstall\ClearRoll'
)
function Get-StartLinks {
    foreach ($name in 'Programs', 'CommonPrograms') {
        $menu = [Environment]::GetFolderPath($name)
        Get-ChildItem -LiteralPath $menu -Filter 'ClearRoll.lnk' -File -Recurse
    }
}
function Test-Installed {
    foreach ($path in ($keys + $roots)) {
        if (Test-Path -LiteralPath $path) { return $true }
    }
    return @(Get-StartLinks).Count -gt 0
}
if ((Test-Installed) -or (Get-Process 'clearroll*' -ErrorAction SilentlyContinue) -or
    (Test-Path -LiteralPath $data) -or (Test-Path -LiteralPath "$env:LOCALAPPDATA\app.clearroll.desktop")) {
    throw 'Use a clean runner without a previous installation or user data'
}

function Invoke-Setup([string]$File) {
    $proc = Start-Process -FilePath $File -ArgumentList '/S' -PassThru -WindowStyle Hidden
    if (!$proc.WaitForExit(180000) -or $proc.ExitCode -ne 0) {
        throw 'The installer did not exit successfully within three minutes'
    }
}

function Confirm-Installed([string]$Label) {
    $found = @($roots | Where-Object { Test-Path -LiteralPath "$_\clearroll.exe" })
    if ($found.Count -ne 1) { throw "Expected one install directory, found $($found.Count)" }
    $folder = $found[0]
    if ((Get-Item -LiteralPath $folder).LinkType) { throw 'Unexpected install link' }
    Assert-Digest "$folder\clearroll.exe" $expected[$Label].app
    Assert-Digest "$folder\clearroll-host.exe" $expected[$Label].host
    Assert-Digest "$folder\clearroll-cli.exe" $expected[$Label].cli
    foreach ($name in 'clearroll-cli.cmd', 'host\clearroll-inpaint-worker.exe', 'uninstall.exe') {
        if (!(Test-Path -LiteralPath "$folder\$name" -PathType Leaf)) { throw "Missing $name" }
    }
    $engine = "$folder\host\engine"
    if (@(Get-ChildItem -LiteralPath "$engine\vulkan" -Filter '*.spv' -File -Recurse).Count -ne 205) {
        throw 'Unexpected shader count'
    }
    $entries = @($keys | Where-Object { Test-Path -LiteralPath $_ })
    if ($entries.Count -ne 1) { throw "Uninstall entries found: $($entries.Count)" }
    $version = (Get-ItemProperty -LiteralPath $entries[0]).DisplayVersion
    $expectedVersion = if ($Label -eq 'f31ebe02') { '4.1.0' } else { $Label }
    if ($version -ne $expectedVersion) {
        throw "Unexpected registered version $version"
    }

    $links = @(Get-StartLinks)
    if ($links.Count -ne 1) { throw "Start menu entries found: $($links.Count)" }
    $shortcut = (New-Object -ComObject WScript.Shell).CreateShortcut($links[0].FullName)
    if ($shortcut.TargetPath -ne "$folder\clearroll.exe") { throw 'Broken Start menu shortcut' }

    $cli = "$folder\clearroll-cli.exe"
    $status = & $cli status | ConvertFrom-Json
    if ($LASTEXITCODE -or !$status.runtime_available -or $status.mcp_config.mcpServers.clearroll.args[0] -cne '--mcp') {
        throw 'The installed CLI could not find its runtime'
    }
    $reply = '{"jsonrpc":"2.0","id":1,"method":"tools/list","params":{}}' | & $cli --mcp | ConvertFrom-Json
    if ($LASTEXITCODE -or @($reply.result.tools).Count -ne 35) { throw 'Unexpected MCP tool list' }
    python .github/scripts/host_hello.py --host "$folder\clearroll-host.exe" --resources $engine | Out-Host
    if ($LASTEXITCODE) { throw 'The installed host did not respond' }
    Write-Host "Verified $Label in $folder, registered $version, 205 shaders, CLI and 35 MCP tools"
    return $folder
}

function Test-Window([string]$Folder) {
    $link = @(Get-StartLinks)[0]
    $runtime = Join-Path ([Environment]::GetFolderPath('ProgramFilesX86')) 'Microsoft\EdgeWebView\Application'
    Write-Host "Machine WebView2 installation present: $(Test-Path -LiteralPath $runtime)"
    Start-Process -FilePath $link.FullName -WindowStyle Hidden
    $limit = (Get-Date).AddSeconds(60)
    do {
        Start-Sleep -Milliseconds 500
        $app = Get-Process -Name clearroll -ErrorAction SilentlyContinue |
            Where-Object { $_.Path -eq "$Folder\clearroll.exe" -and $_.MainWindowHandle -ne 0 }
        if ($app -and $app.Responding) { break }
    } while ((Get-Date) -lt $limit)
    if (!$app -or !$app.Responding) { throw 'No responsive application window after shortcut launch' }
    # Keep a process handle through shutdown. A responsive native window
    # can appear before WebView2 and the application's close handler start.
    $process = [Diagnostics.Process]::GetProcessById($app.Id)
    try {
        $null = $process.Handle
        $session = Join-Path $data 'diagnostic-session.json'
        $limit = (Get-Date).AddSeconds(60)
        do {
            Start-Sleep -Milliseconds 500
            $process.Refresh()
            if ($process.HasExited) { throw "Exited during startup, code $($process.ExitCode)" }
            if (Test-Path -LiteralPath $session) {
                $record = Get-Content -LiteralPath $session -Raw | ConvertFrom-Json
                if ($record.clean_exit -eq $false) { break }
            }
        } while ((Get-Date) -lt $limit)
        if (!(Test-Path -LiteralPath $session)) {
            $views = @(Get-Process msedgewebview2 -ErrorAction SilentlyContinue)
            Write-Host "Startup timed out. WebView2 processes: $($views.Count). Window: $($process.MainWindowTitle)"
            Add-Type -AssemblyName UIAutomationClient
            $window = [Windows.Automation.AutomationElement]::FromHandle($process.MainWindowHandle)
            if ($window.Current.ClassName -eq '#32770') {
                $children = $window.FindAll([Windows.Automation.TreeScope]::Children, [Windows.Automation.Condition]::TrueCondition)
                foreach ($child in $children) {
                    if ($child.Current.ClassName -eq 'Static') { Write-Host $child.Current.Name }
                }
            }
            throw 'No desktop startup record within one minute'
        }
        Start-Sleep -Seconds 3
        $process.Refresh()
        $before = Get-Content -LiteralPath $session -Raw | ConvertFrom-Json
        if ($process.HasExited -or !$process.Responding -or $before.clean_exit -ne $false) {
            throw 'The desktop did not start an active session'
        }
        Write-Host "Start menu launch: $($process.MainWindowTitle), session $($before.started_ms)"
        if (!$process.CloseMainWindow()) { throw 'The application refused the window close request' }
        if (!$process.WaitForExit(45000)) { throw 'Application shutdown timed out' }
        $after = Get-Content -LiteralPath $session -Raw | ConvertFrom-Json
        Write-Host "Exit code $($process.ExitCode), clean shutdown marker $($after.clean_exit)"
        if ($process.ExitCode -ne 0 -or $after.clean_exit -ne $true -or $after.ended_ms -lt $before.started_ms) {
            throw 'The application did not close normally'
        }
    } finally {
        $process.Dispose()
    }
}

Invoke-Setup $Old
$prior = Confirm-Installed $From
if ($CheckDesktop) { Test-Window $prior }
[void][IO.Directory]::CreateDirectory("$data\Sidecars")
$marker = Join-Path $data "Sidecars\upgrade-check-$([guid]::NewGuid().ToString('n')).txt"
[IO.File]::WriteAllText($marker, "旧版数据 $From f31ebe02")
$original = (Get-FileHash -LiteralPath $marker).Hash

Assert-Digest $Candidate $expected['f31ebe02'].setup
Invoke-Setup $Candidate
$here = Confirm-Installed 'f31ebe02'
if ($here -cne $prior) { throw 'Installation path changed' }
Assert-Digest $marker $original
if ($CheckDesktop) { Test-Window $here }
Assert-Digest $marker $original
Write-Host "PASS $From to f31ebe02 in the same folder. User data marker retained."

$uninstall = Get-Item -LiteralPath "$here\uninstall.exe"
if ($uninstall.LinkType -or $uninstall.DirectoryName -ne $here) { throw 'Unexpected uninstaller path' }
Invoke-Setup $uninstall.FullName
$until = (Get-Date).AddSeconds(60)
while ((Test-Installed) -and (Get-Date) -lt $until) { Start-Sleep -Seconds 1 }
if (Test-Installed) { throw 'Install folder, registration or shortcut survived uninstall' }
Assert-Digest $marker $original
Write-Host 'PASS uninstall removed the application, registration and shortcut. User data marker retained.'
