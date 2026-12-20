[CmdletBinding(SupportsShouldProcess)]
param(
    [string]$AlloyUrl = "http://192.168.0.21:8443/alloy/hubshell.alloy",
    [string]$ServiceName = "",
    [string]$ClientLogPath = "",
    [string]$StartupLogPath = "",
    [string]$ConfigPath = "",
    [string]$AlloyExe = ""
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

function Assert-Windows {
    if (-not [System.Runtime.InteropServices.RuntimeInformation]::IsOSPlatform(
            [System.Runtime.InteropServices.OSPlatform]::Windows)) {
        throw "Настройка Alloy выполняется только на Windows."
    }
}

function Assert-Administrator {
    $identity = [System.Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = [System.Security.Principal.WindowsPrincipal]::new($identity)
    if (-not $principal.IsInRole([System.Security.Principal.WindowsBuiltInRole]::Administrator)) {
        throw "Запустите PowerShell от имени администратора."
    }
}

function Resolve-ServiceName([string]$requestedName) {
    if (-not [string]::IsNullOrWhiteSpace($requestedName)) {
        $explicit = Get-Service -Name $requestedName -ErrorAction SilentlyContinue
        if ($null -eq $explicit) {
            throw "Служба '$requestedName' не найдена."
        }
        return $explicit.Name
    }

    $candidates = @(Get-Service | Where-Object {
            $_.Name -like "*Alloy*" -or $_.DisplayName -like "*Alloy*"
        })
    if ($candidates.Count -eq 0) {
        throw "Служба Alloy не найдена. Укажите её имя через -ServiceName."
    }
    if ($candidates.Count -gt 1) {
        $list = ($candidates | ForEach-Object { "$($_.Name) ($($_.DisplayName))" }) -join "; "
        throw "Найдено несколько служб Alloy: $list. Укажите нужную через -ServiceName."
    }
    return $candidates[0].Name
}

function Get-ServiceCommand([string]$name) {
    # Single quotes in WMI filter are doubled; service names normally do not contain them.
    $wmi = Get-CimInstance -ClassName Win32_Service -Filter "Name='$($name.Replace("'", "''"))'" -ErrorAction SilentlyContinue
    if ($null -eq $wmi) {
        return $null
    }
    return [string]$wmi.PathName
}

function Split-CommandLine([string]$commandLine) {
    $result = [ordered]@{ Exe = ""; Args = @() }
    if ([string]::IsNullOrWhiteSpace($commandLine)) {
        return $result
    }
    $match = [regex]::Match($commandLine.Trim(), '^(?:"(?<exe>[^"]+)"|(?<exe>\S+))(?<args>.*)$')
    if (-not $match.Success) {
        return $result
    }
    $result.Exe = $match.Groups["exe"].Value
    $tokens = @()
    foreach ($token in [regex]::Matches($match.Groups["args"].Value, '"([^"]*)"|(\S+)')) {
        if ($token.Groups[1].Success) {
            $tokens += $token.Groups[1].Value
        }
        else {
            $tokens += $token.Groups[2].Value
        }
    }
    $result.Args = $tokens
    return $result
}

function Find-ConfigInArgs([string[]]$arguments, [string]$exeDirectory) {
    for ($i = 0; $i -lt $arguments.Count; $i++) {
        $token = $arguments[$i]
        $candidate = ""
        if ($token -match '^--config(\.file)?=(.+)$') {
            $candidate = $Matches[2]
        }
        elseif ($token -match '^--config(\.file)?$' -and $i + 1 -lt $arguments.Count) {
            $candidate = $arguments[$i + 1]
        }
        if (-not [string]::IsNullOrWhiteSpace($candidate)) {
            if (-not [IO.Path]::IsPathRooted($candidate)) {
                $candidate = Join-Path $exeDirectory $candidate
            }
            return [IO.Path]::GetFullPath($candidate)
        }
    }
    foreach ($token in $arguments) {
        if ($token -notmatch '^-' -and $token -match '\.(alloy|river)$') {
            if (-not [IO.Path]::IsPathRooted($token)) {
                $token = Join-Path $exeDirectory $token
            }
            return [IO.Path]::GetFullPath($token)
        }
    }
    return $null
}

function Resolve-LogPath([string]$path, [string]$label) {
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) {
        throw "Лог-файл $label не найден: $path"
    }
    $fullPath = (Resolve-Path -LiteralPath $path -ErrorAction Stop).Path
    return $fullPath.Replace('\', '/')
}

Assert-Windows
Assert-Administrator

$ServiceName = Resolve-ServiceName $ServiceName
$serviceKey = "HKLM:\SYSTEM\CurrentControlSet\Services\$ServiceName"
if (-not (Test-Path -LiteralPath $serviceKey)) {
    throw "Не найден раздел реестра службы: $serviceKey"
}

$servicePathName = Get-ServiceCommand $ServiceName
$parsedCommand = Split-CommandLine $servicePathName

$resolvedExe = $AlloyExe
if ([string]::IsNullOrWhiteSpace($resolvedExe)) {
    $resolvedExe = $parsedCommand.Exe
}
if ([string]::IsNullOrWhiteSpace($resolvedExe)) {
    $command = Get-Command alloy.exe -ErrorAction SilentlyContinue
    if ($null -ne $command) {
        $resolvedExe = $command.Source
    }
}
if ([string]::IsNullOrWhiteSpace($resolvedExe)) {
    throw "Не найден alloy.exe. Укажите путь к нему через -AlloyExe."
}
if (-not (Test-Path -LiteralPath $resolvedExe -PathType Leaf)) {
    throw "Не найден alloy.exe по пути: $resolvedExe. Укажите верный путь через -AlloyExe."
}
$resolvedExe = (Resolve-Path -LiteralPath $resolvedExe -ErrorAction Stop).Path
$exeDirectory = Split-Path -Parent $resolvedExe

$resolvedConfigPath = $ConfigPath
if ([string]::IsNullOrWhiteSpace($resolvedConfigPath)) {
    $resolvedConfigPath = Find-ConfigInArgs $parsedCommand.Args $exeDirectory
}
if ([string]::IsNullOrWhiteSpace($resolvedConfigPath)) {
    foreach ($candidateName in @("config.alloy", "config.river")) {
        $candidate = Join-Path $exeDirectory $candidateName
        if (Test-Path -LiteralPath $candidate -PathType Leaf) {
            $resolvedConfigPath = $candidate
            break
        }
    }
}
if ([string]::IsNullOrWhiteSpace($resolvedConfigPath)) {
    throw "Не найден config.alloy/config.river рядом с $resolvedExe. Укажите путь через -ConfigPath."
}
$resolvedConfigPath = [IO.Path]::GetFullPath($resolvedConfigPath)
if (-not (Test-Path -LiteralPath $resolvedConfigPath -PathType Leaf)) {
    throw "Конфиг Alloy не найден: $resolvedConfigPath. Укажите верный путь через -ConfigPath."
}

if ([string]::IsNullOrWhiteSpace($ClientLogPath)) {
    if (-not [string]::IsNullOrWhiteSpace($env:GAMECLUB_CLIENT_LOG_PATH)) {
        $ClientLogPath = $env:GAMECLUB_CLIENT_LOG_PATH
    }
    else {
        $ClientLogPath = Join-Path ([Environment]::GetFolderPath("LocalApplicationData")) "HubShell\logs\client.log"
    }
}
if ([string]::IsNullOrWhiteSpace($StartupLogPath)) {
    $StartupLogPath = Join-Path ([Environment]::GetFolderPath("LocalApplicationData")) "GameClub\startup.log"
}
$clientLogAlloy = Resolve-LogPath $ClientLogPath "client.log"
$startupLogAlloy = Resolve-LogPath $StartupLogPath "startup.log"

try {
    $response = Invoke-WebRequest -Uri $AlloyUrl -UseBasicParsing -TimeoutSec 10 -ErrorAction Stop
}
catch {
    throw "Не удалось получить модуль Alloy по адресу ${AlloyUrl}: $($_.Exception.Message)"
}
if ([int]$response.StatusCode -ne 200) {
    throw "Модуль Alloy по адресу ${AlloyUrl} вернул HTTP $([int]$response.StatusCode), ожидался 200."
}

$configContent = @"
import.http "hubshell" {
  url            = "$AlloyUrl"
  poll_frequency = "5m"
}

hubshell.hubshell "default" {
  host             = sys.env("COMPUTERNAME")
  client_log_path  = sys.env("HUBSHELL_ALLOY_CLIENT_LOG_PATH")
  startup_log_path = sys.env("HUBSHELL_ALLOY_STARTUP_LOG_PATH")
}
"@
$configContent += "`n"

if ($PSCmdlet.ShouldProcess($serviceKey, "записать HUBSHELL_ALLOY_* в Environment службы $ServiceName")) {
    $existingEntries = @()
    $existingProperty = Get-ItemProperty -LiteralPath $serviceKey -Name Environment -ErrorAction SilentlyContinue
    if ($null -ne $existingProperty -and $null -ne $existingProperty.Environment) {
        $existingEntries = @($existingProperty.Environment)
    }
    $mergedEntries = @($existingEntries | Where-Object {
            $_ -notmatch '(?i)^(HUBSHELL_ALLOY_CLIENT_LOG_PATH|HUBSHELL_ALLOY_STARTUP_LOG_PATH)='
        })
    $mergedEntries += "HUBSHELL_ALLOY_CLIENT_LOG_PATH=$clientLogAlloy"
    $mergedEntries += "HUBSHELL_ALLOY_STARTUP_LOG_PATH=$startupLogAlloy"
    New-ItemProperty -LiteralPath $serviceKey -Name Environment -Value ([string[]]$mergedEntries) -PropertyType MultiString -Force | Out-Null
}

$backupPath = $null
if ($PSCmdlet.ShouldProcess($resolvedConfigPath, "проверить и заменить конфиг Alloy")) {
    $configDirectory = Split-Path -Parent $resolvedConfigPath
    $tempPath = Join-Path $configDirectory "config.alloy.validate.$([guid]::NewGuid().ToString('N')).tmp"
    try {
        [IO.File]::WriteAllText($tempPath, $configContent, [Text.UTF8Encoding]::new($false))
        $env:HUBSHELL_ALLOY_CLIENT_LOG_PATH = $clientLogAlloy
        $env:HUBSHELL_ALLOY_STARTUP_LOG_PATH = $startupLogAlloy
        & $resolvedExe validate $tempPath
        if ($LASTEXITCODE -ne 0) {
            throw "alloy validate завершился с кодом $LASTEXITCODE. Действующий конфиг не изменён."
        }
        $stamp = Get-Date -Format "yyyyMMdd-HHmmss"
        $backupPath = "$resolvedConfigPath.bak-$stamp"
        Copy-Item -LiteralPath $resolvedConfigPath -Destination $backupPath -ErrorAction Stop
        [IO.File]::WriteAllText($resolvedConfigPath, $configContent, [Text.UTF8Encoding]::new($false))
    }
    finally {
        if (Test-Path -LiteralPath $tempPath) {
            Remove-Item -LiteralPath $tempPath -Force -ErrorAction SilentlyContinue
        }
    }
}

if ($PSCmdlet.ShouldProcess($ServiceName, "перезапустить службу Alloy")) {
    Restart-Service -Name $ServiceName -ErrorAction Stop
    $deadline = (Get-Date).AddSeconds(30)
    do {
        Start-Sleep -Seconds 1
        $service = Get-Service -Name $ServiceName -ErrorAction Stop
    } while ($service.Status -ne "Running" -and (Get-Date) -lt $deadline)
    if ($service.Status -ne "Running") {
        throw "Служба $ServiceName не перешла в состояние Running (текущий статус: $($service.Status))."
    }
}

if ($WhatIfPreference) {
    Write-Host "Режим -WhatIf: изменения не применены."
}
Write-Host "host=$env:COMPUTERNAME"
Write-Host "Конфиг: $resolvedConfigPath"
if ($null -ne $backupPath) {
    Write-Host "Резервная копия: $backupPath"
}
else {
    Write-Host "Резервная копия: не создавалась"
}
Write-Host "Проверьте в Grafana/Loki свежие записи: {host=`"$env:COMPUTERNAME`"}"
