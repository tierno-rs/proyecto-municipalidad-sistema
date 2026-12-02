"""Pruebas de integración en bases temporales, nunca en sgd_tamburco."""
import copy
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

BASE_PRUEBA = 'archivo_test_' + uuid4().hex[:12]
BASE_RESTAURADA = BASE_PRUEBA + '_restore'
TEMPORAL = tempfile.TemporaryDirectory(prefix='archivo_test_')
os.environ['MYSQL_DATABASE'] = BASE_PRUEBA
os.environ['ARCHIVO_DATA'] = TEMPORAL.name
os.environ['ARCHIVO_TRABAJADOR'] = '0'
os.environ['ARCHIVO_AUTOAPROBAR'] = '0'
os.environ['ARCHIVO_INICIALIZAR'] = '1'

from fastapi.testclient import TestClient
from fastapi import HTTPException
from pypdf import PdfWriter
import app as sistema
from cargas import procesar_uno
from mysql_db import conexion
from respaldos import crear_respaldo, restaurar, verificar_respaldo
from sincronizar_catalogos import sincronizar_existentes
from usuarios import hash_clave
from lectura import sugerir, identificar_movimiento, leer_pdf, completar_desde_archivo, tesseract_ejecutable
from nombres import validar_nombre
from nombres import sugerencia_nombre
from titulos import desde_pdf, elegir_titulo
import ia


def pdf(numero):
    salida = io.BytesIO()
    escritor = PdfWriter(); escritor.add_blank_page(width=300, height=400)
    escritor.add_metadata({'/Title': str(numero)}); escritor.write(salida)
    return salida.getvalue()


def lectura(contenido):
    return ({'tipo':'Carta','numero':'019','anio':2024,'siglas':'G.M-MDT','fecha':'2024-01-26',
             'asunto':'RESPUESTA A LO SOLICITADO','movimiento':'Emitido',
             'remitente':'Gerencia Municipal','destinatario':'Persona de prueba'}, {},
            ['CARTA N° 019-2024-G.M-MDT\nASUNTO: RESPUESTA A LO SOLICITADO'], [])


class GestionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        clave = hash_clave('ClaveParaPrueba99')
        cls.cuentas = {}
        with conexion() as sql:
            for rol in ('admin','consulta','revisor','registro'):
                uid = uuid4().hex
                sql.execute('INSERT INTO usuarios (id,nombre,correo,clave,rol) VALUES (%s,%s,%s,%s,%s)',
                            (uid, rol, rol+'@prueba.local', clave, rol))
                cls.cuentas[rol] = uid
        cls.clientes = {}
        for rol in cls.cuentas:
            cliente = TestClient(sistema.app)
            r = cliente.post('/api/auth/ingresar', json={'correo': rol+'@prueba.local','clave':'ClaveParaPrueba99'})
            assert r.status_code == 200, r.text
            cls.clientes[rol] = cliente

    def cargar(self, numero, cliente='admin'):
        with patch('app.leer_pdf', side_effect=lectura):
            r = self.clientes[cliente].post('/api/documentos', files={'archivo':(f'CARTA N° 019-2024-G.M-MDT-{numero}.pdf',pdf(numero),'application/pdf')})
        self.assertEqual(r.status_code,200,r.text)
        return r.json()['documento']

    def aprobar(self, doc, **cambios):
        ficha = {**doc['ficha'],'version':doc.get('version',0),**cambios}
        return self.clientes['admin'].post('/api/documentos/'+doc['id']+'/aprobar',json=ficha)

    def test_01_roles_y_usuarios(self):
        with TestClient(sistema.app) as anonimo:
            self.assertEqual(anonimo.post('/api/auth/registrar', json={'nombre':'No autorizado','correo':'no@prueba.local','clave':'ClaveDePrueba123'}).status_code,401)
        for rol in ('consulta','registro','revisor'):
            self.assertEqual(self.clientes[rol].post('/api/gestion/usuarios',json={'nombre':'No autorizado','correo':'no@prueba.local','clave':'ClaveDePrueba123'}).status_code,403)
            self.assertEqual(self.clientes[rol].get('/api/gestion/auditoria').status_code,403)
        r = self.clientes['admin'].post('/api/gestion/usuarios',json={'nombre':'Trabajador','correo':'trabajador@prueba.local','clave':'ClaveDePrueba123','rol':'consulta'})
        self.assertEqual(r.status_code,201,r.text)
        uid = r.json()['id']
        empleado = TestClient(sistema.app)
        self.assertEqual(empleado.post('/api/auth/ingresar',json={'correo':'trabajador@prueba.local','clave':'ClaveDePrueba123'}).status_code,200)
        r = self.clientes['admin'].patch('/api/gestion/usuarios/'+uid,json={'nombre':'Trabajador Editado','correo':'editado@prueba.local','rol':'consulta','activo':False})
        self.assertEqual(r.status_code,200,r.text)
        self.assertEqual(empleado.get('/api/auth/usuario').status_code,401)
        self.assertEqual(empleado.post('/api/auth/ingresar',json={'correo':'editado@prueba.local','clave':'ClaveDePrueba123'}).status_code,401)
        eventos = self.clientes['admin'].get('/api/gestion/auditoria?usuario_id='+self.cuentas['admin']).json()['items']
        self.assertTrue(any(e['accion']=='editar_usuario' and e['entidad_id']==uid for e in eventos))
        self.assertNotIn('ClaveDePrueba123',str(eventos))

    def test_01b_avance_y_metas(self):
        from avance import fecha, LIMA
        self.assertIsNone(fecha(None))
        self.assertIsNone(fecha('no es fecha'))
        self.assertEqual(fecha('2026-12-01T01:00:00Z').strftime('%Y-%m'), '2026-11')
        for rol in ('consulta','registro','revisor'):
            self.assertEqual(self.clientes[rol].put('/api/avance/meta',json={'mes':'2026-11','objetivo':100}).status_code,403)
        self.assertEqual(self.clientes['admin'].put('/api/avance/meta',json={'mes':'2026-11','objetivo':100}).status_code,200)
        self.assertEqual(self.clientes['admin'].put('/api/avance/meta',json={'mes':'2026-11','objetivo':120}).status_code,200)
        self.assertEqual(self.clientes['admin'].put('/api/avance/meta',json={'mes':'2026-13','objetivo':0}).status_code,422)
        r = self.clientes['admin'].get('/api/avance')
        self.assertEqual(r.status_code,200,r.text)
        self.assertEqual(len(r.json()['meses']),6)
        self.assertEqual(r.json()['metas'][0]['objetivo'],120)
        self.assertEqual(self.clientes['consulta'].get('/api/avance').json()['alcance'],'personal')
        self.assertEqual(self.clientes['consulta'].get('/api/gestion/usuarios').status_code,403)
        r = self.clientes['admin'].patch('/api/gestion/usuarios/'+self.cuentas['admin'],json={'rol':'consulta','activo':False})
        self.assertEqual(r.status_code,409)
        r = self.clientes['admin'].post('/api/auth/registrar',json={'nombre':'Usuario Pendiente','correo':'nuevo@prueba.local','clave':'ClaveDePrueba123'})
        self.assertEqual(r.status_code,201,r.text)
        nuevo = next(u for u in self.clientes['admin'].get('/api/gestion/usuarios').json() if u['correo']=='nuevo@prueba.local')
        r = self.clientes['admin'].patch('/api/gestion/usuarios/'+nuevo['id'],json={'rol':'registro','activo':True})
        self.assertEqual(r.status_code,200,r.text)
        r = self.clientes['admin'].post('/api/gestion/usuarios/'+nuevo['id']+'/clave',json={'clave':'ClaveNueva123'})
        self.assertEqual(r.status_code,200,r.text)
        with TestClient(sistema.app) as c:
            self.assertEqual(c.post('/api/auth/ingresar',json={'correo':nuevo['correo'],'clave':'ClaveDePrueba123'}).status_code,401)
            self.assertEqual(c.post('/api/auth/ingresar',json={'correo':nuevo['correo'],'clave':'ClaveNueva123'}).status_code,200)

    def test_02_aprobacion_excepcion_historial_y_concurrencia(self):
        doc = self.cargar('excepcion')
        self.assertEqual(doc['estado'],'pendiente')
        self.assertEqual(self.aprobar(doc,fecha='2023-01-26').status_code,422)
        r = self.aprobar(doc,fecha='2023-01-26',confirmar_discrepancia=True,observacion='El PDF contiene un error de año en la fecha impresa.')
        self.assertEqual(r.status_code,200,r.text)
        doc = r.json()
        r = self.clientes['admin'].put('/api/documentos/'+doc['id']+'/ficha',json={**doc['ficha'],'asunto':'ASUNTO CORREGIDO','version':doc['version'],'confirmar_discrepancia':True,'observacion':'Se verificó el asunto y se conserva la discrepancia impresa.'})
        self.assertEqual(r.status_code,200,r.text)
        repetida = self.clientes['admin'].put('/api/documentos/'+doc['id']+'/ficha',json={**doc['ficha'],'version':doc['version'],'observacion':'Intento de sobrescritura con versión anterior.'})
        self.assertEqual(repetida.status_code,409,repetida.text)
        historia = self.clientes['admin'].get('/api/documentos/'+doc['id']+'/historial').json()
        self.assertEqual(historia[0]['datos_anteriores']['asunto'],'RESPUESTA A LO SOLICITADO')
        self.assertEqual(historia[0]['datos_nuevos']['asunto'],'ASUNTO CORREGIDO')
        self.assertEqual(self.clientes['consulta'].put('/api/documentos/'+doc['id']+'/ficha',json=doc['ficha']).status_code,403)
        with conexion() as sql:
            for tabla in ('archivos_documento','carpetas','documento_personas','procesamientos_ocr','revisiones_documento','auditoria'):
                sql.execute('SELECT COUNT(*) n FROM '+tabla)
                self.assertGreater(sql.fetchone()['n'],0,tabla)

    def test_03_pendientes_privacidad(self):
        doc = self.cargar('privado','registro')
        self.assertEqual(self.clientes['consulta'].get('/api/documentos/'+doc['id']+'/pdf').status_code,404)
        self.assertEqual(self.clientes['registro'].get('/api/documentos/'+doc['id']+'/pdf').status_code,200)
        self.assertEqual(self.clientes['registro'].get('/api/documentos?estado=pendiente').json()[0]['id'],doc['id'])

    def test_03b_eliminar_pendiente(self):
        doc = self.cargar('eliminar')
        ruta = '/api/documentos/'+doc['id']
        self.assertEqual(self.clientes['consulta'].delete(ruta).status_code,403)
        self.assertEqual(self.clientes['registro'].delete(ruta).status_code,403)
        self.assertEqual(self.clientes['revisor'].delete(ruta).status_code,200)
        self.assertEqual(self.clientes['admin'].get(ruta).status_code,404)
        self.assertEqual(self.clientes['admin'].get(ruta+'/pdf').status_code,404)
        self.assertNotIn(doc['id'],[d['id'] for d in self.clientes['admin'].get('/api/documentos?estado=pendiente').json()])
        self.assertEqual(self.clientes['admin'].delete(ruta).status_code,404)
        eventos=self.clientes['admin'].get('/api/gestion/auditoria?accion=eliminar_pendiente').json()['items']
        self.assertTrue(any(e['entidad_id']==doc['id'] for e in eventos))
        otro=self.cargar('no-eliminar-aprobado')
        self.assertEqual(self.aprobar(otro,numero='888').status_code,200)
        self.assertEqual(self.clientes['admin'].delete('/api/documentos/'+otro['id']).status_code,409)

    def test_03c_restaurar_y_reingresar(self):
        doc=self.cargar('recuperacion')
        c=self.clientes['admin'];ruta='/api/documentos/'+doc['id']
        self.assertEqual(c.delete(ruta).status_code,200)
        r=c.post('/api/documentos',files={'archivo':('prueba.pdf',pdf('recuperacion'),'application/pdf')})
        self.assertEqual(r.status_code,409,r.text)
        self.assertEqual(self.clientes['revisor'].get('/api/operaciones/papelera').status_code,403)
        self.assertEqual(self.clientes['consulta'].post('/api/operaciones/papelera/'+doc['id']+'/restaurar').status_code,403)
        self.assertEqual(self.clientes['consulta'].get('/api/operaciones/papelera/'+doc['id']+'/pdf').status_code,403)
        self.assertEqual(c.get('/api/operaciones/papelera/'+doc['id']+'/pdf').status_code,200)
        original=sistema.repo.pdf_local/doc['id']
        reservado=original.with_suffix('.prueba')
        original.rename(reservado)
        try:
            self.assertEqual(c.post('/api/operaciones/papelera/'+doc['id']+'/restaurar').status_code,409)
        finally:
            reservado.rename(original)
        self.assertEqual(c.post('/api/operaciones/papelera/'+doc['id']+'/restaurar').status_code,200)
        self.assertEqual(c.get(ruta).status_code,200)
        self.assertEqual(c.get(ruta).json()['estado'],'pendiente')

    def test_03d_expedientes_plazos_reportes(self):
        c=self.clientes['admin']
        datos={'codigo':'EXP-TEST-001','titulo':'Prueba de expediente','descripcion':'Trámite de mantenimiento','responsable_id':self.cuentas['registro'],'vence':'2020-01-01'}
        self.assertEqual(self.clientes['consulta'].post('/api/operaciones/expedientes',json=datos).status_code,403)
        self.assertEqual(c.post('/api/operaciones/expedientes',json={**datos,'responsable_id':''}).status_code,422)
        r=c.post('/api/operaciones/expedientes',json=datos)
        self.assertEqual(r.status_code,201,r.text);eid=r.json()['id']
        self.assertEqual(c.post('/api/operaciones/expedientes',json=datos).status_code,409)
        doc=self.cargar('expediente');self.assertEqual(self.aprobar(doc,numero='889').status_code,200)
        ruta=f'/api/operaciones/expedientes/{eid}'
        self.assertEqual(c.post(ruta+'/documentos/'+doc['id']).status_code,200)
        self.assertEqual(len(self.clientes['consulta'].get(ruta+'/documentos').json()),1)
        self.assertTrue(any(a['id']==eid and a['dias']<0 for a in c.get('/api/operaciones/alertas').json()['items']))
        self.assertEqual(c.put(ruta,json={**datos,'version':1,'estado':'concluido'}).status_code,422)
        self.assertEqual(c.put(ruta,json={**datos,'version':1,'estado':'concluido','motivo_cierre':'Se realizó el mantenimiento y se entregó la respuesta.'}).status_code,200)
        historial=self.clientes['consulta'].get(ruta+'/historial')
        self.assertEqual(historial.status_code,200)
        self.assertTrue(any(h['detalle'].get('nuevo',{}).get('motivo_cierre') for h in historial.json()))
        self.assertEqual(c.put(ruta,json={**datos,'version':1,'estado':'pendiente'}).status_code,409)
        self.assertFalse(any(a['id']==eid for a in c.get('/api/operaciones/alertas').json()['items']))
        self.assertEqual(c.delete(ruta+'/documentos/'+doc['id']).status_code,200)
        self.assertEqual(c.get('/api/operaciones/reporte?formato=csv').status_code,200)
        r=c.get('/api/operaciones/reporte?formato=pdf');self.assertEqual(r.status_code,200,r.text[:100]);self.assertTrue(r.content.startswith(b'%PDF-'))
        self.assertEqual(self.clientes['consulta'].get('/api/operaciones/reporte').status_code,403)
        self.assertEqual(c.get('/api/operaciones/reporte?clase=expedientes&formato=csv&estado=concluido').status_code,200)
        self.assertEqual(c.get('/api/operaciones/reporte?desde=2026-12-01&hasta=2026-01-01').status_code,422)
        resumen=c.get('/api/resumen').json()
        self.assertLessEqual(len(resumen['recientes']),4)
        self.assertEqual(sum(g['cantidad'] for g in resumen['grupos']),resumen['aprobados'])

    def test_03e_arranque_y_reconexion(self):
        from pymysql import OperationalError
        from repositorio_mysql import MySQL
        with patch('repositorio_mysql.inicializar',side_effect=OperationalError(2003,'No disponible')):
            repositorio=MySQL()
        self.assertFalse(repositorio._preparado)
        with patch('repositorio_mysql.inicializar') as inicio:
            repositorio.preparar();repositorio.preparar()
            inicio.assert_called_once()
        with patch.object(sistema.repo,'preparar',side_effect=OperationalError(2003,'No disponible')):
            self.assertEqual(self.clientes['admin'].get('/api/sesion').status_code,503)
        self.assertEqual(self.clientes['admin'].get('/api/sesion').status_code,200)

    def test_03f_asunto_acuerdo_no_confundir_considerandos(self):
        from lectura import completar_desde_archivo
        paginas=['ACUERDO N° 003-2026-MDT-CM\nConsiderando el artículo primero del acuerdo anterior y otras normas.\nACUERDA:\nARTÍCULO PRIMERO.- RATIFICAR el acuerdo de concejo y establecer dos sesiones mensuales.\nARTÍCULO SEGUNDO.- Comunicar lo resuelto.']
        ficha,evidencia=completar_desde_archivo({'tipo':'Acuerdo'},{},'acuerdo.pdf','acuerdo.pdf',paginas)
        self.assertEqual(ficha['asunto'],'RATIFICAR el acuerdo de concejo y establecer dos sesiones mensuales')
        self.assertEqual(evidencia['asunto']['pagina'],1)

    def test_03g_asunto_resolutivo_y_pagina_incompleta(self):
        primera='ACUERDO N° 061-2024-MDT-CM\nVISTO:\nActa de sesión\nCONSIDERANDO:\nQue el artículo primero de una ley establece normas.'
        ficha,evidencia=completar_desde_archivo({'tipo':'Acuerdo'},{},'acuerdo.pdf','acuerdo.pdf',[primera])
        self.assertFalse(ficha.get('asunto'))
        self.assertTrue(evidencia['asunto']['no_identificado'])
        segunda='SE ACUERDA: APROBAR\nARTÍCULO ÚNICO.- APROBAR la transferencia presupuestal.\nREGÍSTRESE y comuníquese.'
        ficha,evidencia=completar_desde_archivo({'tipo':'Acuerdo'},{},'acuerdo.pdf','acuerdo.pdf',[primera,segunda])
        self.assertEqual(ficha['asunto'],'APROBAR la transferencia presupuestal')
        self.assertEqual(evidencia['asunto']['pagina'],2)

    def test_03h_contexto_automatico_al_revisar(self):
        pagina='ACUERDO N° 061-2024-MDT-CM\nVISTO:\nEl Acta de Sesión Extraordinaria de Concejo Municipal de fecha 31 de julio del 2024,\ncontando con la participación del Alcalde.\nCONSIDERANDO:\nNormas generales.'
        ficha,evidencia=completar_desde_archivo({'tipo':'Acuerdo'},{},'acuerdo.pdf','acuerdo.pdf',[pagina],permitir_contexto=True)
        self.assertEqual(ficha['asunto'],'El Acta de Sesión Extraordinaria de Concejo Municipal de fecha 31 de julio del 2024')
        self.assertTrue(evidencia['asunto']['contextual'])
        self.assertTrue(evidencia['asunto']['requiere_revision'])
        self.assertEqual(evidencia['asunto']['pagina'],1)
        doc={'ficha':ficha,'evidencia':evidencia}
        sistema.clasificar_automaticamente(doc,{'uid':'prueba','rol':'admin'},'')
        self.assertIn('extracto de VISTO',doc['motivo_revision'])

    def test_03i_personas_multipagina_y_ubicacion(self):
        paginas=['ACUERDO N° 095-2024-MDT-CM\nPOR CUANTO EL ALCALDE DE LA MUNICIPALIDAD DISTRITAL DE TAMBURCO\nVISTO:\nInforme citado del Ing. Otro Nombre.', 'ACUERDA:\nARTÍCULO PRIMERO.- APROBAR el proyecto.\nARTÍCULO SEGUNDO.- ORDENAR al Gerente Municipal de la Municipalidad Distrital de Tamburco, el estricto cumplimiento.']
        ficha,evidencia=completar_desde_archivo({'tipo':'Acuerdo'},{},'acuerdo.pdf','acuerdo.pdf',paginas)
        self.assertIn('ALCALDE',ficha['remitente'])
        self.assertEqual(ficha['destinatario'],'Gerente Municipal de la Municipalidad Distrital de Tamburco')
        self.assertEqual(evidencia['destinatario']['pagina'],2)
        self.assertFalse(ficha.get('presentado_por')); self.assertFalse(ficha.get('ubicacion_fisica'))
        ficha,evidencia=completar_desde_archivo({}, {},'carta.pdf','carta.pdf',['DE:\nING. MARCO OSCAR PEREZ\nPRESENTADO POR: ANA RIVAS\nUBICACIÓN FÍSICA: Caja 03 - Estante A'])
        self.assertEqual(ficha['remitente'],'ING. MARCO OSCAR PEREZ')
        self.assertEqual(ficha['presentado_por'],'ANA RIVAS')
        self.assertEqual(ficha['ubicacion_fisica'],'Caja 03 - Estante A')

    def test_03j_numero_y_simbolo_elevado(self):
        from lectura import corregir_superindice_numero
        linea='ACUERDO DE CONCEJO N 20079-2024-MDT/CM'
        caracteres='N20079-2024'
        cajas=[]
        for i,c in enumerate(caracteres):
            base,alto=(125,24) if i==1 else (100,48)
            cajas.append(f'{c} {i*30} {base} {i*30+24} {base+alto} 0')
        texto=corregir_superindice_numero(linea,'\n'.join(cajas))
        self.assertEqual(sugerir([texto])[0]['numero'],'0079')
        normales='\n'.join(f'{c} {i*30} 100 {i*30+24} 148 0' for i,c in enumerate(caracteres))
        self.assertEqual(corregir_superindice_numero(linea,normales),linea)

    def test_03k_consenso_ocr_no_inventa_numero(self):
        from lectura import seleccionar_codigo_ocr
        base='ACUERDO DE CONCEJO N° {}-2024-MDT/CM'
        r=seleccionar_codigo_ocr([base.format('0075'),base.format('0075'),base.format('0073')])
        self.assertEqual(r['numero'],'0075')
        self.assertEqual(r['lecturas'],2)
        self.assertIsNone(seleccionar_codigo_ocr([base.format('0075'),base.format('0073')]))
        self.assertIsNone(seleccionar_codigo_ocr([base.format('0075')]))
        self.assertEqual(seleccionar_codigo_ocr([base.format('20079'),base.format('20079')])['numero'],'20079')

    def test_03l_concejo_recibido_gm_emitido(self):
        for siglas,esperado in [('MDT/CM','Recibido'),('MDI-CM','Recibido'),('G.M-MDT','Emitido')]:
            ficha={'tipo':'Acuerdo','siglas':siglas,'movimiento':'Emitido'}; evidencia={}
            identificar_movimiento(ficha,evidencia,[], 'ACUERDOS EMITIDOS/acuerdo.pdf')
            self.assertEqual(ficha['movimiento'],esperado)
        ficha={'tipo':'Acuerdo','siglas':'MDT-CM'};evidencia={}
        identificar_movimiento(ficha,evidencia,['ACUERDO N° 052-2024-MDT-CM\nVISTO:\nReferencia: CARTA N° 001-2024-GM-MDT'], 'acuerdo.pdf')
        self.assertEqual(ficha['movimiento'],'Recibido')

    @unittest.skipUnless(tesseract_ejecutable(), 'Tesseract no está instalado')
    def test_16_ocr_escaneados_borrosos_y_girados(self):
        from fixture_escaneado import escaneado
        for variante in ('normal','borroso','girado'):
            with self.subTest(variante=variante):
                ficha,_,_,_=leer_pdf(escaneado(variante))
                self.assertEqual(ficha.get('tipo'),'Carta')
                self.assertEqual(ficha.get('numero'),'987')
                self.assertEqual(ficha.get('anio'),2026)
                self.assertEqual(ficha.get('asunto'),'SOLICITUD DE MANTENIMIENTO DE IMPRESORAS')

    def test_04_cola_persistente_duplicados_y_reintento(self):
        c = self.clientes['admin']
        lote = c.post('/api/lotes',json={'nombre':'Prueba persistencia'}).json()['id']
        contenido=pdf('cola')
        for _ in range(2):
            r=c.post(f'/api/lotes/{lote}/archivos',files={'archivo':('carta.pdf',contenido,'application/pdf')})
            self.assertEqual(r.status_code,201,r.text)
        self.assertEqual(c.post(f'/api/lotes/{lote}/iniciar').status_code,200)
        with patch('app.leer_pdf',side_effect=lectura):
            procesar_uno(sistema.cargar); procesar_uno(sistema.cargar)
        r=c.get(f'/api/lotes/{lote}').json()
        self.assertEqual((r['estado'],r['procesados'],r['duplicados']),('completado',2,1),r)
        self.assertEqual(self.clientes['registro'].get(f'/api/lotes/{lote}').status_code,404)
        lote2=c.post('/api/lotes',json={'nombre':'Fallo recuperable'}).json()['id']
        c.post(f'/api/lotes/{lote2}/archivos',files={'archivo':('carta.pdf',pdf('retry'),'application/pdf')})
        c.post(f'/api/lotes/{lote2}/iniciar')
        with patch('app.leer_pdf',side_effect=ValueError('PDF ilegible')):
            procesar_uno(sistema.cargar)
        self.assertEqual(c.get(f'/api/lotes/{lote2}').json()['fallidos'],1)
        c.post(f'/api/lotes/{lote2}/reintentar')
        with patch('app.leer_pdf',side_effect=lectura):
            procesar_uno(sistema.cargar)
        self.assertEqual(c.get(f'/api/lotes/{lote2}').json()['estado'],'completado')

    def test_04b_envio_idempotente_y_movimientos(self):
        from uuid import uuid4
        from lectura import identificar_movimiento
        c=self.clientes['admin']
        lote=c.post('/api/lotes',json={'nombre':'Reintento sin duplicar'}).json()['id']
        solicitud=uuid4().hex
        contenido=pdf('idempotente')
        for _ in range(2):
            r=c.post(f'/api/lotes/{lote}/archivos',data={'solicitud':solicitud},files={'archivo':('prueba.pdf',contenido,'application/pdf')})
            self.assertEqual(r.status_code,201,r.text)
        self.assertEqual(c.get(f'/api/lotes/{lote}').json()['total_archivos'],1)
        r=c.post(f'/api/lotes/{lote}/archivos',data={'solicitud':solicitud},files={'archivo':('otro.pdf',pdf('otro'),'application/pdf')})
        self.assertEqual(r.status_code,409)
        for siglas,esperado in [('G.M-MDT','Emitido'),('MDT-GM','Emitido'),('MDT/SGODUR','Recibido'),('RRHH.MDT-APURIMAC','Recibido'),('SGATR-MDT-YPF','Recibido'),('MNC-SGDESC-MDT','Recibido'),('MDT/CM','Recibido'),('MDT-CM','Recibido'),('MDT-AL','Recibido')]:
            ficha={'siglas':siglas}; evidencia={}
            identificar_movimiento(ficha,evidencia,[], 'CARTAS EMITIDAS/prueba.pdf')
            self.assertEqual(ficha['movimiento'],esperado,siglas)
        ficha={}; evidencia={}
        identificar_movimiento(ficha,evidencia,['INFORME N° 0971-MNC-SGDESC-MDT.\nREFERENCIA: CARTA N° 492-2026-MDT-GM'], 'informe.pdf')
        self.assertEqual(ficha['movimiento'],'Recibido')

    def test_04c_archivo_directo_numeros_equivalentes(self):
        c=self.clientes['admin']
        ficha={'tipo':'Carta','numero':'000952','anio':2026,'siglas':'G.M-MDT','fecha':'2026-11-27','movimiento':'Emitido','asunto':'MANTENIMIENTO'}
        with patch.dict(os.environ,{'ARCHIVO_AUTOAPROBAR':'1'}), patch('app.leer_pdf',return_value=(ficha,{},['CARTA N° 000952-2026-G.M-MDT'],[])):
            r=c.post('/api/documentos',files={'archivo':('CARTA N° 952-2026-G.M-MDT.pdf',pdf('auto952'),'application/pdf')})
        self.assertEqual(r.status_code,200,r.text)
        doc=r.json()['documento']
        self.assertEqual(doc['estado'],'aprobado')
        self.assertEqual(doc['carpeta'],['2026','Carta','Emitidos'])
        acuerdo={**ficha,'tipo':'Acuerdo','numero':'000953','siglas':'MDT/CM','movimiento':'','fecha':None}
        with patch.dict(os.environ,{'ARCHIVO_AUTOAPROBAR':'1'}), patch('app.leer_pdf',return_value=(acuerdo,{},['ACUERDO DE CONCEJO N° 000953-2026-MDT/CM'],[])):
            r=c.post('/api/documentos',files={'archivo':('ACUERDO DE CONSEJO N° 953-2026-MDT-CM.pdf',pdf('autoacuerdo953'),'application/pdf')})
        self.assertEqual(r.json()['documento']['estado'],'aprobado',r.text)
        self.assertEqual(r.json()['documento']['ficha']['fecha'],None)
        self.assertEqual(r.json()['documento']['carpeta'],['2026','Acuerdo','Recibidos'])
        # Un código realmente distinto no se trata como un cero de formato.
        with patch.dict(os.environ,{'ARCHIVO_AUTOAPROBAR':'1'}), patch('app.leer_pdf',return_value=({**ficha,'numero':'953'}, {}, ['CARTA N° 953-2026-G.M-MDT'], [])):
            r=c.post('/api/documentos',files={'archivo':('CARTA N° 954-2026-G.M-MDT.pdf',pdf('conflicto954'),'application/pdf')})
        self.assertEqual(r.json()['documento']['estado'],'pendiente')

    def test_05_respaldo_y_restauracion_aislada(self):
        archivo=crear_respaldo()
        _, datos=verificar_respaldo(archivo)
        self.assertGreater(len(datos['documentos']),0)
        self.assertEqual(datos['sesiones'],[])
        destino=Path(TEMPORAL.name)/'restaurado'
        r=restaurar(archivo,BASE_RESTAURADA,destino)
        self.assertEqual(r['documentos'],len(datos['documentos']))
        with conexion(nombre=BASE_RESTAURADA) as sql:
            sql.execute('SELECT COUNT(*) n FROM documentos')
            self.assertEqual(sql.fetchone()['n'],len(datos['documentos']))
            sql.execute('SELECT COUNT(*) n FROM sesiones'); self.assertEqual(sql.fetchone()['n'],0)
        with self.assertRaises(ValueError):
            restaurar(archivo,BASE_PRUEBA,Path(TEMPORAL.name)/'peligro')
        with self.assertRaises(ValueError):
            restaurar(archivo,BASE_RESTAURADA,Path(TEMPORAL.name)/'otra')
        self.assertEqual(self.clientes['consulta'].get('/api/gestion/respaldos').status_code,403)
        self.assertEqual(self.clientes['admin'].get('/api/gestion/respaldos/'+archivo.name).status_code,200)

    def test_06_busqueda_salud_y_origen(self):
        r=self.clientes['admin'].get('/api/documentos?pagina=1&limite=1&anio=2024')
        self.assertEqual(r.status_code,200,r.text)
        self.assertLessEqual(len(r.json()['items']),1)
        self.assertEqual(self.clientes['admin'].get('/api/salud').status_code,200)
        self.assertEqual(self.clientes['admin'].post('/api/anios',json={'anio':2027},headers={'Origin':'https://no-autorizado.local'}).status_code,403)
        self.assertEqual(self.clientes['admin'].get('/api/no-existe').status_code,404)
        texto=json.dumps(self.clientes['admin'].get('/api/gestion/auditoria').json())
        self.assertNotIn('ClaveNueva123',texto)
        self.assertNotIn('pbkdf2_sha256',texto)

    def test_06b_orden_numerico_entre_paginas(self):
        import hashlib
        from repositorio_mysql import MySQL
        repo=MySQL()
        for numero in ('10','001-B','2','001','001-A'):
            contenido=pdf('orden-'+numero);clave=hashlib.sha256(contenido).hexdigest()
            repo.crear({'id':clave,'estado':'aprobado','original':numero+'.pdf','nombre':numero+'.pdf','origen':numero+'.pdf',
                'ficha':{'tipo':'Oficio','numero':numero,'anio':2098,'movimiento':'Recibido','asunto':'Prueba de orden'},
                'paginas':[],'evidencia':{},'avisos':[],'creado_por':self.cuentas['admin'],'creado':sistema.ahora(),'aprobado':sistema.ahora(),'carpeta':['2098','Oficio','Recibidos']},contenido)
        numeros=[]
        for pagina in (1,2,3):
            r=self.clientes['admin'].get(f'/api/documentos?pagina={pagina}&limite=2&anio=2098&tipo=Oficio&movimiento=Recibido')
            self.assertEqual(r.status_code,200,r.text)
            self.assertEqual(r.json()['total'],5)
            numeros.extend(d['ficha']['numero'] for d in r.json()['items'])
        self.assertEqual(numeros,['001','001-A','001-B','2','10'])

    def test_07_no_sobrescribir_otra_revision(self):
        doc=self.cargar('versiones'); vieja=copy.deepcopy(doc)
        self.assertTrue(sistema.repo.guardar_pendiente(doc,self.cuentas['admin']))
        self.assertFalse(sistema.repo.guardar_pendiente(vieja,self.cuentas['admin']))
        self.assertEqual(sincronizar_existentes(sistema.repo),0)

    def test_08_cabecera_y_anexos(self):
        principal='CARTA N° 031-2024-G.M-MDT\nSEÑORA:\nCPC. EVELIA MORA SIERRA\nASUNTO: REMITIR CERTIFICACIÓN DE CRÉDITO PRESUPUESTAL\nREF.: INFORME N° 007-2024-MDT/SG\nAtentamente'
        ficha, evidencia=sugerir([principal,'INFORME N° 007-2024-MDT/SG\nASUNTO: OTRO ASUNTO'])
        identificar_movimiento(ficha,evidencia,[principal],'carta.pdf')
        self.assertEqual(ficha.get('tipo'),'Carta',ficha)
        self.assertEqual(ficha.get('numero'),'031',ficha)
        self.assertEqual(ficha.get('movimiento'),'Emitido',ficha)
        self.assertIn('REMITIR',ficha.get('asunto','').upper())

    def test_09_renombrar_permisos_descarga_y_codigo(self):
        doc=self.cargar('renombrar')
        c=self.clientes['admin']
        ruta='/api/documentos/'+doc['id']
        original=c.get(ruta+'/pdf').content
        cambio={'nombre':'Carta revisada de Gerencia','version':doc['version']}
        self.assertEqual(self.clientes['consulta'].patch(ruta+'/nombre',json=cambio).status_code,404)
        r=c.patch(ruta+'/nombre',json=cambio)
        self.assertEqual(r.status_code,200,r.text)
        doc=r.json(); self.assertEqual(doc['nombre'],'Carta revisada de Gerencia.pdf')
        with patch('app.leer_pdf',side_effect=lectura):
            r=c.post(ruta+'/sugerir?releer=true')
        self.assertEqual(r.status_code,200,r.text)
        doc=r.json();self.assertEqual(doc['nombre'],'Carta revisada de Gerencia.pdf')
        r=self.aprobar(doc,numero='045')
        self.assertEqual(r.status_code,200,r.text)
        doc=r.json(); self.assertEqual(doc['nombre'],'Carta revisada de Gerencia.pdf')
        self.assertEqual(c.get(ruta+'/pdf').content,original)
        self.assertIn('Carta%20revisada',c.get(ruta+'/pdf').headers['content-disposition'])
        self.assertEqual(c.patch(ruta+'/nombre',json=cambio).status_code,409)
        self.assertEqual(c.patch(ruta+'/nombre',json={'nombre':'../fuera.pdf','version':doc['version']}).status_code,422)
        r=c.patch(ruta+'/nombre',json={'nombre':'CARTA N° 045-2024-G.M-MDT.pdf','version':doc['version']})
        self.assertEqual(r.status_code,200,r.text)
        self.assertEqual(r.json()['nombre'],'CARTA N° 045-2024-G.M-MDT.pdf')
        self.assertEqual(c.patch(ruta+'/nombre',json={'nombre':'','version':r.json()['version']}).status_code,409)
        historia=c.get(ruta+'/historial').json()
        self.assertEqual(historia[0]['datos_anteriores']['nombre_archivo'],'Carta revisada de Gerencia.pdf')
        otro=self.cargar('duplicado-codigo')
        self.assertEqual(self.aprobar(otro,numero='045',nombre_documento='Otro nombre.pdf').status_code,409)
        for peligroso in ('CON.pdf','A:B.pdf','ruta/archivo.pdf','nombre?.pdf'):
            with self.assertRaises(ValueError): validar_nombre(peligroso)

    @unittest.skipUnless(tesseract_ejecutable(), 'Tesseract no está instalado')
    def test_10_ocr_real_pdf_solo_imagen(self):
        from PIL import Image, ImageDraw, ImageFont
        from pypdf import PdfReader
        imagen=Image.new('RGB',(1654,2339),'white')
        dibujo=ImageDraw.Draw(imagen)
        fuente=ImageFont.truetype('C:/Windows/Fonts/arial.ttf',32)
        lineas=[(100,'MUNICIPALIDAD DISTRITAL DE TAMBURCO'),
                (170,'Tamburco, 31 de enero del 2024'),
                (260,'CARTA N° 027-2024-G.M-MDT'),
                (370,'SEÑORA:'),(420,'CPC. EVELIA MORA SIERRA'),
                (520,'ASUNTO: REMITIR CERTIFICACION DE CREDITO'),
                (570,'PRESUPUESTAL'),(650,'REF.: INFORME N° 007-2024-MDT/SG'),
                (770,'Por medio del presente me dirijo a usted.'),(1200,'Atentamente')]
        for y,texto in lineas:dibujo.text((120,y),texto,font=fuente,fill='black')
        salida=io.BytesIO();imagen.save(salida,format='PDF',resolution=150)
        contenido=salida.getvalue()
        self.assertFalse(PdfReader(io.BytesIO(contenido)).pages[0].extract_text().strip())
        ficha,evidencia,paginas,avisos=leer_pdf(contenido)
        completar_desde_archivo(ficha,evidencia,'escaneo.pdf','escaneo.pdf',paginas)
        self.assertEqual(ficha.get('tipo'),'Carta',(ficha,avisos))
        self.assertEqual(ficha.get('numero'),'027',(ficha,avisos))
        self.assertEqual(ficha.get('anio'),2024,(ficha,avisos))
        self.assertEqual(ficha.get('movimiento'),'Emitido',(ficha,avisos))
        self.assertIn('REMITIR',ficha.get('asunto','').upper())
        self.assertEqual(evidencia['numero']['pagina'],1)

    def test_11_titulo_literal_pdf_y_revision_antigua(self):
        from pypdf import PdfReader
        from pypdf.generic import DictionaryObject, NameObject, DecodedStreamObject
        escritor=PdfWriter(); pagina=escritor.add_blank_page(width=600,height=800)
        fuente=DictionaryObject({NameObject('/Type'):NameObject('/Font'),NameObject('/Subtype'):NameObject('/Type1'),NameObject('/BaseFont'):NameObject('/Helvetica')})
        pagina[NameObject('/Resources')]=DictionaryObject({NameObject('/Font'):DictionaryObject({NameObject('/F1'):escritor._add_object(fuente)})})
        titulo='Can a Natural Image-Based Foundation Model Outperform a Retina-Specific Model?'
        stream=DecodedStreamObject();stream.set_data(b'BT /F1 20 Tf 40 690 Td (Can a Natural Image-Based Foundation Model) Tj 0 -26 Td (Outperform a Retina-Specific Model?) Tj ET\n'+b'\n'.join(f'BT /F1 10 Tf 40 {590-i*20} Td (Research methods and results of the study.) Tj ET'.encode() for i in range(20)))
        pagina[NameObject('/Contents')]=escritor._add_object(stream)
        salida=io.BytesIO();escritor.write(salida)
        prueba=desde_pdf(PdfReader(io.BytesIO(salida.getvalue())).pages[0])
        self.assertEqual(prueba['linea'],titulo)
        evidencia={'titulo_documento':prueba}
        nombre=sugerencia_nombre({'ficha':{},'evidencia':evidencia})
        self.assertEqual(nombre['titulo'],titulo)
        self.assertTrue(nombre['nombre'].endswith('Model.pdf'))
        self.assertEqual(nombre['faltantes'],[])
        c=self.clientes['admin']
        with patch('app.leer_pdf',return_value=({}, {}, ['Texto indexado anteriormente sin código municipal'], [])):
            r=c.post('/api/documentos',files={'archivo':('1-s2.0-main.pdf',salida.getvalue(),'application/pdf')})
        self.assertEqual(r.status_code,200,r.text)
        doc=r.json()['documento']
        with patch('app.leer_pdf',return_value=({},evidencia,['Texto del artículo'],[])):
            r=c.post('/api/documentos/'+doc['id']+'/sugerir')
        self.assertEqual(r.status_code,200,r.text)
        self.assertEqual(r.json()['sugerencia_nombre']['titulo'],titulo)

    @unittest.skipUnless(tesseract_ejecutable(), 'Tesseract no está instalado')
    def test_12_titulo_ocr_de_articulo_sin_codigo(self):
        from PIL import Image,ImageDraw,ImageFont
        imagen=Image.new('RGB',(1654,2339),'white'); dibujo=ImageDraw.Draw(imagen)
        grande=ImageFont.truetype('C:/Windows/Fonts/arialbd.ttf',46)
        chica=ImageFont.truetype('C:/Windows/Fonts/arial.ttf',24)
        dibujo.text((100,60),'Journal of Research',font=chica,fill='black')
        dibujo.text((100,180),'Can a Natural Image-Based Foundation Model',font=grande,fill='black')
        dibujo.text((100,240),'Outperform a Retina-Specific Model?',font=grande,fill='black')
        for i in range(30):
            dibujo.text((100,450+i*45),'Research methods and results of the study.',font=chica,fill='black')
        salida=io.BytesIO();imagen.save(salida,format='PDF',resolution=150)
        ficha,evidencia,_,avisos=leer_pdf(salida.getvalue())
        resultado=sugerencia_nombre({'ficha':ficha,'evidencia':evidencia})
        self.assertIn('Natural Image-Based Foundation Model',resultado['titulo'],(resultado,avisos))
        self.assertIn('Retina-Specific Model',resultado['titulo'])
        self.assertEqual(resultado['metodo'],'ocr_y_disposicion')
        self.assertIsNone(elegir_titulo([{'texto':'Texto uniforme sin titulo destacado','x':10,'y':100,'tamano':12}],800))

    def test_13_ia_cola_evidencias_y_permisos(self):
        doc=self.cargar('ia');c=self.clientes['admin'];ruta='/api/ia/documentos/'+doc['id']
        self.assertEqual(self.clientes['consulta'].get(ruta).status_code,404)
        self.assertEqual(c.post(ruta).status_code,202)
        # Ejecutar solo el trabajo de este documento; otros fueron creados por cargas anteriores.
        with conexion() as sql:
            sql.execute("UPDATE analisis_ia SET estado='fallido' WHERE documento_id<>%s",(doc['id'],))
        generado=ia.Analisis(campos=[ia.Campo(campo='numero',valor='019',pagina=1,cita='CARTA N° 019-2024-G.M-MDT'),
                                      ia.Campo(campo='remitente',valor='Nombre inventado',pagina=1,cita='Esta cita no existe en el archivo'),
                                      ia.Campo(campo='anio',valor='2026',pagina=2,cita='ASUNTO: RESPUESTA A LO SOLICITADO')],
                            resumen=[ia.Afirmacion(texto='Respuesta a una solicitud.',documento_id=doc['id'],pagina=1,cita='ASUNTO: RESPUESTA A LO SOLICITADO')],observaciones=[])
        with patch('ia.generar',return_value=generado),patch('ia.imagen_primera',return_value='imagen'):
            ia.procesar_uno()
        r=c.get(ruta)
        self.assertEqual(r.status_code,200,r.text)
        self.assertEqual(r.json()['estado'],'completado',r.text)
        self.assertEqual(len(r.json()['resultado']['campos']),1)
        self.assertEqual(r.json()['resultado']['descartados_sin_evidencia'],2)
        self.assertEqual(sistema.repo.get(doc['id'])['ficha'],doc['ficha'])
        with patch('ia.generar',return_value=ia.Contestacion(afirmaciones=[ia.Afirmacion(texto='Afirmación inventada.',documento_id=doc['id'],pagina=999,cita='Una cita que no existe.')])):
            r=c.post(ruta+'/preguntar',json={'pregunta':'¿Cuál es el propósito?'})
        self.assertEqual(r.status_code,200,r.text)
        self.assertEqual(r.json()['afirmaciones'],[])
        self.assertFalse(ia.cita_valida('Texto inventado',1,{1:'Texto real del documento'}))

    def test_14_ia_fuentes_y_proveedor_local(self):
        doc={'id':'a'*64,'original':'Fuente.pdf','paginas':['primera','segunda'],'_paginas_elegidas':{7:'La solicitud corresponde al mantenimiento de impresoras.'}}
        self.assertEqual(list(ia.contextos(doc)),[7])
        contestacion=ia.Contestacion(afirmaciones=[ia.Afirmacion(texto='Se solicita mantenimiento de impresoras.',documento_id=doc['id'],pagina=7,cita='P07-F001')])
        with patch('ia.generar',return_value=contestacion):
            r=ia.responder('¿Qué solicita?',[doc])
        self.assertEqual(r['afirmaciones'][0]['pagina'],7)
        with patch.dict(os.environ,{'IA_URL':'https://servicio-externo.invalid'}):
            with self.assertRaises(HTTPException):ia.peticion('/api/tags')

    def test_15_ia_revocacion_y_fuentes_del_archivo(self):
        doc=self.cargar('ia-revocada','registro')
        with conexion() as sql:
            sql.execute("UPDATE analisis_ia SET estado='fallido' WHERE documento_id<>%s",(doc['id'],))
            sql.execute('UPDATE usuarios SET activo=0 WHERE id=%s',(self.cuentas['registro'],))
        try:
            with patch('ia.generar') as generar:
                ia.procesar_uno();generar.assert_not_called()
            r=self.clientes['admin'].get('/api/ia/documentos/'+doc['id'])
            self.assertEqual(r.json()['estado'],'fallido')
        finally:
            with conexion() as sql:sql.execute('UPDATE usuarios SET activo=1 WHERE id=%s',(self.cuentas['registro'],))
        fuente={'id':'b'*64,'original':'Mantenimiento.pdf','ficha':{},'paginas':['Introducción sin relación. '*250]*6+['Se solicita mantenimiento de impresoras.']}
        respuesta=ia.Contestacion(afirmaciones=[ia.Afirmacion(texto='Se solicita mantenimiento de impresoras.',documento_id='D1',pagina=7,cita='Se solicita mantenimiento de impresoras.')])
        with patch('ia._repo') as repo,patch('ia.generar',side_effect=[ia.PlanBusqueda(terminos=['mantenimiento','impresoras']),respuesta]):
            repo.listar.return_value=iter([fuente])
            r=self.clientes['admin'].post('/api/ia/preguntar',json={'pregunta':'¿Qué se solicita sobre impresoras?'})
            repo.listar.assert_called_once_with('aprobado',True)
        self.assertEqual(r.status_code,200,r.text)
        self.assertEqual(r.json()['afirmaciones'][0]['documento_id'],fuente['id'])
        self.assertEqual(r.json()['afirmaciones'][0]['pagina'],7)
        with TestClient(sistema.app) as anonimo:
            self.assertEqual(anonimo.get('/api/ia/estado').status_code,401)

    @classmethod
    def tearDownClass(cls):
        for cliente in cls.clientes.values(): cliente.close()


if __name__ == '__main__':
    try:
        resultado=unittest.main(exit=False,verbosity=2).result
    finally:
        # Solo se eliminan bases creadas en ESTA ejecución y con prefijo de pruebas.
        with conexion(base=False) as sql:
            for nombre in (BASE_RESTAURADA,BASE_PRUEBA):
                assert nombre.startswith('archivo_test_') and len(nombre)<64
                sql.execute(f'DROP DATABASE IF EXISTS `{nombre}`')
        TEMPORAL.cleanup()
    raise SystemExit(0 if resultado.wasSuccessful() else 1)
