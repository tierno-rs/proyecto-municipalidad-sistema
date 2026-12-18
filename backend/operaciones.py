"""Papelera, reportes de documentos y ubicación física en bloque del archivo municipal."""
import csv
import io
import json
import os
import hashlib
from pathlib import Path
from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, ConfigDict, Field
from mysql_db import conexion
from usuarios import identidad
from integracion import auditar

router = APIRouter(prefix='/api/operaciones')
Usuario = Annotated[dict, Depends(identidad)]


def admin(usuario):
    if usuario['rol'] != 'admin':
        raise HTTPException(403, 'Solo el administrador puede gestionar la papelera.')


@router.get('/papelera')
def papelera(usuario: Usuario, pagina: int = Query(1, ge=1)):
    admin(usuario)
    with conexion() as sql:
        sql.execute("SELECT COUNT(*) total FROM documentos WHERE estado='eliminado'")
        total = sql.fetchone()['total']
        sql.execute("SELECT id,COALESCE(NULLIF(nombre,''),JSON_UNQUOTE(JSON_EXTRACT(datos,'$.original'))) nombre,NULLIF(JSON_UNQUOTE(JSON_EXTRACT(datos,'$.eliminado')),'null') eliminado FROM documentos WHERE estado='eliminado' ORDER BY id LIMIT 30 OFFSET %s", ((pagina-1)*30,))
        filas = sql.fetchall()
    return {'items': filas, 'total': total}


@router.post('/papelera/{clave}/restaurar')
def restaurar(clave: str, usuario: Usuario):
    admin(usuario)
    with conexion() as sql:
        sql.execute('SELECT estado,datos FROM documentos WHERE id=%s FOR UPDATE', (clave,))
        fila = sql.fetchone()
        if not fila or fila['estado'] != 'eliminado':
            raise HTTPException(409, 'El documento ya no está en la papelera.')
        original = Path(os.getenv('ARCHIVO_DATA', Path(__file__).parent / 'data')) / 'pdf' / clave
        if not original.is_file() or hashlib.sha256(original.read_bytes()).hexdigest() != clave:
            raise HTTPException(409, 'El PDF original no está disponible o su integridad no es correcta. Recupera el archivo desde un respaldo.')
        doc = json.loads(fila['datos'])
        doc.update(estado='pendiente', version=doc.get('version', 0)+1)
        doc.pop('eliminado', None); doc.pop('eliminado_por', None)
        sql.execute("UPDATE documentos SET estado='pendiente',datos=%s WHERE id=%s", (json.dumps(doc, ensure_ascii=False), clave))
        auditar(sql, usuario['uid'], 'restaurar_documento', 'documentos', clave, {'nombre': doc.get('nombre') or doc['original']}, documento=clave)
    return {'mensaje': 'Documento restaurado y enviado a revisión.'}


@router.get('/papelera/{clave}/pdf')
def previsualizar_papelera(clave: str, usuario: Usuario):
    admin(usuario)
    with conexion() as sql:
        sql.execute("SELECT id FROM documentos WHERE id=%s AND estado='eliminado'", (clave,))
        if not sql.fetchone():
            raise HTTPException(404, 'El documento no está en la papelera.')
        ruta = Path(os.getenv('ARCHIVO_DATA', Path(__file__).parent / 'data')) / 'pdf' / clave
        if not ruta.is_file():
            raise HTTPException(404, 'El PDF original no está disponible.')
        auditar(sql, usuario['uid'], 'ver_pdf_papelera', 'documentos', clave, documento=clave)
    return FileResponse(ruta, media_type='application/pdf', headers={'Content-Disposition':'inline; filename="documento-papelera.pdf"'})


