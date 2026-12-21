import os
import re
from contextlib import contextmanager
from pathlib import Path

import pymysql
from dotenv import load_dotenv

load_dotenv(Path(__file__).with_name('.env'))

# Cada conexión sin opciones SSL (modo «preferido») creaba su propio contexto TLS y volvía a cargar los
# certificados de Windows: ~40 ms en cada consulta. El contexto es el mismo siempre, así que se reutiliza.
_crear_contexto_ssl = pymysql.connections.Connection._create_ssl_ctx
_contexto_ssl = None


def _contexto_ssl_reutilizado(self, opciones):
    global _contexto_ssl
    if opciones == {}:
        if _contexto_ssl is None:
            _contexto_ssl = _crear_contexto_ssl(self, opciones)
        return _contexto_ssl
    return _crear_contexto_ssl(self, opciones)


pymysql.connections.Connection._create_ssl_ctx = _contexto_ssl_reutilizado


def mensaje_mysql(error):
    codigo=error.args[0] if error.args else None
    if codigo==1130:
        return 'MySQL está encendido, pero rechaza la conexión de este equipo. Revisa las tablas y permisos de MySQL en XAMPP.'
    if codigo==1045:
        return 'MySQL rechazó las credenciales. Revisa MYSQL_USER y MYSQL_PASSWORD del backend.'
    if codigo in (2002,2003,2006,2013):
        return 'MySQL no está disponible. Inícialo en XAMPP y vuelve a intentarlo; no necesitas reiniciar el backend.'
    return 'No se pudo completar la operación en MySQL. Comprueba el servidor y el esquema de la base.'


def conectar(base=True, nombre=None, streaming=False, autocommit=False):
    """Conexión suelta (la cierra quien la abre). Para el uso normal, `conexion()`."""
    return pymysql.connect(
        host=os.getenv('MYSQL_HOST', '127.0.0.1'),
        port=int(os.getenv('MYSQL_PORT', '3306')),
        user=os.getenv('MYSQL_USER', 'root'),
        password=os.getenv('MYSQL_PASSWORD', ''),
        database=(nombre or os.getenv('MYSQL_DATABASE', 'sgd_tamburco')) if base else None,
        charset='utf8mb4', cursorclass=pymysql.cursors.SSDictCursor if streaming else pymysql.cursors.DictCursor,
        connect_timeout=8, read_timeout=30, write_timeout=30, autocommit=autocommit,
        # Bases en la nube (Aiven y similares) exigen TLS verificado con su certificado (ca.pem).
        ssl={'ca': os.getenv('MYSQL_SSL_CA')} if os.getenv('MYSQL_SSL_CA') else None,
    )


@contextmanager
def conexion(base=True, nombre=None, streaming=False):
    db = conectar(base, nombre, streaming)
    try:
        with db.cursor() as cursor:
            yield cursor
        db.commit()
    except BaseException:
        db.rollback()
        raise
    finally:
        db.close()


def inicializar(nombre=None):
    nombre = nombre or os.getenv('MYSQL_DATABASE', 'sgd_tamburco')
    if not re.fullmatch(r'[a-zA-Z0-9_]{1,64}', nombre):
        raise ValueError('MYSQL_DATABASE solo admite letras, números y guion bajo.')
    with conexion(base=False) as sql:
        sql.execute(f'CREATE DATABASE IF NOT EXISTS `{nombre}` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci')
    esquema = Path(__file__).with_name('esquema_mysql.sql').read_text(encoding='utf-8')
    ampliacion = Path(__file__).parent.parent / 'ampliar_sgd_tamburco.sql'
    # La misma ampliación se entrega para ejecución explícita en DBeaver.
    # No seleccionar otra BD con USE: respetar siempre MYSQL_DATABASE.
    esquema += '\n' + '\n'.join(linea for linea in ampliacion.read_text(encoding='utf-8').splitlines()
                              if not linea.lstrip().startswith(('--', 'USE ')))
    esquema += '\n' + Path(__file__).with_name('gestion_mysql.sql').read_text(encoding='utf-8')
    esquema += '\n' + Path(__file__).with_name('ia_mysql.sql').read_text(encoding='utf-8')
    esquema += '\n' + (Path(__file__).parent.parent / 'operaciones_sistema.sql').read_text(encoding='utf-8')
    with conexion(nombre=nombre) as sql:
        for sentencia in esquema.split(';'):
            if sentencia.strip():
                sql.execute(sentencia)
        completar_metricas(sql)
        from catalogo import unificar
        from busqueda import completar_textos
        unificar(sql)
        completar_textos(sql)


def completar_metricas(sql):
    sql.execute("INSERT INTO documento_metricas (documento_id,creado,aprobado,creado_por) "
                "SELECT d.id,STR_TO_DATE(LEFT(JSON_UNQUOTE(JSON_EXTRACT(d.datos,'$.creado')),19),'%%Y-%%m-%%dT%%H:%%i:%%s'),"
                "STR_TO_DATE(LEFT(NULLIF(JSON_UNQUOTE(JSON_EXTRACT(d.datos,'$.aprobado')),'null'),19),'%%Y-%%m-%%dT%%H:%%i:%%s'),"
                "NULLIF(JSON_UNQUOTE(JSON_EXTRACT(d.datos,'$.creado_por')),'null') FROM documentos d "
                "LEFT JOIN documento_metricas m ON m.documento_id=d.id WHERE m.documento_id IS NULL".replace('%%','%'))
