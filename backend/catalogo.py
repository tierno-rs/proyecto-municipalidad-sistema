"""Catálogo único de tipos documentales.

La fuente de verdad es la tabla tipos_documentales. Al iniciar se asegura que
contenga los tipos que reconoce el sistema (lectura.TIPOS) con su ortografía
correcta, y se corrigen las variantes antiguas del script SQL inicial
("Resolucion" sin tilde, "Otros" en plural). El frontend recibe la lista desde
/api/sesion, de modo que no existe una segunda lista que mantener.
"""
import threading
import time

from lectura import TIPOS, normalizar
from mysql_db import conexion

# Variantes históricas que deben unificarse con el nombre canónico.
EQUIVALENCIAS = {'otros': 'Otro', 'resolucion': 'Resolución', 'memorandum': 'Memorando',
                 'memorandum multiple': 'Memorando múltiple', 'carta multiple': 'Carta múltiple',
                 'cartas multiples': 'Carta múltiple'}
_cache = {'momento': 0.0, 'tipos': None}
_bloqueo = threading.Lock()


def unificar(sql):
    for nombre in TIPOS:
        # unicode_ci considera iguales "Resolucion" y "Resolución": se corrige la ortografía.
        sql.execute('INSERT INTO tipos_documentales (nombre,activo) VALUES (%s,1) '
                    'ON DUPLICATE KEY UPDATE nombre=VALUES(nombre),activo=1', (nombre,))
    sql.execute('SELECT id,nombre FROM tipos_documentales')
    for fila in sql.fetchall():
        canonico = EQUIVALENCIAS.get(normalizar(fila['nombre']))
        if canonico and fila['nombre'] != canonico:
            sql.execute('SELECT id FROM tipos_documentales WHERE nombre=%s AND id<>%s', (canonico, fila['id']))
            destino = sql.fetchone()
            if destino:
                sql.execute('UPDATE carpetas SET tipo_documental_id=%s WHERE tipo_documental_id=%s', (destino['id'], fila['id']))
                sql.execute('UPDATE tipos_documentales SET activo=0 WHERE id=%s', (fila['id'],))
            else:
                sql.execute('UPDATE tipos_documentales SET nombre=%s WHERE id=%s', (canonico, fila['id']))
    invalidar()


def invalidar():
    _cache['momento'] = 0.0


def tipos_activos():
    with _bloqueo:
        if _cache['tipos'] is None or time.monotonic() - _cache['momento'] > 60:
            try:
                with conexion() as sql:
                    sql.execute('SELECT nombre FROM tipos_documentales WHERE activo=1 ORDER BY id')
                    nombres = [fila['nombre'] for fila in sql.fetchall()]
            except Exception:
                nombres = None
            # Orden estable: primero los del sistema, luego los agregados por el administrador.
            extra = sorted(n for n in (nombres or []) if normalizar(n) not in {normalizar(t) for t in TIPOS})
            _cache['tipos'] = [*TIPOS[:-1], *extra, TIPOS[-1]] if nombres is not None else list(TIPOS)
            _cache['momento'] = time.monotonic()
        return list(_cache['tipos'])


def asegurar_tipo(nombre):
    """Registra en el catálogo un tipo nuevo (p. ej. el nombre de una carpeta cargada) y devuelve
    su nombre oficial. Si ya existe con otra grafía, se usa la existente."""
    nombre = str(nombre or '').strip()[:120]
    if not nombre:
        return None
    existente = tipo_canonico(nombre)
    if existente:
        return existente
    with conexion() as sql:
        sql.execute('INSERT INTO tipos_documentales (nombre,activo) VALUES (%s,1) '
                    'ON DUPLICATE KEY UPDATE activo=1', (nombre,))
        sql.execute('SELECT nombre FROM tipos_documentales WHERE nombre=%s', (nombre,))
        fila = sql.fetchone()
    with _bloqueo:
        _cache['tipos'] = None
    return fila['nombre'] if fila else nombre


def tipo_canonico(valor):
    """Nombre oficial del tipo, sin importar tildes, mayúsculas o variantes antiguas."""
    if not valor:
        return None
    clave = normalizar(str(valor).strip())
    clave = normalizar(EQUIVALENCIAS.get(clave, clave))
    return next((tipo for tipo in tipos_activos() if normalizar(tipo) == clave), None)
