#Requires -Version 5.1
<#
.SYNOPSIS
    Administra la tarea programada que ejecuta PbixWebPublisher en segundo plano.

.DESCRIPTION
    La API se ejecuta con el Programador de tareas de Windows, sin programas adicionales:
    - arranca al iniciar el equipo (con 1 minuto de espera para la red), sin sesión abierta ni consola;
    - una revisión periódica (cada 5 minutos por defecto) la vuelve a iniciar si se detuvo;
    - si falla al arrancar, Windows reintenta cada minuto;
    - una segunda tarea (PbixWebPublisher-Monitor) consulta /health cada 5 minutos y, si la API sigue en
      ejecución pero no responde en 3 revisiones seguidas, la termina para que la revisión periódica la reinicie.
    El log queda en el archivo configurado en config.json (logging.file, por defecto logs\api.log).

    Acciones:
      Install    Valida config.json, registra la tarea y su monitor con la cuenta indicada, e inicia la API.
      Start      Habilita las tareas, inicia la API y espera a que responda (si Windows no la inicia, muestra el motivo).
      Stop       Deshabilita las tareas (para que no la reinicien) y detiene la API.
      Restart    Stop + Start (p. ej. después de cambiar config.json o actualizar la versión).
      Status     Estado de la tarea, del proceso, de /health y últimas líneas del log.
      Uninstall  Detiene la API y elimina las tareas.
      Monitor    Uso interno de la tarea PbixWebPublisher-Monitor.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\deploy\PbixWebPublisherTask.ps1 -Action Install

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\deploy\PbixWebPublisherTask.ps1 -Action Install -RunAsUser "$env:COMPUTERNAME\svc-pbixpublisher"

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\deploy\PbixWebPublisherTask.ps1 -Action Status
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidateSet("Install", "Start", "Stop", "Restart", "Status", "Uninstall", "Monitor")]
    [string]$Action,

    # Carpeta de la API (por defecto, la carpeta que contiene a deploy\).
    [string]$InstallPath = "",

    [string]$TaskName = "PbixWebPublisher",

    # Cuenta de Windows que ejecuta la API. Necesita modificar la carpeta de la API, incluidas .cache y .secrets.
    [string]$RunAsUser = "$env:USERDOMAIN\$env:USERNAME",

    [ValidateRange(1, 60)]
    [int]$WatchdogMinutes = 5,

    [ValidateRange(10, 600)]
    [int]$HealthTimeoutSeconds = 90
)

$ErrorActionPreference = "Stop"
if (-not $InstallPath) {
    # En Windows PowerShell 5.1, $PSScriptRoot no está disponible en los valores por defecto de param().
    $scriptFolder = $PSScriptRoot
    if (-not $scriptFolder) { $scriptFolder = Split-Path -Parent $MyInvocation.MyCommand.Path }
    $InstallPath = Split-Path -Parent $scriptFolder
}
$InstallPath = (Resolve-Path -LiteralPath $InstallPath).Path
$ScriptFile = $PSCommandPath
if (-not $ScriptFile) { $ScriptFile = $MyInvocation.MyCommand.Path }
$MonitorTaskName = "$TaskName-Monitor"
$MonitorFailuresToRestart = 3      # revisiones seguidas sin respuesta antes de reiniciar
$MonitorGraceMinutes = 3           # margen tras el arranque antes de evaluar
$PythonExe = Join-Path $InstallPath ".venv\Scripts\python.exe"
$ConfigFile = Join-Path $InstallPath "config.json"
$SourceDir = Join-Path $InstallPath "src"

function Write-Step([string]$Text) {
    Write-Host ""
    Write-Host "== $Text" -ForegroundColor Cyan
}

