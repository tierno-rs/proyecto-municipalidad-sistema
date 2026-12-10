"""Corrige el año de la fecha de los documentos aprobados cuando no coincide con el año de su número.

La numeración se reinicia cada año, así que la CARTA N° 127-2024 no pudo emitirse en 2023: la fecha
«23 de abril del 2023» es un error del papel (típico a inicios de año) o un sello mal leído por el OCR.
Se conserva el día y el mes y se usa el año del número; la evidencia guarda lo que decía el documento.
Solo corrige diferencias de 1 a 3 años. Antes de guardar deja una copia JSON en
data/historial-correcciones/.
Uso:  python corregir_anio_fechas.py            (solo muestra lo que haría)
      python corregir_anio_fechas.py --aplicar  (guarda los cambios)
"""
import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent.parent))  # módulos del backend

import argparse
import json
import sys
from datetime import date, datetime
from pathlib import Path

from mysql_db import conexion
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
        sql.execute("SELECT id FROM documentos WHERE estado='aprobado' "
                    "AND JSON_UNQUOTE(JSON_EXTRACT(datos,'$.ficha.fecha')) REGEXP '^[0-9]{4}-' "
                    "AND anio <> LEFT(JSON_UNQUOTE(JSON_EXTRACT(datos,'$.ficha.fecha')),4) ORDER BY nombre")
        ids = [fila['id'] for fila in sql.fetchall()]
    cambios, revisar = [], []
    for clave in ids:
        doc = repo.get(clave)
        ficha = doc['ficha']
        anterior, anio = str(ficha['fecha']), int(ficha['anio'])
        nombre = doc.get('nombre') or doc['original']
        if not 1 <= abs(int(anterior[:4]) - anio) <= 3:
            revisar.append(f'{nombre}: {anterior}')
            continue
        try:
            nueva = date(anio, int(anterior[5:7]), int(anterior[8:10])).isoformat()
        except ValueError:
            revisar.append(f'{nombre}: {anterior}')
            continue
        antes = dict(ficha)
        ficha['fecha'] = nueva
        evidencia = doc.setdefault('evidencia', {})
        evidencia['fecha'] = {**(evidencia.get('fecha') or {}), 'corregido_por_nombre': True,
                              'origen': f'En el documento dice «{anterior[:4]}», pero su número es de {anio}; '
                                        f'se usa el año del número'}
        cambios.append((doc, antes))
        print(f'{nombre}\n    {anterior} → {nueva}  «{(evidencia["fecha"].get("linea") or "")[:60]}»')
    print(f'\n{len(cambios)} fechas a corregir')
    for linea in revisar:
        print('    revisar a mano:', linea)
    if not args.aplicar:
        print('(vista previa: usa --aplicar para guardar)')
        return
    if not cambios:
        return
    carpeta = Path(__file__).resolve().parent.parent / 'data' / 'historial-correcciones'
    carpeta.mkdir(parents=True, exist_ok=True)
    copia = carpeta / f"anio-fechas-antes-{datetime.now():%Y%m%d-%H%M%S}.json"
    copia.write_text(json.dumps({d['id']: a for d, a in cambios}, ensure_ascii=False, indent=1), encoding='utf-8')
    print(f'Copia de las fichas anteriores: {copia}')
    guardados = sum(bool(repo.guardar(d, 'aprobado', actor, 'Año de la fecha igual al del número del documento', 'correccion'))
                    for d, _ in cambios)
    print(f'Guardadas: {guardados} de {len(cambios)}')


if __name__ == '__main__':
    main()
