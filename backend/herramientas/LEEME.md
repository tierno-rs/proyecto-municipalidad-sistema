# Herramientas de mantenimiento

Scripts de uso puntual para corregir o revisar datos ya guardados. No los usa el sistema al funcionar.
Ejecútalos desde la carpeta principal, con MySQL encendido. Los que modifican datos solo muestran lo que harían,
salvo que se agregue `--aplicar`, y antes de guardar dejan una copia en `backend/data/`.

| Script | Para qué sirve |
|---|---|
| `reclasificar_pendientes.py` | Vuelve a leer los pendientes con el OCR actual y archiva los que queden completos. |
| `completar_pendientes.py` | Rellena campos vacíos de los pendientes (no toca lo que ya tiene valor). |
| `completar_asuntos.py` | Busca el asunto de los pendientes que no lo tienen. |
| `corregir_personas.py` | Limpia remitentes y destinatarios con el directorio de funcionarios (`personas.py`). |
| `corregir_movimientos.py`, `corregir_correlativos.py` | Correcciones de movimiento y numeración ya aplicadas en noviembre de 2026. |
| `validar_ocr.py` | Compara una muestra de fichas con una nueva lectura del PDF. |
| `generar_sql.py` | Regenera `actualizar_sistema_xampp.sql` a partir de los esquemas del backend. |
| `vaciar_documentos.py` | Vacía el archivo documental (con respaldo previo). Solo con el backend detenido. |

Ejemplo:

```
backend\.venv\Scripts\python.exe backend\herramientas\reclasificar_pendientes.py
```
- `corregir_siglas.py` — siglas mal leídas por el OCR (G.M-IMDT, G.iVi, MD…) se reemplazan por las del nombre original del PDF y se recalcula el nombre. Vista previa por defecto; `--aplicar` guarda con copia en data/historial-correcciones.
- `completar_destinatarios.py` — guarda todos los destinatarios (nombre · cargo, separados por «; ») de las cartas múltiples; antes solo quedaba el primero. Vista previa por defecto; `--aplicar` guarda con copia.
- `completar_fechas_destinatarios.py` — completa la fecha (cabecera del texto o nueva lectura OCR) y el destinatario vacíos de los aprobados; nunca reemplaza un valor existente ni usa fechas citadas («de fecha…»). Aplicado el 04/12/2026 a 33 fichas, copia `fechas-destinatarios-antes-20261204-122532.json`. Desde el 07/12/2026 usa la misma búsqueda que la pantalla «Corregir ficha aprobada» (`lectura.buscar_faltantes`: texto → cabecera solo con tinta negra → OCR completo; el destinatario por OCR solo se acepta si está en `personas.py`). Opciones: `--aplicar`, `--sin-ocr`, `--excluir NOMBRE` (repetible, para lecturas comprobadas erróneas). Aplicado el 07/12/2026 a 34 fichas (copias `fechas-destinatarios-antes-20261207-092559.json` y `…-093331.json`), excluyendo CARTA MÚLTIPLE 042. Desde el 07/12/2026 también lee la línea «Tamburco, …» tachada por el borde del sello RECIBIDO (`lectura.fecha_linea_lugar`: varias versiones de la línea, se acepta la fecha que se repite) y, si el documento no tiene línea de fecha, el fechador del sello de recepción (`lectura.fecha_sello`, rotulado como tal en la evidencia). Aplicado a 4 fichas (CARTA 071, 138, 179 y 461), copia `fechas-destinatarios-antes-20261207-101540.json`. Si Ollama está activo, además lee esa línea con la IA visual local (`lectura.fecha_con_ia`, modelo de `IA_MODELO`) en cuatro recortes y solo acepta la fecha si al menos dos coinciden y ninguno la contradice (en 50 cartas con fecha conocida: 42 iguales, 0 distintas). Opción `--sin-ia`. Aplicado a 9 fichas (CARTA 041, 086, 124, 268, 279, 405, 411, 444 y 485), copia `fechas-destinatarios-antes-20261207-110125.json`. Desde las 11:30 del 07/12/2026 la IA de esta lectura es `qwen2.5vl:7b` (variable `IA_MODELO_OCR` en .env; el asistente general sigue con `IA_MODELO`), acepta tres recortes iguales frente a uno distinto y no se usa cuando el documento tiene «FECHA :» rotulada. Regresión: 43 iguales, 1 distinta (la ficha guardada estaba mal). Completó CARTA 027, 146 y 168 (copia `fechas-destinatarios-antes-20261207-113729.json`). CARTA MÚLTIPLE 045 corregida a 16/10/2024 (copia `fecha-045-antes-20261207-113243.json`).
- `corregir_anio_fechas.py` — cuando la fecha es de otro año que el número (CARTA N° 127-2024 fechada «2023»), usa el año del número y guarda en la evidencia lo que decía el papel. Aplicado a 9 fichas, copia `anio-fechas-antes-20261204-121635.json`.
