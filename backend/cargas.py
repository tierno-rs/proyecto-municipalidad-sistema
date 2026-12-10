"""Cola persistente: el navegador entrega PDF y el servidor continúa la lectura."""
import io
import json
import logging
import os
import re
import threading
from pathlib import Path
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field

from integracion import auditar
from mysql_db import conexion
from usuarios import identidad
from nombres import sugerencia_nombre

router = APIRouter(prefix='/api/lotes')
Usuario = Annotated[dict, Depends(identidad)]
MAX_PDF = 20 * 1024 * 1024
# Veces que un PDF puede quedar a medias (el servidor se cayó o reinició mientras lo leía)
# antes de marcarlo como fallido. Evita que un archivo que tumba el proceso se reintente sin fin.
MAX_INTERRUPCIONES = 3


def carpeta_cola():
    carpeta = Path(os.getenv('ARCHIVO_DATA', Path(__file__).parent / 'data')) / 'cola'
    carpeta.mkdir(parents=True, exist_ok=True)
    return carpeta


def comprobar(sql, lote, usuario, editable=False):
    sql.execute('SELECT * FROM lotes_carga WHERE id=%s FOR UPDATE', (lote,))
    fila = sql.fetchone()
    if not fila or (fila['usuario_id'] != usuario['uid'] and usuario['rol'] != 'admin'):
        raise HTTPException(404, 'El lote no existe.')
    if editable and fila['estado'] != 'pendiente':
        raise HTTPException(409, 'El lote ya se envió a procesamiento.')
    return fila


class NuevoLote(BaseModel):
    nombre: str = Field(default='Carga de PDF', min_length=1, max_length=254)


@router.post('', status_code=201)
def crear(datos: NuevoLote, usuario: Usuario):
    if usuario['rol'] not in ('registro', 'revisor', 'admin'):
        raise HTTPException(403, 'Tu cuenta no puede cargar archivos.')
    with conexion() as sql:
        sql.execute('INSERT INTO lotes_carga (nombre,usuario_id) VALUES (%s,%s)', (datos.nombre, usuario['uid']))
        lote = sql.lastrowid
        auditar(sql, usuario['uid'], 'crear_lote', 'lotes_carga', lote)
    return {'id': lote}


@router.get('')
def listar(usuario: Usuario):
    with conexion() as sql:
        sql.execute('SELECT * FROM lotes_carga WHERE usuario_id=%s ORDER BY id DESC LIMIT 30', (usuario['uid'],))
        return sql.fetchall()


@router.post('/{lote}/archivos', status_code=201)
def recibir(lote: int, usuario: Usuario, archivo: UploadFile = File(...), ruta: str = Form(''), movimiento: str = Form(''), solicitud: str = Form('')):
    if usuario['rol'] not in ('registro','revisor','admin'):
        raise HTTPException(403, 'Tu cuenta no puede cargar archivos.')
    if movimiento not in ('', 'Emitido', 'Recibido'):
        raise HTTPException(422, 'Movimiento no válido.')
    contenido = archivo.file.read(MAX_PDF + 1)
    if len(contenido) > MAX_PDF or not contenido.startswith(b'%PDF-'):
        raise HTTPException(422, 'Selecciona un PDF válido de hasta 20 MiB.')
    if solicitud and not re.fullmatch(r'[a-f0-9]{32}', solicitud):
        raise HTTPException(422, 'Identificador de envío no válido.')
    clave = solicitud or uuid4().hex
    destino = carpeta_cola() / clave
    escrito = False
    try:
        with conexion() as sql:
            comprobar(sql, lote, usuario, editable=True)
            sql.execute('SELECT lote_id FROM carga_archivos WHERE id=%s', (clave,))
            existente = sql.fetchone()
            if existente:
                if existente['lote_id'] != lote or not destino.is_file() or destino.read_bytes() != contenido:
                    raise HTTPException(409, 'El identificador de envío ya corresponde a otro archivo.')
                return {'id': clave, 'ya_recibido': True}
            sql.execute('SELECT COUNT(*) total FROM carga_archivos WHERE lote_id=%s', (lote,))
            if sql.fetchone()['total'] >= 2000:
                raise HTTPException(422, 'El lote admite hasta 2000 archivos.')
            nombre = (archivo.filename or 'documento.pdf').replace('\\','/').split('/')[-1][:255]
            temporal = destino.with_suffix('.tmp')
            temporal.write_bytes(contenido)
            temporal.replace(destino)
            escrito = True
            sql.execute('INSERT INTO carga_archivos (id,lote_id,origen,nombre,movimiento) VALUES (%s,%s,%s,%s,%s)',
                        (clave, lote, (ruta or nombre)[:1000], nombre, movimiento))
            sql.execute('UPDATE lotes_carga SET total_archivos=total_archivos+1 WHERE id=%s', (lote,))
    except BaseException:
        if escrito:
            destino.unlink(missing_ok=True)
        raise
    return {'id': clave}


