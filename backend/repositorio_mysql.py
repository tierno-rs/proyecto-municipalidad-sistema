import hashlib
import json
import os
import re
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock, RLock

# Las escrituras de fichas de este proceso van de a una: la cola lee varios PDF a la vez y, al guardarlos
# juntos, MySQL detectaba bloqueos cruzados (personas, carpetas). Guardar tarda menos de un segundo.
ESCRITURA = RLock()
from pymysql import MySQLError

import almacen_pdf

from pymysql.err import IntegrityError
from fastapi import HTTPException

from mysql_db import conexion, inicializar
from integracion import sincronizar
from busqueda import texto_indexable


class PDFNoEncontrado(FileNotFoundError):
    """La ficha existe pero su PDF original no está en la carpeta de datos."""


def filtrar_fecha(filtros, valores, desde=None, hasta=None):
    """Filtra por la fecha del documento (la de la ficha, AAAA-MM-DD). Sin fecha no entra en el rango."""
    columna = "JSON_UNQUOTE(JSON_EXTRACT(datos,'$.ficha.fecha'))"
    if desde:
        filtros.append(columna + '>=%s'); valores.append(desde.isoformat())
    if hasta:
        filtros.append(columna + '<=%s'); valores.append(hasta.isoformat())


class MySQL:
    def __init__(self):
        self._preparado = os.getenv('ARCHIVO_INICIALIZAR', '1') != '1'
        self._inicio_lock = Lock()
        try:
            self.preparar()
        except MySQLError:
            pass  # El servidor puede arrancar; la siguiente solicitud reintenta.
        self.pdf_local = Path(os.getenv('ARCHIVO_DATA', Path(__file__).parent / 'data')) / 'pdf'
        self.pdf_local.mkdir(parents=True, exist_ok=True)

    def preparar(self):
        if not self._preparado:
            with self._inicio_lock:
                if not self._preparado:
                    inicializar()
                    self._preparado = True

    @staticmethod
    def reservar_codigo(sql, doc):
        if doc['estado'] != 'aprobado':
            return
        ficha = doc['ficha']
        siglas = re.sub(r'[^\w]', '', ficha.get('siglas', '')).casefold()
        numero = str(ficha.get('numero', '')).lstrip('0').upper()
        codigo = [ficha.get('tipo'), numero, ficha.get('anio'), siglas]
        clave = 'archivo_codigo_' + hashlib.sha256(json.dumps(codigo).encode()).hexdigest()[:45]
        sql.execute('SELECT GET_LOCK(%s,8) adquirido', (clave,))
        if not sql.fetchone()['adquirido']:
            raise HTTPException(409, 'Otra revisión está guardando el mismo código. Reintenta.')
        # La conexión mantiene el bloqueo hasta después del commit y se cierra.
        sql.execute("SELECT datos FROM documentos WHERE estado='aprobado' AND tipo=%s AND anio=%s AND id<>%s",
                    (ficha.get('tipo'), ficha.get('anio'), doc['id']))
        repetido = any(str((f := json.loads(fila['datos'])['ficha']).get('numero','')).lstrip('0').upper() == numero
                       and re.sub(r'[^\w]', '', f.get('siglas','')).casefold() == siglas for fila in sql.fetchall())
        if repetido:
            raise HTTPException(409, 'Ya existe una ficha aprobada con este código. Revisa si corresponde a un anexo o a otro número.')
        clave_nombre = 'archivo_nombre_' + hashlib.sha256(doc['nombre'].casefold().encode()).hexdigest()[:45]
        sql.execute('SELECT GET_LOCK(%s,8) adquirido', (clave_nombre,))
        if not sql.fetchone()['adquirido']:
            raise HTTPException(409, 'Otra persona está guardando ese nombre. Reintenta.')
        sql.execute("SELECT id FROM documentos WHERE estado='aprobado' AND nombre=%s AND id<>%s LIMIT 1 FOR UPDATE", (doc['nombre'],doc['id']))
        if sql.fetchone():
            raise HTTPException(409, 'Otro documento aprobado ya tiene ese nombre. Elige un nombre distinto.')

    @staticmethod
    def valores(doc):
        ficha = doc.get('ficha', {})
        return (
            doc['estado'], doc.get('nombre', ''), ficha.get('tipo') or '',
            str(ficha.get('numero') or ''), ficha.get('anio') or None,
            ficha.get('movimiento') or '', doc.get('documento_principal'),
            texto_indexable(doc), json.dumps(doc, ensure_ascii=False), doc['id'],
        )

    def get(self, clave):
        with conexion() as sql:
            sql.execute('SELECT datos FROM documentos WHERE id=%s', (clave,))
            row = sql.fetchone()
        return json.loads(row['datos']) if row else None

    def listar(self, estado, incluir_texto, anio=None, tipo='', movimiento='', texto=None, codigos=(), desde=None, hasta=None):
        """Recorre documentos de un estado.

        texto: expresión FULLTEXT en modo booleano; codigos: números normalizados
        (sin ceros a la izquierda). Ambos filtran en MySQL antes de leer el JSON.
        Con texto, cada documento trae '_sin_indice': True si su fila aún no tiene
        texto indexado (importada por script) y por eso debe verificarse en Python;
        esas filas siempre traen sus páginas.
        """
        with conexion(streaming=True) as sql:
            filtros, valores = ['estado=%s'], [estado]
            for campo, valor in (('anio', anio), ('tipo', tipo), ('movimiento', movimiento)):
                if valor:
                    filtros.append(campo + '=%s')
                    valores.append(valor)
            filtrar_fecha(filtros, valores, desde, hasta)
            for numero in codigos:
                filtros.append("COALESCE(NULLIF(TRIM(LEADING '0' FROM numero),''),'0')=%s")
                valores.append(numero)
            columna = 'datos' if incluir_texto else "JSON_REMOVE(datos,'$.paginas')"
            donde = ' AND '.join(filtros)
            if texto and os.getenv('MYSQL_SIN_FULLTEXT') == '1':
                # Bases sin MATCH…AGAINST (TiDB Cloud): mismas reglas con LIKE sobre el texto normalizado.
                # «+palabra*» = alguna palabra que empieza así; «+2025» = la palabra exacta.
                condiciones, terminos = [], []
                for termino in texto.split():
                    palabra = termino.strip('+*').replace('\\', '').replace('%', '').replace('_', r'\_')
                    condiciones.append("CONCAT(' ',texto_busqueda,' ') LIKE %s")
                    terminos.append('% ' + palabra + ('%' if termino.endswith('*') else ' %'))
                sql.execute(f'SELECT {columna} AS datos, 0 AS sin_indice FROM documentos WHERE {donde} AND '
                            + ' AND '.join(condiciones)
                            + f' UNION ALL SELECT datos, 1 FROM documentos WHERE {donde} AND texto_busqueda IS NULL',
                            [*valores, *terminos, *valores])
            elif texto:
                # UNION en lugar de OR: así MySQL sí usa el índice FULLTEXT.
                sql.execute(f'SELECT {columna} AS datos, 0 AS sin_indice FROM documentos WHERE {donde} '
                            'AND MATCH(texto_busqueda) AGAINST (%s IN BOOLEAN MODE) '
                            f'UNION ALL SELECT datos, 1 FROM documentos WHERE {donde} AND texto_busqueda IS NULL',
                            [*valores, texto, *valores])
            else:
                sql.execute(f'SELECT {columna} AS datos, 0 AS sin_indice FROM documentos WHERE {donde}', valores)
            for fila in sql:
                doc = json.loads(fila['datos'])
                if not incluir_texto and not fila['sin_indice']:
                    doc.pop('paginas', None)
                if texto:
                    doc['_sin_indice'] = bool(fila['sin_indice'])
                yield doc

    def paginar(self, estado, pagina, limite, anio=None, tipo='', movimiento='', propietario=None, desde=None, hasta=None):
        filtros, valores = ['estado=%s'], [estado]
        for campo, valor in (('anio',anio),('tipo',tipo),('movimiento',movimiento)):
            if valor:
                filtros.append(campo+'=%s');valores.append(valor)
        filtrar_fecha(filtros, valores, desde, hasta)
        if propietario:
            filtros.append("JSON_UNQUOTE(JSON_EXTRACT(datos,'$.creado_por'))=%s");valores.append(propietario)
        donde=' AND '.join(filtros)
        with conexion() as sql:
            sql.execute('SELECT COUNT(*) total FROM documentos WHERE '+donde,valores)
            total=sql.fetchone()['total']
            sql.execute("SELECT JSON_REMOVE(datos,'$.paginas') datos FROM documentos WHERE "+donde+" ORDER BY CASE WHEN numero REGEXP '^[0-9]+' THEN 0 ELSE 1 END, CAST(SUBSTRING_INDEX(numero,'-',1) AS UNSIGNED), CASE WHEN LOCATE('-',numero)>0 THEN SUBSTRING(numero,LOCATE('-',numero)+1) ELSE '' END, anio,tipo,id LIMIT %s OFFSET %s",(*valores,limite,(pagina-1)*limite))
            return [json.loads(f['datos']) for f in sql.fetchall()],total

    def crear(self, doc, contenido):
        doc['version'] = 1
        clave = doc['id']
        if not re.fullmatch(r'[a-f0-9]{64}', clave) or hashlib.sha256(contenido).hexdigest() != clave:
            raise ValueError('El PDF no corresponde al identificador del documento.')
        # El PDF se publica antes del registro. Reintentos y cargas idénticas
        # escriben los mismos bytes y nunca dejan una ficha apuntando a un archivo parcial.
        with NamedTemporaryFile(dir=self.pdf_local, delete=False) as temporal:
            ruta = Path(temporal.name)
            temporal.write(contenido)
        try:
            ruta.replace(self.pdf_local / clave)
        finally:
            ruta.unlink(missing_ok=True)
        almacen_pdf.subir(clave)
        try:
            with ESCRITURA, conexion() as sql:
                self.reservar_codigo(sql, doc)
                sql.execute(
                    'INSERT INTO documentos (estado,nombre,tipo,numero,anio,movimiento,documento_principal,texto_busqueda,datos,id) '
                    'VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)', self.valores(doc),
                )
                sincronizar(sql, doc, self.pdf_local, actor=doc.get('creado_por'), accion='carga')
        except IntegrityError as error:
            if error.args[0] == 1062:
                return False
            raise
        return True

    def guardar_pendiente(self, doc, actor=None, motivo=''):
        return self.guardar(doc, 'pendiente', actor, motivo)

    def guardar(self, doc, estado, actor=None, motivo='', accion=None):
        with ESCRITURA, conexion() as sql:
            self.reservar_codigo(sql, doc)
            sql.execute('SELECT estado,datos FROM documentos WHERE id=%s FOR UPDATE', (doc['id'],))
            actual = sql.fetchone()
            anterior = json.loads(actual['datos']) if actual else None
            if not actual or actual['estado'] != estado or anterior.get('version', 0) != doc.get('version', 0):
                return False
            doc['version'] = anterior.get('version', 0) + 1
            sql.execute(
                'UPDATE documentos SET estado=%s,nombre=%s,tipo=%s,numero=%s,anio=%s,'
                'movimiento=%s,documento_principal=%s,texto_busqueda=%s,datos=%s WHERE id=%s', self.valores(doc),
            )
            sincronizar(sql, doc, self.pdf_local, anterior, actor,
                        accion or ('correccion' if estado == 'aprobado' else 'aprobacion' if doc['estado'] == 'aprobado' else 'lectura'), motivo)
        return True

    def pdf(self, clave):
        if not re.fullmatch(r'[a-f0-9]{64}', clave):
            raise PDFNoEncontrado('Identificador de PDF inválido.')
        ruta = almacen_pdf.local(clave)
        if not ruta:
            raise PDFNoEncontrado(clave)
        return ruta.read_bytes()

    def existe_codigo(self, ficha, excluir=''):
        """Mismo criterio que reservar_codigo (número sin ceros a la izquierda, siglas sin puntuación),
        para avisar antes de intentar archivar: «000011» y «0011» son el mismo código."""
        siglas = re.sub(r'[^\w]', '', ficha.get('siglas', '') or '').casefold()
        numero = str(ficha.get('numero', '')).lstrip('0').upper()
        with conexion() as sql:
            sql.execute("SELECT datos FROM documentos WHERE estado='aprobado' AND tipo=%s AND anio=%s AND id<>%s",
                        (ficha.get('tipo'), ficha.get('anio'), excluir))
            return any(str((f := json.loads(fila['datos'])['ficha']).get('numero', '')).lstrip('0').upper() == numero
                       and re.sub(r'[^\w]', '', f.get('siglas', '') or '').casefold() == siglas for fila in sql.fetchall())

    def existe_nombre(self, nombre):
        with conexion() as sql:
            sql.execute("SELECT 1 FROM documentos WHERE estado='aprobado' AND nombre=%s LIMIT 1", (nombre,))
            return sql.fetchone() is not None

    def vinculados(self, principal):
        with conexion() as sql:
            sql.execute("SELECT datos FROM documentos WHERE estado='vinculado' AND documento_principal=%s", (principal,))
            return [json.loads(row['datos']) for row in sql.fetchall()]
