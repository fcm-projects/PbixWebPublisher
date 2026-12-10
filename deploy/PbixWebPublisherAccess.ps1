#Requires -Version 5.1
<#
.SYNOPSIS
    Define desde qué equipos de la red corporativa se puede usar la API.

.DESCRIPTION
    Aplica la misma lista en las dos capas de protección:
    - api.allowedClientIps en config.json: la API la relee sola en unos segundos, sin reiniciar;
    - la regla "PbixWebPublisher API" del Firewall de Windows, para el puerto de api.port.
    La puerta de enlace, instalada en el mismo servidor, siempre tiene acceso (127.0.0.1, ::1 y las IP
    del propio servidor, que la API detecta sola).

    Modos:
      Lista       Solo los equipos de $EquiposAutorizados (se editan en este archivo, más abajo).
      RedInterna  Toda la red interna ($RedInterna).
      SoloLocal   Solo el propio servidor (la puerta de enlace); se deshabilita la regla del firewall.
      Ver         Muestra la configuración actual sin cambiar nada.

    Para que la API acepte conexiones de la red, api.host debe ser "0.0.0.0" en config.json
    (ese cambio sí requiere -Action Restart en PbixWebPublisherTask.ps1).

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\deploy\PbixWebPublisherAccess.ps1 -Mode Lista

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\deploy\PbixWebPublisherAccess.ps1 -Mode RedInterna
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidateSet("Lista", "RedInterna", "SoloLocal", "Ver")]
    [string]$Mode,

    # Carpeta de la API (por defecto, la carpeta que contiene a deploy\).
    [string]$InstallPath = ""
)

# ============================ VALORES A MANTENER ============================
# Modo Lista: IP sueltas o rangos CIDR de los equipos autorizados.
$EquiposAutorizados = @(
    "192.168.10.25"    # PC de administración de TI
    "192.168.20.0/24"     # Conexiones por VPN: la IP asignada varía dentro de este rango
)

# Modo RedInterna: rango de toda la red interna.
$RedInterna = @(
    "192.168.0.0/16"
)
# ===========================================================================

$ErrorActionPreference = "Stop"
if (-not $InstallPath) {
    $scriptFolder = $PSScriptRoot
    if (-not $scriptFolder) { $scriptFolder = Split-Path -Parent $MyInvocation.MyCommand.Path }
    $InstallPath = Split-Path -Parent $scriptFolder
}
$InstallPath = (Resolve-Path -LiteralPath $InstallPath).Path
$PythonExe = Join-Path $InstallPath ".venv\Scripts\python.exe"
$ConfigFile = Join-Path $InstallPath "config.json"
$SourceDir = Join-Path $InstallPath "src"
$RuleName = "PbixWebPublisher API"

function Write-Step([string]$Text) {
    Write-Host ""
    Write-Host "== $Text" -ForegroundColor Cyan
}

