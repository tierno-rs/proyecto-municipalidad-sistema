"""Administración de cuentas, catálogos e historial sobre MySQL externo."""
import json
from datetime import timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, field_validator

from integracion import auditar
from mysql_db import conexion
from usuarios import CLAVE_MINIMA, hash_clave, identidad, Registro, validar_clave
from pymysql.err import IntegrityError
from uuid import uuid4
from fastapi.responses import FileResponse
from respaldos import PATRON_RESPALDO, crear_respaldo, directorio_respaldos, mismo_disco, respaldos_existentes
import os
import re

router = APIRouter(prefix='/api/gestion')
Usuario = Annotated[dict, Depends(identidad)]


def administrador(usuario):
    if usuario['rol'] != 'admin':
        raise HTTPException(403, 'Esta función requiere un administrador.')


class Cuenta(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    rol: Literal['pendiente', 'consulta', 'registro', 'revisor', 'admin']
    activo: bool
    nombre: str | None = Field(default=None, min_length=2, max_length=120)
    correo: str | None = Field(default=None, max_length=254)

    @field_validator('correo')
    @classmethod
    def validar_correo(cls, valor):
        return Registro.correo_valido(valor) if valor is not None else None


class NuevaCuenta(Registro):
    rol: Literal['consulta', 'registro', 'revisor', 'admin'] = 'consulta'


@router.post('/usuarios', status_code=201)
def crear_usuario(datos: NuevaCuenta, usuario: Usuario):
    administrador(usuario)
    uid = uuid4().hex
    clave = hash_clave(datos.clave)
    try:
        with conexion() as sql:
            sql.execute('INSERT INTO usuarios (id,nombre,correo,clave,rol,activo) VALUES (%s,%s,%s,%s,%s,1)',
                        (uid, datos.nombre, datos.correo, clave, datos.rol))
            auditar(sql, usuario['uid'], 'crear_usuario', 'usuarios', uid,
                    {'nombre': datos.nombre, 'correo': datos.correo, 'rol': datos.rol})
    except IntegrityError as error:
        if error.args[0] == 1062:
            raise HTTPException(409, 'El correo ya pertenece a otra cuenta.') from error
        raise
    return {'mensaje': 'Usuario creado con los permisos seleccionados.', 'id': uid}


class Clave(BaseModel):
    model_config = ConfigDict(extra='forbid')
    clave: str = Field(min_length=CLAVE_MINIMA, max_length=256)

    @field_validator('clave')
    @classmethod
    def clave_segura(cls, valor):
        return validar_clave(valor)


@router.get('/usuarios')
def usuarios(usuario: Usuario):
    administrador(usuario)
    with conexion() as sql:
        sql.execute('SELECT id,nombre,correo,rol,activo,creado FROM usuarios ORDER BY creado DESC,id')
        return sql.fetchall()


@router.patch('/usuarios/{uid}')
def cambiar_cuenta(uid: str, datos: Cuenta, usuario: Usuario):
    administrador(usuario)
    with conexion() as sql:
        # Serializa cambios de administradores para proteger al último activo.
        sql.execute("SELECT id FROM usuarios WHERE rol='admin' AND activo=1 ORDER BY id FOR UPDATE")
        admins = sql.fetchall()
        sql.execute('SELECT id,nombre,correo,rol,activo FROM usuarios WHERE id=%s FOR UPDATE', (uid,))
        anterior = sql.fetchone()
        if not anterior:
            raise HTTPException(404, 'La cuenta no existe.')
        if uid == usuario['uid'] and (not datos.activo or datos.rol != 'admin'):
            raise HTTPException(409, 'Usa otra cuenta administradora para cambiar tus propios permisos.')
        if anterior['rol'] == 'admin' and anterior['activo'] and len(admins) <= 1 and (not datos.activo or datos.rol != 'admin'):
            raise HTTPException(409, 'Debe quedar al menos un administrador activo.')
        nombre = datos.nombre if datos.nombre is not None else anterior['nombre']
        correo = Registro.correo_valido(datos.correo) if datos.correo is not None else anterior['correo']
        try:
            sql.execute('UPDATE usuarios SET nombre=%s,correo=%s,rol=%s,activo=%s WHERE id=%s', (nombre, correo, datos.rol, datos.activo, uid))
        except IntegrityError as error:
            if error.args[0] == 1062:
                raise HTTPException(409, 'El correo ya pertenece a otra cuenta.') from error
            raise
        if anterior['rol'] != datos.rol or bool(anterior['activo']) != datos.activo or correo != anterior['correo']:
            sql.execute('DELETE FROM sesiones WHERE usuario_id=%s', (uid,))
        auditar(sql, usuario['uid'], 'editar_usuario', 'usuarios', uid,
                {'anterior': anterior, 'nuevo': datos.model_dump()})
    return {'mensaje': 'Cuenta actualizada. Los cambios de permisos cierran sus sesiones anteriores.'}


@router.post('/usuarios/{uid}/clave')
def restablecer(uid: str, datos: Clave, usuario: Usuario):
    administrador(usuario)
    derivada = hash_clave(datos.clave)
    with conexion() as sql:
        sql.execute('SELECT id FROM usuarios WHERE id=%s FOR UPDATE', (uid,))
        if not sql.fetchone():
            raise HTTPException(404, 'La cuenta no existe.')
        sql.execute('UPDATE usuarios SET clave=%s WHERE id=%s', (derivada, uid))
        sql.execute('DELETE FROM sesiones WHERE usuario_id=%s', (uid,))
        auditar(sql, usuario['uid'], 'restablecer_clave', 'usuarios', uid)
    return {'mensaje': 'Contraseña restablecida. Sus sesiones se han cerrado.'}


@router.get('/auditoria')
def auditoria(usuario: Usuario, pagina: int = Query(1, ge=1), limite: int = Query(30, ge=1, le=100), usuario_id: str = '', accion: str = ''):
    administrador(usuario)
    with conexion() as sql:
        filtros, valores = [], []
        if usuario_id:
            filtros.append('a.usuario_id=%s'); valores.append(usuario_id)
        if accion:
            filtros.append('a.accion=%s'); valores.append(accion)
        donde = ' WHERE ' + ' AND '.join(filtros) if filtros else ''
        sql.execute('SELECT COUNT(*) total FROM auditoria a' + donde, valores)
        total = sql.fetchone()['total']
        sql.execute('SELECT a.*,u.nombre usuario,TIMESTAMPDIFF(SECOND,UTC_TIMESTAMP(),NOW()) desfase_horario FROM auditoria a LEFT JOIN usuarios u ON u.id=a.usuario_id '
                    + donde + ' ORDER BY a.id DESC LIMIT %s OFFSET %s', (*valores, limite, (pagina - 1) * limite))
        filas = sql.fetchall()
    for fila in filas:
        fila['detalle'] = json.loads(fila['detalle'] or '{}')
        fila['creado'] -= timedelta(seconds=fila.pop('desfase_horario'))
    return {'items': filas, 'total': total, 'pagina': pagina}


CATALOGOS = {'areas': ('nombre', 'siglas'), 'ubicaciones_fisicas': ('codigo', 'observaciones'),
             'tipos_documentales': ('nombre', 'descripcion')}


@router.get('/catalogos')
def catalogos(usuario: Usuario):
    with conexion() as sql:
        resultado = {}
        for tabla in CATALOGOS:
            sql.execute(f'SELECT * FROM {tabla} ORDER BY id')
            resultado[tabla] = sql.fetchall()
        return resultado


class Catalogo(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    nombre: str = Field(min_length=1, max_length=80)
    detalle: str = Field(default='', max_length=40)


@router.post('/catalogos/{tabla}')
def crear_catalogo(tabla: str, datos: Catalogo, usuario: Usuario):
    administrador(usuario)
    if tabla not in CATALOGOS:
        raise HTTPException(404, 'Catálogo no disponible.')
    campo, extra = CATALOGOS[tabla]
    with conexion() as sql:
        sql.execute(f'INSERT INTO {tabla} ({campo},{extra}) VALUES (%s,%s) '
                    'ON DUPLICATE KEY UPDATE id=LAST_INSERT_ID(id)', (datos.nombre, datos.detalle))
        identificador = sql.lastrowid
        auditar(sql, usuario['uid'], 'crear_catalogo', tabla, identificador, datos.model_dump())
    return {'id': identificador}


@router.get('/respaldos')
def listar_respaldos(usuario: Usuario):
    administrador(usuario)
    return {'items': [{'nombre': p.name, 'bytes': p.stat().st_size, 'cifrado': p.name.endswith('.cifrado')}
                      for p in respaldos_existentes()],
            'mismo_disco': mismo_disco(), 'cifrado': bool(os.getenv('ARCHIVO_RESPALDO_CLAVE')),
            'conservar': int(os.getenv('ARCHIVO_RESPALDOS_CONSERVAR', '14'))}


@router.post('/respaldos')
def respaldar(usuario: Usuario):
    administrador(usuario)
    try:
        archivo = crear_respaldo()
    except (ValueError, OSError) as error:
        raise HTTPException(409, str(error)) from error
    with conexion() as sql:
        auditar(sql, usuario['uid'], 'crear_respaldo', 'respaldos', archivo.name)
    return {'mensaje': 'Respaldo completo creado y disponible para descargar.', 'nombre': archivo.name}


@router.get('/respaldos/{nombre}')
def descargar_respaldo(nombre: str, usuario: Usuario):
    administrador(usuario)
    if not re.fullmatch(PATRON_RESPALDO, nombre):
        raise HTTPException(404, 'El respaldo no existe.')
    archivo = directorio_respaldos() / nombre
    if not archivo.is_file():
        raise HTTPException(404, 'El respaldo no existe.')
    with conexion() as sql:
        auditar(sql, usuario['uid'], 'descargar_respaldo', 'respaldos', nombre)
    return FileResponse(archivo, filename=nombre, media_type='application/octet-stream' if nombre.endswith('.cifrado') else 'application/zip')
