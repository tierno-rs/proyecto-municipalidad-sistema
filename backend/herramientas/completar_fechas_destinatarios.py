"""Completa la fecha y el destinatario de los documentos aprobados que los tienen vacíos.

Usa la misma búsqueda que la pantalla «Corregir ficha aprobada» (lectura.buscar_faltantes):
texto guardado → cabecera solo con tinta negra (sin sellos de color) → lectura OCR completa →
línea «Tamburco, …» tapada por el sello (varias versiones OCR y, si Ollama está activo, la IA visual local
en varios recortes que deben coincidir) → fechador del sello si el documento no tiene línea de fecha.
Corrige los dígitos que el OCR confunde en el día («0Í», «Dl», «3D») y el año imposible («2924»),
lee la «FECHA :» rotulada de las cartas múltiples y, en acuerdos con la cabecera ilegible, la fecha
de la sesión de concejo si coincide con el mes o el día legibles. No se completa el destinatario
de acuerdos ni anexos (pedidos y órdenes del SIGA), que no lo llevan.

Nunca reemplaza un valor que ya existe. Antes de guardar deja una copia JSON de las fichas que
cambian en data/historial-correcciones/.
Uso:  python completar_fechas_destinatarios.py            (solo muestra lo que haría)
      python completar_fechas_destinatarios.py --aplicar  (guarda los cambios)
      python completar_fechas_destinatarios.py --sin-ocr  (solo el texto guardado, más rápido)
"""
import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent.parent))  # módulos del backend

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

import ia
from app import TIPOS_CON_DESTINATARIO, datos_faltantes
from lectura import buscar_faltantes, normalizar
from mysql_db import conexion
from repositorio_mysql import MySQL


def main():
    sys.stdout.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--aplicar', action='store_true')
    parser.add_argument('--sin-ocr', action='store_true', help='no vuelve a leer los PDF (más rápido)')
    parser.add_argument('--sin-ia', action='store_true', help='no usa el modelo visual local (Ollama)')
    parser.add_argument('--excluir', action='append', default=[], metavar='NOMBRE',
                        help='omite un documento cuya lectura se comprobó errónea (se puede repetir)')
    args = parser.parse_args()
    repo = MySQL()
    with conexion() as sql:
        sql.execute("SELECT id FROM usuarios WHERE rol='admin' AND activo=1 ORDER BY creado LIMIT 1")
        actor = sql.fetchone()['id']
    pendientes = [doc['id'] for doc in repo.listar('aprobado', False) if datos_faltantes(doc['ficha'], doc)]
    print(f'{len(pendientes)} fichas incompletas\n')
    cambios, siguen = [], []
    for clave in pendientes:
        doc = repo.get(clave)
        ficha, antes = doc['ficha'], dict(doc['ficha'])
        nombre = doc.get('nombre') or doc['original']
        if any(parte.lower() in nombre.lower() for parte in args.excluir):
            continue
        valores, evidencia = buscar_faltantes(
            ficha, doc.get('paginas') or [], lambda: repo.pdf(clave), con_ocr=not args.sin_ocr,
            buscar_destinatario=normalizar(ficha.get('tipo') or '') in TIPOS_CON_DESTINATARIO,
            transcribir=None if args.sin_ia or args.sin_ocr or not ia.habilitada() else ia.transcribir_linea_fecha)
        for campo, valor in valores.items():
            ficha[campo] = valor
            fuente = evidencia.get(campo) or {}
            doc.setdefault('evidencia', {})[campo] = {
                **fuente, 'origen': (fuente.get('origen') or 'Texto del documento') + '; completado después de aprobar'}
        if valores:
            cambios.append((doc, antes))
            print(nombre)
            for campo, valor in valores.items():
                print(f'     {campo} → {str(valor)[:150]}  «{((evidencia.get(campo) or {}).get("linea") or "")[:60]}»')
        if faltan := datos_faltantes(ficha, doc):
            siguen.append(f'{nombre}: falta {" y ".join(faltan)}')
        sys.stdout.flush()
    print(f'\n{len(cambios)} fichas con cambios')
    if siguen:
        print(f'{len(siguen)} siguen incompletas (completar a mano mirando el PDF):')
        for linea in siguen:
            print('    ', linea)
    if not args.aplicar:
        print('(vista previa: usa --aplicar para guardar)')
        return
    if not cambios:
        return
    carpeta = Path(__file__).resolve().parent.parent / 'data' / 'historial-correcciones'
    carpeta.mkdir(parents=True, exist_ok=True)
    copia = carpeta / f"fechas-destinatarios-antes-{datetime.now():%Y%m%d-%H%M%S}.json"
    copia.write_text(json.dumps({d['id']: a for d, a in cambios}, ensure_ascii=False, indent=1), encoding='utf-8')
    print(f'Copia de las fichas anteriores: {copia}')
    guardados = sum(bool(repo.guardar(d, 'aprobado', actor, 'Fecha o destinatario completados con una nueva lectura', 'correccion'))
                    for d, _ in cambios)
    print(f'Guardadas: {guardados} de {len(cambios)}')


if __name__ == '__main__':
    main()
