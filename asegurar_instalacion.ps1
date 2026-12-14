# Asegura la instalación del Archivo Digital en este equipo. Ejecútalo UNA vez, con MySQL encendido en XAMPP.
#   1. Crea el usuario MySQL propio «archivo_app» (con la contraseña que tú elijas) y deja de usar root sin contraseña.
#   2. Guarda los respaldos en otro disco o USB y los cifra con una clave.
#   3. Si se ejecuta como administrador, cierra MySQL, Apache y FileZilla a las redes públicas en el firewall.
# Cada paso pregunta antes de cambiar algo y guarda una copia de backend\.env.
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$env_ruta = Join-Path $PSScriptRoot 'backend\.env'
$python = Join-Path $PSScriptRoot 'backend\.venv\Scripts\python.exe'
$mysql = 'C:\xampp\mysql\bin\mysql.exe'
$utf8 = New-Object System.Text.UTF8Encoding($false)

function Leer-Env {
    if (Test-Path -LiteralPath $env_ruta) { return [IO.File]::ReadAllLines($env_ruta, $utf8) } else { return @() }
}
function Fijar-Env([hashtable]$valores) {
    $lineas = [Collections.Generic.List[string]]::new()
    $pendientes = @{} + $valores
    foreach ($linea in Leer-Env) {
        $clave = ($linea -split '=', 2)[0].Trim()
        if ($pendientes.ContainsKey($clave)) { $lineas.Add("$clave=$($pendientes[$clave])"); $pendientes.Remove($clave) }
        else { $lineas.Add($linea) }
    }
    foreach ($clave in $pendientes.Keys) { $lineas.Add("$clave=$($pendientes[$clave])") }
    [IO.File]::WriteAllLines($env_ruta, $lineas, $utf8)
}
function Texto-Plano([Security.SecureString]$seguro) {
    $ptr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($seguro)
    try { return [Runtime.InteropServices.Marshal]::PtrToStringBSTR($ptr) } finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($ptr) }
}
function Preguntar([string]$texto) { return (Read-Host "$texto (s/n)") -match '^[sS]' }

if (Test-Path -LiteralPath $env_ruta) {
    $copia = "$env_ruta.antes-$(Get-Date -Format 'yyyyMMdd-HHmmss')"
    Copy-Item -LiteralPath $env_ruta -Destination $copia
    Write-Host "Copia de la configuración: $copia" -ForegroundColor DarkGray
}

