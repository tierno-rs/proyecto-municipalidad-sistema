# Subir el Archivo Digital de Gerencia a Oracle Cloud (gratis)

Guía paso a paso para dejar el sistema en una máquina **Always Free** de Oracle Cloud, con HTTPS y sin pagar.
Todo lo que pide una clave o una tarjeta lo escribes **tú**; no lo compartas con nadie.

**Qué vas a tener al final:** el sistema en `https://TU-DIRECCION`, con la base de datos, los PDF, el OCR y los
respaldos automáticos en un mismo servidor Linux encendido las 24 horas.

**Tiempo aproximado:** 1 a 2 horas de pasos, más la subida de los datos (unos 5 GB; con internet de subida lento
puede tardar varias horas).

---

## Paso 1. Crear la cuenta gratis

1. Entra a **oracle.com/cloud/free** y pulsa **Start for free**.
2. Completa tus datos con tu correo.
3. **Región de origen (Home Region):** elige una cercana, por ejemplo **Chile Central (Santiago)** o
   **Brazil East (São Paulo)**. *No se puede cambiar después.*
4. Oracle pide una **tarjeta solo para verificar** tu identidad. Mientras uses recursos «Always Free» no cobra.
5. Espera el correo de confirmación y entra a la consola.

## Paso 2. Crear la máquina

En la consola: **☰ → Compute → Instances → Create instance**.

| Opción | Valor |
|---|---|
| Name | `archivo-gerencia` |
| Image | **Canonical Ubuntu 24.04** |
| Shape | **Ampere → VM.Standard.A1.Flex**, **2 OCPU** y **12 GB** de memoria (lo que entra en el plan gratis) |
| Networking | *Create new virtual cloud network* y *Assign a public IPv4 address* |
| Add SSH keys | **Generate a key pair for me** → pulsa **Save private key** y guarda el archivo (`ssh-key-….key`) en un lugar seguro |
| Boot volume | Marca *Specify a custom boot volume size* → **150 GB** |

Pulsa **Create**. Cuando diga *Running*, anota la **Public IP address** (por ejemplo `129.151.20.30`).

> Si aparece **«Out of capacity»**: prueba otro *Availability domain* en la misma pantalla o vuelve a intentar
> más tarde; las máquinas gratis ARM a veces se agotan.

## Paso 3. Abrir los puertos 80 y 443

**a) En Oracle (la red):** en la página de la instancia, pulsa la **Subnet** → **Security Lists** → la lista
*Default* → **Add Ingress Rules**, y agrega dos reglas:

| Source CIDR | IP Protocol | Destination Port Range |
|---|---|---|
| `0.0.0.0/0` | TCP | `80` |
| `0.0.0.0/0` | TCP | `443` |

**b) Dentro de Ubuntu:** las imágenes de Oracle traen un cortafuegos que solo deja entrar SSH. Lo abres en el
paso 5.

## Paso 4. Conectarte desde tu PC (Windows)

En **PowerShell**, cambia la ruta por la de tu clave y la IP por la de tu máquina:

```powershell
icacls "C:\Users\ABEL\Documents\ssh-key-oracle.key" /inheritance:r /grant:r "$($env:USERNAME):R"
```

```powershell
ssh -i "C:\Users\ABEL\Documents\ssh-key-oracle.key" ubuntu@129.151.20.30
```

La primera vez pregunta si confías en el servidor: escribe `yes`. Ya estás dentro del servidor.

## Paso 5. Preparar el servidor (una sola vez)

Copia y pega en la sesión SSH:

```sh
# Cortafuegos de Ubuntu: dejar entrar la web (80 y 443) y guardar la regla.
sudo iptables -I INPUT 6 -m state --state NEW -p tcp --dport 80 -j ACCEPT
sudo iptables -I INPUT 6 -m state --state NEW -p tcp --dport 443 -j ACCEPT
sudo netfilter-persistent save

# Docker.
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker ubuntu
sudo apt-get install -y unzip
exit
```

Vuelve a entrar con el mismo `ssh -i …` del paso 4 (para que tome el permiso de Docker) y comprueba:

```sh
docker compose version
```

## Paso 6. Subir el código

En **tu PC**, en PowerShell, desde la carpeta del proyecto (antes haz commit de tus cambios):

```powershell
git archive -o codigo.zip HEAD
```

```powershell
scp -i "C:\Users\ABEL\Documents\ssh-key-oracle.key" codigo.zip ubuntu@129.151.20.30:~
```