@router.get('/reporte')
def reporte(usuario: Usuario, formato: Literal['csv', 'pdf', 'xlsx'] = 'xlsx',
            anio: int | None = Query(None, ge=2000, le=2100), tipo: str = Query('', max_length=80),
            movimiento: Literal['', 'Emitido', 'Recibido'] = '', desde: date | None = None, hasta: date | None = None):
    """Documentos aprobados con los mismos filtros de la búsqueda, en Excel, CSV o PDF. El periodo es la fecha
    escrita en el documento (la de la ficha), no la de registro."""
    if usuario['rol'] not in ('admin', 'revisor'):
        raise HTTPException(403, 'Solo administradores y revisores pueden exportar reportes.')
    if desde and hasta and desde > hasta:
        raise HTTPException(422, 'La fecha inicial no puede ser posterior a la final.')
    condiciones, valores = ["d.estado='aprobado'"], []
    for campo, valor in (('d.anio', anio), ('d.tipo', tipo), ('d.movimiento', movimiento)):
        if valor:
            condiciones.append(campo + '=%s'); valores.append(valor)
    fecha_doc = "JSON_UNQUOTE(JSON_EXTRACT(d.datos,'$.ficha.fecha'))"
    if desde:
        condiciones.append(fecha_doc + '>=%s'); valores.append(desde.isoformat())
    if hasta:
        condiciones.append(fecha_doc + '<=%s'); valores.append(hasta.isoformat())
    campo = lambda c: f"JSON_UNQUOTE(JSON_EXTRACT(d.datos,'$.ficha.{c}')) {c}"
    with conexion() as sql:
        sql.execute('SELECT d.nombre,d.tipo,d.numero,d.anio,d.movimiento,' + ','.join(campo(c) for c in ('fecha', 'remitente', 'destinatario', 'ubicacion_fisica', 'asunto'))
                    + ",JSON_LENGTH(d.datos,'$.paginas') folios FROM documentos d WHERE " + ' AND '.join(condiciones)
                    + ' ORDER BY d.anio,' + fecha_doc + ',d.nombre LIMIT 10001', valores)
        filas = sql.fetchall()
        if len(filas) > 10000:
            raise HTTPException(422, 'El reporte supera 10 000 documentos. Acota el año o el periodo.')
        auditar(sql, usuario['uid'], 'exportar_reporte', 'documentos', anio or 'todos',
                {'formato': formato, 'cantidad': len(filas), 'tipo': tipo, 'movimiento': movimiento, 'desde': str(desde or ''), 'hasta': str(hasta or '')})
    limpio = lambda v: '' if v in (None, 'null') else v
    encabezados = ['Documento', 'Tipo', 'Número', 'Año', 'Fecha', 'Movimiento', 'Remitente', 'Destinatario', 'Asunto', 'Ubicación física', 'Folios']
    registros = [[f['nombre'], f['tipo'], f['numero'], f['anio'], limpio(f['fecha']), f['movimiento'], limpio(f['remitente']), limpio(f['destinatario']),
                  limpio(f['asunto']), limpio(f['ubicacion_fisica']), f['folios'] or ''] for f in filas]
    nombre = 'archivo-gerencia' + (f'-{anio}' if anio else '')
    if formato == 'csv':
        salida = io.StringIO(); escritor = csv.writer(salida, delimiter=';'); escritor.writerow(encabezados)
        escritor.writerows([["'" + str(v) if str(v).lstrip().startswith(('=', '+', '-', '@')) else str(v if v is not None else '') for v in fila] for fila in registros])
        return Response(salida.getvalue().encode('utf-8-sig'), media_type='text/csv', headers={'Content-Disposition': f'attachment; filename="{nombre}.csv"'})
    if formato == 'xlsx':
        from reporte_xlsx import libro_xlsx
        return Response(libro_xlsx(encabezados, registros, 'Documentos'), media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                        headers={'Content-Disposition': f'attachment; filename="{nombre}.xlsx"'})
    from reporte_pdf import reporte_documentos
    para_pdf = [[f['nombre'], f['tipo'], f['numero'], f['anio'], f['movimiento'], limpio(f['asunto']),
                 ' | '.join(x for x in (f"Fecha: {limpio(f['fecha']) or 'sin fecha'}", limpio(f['remitente']) and 'De: ' + limpio(f['remitente']),
                                        limpio(f['destinatario']) and 'Para: ' + limpio(f['destinatario'])) if x),
                 ' | '.join(x for x in (f"Folios: {f['folios'] or '-'}", limpio(f['ubicacion_fisica']) and 'Ubicación: ' + limpio(f['ubicacion_fisica'])) if x)] for f in filas]
    return Response(reporte_documentos(para_pdf, anio, titulo='Reporte documental'), media_type='application/pdf',
                    headers={'Content-Disposition': f'attachment; filename="{nombre}.pdf"'})


