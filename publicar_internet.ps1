# Publica el sistema en internet con un túnel de Cloudflare, en un solo paso.
# 1) Comprueba MySQL  2) abre el túnel y lee su dirección  3) autoriza esa dirección
# 4) (re)inicia el backend  5) muestra la dirección y la guarda en backend/data/direccion-publica.txt
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$python = Join-Path $PSScriptRoot 'backend/.venv/Scripts/python.exe'
$envFile = Join-Path $PSScriptRoot 'backend/.env'
$datos = Join-Path $PSScriptRoot 'backend/data'
$cloudflared = (Get-Command cloudflared -ErrorAction SilentlyContinue).Source
if (-not $cloudflared) { $cloudflared = 'C:\Program Files (x86)\cloudflared\cloudflared.exe' }
if (-not (Test-Path -LiteralPath $cloudflared)) { throw 'No se encuentra cloudflared. Instálalo con: winget install --id Cloudflare.cloudflared' }

Write-Host '1/5 Comprobando MySQL...'
& $python -c "import sys;sys.path.insert(0,'backend');from mysql_db import conexion; c=conexion();s=c.__enter__();s.execute('SELECT 1');c.__exit__(None,None,None)" 2>$null
if ($LASTEXITCODE -ne 0) { throw 'MySQL no responde. En XAMPP pulsa Stop y luego Start en MySQL, y vuelve a ejecutar este archivo.' }

Write-Host '2/5 Abriendo el túnel de Cloudflare...'
Get-Process cloudflared -ErrorAction SilentlyContinue | Stop-Process -Force
$logTunel = Join-Path $datos 'tunel.log'
Remove-Item -LiteralPath $logTunel -ErrorAction SilentlyContinue
# QUIC (UDP): el antivirus intercepta TLS por TCP y con http2 el túnel falla («certificate signed by unknown authority»).
Start-Process -FilePath $cloudflared -ArgumentList 'tunnel','--no-autoupdate','--protocol','quic','--logfile',"`"$logTunel`"",'--url','http://127.0.0.1:8001' -WindowStyle Hidden | Out-Null
$direccion = $null
for ($i = 0; $i -lt 60 -and -not $direccion; $i++) {
    Start-Sleep -Seconds 1
    if (Test-Path -LiteralPath $logTunel) {
        $m = Select-String -LiteralPath $logTunel -Pattern 'https://[a-z0-9-]+\.trycloudflare\.com' | Select-Object -First 1
        if ($m) { $direccion = $m.Matches[0].Value }
    }
}
if (-not $direccion) { throw "Cloudflare no entregó una dirección. Revisa tu internet y $logTunel." }

Write-Host '3/5 Autorizando la dirección en la configuración...'
$locales = 'http://127.0.0.1:5173,http://127.0.0.1:5174,http://127.0.0.1:8001,http://localhost:5173,http://localhost:5174,http://localhost:8001'
$lineas = @(Get-Content -LiteralPath $envFile -Encoding UTF8 | Where-Object { $_ -notmatch '^ARCHIVO_ORIGENES=' })
$lineas += "ARCHIVO_ORIGENES=$locales,$direccion"
[IO.File]::WriteAllLines($envFile, [string[]]$lineas, [Text.UTF8Encoding]::new($false))  # sin BOM: python-dotenv lo necesita así

Write-Host '4/5 Reiniciando el backend...'
Get-NetTCPConnection -LocalPort 8001 -State Listen -ErrorAction SilentlyContinue |
    ForEach-Object { Stop-Process -Id $_.OwningProcess -Force -ErrorAction SilentlyContinue }
Start-Sleep -Seconds 2
Start-Process -FilePath $python -ArgumentList '-m','uvicorn','app:app','--app-dir','backend','--host','127.0.0.1','--port','8001','--no-server-header' -WorkingDirectory $PSScriptRoot -WindowStyle Hidden -RedirectStandardOutput (Join-Path $datos 'backend-salida.log') -RedirectStandardError (Join-Path $datos 'backend-error.log') | Out-Null

Write-Host '5/5 Esperando a que la dirección responda (hasta 2 minutos)...'
$listo = $false
for ($i = 0; $i -lt 60 -and -not $listo; $i++) {
    Start-Sleep -Seconds 2
    try { $r = Invoke-WebRequest -Uri "$direccion/api/vivo" -UseBasicParsing -TimeoutSec 5; $listo = $r.StatusCode -eq 200 } catch {}
}
Set-Content -LiteralPath (Join-Path $datos 'direccion-publica.txt') -Value $direccion -Encoding UTF8
Write-Host ''
if ($listo) { Write-Host '  EL SISTEMA ESTÁ EN INTERNET:' -ForegroundColor Green }
else { Write-Host '  Túnel abierto; la dirección puede tardar un poco más en responder:' -ForegroundColor Yellow }
Write-Host "  $direccion" -ForegroundColor Cyan
Write-Host ''
Write-Host '  Comparte esa dirección con el personal. Cambia cada vez que se ejecuta este archivo.'
Write-Host '  No apagues ni suspendas la PC. Para detener todo: cierra cloudflared y el backend o reinicia la PC.'
Set-Clipboard -Value $direccion -ErrorAction SilentlyContinue
Start-Process $direccion
