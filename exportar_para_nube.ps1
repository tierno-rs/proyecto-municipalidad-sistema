# Prepara la carpeta «migracion» con todo lo que el servidor necesita del equipo actual:
#   - sgd_tamburco.sql : copia completa de la base de datos (fichas, usuarios, historial).
#   - pdf.tar          : los PDF originales (backend\data\pdf).
#   - huellas.txt      : SHA-256 de ambos, para comprobar que llegaron completos.
# Uso (desde la carpeta del proyecto):  .\exportar_para_nube.ps1
# MySQL pedirá su contraseña: escríbela tú en la terminal (no se guarda en ningún archivo).
param(
    [string]$Base = 'sgd_tamburco',
    [string]$Usuario = 'root',
    [string]$MysqlDump = 'C:\xampp\mysql\bin\mysqldump.exe'
)
$ErrorActionPreference = 'Stop'
$raiz = Split-Path -Parent $MyInvocation.MyCommand.Path
$destino = Join-Path $raiz 'migracion'
$pdf = Join-Path $raiz 'backend\data\pdf'

if (-not (Test-Path $MysqlDump)) { throw "No se encontró mysqldump en $MysqlDump. Indica la ruta con -MysqlDump." }
if (-not (Test-Path $pdf)) { throw "No se encontró la carpeta de PDF: $pdf" }
New-Item -ItemType Directory -Force $destino | Out-Null

Write-Host '1/3 Copiando la base de datos (MySQL pedirá la contraseña)...' -ForegroundColor Cyan
Write-Host '    Para una copia coherente, detén el backend antes (Ctrl+C en su terminal).'
$sql = Join-Path $destino "$Base.sql"
& $MysqlDump -u $Usuario -p --single-transaction --quick --routines --triggers --hex-blob `
    --default-character-set=utf8mb4 --result-file="$sql" $Base
if ($LASTEXITCODE -ne 0) { throw 'mysqldump terminó con error; revisa el usuario y la contraseña.' }

Write-Host '2/3 Empaquetando los PDF (puede tardar unos minutos)...' -ForegroundColor Cyan
$tar = Join-Path $destino 'pdf.tar'
& tar.exe -cf "$tar" -C (Join-Path $raiz 'backend\data') pdf
if ($LASTEXITCODE -ne 0) { throw 'No se pudo empaquetar la carpeta de PDF.' }

Write-Host '3/3 Calculando huellas...' -ForegroundColor Cyan
$cantidad = (Get-ChildItem $pdf -File).Count
$lineas = foreach ($archivo in @($sql, $tar)) {
    $h = Get-FileHash $archivo -Algorithm SHA256
    '{0}  {1}' -f $h.Hash.ToLower(), (Split-Path $archivo -Leaf)
}
$lineas | Set-Content -Encoding ascii (Join-Path $destino 'huellas.txt')
"PDF: $cantidad" | Add-Content -Encoding ascii (Join-Path $destino 'huellas.txt')

Get-ChildItem $destino | Select-Object Name, @{n='MB'; e={[math]::Round($_.Length / 1MB, 1)}} | Format-Table
Write-Host "Listo. Sube la carpeta '$destino' al servidor (junto al proyecto) y ejecuta allí: sh importar_en_servidor.sh" -ForegroundColor Green
Write-Host 'Contiene datos personales: transfiérela solo por un canal seguro (scp/sftp) y bórrala del servidor al terminar.'
