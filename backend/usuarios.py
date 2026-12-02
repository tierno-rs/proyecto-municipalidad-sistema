import hashlib
import hmac
import os
import re
import secrets
from datetime import datetime, timedelta
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator
from pymysql.err import IntegrityError

from mysql_db import conexion
from integracion import auditar

router = APIRouter(prefix='/api/auth')
ROLES = {'consulta', 'registro', 'revisor', 'admin'}
COOKIE = 'archivo_sesion'


def hash_clave(clave):
    sal = secrets.token_hex(16)
    resultado = hashlib.pbkdf2_hmac('sha256', clave.encode(), sal.encode(), 600000).hex()
    return f'pbkdf2_sha256$600000${sal}${resultado}'


def verificar_clave(clave, guardada):
    _, rondas, sal, esperado = guardada.split('$')
    actual = hashlib.pbkdf2_hmac('sha256', clave.encode(), sal.encode(), int(rondas)).hex()
    return hmac.compare_digest(actual, esperado)


class Credenciales(BaseModel):
    model_config = ConfigDict(extra='forbid')
    correo: str = Field(min_length=3, max_length=254)
    clave: str = Field(min_length=1, max_length=256)

    @field_validator('correo')
    @classmethod
    def correo_valido(cls, valor):
        valor = valor.strip().lower()
        if not re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+', valor):
            raise ValueError('Escribe un correo electrónico válido.')
        return valor


class Registro(Credenciales):
    nombre: str = Field(min_length=2, max_length=120)
    clave: str = Field(min_length=8, max_length=256)

    @field_validator('nombre')
    @classmethod
    def nombre_valido(cls, valor):
        valor = valor.strip()
        if len(valor) < 2:
            raise ValueError('Escribe tu nombre completo.')
        return valor


class Acceso(Credenciales):
    recordar: bool = False


def limitar(clave, limite):
    ahora = datetime.utcnow()
    with conexion() as sql:
        sql.execute('INSERT INTO intentos_acceso (id,intentos,vence) VALUES (%s,0,%s) '
                    'ON DUPLICATE KEY UPDATE id=VALUES(id)', (clave, ahora + timedelta(minutes=15)))
        sql.execute('SELECT intentos,vence FROM intentos_acceso WHERE id=%s FOR UPDATE', (clave,))
        estado = sql.fetchone()
        intentos = estado['intentos'] if estado['vence'] > ahora else 0
        if intentos >= limite:
            raise HTTPException(429, 'Demasiados intentos. Espera 15 minutos y vuelve a intentarlo.')
        sql.execute('UPDATE intentos_acceso SET intentos=%s,vence=%s WHERE id=%s',
                    (intentos + 1, estado['vence'] if estado['vence'] > ahora else ahora + timedelta(minutes=15), clave))


def clave_limite(request, clase):
    direccion = request.client.host if request.client else 'desconocido'
    return hashlib.sha256((clase + ':' + direccion).encode()).hexdigest()


def identidad(request: Request):
    token = request.cookies.get(COOKIE, '')
    if not token:
        raise HTTPException(401, 'Inicia sesión para acceder al archivo.')
    with conexion() as sql:
        sql.execute('SELECT u.id,u.nombre,u.correo,u.rol,u.activo FROM sesiones s '
                    'JOIN usuarios u ON u.id=s.usuario_id WHERE s.token_hash=%s AND s.vence>UTC_TIMESTAMP()',
                    (hashlib.sha256(token.encode()).hexdigest(),))
        usuario = sql.fetchone()
    if not usuario or not usuario['activo']:
        raise HTTPException(401, 'Tu sesión venció. Vuelve a ingresar.')
    if usuario['rol'] not in ROLES:
        raise HTTPException(403, 'Tu cuenta está pendiente de autorización por el administrador.')
    return {'uid': usuario['id'], 'nombre': usuario['nombre'], 'correo': usuario['correo'], 'rol': usuario['rol']}


