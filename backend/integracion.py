"""Proyecciones relacionales y trazabilidad, en la misma transacción de la ficha."""
import json
from contextvars import ContextVar
from datetime import datetime, timezone
from pathlib import Path

# La fija el middleware HTTP en cada petición; los procesos en segundo plano la dejan vacía.
DIRECCION_IP: ContextVar[str | None] = ContextVar('direccion_ip', default=None)


def serializar(valor):
    return json.dumps(valor, ensure_ascii=False, default=str)


def auditar(sql, uid, accion, entidad, identificador, detalle=None, documento=None):
    direccion = (DIRECCION_IP.get() or '')[:45] or None
    sql.execute('INSERT INTO auditoria (usuario_id,documento_id,accion,entidad,entidad_id,detalle,direccion_ip) '
                'VALUES (%s,%s,%s,%s,%s,%s,%s)',
                (uid, documento, accion, entidad, str(identificador), serializar(detalle or {}), direccion))


def sincronizar(sql, doc, pdf_local, anterior=None, actor=None, accion=None, motivo=''):
    def instante(valor):
        try:
            f=datetime.fromisoformat(str(valor).replace('Z','+00:00'))
            return (f.replace(tzinfo=timezone.utc) if not f.tzinfo else f.astimezone(timezone.utc)).replace(tzinfo=None)
        except (ValueError,TypeError):
            return None
    sql.execute('INSERT INTO documento_metricas(documento_id,creado,aprobado,creado_por) VALUES(%s,%s,%s,%s) ON DUPLICATE KEY UPDATE creado=VALUES(creado),aprobado=VALUES(aprobado),creado_por=VALUES(creado_por)',
                (doc['id'],instante(doc.get('creado')),instante(doc.get('aprobado')),doc.get('creado_por')))
    ficha = doc.get('ficha', {})
    carpeta_id = ubicacion_id = None
    if ficha.get('tipo'):
        sql.execute('INSERT INTO tipos_documentales (nombre) VALUES (%s) ON DUPLICATE KEY UPDATE id=LAST_INSERT_ID(id)', (ficha['tipo'],))
        tipo_id = sql.lastrowid
        if ficha.get('anio'):
            sql.execute('INSERT IGNORE INTO anios_archivo (anio) VALUES (%s)', (ficha['anio'],))
        if doc['estado'] == 'aprobado':
            codigo = f"{ficha['anio']}/{tipo_id}/{ficha['movimiento']}"
            sql.execute('INSERT INTO carpetas (codigo,nombre,anio,tipo_documental_id,movimiento,area_id) '
                        "SELECT %s,%s,%s,%s,%s,areas.id FROM areas WHERE nombre='Gerencia Municipal' "
                        'ON DUPLICATE KEY UPDATE carpetas.id=LAST_INSERT_ID(carpetas.id)',
                        (codigo, f"{ficha['tipo']} · {ficha['movimiento']}", ficha['anio'], tipo_id, ficha['movimiento'].lower()))
            carpeta_id = sql.lastrowid or None
    if ficha.get('ubicacion_fisica'):
        codigo = ficha['ubicacion_fisica']
        # Código corto estable; el texto completo se conserva en observaciones.
        import hashlib
        clave = 'UB-' + hashlib.sha256(codigo.encode()).hexdigest()[:24]
        sql.execute('INSERT INTO ubicaciones_fisicas (codigo,observaciones) VALUES (%s,%s) '
                    'ON DUPLICATE KEY UPDATE id=LAST_INSERT_ID(id)', (clave, codigo))
        ubicacion_id = sql.lastrowid
    sql.execute('DELETE FROM documento_personas WHERE documento_id=%s', (doc['id'],))
    for rol in ('remitente', 'destinatario', 'presentado_por'):
        nombre = ficha.get(rol, '').strip()
        if not nombre:
            continue
        # Evita truncar nombres largos: la ficha conserva siempre el valor íntegro.
        sql.execute('SELECT id FROM personas WHERE nombre_completo=%s ORDER BY id LIMIT 1', (nombre[:254],))
        persona = sql.fetchone()
        if persona:
            persona_id = persona['id']
        else:
            sql.execute('INSERT INTO personas (nombre_completo) VALUES (%s)', (nombre[:254],))
            persona_id = sql.lastrowid
        sql.execute('INSERT IGNORE INTO documento_personas VALUES (%s,%s,%s)', (doc['id'], persona_id, rol))
    pdf = Path(pdf_local) / doc['id']
    sql.execute('INSERT INTO archivos_documento (documento_id,carpeta_id,ubicacion_fisica_id,nombre_original,'
                'ruta_almacenamiento,sha256,tamano_bytes,paginas) VALUES (%s,%s,%s,%s,%s,%s,%s,%s) '
                'ON DUPLICATE KEY UPDATE carpeta_id=VALUES(carpeta_id),ubicacion_fisica_id=VALUES(ubicacion_fisica_id)',
                (doc['id'], carpeta_id, ubicacion_id, doc['original'], doc['id'], doc['id'],
                 pdf.stat().st_size if pdf.exists() else 0, len(doc.get('paginas', [])) or None))
    sql.execute('SELECT id FROM archivos_documento WHERE sha256=%s', (doc['id'],))
    archivo_id = sql.fetchone()['id']
    texto_nuevo = anterior is None or anterior.get('paginas') != doc.get('paginas')
    if texto_nuevo or anterior.get('evidencia') != doc.get('evidencia'):
        # El texto OCR completo ya vive en documentos.datos. Aquí solo se copia cuando
        # cambia la lectura; las correcciones de ficha registran únicamente la evidencia.
        sql.execute('INSERT INTO procesamientos_ocr (archivo_id,estado,motor,texto_extraido,datos_detectados,finalizado) '
                    'VALUES (%s,%s,%s,%s,%s,UTC_TIMESTAMP())',
                    (archivo_id, 'requiere_revision' if doc['estado'] == 'pendiente' else 'completado',
                     'pypdf / Tesseract', '\n'.join(doc.get('paginas', [])) if texto_nuevo else None,
                     serializar({'ficha': ficha, 'evidencia': doc.get('evidencia', {})})))
    if doc.get('documento_principal'):
        sql.execute("INSERT IGNORE INTO documentos_relacionados (documento_principal_id,documento_relacionado_id,tipo_relacion) VALUES (%s,%s,'fe_de_erratas')",
                    (doc['documento_principal'], doc['id']))
    if accion:
        revision = 'aprobacion' if doc['estado'] == 'aprobado' and (not anterior or anterior['estado'] != 'aprobado') else 'correccion'
        sql.execute('INSERT INTO revisiones_documento (documento_id,usuario_id,accion,datos_anteriores,datos_nuevos,observaciones) '
                    'VALUES (%s,%s,%s,%s,%s,%s)',
                    (doc['id'], actor, revision,
                     serializar({**anterior.get('ficha', {}), 'nombre_archivo': anterior.get('nombre') or anterior['original']} if anterior else {}),
                     serializar({**ficha, 'nombre_archivo': doc.get('nombre') or doc['original']}), motivo))
        auditar(sql, actor, accion, 'documentos', doc['id'], {'motivo': motivo}, doc['id'])
