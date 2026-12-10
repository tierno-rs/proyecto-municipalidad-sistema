"""Limpia y completa las personas (y opcionalmente la fecha) de las fichas aprobadas.

Qué hace, sin tocar tipo, número, año ni asunto:
  1. Remitente vacío: «Gerencia Municipal» en cartas emitidas con sigla G.M y
     «Concejo Municipal» en documentos recibidos con sigla CM; si el PDF trae la firma, la usa.
  2. Destinatario vacío: lo vuelve a extraer del texto del documento.
  3. Quita restos del OCR («| · 1», «SS E ·», «as yo») de remitente y destinatario.
  4. Unifica las distintas grafías de una misma persona («CPCC. Fidencio Ch»,
     «…Choque D», «…Chogue Durand») en la forma más frecuente y completa.
  5. Con --fechas: relee con OCR los PDF sin fecha y completa la que encuentre.

Antes de guardar crea una copia JSON de las fichas afectadas en data/. Cada cambio queda
en el historial de la ficha como «corrección» con su motivo.
Uso:  python corregir_aprobados.py                 (vista previa)
      python corregir_aprobados.py --aplicar
      python corregir_aprobados.py --fechas --aplicar
"""
import argparse
import collections
import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path

from lectura import distancia, leer_pdf, limpiar_persona, normalizar, sugerir
from mysql_db import conexion
from repositorio_mysql import MySQL

GERENCIA = 'Gerencia Municipal - Municipalidad Distrital de Tamburco'
CONCEJO = 'Concejo Municipal - Municipalidad Distrital de Tamburco'


FIRMA_CPC = re.compile(r'^\s*c\.?\s*p\.?\s*c', re.I)
TITULO = re.compile(r'^\s*(?:c\.?\s*p\.?\s*c\.?\s*c?\.?|ccc\.?|ing\.?|abog\.?|lic\.?|econ\.?|dr\.?|sr[ae]?s?\.?|srta\.?|tec\.?)\s+', re.I)


def clave(texto):
    # Sin título profesional: «CPC.», «CPCC.», «C.P.C.» o «CCC.» delante del mismo nombre es la misma persona.
    return re.sub(r'[^a-z]', '', TITULO.sub('', normalizar(texto)))


def partes(valor):
    return [p.strip() for p in str(valor or '').split('·') if p.strip()]


def sigla(ficha):
    return re.sub(r'[^a-z]', '', normalizar(ficha.get('siglas') or ''))


def remitente_institucional(ficha):
    s = sigla(ficha)
    if ficha.get('movimiento') == 'Emitido' and s.startswith('gm'):
        return GERENCIA
    if ficha.get('movimiento') == 'Recibido' and 'cm' in s:
        return CONCEJO
    return ''


class Canonico:
    """Elige, para cada grafía, la forma más frecuente y completa de la misma persona o cargo."""

    def __init__(self, valores):
        cuenta = collections.Counter(v for v in valores if v)
        formas = [(v, n) for v, n in cuenta.items() if n >= 3 and len(v.split()) >= 3 and v not in (GERENCIA, CONCEJO)]
        # Una forma que es el inicio de otra más larga («…Fidencio Ch» de «…Fidencio Choque Durand»)
        # es un corte del OCR, no la grafía correcta.
        formas = [(v, n) for v, n in formas
                  if not any(clave(o) != clave(v) and clave(o).startswith(clave(v)) for o, _ in formas)]
        self.formas = sorted(formas, key=lambda x: (-x[1], -len(x[0])))
        self.cuenta = cuenta

    def __call__(self, valor):
        k = clave(valor)
        if len(k) < 8:
            return valor
        propia = self.cuenta.get(valor, 0)
        mejor, puntaje = valor, None
        for forma, n in self.formas:
            kf = clave(forma)
            # Solo se reemplaza por una grafía más usada (evita cambiar un error por otro).
            if forma == valor or n <= propia:
                continue
            if k == kf:
                # Misma persona con otro título, espacios o tildes del OCR («CPC.» / «CPCC.», «DISTRI TAL»);
                # nunca se quita un título que sí estaba («LIC. SUSSY…» se conserva).
                if TITULO.match(valor) and not TITULO.match(forma):
                    continue
                d = 0
            elif len(k) >= 10 and kf.startswith(k):
                d = 1  # truncado por el OCR: «CPCC. Fidencio Ch»
            elif (comun := len(os.path.commonprefix([k, kf]))) >= 10 and len(k) - comun <= (4 if comun >= 12 else 2) and len(k) <= len(kf):
                d = 2  # inicio igual y solo el final ilegible: «CPCC. Fidencio Chod», «…Chaq»
            else:
                d = distancia(k, kf)
                # Parecido por letras: solo para grafías aisladas (error de OCR), no para formas
                # que se repiten y son válidas («REGIDOR» / «REGIDORA» son personas distintas).
                # (una grafía repetida 2 veces frente a otra 10 veces más usada sigue siendo error de OCR).
                if d > max(2, int(len(kf) * .15)) or n < (3 if propia <= 1 else 10) * max(1, propia):
                    continue
            if puntaje is None or (d, -n) < puntaje:
                mejor, puntaje = forma, (d, -n)
        return mejor