class UbicacionBloque(BaseModel):
    """«Cartas 001 a 120 de 2024 → Estante 2, Caja 5»: asigna la ubicación física a un grupo de fichas aprobadas."""
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    anio: int | None = Field(default=None, ge=2000, le=2100)
    tipo: str = Field(default='', max_length=80)
    movimiento: Literal['', 'Emitido', 'Recibido'] = ''
    numero_desde: int | None = Field(default=None, ge=0, le=99999999)
    numero_hasta: int | None = Field(default=None, ge=0, le=99999999)
    ubicacion: str = Field(min_length=2, max_length=200)
    solo_vacias: bool = True
    aplicar: bool = False


def _numero_entero(numero):
    digitos = ''.join(c for c in str(numero or '').split('-')[0] if c.isdigit())
    return int(digitos) if digitos else None


@router.post('/ubicacion')
def ubicacion_en_bloque(datos: UbicacionBloque, usuario: Usuario):
    """Sin «aplicar» solo cuenta qué fichas cambiarían; con «aplicar» guarda cada una con su historial."""
    if usuario['rol'] not in ('admin', 'revisor'):
        raise HTTPException(403, 'Solo administradores y revisores pueden asignar ubicaciones.')
    if not (datos.anio or datos.tipo):
        raise HTTPException(422, 'Indica al menos el año o el tipo documental, para no cambiar todo el archivo.')
    if datos.numero_desde is not None and datos.numero_hasta is not None and datos.numero_desde > datos.numero_hasta:
        raise HTTPException(422, 'El número inicial no puede ser mayor que el final.')
    from repositorio_mysql import MySQL
    repo = MySQL()
    condiciones, valores = ["estado='aprobado'"], []
    for campo, valor in (('anio', datos.anio), ('tipo', datos.tipo), ('movimiento', datos.movimiento)):
        if valor:
            condiciones.append(campo + '=%s'); valores.append(valor)
    with conexion() as sql:
        sql.execute('SELECT id,nombre,numero FROM documentos WHERE ' + ' AND '.join(condiciones) + ' ORDER BY anio,nombre', valores)
        filas = sql.fetchall()
    elegidos = []
    for fila in filas:
        numero = _numero_entero(fila['numero'])
        if datos.numero_desde is not None and (numero is None or numero < datos.numero_desde):
            continue
        if datos.numero_hasta is not None and (numero is None or numero > datos.numero_hasta):
            continue
        elegidos.append((numero if numero is not None else -1, fila))
    elegidos.sort(key=lambda par: (par[0], par[1]['nombre'] or ''))
    cambiar, con_ubicacion, iguales = [], 0, 0
    for _, fila in elegidos:
        doc = repo.get(fila['id'])
        actual = str(doc['ficha'].get('ubicacion_fisica') or '').strip()
        if actual == datos.ubicacion:
            iguales += 1
            continue
        if actual:
            con_ubicacion += 1
            if datos.solo_vacias:
                continue
        cambiar.append(doc)
    resumen = {'coinciden': len(elegidos), 'cambiaran': len(cambiar), 'ya_tenian_otra': con_ubicacion,
               'ya_tenian_esta': iguales, 'ejemplos': [d.get('nombre') or d['original'] for d in cambiar[:3]]
               + ([cambiar[-1].get('nombre') or cambiar[-1]['original']] if len(cambiar) > 3 else [])}
    if not datos.aplicar:
        return resumen
    if len(cambiar) > 2000:
        raise HTTPException(422, 'Son demasiados documentos para un solo cambio. Acota el año, tipo o números.')
    guardados = 0
    motivo = f'Ubicación física asignada en bloque: {datos.ubicacion}'
    for doc in cambiar:
        doc['ficha']['ubicacion_fisica'] = datos.ubicacion
        guardados += bool(repo.guardar(doc, 'aprobado', usuario['uid'], motivo, 'correccion'))
    with conexion() as sql:
        auditar(sql, usuario['uid'], 'ubicacion_en_bloque', 'documentos', datos.anio or 'todos',
                {**datos.model_dump(exclude={'aplicar'}), 'guardados': guardados})
    return {**resumen, 'guardados': guardados,
            'mensaje': f'Ubicación «{datos.ubicacion}» asignada a {guardados} de {len(cambiar)} {"documento" if len(cambiar) == 1 else "documentos"}.'
                       + (' Algunas fichas cambiaron mientras tanto; vuelve a intentarlo.' if guardados < len(cambiar) else '')}
