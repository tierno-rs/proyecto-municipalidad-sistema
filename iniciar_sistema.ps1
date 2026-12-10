$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot

$python = Join-Path $PSScriptRoot 'backend/.venv/Scripts/python.exe'
if (-not (Test-Path -LiteralPath $python)) {
    throw 'No se encuentra el entorno Python del backend.'
}

# Comprobar la conexión real antes de abrir los servidores.
& $python -c "import sys;sys.path.insert(0,'backend');from mysql_db import conexion; c=conexion();s=c.__enter__();s.execute('SELECT 1');c.__exit__(None,None,None)"
if ($LASTEXITCODE -ne 0) {
    throw 'MySQL no está disponible. Inicia MySQL en XAMPP y vuelve a ejecutar este archivo.'
}

function Puerto-Abierto([int]$puerto) {
    $cliente = [Net.Sockets.TcpClient]::new()
    try { $cliente.Connect('127.0.0.1', $puerto); return $true }
    catch { return $false }
    finally { $cliente.Dispose() }
}

$logs = Join-Path $PSScriptRoot 'backend/data'
if (-not (Puerto-Abierto 8001)) {
    Start-Process -FilePath $python -ArgumentList '-m','uvicorn','app:app','--app-dir','backend','--host','127.0.0.1','--port','8001','--no-server-header' -WorkingDirectory $PSScriptRoot -WindowStyle Hidden -RedirectStandardOutput (Join-Path $logs 'backend-salida.log') -RedirectStandardError (Join-Path $logs 'backend-error.log') | Out-Null
}
if (-not (Puerto-Abierto 5174)) {
    Start-Process -FilePath 'cmd.exe' -ArgumentList '/c','npm.cmd run dev -- --port 5174' -WorkingDirectory (Join-Path $PSScriptRoot 'frontend') -WindowStyle Hidden -RedirectStandardOutput (Join-Path $logs 'frontend-salida.log') -RedirectStandardError (Join-Path $logs 'frontend-error.log') | Out-Null
}
for ($intento = 0; $intento -lt 30; $intento++) {
    if ((Puerto-Abierto 8001) -and (Puerto-Abierto 5174)) {
        Write-Host 'Sistema disponible en http://127.0.0.1:5174'
        exit 0
    }
    Start-Sleep -Seconds 1
}
throw 'No se pudieron iniciar los servidores. Revisa backend/data/backend-error.log y frontend-error.log.'
