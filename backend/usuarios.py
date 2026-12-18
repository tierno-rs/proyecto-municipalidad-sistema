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


# --- Recuperación de contraseña sin el administrador -------------------------------------------------
# Cada persona genera (con su contraseña actual) un código de un solo uso y lo guarda en papel o en su
# teléfono. Si un día olvida la contraseña, con su correo y ese código pone una nueva desde el inicio.
# Solo se guarda la derivación del código, como con las contraseñas.
ALFABETO_CODIGO = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789'  # sin 0/O ni 1/I/L, que se confunden al copiarlo


def normalizar_codigo(codigo):
    return re.sub(r'[\s-]', '', str(codigo or '')).upper()


def nuevo_codigo():
    letras = ''.join(secrets.choice(ALFABETO_CODIGO) for _ in range(20))  # 100 bits
    return '-'.join(letras[i:i + 5] for i in range(0, 20, 5))


class ConfirmarClave(BaseModel):
    model_config = ConfigDict(extra='forbid')
    actual: str = Field(min_length=1, max_length=256)


@router.get('/codigo-recuperacion')
def estado_codigo(usuario: Annotated[dict, Depends(identidad)]):
    with conexion() as sql:
        sql.execute('SELECT creado FROM codigos_recuperacion WHERE usuario_id=%s', (usuario['uid'],))
        fila = sql.fetchone()
    return {'tiene': bool(fila), 'creado': fila['creado'].isoformat() if fila else None}


@router.post('/codigo-recuperacion')
def generar_codigo(datos: ConfirmarClave, request: Request, usuario: Annotated[dict, Depends(identidad)]):
    """Genera el código (reemplaza al anterior). Pide la contraseña actual: una sesión abierta olvidada
    no basta para apropiarse de la cuenta. El código se muestra esta única vez."""
    limite = clave_limite(request, 'cambio-clave', usuario['uid'])
    limitar(limite, 5)
    with conexion() as sql:
        sql.execute('SELECT clave FROM usuarios WHERE id=%s', (usuario['uid'],))
        guardada = sql.fetchone()['clave']
    if not verificar_clave(datos.actual, guardada):
        raise HTTPException(403, 'La contraseña actual no es correcta.')
    codigo = nuevo_codigo()
    with conexion() as sql:
        sql.execute('REPLACE INTO codigos_recuperacion (usuario_id,codigo,creado) VALUES (%s,%s,UTC_TIMESTAMP())',
                    (usuario['uid'], hash_clave(normalizar_codigo(codigo))))
        sql.execute('DELETE FROM intentos_acceso WHERE id=%s', (limite,))
        auditar(sql, usuario['uid'], 'generar_codigo_recuperacion', 'usuarios', usuario['uid'])
    return {'codigo': codigo, 'mensaje': 'Guarda este código en un lugar seguro. Solo se muestra esta vez.'}


class Recuperacion(BaseModel):
    model_config = ConfigDict(extra='forbid')
    correo: str = Field(min_length=3, max_length=254)
    codigo: str = Field(min_length=1, max_length=64)
    nueva: str = Field(min_length=CLAVE_MINIMA, max_length=256)

    @field_validator('correo')
    @classmethod
    def correo_valido(cls, valor):
        return Credenciales.correo_valido(valor)


@router.post('/recuperar')
def recuperar_clave(datos: Recuperacion, request: Request):
    """Pone una contraseña nueva con el código de recuperación. El código se gasta y se cierran
    todas las sesiones de la cuenta. El mismo error para correo o código equivocados."""
    limite = clave_limite(request, 'recuperar', datos.correo)
    limitar(limite, 5)
    limitar(clave_limite(request, 'recuperar-red'), 100)
    with conexion() as sql:
        sql.execute('SELECT u.id,u.nombre,u.correo,u.activo,r.codigo FROM usuarios u '
                    'LEFT JOIN codigos_recuperacion r ON r.usuario_id=u.id WHERE u.correo=%s', (datos.correo,))
        cuenta = sql.fetchone()
    ficticia = 'pbkdf2_sha256$600000$' + '0' * 32 + '$' + '0' * 64
    valido = verificar_clave(normalizar_codigo(datos.codigo), (cuenta or {}).get('codigo') or ficticia)
    if not cuenta or not cuenta['codigo'] or not valido or not cuenta['activo']:
        raise HTTPException(403, 'El correo o el código de recuperación no son correctos.')
    try:
        validar_clave(datos.nueva, cuenta['nombre'], cuenta['correo'])
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    with conexion() as sql:
        sql.execute('DELETE FROM codigos_recuperacion WHERE usuario_id=%s AND codigo=%s', (cuenta['id'], cuenta['codigo']))
        if not sql.rowcount:
            raise HTTPException(403, 'El correo o el código de recuperación no son correctos.')  # ya usado
        sql.execute('UPDATE usuarios SET clave=%s WHERE id=%s', (hash_clave(datos.nueva), cuenta['id']))
        sql.execute('DELETE FROM sesiones WHERE usuario_id=%s', (cuenta['id'],))
        sql.execute('DELETE FROM intentos_acceso WHERE id=%s', (limite,))
        auditar(sql, cuenta['id'], 'recuperar_clave_con_codigo', 'usuarios', cuenta['id'])
    return {'mensaje': 'Listo: tu contraseña fue cambiada. Ya puedes ingresar con la nueva. '
                       'Ese código ya no sirve: genera otro desde «Cambiar contraseña».'}