@router.post('/registrar', status_code=201)
def registrar(datos: Registro, request: Request, actor: Annotated[dict, Depends(identidad)]):
    if actor['rol'] != 'admin':
        raise HTTPException(403, 'Solo el administrador puede crear usuarios.')
    limitar(clave_limite(request, 'registro'), 10)
    clave = hash_clave(datos.clave)
    try:
        with conexion() as sql:
            uid = uuid4().hex
            sql.execute('INSERT INTO usuarios (id,nombre,correo,clave) VALUES (%s,%s,%s,%s)',
                        (uid, datos.nombre, datos.correo, clave))
            auditar(sql, actor['uid'], 'crear_usuario', 'usuarios', uid, {'nombre': datos.nombre, 'correo': datos.correo})
    except IntegrityError as error:
        if error.args[0] == 1062:
            raise HTTPException(409, 'Este correo ya tiene una cuenta. Inicia sesión.') from error
        raise
    return {'mensaje': 'Usuario creado. El administrador debe asignarte un rol para acceder al archivo.'}


@router.post('/ingresar')
def ingresar(datos: Acceso, request: Request, response: Response):
    limite = clave_limite(request, 'login')
    limitar(limite, 30)
    with conexion() as sql:
        sql.execute('SELECT * FROM usuarios WHERE correo=%s', (datos.correo,))
        usuario = sql.fetchone()
    # Ejecutar la misma derivación aun si la cuenta no existe.
    ficticia = 'pbkdf2_sha256$600000$' + '0' * 32 + '$' + '0' * 64
    valida = verificar_clave(datos.clave, usuario['clave'] if usuario else ficticia)
    if not usuario or not valida or not usuario['activo']:
        raise HTTPException(401, 'Correo o contraseña incorrectos.')
    if usuario['rol'] not in ROLES:
        raise HTTPException(403, 'Tu cuenta está pendiente de autorización por el administrador.')
    token = secrets.token_urlsafe(48)
    duracion = 60 * 60 * (24 * 30 if datos.recordar else 8)
    with conexion() as sql:
        sql.execute('DELETE FROM sesiones WHERE vence<=UTC_TIMESTAMP()')
        sql.execute('INSERT INTO sesiones (token_hash,usuario_id,vence) VALUES (%s,%s,%s)',
                    (hashlib.sha256(token.encode()).hexdigest(), usuario['id'], datetime.utcnow() + timedelta(seconds=duracion)))
        sql.execute('DELETE FROM intentos_acceso WHERE id=%s', (limite,))
        auditar(sql, usuario['id'], 'inicio_sesion', 'usuarios', usuario['id'])
    response.set_cookie(COOKIE, token, httponly=True, samesite='strict',
                        secure=os.getenv('ARCHIVO_COOKIE_SECURE', '0') == '1',
                        max_age=duracion if datos.recordar else None, path='/api')
    return {'uid': usuario['id'], 'nombre': usuario['nombre'], 'correo': usuario['correo'], 'rol': usuario['rol']}


@router.get('/usuario')
def usuario_actual(usuario: Annotated[dict, Depends(identidad)]):
    return usuario


@router.post('/salir')
def salir(request: Request, response: Response):
    token = request.cookies.get(COOKIE, '')
    with conexion() as sql:
        sql.execute('SELECT usuario_id FROM sesiones WHERE token_hash=%s', (hashlib.sha256(token.encode()).hexdigest(),))
        fila = sql.fetchone()
        if fila:
            auditar(sql, fila['usuario_id'], 'cierre_sesion', 'usuarios', fila['usuario_id'])
        sql.execute('DELETE FROM sesiones WHERE token_hash=%s', (hashlib.sha256(token.encode()).hexdigest(),))
    response.delete_cookie(COOKIE, path='/api', secure=os.getenv('ARCHIVO_COOKIE_SECURE', '0') == '1', httponly=True, samesite='strict')
    return {'mensaje': 'Sesión cerrada.'}
