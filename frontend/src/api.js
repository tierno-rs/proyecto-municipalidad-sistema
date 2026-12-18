// Llamadas al backend: mensajes de error claros en español y archivos (PDF, imágenes, Excel) como blob.
const nombresCampo = {
  tipo: 'Tipo documental', numero: 'Número', anio: 'Año', siglas: 'Siglas', fecha: 'Fecha', asunto: 'Asunto',
  movimiento: 'Movimiento', remitente: 'Remitente', destinatario: 'Destinatario', presentado_por: 'Presentado por',
  ubicacion_fisica: 'Ubicación física', correo: 'Correo', clave: 'Contraseña', nombre: 'Nombre', observacion: 'Motivo',
};
const mensajesEstado = {
  413: 'El archivo es demasiado grande.', 429: 'Demasiados intentos. Espera unos minutos.',
  502: 'No hay conexión con el servidor. Verifica que el backend esté encendido.',
  503: 'El servidor no está disponible en este momento. Inténtalo en unos segundos.',
};
function mensajeValidacion(item) {
  const campo = nombresCampo[item.loc?.at(-1)];
  let texto = String(item.msg || '').replace(/^Value error, /, '');
  if (item.type === 'string_pattern_mismatch') texto = 'tiene un formato no válido';
  else if (item.type === 'missing') texto = 'es obligatorio';
  else if (item.type?.startsWith('string_too_short')) texto = 'es demasiado corto';
  else if (item.type?.startsWith('string_too_long')) texto = 'es demasiado largo';
  else if (item.type === 'date_from_datetime_parsing' || item.type === 'date_parsing') texto = 'no es una fecha válida';
  return campo ? campo + ': ' + texto : texto;
}

export async function api(path, options = {}) {
  const headers = new Headers(options.headers);
  const response = await fetch('/api' + path, { ...options, headers, credentials: 'same-origin' });
  if (!response.ok) {
    if (response.status === 401 && !path.startsWith('/auth/')) window.dispatchEvent(new Event('sesion-vencida'));
    const data = await response.json().catch(() => ({}));
    const error = new Error(typeof data.detail === 'string' ? data.detail :
      Array.isArray(data.detail) ? data.detail.map(mensajeValidacion).join(' · ') :
      mensajesEstado[response.status] || 'No se pudo completar la operación (' + response.status + ').');
    error.status = response.status;
    throw error;
  }
  const tipo = response.headers.get('content-type') || '';
  // PDF, imágenes y hojas de Excel llegan como archivo; lo demás es JSON.
  return tipo.startsWith('application/pdf') || tipo.startsWith('image/') || tipo.includes('spreadsheetml') ? response.blob() : response.json();
}
