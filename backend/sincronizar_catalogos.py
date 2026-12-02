"""Conecta los registros existentes con las tablas relacionales sin cambiar sus fichas."""
import argparse
import json

from integracion import sincronizar
from mysql_db import conexion
from repositorio_mysql import MySQL


def sincronizar_existentes(repo):
    cantidad = 0
    with conexion() as sql:
        sql.execute('SELECT id FROM documentos ORDER BY documento_principal IS NOT NULL,id')
        claves = [fila['id'] for fila in sql.fetchall()]
    for clave in claves:
        with conexion() as sql:
            sql.execute('SELECT datos FROM documentos WHERE id=%s FOR UPDATE', (clave,))
            doc = json.loads(sql.fetchone()['datos'])
            sql.execute('SELECT id FROM archivos_documento WHERE documento_id=%s LIMIT 1', (clave,))
            if sql.fetchone():
                continue
            sincronizar(sql, doc, repo.pdf_local)
            cantidad += 1
    return cantidad


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--aplicar', action='store_true')
    args = parser.parse_args()
    if not args.aplicar:
        print('Usa --aplicar después de ejecutar el SQL y crear un respaldo. No cambia datos de las fichas ni PDF.')
    else:
        print(f'Registros integrados: {sincronizar_existentes(MySQL())}')
