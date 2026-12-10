"""Vacía el archivo documental con respaldo previo; ejecutar con el backend detenido."""
import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent.parent))  # módulos del backend

import argparse
import json
import os
import shutil
from datetime import datetime, timezone

from mysql_db import conexion
from respaldos import crear_respaldo, verificar_respaldo, directorio_datos, directorio_respaldos


def vaciar(confirmacion):
    base = os.getenv('MYSQL_DATABASE', 'sgd_tamburco')
    if confirmacion != base:
        raise ValueError('La confirmación debe coincidir con MYSQL_DATABASE.')
    datos = directorio_datos()
    respaldos = directorio_respaldos()
    if respaldos == datos or not respaldos.is_relative_to(datos):
        raise ValueError('Para esta limpieza, ARCHIVO_RESPALDOS debe estar dentro de ARCHIVO_DATA.')
    for nombre in ('pdf', 'cola', 'ia'):
        carpeta = datos / nombre
        if carpeta.is_symlink() or not carpeta.resolve().is_relative_to(datos):
            raise ValueError('Ruta de archivos no válida.')
    with conexion() as sql:
        sql.execute("SELECT COUNT(*) n FROM carga_archivos WHERE estado='procesando'")
        if sql.fetchone()['n']:
            raise ValueError('Hay cargas procesándose. Detén el backend y resuélvelas antes de continuar.')
    respaldo = crear_respaldo()
    _, contenido = verificar_respaldo(respaldo)
    cantidad = len(contenido['documentos'])
    with conexion() as sql:
        sql.execute('SELECT COUNT(*) n FROM documentos')
        if sql.fetchone()['n'] != cantidad:
            raise ValueError('El archivo cambió durante el respaldo. No se vació.')
        for tabla in ('expediente_documentos', 'documento_metricas', 'analisis_ia',
                      'carga_archivos', 'procesamientos_ocr', 'archivos_documento',
                      'documentos_relacionados', 'revisiones_documento', 'documento_personas'):
            sql.execute(f'DELETE FROM `{tabla}`')
        sql.execute('UPDATE auditoria SET documento_id=NULL WHERE documento_id IS NOT NULL')
        sql.execute('DELETE FROM documentos')
        sql.execute('DELETE FROM lotes_carga')
        sql.execute('DELETE FROM personas')
        sql.execute("INSERT INTO auditoria(accion,entidad,detalle) VALUES('reiniciar_archivo','sistema',%s)",
                    (json.dumps({'documentos_retirados': cantidad, 'respaldo': str(respaldo)}, ensure_ascii=False),))
    destino = respaldos / ('retirados-' + datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S'))
    destino.mkdir()
    for nombre in ('pdf', 'cola', 'ia'):
        carpeta = datos / nombre
        if carpeta.exists():
            shutil.move(str(carpeta), str(destino / nombre))
        carpeta.mkdir(exist_ok=True)
    with conexion() as sql:
        sql.execute('SELECT COUNT(*) n FROM documentos')
        assert sql.fetchone()['n'] == 0
    return {'documentos_retirados': cantidad, 'respaldo': str(respaldo), 'archivos_retirados': str(destino)}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--confirmar-base', required=True)
    print(json.dumps(vaciar(parser.parse_args().confirmar_base), ensure_ascii=False))