function Test-Administrator {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    return (New-Object Security.Principal.WindowsPrincipal $identity).IsInRole(
        [Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Assert-Administrator {
    if (-not (Test-Administrator)) {
        throw "Ejecute PowerShell como administrador (clic derecho > Ejecutar como administrador)."
    }
}

function Get-ApiSettings {
    $config = Get-Content -LiteralPath $ConfigFile -Raw -Encoding UTF8 | ConvertFrom-Json
    $port = 8443
    $scheme = "http"
    if ($config.api) {
        if ($config.api.port) { $port = [int]$config.api.port }
        if ($config.api.sslCertFile) { $scheme = "https" }
    }
    $logFile = Join-Path $InstallPath "logs\api.log"
    if ($config.logging -and ($config.logging.PSObject.Properties.Name -contains "file")) {
        $logFile = $null
        if ($config.logging.file) {
            $logFile = [string]$config.logging.file
            if (-not [System.IO.Path]::IsPathRooted($logFile)) { $logFile = Join-Path $InstallPath $logFile }
        }
    }
    return [pscustomobject]@{
        HealthUrl = "${scheme}://127.0.0.1:$port/api/v1/health"
        LogFile   = $logFile
    }
}

function Get-ApiProcess {
    # Incluye el proceso del entorno virtual y el intérprete que este inicia.
    Get-CimInstance -ClassName Win32_Process -Filter "Name = 'python.exe' OR Name = 'pythonw.exe'" |
        Where-Object {
            $_.CommandLine -and
            $_.CommandLine.IndexOf($ConfigFile, [StringComparison]::OrdinalIgnoreCase) -ge 0 -and
            $_.CommandLine -match '\sserve(\s|$)'
        }
}

function Get-Health {
    param([string]$Url, [int]$TimeoutSec = 5)
    try {
        # Se decodifica como UTF-8: Windows PowerShell 5.1 asume ISO-8859-1 si la respuesta no indica el juego de caracteres.
        $response = Invoke-WebRequest -Uri $Url -TimeoutSec $TimeoutSec -UseBasicParsing
        $text = [System.Text.Encoding]::UTF8.GetString($response.RawContentStream.ToArray())
        return $text | ConvertFrom-Json
    } catch {
        return $null
    }
}

function Wait-ApiHealth {
    $url = (Get-ApiSettings).HealthUrl
    Write-Host "Esperando a que la API responda en $url ..."
    $deadline = (Get-Date).AddSeconds($HealthTimeoutSeconds)
    while ((Get-Date) -lt $deadline) {
        $health = Get-Health -Url $url
        if ($health) {
            Write-Host "La API responde (versión $($health.version), estado $($health.status))." -ForegroundColor Green
            return $true
        }
        Start-Sleep -Seconds 3
    }
    Write-Warning "La API no respondió en $HealthTimeoutSeconds segundos. Revise el log con -Action Status."
    return $false
}

function Get-Task {
    Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
}

function Format-TaskResult([long]$Code) {
    $known = @{
        "0"        = "Correcto"
        "1"        = "La API terminó con error: revise el log"
        "3"        = "Ya había otra instancia de la API en ejecución"
        "267009"   = "En ejecución"
        "267011"   = "Aún no se ha ejecutado"
        "267014"   = "Detenida por el usuario"
        "2147942402" = "No se encontró el programa: revise la ruta de .venv\Scripts\python.exe"
        "2147943726" = "Usuario o contraseña incorrectos de la cuenta de la tarea: vuelva a ejecutar -Action Install"
        "2147943785" = "La cuenta no tiene el derecho 'Iniciar sesión como proceso por lotes'"
        "2147943730" = "La contraseña de la cuenta de la tarea venció: cámbiela y vuelva a ejecutar -Action Install"
        "2147943787" = "La cuenta de la tarea está deshabilitada o bloqueada"
        "2147946720" = "Revisión ignorada: la API ya estaba en ejecución (normal)"
        "3221225786" = "Detenida (proceso terminado)"
    }
    $text = "Código no reconocido"
    if ($known.ContainsKey([string]$Code)) { $text = $known[[string]$Code] }
    return ("{0} (0x{1:X})" -f $text, $Code)
}

function Get-MonitorTask {
    Get-ScheduledTask -TaskName $MonitorTaskName -ErrorAction SilentlyContinue
}

function New-WatchdogTrigger {
    $trigger = New-ScheduledTaskTrigger -Daily -At "00:00"
    $trigger.Repetition = (New-ScheduledTaskTrigger -Once -At "00:00" `
        -RepetitionInterval (New-TimeSpan -Minutes $WatchdogMinutes) -RepetitionDuration (New-TimeSpan -Days 1)).Repetition
    # La revisión periódica solo actúa si hace falta: nunca debe detener la API al cerrar el día.
    $trigger.Repetition.StopAtDurationEnd = $false
    return $trigger
}

function Get-LaunchError([datetime]$Since) {
    try {
        $launchEvent = Get-WinEvent -FilterHashtable @{
            LogName = "Microsoft-Windows-TaskScheduler/Operational"; Id = 101, 104; StartTime = $Since
        } -ErrorAction Stop | Where-Object { $_.Message -like "*\$TaskName*" } | Select-Object -First 1
    } catch {
        $launchEvent = $null
    }
    if ($launchEvent -and $launchEvent.Message -match '(\d{9,10})') {
        return "Motivo: " + (Format-TaskResult ([long]$Matches[1]))
    }
    $info = Get-ScheduledTaskInfo -TaskName $TaskName
    return ("Último resultado: {0}. Para ver el motivo exacto, active el historial con: " -f (Format-TaskResult $info.LastTaskResult)) +
        "wevtutil set-log Microsoft-Windows-TaskScheduler/Operational /enabled:true"
}

function Stop-ApiProcess {
    foreach ($process in @(Get-ApiProcess)) {
        Write-Host "Terminando el proceso $($process.ProcessId) ..."
        try {
            Invoke-CimMethod -InputObject $process -MethodName Terminate | Out-Null
        } catch {
            # El proceso ya terminó (p. ej. el intérprete al cerrarse el proceso del entorno virtual).
            Write-Verbose "El proceso $($process.ProcessId) ya había terminado."
        }
    }
}

function Write-MonitorLog([string]$Text) {
    $logFolder = Join-Path $InstallPath "logs"
    New-Item -ItemType Directory -Force -Path $logFolder | Out-Null
    $file = Join-Path $logFolder "monitor.log"
    if ((Test-Path -LiteralPath $file) -and (Get-Item -LiteralPath $file).Length -gt 1MB) {
        $tail = Get-Content -LiteralPath $file -Tail 200 -Encoding UTF8
        Set-Content -LiteralPath $file -Value $tail -Encoding UTF8
    }
    Add-Content -LiteralPath $file -Value ("{0:yyyy-MM-dd HH:mm:ss} {1}" -f (Get-Date), $Text) -Encoding UTF8
}

function Invoke-Monitor {
    # Se ejecuta cada pocos minutos con la cuenta de la API. Solo actúa si el proceso existe pero no responde:
    # si no hay proceso, la revisión periódica de la tarea principal ya se encarga de iniciarlo.
    $stateFile = Join-Path $InstallPath "data\monitor_failures.txt"
    $processes = @(Get-ApiProcess)
    if ($processes.Count -eq 0) {
        Set-Content -LiteralPath $stateFile -Value 0 -ErrorAction SilentlyContinue
        return
    }
    $newest = ($processes | Sort-Object CreationDate -Descending | Select-Object -First 1).CreationDate
    if ($newest -and ((Get-Date) - $newest).TotalMinutes -lt $MonitorGraceMinutes) { return }
    if (Get-Health -Url (Get-ApiSettings).HealthUrl -TimeoutSec 15) {
        Set-Content -LiteralPath $stateFile -Value 0 -ErrorAction SilentlyContinue
        return
    }
    $failures = 1
    if (Test-Path -LiteralPath $stateFile) { $failures = [int](Get-Content -LiteralPath $stateFile -TotalCount 1) + 1 }
    if ($failures -lt $MonitorFailuresToRestart) {
        Set-Content -LiteralPath $stateFile -Value $failures
        Write-MonitorLog "La API está en ejecución pero no respondió a /health ($failures de $MonitorFailuresToRestart)."
        return
    }
    Write-MonitorLog "La API no respondió en $MonitorFailuresToRestart revisiones seguidas: se termina el proceso para que la tarea la reinicie."
    Stop-ApiProcess
    Set-Content -LiteralPath $stateFile -Value 0
}

function Stop-Api {
    if (Get-MonitorTask) { Disable-ScheduledTask -TaskName $MonitorTaskName | Out-Null }
    $task = Get-Task
    if ($task) {
        if ($task.State -ne "Disabled") { Disable-ScheduledTask -TaskName $TaskName | Out-Null }
        Stop-ScheduledTask -TaskName $TaskName
    }
    Start-Sleep -Seconds 2
    Stop-ApiProcess
    Start-Sleep -Seconds 1
    if (@(Get-ApiProcess).Count -gt 0) { throw "No se pudo detener la API: revise el Administrador de tareas." }
    Write-Host "La API está detenida y las tareas deshabilitadas (use -Action Start para reanudar)." -ForegroundColor Green
}

function Start-Api {
    if (-not (Get-Task)) { throw "La tarea '$TaskName' no existe. Ejecute primero -Action Install." }
    Enable-ScheduledTask -TaskName $TaskName | Out-Null
    if (Get-MonitorTask) { Enable-ScheduledTask -TaskName $MonitorTaskName | Out-Null }
    $since = (Get-Date).AddSeconds(-2)
    Start-ScheduledTask -TaskName $TaskName
    $deadline = (Get-Date).AddSeconds(20)
    while ((Get-Date) -lt $deadline -and @(Get-ApiProcess).Count -eq 0) { Start-Sleep -Seconds 2 }
    if (@(Get-ApiProcess).Count -eq 0) {
        Write-Warning ("Windows no inició la API. " + (Get-LaunchError -Since $since))
        return
    }
    [void](Wait-ApiHealth)
}

function Test-Configuration {
    foreach ($path in @($PythonExe, $ConfigFile, (Join-Path $SourceDir "pbixpublisher"))) {
        if (-not (Test-Path -LiteralPath $path)) { throw "No se encontró $path" }
    }
    Push-Location -LiteralPath $SourceDir
    try {
        & $PythonExe -m pbixpublisher --config $ConfigFile check-config
        $exitCode = $LASTEXITCODE
    } finally {
        Pop-Location
    }
    if ($exitCode -ne 0) { throw "config.json no es válido: corrija el error indicado arriba." }
}

function Install-Task {
    Assert-Administrator
    Write-Step "Validando la instalación y config.json"
    Test-Configuration
    if (@(Get-ApiProcess).Count -gt 0) {
        throw "La API ya se está ejecutando (p. ej. en una consola con 'serve'). Ciérrela antes de instalar la tarea."
    }

    Write-Step "Cuenta que ejecutará la API: $RunAsUser"
    $credential = Get-Credential -UserName $RunAsUser -Message "Contraseña de $RunAsUser. El Programador de tareas la guarda cifrada; no se escribe en ningún archivo."
    if (-not $credential) { throw "Instalación cancelada." }

    Write-Step "Registrando la tarea '$TaskName'"
    $action = New-ScheduledTaskAction -Execute $PythonExe `
        -Argument "-m pbixpublisher --config `"$ConfigFile`" serve" -WorkingDirectory $SourceDir
    $atStartup = New-ScheduledTaskTrigger -AtStartup
    $atStartup.Delay = "PT1M"
    $watchdog = New-WatchdogTrigger
    $settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
        -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew `
        -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -Priority 5
    $plainPassword = $credential.GetNetworkCredential().Password
    try {
        Register-ScheduledTask -TaskName $TaskName -Force -Action $action -Trigger @($atStartup, $watchdog) `
            -Settings $settings -User $credential.UserName -Password $plainPassword -RunLevel Limited `
            -Description "PbixWebPublisher: API para publicar .pbix de SharePoint en Power BI. Administrar con deploy\PbixWebPublisherTask.ps1." |
            Out-Null
        $monitorAction = New-ScheduledTaskAction -Execute "powershell.exe" -WorkingDirectory $InstallPath -Argument (
            "-NoProfile -NonInteractive -ExecutionPolicy Bypass -File `"$ScriptFile`" -Action Monitor " +
            "-InstallPath `"$InstallPath`" -TaskName `"$TaskName`"")
        $monitorSettings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
            -ExecutionTimeLimit (New-TimeSpan -Minutes 2) -MultipleInstances IgnoreNew
        Register-ScheduledTask -TaskName $MonitorTaskName -Force -Action $monitorAction -Trigger (New-WatchdogTrigger) `
            -Settings $monitorSettings -User $credential.UserName -Password $plainPassword -RunLevel Limited `
            -Description "PbixWebPublisher: reinicia la API si está en ejecución pero no responde a /health." |
            Out-Null
    } finally {
        $plainPassword = $null
    }
    Write-Host "Tareas registradas: la API arranca con el equipo, se revisa cada $WatchdogMinutes minutos y el monitor la reinicia si deja de responder." -ForegroundColor Green

    Write-Step "Iniciando la API"
    Start-Api
    Show-Status
}

function Show-Status {
    Write-Step "Tarea programada"
    $task = Get-Task
    if (-not $task) {
        Write-Host "La tarea '$TaskName' no existe."
    } else {
        $info = Get-ScheduledTaskInfo -TaskName $TaskName
        $lastRun = "Nunca"
        if ($info.LastRunTime -and $info.LastRunTime.Year -gt 2000) { $lastRun = $info.LastRunTime }
        $monitor = Get-MonitorTask
        $monitorState = "No instalado (ejecute -Action Install)"
        if ($monitor) { $monitorState = [string]$monitor.State }
        [pscustomobject]@{
            Tarea           = $TaskName
            Estado          = [string]$task.State
            Cuenta          = $task.Principal.UserId
            UltimaEjecucion = $lastRun
            UltimoResultado = Format-TaskResult $info.LastTaskResult
            ProximaRevision = $info.NextRunTime
            Monitor         = $monitorState
        } | Format-List | Out-String | Write-Host
    }

    Write-Step "Proceso de la API"
    $processes = @(Get-ApiProcess)
    if ($processes.Count -eq 0) {
        Write-Host "No hay ningún proceso de la API en ejecución."
    } else {
        $processes | Select-Object ProcessId, CreationDate, ExecutablePath | Format-Table -AutoSize |
            Out-String -Width 200 | Write-Host
    }

    $apiSettings = Get-ApiSettings
    Write-Step "Salud de la API ($($apiSettings.HealthUrl))"
    $health = Get-Health -Url $apiSettings.HealthUrl
    if ($health) {
        $health | ConvertTo-Json -Depth 5 | Write-Host
    } else {
        Write-Host "La API no responde."
    }

    if ($apiSettings.LogFile -and (Test-Path -LiteralPath $apiSettings.LogFile)) {
        Write-Step "Últimas líneas del log ($($apiSettings.LogFile))"
        Get-Content -LiteralPath $apiSettings.LogFile -Tail 15 -Encoding UTF8 | ForEach-Object { Write-Host $_ }
    }
    $monitorLog = Join-Path $InstallPath "logs\monitor.log"
    if (Test-Path -LiteralPath $monitorLog) {
        Write-Step "Últimas acciones del monitor ($monitorLog)"
        Get-Content -LiteralPath $monitorLog -Tail 5 -Encoding UTF8 | ForEach-Object { Write-Host $_ }
    }
}

switch ($Action) {
    "Install"   { Install-Task }
    "Start"     { Assert-Administrator; Start-Api }
    "Stop"      { Assert-Administrator; Stop-Api }
    "Restart"   { Assert-Administrator; Stop-Api; Start-Api }
    "Status"    { Show-Status }
    "Monitor"   { Invoke-Monitor }
    "Uninstall" {
        Assert-Administrator
        if (Get-Task) {
            Stop-Api
            Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
            if (Get-MonitorTask) { Unregister-ScheduledTask -TaskName $MonitorTaskName -Confirm:$false }
            Write-Host "Tareas '$TaskName' y '$MonitorTaskName' eliminadas." -ForegroundColor Green
        } else {
            Write-Host "La tarea '$TaskName' no existe."
        }
    }
}
