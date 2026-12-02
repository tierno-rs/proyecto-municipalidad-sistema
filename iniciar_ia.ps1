param([string]$Modelo = 'gemma3:4b')
$ErrorActionPreference = 'Stop'
$raizSistema = $PSScriptRoot
$rutaPrograma = Join-Path $env:LOCALAPPDATA 'Programs\Ollama\ollama.exe'
$comandoOllama = Get-Command ollama -ErrorAction SilentlyContinue
if ($comandoOllama) { $rutaPrograma = $comandoOllama.Source }
if (-not (Test-Path -LiteralPath $rutaPrograma)) {
    throw 'Falta instalar Ollama desde https://ollama.com/download/windows'
}
$env:OLLAMA_NO_CLOUD = '1'
$env:OLLAMA_HOST = '127.0.0.1:11434'
$env:OLLAMA_NUM_PARALLEL = '1'
$rutaRegistro = Join-Path $raizSistema 'backend\data\ia'
New-Item -ItemType Directory -Force -Path $rutaRegistro | Out-Null
try { $null = Invoke-RestMethod http://127.0.0.1:11434/api/tags -TimeoutSec 3 }
catch {
    Start-Process -FilePath $rutaPrograma -ArgumentList 'serve' -WindowStyle Hidden `
        -RedirectStandardOutput (Join-Path $rutaRegistro 'ollama-salida.log') `
        -RedirectStandardError (Join-Path $rutaRegistro 'ollama-error.log') | Out-Null
    $servidorListo = $false
    for ($intentoIA=0; $intentoIA -lt 30; $intentoIA++) {
        Start-Sleep -Seconds 1
        try { $null = Invoke-RestMethod http://127.0.0.1:11434/api/tags -TimeoutSec 2; $servidorListo = $true; break }
        catch { }
    }
    if (-not $servidorListo) { throw 'Ollama no pudo iniciar. Consulta backend/data/ia/ollama-error.log.' }
}
$modelosIA = Invoke-RestMethod http://127.0.0.1:11434/api/tags -TimeoutSec 5
if (-not ($modelosIA.models | Where-Object name -EQ $Modelo)) {
    Write-Output "Descargando modelo local $Modelo. Puede tardar según tu conexión."
    & $rutaPrograma pull $Modelo
    if ($LASTEXITCODE -ne 0) { throw 'No se pudo descargar el modelo. Puedes ejecutar este script otra vez para reanudar.' }
}
Write-Output "IA local lista: $Modelo en http://127.0.0.1:11434"