def limpiar_lista(valor):
    return [l for l in (limpiar_persona(p) for p in partes(valor)) if l]


def proponer(docs, con_fechas=False, repo=None):
    # Base del catálogo: todas las grafías limpias que ya existen.
    todas = []
    for d in docs:
        todas += limpiar_lista(d['ficha'].get('remitente')) + limpiar_lista(d['ficha'].get('destinatario'))
    canon = Canonico(todas)
    # Firmante habitual de las cartas G.M: la firma «CPC…» más repetida entre ellas.
    firmas = collections.Counter(
        canon(v) for d in docs if remitente_institucional(d['ficha']) == GERENCIA
        for v in limpiar_lista(d['ficha'].get('remitente')) if FIRMA_CPC.match(v))
    firmante = firmas.most_common(1)[0][0] if firmas and firmas.most_common(1)[0][1] >= 20 else ''
    cambios = []
    for d in docs:
        ficha = d['ficha']
        nuevos, motivos = {}, []
        # Remitente
        actual = ficha.get('remitente') or ''
        rem = ' · '.join(canon(v) for v in limpiar_lista(actual))
        if not rem:
            sugerido, _ = sugerir(d.get('paginas') or [])
            rem = canon(limpiar_persona(sugerido.get('remitente') or '')) or remitente_institucional(ficha)
            if rem:
                motivos.append('remitente completado')
        elif rem != actual:
            motivos.append('remitente limpiado/unificado')
        # Firma ilegible del Gerente Municipal en una carta emitida con sigla G.M: «CPCC. Hideo uniera»,
        # «cPcc. A MUNICIPA», «CPC GERENTE MUNI(». Si no es otra persona conocida, es el firmante habitual.
        if rem and firmante and rem != firmante and remitente_institucional(ficha) == GERENCIA \
                and FIRMA_CPC.match(rem) and not any(clave(rem) == clave(f) for f, _ in canon.formas):
            rem = firmante
            motivos.append('firma del Gerente Municipal unificada')
        if rem and rem != actual:
            nuevos['remitente'] = rem
        # Destinatario
        actual = ficha.get('destinatario') or ''
        dest = ' · '.join(dict.fromkeys(canon(v) for v in limpiar_lista(actual)))
        if not dest:
            sugerido, _ = sugerir(d.get('paginas') or [])
            dest = ' · '.join(dict.fromkeys(canon(v) for v in limpiar_lista(sugerido.get('destinatario'))))
            if dest:
                motivos.append('destinatario completado')
        elif dest != actual:
            motivos.append('destinatario limpiado/unificado')
        if dest and dest != actual:
            nuevos['destinatario'] = dest
        # Fecha (lectura OCR del PDF, solo si se pide)
        if con_fechas and not ficha.get('fecha'):
            try:
                ficha_pdf, _, _, _ = leer_pdf(repo.pdf(d['id']))
            except Exception as error:
                print(f'  No se pudo releer {d.get("original")}: {error}', file=sys.stderr)
            else:
                fecha = ficha_pdf.get('fecha')
                if fecha and str(fecha)[:4] == str(ficha.get('anio')):
                    nuevos['fecha'] = fecha
                    motivos.append('fecha leída del PDF')
        if nuevos:
            cambios.append((d, nuevos, motivos))
    return descartar_fechas_fuera_de_orden(docs, cambios)


