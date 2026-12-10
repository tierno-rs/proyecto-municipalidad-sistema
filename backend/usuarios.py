import hashlib
import hmac
import os
import re
import secrets
from datetime import datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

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


CLAVES_COMUNES = {
    '12345678', '123456789', '1234567890', '0123456789', '87654321', 'password', 'password1',
    'contrasena', 'contraseña', 'qwerty123', 'qwertyuiop', 'abc12345', 'abcd1234', '11111111',
    '00000000', 'admin123', 'administrador', 'municipalidad', 'tamburco', 'tamburco2024',
    'tamburco2025', 'tamburco2026', 'gerencia', 'peru2024', 'peru2025', 'peru2026',
}
CLAVE_MINIMA = 10


def validar_clave(clave, *datos_personales):
    """Política de contraseñas: longitud, letras y números, y nada adivinable."""
    if len(clave) < CLAVE_MINIMA:
        raise ValueError(f'La contraseña debe tener al menos {CLAVE_MINIMA} caracteres.')
    if not re.search(r'[^\W\d_]', clave) or not re.search(r'\d', clave):
        raise ValueError('La contraseña debe combinar letras y números.')
    simple = clave.casefold()
    if simple in CLAVES_COMUNES or len(set(simple)) < 4 or simple in '0123456789abcdefghijklmnopqrstuvwxyz' * 2:
        raise ValueError('La contraseña es demasiado común o fácil de adivinar.')
    for dato in datos_personales:
        # Del correo solo cuenta el usuario (antes de @), no el dominio institucional.
        for parte in re.split(r'[\s._-]+', str(dato or '').casefold().split('@')[0]):
            if len(parte) >= 4 and parte in simple:
                raise ValueError('La contraseña no debe contener el nombre ni el correo de la cuenta.')
    return clave


class Registro(Credenciales):
    nombre: str = Field(min_length=2, max_length=120)
    clave: str = Field(min_length=CLAVE_MINIMA, max_length=256)

    @model_validator(mode='after')
    def clave_segura(self):
        validar_clave(self.clave, self.nombre, self.correo)
        return self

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


def ip_cliente(request):
    """IP real del usuario. Detrás de un proxy inverso confiable (ARCHIVO_PROXY=1)
    se toma de X-Forwarded-For; si no, nunca se confía en esa cabecera."""
    if os.getenv('ARCHIVO_PROXY', '0') == '1':
        reenviada = request.headers.get('x-forwarded-for', '').split(',')[-1].strip()
        if reenviada:
            return reenviada[:45]
    return request.client.host if request.client else 'desconocido'


def clave_limite(request, clase, cuenta=''):
    return hashlib.sha256((clase + ':' + ip_cliente(request) + ':' + cuenta).encode()).hexdigest()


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


@router.post('/ingresar')
def ingresar(datos: Acceso, request: Request, response: Response):
    # El bloqueo es por cuenta y equipo: un atacante no deja sin acceso a los demás
    # usuarios de la misma red. El límite por IP es amplio y solo frena barridos masivos.
    limite = clave_limite(request, 'login', datos.correo)
    limitar(limite, 10)
    limitar(clave_limite(request, 'login-red'), 300)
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
    duracion = 60 * 60 * (24 * 7 if datos.recordar else 8)  # «Recordarme»: 7 días como máximo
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


class CambioClave(BaseModel):
    model_config = ConfigDict(extra='forbid')
    actual: str = Field(min_length=1, max_length=256)
    nueva: str = Field(min_length=CLAVE_MINIMA, max_length=256)


@router.post('/clave')
def cambiar_clave(datos: CambioClave, request: Request, usuario: Annotated[dict, Depends(identidad)]):
    """Cada usuario cambia su propia contraseña. Pide la actual (una sesión olvidada abierta no basta)
    y cierra las demás sesiones de la cuenta; la de este equipo sigue abierta."""
    limite = clave_limite(request, 'cambio-clave', usuario['uid'])
    limitar(limite, 5)
    with conexion() as sql:
        sql.execute('SELECT clave FROM usuarios WHERE id=%s', (usuario['uid'],))
        guardada = sql.fetchone()['clave']
    if not verificar_clave(datos.actual, guardada):
        raise HTTPException(403, 'La contraseña actual no es correcta.')
    if datos.nueva == datos.actual:
        raise HTTPException(422, 'La nueva contraseña debe ser distinta de la actual.')
    try:
        validar_clave(datos.nueva, usuario['nombre'], usuario['correo'])
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    token = hashlib.sha256(request.cookies.get(COOKIE, '').encode()).hexdigest()
    with conexion() as sql:
        sql.execute('UPDATE usuarios SET clave=%s WHERE id=%s', (hash_clave(datos.nueva), usuario['uid']))
        sql.execute('DELETE FROM sesiones WHERE usuario_id=%s AND token_hash<>%s', (usuario['uid'], token))
        sql.execute('DELETE FROM intentos_acceso WHERE id=%s', (limite,))
        auditar(sql, usuario['uid'], 'cambiar_clave_propia', 'usuarios', usuario['uid'])
    return {'mensaje': 'Contraseña cambiada. Se cerraron tus sesiones en otros equipos.'}
