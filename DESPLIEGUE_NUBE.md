# Subir el Archivo Digital de Gerencia a la nube

> **¿Oracle Cloud gratis?** Sigue la guía paso a paso [docs/SUBIR-A-ORACLE.md](docs/SUBIR-A-ORACLE.md).

El sistema corre en **un servidor Linux siempre encendido** (VM o VPS) con Docker. No sirve un servicio que se
apaga solo o que abre varias copias (Cloud Run, Lambda, Heroku con varios dynos): la cola de OCR y los respaldos
automáticos viven dentro del proceso del backend.

## 1. Servidor

| Recurso | Mínimo | Con IA local (Ollama) |
|---|---|---|
| CPU | 2 vCPU | 4 vCPU o GPU |
| RAM | 4 GB | 16 GB |
| Disco | 100 GB (hoy: 4,9 GB de PDF; cada respaldo, unos 4 GB) | 150 GB |
| Sistema | Ubuntu 22.04/24.04 con Docker y el plugin `docker compose` | igual |

Abre solo los puertos **22** (SSH), **80** y **443**. Crea un registro DNS **A** del dominio (por ejemplo
`archivo.munitamburco.gob.pe`) hacia la IP pública del servidor **antes** del primer arranque.

## 2. En tu PC: exportar los datos

1. Detén el backend (Ctrl+C en su terminal) para que la copia sea coherente.
2. En PowerShell, en la carpeta del proyecto:

   ```powershell
   .\exportar_para_nube.ps1
   ```

   Pide la contraseña de MySQL (escríbela tú). Crea la carpeta `migracion` con `sgd_tamburco.sql`, `pdf.tar` y
   `huellas.txt`. **Tiene datos personales:** transfiérela solo por `scp`/`sftp`.

3. Sube el código: haz commit de los cambios y clónalo en el servidor (o copia la carpeta del proyecto sin
   `backend/data`, `node_modules` ni `.venv`). Copia también la carpeta `migracion` junto al proyecto.

## 3. En el servidor: configurar e importar

```sh
cp .env.produccion.example .env.produccion
nano .env.produccion        # DOMINIO y las cuatro claves marcadas CAMBIAR
sh importar_en_servidor.sh  # comprueba la copia, importa la base y los PDF y arranca con HTTPS
```

Abre `https://TU-DOMINIO` e ingresa con tu usuario de siempre (las cuentas viajan en la base).
Cuando todo esté bien, borra la carpeta `migracion` del servidor.

## 4. Operación diaria

| Tarea | Comando (en la carpeta del proyecto) |
|---|---|
| Ver si está en marcha | `docker compose --env-file .env.produccion ps` |
| Ver errores | `docker compose --env-file .env.produccion logs -f app` |
| Actualizar a una versión nueva | `git pull && docker compose --env-file .env.produccion up -d --build` |
| Reiniciar | `docker compose --env-file .env.produccion restart app` |

Los datos viven en volúmenes de Docker (`base_datos`, `archivo_datos`, `respaldos`): **no** uses
`docker compose down -v`, que los borra.

## 5. Respaldos

- El sistema crea un respaldo cifrado cada 24 h en el volumen `respaldos` (clave: `ARCHIVO_RESPALDO_CLAVE`).
- Guarda la clave **fuera del servidor**: sin ella no se puede restaurar.
- Copia los respaldos a otro lugar (otro proveedor o un disco de la municipalidad); un respaldo en el mismo
  servidor no protege si se pierde el servidor.
- Además, el proveedor suele ofrecer instantáneas del disco: actívalas.

## 6. IA local (opcional)

Con `IA_HABILITADA=0` todo funciona; solo se pierde la ayuda de la IA (relectura de códigos en PDF «Scan…»,
fechas bajo sellos, solicitudes manuscritas), que entonces quedan para revisión manual.

Para activarla (servidor de 16 GB o con GPU): pon `IA_HABILITADA=1` e `IA_AUTOMATICA=1` en `.env.produccion` y:

```sh
docker compose --env-file .env.produccion --profile ia up -d --build
docker compose --env-file .env.produccion exec ia ollama pull qwen2.5vl:7b
docker compose --env-file .env.produccion exec ia ollama pull gemma3:4b
```

## Qué ya está preparado

- La imagen compila la pantalla (React) y la sirve el mismo backend.
- Tesseract usa los **mismos modelos** de español e inglés que el equipo local (`backend/tessdata`): el OCR lee igual.
- HTTPS automático con Caddy, cookie de sesión `Secure`, HSTS, protección de origen para el dominio y la IP real
  del usuario detrás del proxy.
- Comprobación de salud `/api/vivo` (Docker reinicia el backend si deja de responder).
- Hora de Perú (`America/Lima`) en el servidor y en la base.
