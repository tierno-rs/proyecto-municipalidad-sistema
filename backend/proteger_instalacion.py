"""Deja la instalación lista para usarse en la oficina: usuario MySQL propio y respaldos protegidos.

Uso (desde la carpeta backend, con el backend detenido):

  python proteger_instalacion.py usuario-mysql
      Crea el usuario «archivo_app» con una contraseña larga generada al azar, comprueba que
      conecta y la guarda en .env (MYSQL_USER / MYSQL_PASSWORD). Se necesita MySQL encendido y
      que .env todavía use root. Nadie tiene que recordar esa contraseña: solo la usa el sistema.

  python proteger_instalacion.py respaldos --destino E:/respaldos-gerencia [--clave]
      Guarda los respaldos en otro disco o unidad de red (ARCHIVO_RESPALDOS). Con --clave genera
      la clave de cifrado AES-256 (ARCHIVO_RESPALDO_CLAVE) y la muestra UNA vez: anótala y guárdala
      fuera de esta PC; sin ella los respaldos cifrados no se pueden restaurar.

Antes de cambiar .env se guarda una copia como .env.antes-AAAAMMDD-HHMMSS.
"""
import argparse
import os
import re
import secrets
import shutil
import sys
from datetime import datetime
from pathlib import Path

import pymysql

ENV = Path(__file__).with_name('.env')


def leer_env():
    return ENV.read_text(encoding='utf-8') if ENV.exists() else ''


def escribir_env(cambios):
    """Reemplaza o agrega claves de .env conservando el resto del archivo y sus comentarios."""
    texto = leer_env()
    if ENV.exists():
        shutil.copy2(ENV, ENV.with_name(f'.env.antes-{datetime.now():%Y%m%d-%H%M%S}'))
    lineas = texto.splitlines()
    for clave, valor in cambios.items():
        nueva = f'{clave}={valor}'
        indices = [i for i, linea in enumerate(lineas) if re.match(rf'\s*{clave}\s*=', linea)]
        if indices:
            lineas[indices[0]] = nueva
            for i in reversed(indices[1:]):
                del lineas[i]  # Claves repetidas: la última ganaba y confundía.
        else:
            lineas.append(nueva)
    ENV.write_text('\n'.join(lineas) + '\n', encoding='utf-8')


def valor_env(clave, defecto=''):
    coincidencias = re.findall(rf'(?m)^\s*{clave}\s*=\s*(.*?)\s*$', leer_env())
    return coincidencias[-1] if coincidencias else defecto


def conectar(usuario, clave, base=None):
    return pymysql.connect(host=valor_env('MYSQL_HOST', '127.0.0.1'), port=int(valor_env('MYSQL_PORT', '3306')),
                           user=usuario, password=clave, database=base, connect_timeout=8)


def usuario_mysql(_):
    base = valor_env('MYSQL_DATABASE', 'sgd_tamburco')
    if not re.fullmatch(r'[A-Za-z0-9_]{1,64}', base):
        sys.exit('MYSQL_DATABASE no es un nombre de base válido.')
    actual, clave_actual = valor_env('MYSQL_USER', 'root'), valor_env('MYSQL_PASSWORD')
    if actual != 'root':
        sys.exit(f'.env ya usa el usuario «{actual}». No se cambió nada.')
    clave = secrets.token_urlsafe(32)
    try:
        raiz = conectar('root', clave_actual)
    except pymysql.MySQLError as error:
        sys.exit(f'No se pudo entrar a MySQL como root: {error}. Enciende MySQL en XAMPP.')
    with raiz, raiz.cursor() as sql:
        for host in ('localhost', '127.0.0.1'):
            sql.execute('CREATE USER IF NOT EXISTS %s@%s IDENTIFIED BY %s', ('archivo_app', host, clave))
            sql.execute('ALTER USER %s@%s IDENTIFIED BY %s', ('archivo_app', host, clave))
            sql.execute(f'GRANT SELECT, INSERT, UPDATE, DELETE, CREATE, ALTER, INDEX, REFERENCES ON `{base}`.* TO %s@%s',
                        ('archivo_app', host))
            # Bases temporales de las pruebas y de las restauraciones de prueba.
            for patron in ('archivo\\_test\\_%', 'archivo\\_e2e\\_%'):
                sql.execute(f'GRANT ALL PRIVILEGES ON `{patron}`.* TO %s@%s', ('archivo_app', host))
        sql.execute('FLUSH PRIVILEGES')
    try:
        with conectar('archivo_app', clave, base) as prueba, prueba.cursor() as sql:
            sql.execute('SELECT COUNT(*) FROM documentos')
            total = sql.fetchone()[0]
    except pymysql.MySQLError as error:
        sys.exit(f'El usuario se creó, pero no pudo conectarse ({error}). .env no se modificó.')
    escribir_env({'MYSQL_USER': 'archivo_app', 'MYSQL_PASSWORD': clave})
    print(f'Listo: el sistema usará «archivo_app» ({total} documentos visibles). Reinicia el backend.')
    print('DBeaver y phpMyAdmin pueden seguir usando root.')


def respaldos(args):
    cambios = {}
    if args.destino:
        destino = Path(args.destino).expanduser()
        if not destino.is_absolute():
            sys.exit('Indica la ruta completa, por ejemplo E:/respaldos-gerencia o \\\\servidor\\respaldos.')
        destino.mkdir(parents=True, exist_ok=True)
        prueba = destino / '.prueba-escritura'
        prueba.write_text('ok', encoding='utf-8')
        prueba.unlink()
        datos = Path(valor_env('ARCHIVO_DATA') or Path(__file__).with_name('data')).resolve()
        if os.path.splitdrive(str(destino.resolve()))[0].lower() == os.path.splitdrive(str(datos))[0].lower():
            print(f'Aviso: {destino} está en el mismo disco que los datos ({datos}). Usa un disco externo o unidad de red.')
        cambios['ARCHIVO_RESPALDOS'] = destino.as_posix()
    if args.clave:
        if valor_env('ARCHIVO_RESPALDO_CLAVE'):
            sys.exit('Ya hay una clave de respaldo en .env. No se reemplazó (los respaldos anteriores la necesitan).')
        clave = secrets.token_urlsafe(24)
        cambios['ARCHIVO_RESPALDO_CLAVE'] = clave
    if not cambios:
        sys.exit('Indica --destino, --clave o ambos.')
    escribir_env(cambios)
    if args.clave:
        print('\nCLAVE DE LOS RESPALDOS (anótala y guárdala fuera de esta PC; no se volverá a mostrar):\n')
        print('    ' + cambios['ARCHIVO_RESPALDO_CLAVE'] + '\n')
    print('Listo. Reinicia el backend y crea un respaldo en Administración > Respaldos para comprobarlo.')


def main():
    sys.stdout.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest='accion', required=True)
    sub.add_parser('usuario-mysql').set_defaults(funcion=usuario_mysql)
    opcion = sub.add_parser('respaldos')
    opcion.add_argument('--destino')
    opcion.add_argument('--clave', action='store_true')
    opcion.set_defaults(funcion=respaldos)
    args = parser.parse_args()
    args.funcion(args)


if __name__ == '__main__':
    main()
