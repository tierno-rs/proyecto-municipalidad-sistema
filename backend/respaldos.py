"""Respaldo verificable y restauración aislada. No necesita Firebase ni servicios externos."""
import almacen_pdf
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
import struct
import tempfile
import threading
import time
from contextlib import contextmanager

from mysql_db import conexion, inicializar, completar_metricas

# Nombres válidos: archivo-AAAAMMDD-HHMMSS-xxxxxxxx.zip y su versión cifrada .zip.cifrado
PATRON_RESPALDO = r'archivo-\d{8}-\d{6}-[a-f0-9]{8}\.zip(?:\.cifrado)?'
CABECERA_CIFRADO = b'ARCHIVO-GM-AES1\n'
BLOQUE = 1024 * 1024

TABLAS = ('anios_archivo','documentos','usuarios','sesiones','intentos_acceso',
          'tipos_documentales','areas','ubicaciones_fisicas','carpetas','personas',
          'documento_personas','lotes_carga','archivos_documento','procesamientos_ocr',
          'revisiones_documento','documentos_relacionados','auditoria','carga_archivos','analisis_ia','documento_metricas')


def directorio_datos():
    return Path(os.getenv('ARCHIVO_DATA', Path(__file__).parent / 'data')).resolve()


def directorio_respaldos():
    return Path(os.getenv('ARCHIVO_RESPALDOS', directorio_datos() / 'respaldos')).resolve()


def respaldos_existentes():
    carpeta = directorio_respaldos()
    if not carpeta.is_dir():
        return []
    return sorted((p for p in carpeta.iterdir() if p.is_file() and re.fullmatch(PATRON_RESPALDO, p.name)),
                  key=lambda p: p.name, reverse=True)


def mismo_disco():
    """True si los respaldos están en el mismo disco que los datos: un fallo del disco perdería ambos."""
    datos, respaldos = directorio_datos(), directorio_respaldos()
    respaldos.mkdir(parents=True, exist_ok=True)
    datos.mkdir(parents=True, exist_ok=True)
    if os.name == 'nt':
        return datos.drive.casefold() == respaldos.drive.casefold()
    return datos.stat().st_dev == respaldos.stat().st_dev


def rotar_respaldos(conservar=None):
    """Conserva solo los N respaldos más recientes (ARCHIVO_RESPALDOS_CONSERVAR, 14 por defecto)."""
    conservar = int(os.getenv('ARCHIVO_RESPALDOS_CONSERVAR', '14')) if conservar is None else conservar
    if conservar <= 0:
        return []
    borrados = []
    for viejo in respaldos_existentes()[conservar:]:
        viejo.unlink(missing_ok=True)
        borrados.append(viejo.name)
    return borrados


def _clave_cifrado(frase, sal):
    return hashlib.scrypt(frase.encode('utf-8'), salt=sal, n=2 ** 14, r=8, p=1, dklen=32)


def cifrar_archivo(origen, destino, frase):
    """AES-256-GCM por bloques de 1 MiB: no carga el respaldo completo en memoria y
    detecta cualquier alteración o truncamiento al descifrar."""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    sal, prefijo = os.urandom(16), os.urandom(8)
    aes = AESGCM(_clave_cifrado(frase, sal))
    with open(origen, 'rb') as entrada, open(destino, 'wb') as salida:
        salida.write(CABECERA_CIFRADO + sal + prefijo)
        indice, bloque = 0, entrada.read(BLOQUE)
        while True:
            siguiente = entrada.read(BLOQUE)
            final = b'\x01' if not siguiente else b'\x00'
            cifrado = aes.encrypt(prefijo + struct.pack('>I', indice), bloque, CABECERA_CIFRADO + sal + final)
            salida.write(final + struct.pack('>I', len(cifrado)) + cifrado)
            if not siguiente:
                return
            indice, bloque = indice + 1, siguiente


def descifrar_archivo(origen, destino, frase):
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    with open(origen, 'rb') as entrada, open(destino, 'wb') as salida:
        if entrada.read(len(CABECERA_CIFRADO)) != CABECERA_CIFRADO:
            raise ValueError('El archivo no es un respaldo cifrado de este sistema.')
        sal, prefijo = entrada.read(16), entrada.read(8)
        aes, indice = AESGCM(_clave_cifrado(frase, sal)), 0
        while True:
            encabezado = entrada.read(5)
            if len(encabezado) != 5:
                raise ValueError('El respaldo cifrado está incompleto.')
            final, largo = encabezado[:1], struct.unpack('>I', encabezado[1:])[0]
            try:
                salida.write(aes.decrypt(prefijo + struct.pack('>I', indice), entrada.read(largo),
                                         CABECERA_CIFRADO + sal + final))
            except InvalidTag as error:
                raise ValueError('Clave de respaldo incorrecta o archivo alterado.') from error
            if final == b'\x01':
                if entrada.read(1):
                    raise ValueError('El respaldo cifrado tiene datos añadidos.')
                return
            indice += 1


