"""Copia la base local (MariaDB/XAMPP) a la base en la nube definida en .env.nube.

Uso: .venv/Scripts/python.exe copiar_a_nube.py
Crea las tablas en la nube (sin el índice FULLTEXT, que TiDB no usa) y copia todas las filas.
Si la base de la nube ya tiene tablas, se detiene para no pisar datos.
"""
import re
import sys
from pathlib import Path

import pymysql
from dotenv import dotenv_values

AQUI = Path(__file__).parent
local = dotenv_values(AQUI / '.env')
nube = dotenv_values(AQUI / '.env.nube')


def abrir(cfg, base=True):
    return pymysql.connect(
        host=cfg.get('MYSQL_HOST', '127.0.0.1'), port=int(cfg.get('MYSQL_PORT', '3306')),
        user=cfg.get('MYSQL_USER', 'root'), password=cfg.get('MYSQL_PASSWORD', ''),
        database=cfg.get('MYSQL_DATABASE', 'sgd_tamburco') if base else None, charset='utf8mb4',
        ssl={'ca': cfg['MYSQL_SSL_CA']} if cfg.get('MYSQL_SSL_CA') else None,
        read_timeout=300, write_timeout=300, autocommit=False)


def adaptar(ddl):
    ddl = re.sub(r',\s*FULLTEXT KEY [^\n]*', '', ddl)  # TiDB no usa MATCH…AGAINST
    return re.sub(r'\s*ENGINE=\w+', '', ddl)


def main():
    if not nube.get('MYSQL_PASSWORD') or 'ESCRIBE_AQUI' in nube['MYSQL_PASSWORD']:
        sys.exit('Falta la contraseña en .env.nube')
    base = nube.get('MYSQL_DATABASE', 'sgd_tamburco')
    origen = abrir(local)
    destino = abrir(nube, base=False)
    with destino.cursor() as d:
        d.execute(f'CREATE DATABASE IF NOT EXISTS `{base}`')
        d.execute(f'USE `{base}`')
        d.execute('SHOW TABLES')
        if d.fetchall():
            sys.exit('La base en la nube ya tiene tablas; no se copia nada para no pisar datos.')
        d.execute('SET FOREIGN_KEY_CHECKS=0')
    with origen.cursor() as o:
        o.execute('SHOW FULL TABLES WHERE Table_type="BASE TABLE"')
        tablas = [list(f)[0] for f in o.fetchall()]
    for tabla in tablas:
        with origen.cursor() as o, destino.cursor() as d:
            o.execute(f'SHOW CREATE TABLE `{tabla}`')
            d.execute(adaptar(o.fetchone()[1]))
            o.execute(f'SELECT * FROM `{tabla}`')
            columnas = ', '.join(f'`{c[0]}`' for c in o.description)
            marcas = ', '.join(['%s'] * len(o.description))
            total = 0
            while True:
                filas = o.fetchmany(200)
                if not filas:
                    break
                d.executemany(f'INSERT INTO `{tabla}` ({columnas}) VALUES ({marcas})', filas)
                destino.commit()
                total += len(filas)
            print(f'{tabla}: {total} filas', flush=True)
    with destino.cursor() as d:
        d.execute('SET FOREIGN_KEY_CHECKS=1')
    destino.commit()
    print('Copia terminada.')


if __name__ == '__main__':
    main()