# ---------------------------------------------------------------- 1. Usuario MySQL propio
Write-Host "`n== 1. Usuario MySQL propio ==" -ForegroundColor Cyan
$usuarioActual = (Leer-Env | Where-Object { $_ -match '^MYSQL_USER=' }) -replace '^MYSQL_USER=', ''
if ($usuarioActual -and $usuarioActual -ne 'root') {
    Write-Host "El sistema ya usa el usuario «$usuarioActual». Se omite este paso."
} elseif (-not (Test-Path -LiteralPath $mysql)) {
    Write-Host "No se encontró $mysql. Ejecuta crear_usuario_mysql.sql a mano (ver sus instrucciones)." -ForegroundColor Yellow
} elseif (Preguntar 'El sistema usa root sin contraseña. ¿Crear el usuario archivo_app?') {
    do {
        $c1 = Texto-Plano (Read-Host 'Contraseña para archivo_app (mínimo 16 caracteres)' -AsSecureString)
        $c2 = Texto-Plano (Read-Host 'Repite la contraseña' -AsSecureString)
        $valida = ($c1 -eq $c2) -and $c1.Length -ge 16 -and $c1 -notmatch '[\s#"]'
        if (-not $valida) { Write-Host 'No coinciden, son menos de 16 caracteres o tienen espacios, # o comillas dobles. Intenta otra vez.' -ForegroundColor Yellow }
    } until ($valida)
    $sqlClave = $c1.Replace('\', '\\').Replace("'", "''")
    $sql = @"
CREATE USER IF NOT EXISTS 'archivo_app'@'localhost' IDENTIFIED BY '$sqlClave';
CREATE USER IF NOT EXISTS 'archivo_app'@'127.0.0.1' IDENTIFIED BY '$sqlClave';
ALTER USER 'archivo_app'@'localhost' IDENTIFIED BY '$sqlClave';
ALTER USER 'archivo_app'@'127.0.0.1' IDENTIFIED BY '$sqlClave';
GRANT SELECT, INSERT, UPDATE, DELETE, CREATE, ALTER, INDEX, REFERENCES ON sgd_tamburco.* TO 'archivo_app'@'localhost', 'archivo_app'@'127.0.0.1';
GRANT ALL PRIVILEGES ON ``archivo\_test\_%``.* TO 'archivo_app'@'localhost', 'archivo_app'@'127.0.0.1';
GRANT ALL PRIVILEGES ON ``archivo\_e2e\_%``.* TO 'archivo_app'@'localhost', 'archivo_app'@'127.0.0.1';
FLUSH PRIVILEGES;
"@
    $sql | & $mysql -u root --protocol=TCP -h 127.0.0.1
    if ($LASTEXITCODE -ne 0) { throw 'MySQL no aceptó la creación del usuario. ¿Está encendido en XAMPP?' }
    # Comprobar que la nueva cuenta entra antes de cambiar la configuración del sistema.
    $env:MYSQL_USER = 'archivo_app'; $env:MYSQL_PASSWORD = $c1
    & $python -c "import sys;sys.path.insert(0,'backend');from mysql_db import conexion`nwith conexion() as s: s.execute('SELECT COUNT(*) FROM documentos')"
    Remove-Item Env:MYSQL_USER, Env:MYSQL_PASSWORD
    if ($LASTEXITCODE -ne 0) { throw 'La cuenta archivo_app no pudo leer la base. No se cambió backend\.env.' }
    Fijar-Env @{ MYSQL_USER = 'archivo_app'; MYSQL_PASSWORD = $c1 }
    $c1 = $null; $c2 = $null
    Write-Host 'Listo: el sistema usará archivo_app. Guarda la contraseña en un lugar seguro.' -ForegroundColor Green
}

# ---------------------------------------------------------------- 2. Respaldos en otro disco y cifrados
Write-Host "`n== 2. Respaldos en otro disco y cifrados ==" -ForegroundColor Cyan
if (Preguntar '¿Configurar la carpeta y el cifrado de los respaldos?') {
    $discoDatos = (Get-Item -LiteralPath $PSScriptRoot).PSDrive.Name
    do {
        $carpeta = (Read-Host 'Carpeta para los respaldos en OTRO disco o USB (ej. D:\respaldos-gerencia)').Trim().Trim('"')
        $disco = if ($carpeta -match '^([A-Za-z]):') { $Matches[1] } else { '' }
        $ok = $disco -and ($disco -ne $discoDatos) -and (Test-Path "$($disco):\")
        if (-not $ok) { Write-Host "Debe ser una unidad distinta de $($discoDatos): y estar conectada." -ForegroundColor Yellow }
    } until ($ok)
    New-Item -ItemType Directory -Force -Path $carpeta | Out-Null
    $valores = @{ ARCHIVO_RESPALDOS = ($carpeta -replace '\\', '/') }
    $tieneClave = Leer-Env | Where-Object { $_ -match '^ARCHIVO_RESPALDO_CLAVE=.+' }
    if ($tieneClave) {
        Write-Host 'Ya hay una clave de cifrado configurada; se conserva.'
    } else {
        $bytes = New-Object byte[] 24
        [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
        $clave = [Convert]::ToBase64String($bytes).Replace('+', 'A').Replace('/', 'B').Replace('=', '')
        $valores.ARCHIVO_RESPALDO_CLAVE = $clave
        Write-Host "`nCLAVE DE LOS RESPALDOS (sin ella no se pueden restaurar):" -ForegroundColor Yellow
        Write-Host "    $clave" -ForegroundColor Yellow
        Write-Host 'Anótala en papel o en un gestor de contraseñas y guárdala LEJOS de los respaldos.' -ForegroundColor Yellow
        Read-Host 'Pulsa Enter cuando la hayas guardado'
    }
    Fijar-Env $valores
    Write-Host "Listo: los próximos respaldos irán cifrados a $carpeta." -ForegroundColor Green
    Write-Host 'Los respaldos antiguos de backend\data\respaldos no están cifrados: cuando haya uno nuevo, puedes borrarlos.'
}

# ---------------------------------------------------------------- 3. Firewall
Write-Host "`n== 3. Firewall ==" -ForegroundColor Cyan
$esAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
$reglas = Get-NetFirewallRule -Direction Inbound -Enabled True -ErrorAction SilentlyContinue |
    Where-Object { $_.DisplayName -match 'mysqld|apache|httpd|filezilla' -and $_.Profile.ToString() -match 'Public|Any' }
if (-not $reglas) {
    Write-Host 'Ninguna regla de XAMPP acepta conexiones desde redes públicas.'
} elseif (-not $esAdmin) {
    Write-Host 'Hay reglas de XAMPP abiertas a redes públicas. Vuelve a ejecutar este archivo como administrador para cerrarlas.' -ForegroundColor Yellow
} elseif (Preguntar "Cerrar a redes públicas $($reglas.Count) reglas de XAMPP (MySQL, Apache, FileZilla)?") {
    $reglas | Set-NetFirewallRule -Profile Private
    Write-Host 'Listo: solo aceptan conexiones de redes privadas.' -ForegroundColor Green
}

Write-Host "`nReinicia el backend para aplicar los cambios (cierra su ventana y ejecuta iniciar_sistema.ps1)." -ForegroundColor Cyan
