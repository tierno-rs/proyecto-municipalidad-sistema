// Concordancia de número: plural(1, 'documento') → "1 documento"; plural(3, 'documento') → "3 documentos".
export function plural(cantidad, singular, pluralForma = singular + 's') {
  const n = Number(cantidad) || 0;
  return `${n.toLocaleString('es-PE')} ${n === 1 ? singular : pluralForma}`;
}
