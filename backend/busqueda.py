"""Texto normalizado e índice FULLTEXT para que la búsqueda se resuelva en MySQL.

La columna documentos.texto_busqueda guarda, en una sola línea, las palabras del
nombre, la ficha y el texto OCR ya normalizadas (minúsculas, sin tildes y sin
ceros a la izquierda en los números). MySQL usa el índice FULLTEXT para descartar
casi todos los documentos y Python solo verifica y ordena los candidatos.
"""
import json
import re

from lectura import normalizar

# Palabras vacías del índice FULLTEXT por defecto de InnoDB (MySQL/MariaDB).
# No se envían como condición obligatoria porque el índice nunca las contiene.
PALABRAS_VACIAS = {
    'a', 'about', 'an', 'are', 'as', 'at', 'be', 'by', 'com', 'de', 'en', 'for', 'from',
    'how', 'i', 'in', 'is', 'it', 'la', 'of', 'on', 'or', 'that', 'the', 'this', 'to',
    'was', 'what', 'when', 'where', 'who', 'will', 'with', 'und', 'www',
}
# innodb_ft_min_token_size es 3 por defecto: palabras más cortas no están indexadas.
LONGITUD_MINIMA = 3


def palabras(texto):
    return [palabra.lstrip('0') or '0' if palabra.isdecimal() else palabra
            for palabra in re.findall(r'[^\W_]+', normalizar(texto or ''))]


def texto_indexable(doc):
    ficha = doc.get('ficha') or {}
    # Mismos campos que verifica la búsqueda: nombre, nombre original, ficha y páginas.
    partes = [doc.get('nombre') or '', doc.get('original') or '',
              *(str(valor) for valor in ficha.values() if valor not in (None, '')),
              *(doc.get('paginas') or [])]
    return ' '.join(palabras(' '.join(partes)))


def consulta_booleana(consulta):
    """Convierte las palabras buscadas en una expresión FULLTEXT en modo booleano.

    Devuelve None cuando ninguna palabra puede usarse con el índice (todas cortas o
    vacías); en ese caso la búsqueda sigue funcionando, verificada en Python.
    """
    terminos = []
    for palabra in sorted(set(consulta)):
        if len(palabra) < LONGITUD_MINIMA or palabra in PALABRAS_VACIAS:
            continue
        # Las palabras alfabéticas admiten prefijo, igual que la verificación en Python.
        terminos.append('+' + palabra + ('*' if palabra.isalpha() else ''))
    return ' '.join(terminos) or None


def indice_suficiente(consulta):
    """True si todas las palabras pueden comprobarse con el índice; entonces no hace
    falta leer el texto OCR de cada documento en Python."""
    return bool(consulta) and all(len(p) >= LONGITUD_MINIMA and p not in PALABRAS_VACIAS for p in consulta)


def completar_textos(sql, limite=500):
    """Calcula texto_busqueda de filas que no lo tienen (importadas o anteriores)."""
    total = 0
    while True:
        sql.execute('SELECT id,datos FROM documentos WHERE texto_busqueda IS NULL LIMIT %s', (limite,))
        filas = sql.fetchall()
        if not filas:
            return total
        for fila in filas:
            try:
                doc = json.loads(fila['datos'])
            except (TypeError, ValueError):
                doc = {}
            sql.execute('UPDATE documentos SET texto_busqueda=%s WHERE id=%s',
                        (texto_indexable(doc) if isinstance(doc, dict) else '', fila['id']))
        total += len(filas)
