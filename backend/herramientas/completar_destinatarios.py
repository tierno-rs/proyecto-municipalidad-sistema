"""Completa todos los destinatarios de las cartas múltiples ya guardadas.

Antes solo se guardaba la primera persona del bloque «A:». Se vuelve a leer ese bloque en el texto
de la primera página (sin OCR) y, cuando trae dos o más personas con su cargo, se guardan todas
separadas por «; ». Antes de guardar deja una copia JSON de las fichas que cambian en
data/historial-correcciones/.
Uso:  python completar_destinatarios.py            (solo muestra lo que haría)
      python completar_destinatarios.py --aplicar  (guarda los cambios)
"""
import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent.parent))  # módulos del backend

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

from lectura import extraer_intervinientes
from mysql_db import conexion
from personas import normalizar_personas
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
        if not doc.get('paginas'):
            continue
        leido, fuentes = {}, {}
        extraer_intervinientes(doc['paginas'][0], leido, fuentes)
        if '; ' not in leido.get('destinatario', ''):
            continue
        nuevo = normalizar_personas(leido['destinatario'])
        ficha = doc['ficha']
        if nuevo == ficha.get('destinatario'):
            continue
        antes = dict(ficha)
        ficha['destinatario'] = nuevo
        doc.setdefault('evidencia', {})['destinatario'] = {**fuentes['destinatario'],
                                                           'normalizado': 'Nombre y cargo corregidos con el directorio de funcionarios'}
        cambios.append((doc, fila['estado'], antes))
        print(f"{doc.get('nombre') or doc['original']}\n    antes: {antes.get('destinatario') or '(vacío)'}")
        for persona in nuevo.split('; '):
            print('    →', persona)
    print(f'\n{len(cambios)} fichas con cambios')
    if not args.aplicar:
        print('(vista previa: usa --aplicar para guardar)')
        return
    carpeta = Path(__file__).resolve().parent.parent / 'data' / 'historial-correcciones'
    carpeta.mkdir(parents=True, exist_ok=True)
    copia = carpeta / f"destinatarios-antes-{datetime.now():%Y%m%d-%H%M%S}.json"
    copia.write_text(json.dumps({d['id']: a for d, _, a in cambios}, ensure_ascii=False, indent=1), encoding='utf-8')
    print(f'Copia de las fichas anteriores: {copia}')
    guardados = sum(bool(repo.guardar(d, estado, actor, 'Todos los destinatarios de la carta múltiple', 'correccion'))
                    for d, estado, _ in cambios)
    print(f'Guardadas: {guardados} de {len(cambios)}')


if __name__ == '__main__':
    main()
