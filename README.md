# Archivo Digital de Gerencia de Tamburco

Aplicación React y FastAPI para registrar, revisar y consultar documentos PDF de la Gerencia Municipal. Las fichas, usuarios y sesiones se almacenan en MySQL o MariaDB. Los PDF originales se guardan en backend/data/pdf y se identifican por su SHA-256.

## Ejecutar en Visual Studio Code

Activa MySQL en XAMPP. La conexión se configura en backend/.env y el ejemplo está en backend/.env.example. Configuración local actual:

- Servidor 127.0.0.1 y puerto 3306.
- Base sgd_tamburco.
- Usuario root y contraseña vacía, según la configuración confirmada para XAMPP.

En una terminal PowerShell desde la carpeta principal:

```powershell
backend/.venv/Scripts/python.exe -m pip install -r backend/requirements.txt
backend/.venv/Scripts/python.exe -m uvicorn app:app --app-dir backend --host 127.0.0.1 --port 8001 --no-server-header
```

En una segunda terminal:

```powershell
npm.cmd --prefix frontend install
npm.cmd --prefix frontend run dev -- --port 5174 --strictPort
```

Abre http://127.0.0.1:5174. También puedes usar la tarea de VS Code **Archivo Digital: iniciar con MySQL**. La base y las tablas se inicializan al arrancar el backend. Reinicia ambos servicios después de cambiar desde la versión anterior.

## Usuarios y permisos

El administrador crea las cuentas, asigna permisos y desactiva usuarios desde **Administración**. Para modificar el rol de una cuenta existente mediante la herramienta de mantenimiento, ejecuta desde la carpeta principal:

```powershell
backend/.venv/Scripts/python.exe backend/asignar_rol.py correo@ejemplo.gob.pe admin
```

Sustituye el correo por el de la cuenta existente. Están disponibles los roles consulta, registro, revisor y admin. La contraseña se almacena derivada mediante PBKDF2 SHA-256 y una sal individual. Las sesiones utilizan cookies HttpOnly y se validan desde el backend.

Para restablecer una contraseña, el responsable utiliza este comando e introduce la nueva clave en el diálogo privado de la terminal:

```powershell
backend/.venv/Scripts/python.exe backend/asignar_rol.py correo@ejemplo.gob.pe consulta --restablecer-clave
```

Indica el rol que deba conservar la cuenta. La operación cierra sus sesiones existentes. La recuperación mediante correo requiere un servicio de correo adicional y actualmente se realiza por el responsable.

## Conectar desde DBeaver

Selecciona MySQL, configura host localhost, puerto 3306, base sgd_tamburco, usuario root y la contraseña indicada en backend/.env. Prueba la conexión y actualiza el árbol de tablas. El XAMPP instalado utiliza MariaDB 10.4, compatible con esta implementación.

Tablas principales:

- documentos contiene número, año, tipo, movimiento, estado y el registro documental completo.
- usuarios contiene las cuentas y roles del archivo.
- sesiones contiene identificadores de sesión derivados y su vencimiento.
- intentos_acceso controla la frecuencia de intentos de acceso.

El archivo backend/esquema_mysql.sql permite consultar la estructura. El backend crea la base y ejecuta ese esquema.

## Digitalización y uso

Carga varios PDF o elige una carpeta. El sistema extrae los datos y archiva automáticamente las cargas de revisores y administradores cuando identifica datos completos y coherentes. Los casos incompletos o contradictorios quedan pendientes. ARCHIVO_AUTOAPROBAR=0 permite exigir revisión manual. Revisa las fichas pendientes visualizando el PDF y corrigiendo sus campos. Consulta por número exacto, persona, asunto, año o tipo documental. Los duplicados exactos comparten un mismo archivo original.

Para reconocer páginas escaneadas instala Tesseract con el idioma español y reinicia el backend. Cada PDF admite hasta 20 MiB.

## Publicación y respaldo

Al publicar con HTTPS configura ARCHIVO_COOKIE_SECURE=1 y ARCHIVO_ORIGENES con la dirección real de la aplicación. Si va detrás de un proxy inverso, usa ARCHIVO_PROXY=1.

No uses root. Con el backend detenido y MySQL encendido, este comando crea el usuario `archivo_app` con una contraseña larga al azar, comprueba que conecta y la guarda en backend/.env (deja una copia `.env.antes-…`):

```powershell
backend/.venv/Scripts/python.exe backend/proteger_instalacion.py usuario-mysql
```

Para llevar los respaldos a otro disco y cifrarlos (la clave se muestra una sola vez: anótala y guárdala fuera de la PC):

```powershell
backend/.venv/Scripts/python.exe backend/proteger_instalacion.py respaldos --destino E:/respaldos-gerencia --clave
```

Para comprobar que un respaldo se puede recuperar sin tocar la base activa:

```powershell
backend/.venv/Scripts/python.exe backend/respaldos.py restaurar backend/data/respaldos/<archivo>.zip --base-nueva archivo_test_restauracion --datos-nuevos C:/temp/restauracion
```

Respaldos: ARCHIVO_RESPALDOS debe apuntar a otro disco (el sistema avisa si está en el mismo), ARCHIVO_RESPALDOS_CONSERVAR fija cuántos se guardan (14 por defecto) y ARCHIVO_RESPALDO_CLAVE los cifra con AES-256. Guarda esa clave aparte: sin ella no se pueden restaurar. Las credenciales MySQL solo se guardan en el backend. Realiza respaldo de la base sgd_tamburco y de backend/data/pdf conjuntamente para recuperar tanto las fichas como los documentos.

## Verificación

```powershell
npm.cmd --prefix frontend run build
backend/.venv/Scripts/python.exe backend/test_gestion.py
backend/.venv/Scripts/python.exe backend/e2e_ejecutar.py
```

Las pruebas de integración y de navegador utilizan bases temporales independientes.

## Asegurar la instalación

Ejecuta una vez `asegurar_instalacion.ps1` (con MySQL encendido; como administrador si quieres que también ajuste el firewall). Crea el usuario MySQL `archivo_app` con la contraseña que elijas, mueve los respaldos cifrados a otro disco o USB y cierra MySQL, Apache y FileZilla a las redes públicas. Guarda una copia de `backend\.env` antes de cambiarlo. Después reinicia el backend.
