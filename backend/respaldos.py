"""Respaldo verificable y restauración aislada. No necesita Firebase ni servicios externos."""
import argparse
import hashlib
import json
import os
import re
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4
import logging
import threading
import time

from mysql_db import conexion, inicializar, completar_metricas

TABLAS = ('anios_archivo','documentos','usuarios','sesiones','intentos_acceso',
          'tipos_documentales','areas','ubicaciones_fisicas','carpetas','personas',
          'documento_personas','lotes_carga','archivos_documento','procesamientos_ocr',
          'revisiones_documento','documentos_relacionados','auditoria','carga_archivos','analisis_ia','metas_digitalizacion','expedientes','expediente_documentos','documento_metricas')


def directorio_datos():
    return Path(os.getenv('ARCHIVO_DATA', Path(__file__).parent / 'data')).resolve()


def directorio_respaldos():
    return Path(os.getenv('ARCHIVO_RESPALDOS', directorio_datos() / 'respaldos')).resolve()


def crear_respaldo():
    carpeta = directorio_respaldos()
    carpeta.mkdir(parents=True, exist_ok=True)
    nombre = datetime.now(timezone.utc).strftime('archivo-%Y%m%d-%H%M%S-') + uuid4().hex[:8] + '.zip'
    destino = carpeta / nombre
    temporal = destino.with_suffix('.tmp')
    try:
        with conexion() as sql:
            bloqueo = 'archivo_cola_' + os.getenv('MYSQL_DATABASE','sgd_tamburco')
            sql.execute('SELECT GET_LOCK(%s,30) adquirido', (bloqueo,))
            if not sql.fetchone()['adquirido']:
                raise ValueError('Hay una lectura en curso. Reintenta el respaldo en unos segundos.')
            try:
                sql.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ')
                sql.execute('START TRANSACTION WITH CONSISTENT SNAPSHOT')
                datos = {}
                for tabla in TABLAS:
                    sql.execute(f'SELECT * FROM `{tabla}`')
                    datos[tabla] = sql.fetchall() if tabla not in ('sesiones','intentos_acceso') else []
                manifiesto = {'formato': 1, 'creado_utc': datetime.now(timezone.utc).isoformat(),
                              'base_origen': os.getenv('MYSQL_DATABASE','sgd_tamburco'), 'archivos': {}}
                with zipfile.ZipFile(temporal, 'w', zipfile.ZIP_DEFLATED) as z:
                    def agregar(ruta, contenido):
                        manifiesto['archivos'][ruta] = {'sha256': hashlib.sha256(contenido).hexdigest(), 'bytes': len(contenido)}
                        z.writestr(ruta, contenido)
                    agregar('base.json', json.dumps(datos, ensure_ascii=False, default=str).encode('utf-8'))
                    for doc in datos['documentos']:
                        clave = doc['id']
                        if not re.fullmatch('[a-f0-9]{64}', clave):
                            raise ValueError('Identificador de PDF inválido.')
                        contenido = (directorio_datos() / 'pdf' / clave).read_bytes()
                        if hashlib.sha256(contenido).hexdigest() != clave:
                            raise ValueError('Un PDF no coincide con su huella. No se generó un respaldo incompleto.')
                        agregar('pdf/' + clave, contenido)
                    for fila in datos['carga_archivos']:
                        if fila['estado'] != 'completado':
                            agregar('cola/' + fila['id'], (directorio_datos() / 'cola' / fila['id']).read_bytes())
                    z.writestr('manifiesto.json', json.dumps(manifiesto, ensure_ascii=False))
            finally:
                sql.execute('SELECT RELEASE_LOCK(%s)', (bloqueo,))
        temporal.replace(destino)
    except BaseException:
        temporal.unlink(missing_ok=True)
        raise
    return destino


def iniciar_respaldos_automaticos():
    detener = threading.Event()
    horas = float(os.getenv('ARCHIVO_RESPALDO_CADA_HORAS', '24'))
    if horas <= 0:
        return detener
    def ejecutar():
        while not detener.wait(60):
            try:
                ultimo = max((p.stat().st_mtime for p in directorio_respaldos().glob('archivo-*.zip')), default=0)
                if time.time() - ultimo >= horas * 3600:
                    crear_respaldo()
            except Exception:
                logging.getLogger('archivo').exception('No se pudo crear el respaldo automático; se reintentará')
    threading.Thread(target=ejecutar, name='respaldos', daemon=True).start()
    return detener


