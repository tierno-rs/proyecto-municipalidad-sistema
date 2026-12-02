"""Comprueba MySQL de XAMPP sin mostrar contraseñas ni modificar registros."""
import argparse
import os

from pymysql import MySQLError
from mysql_db import conexion, inicializar


def comprobar():
    with conexion() as sql:
        sql.execute('SELECT DATABASE() base,VERSION() version')
        servidor = sql.fetchone()
        sql.execute('SHOW TABLES')
        tablas = {next(iter(fila.values())) for fila in sql.fetchall()}
        for tabla in ('documentos', 'usuarios'):
            if tabla in tablas:
                sql.execute(f'SELECT COUNT(*) cantidad FROM `{tabla}`')
                servidor[tabla] = sql.fetchone()['cantidad']
    print('Conexion correcta: backend -> MySQL/MariaDB de XAMPP')
    print(f"Servidor: {os.getenv('MYSQL_HOST','127.0.0.1')}:{os.getenv('MYSQL_PORT','3306')}")
    print(f"Base: {servidor['base']} | Version: {servidor['version']}")
    print(f"Tablas: {len(tablas)} | Documentos: {servidor.get('documentos',0)} | Usuarios: {servidor.get('usuarios',0)}")
    requeridas = {'anios_archivo','documentos','usuarios','sesiones','intentos_acceso',
                  'tipos_documentales','areas','ubicaciones_fisicas','carpetas','personas',
                  'documento_personas','lotes_carga','archivos_documento','procesamientos_ocr',
                  'revisiones_documento','documentos_relacionados','auditoria','carga_archivos','analisis_ia'}
    faltantes = requeridas - tablas
    if faltantes:
        print('Faltan tablas de la actualizacion: ' + ', '.join(sorted(faltantes)))
        print('Ejecuta actualizar_sistema_xampp.sql como script en DBeaver (Alt+X).')
        return 2
    print('Estructura compatible con el backend actual.')
    return 0


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--preparar', action='store_true', help='Crear las tablas que faltan sin borrar registros existentes.')
    args = parser.parse_args()
    try:
        if args.preparar:
            inicializar()
        raise SystemExit(comprobar())
    except MySQLError as error:
        print('No se pudo conectar o consultar MySQL. Enciende MySQL en XAMPP y revisa backend/.env.')
        print('Codigo del servidor: ' + str(error.args[0]))
        raise SystemExit(1)