function Test-Administrator {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    return (New-Object Security.Principal.WindowsPrincipal $identity).IsInRole(
        [Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Get-ApiConfig {
    return (Get-Content -LiteralPath $ConfigFile -Raw -Encoding UTF8 | ConvertFrom-Json).api
}

function Get-ApiPort {
    $api = Get-ApiConfig
    if ($api -and $api.port) { return [int]$api.port }
    return 8443
}

function Set-AllowedClientIps([string[]]$Networks) {
    # Se edita con Python para conservar el formato UTF-8 sin BOM que espera la API.
    $backup = Get-Content -LiteralPath $ConfigFile -Raw -Encoding UTF8
    $code = "import json,sys; p=sys.argv[1]; d=json.load(open(p,encoding='utf-8')); " +
        "d.setdefault('api',{})['allowedClientIps']=sys.argv[2:]; " +
        "f=open(p,'w',encoding='utf-8',newline='\n'); f.write(json.dumps(d,ensure_ascii=False,indent=2)+'\n'); f.close()"
    & $PythonExe -c $code $ConfigFile @Networks
    if ($LASTEXITCODE -ne 0) { throw "No se pudo actualizar config.json." }

    Push-Location -LiteralPath $SourceDir
    try {
        & $PythonExe -m pbixpublisher --config $ConfigFile check-config | Out-Null
        $exitCode = $LASTEXITCODE
    } finally {
        Pop-Location
    }
    if ($exitCode -ne 0) {
        [System.IO.File]::WriteAllText($ConfigFile, $backup, (New-Object System.Text.UTF8Encoding $false))
        throw "La lista no es válida (revise el formato de las IP o rangos). config.json quedó como estaba."
    }
}

function Set-FirewallRule([string[]]$Networks) {
    $port = Get-ApiPort
    if (Get-NetFirewallRule -DisplayName $RuleName -ErrorAction SilentlyContinue) {
        Set-NetFirewallRule -DisplayName $RuleName -Direction Inbound -Protocol TCP -LocalPort $port `
            -RemoteAddress $Networks -Action Allow -Profile Domain, Private -Enabled True
    } else {
        New-NetFirewallRule -DisplayName $RuleName -Direction Inbound -Protocol TCP -LocalPort $port `
            -RemoteAddress $Networks -Action Allow -Profile Domain, Private `
            -Description "PbixWebPublisher: acceso a la API desde los equipos autorizados. Administrar con deploy\PbixWebPublisherAccess.ps1." |
            Out-Null
    }
}

function Show-Access {
    $api = Get-ApiConfig
    Write-Step "config.json"
    Write-Host ("api.host: {0}" -f $api.host)
    if ($api.allowedClientIps -and @($api.allowedClientIps).Count -gt 0) {
        Write-Host ("api.allowedClientIps: {0}" -f (@($api.allowedClientIps) -join ", "))
    } else {
        Write-Host "api.allowedClientIps: (vacía: sin restricción de IP)"
    }

    Write-Step "Firewall de Windows (regla '$RuleName')"
    $rule = Get-NetFirewallRule -DisplayName $RuleName -ErrorAction SilentlyContinue
    if ($rule) {
        $addresses = ($rule | Get-NetFirewallAddressFilter).RemoteAddress -join ", "
        $ports = ($rule | Get-NetFirewallPortFilter).LocalPort -join ", "
        Write-Host ("Habilitada: {0} | Puerto: {1} | Perfiles: {2} | Origen: {3}" -f $rule.Enabled, $ports, $rule.Profile, $addresses)
    } else {
        Write-Host "La regla no existe (sin acceso desde la red)."
    }

    Write-Step "Perfil de la red del servidor"
    Get-NetConnectionProfile | ForEach-Object {
        $note = ""
        if ([string]$_.NetworkCategory -eq "Public") { $note = "  <- la regla no aplica en redes públicas" }
        Write-Host ("{0}: {1}{2}" -f $_.InterfaceAlias, $_.NetworkCategory, $note)
    }

    Write-Step "Reglas de Python que podrían abrir el puerto a todos"
    $pythonRules = @(Get-NetFirewallApplicationFilter -ErrorAction SilentlyContinue |
        Where-Object { $_.Program -like "*python*" } | Get-NetFirewallRule -ErrorAction SilentlyContinue |
        Where-Object { $_.Enabled -eq "True" -and $_.Direction -eq "Inbound" -and $_.Action -eq "Allow" })
    if ($pythonRules.Count -eq 0) {
        Write-Host "Ninguna."
    } else {
        $pythonRules | ForEach-Object { Write-Warning ("Regla '{0}' permite Python desde cualquier origen: deshabilítela." -f $_.DisplayName) }
    }
}

if ($Mode -ne "Ver") {
    if (-not (Test-Administrator)) { throw "Ejecute PowerShell como administrador (clic derecho > Ejecutar como administrador)." }
    switch ($Mode) {
        "Lista"      { $networks = $EquiposAutorizados }
        "RedInterna" { $networks = $RedInterna }
        "SoloLocal"  { $networks = @("127.0.0.1") }
    }
    Write-Step "Aplicando el modo $Mode"
    Set-AllowedClientIps $networks
    if ($Mode -eq "SoloLocal") {
        if (Get-NetFirewallRule -DisplayName $RuleName -ErrorAction SilentlyContinue) {
            Disable-NetFirewallRule -DisplayName $RuleName
        }
        Write-Host "Solo el propio servidor (puerta de enlace) puede usar la API." -ForegroundColor Green
    } else {
        Set-FirewallRule $networks
        Write-Host ("Acceso permitido desde: {0} (además del propio servidor)." -f ($networks -join ", ")) -ForegroundColor Green
        if ((Get-ApiConfig).host -ne "0.0.0.0") {
            Write-Warning "api.host no es 0.0.0.0: la API sigue escuchando solo en el servidor. Cámbielo en config.json y ejecute PbixWebPublisherTask.ps1 -Action Restart."
        }
    }
    Write-Host "La API aplica la lista en unos segundos, sin reiniciar."
}
Show-Access
