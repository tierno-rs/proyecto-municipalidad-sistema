# Manual de usuario — Archivo Digital de Gerencia

Municipalidad Distrital de Tamburco · Gerencia Municipal

Este manual explica cómo usar el sistema en el trabajo diario: ingresar, buscar documentos, cargar PDF, revisar
las fichas que el sistema leyó y cuidar tu cuenta. Las imágenes son capturas reales del sistema con datos de prueba.

---

## 1. Ingresar al sistema

![Inicio de sesión](manual/recuperar-clave.png)

1. Abre el navegador en la dirección del sistema (en la oficina: `http://127.0.0.1:5174`).
2. Escribe tu **correo** y tu **contraseña** y pulsa **Ingresar al archivo**.
3. Marca **Mantener mi sesión en este equipo** solo en tu computadora personal (la sesión dura hasta 7 días).

**¿Olvidaste tu contraseña?** Pulsa el enlace, escribe tu correo, tu **código de recuperación** y la contraseña nueva
(ver el punto 6). Si no tienes código, pide al administrador que la restablezca desde *Administración → Usuarios*.

## 2. Inicio

![Inicio](manual/inicio-ux-desktop.png)

- Arriba ves la fecha, cuántos documentos hay aprobados, cuántos esperan revisión y cuántos son del año en curso.
- **Cargar PDF** y **Revisar fichas** llevan directo al trabajo pendiente.
- **Buscar un documento**: escribe un número (`054`, `054-2024`), una persona o una palabra del asunto. Puedes
  filtrar por año y tipo. Las palabras encontradas aparecen **resaltadas en amarillo** y tus últimas búsquedas
  quedan como botones para repetirlas.
- **Años con documentos**: entra a las carpetas del archivo (año → tipo → emitidos/recibidos).
- **Últimos registros**: los documentos aprobados más recientes; pulsa una fila para abrir el PDF.

### Descargar un reporte (revisores y administradores)
En **Inicio → Buscar**, elige año, tipo, movimiento o fechas y pulsa **Excel**, **PDF** o **CSV** en
*Descargar estos documentos*.

### Ubicación física en bloque (revisores y administradores)
En **Inicio → Carpetas**, abre *Asignar ubicación física a un grupo de documentos*. Ejemplo: «Cartas 001 a 120 de
2024 → Estante 2, Caja 5». Primero pulsa **Ver cuántos cambian** y después confirma.

## 3. Cargar documentos

![Carga y revisión](manual/carpeta-nueve-sin-error.png)

1. Entra a **Carga y revisión**.
2. Pulsa **Elegir carpeta** (sube todos los PDF de la carpeta y sus subcarpetas) o **Elegir PDF**.
3. El sistema lee cada PDF (texto y OCR de la imagen) y **archiva solo** los que identifica sin dudas.
4. Los que tienen datos incompletos o dudosos quedan en **Pendientes de revisión**.

En la lista de pendientes:
- **Revisar** abre la ficha; **Eliminar** la envía a la papelera (se puede restaurar).
- La etiqueta naranja **Posible duplicado** indica que otro PDF tiene el mismo código (el mismo papel escaneado dos veces).
- **Aprobar completas** aprueba de una vez las fichas que tienen todos los datos y **ningún campo marcado para
  revisar**. Antes de aprobar muestra cuántas son y por qué las demás quedan para revisión manual.

## 4. Revisar una ficha

![Revisión de una ficha](manual/siguiente-incompleta.png)

1. Compara cada dato con el PDF de la izquierda. Al hacer clic en un campo se muestra el texto de donde salió.
2. Los campos con **\*** son obligatorios. Los marcados *para revisar* fueron deducidos por el sistema (por ejemplo,
   el OCR confundió un 5 con un 3): confírmalos mirando el documento.
3. Si el sistema avisa **Ya existe un documento con este código**, revisa el registro existente; si es el mismo papel,
   usa **Eliminar duplicado y pasar al siguiente**.
4. Pulsa **Aprobar ficha**. Se abre automáticamente la siguiente pendiente.

Tipos que el sistema reconoce solo: cartas, oficios, informes, memorandos, resoluciones, certificados domiciliarios,
órdenes de servicio y de compra del SIGA, conformidades de servicio y de compra, solicitudes de modificación del
cuadro multianual de necesidades, actas, constancias y otros.

## 5. Notificaciones

![Notificaciones](manual/notificaciones.png)

La campana de arriba muestra un número cuando hay algo que atender: fichas por revisar, pendientes de más de 30 días,
respaldos antiguos (administrador) o que falta tu código de recuperación. Pulsa un aviso para ir a la pantalla
correspondiente.

## 6. Mi perfil y seguridad

![Mi perfil](manual/perfil.png)

Pulsa tu nombre (arriba a la derecha) o **Mi perfil** en el menú. Ahí puedes:
- Corregir tu nombre y ver tus cifras de trabajo y tu actividad reciente.
- **Cambiar la contraseña** (mínimo 10 caracteres, con letras y números, sin tu nombre ni tu correo).
- **Generar tu código de recuperación**: anótalo o imprímelo y guárdalo; se muestra una sola vez y sirve una vez.
- **Cerrar las demás sesiones** si dejaste la cuenta abierta en otro equipo.

![Código de recuperación](manual/codigo-recuperacion.png)

## 7. Administración (solo administrador)

![Administración](manual/ubicacion-desktop.png)

- **Usuarios**: crear cuentas, asignar roles (consulta, registro, revisor, administrador) y restablecer contraseñas.
- **Bitácora**: quién hizo cada acción y cuándo.
- **Papelera**: documentos eliminados; se pueden restaurar.
- **Ubicación física**: asignar estante o caja a grupos de documentos.
- **Catálogos**: áreas y ubicaciones.
- **Respaldos y estado**: crear un respaldo completo (base de datos y PDF) y descargarlo.

### Roles
| Rol | Puede |
|---|---|
| Consulta | Buscar y ver documentos. |
| Registro | Además, cargar PDF. |
| Revisor | Además, revisar y aprobar fichas, aprobar en bloque, reportes y ubicación en bloque. |
| Administrador | Todo lo anterior, más usuarios, papelera, catálogos y respaldos. |

## 8. En el celular

![Celular](manual/inicio-ux-movil.png)

El sistema se adapta a la pantalla: el menú pasa arriba como una barra que se desliza de lado.

## 9. Recomendaciones de seguridad para el administrador

Con el sistema detenido, desde la carpeta `backend`:

1. Usuario propio de MySQL (en lugar de `root` sin contraseña):
   `.venv\Scripts\python.exe proteger_instalacion.py usuario-mysql`
2. Respaldos en otro disco (memoria USB, disco externo o carpeta de red) y cifrados:
   `.venv\Scripts\python.exe proteger_instalacion.py respaldos --destino E:/respaldos-gerencia --clave`
   La clave se muestra **una sola vez**: anótala y guárdala fuera de la computadora.
