# Conexión del backend con XAMPP

La aplicación usa MySQL/MariaDB externo mediante PyMySQL. DBeaver administra esa misma base; no es un servidor de base de datos. Apache no es necesario para esta conexión.

1. Enciende **MySQL** en XAMPP.
2. La configuración está en `backend/.env`. Conserva la contraseña real de tu servidor si tiene una. No subas ese archivo al repositorio.

```dotenv
MYSQL_HOST=127.0.0.1
MYSQL_PORT=3306
MYSQL_DATABASE=sgd_tamburco
MYSQL_USER=root
MYSQL_PASSWORD=
```

3. Abre `actualizar_sistema_xampp.sql` en DBeaver y ejecútalo completo con **Alt+X**. Puedes volver a ejecutarlo: crea las tablas que faltan y conserva las existentes. No basta con Ctrl+Enter sobre una sola sentencia. Si tu conexión usa otra base, adapta `CREATE DATABASE` y `USE` en el SQL, y `MYSQL_DATABASE` en `.env`.
4. Desde la raíz del proyecto comprueba la conexión:

```cmd
backend\.venv\Scripts\python.exe backend\comprobar_conexion.py
```

5. Inicia el backend:

```cmd
backend\.venv\Scripts\python.exe -m uvicorn app:app --app-dir backend --host 127.0.0.1 --port 8001 --reload
```

6. En otra terminal, inicia el frontend:

```cmd
cd frontend
set "BACKEND_URL=http://127.0.0.1:8001"
npm.cmd run dev -- --port 5174
```

Abre `http://127.0.0.1:5174`. El navegador solicita `/api` al backend; el backend consulta MySQL. Las credenciales de MySQL permanecen en el servidor.

## Registros existentes y nuevas funciones

Los registros anteriores siguen disponibles en `documentos`; los PDF permanecen en `backend/data/pdf`. Para poblar las tablas de archivos, personas, carpetas y OCR desde las fichas anteriores, primero crea un respaldo y después ejecuta:

```cmd
backend\.venv\Scripts\python.exe backend\respaldos.py crear
backend\.venv\Scripts\python.exe backend\sincronizar_catalogos.py --aplicar
```

La sincronización conserva las fichas, los estados y los PDF; se puede reanudar. No inventa un historial de revisiones anteriores. Las nuevas modificaciones se registran con usuario y fecha.

Las cuentas administradoras tienen la sección **Administración** para usuarios, auditoría, catálogos y respaldos. En un PDF aprobado, **Corregir ficha** permite modificar datos con motivo y control de versión. Las nuevas cargas quedan en una cola persistente de MySQL; los archivos ya recibidos continúan procesándose aunque cierres la página, mientras el servidor esté encendido. Si cierras el navegador antes de terminar el envío, debes volver a seleccionar los archivos que aún no se recibieron.

Los respaldos automáticos se intentan cada 24 horas mientras el servidor está encendido; el intervalo se configura con `ARCHIVO_RESPALDO_CADA_HORAS`. No se elimina automáticamente ningún respaldo. Guarda una copia en otro disco desde Administración.

## Restauración y comprobación

```cmd
backend\.venv\Scripts\python.exe backend\respaldos.py verificar "RUTA_DEL_RESPALDO.zip"
backend\.venv\Scripts\python.exe backend\respaldos.py restaurar "RUTA_DEL_RESPALDO.zip" --base-nueva sgd_tamburco_recuperado --datos-nuevos "C:\archivo-recuperado"
```

La restauración exige una base y una carpeta nuevas. No reemplaza la base activa. Revisa los datos recuperados antes de cambiar `MYSQL_DATABASE` y `ARCHIVO_DATA` en `.env`. Las sesiones no se restauran: los usuarios deben ingresar de nuevo.

## Uso permanente

Para usar el frontend compilado desde el mismo backend, ejecuta `npm.cmd run build` en `frontend` y abre `http://127.0.0.1:8001`. En ese modo no necesitas Vite. Para publicar fuera del equipo aún debes configurar el dominio y certificado HTTPS reales, el servidor y un usuario MySQL propio con permisos sobre esta base. `ARCHIVO_COOKIE_SECURE=1` requiere HTTPS; `ARCHIVO_ORIGENES` debe incluir la URL exacta del sitio. Con un usuario sin permisos de crear tablas, ejecuta el SQL antes y usa `ARCHIVO_INICIALIZAR=0`.

Las pruebas de integración usan bases temporales con prefijo `archivo_test_` y las eliminan al terminar. No cambian `sgd_tamburco`:

```cmd
backend\.venv\Scripts\python.exe backend\test_gestion.py
```