# --- Mi perfil ---------------------------------------------------------------------------------------
NOMBRES_ACCION = {
    'inicio_sesion': 'Inició sesión', 'cierre_sesion': 'Cerró sesión', 'cambiar_clave_propia': 'Cambió su contraseña',
    'generar_codigo_recuperacion': 'Generó un código de recuperación', 'recuperar_clave_con_codigo': 'Recuperó su contraseña con el código',
    'editar_perfil': 'Actualizó su perfil', 'cerrar_otras_sesiones': 'Cerró sus sesiones en otros equipos',
    'aprobar': 'Aprobó un documento', 'corregir': 'Corrigió una ficha', 'renombrar': 'Renombró un documento',
    'cargar': 'Cargó un documento', 'eliminar_pendiente': 'Envió un documento a la papelera',
}


class Perfil(BaseModel):
    model_config = ConfigDict(extra='forbid')
    nombre: str = Field(min_length=2, max_length=120)

    @field_validator('nombre')
    @classmethod
    def nombre_valido(cls, valor):
        return Registro.nombre_valido(valor)


@router.get('/perfil')
def ver_perfil(usuario: Annotated[dict, Depends(identidad)], request: Request):
    uid = usuario['uid']
    token = hashlib.sha256(request.cookies.get(COOKIE, '').encode()).hexdigest()
    with conexion() as sql:
        # auditoria, usuarios y revisiones guardan la hora local del servidor (CURRENT_TIMESTAMP): se pasa a UTC.
        sql.execute('SELECT creado,TIMESTAMPDIFF(SECOND,UTC_TIMESTAMP(),NOW()) desfase FROM usuarios WHERE id=%s', (uid,))
        fila = sql.fetchone()
        desfase = timedelta(seconds=fila['desfase'])
        creado = fila['creado'] - desfase if fila['creado'] else None
        sql.execute('SELECT COUNT(*) n,SUM(token_hash=%s) esta FROM sesiones WHERE usuario_id=%s AND vence>UTC_TIMESTAMP()', (token, uid))
        sesiones = sql.fetchone()
        sql.execute('SELECT COUNT(*) n FROM documento_metricas WHERE creado_por=%s', (uid,))
        cargados = sql.fetchone()['n']
        sql.execute("SELECT accion,COUNT(*) n FROM revisiones_documento WHERE usuario_id=%s GROUP BY accion", (uid,))
        revisiones = {f['accion']: f['n'] for f in sql.fetchall()}
        sql.execute("SELECT COUNT(*) n FROM revisiones_documento WHERE usuario_id=%s AND accion='aprobacion' "
                    "AND creado>=NOW()-INTERVAL 30 DAY", (uid,))
        aprobados_mes = sql.fetchone()['n']
        sql.execute('SELECT creado FROM codigos_recuperacion WHERE usuario_id=%s', (uid,))
        codigo = sql.fetchone()
        sql.execute("SELECT creado FROM auditoria WHERE usuario_id=%s AND accion='inicio_sesion' ORDER BY id DESC LIMIT 1 OFFSET 1", (uid,))
        anterior = sql.fetchone()
        sql.execute('SELECT a.accion,a.entidad,a.creado,a.documento_id,d.nombre FROM auditoria a '
                    'LEFT JOIN documentos d ON d.id=a.documento_id WHERE a.usuario_id=%s ORDER BY a.id DESC LIMIT 25', (uid,))
        actividad = [{'accion': f['accion'], 'texto': NOMBRES_ACCION.get(f['accion'], f['accion'].replace('_', ' ').capitalize()),
                      'fecha': (f['creado'] - desfase).isoformat() + 'Z', 'documento_id': f['documento_id'], 'documento': f['nombre']}
                     for f in sql.fetchall()]
    return {**usuario, 'creado': creado.isoformat() + 'Z' if creado else None,
            'sesiones': int(sesiones['n'] or 0), 'otras_sesiones': max(0, int(sesiones['n'] or 0) - int(sesiones['esta'] or 0)),
            'ultimo_ingreso_anterior': (anterior['creado'] - desfase).isoformat() + 'Z' if anterior else None,
            'cifras': {'cargados': cargados, 'aprobados': revisiones.get('aprobacion', 0), 'corregidos': revisiones.get('correccion', 0),
                       'aprobados_30_dias': aprobados_mes},
            'codigo_recuperacion': codigo['creado'].isoformat() + 'Z' if codigo else None, 'actividad': actividad}


@router.patch('/perfil')
def editar_perfil(datos: Perfil, usuario: Annotated[dict, Depends(identidad)]):
    with conexion() as sql:
        sql.execute('UPDATE usuarios SET nombre=%s WHERE id=%s', (datos.nombre, usuario['uid']))
        auditar(sql, usuario['uid'], 'editar_perfil', 'usuarios', usuario['uid'], {'anterior': usuario['nombre'], 'nuevo': datos.nombre})
    return {**usuario, 'nombre': datos.nombre, 'mensaje': 'Tu nombre se actualizó.'}


@router.post('/cerrar-otras')
def cerrar_otras_sesiones(request: Request, usuario: Annotated[dict, Depends(identidad)]):
    token = hashlib.sha256(request.cookies.get(COOKIE, '').encode()).hexdigest()
    with conexion() as sql:
        sql.execute('DELETE FROM sesiones WHERE usuario_id=%s AND token_hash<>%s', (usuario['uid'], token))
        cerradas = sql.rowcount
        auditar(sql, usuario['uid'], 'cerrar_otras_sesiones', 'usuarios', usuario['uid'], {'cerradas': cerradas})
    return {'mensaje': 'Se cerró la sesión en los demás equipos.' if cerradas else 'No había sesiones abiertas en otros equipos.'}