@router.post('/{lote}/iniciar')
def iniciar(lote: int, usuario: Usuario):
    with conexion() as sql:
        fila = comprobar(sql, lote, usuario, editable=True)
        if not fila['total_archivos']:
            raise HTTPException(422, 'Agrega al menos un PDF.')
        sql.execute("UPDATE lotes_carga SET estado='procesando' WHERE id=%s", (lote,))
    return {'mensaje': 'La carga continúa en el servidor. Puedes salir de esta pantalla.'}


@router.get('/{lote}')
def detalle(lote: int, usuario: Usuario):
    with conexion() as sql:
        fila = comprobar(sql, lote, usuario)
        sql.execute('SELECT c.id,c.origen,c.estado,c.documento_id,c.duplicado,c.error,c.intentos,c.actualizado,'
                    "JSON_EXTRACT(d.datos,'$.ficha') ficha,JSON_EXTRACT(d.datos,'$.evidencia') evidencia "
                    'FROM carga_archivos c LEFT JOIN documentos d ON d.id=c.documento_id '
                    'WHERE c.lote_id=%s ORDER BY c.actualizado,c.id', (lote,))
        fila['archivos'] = sql.fetchall()
        for archivo in fila['archivos']:
            archivo['sugerencia_nombre'] = sugerencia_nombre({'ficha':json.loads(archivo.pop('ficha') or '{}'),
                                                            'evidencia':json.loads(archivo.pop('evidencia') or '{}')})
    return fila


@router.post('/{lote}/reintentar')
def reintentar(lote: int, usuario: Usuario):
    with conexion() as sql:
        comprobar(sql, lote, usuario)
        sql.execute("UPDATE carga_archivos SET estado='pendiente',error=NULL,interrupciones=0 WHERE lote_id=%s AND estado='fallido' AND intentos<10", (lote,))
        sql.execute("UPDATE lotes_carga SET estado='procesando',finalizado=NULL WHERE id=%s", (lote,))
        auditar(sql, usuario['uid'], 'reintentar_lote', 'lotes_carga', lote)
    return {'mensaje': 'Se volverán a procesar los archivos fallidos (máximo 10 intentos).'}


def actualizar_contadores(sql, lote):
    sql.execute("SELECT COUNT(*) total,SUM(estado='completado') procesados,SUM(duplicado) duplicados,"
                "SUM(estado='fallido') fallidos,SUM(estado IN ('pendiente','procesando')) pendientes FROM carga_archivos WHERE lote_id=%s", (lote,))
    n = {k: int(v or 0) for k,v in sql.fetchone().items()}
    estado = 'procesando' if n['pendientes'] else 'con_errores' if n['fallidos'] else 'completado'
    sql.execute('UPDATE lotes_carga SET procesados=%s,duplicados=%s,fallidos=%s,estado=%s,'
                'finalizado=IF(%s=0,UTC_TIMESTAMP(),NULL) WHERE id=%s',
                (n['procesados'], n['duplicados'], n['fallidos'], estado, n['pendientes'], lote))