def verificar_respaldo(ruta):
    with zipfile.ZipFile(ruta) as z:
        nombres = z.namelist()
        if len(nombres) != len(set(nombres)):
            raise ValueError('El respaldo contiene entradas duplicadas.')
        manifiesto = json.loads(z.read('manifiesto.json'))
        if manifiesto.get('formato') != 1 or set(nombres) != set(manifiesto['archivos']) | {'manifiesto.json'}:
            raise ValueError('Formato o manifiesto de respaldo no válido.')
        for nombre, esperado in manifiesto['archivos'].items():
            if nombre != 'base.json' and not re.fullmatch(r'(pdf/[a-f0-9]{64}|cola/[a-f0-9]{32})', nombre):
                raise ValueError('Ruta de respaldo no válida.')
            contenido = z.read(nombre)
            huella = hashlib.sha256(contenido).hexdigest()
            if huella != esperado['sha256'] or len(contenido) != esperado['bytes']:
                raise ValueError('El contenido del respaldo está dañado.')
            if nombre.startswith('pdf/') and huella != nombre[4:]:
                raise ValueError('Un PDF no corresponde a su identificador.')
        datos = json.loads(z.read('base.json'))
        opcionales = {'analisis_ia', 'metas_digitalizacion', 'expedientes', 'expediente_documentos', 'documento_metricas'}
        if not (set(TABLAS) - opcionales <= set(datos) <= set(TABLAS)):
            raise ValueError('Las tablas no corresponden a esta versión del sistema.')
        datos.setdefault('analisis_ia',[])
        datos.setdefault('metas_digitalizacion',[])
        datos.setdefault('expedientes',[])
        datos.setdefault('expediente_documentos',[])
        datos.setdefault('documento_metricas',[])
        for doc in datos['documentos']:
            if 'pdf/' + doc['id'] not in nombres:
                raise ValueError('Falta un PDF en el respaldo.')
    return manifiesto, datos


def restaurar(ruta, base_nueva, datos_nuevos):
    if not re.fullmatch(r'[A-Za-z0-9_]{1,64}', base_nueva) or base_nueva == os.getenv('MYSQL_DATABASE','sgd_tamburco'):
        raise ValueError('Especifica una base nueva, diferente de la activa.')
    destino = Path(datos_nuevos).resolve()
    if destino.exists():
        raise ValueError('La carpeta de restauración debe ser nueva.')
    _, tablas = verificar_respaldo(ruta)
    with conexion(base=False) as sql:
        sql.execute('SELECT SCHEMA_NAME FROM information_schema.SCHEMATA WHERE SCHEMA_NAME=%s', (base_nueva,))
        if sql.fetchone():
            raise ValueError('La base destino ya existe. No se sobrescribirá.')
        # CREATE sin IF NOT EXISTS evita carreras y nunca reutiliza otra base.
        sql.execute(f'CREATE DATABASE `{base_nueva}` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci')
    inicializar(base_nueva)
    with conexion(nombre=base_nueva) as sql:
        sql.execute('SET FOREIGN_KEY_CHECKS=0')
        try:
            # Vacía solo catálogos iniciales de la base recién creada.
            for tabla in reversed(TABLAS):
                sql.execute(f'DELETE FROM `{tabla}`')
            for tabla in TABLAS:
                for fila in tablas[tabla]:
                    columnas = list(fila)
                    sql.execute(f'SHOW COLUMNS FROM `{tabla}`')
                    permitidas = {c['Field'] for c in sql.fetchall()}
                    if not set(columnas) <= permitidas:
                        raise ValueError('Columnas de respaldo no válidas.')
                    campos = ','.join('`' + c + '`' for c in columnas)
                    sql.execute(f'INSERT INTO `{tabla}` ({campos}) VALUES ({",".join(["%s"] * len(columnas))})', list(fila.values()))
            completar_metricas(sql)
            sql.execute('SELECT TABLE_NAME,COLUMN_NAME,REFERENCED_TABLE_NAME,REFERENCED_COLUMN_NAME '
                        'FROM information_schema.KEY_COLUMN_USAGE WHERE TABLE_SCHEMA=%s AND REFERENCED_TABLE_NAME IS NOT NULL', (base_nueva,))
            for fk in sql.fetchall():
                tabla, campo, padre, clave = (fk[k] for k in ('TABLE_NAME','COLUMN_NAME','REFERENCED_TABLE_NAME','REFERENCED_COLUMN_NAME'))
            # Los identificadores provienen del esquema creado por el sistema.
                sql.execute(f'SELECT 1 FROM `{tabla}` h LEFT JOIN `{padre}` p ON h.`{campo}`=p.`{clave}` '
                            f'WHERE h.`{campo}` IS NOT NULL AND p.`{clave}` IS NULL LIMIT 1')
                if sql.fetchone():
                    raise ValueError('El respaldo contiene relaciones incompletas.')
        finally:
            sql.execute('SET FOREIGN_KEY_CHECKS=1')
    destino.mkdir(parents=True)
    with zipfile.ZipFile(ruta) as z:
        for nombre in z.namelist():
            if nombre.startswith(('pdf/','cola/')):
                archivo = destino / nombre
                archivo.parent.mkdir(parents=True, exist_ok=True)
                archivo.write_bytes(z.read(nombre))
    return {'base': base_nueva, 'datos': str(destino), 'documentos': len(tablas['documentos'])}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='accion', required=True)
    sub.add_parser('crear')
    verificar = sub.add_parser('verificar'); verificar.add_argument('archivo')
    restauracion = sub.add_parser('restaurar'); restauracion.add_argument('archivo'); restauracion.add_argument('--base-nueva', required=True); restauracion.add_argument('--datos-nuevos', required=True)
    args = parser.parse_args()
    if args.accion == 'crear':
        print(crear_respaldo())
    elif args.accion == 'verificar':
        manifiesto, datos = verificar_respaldo(args.archivo)
        print(f"Respaldo íntegro: {len(datos['documentos'])} PDF; creado {manifiesto['creado_utc']}")
    else:
        print(json.dumps(restaurar(args.archivo, args.base_nueva, args.datos_nuevos), ensure_ascii=False))
