"""Seguimiento temporal de cargas, revisiones y metas mensuales."""
from datetime import datetime, timedelta, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from mysql_db import conexion
from usuarios import identidad
from integracion import auditar

router = APIRouter(prefix='/api/avance')
Usuario = Annotated[dict, Depends(identidad)]
LIMA = timezone(timedelta(hours=-5))


def fecha(valor):
    try:
        dato = datetime.fromisoformat(valor.replace('Z', '+00:00'))
        return dato.replace(tzinfo=timezone.utc).astimezone(LIMA) if dato.tzinfo is None else dato.astimezone(LIMA)
    except (ValueError, TypeError, AttributeError):
        return None


@router.get('')
def seguimiento(usuario: Usuario):
    ahora = datetime.now(LIMA)
    meses = []
    for distancia in range(5, -1, -1):
        indice = ahora.year * 12 + ahora.month - 1 - distancia
        meses.append({'mes': f'{indice // 12:04d}-{indice % 12 + 1:02d}', 'cargados': 0, 'aprobados': 0})
    por_mes = {m['mes']: m for m in meses}
    personal = usuario['rol'] not in ('admin','revisor')
    donde = ' WHERE m.creado_por=%s' if personal else ''
    valores = (usuario['uid'],) if personal else ()
    inicio = datetime.strptime(meses[0]['mes']+'-01','%Y-%m-%d').replace(tzinfo=LIMA).astimezone(timezone.utc).replace(tzinfo=None)
    utc = ahora.astimezone(timezone.utc).replace(tzinfo=None)
    with conexion() as sql:
        sql.execute("SELECT DATE_FORMAT(DATE_SUB(m.creado,INTERVAL 5 HOUR),'%%Y-%%m') mes,COUNT(*) cantidad FROM documento_metricas m"+donde+(' AND ' if personal else ' WHERE ')+"m.creado BETWEEN %s AND %s GROUP BY mes",(*valores,inicio,utc))
        for f in sql.fetchall():
            if f['mes'] in por_mes:por_mes[f['mes']]['cargados']=f['cantidad']
        sql.execute("SELECT DATE_FORMAT(DATE_SUB(m.aprobado,INTERVAL 5 HOUR),'%%Y-%%m') mes,COUNT(*) cantidad FROM documento_metricas m JOIN documentos d ON d.id=m.documento_id"+donde+(' AND ' if personal else ' WHERE ')+"d.estado='aprobado' AND m.aprobado<=%s GROUP BY mes",(*valores,utc))
        aprobaciones={f['mes']:f['cantidad'] for f in sql.fetchall()}
        for mes,cantidad in aprobaciones.items():
            if mes in por_mes:por_mes[mes]['aprobados']=cantidad
        sql.execute("SELECT AVG(TIMESTAMPDIFF(SECOND,m.creado,m.aprobado)/86400) promedio,COUNT(*) muestra FROM documento_metricas m JOIN documentos d ON d.id=m.documento_id"+donde+(' AND ' if personal else ' WHERE ')+"d.estado='aprobado' AND m.aprobado BETWEEN %s AND %s AND m.aprobado>=m.creado",(*valores,inicio,utc))
        promedio=sql.fetchone()
        sql.execute("SELECT SUM(m.creado IS NULL OR m.creado>%s) sin_fecha,SUM(m.creado<=%s AND TIMESTAMPDIFF(DAY,m.creado,%s)<7) reciente,SUM(TIMESTAMPDIFF(DAY,m.creado,%s) BETWEEN 7 AND 30) medio,SUM(TIMESTAMPDIFF(DAY,m.creado,%s)>30) antiguo FROM documento_metricas m JOIN documentos d ON d.id=m.documento_id WHERE d.estado='pendiente'"+(' AND m.creado_por=%s' if personal else ''),(utc,utc,utc,utc,utc,*valores))
        espera=sql.fetchone()
        sql.execute('SELECT mes,objetivo FROM metas_digitalizacion ORDER BY mes DESC LIMIT 24')
        metas=sql.fetchall()
    return {'meses':meses,'espera':[int(espera[k] or 0) for k in ('reciente','medio','antiguo')],
            'sin_fecha':int(espera['sin_fecha'] or 0),'promedio_dias':round(float(promedio['promedio']),1) if promedio['promedio'] is not None else None,
            'muestra':promedio['muestra'],'mes_actual':ahora.strftime('%Y-%m'),'alcance':'personal' if personal else 'general',
            'metas':[{**m,'completados':aprobaciones.get(m['mes'],0)} for m in metas] if not personal else []}



class Meta(BaseModel):
    mes: str = Field(pattern=r'^\d{4}-(0[1-9]|1[0-2])$')
    objetivo: int = Field(ge=1, le=1000000)


@router.put('/meta')
def guardar_meta(datos: Meta, usuario: Usuario):
    if usuario['rol'] != 'admin':
        raise HTTPException(403, 'Solo el administrador puede definir metas.')
    with conexion() as sql:
        sql.execute('SELECT objetivo FROM metas_digitalizacion WHERE mes=%s FOR UPDATE', (datos.mes,))
        anterior = sql.fetchone()
        sql.execute('INSERT INTO metas_digitalizacion (mes,objetivo) VALUES (%s,%s) ON DUPLICATE KEY UPDATE objetivo=VALUES(objetivo)', (datos.mes, datos.objetivo))
        auditar(sql, usuario['uid'], 'definir_meta', 'metas_digitalizacion', datos.mes, {'anterior': anterior, 'objetivo': datos.objetivo})
    return {'mensaje': 'Meta mensual guardada.'}
