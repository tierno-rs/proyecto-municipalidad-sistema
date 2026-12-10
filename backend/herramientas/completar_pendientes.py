"""Completa los campos vacíos de las fichas pendientes con el OCR mejorado.

- Si el texto guardado es ilegible (escaneo al revés o de costado), vuelve a leer el PDF girándolo.
- Solo rellena campos vacíos: nunca cambia lo que ya tiene valor o lo que corrigió una persona.
Uso:  python completar_pendientes.py            (solo muestra lo que haría)
      python completar_pendientes.py --aplicar  (guarda los cambios)
"""
import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent.parent))  # módulos del backend

import argparse
import re
import sys
from datetime import date

from lectura import CONFUSION_CODIGO, anio_fecha_corregible, completar_desde_archivo, digitos_confundibles, leer_pdf, limpiar_persona, sugerir, texto_ilegible
from mysql_db import conexion
from repositorio_mysql import MySQL

CAMPOS = ('tipo', 'numero', 'anio', 'siglas', 'fecha', 'asunto', 'movimiento', 'remitente', 'destinatario')


def completar(aplicar=False):
    repo = MySQL()
    with conexion() as sql:
        sql.execute("SELECT id FROM documentos WHERE estado='pendiente'")
        claves = [fila['id'] for fila in sql.fetchall()]
    cambios = []
    for clave in claves:
        doc = repo.get(clave)
        paginas = doc.get('paginas') or []
        avisos = list(doc.get('avisos') or [])
        releido = False
        if paginas and texto_ilegible(paginas[0]):
            try:
                _, _, nuevas, nuevos_avisos = leer_pdf(repo.pdf(clave))
            except Exception as error:  # PDF dañado o ausente: se deja para revisión manual
                print(f'No se pudo releer {doc.get("original")}: {error}', file=sys.stderr)
            else:
                if nuevas and not texto_ilegible(nuevas[0]):
                    paginas, releido = nuevas, True
                    avisos = list(dict.fromkeys(avisos + nuevos_avisos))
        ficha, evidencia = sugerir(paginas)
        completar_desde_archivo(ficha, evidencia, doc.get('original', ''), doc.get('origen', ''), paginas, permitir_contexto=True)
        actual = doc.get('ficha') or {}
        faltan = [c for c in ('fecha', 'asunto') if not actual.get(c) and not ficha.get(c)]
        if faltan and not releido:
            # Fecha tapada por un sello o ASUNTO sangrado que el OCR saltó: se relee el PDF
            # con las lecturas ampliadas de esas zonas.
            try:
                ficha_pdf, evidencia_pdf, _, _ = leer_pdf(repo.pdf(clave))
            except Exception as error:
                print(f'No se pudo releer {doc.get("original")}: {error}', file=sys.stderr)
            else:
                for campo in faltan:
                    if ficha_pdf.get(campo):
                        ficha[campo], evidencia[campo] = ficha_pdf[campo], evidencia_pdf.get(campo, {})
        nuevos = {c: ficha[c] for c in CAMPOS if not actual.get(c) and ficha.get(c)}
        # Número mal leído por el OCR (438 en vez de 488): se corrige con el nombre del PDF.
        if evidencia.get('numero', {}).get('corregido_por_nombre') and str(actual.get('numero', '')).lstrip('0') != str(ficha['numero']).lstrip('0') \
                and digitos_confundibles(actual.get('numero', ''), ficha['numero'], CONFUSION_CODIGO):
            nuevos['numero'] = ficha['numero']
        # Año imposible (2924) o siglas con letras confundidas (S.M por G.M).
        for campo in ('anio', 'siglas'):
            if evidencia.get(campo, {}).get('corregido_por_nombre') and actual.get(campo) and str(actual[campo]) != str(ficha[campo]):
                nuevos[campo] = ficha[campo]
        # Fecha con un año imposible por dígitos confundidos (2074 o 7074 por 2024).
        fecha_guardada = str(actual.get('fecha') or '')
        anio_doc = str(nuevos.get('anio') or actual.get('anio') or '')
        if re.fullmatch(r'\d{4}-\d{2}-\d{2}', fecha_guardada) and anio_doc and fecha_guardada[:4] != anio_doc \
                and anio_fecha_corregible(fecha_guardada[:4], anio_doc):
            nuevos['fecha'] = anio_doc + fecha_guardada[4:]
            evidencia['fecha'] = {**evidencia.get('fecha', {}), 'corregido_por_nombre': True,
                                  'origen': f'Fecha del documento con el año del código (el OCR leyó «{fecha_guardada[:4]}»)'}
        # Destinatario con restos del OCR («Fins, · CPC. EVELIA MORA SIERRA as yo»): se cambia
        # solo si el guardado tiene basura que la limpieza quitaría (no lo escribió una persona).
        partes = [p.strip() for p in str(actual.get('destinatario') or '').split('·')]
        sucio = any(limpiar_persona(p) != p for p in partes if p)
        if sucio and ficha.get('destinatario') and actual['destinatario'] != ficha['destinatario']:
            nuevos['destinatario'] = ficha['destinatario']
        if not nuevos and not releido:
            continue
        cambios.append((doc.get('original'), nuevos, releido))
        if aplicar:
            doc['ficha'] = {**actual, **nuevos}
            doc['evidencia'] = {**(doc.get('evidencia') or {}), **{c: evidencia.get(c, {}) for c in nuevos}}
            doc.update(paginas=paginas, avisos=avisos, giro_revisado=True)
            repo.guardar_pendiente(doc, motivo='Campos completados con el OCR mejorado')
    return len(claves), cambios


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--aplicar', action='store_true')
    args = parser.parse_args()
    revisados, cambios = completar(args.aplicar)
    for original, nuevos, releido in cambios:
        print(f'{original}{"  [releído: estaba girado]" if releido else ""}')
        for campo, valor in nuevos.items():
            print(f'    {campo}: {valor}')
    print(f'Pendientes revisados: {revisados} · con campos nuevos: {len(cambios)}'
          + ('' if args.aplicar else ' (vista previa: usa --aplicar para guardar)'))