def correlativo(ficha):
    numero = re.match(r'\d+', str(ficha.get('numero') or ''))
    return int(numero[0]) if numero else None


def descartar_fechas_fuera_de_orden(docs, cambios):
    """Los correlativos avanzan con el tiempo: una fecha leída que no cabe entre las de sus
    vecinos (p. ej. una fecha citada en el texto) no se guarda y queda para revisión manual."""
    nuevas = {d['id']: n['fecha'] for d, n, _ in cambios if 'fecha' in n}
    for d, nuevos, motivos in cambios:
        if 'fecha' not in nuevos:
            continue
        f = d['ficha']
        n = correlativo(f)
        vecinos = sorted((correlativo(o['ficha']), o['ficha']['fecha']) for o in docs
                         if o['id'] not in nuevas and o['ficha'].get('fecha') and o['ficha'].get('tipo') == f.get('tipo')
                         and o['ficha'].get('anio') == f.get('anio') and correlativo(o['ficha']) is not None)
        antes = [fe for m, fe in vecinos if m < n][-3:]
        despues = [fe for m, fe in vecinos if m > n][:3]
        if (antes and nuevos['fecha'] < min(antes)) or (despues and nuevos['fecha'] > max(despues)):
            print(f'  Fecha descartada por no cuadrar con los correlativos vecinos: {d.get("original")} {nuevos["fecha"]}')
            del nuevos['fecha']
            motivos.remove('fecha leída del PDF')
    return [(d, n, m) for d, n, m in cambios if n]


def main():
    sys.stdout.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--aplicar', action='store_true')
    parser.add_argument('--fechas', action='store_true', help='releer con OCR los PDF aprobados sin fecha (lento)')
    args = parser.parse_args()
    repo = MySQL()
    with conexion() as sql:
        sql.execute("SELECT id FROM documentos WHERE estado='aprobado'")
        claves = [f['id'] for f in sql.fetchall()]
    docs = [repo.get(c) for c in claves]
    cambios = proponer(docs, args.fechas, repo)
    resumen = collections.Counter(m for _, _, ms in cambios for m in ms)
    for d, nuevos, motivos in cambios:
        print(d.get('original'))
        for campo, valor in nuevos.items():
            print(f'    {campo}: {d["ficha"].get(campo) or "(vacío)"}  ->  {valor}')
    print(f'\nAprobados revisados: {len(docs)} · fichas con cambios: {len(cambios)}')
    for motivo, n in resumen.most_common():
        print(f'  {motivo}: {n}')
    if not args.aplicar:
        print('(vista previa: usa --aplicar para guardar)')
        return
    copia = Path(__file__).parent / 'data' / f'aprobados-antes-limpieza-{datetime.now():%Y%m%d-%H%M%S}.json'
    copia.write_text(json.dumps([{'id': d['id'], 'ficha': d['ficha']} for d, _, _ in cambios], ensure_ascii=False, indent=1), encoding='utf-8')
    guardados = 0
    for d, nuevos, motivos in cambios:
        d['ficha'] = {**d['ficha'], **nuevos}
        if repo.guardar(d, 'aprobado', motivo='Limpieza automática de datos: ' + ', '.join(motivos)):
            guardados += 1
        else:
            print(f'  No se guardó {d.get("original")}: cambió mientras se procesaba', file=sys.stderr)
    print(f'Guardadas: {guardados} · copia previa en {copia}')


if __name__ == '__main__':
    main()
