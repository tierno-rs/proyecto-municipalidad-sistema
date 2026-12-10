"""Reclasifica registros existentes con evidencia del codigo o destinatario.

Sin --aplicar solo informa. Conserva estado, contenido del PDF y nombre.
"""
import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent.parent))  # módulos del backend

import argparse
import copy
import json
from datetime import datetime
from pathlib import Path

from lectura import identificar_movimiento
from mysql_db import conexion
from repositorio_mysql import MySQL


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--aplicar', action='store_true')
    args = parser.parse_args()
    repo = MySQL()
    with conexion() as sql:
        sql.execute('SELECT datos FROM documentos')
        documentos = [json.loads(fila['datos']) for fila in sql.fetchall()]
    cambios = []
    comprobados = 0
    for original in documentos:
        if original['estado'] == 'vinculado':
            continue
        doc = copy.deepcopy(original)
        identificar_movimiento(doc['ficha'], doc['evidencia'], doc.get('paginas', []), doc['origen'])
        prueba = doc['evidencia'].get('movimiento', {}).get('origen', '')
        # Las carpetas antiguas no justifican reclasificar fichas aprobadas.
        if not prueba or 'confirmar' in prueba.lower() or 'ambiguo' in prueba.lower():
            continue
        comprobados += 1
        movimiento = doc['ficha'].get('movimiento')
        if movimiento not in ('Emitido', 'Recibido'):
            continue
        if doc['estado'] == 'aprobado':
            doc['carpeta'] = [str(doc['ficha']['anio']), doc['ficha']['tipo'],
                              'Emitidos' if movimiento == 'Emitido' else 'Recibidos']
        if doc != original:
            cambios.append((original, doc))
        if movimiento != original['ficha'].get('movimiento'):
            print(original['original'], original['ficha'].get('movimiento'), '->', movimiento, flush=True)
    if args.aplicar and cambios:
        respaldo = Path(__file__).resolve().parent.parent / 'data' / ('antes-reclasificacion-' + datetime.now().strftime('%Y%m%d-%H%M%S') + '.json')
        respaldo.write_text(json.dumps([antes for antes, _ in cambios], ensure_ascii=False, indent=2), encoding='utf-8')
        with conexion() as sql:
            sql.execute("SELECT id FROM usuarios WHERE rol='admin' AND activo=1 ORDER BY creado LIMIT 1")
            administrador=sql.fetchone()
        if not administrador:
            raise RuntimeError('Se necesita una cuenta administradora activa para registrar la corrección.')
        for antes, doc in cambios:
            if not repo.guardar(doc, antes['estado'], administrador['id'],
                    'Clasificación relativa a Gerencia: GM emitido; Concejo, Alcaldía y otras dependencias recibido.'):
                raise RuntimeError('Una ficha cambió durante la corrección. No se sobrescribió; vuelve a ejecutar para las restantes.')
        print('Respaldo:', respaldo.name)
    print('Registros inspeccionados:', len(documentos), 'Con evidencia:', comprobados,
          'Fichas actualizadas:' if args.aplicar else 'Fichas a actualizar:', len(cambios))


if __name__ == '__main__':
    main()
