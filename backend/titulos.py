"""Título literal de primera página según tamaño y posición del texto, sin resumirlo."""
import csv
import io
import math
import re
from statistics import median


def titulo_legible(linea):
    """False para líneas que el OCR confunde con un título pero no lo son: basura de símbolos
    («F % % * * *+(…) * + x + 2% + |»), montos en letras («… Y 00/100 SOLES») o casi sin letras."""
    texto = ' '.join(str(linea or '').split())
    if len(texto) < 4:
        return False
    if len(re.findall(r'[%*+|=~^#@<>{}\[\]]', texto)) >= 2:
        return False
    if re.search(r'\b\d{2}\s*/\s*100\b|\bSOLES\b|\bS/\s*\d', texto, re.I):
        return False
    visibles = [c for c in texto if not c.isspace()]
    # Letras y cifras frente a símbolos sueltos: un código («N° 095-2025-MDT/GM») lleva pocos símbolos.
    if sum(c.isalnum() for c in visibles) / len(visibles) < 0.75 or sum(c.isalpha() for c in visibles) < 4:
        return False
    # Palabras reales: al menos dos de tres letras o más.
    return len(re.findall(r'[^\W\d_]{3,}', texto)) >= 2


# La segunda línea del lema («de la Economía Peruana”», «y Consolidación…») tampoco es el título.
LEMA = re.compile(r'^\W*(?:A[ñn]o\s+del?\b|de\s+la\s+(?:Econom[ií]a\s+Peruana|Recuperaci[oó]n\s+y)\b|y\s+Consolidaci[oó]n\b|Gesti[oó]n\s+20|C[uao]n[ae]\s+de\s+la\b|.*(?:Micaela|Bastidas|Hero[ií]na)|MUNICIPALIDAD\s+(?:DISTRITAL|PROVINCIAL)\s+DE\s+\w+\W*$)', re.I)


def elegir_titulo(lineas, alto):
    lineas = sorted(lineas, key=lambda l: (l['y'], l['x']))
    candidatas = [l for l in lineas if .025 * alto < l['y'] < .50 * alto
                  and len(re.findall(r'[^\W\d_]+', l['texto'])) >= 3 and len(l['texto']) >= 15
                  and not re.search(r'^(?:abstract|resumen|purpose|objetivo|keywords|palabras clave|doi|https?://|www\.|copyright|issn)\b', l['texto'], re.I)
                  # El lema del año («Año de la Unidad, la Paz y el Desarrollo») y el membrete no son el título.
                  and not LEMA.search(l['texto'])]
    if not candidatas:
        return None
    mayor = max(l['tamano'] for l in candidatas)
    cuerpo = median(l['tamano'] for l in lineas if l['texto'].strip())
    if mayor < cuerpo * 1.18:
        return None
    destacadas = [l for l in candidatas if l['tamano'] >= mayor * .75]
    primera = min(destacadas, key=lambda l:l['y'])
    bloque = [primera]
    for linea in destacadas:
        if linea['y'] <= primera['y']:
            continue
        if linea['y'] - bloque[-1]['y'] > mayor * 2.4:
            break
        if abs(linea['tamano'] - primera['tamano']) > mayor * .30:
            break
        bloque.append(linea)
        if len(bloque) == 6:
            break
    titulo = re.sub(r'\s+', ' ', ' '.join(l['texto'].strip() for l in bloque)).strip()
    if not 15 <= len(titulo) <= 500:
        return None
    return {'linea': titulo, 'pagina': 1, 'origen': 'Título destacado en la primera página',
            'metodo': 'disposicion_tipografica', 'requiere_revision': True}


def desde_pdf(pagina):
    alto = float(pagina.mediabox.height)
    fragmentos = []
    def visitar(texto, cm, tm, fuente, tamano):
        if not texto.strip():
            return
        escala = math.hypot(tm[2] * cm[0] + tm[3] * cm[2], tm[2] * cm[1] + tm[3] * cm[3])
        tamano = float(tamano) * escala
        x = tm[4] * cm[0] + tm[5] * cm[2] + cm[4]
        y = alto - (tm[4] * cm[1] + tm[5] * cm[3] + cm[5])
        for i, linea in enumerate(texto.splitlines()):
            if linea.strip() and tamano > 0:
                fragmentos.append({'texto':linea.strip(), 'x':x, 'y':y + i * tamano * 1.2, 'tamano':tamano})
    try:
        pagina.extract_text(visitor_text=visitar)
    except (ValueError, TypeError, NotImplementedError):
        return None
    lineas = []
    for f in sorted(fragmentos, key=lambda f:(round(f['y'],1),f['x'])):
        grupo = next((l for l in reversed(lineas[-8:]) if abs(l['y']-f['y']) < max(2, f['tamano']*.18)
                      and abs(l['tamano']-f['tamano']) < max(1, f['tamano']*.2)), None)
        if grupo is None:
            lineas.append(f.copy())
        else:
            grupo['texto'] += ' ' + f['texto']
    resultado = elegir_titulo(lineas, alto)
    if resultado:
        resultado.update(origen='Título literal de la primera página del PDF', metodo='texto_y_tipografia')
    return resultado


def desde_tsv(texto):
    grupos, alto = {}, 0
    for fila in csv.DictReader(io.StringIO(texto), delimiter='\t'):
        if fila.get('level') == '1':
            alto = max(alto, int(fila['height']))
        palabra = (fila.get('text') or '').strip()
        if fila.get('level') != '5' or not palabra or float(fila.get('conf','-1')) < 35:
            continue
        clave = tuple(fila.get(k) for k in ('block_num','par_num','line_num'))
        grupos.setdefault(clave, []).append(fila)
    lineas = []
    for palabras in grupos.values():
        palabras.sort(key=lambda p:int(p['left']))
        lineas.append({'texto':' '.join(p['text'] for p in palabras),
                       'x':min(int(p['left']) for p in palabras),
                       'y':min(int(p['top']) for p in palabras),
                       'tamano':median(int(p['height']) for p in palabras if len(p['text']) > 1) if any(len(p['text'])>1 for p in palabras) else int(palabras[0]['height'])})
    resultado = elegir_titulo(lineas, alto) if alto else None
    if resultado:
        resultado.update(origen='Título leído con OCR en la primera página', metodo='ocr_y_disposicion')
    return resultado
