$ErrorActionPreference = 'Stop'

$root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$configPath = Join-Path $root 'services\scan\config.json'
$scanScript = Join-Path $root 'services\scan\scan_service.py'
$nextCli = Join-Path $root 'node_modules\next\dist\bin\next'
$logDir = Join-Path $root '.tools\startup'
$python = Join-Path $root '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python)) { $python = (Get-Command python.exe -ErrorAction Stop).Source }
$env:PYTHON_EXECUTABLE = $python

if (-not (Test-Path -LiteralPath $configPath)) { throw "Missing scan config: $configPath" }
if (-not (Test-Path -LiteralPath $nextCli)) { throw 'Missing Next.js dependencies. Run npm install first.' }

$config = Get-Content -LiteralPath $configPath -Raw | ConvertFrom-Json
$scanPort = [int]$config.port
if ($scanPort -lt 1 -or $scanPort -gt 65535) { throw 'Invalid scan service port.' }
if ($config.bind_host -ne '127.0.0.1') { throw 'The local launcher requires scan bind_host=127.0.0.1.' }
if (-not $config.api_token) { throw 'Missing scan service API token.' }

New-Item -ItemType Directory -Path $logDir -Force | Out-Null

function Get-Listener([int]$port, [string]$address = '127.0.0.1') {
    Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue |
        Where-Object { $_.LocalAddress -eq $address } | Select-Object -First 1
}

function Wait-Ready([string]$url, [hashtable]$headers, [string]$name, [string]$errorLog) {
    $deadline = (Get-Date).AddSeconds(45)
    do {
        try {
            $response = Invoke-WebRequest -Uri $url -Headers $headers -UseBasicParsing -TimeoutSec 3
            if ($response.StatusCode -eq 200) { return }
        } catch {
            $lastError = $_.Exception.Message
        }
        Start-Sleep -Milliseconds 500
    } while ((Get-Date) -lt $deadline)
    throw "$name did not become ready: $lastError. Check $errorLog"
}

$scanUrl = "http://127.0.0.1:$scanPort"
$scanListener = Get-Listener $scanPort
if ($scanListener) {
    Write-Host "Scan service already listens on $scanPort (PID $($scanListener.OwningProcess))."
} else {
    $scanOut = Join-Path $logDir 'scan.out.log'
    $scanErr = Join-Path $logDir 'scan.err.log'
    $scan = Start-Process -FilePath $python -ArgumentList @('-u', $scanScript, '--config', $configPath) -WorkingDirectory $root -RedirectStandardOutput $scanOut -RedirectStandardError $scanErr -WindowStyle Hidden -PassThru
    Write-Host "Started scan service (PID $($scan.Id))."
}
Wait-Ready "$scanUrl/health" @{ Authorization = "Bearer $($config.api_token)" } 'Scan service' (Join-Path $logDir 'scan.err.log')

$webPort = 3000
$wildcardListener = Get-NetTCPConnection -LocalPort $webPort -State Listen -ErrorAction SilentlyContinue |
    Where-Object { $_.LocalAddress -in @('0.0.0.0', '::') } | Select-Object -First 1
if ($wildcardListener) { throw "Port $webPort is bound to all interfaces. Restart the owned Next.js process for LAN proxy mode." }
$webListener = Get-Listener $webPort
if ($webListener) {
    $owner = Get-CimInstance Win32_Process -Filter "ProcessId=$($webListener.OwningProcess)"
    if (-not $owner -or $owner.CommandLine -notlike "*$root*") {
        throw "Port $webPort belongs to another program (PID $($webListener.OwningProcess))."
    }
    Write-Host "Datacenter already listens on $webPort (PID $($webListener.OwningProcess))."
} else {
    $node = (Get-Command node.exe -ErrorAction Stop).Source
    $webOut = Join-Path $logDir 'next.out.log'
    $webErr = Join-Path $logDir 'next.err.log'
    $web = Start-Process -FilePath $node -ArgumentList @($nextCli, 'dev', '--hostname', '127.0.0.1', '--port', "$webPort") -WorkingDirectory $root -RedirectStandardOutput $webOut -RedirectStandardError $webErr -WindowStyle Hidden -PassThru
    Write-Host "Started datacenter (PID $($web.Id))."
}
Wait-Ready "http://127.0.0.1:$webPort/" @{} 'Datacenter' (Join-Path $logDir 'next.err.log')
Write-Host "Ready: http://127.0.0.1:$webPort/"

$lanConfiguration = Get-NetIPConfiguration | Where-Object { $_.IPv4DefaultGateway -and $_.IPv4Address } | Select-Object -First 1
$lanAddress = $lanConfiguration.IPv4Address |
    Where-Object { $_.IPAddress -notlike '127.*' -and $_.IPAddress -notlike '169.254.*' } |
    Select-Object -First 1 -ExpandProperty IPAddress
if (-not $lanAddress) {
    Write-Host 'No active LAN IPv4 address found. The local dashboard is available.'
} else {
    $proxyScript = Join-Path $root 'scripts\lan_dashboard_proxy.py'
    $env:STAR_DASHBOARD_LISTEN_HOST = $lanAddress
    $lanListener = Get-Listener $webPort $lanAddress
    if ($lanListener) {
        $owner = Get-CimInstance Win32_Process -Filter "ProcessId=$($lanListener.OwningProcess)"
        if (-not $owner -or $owner.CommandLine -notlike "*$proxyScript*") {
            throw "LAN port $lanAddress`:$webPort belongs to another program."
        }
        Write-Host "LAN proxy already listens (PID $($lanListener.OwningProcess))."
    } else {
        $proxy = Start-Process -FilePath $python -ArgumentList @('-u', $proxyScript) -WorkingDirectory $root -RedirectStandardOutput (Join-Path $logDir 'lan-proxy.out.log') -RedirectStandardError (Join-Path $logDir 'lan-proxy.err.log') -WindowStyle Hidden -PassThru
        Start-Sleep -Milliseconds 500
        if ($proxy.HasExited) { throw "LAN proxy exited during startup. Check $(Join-Path $logDir 'lan-proxy.err.log')" }
        Write-Host "Started LAN proxy (PID $($proxy.Id))."
    }
    Wait-Ready "http://$lanAddress`:$webPort/" @{} 'LAN dashboard' (Join-Path $logDir 'lan-proxy.err.log')
    Write-Host "LAN: http://$lanAddress`:$webPort/"
}

$dramaCollector = Join-Path $root 'scripts\collect_star_drama_live.py'
$collectorProcess = Get-CimInstance Win32_Process | Where-Object {
    $_.Name -match '^python(?:w)?\.exe$' -and $_.CommandLine -like "*$dramaCollector*" -and $_.CommandLine -like '*--daemon*'
} | Select-Object -First 1
if ($collectorProcess) {
    Write-Host "Drama collector already runs (PID $($collectorProcess.ProcessId)); restart it to load schedule changes."
} else {
    $collector = Start-Process -FilePath $python -ArgumentList @('-u', $dramaCollector, '--daemon') -WorkingDirectory $root -RedirectStandardOutput (Join-Path $logDir 'drama-collector.out.log') -RedirectStandardError (Join-Path $logDir 'drama-collector.err.log') -WindowStyle Hidden -PassThru
    Start-Sleep -Milliseconds 1000
    if ($collector.HasExited) { throw "Drama collector exited during startup. Check $(Join-Path $logDir 'drama-collector.err.log')" }
    Write-Host "Started drama collector at 09:00, 15:00 and 21:00 (PID $($collector.Id))."
}