En el **servidor**:

```sh
mkdir -p ~/archivo && cd ~/archivo && unzip -o ~/codigo.zip && rm ~/codigo.zip
```

> Si el repositorio de GitHub es público, en lugar de esto puedes usar
> `git clone https://github.com/tierno-rs/proyecto-municipalidad-sistema.git ~/archivo`.

## Paso 7. Exportar y subir tus datos

En **tu PC**:

1. **Detén el backend** (cierra su ventana) para que la copia sea coherente.
2. En PowerShell, en la carpeta del proyecto (MySQL te pedirá su contraseña; escríbela tú):

   ```powershell
   .\exportar_para_nube.ps1
   ```

   Crea la carpeta `migracion` con la base (`sgd_tamburco.sql`), los PDF (`pdf.tar`) y sus huellas.
3. Súbela al servidor (es lo que más tarda):

   ```powershell
   scp -i "C:\Users\ABEL\Documents\ssh-key-oracle.key" -r migracion ubuntu@129.151.20.30:~/archivo/
   ```

**La carpeta `migracion` tiene datos personales:** súbela solo así (por `scp`) y bórrala de tu PC y del servidor
cuando termines.

## Paso 8. Configurar el sistema

En el **servidor**:

```sh
cd ~/archivo
cp .env.produccion.example .env.produccion
openssl rand -base64 24   # ejecútalo 3 veces: te da 3 claves largas al azar
nano .env.produccion
```

En el editor cambia:

- `DOMINIO=` → tu IP con guiones y `.sslip.io`, por ejemplo **`DOMINIO=129-151-20-30.sslip.io`**
  (es gratis y Caddy obtiene el certificado HTTPS solo). Si la municipalidad tiene un dominio propio, usa ese.
- `MYSQL_PASSWORD`, `MYSQL_ROOT_PASSWORD` y `ARCHIVO_RESPALDO_CLAVE` → las tres claves que generaste.
  **Guarda la de respaldos fuera del servidor:** sin ella los respaldos no se pueden restaurar.

Guarda con **Ctrl+O**, **Enter** y sal con **Ctrl+X**.

## Paso 9. Importar y arrancar

```sh
cd ~/archivo
sh importar_en_servidor.sh
```

El script comprueba que la copia llegó completa, construye el sistema (la primera vez tarda 10 a 20 minutos en
ARM), importa la base y los PDF, y arranca todo con HTTPS.

Abre en el navegador **`https://129-151-20-30.sslip.io`** (tu dirección) e ingresa con tu usuario de siempre.

Cuando compruebes que todo está bien:

```sh
rm -rf ~/archivo/migracion
```

## Uso diario

| Tarea | Comando (en `~/archivo`) |
|---|---|
| Ver si está en marcha | `docker compose --env-file .env.produccion ps` |
| Ver errores | `docker compose --env-file .env.produccion logs -f app` |
| Reiniciar | `docker compose --env-file .env.produccion restart app` |
| Actualizar a una versión nueva | sube el nuevo `codigo.zip` (paso 6) y `docker compose --env-file .env.produccion up -d --build` |

**Nunca** uses `docker compose down -v`: borra la base y los PDF.

## Respaldos

- El sistema hace un respaldo cifrado cada 24 horas y conserva los 7 últimos (cada uno pesa unos 4 GB).
- Un respaldo dentro del mismo servidor no protege si se pierde el servidor: descarga uno de vez en cuando desde
  **Administración → Respaldos y estado** y guárdalo en la municipalidad.

## Si algo falla

| Problema | Qué revisar |
|---|---|
| La página no abre | Las reglas del paso 3 (Oracle **y** Ubuntu) y que `DOMINIO` tenga tu IP con guiones. |
| «Not secure» o error de certificado | Espera 1 o 2 minutos tras arrancar; mira `docker compose --env-file .env.produccion logs https`. |
| El sistema no inicia | `docker compose --env-file .env.produccion logs app` |
| Oracle detuvo la máquina | Oracle puede recuperar máquinas gratis que pasan mucho tiempo casi sin uso: revisa su política de *idle instances* y entra al sistema con regularidad. |
| Se llenó el disco | Baja `ARCHIVO_RESPALDOS_CONSERVAR` a 5 en `.env.produccion` y reinicia `app`. |

## La IA

En el plan gratis (12 GB de memoria) déjala apagada (`IA_HABILITADA=0`): el sistema funciona igual y los casos
difíciles quedan para revisión manual.
