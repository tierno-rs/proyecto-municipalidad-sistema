"""Vuelve a leer los PDF pendientes con el OCR actual y archiva los que ya están completos.

Hace lo mismo que una carga nueva: lee el PDF (enderezando escaneos inclinados), completa
con el nombre del archivo y de la carpeta, y aplica la clasificación automática. Los que
siguen con dudas quedan pendientes con un motivo concreto («El PDF dice N° 053, pero el
archivo se llama N° 054…», «Falta el asunto…»).

Uso:  python reclasificar_pendientes.py                     (vista previa)
      python reclasificar_pendientes.py --aplicar --usuario <correo del administrador>
"""
import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent.parent))  # módulos del backend

import argparse
import collections
import sys

from fastapi import HTTPException

import app
from catalogo import asegurar_tipo
from lectura import completar_desde_archivo, leer_pdf
from mysql_db import conexion


def main():
    sys.stdout.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--aplicar', action='store_true')
    parser.add_argument('--usuario', help='correo del usuario que figura como aprobador (rol admin)')
    args = parser.parse_args()
    with conexion() as sql:
        if args.usuario:
            sql.execute("SELECT id,rol FROM usuarios WHERE correo=%s AND activo=1", (args.usuario,))
        else:
            sql.execute("SELECT id,rol FROM usuarios WHERE rol='admin' AND activo=1 ORDER BY creado LIMIT 1")
        fila = sql.fetchone()
        sql.execute("SELECT id FROM documentos WHERE estado='pendiente'")
        claves = [f['id'] for f in sql.fetchall()]
    if not fila or 'aprobar' not in app.PERMISOS[fila['rol']]:
        sys.exit('No se encontró un usuario activo con permiso para aprobar.')
    usuario = {'uid': fila['id'], 'rol': fila['rol']}
    resumen = collections.Counter()
    for clave in claves:
        doc = app.repo.get(clave)
        try:
            ficha, evidencia, paginas, avisos = leer_pdf(app.repo.pdf(clave))
        except Exception as error:
            print(f'{doc.get("original")}: no se pudo leer ({error})')
            continue
        completar_desde_archivo(ficha, evidencia, doc['original'], doc['origen'], paginas)
        if evidencia.get('tipo', {}).get('desde_carpeta') and ficha.get('tipo') and args.aplicar:
            ficha['tipo'] = asegurar_tipo(ficha['tipo']) or ficha['tipo']
        doc.update(ficha=ficha, evidencia=evidencia, paginas=paginas, avisos=avisos, giro_revisado=True)
        doc.pop('motivo_revision', None)
        app.clasificar_automaticamente(doc, usuario, None)
        if doc['estado'] == 'aprobado':
            print(f'ARCHIVADO   {doc["original"]}  ->  {" / ".join(doc["carpeta"])}')
            resumen['archivados'] += 1
        else:
            print(f'POR REVISAR {doc["original"]}: {doc.get("motivo_revision")}')
            resumen['por revisar'] += 1
        if not args.aplicar:
            continue
        try:
            guardado = app.repo.guardar_pendiente(doc, actor=usuario['uid'], motivo='Relectura con el OCR mejorado')
        except HTTPException as error:
            print(f'  No se archivó {doc["original"]}: {error.detail}')
            continue
        if not guardado:
            print(f'  No se guardó {doc["original"]}: cambió mientras se procesaba')
    print(f'\nPendientes revisados: {len(claves)} · ' + ' · '.join(f'{k}: {v}' for k, v in resumen.items()))
    if not args.aplicar:
        print('(vista previa: usa --aplicar para guardar)')


if __name__ == '__main__':
    main()