def procesar_uno(procesar):
    # GET_LOCK se libera también si el proceso termina. Un reinicio retoma la fila
    # procesando sin permitir dos trabajadores simultáneos sobre la misma cola.
    with conexion() as bloqueo:
        bloqueo.execute('SELECT GET_LOCK(%s,0) adquirido', ('archivo_cola_' + os.getenv('MYSQL_DATABASE','sgd_tamburco'),))
        if not bloqueo.fetchone()['adquirido']:
            return
        try:
            with conexion() as sql:
                # El bloqueo asesor ya serializa trabajadores. Evitar FOR UPDATE en
                # este JOIN: bloqueaba las filas/gaps de otros lotes aún subiendo.
                sql.execute("SELECT c.*,l.usuario_id FROM carga_archivos c JOIN lotes_carga l ON l.id=c.lote_id "
                            "WHERE l.estado='procesando' AND c.estado IN ('pendiente','procesando') ORDER BY c.actualizado,c.id LIMIT 1")
                fila = sql.fetchone()
                if not fila:
                    sql.execute("SELECT id FROM lotes_carga WHERE estado='procesando'")
                    for lote in sql.fetchall():
                        actualizar_contadores(sql, lote['id'])
                    return
                if fila['estado'] == 'procesando':
                    # Con el bloqueo tomado nadie más lo procesa: la lectura anterior se interrumpió.
                    interrupciones = int(fila.get('interrupciones') or 0) + 1
                    if interrupciones >= MAX_INTERRUPCIONES:
                        sql.execute("UPDATE carga_archivos SET estado='fallido',interrupciones=%s,error=%s,actualizado=UTC_TIMESTAMP() WHERE id=%s",
                                    (interrupciones, 'La lectura de este PDF se interrumpió varias veces y se detuvo para proteger el servidor. '
                                     'Revisa el archivo; puedes reintentarlo desde el historial de cargas.', fila['id']))
                        actualizar_contadores(sql, fila['lote_id'])
                        logging.getLogger('archivo').error('PDF %s descartado tras %s interrupciones', fila['id'], interrupciones)
                        return
                    sql.execute('UPDATE carga_archivos SET interrupciones=%s WHERE id=%s', (interrupciones, fila['id']))
                sql.execute("UPDATE carga_archivos SET estado='procesando',intentos=intentos+1,actualizado=UTC_TIMESTAMP() WHERE id=%s", (fila['id'],))
                sql.execute('SELECT id,nombre,correo,rol,activo FROM usuarios WHERE id=%s', (fila['usuario_id'],))
                cuenta = sql.fetchone()
            try:
                if not cuenta or not cuenta['activo'] or cuenta['rol'] not in ('registro','revisor','admin'):
                    raise HTTPException(403, 'La cuenta que cargó el lote ya no tiene permiso.')
                usuario = {**cuenta, 'uid': cuenta['id']}
                archivo = UploadFile(file=io.BytesIO((carpeta_cola() / fila['id']).read_bytes()), filename=fila['nombre'])
                resultado = procesar(usuario=usuario, archivo=archivo, ruta=fila['origen'], movimiento_lote=fila['movimiento'])
                with conexion() as sql:
                    sql.execute("UPDATE carga_archivos SET estado='completado',documento_id=%s,duplicado=%s,error=NULL,actualizado=UTC_TIMESTAMP() WHERE id=%s",
                                (resultado['documento']['id'], resultado['duplicado'], fila['id']))
                    sql.execute('UPDATE archivos_documento SET lote_id=%s WHERE documento_id=%s AND lote_id IS NULL', (fila['lote_id'], resultado['documento']['id']))
                    actualizar_contadores(sql, fila['lote_id'])
                (carpeta_cola() / fila['id']).unlink(missing_ok=True)
            except Exception as error:
                logging.getLogger('archivo').exception('Fallo de carga %s', fila['id'])
                mensaje = str(error.detail) if isinstance(error, HTTPException) else 'No se pudo procesar el archivo. Reintenta o consulta el registro del servidor.'
                with conexion() as sql:
                    sql.execute("UPDATE carga_archivos SET estado='fallido',error=%s,actualizado=UTC_TIMESTAMP() WHERE id=%s", (mensaje[:1000], fila['id']))
                    actualizar_contadores(sql, fila['lote_id'])
        finally:
            bloqueo.execute('SELECT RELEASE_LOCK(%s)', ('archivo_cola_' + os.getenv('MYSQL_DATABASE','sgd_tamburco'),))


def iniciar_trabajador(procesar):
    detener = threading.Event()
    def ejecutar():
        while not detener.is_set():
            try:
                procesar_uno(procesar)
            except Exception:
                logging.getLogger('archivo').exception('No se pudo consultar la cola de carga')
            detener.wait(2)
    hilo = threading.Thread(target=ejecutar, name='cola-pdf', daemon=True)
    hilo.start()
    return detener
