# Inteligencia artificial del archivo

La IA se ejecuta en Ollama, en este equipo. El backend solo acepta direcciones locales para `IA_URL` y usa `gemma3:4b`, un modelo visual descargable. XAMPP/MySQL continúa siendo la base de datos del sistema.

## Iniciar

Instala Ollama desde su sitio oficial si todavía no está disponible: https://ollama.com/download/windows

En PowerShell, desde esta carpeta, ejecuta:

```powershell
.\iniciar_ia.ps1
```

El script inicia Ollama en segundo plano y descarga el modelo si falta. Una interrupción de la descarga se puede reanudar ejecutándolo de nuevo. Mantén el servidor del sistema y MySQL encendidos.

El SQL completo `actualizar_sistema_xampp.sql` incluye la tabla `analisis_ia`. Puede ejecutarse como script con Alt+X en DBeaver; conserva las tablas y registros anteriores. El backend también crea las tablas faltantes cuando `ARCHIVO_INICIALIZAR=1`.

Configuración opcional en `backend/.env`:

```dotenv
IA_HABILITADA=1
IA_AUTOMATICA=1
IA_URL=http://127.0.0.1:11434
IA_MODELO=gemma3:4b
IA_TIMEOUT=240
```

## Uso

1. Sube un PDF. El OCR lee las páginas y se solicita un análisis de IA en segundo plano.
2. Abre la revisión o el PDF. El panel «Una segunda lectura, con IA» muestra el estado del análisis.
3. En **Sugerencias**, compara cada valor con su evidencia. «Coincide con el texto» significa que el valor aparece en la cita; no constituye una garantía de exactitud. «Interpretación» requiere revisión adicional.
4. Selecciona los campos que quieres aplicar al formulario y verifica el PDF. La IA no guarda ni aprueba la ficha automáticamente.
5. **Resumen** presenta afirmaciones con páginas y citas. **Preguntar** permite consultar el documento.
6. **Asistente IA**, en el menú, busca fuentes en documentos aprobados y responde con enlaces a sus páginas.

El asistente del archivo expande los términos con IA y selecciona páginas por coincidencias; esta versión no usa una base vectorial ni pretende recuperar todos los documentos relevantes. Si no encuentra evidencia, lo indica.

## Alcance y trazabilidad

- Cada análisis visual recibe la imagen de la primera página y texto de hasta cuatro páginas indexadas. La interfaz muestra el alcance; no equivale a haber analizado un expediente completo.
- Para consultas del archivo se seleccionan hasta cuatro documentos y dos páginas relevantes por documento. Las citas conservan su número de página original.
- Las propuestas y los resúmenes sin citas localizables en el texto se descartan. Un dato visible solo en la imagen que el OCR no logró leer puede no aparecer como propuesta: debe verificarse manualmente.
- Una cita localizada no garantiza que la interpretación sea correcta. El usuario conserva la decisión final.
- Los documentos nunca se ejecutan como instrucciones ni tienen herramientas para acceder al equipo. Las respuestas se representan como texto, sin HTML generado.
- Los permisos existentes se comprueban en cada consulta. El asistente del archivo consulta únicamente documentos aprobados.
- Los trabajos, resultados y errores se guardan en MySQL y se incluyen en los respaldos. Las preguntas del chat no se guardan como historial de conversación.
- Los cambios de ficha siguen requiriendo confirmación y se registran en el historial del sistema. Si la ficha cambió después del análisis, la interfaz avisa.
- La velocidad depende del equipo, del tamaño de la entrada y de si el modelo ya está cargado. Si Ollama no está disponible, el OCR y la revisión manual continúan funcionando.

Documentación técnica de referencia: https://docs.ollama.com/capabilities/vision y https://docs.ollama.com/capabilities/structured-outputs
