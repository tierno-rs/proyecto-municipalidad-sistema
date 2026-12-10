"""Corrige las siglas mal leídas por el OCR usando las del nombre original del PDF.

Solo cuando el tipo, número y año del nombre original coinciden con la ficha y las siglas leídas
son una variante confundible (G.M-IMDT, G.iVi, MD por MDT-CM…). Recalcula el nombre de descarga.
Antes de guardar deja una copia JSON de las fichas que cambian en data/historial-correcciones/.
Uso:  python corregir_siglas.py            (solo muestra lo que haría)
      python corregir_siglas.py --aplicar  (guarda los cambios)
"""
import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent.parent))  # módulos del backend

import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path

from lectura import siglas_confundidas, sugerir
from mysql_db import conexion
from nombres import nombre_desde_ficha
from repositorio_mysql import MySQL


def main():
    sys.stdout.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--aplicar', action='store_true')
    args = parser.parse_args()
    repo = MySQL()
    with conexion() as sql:
        sql.execute("SELECT id FROM usuarios WHERE rol='admin' AND activo=1 ORDER BY creado LIMIT 1")
        actor = sql.fetchone()['id']
        sql.execute("SELECT id, estado FROM documentos WHERE estado IN ('aprobado','pendiente')")
        filas = sql.fetchall()
    cambios = []
    for fila in filas:
        doc = repo.get(fila['id'])
        ficha, evidencia = doc['ficha'], doc.setdefault('evidencia', {})
        original = Path(re.split(r'[\/]', str(doc.get('original') or ''))[-1]).stem
        nombre_pdf, _ = sugerir([original])
        if not (ficha.get('siglas') and nombre_pdf.get('siglas')):
            continue
        mismo = lambda c: re.sub(r'\D', '', str(ficha.get(c) or '')).lstrip('0') == re.sub(r'\D', '', str(nombre_pdf.get(c) or '')).lstrip('0')
        if not (mismo('numero') and mismo('anio') and siglas_confundidas(ficha['siglas'], nombre_pdf['siglas'])):
            continue
        antes = {'ficha': dict(ficha), 'nombre': doc.get('nombre')}
        leidas = ficha['siglas']
        ficha['siglas'] = nombre_pdf['siglas']
        evidencia['siglas'] = {'origen': f'Nombre del PDF (el OCR leyó «{leidas}», caracteres que se confunden en el escaneo)',
                               'linea': original, 'corregido_por_nombre': True}
        nuevo = nombre_desde_ficha(ficha)
        if doc.get('nombre') and nuevo and doc['nombre'] != nuevo and fila['estado'] == 'aprobado':
            if repo.existe_nombre(nuevo):
                print(f'OMITIDO (ya existe {nuevo}): {doc["nombre"]}')
                continue
            doc['nombre'] = nuevo
        cambios.append((doc, fila['estado'], antes))
        print(f"{antes['nombre'] or original} · siglas {leidas} → {ficha['siglas']}\n    nombre → {doc.get('nombre')}")
    print(f'\n{len(cambios)} fichas con cambios')
    if not args.aplicar:
        print('(vista previa: usa --aplicar para guardar)')
        return
    carpeta = Path(__file__).resolve().parent.parent / 'data' / 'historial-correcciones'
    carpeta.mkdir(parents=True, exist_ok=True)
    copia = carpeta / f"siglas-antes-{datetime.now():%Y%m%d-%H%M%S}.json"
    copia.write_text(json.dumps({d['id']: a for d, _, a in cambios}, ensure_ascii=False, indent=1), encoding='utf-8')
    print(f'Copia de las fichas anteriores: {copia}')
    guardados = sum(bool(repo.guardar(d, estado, actor, 'Siglas corregidas con el nombre original del PDF', 'correccion'))
                    for d, estado, _ in cambios)
    print(f'Guardadas: {guardados} de {len(cambios)}')


if __name__ == '__main__':
    main()