@contextmanager
def respaldo_legible(ruta, frase=None):
    """Entrega la ruta de un ZIP legible; descifra a un temporal si hace falta."""
    ruta = Path(ruta)
    if not ruta.name.endswith('.cifrado'):
        yield ruta
        return
    frase = frase or os.getenv('ARCHIVO_RESPALDO_CLAVE', '')
    if not frase:
        raise ValueError('El respaldo está cifrado. Configura ARCHIVO_RESPALDO_CLAVE con la clave usada al crearlo.')
    with tempfile.TemporaryDirectory(prefix='respaldo_') as carpeta:
        plano = Path(carpeta) / 'respaldo.zip'
        descifrar_archivo(ruta, plano, frase)
        yield plano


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
                for fila in datos['documentos']:
                    # Texto derivado: se reconstruye al restaurar y no duplica el OCR en el respaldo.
                    fila.pop('texto_busqueda', None)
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
                        ruta_pdf = almacen_pdf.local(clave)
                        if not ruta_pdf:
                            raise ValueError('Falta un PDF. No se generó un respaldo incompleto.')
                        contenido = ruta_pdf.read_bytes()
                        if hashlib.sha256(contenido).hexdigest() != clave:
                            raise ValueError('Un PDF no coincide con su huella. No se generó un respaldo incompleto.')
                        agregar('pdf/' + clave, contenido)
                    for fila in datos['carga_archivos']:
                        if fila['estado'] != 'completado':
                            agregar('cola/' + fila['id'], (directorio_datos() / 'cola' / fila['id']).read_bytes())
                    z.writestr('manifiesto.json', json.dumps(manifiesto, ensure_ascii=False))
            finally:
                sql.execute('SELECT RELEASE_LOCK(%s)', (bloqueo,))
        frase = os.getenv('ARCHIVO_RESPALDO_CLAVE', '')
        if frase:
            # El respaldo incluye las fichas y los hashes de contraseñas: se guarda cifrado.
            destino = destino.with_name(destino.name + '.cifrado')
            cifrado = destino.with_name(destino.name + '.tmp')
            try:
                cifrar_archivo(temporal, cifrado, frase)
                cifrado.replace(destino)
            finally:
                cifrado.unlink(missing_ok=True)
                temporal.unlink(missing_ok=True)
        else:
            temporal.replace(destino)
    except BaseException:
        temporal.unlink(missing_ok=True)
        raise
    borrados = rotar_respaldos()
    if borrados:
        logging.getLogger('archivo').info('Respaldos antiguos eliminados por rotación: %s', ', '.join(borrados))
    if mismo_disco():
        logging.getLogger('archivo').warning('Los respaldos están en el mismo disco que los datos. '
                                             'Configura ARCHIVO_RESPALDOS en otro disco o unidad de red.')
    return destino


def iniciar_respaldos_automaticos():
    detener = threading.Event()
    horas = float(os.getenv('ARCHIVO_RESPALDO_CADA_HORAS', '24'))
    if horas <= 0:
        return detener
    def ejecutar():
        while not detener.wait(60):
            try:
                ultimo = max((p.stat().st_mtime for p in respaldos_existentes()), default=0)
                if time.time() - ultimo >= horas * 3600:
                    crear_respaldo()
            except Exception:
                logging.getLogger('archivo').exception('No se pudo crear el respaldo automático; se reintentará')
    threading.Thread(target=ejecutar, name='respaldos', daemon=True).start()
    return detener


def verificar_respaldo(ruta, frase=None):
    with respaldo_legible(ruta, frase) as plano:
        return _verificar_zip(plano)


def _verificar_zip(ruta):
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
        # Respaldos anteriores traen tablas de secciones que ya no existen (Avance, Expedientes): se ignoran.
        for antigua in ('metas_digitalizacion', 'expedientes', 'expediente_documentos'):
            datos.pop(antigua, None)
        opcionales = {'analisis_ia', 'documento_metricas'}
        if not (set(TABLAS) - opcionales <= set(datos) <= set(TABLAS)):
            raise ValueError('Las tablas no corresponden a esta versión del sistema.')
        datos.setdefault('analisis_ia',[])
        datos.setdefault('documento_metricas',[])
        for doc in datos['documentos']:
            if 'pdf/' + doc['id'] not in nombres:
                raise ValueError('Falta un PDF en el respaldo.')
    return manifiesto, datos


def restaurar(ruta, base_nueva, datos_nuevos, frase=None):
    with respaldo_legible(ruta, frase) as plano:
        return _restaurar_zip(plano, base_nueva, datos_nuevos)


def _restaurar_zip(ruta, base_nueva, datos_nuevos):
    if not re.fullmatch(r'[A-Za-z0-9_]{1,64}', base_nueva) or base_nueva == os.getenv('MYSQL_DATABASE','sgd_tamburco'):
        raise ValueError('Especifica una base nueva, diferente de la activa.')
    destino = Path(datos_nuevos).resolve()
    if destino.exists():
        raise ValueError('La carpeta de restauración debe ser nueva.')
    _, tablas = _verificar_zip(ruta)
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
            from busqueda import completar_textos
            completar_textos(sql)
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
