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

# Los navegadores envían Origin en cada escritura; el backend rechaza las que no lo traen.
ORIGEN = {'Origin': 'http://127.0.0.1:5173'}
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
            cliente = TestClient(sistema.app, headers=ORIGEN)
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
        with TestClient(sistema.app, headers=ORIGEN) as anonimo:
            # El registro antiguo se eliminó: las cuentas solo se crean desde Administración.
            self.assertEqual(anonimo.post('/api/auth/registrar', json={'nombre':'No autorizado','correo':'no@prueba.local','clave':'ClaveDePrueba123'}).status_code,405)
            # Escritura sin Origin ni Referer (script o curl): rechazada.
            self.assertEqual(TestClient(sistema.app).post('/api/auth/ingresar', json={'correo':'admin@prueba.local','clave':'x'}).status_code,403)
        for rol in ('consulta','registro','revisor'):
            self.assertEqual(self.clientes[rol].post('/api/gestion/usuarios',json={'nombre':'No autorizado','correo':'no@prueba.local','clave':'ClaveDePrueba123'}).status_code,403)
            self.assertEqual(self.clientes[rol].get('/api/gestion/auditoria').status_code,403)
        r = self.clientes['admin'].post('/api/gestion/usuarios',json={'nombre':'Trabajador','correo':'trabajador@prueba.local','clave':'ClaveDePrueba123','rol':'consulta'})
        self.assertEqual(r.status_code,201,r.text)
        uid = r.json()['id']
        empleado = TestClient(sistema.app, headers=ORIGEN)
        self.assertEqual(empleado.post('/api/auth/ingresar',json={'correo':'trabajador@prueba.local','clave':'ClaveDePrueba123'}).status_code,200)
        r = self.clientes['admin'].patch('/api/gestion/usuarios/'+uid,json={'nombre':'Trabajador Editado','correo':'editado@prueba.local','rol':'consulta','activo':False})
        self.assertEqual(r.status_code,200,r.text)
        self.assertEqual(empleado.get('/api/auth/usuario').status_code,401)
        self.assertEqual(empleado.post('/api/auth/ingresar',json={'correo':'editado@prueba.local','clave':'ClaveDePrueba123'}).status_code,401)
        eventos = self.clientes['admin'].get('/api/gestion/auditoria?usuario_id='+self.cuentas['admin']).json()['items']
        self.assertTrue(any(e['accion']=='editar_usuario' and e['entidad_id']==uid for e in eventos))
        self.assertNotIn('ClaveDePrueba123',str(eventos))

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

    def test_03e_ubicacion_fisica_en_bloque(self):
        c=self.clientes['admin']
        for numero in ('701','702','703'):
            doc=self.cargar('ubica-'+numero)
            self.assertEqual(self.aprobar(doc,numero=numero).status_code,200)
        base={'anio':2024,'tipo':'Carta','numero_desde':701,'numero_hasta':702,'ubicacion':'Estante 2, Caja 5'}
        self.assertEqual(self.clientes['consulta'].post('/api/operaciones/ubicacion',json=base).status_code,403)
        self.assertEqual(c.post('/api/operaciones/ubicacion',json={'ubicacion':'Estante 1'}).status_code,422)
        self.assertEqual(c.post('/api/operaciones/ubicacion',json={**base,'numero_desde':9,'numero_hasta':1}).status_code,422)
        # Vista previa: no cambia nada.
        r=c.post('/api/operaciones/ubicacion',json=base);self.assertEqual(r.status_code,200,r.text)
        self.assertEqual((r.json()['coinciden'],r.json()['cambiaran']),(2,2))
        r=c.post('/api/operaciones/ubicacion',json={**base,'aplicar':True});self.assertEqual(r.json()['guardados'],2,r.text)
        # Las que ya tienen otra ubicación no se reemplazan salvo que se pida.
        r=c.post('/api/operaciones/ubicacion',json={**base,'numero_hasta':703,'ubicacion':'Estante 3','aplicar':True})
        self.assertEqual((r.json()['guardados'],r.json()['ya_tenian_otra']),(1,2))
        r=c.post('/api/operaciones/ubicacion',json={**base,'ubicacion':'Estante 3','solo_vacias':False,'aplicar':True})
        self.assertEqual(r.json()['guardados'],2)
        with conexion() as sql:
            sql.execute("SELECT numero,JSON_UNQUOTE(JSON_EXTRACT(datos,'$.ficha.ubicacion_fisica')) u FROM documentos WHERE anio=2024 AND numero IN ('701','702','703') ORDER BY numero")
            self.assertEqual([(f['numero'],f['u']) for f in sql.fetchall()],[('701','Estante 3'),('702','Estante 3'),('703','Estante 3')])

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
        # Código modificado después de arrancar: la pantalla avisa que hay que reiniciar el servidor.
        self.assertFalse(self.clientes['admin'].get('/api/sesion').json()['reinicio_pendiente'])
        with patch.object(sistema,'huella_codigo',return_value=sistema.HUELLA_AL_ARRANCAR+60):
            self.assertTrue(self.clientes['admin'].get('/api/sesion').json()['reinicio_pendiente'])

    def test_03d_anio_con_digito_doblado_y_anio_minimo(self):
        # «013- 20123»: el OCR dobló un dígito. No es 2012; vale el año del nombre del archivo.
        pagina = 'CARTA MÚLTIPLE N? 013- 20123 - MOT/GM. PEA\nMUNICIPALIDAD DISTRITAL DE TAMBURCO\nFECHA :Tamburco, 01 de junio del 2023\n'
        ficha, evidencia = sugerir([pagina])
        self.assertNotEqual(ficha.get('anio'), 2012)
        ficha, evidencia = completar_desde_archivo(ficha, evidencia, 'CARTA MULTIPLE Nª 013-2023-GM-MDT.pdf', 'CARTA MULTIPLE Nª 013-2023-GM-MDT.pdf')
        self.assertEqual((ficha['numero'], ficha['anio']), ('013', 2023))
        # Un año anterior al archivo (2023) no se puede guardar.
        doc = self.cargar('anio-2012')
        r = self.aprobar(doc, anio=2012, fecha='2012-06-01', numero='4321')
        self.assertEqual(r.status_code, 422, r.text)
        self.assertIn('2023', r.text)
        self.assertEqual(self.clientes['admin'].get('/api/sesion').json()['anio_minimo'], 2023)

    def test_03f_contratos_certificados_y_pedidos(self):
        # Contrato: el título manda; la Resolución de Alcaldía citada al delegar firma no es el código.
        contrato = ('CONTRATO DE BIENES N?*01- 2023-GM-MDT.\n\nConste por el presente documento, la contratación de ADQUISICIÓN DE\n'
                    'CONCRETO PREMEZCLADO, que celebra de una parte la MUNICIPALIDAD DISTRITAL DE TAMBURCO, quien delega la\n'
                    'facultad al C.P.C.C. FIDENCIO CHOQUE DURAND, en su calidad de Gerente Municipal, mediante\n'
                    'Resolución de Alcaldía N*002-2023-MDT/AL, quien en adelante se le\n'
                    'denominara “LA ENTIDAD”, y de otra parte; GRUPO MURILLO E./.R.LTDA, “ss con RUC N* 20526944934\n'
                    'partes lo firman por duplicado en señal de conformidad en la ciudad de Tamburco\nal 05 de Mayo del 2023.\n')
        ficha, ev = sugerir([contrato])
        completar_desde_archivo(ficha, ev, 'CONTRATO DE BIENES N° 01-2023-GM-MDT.pdf', 'CONTRATOS/BIENES/CONTRATO DE BIENES N° 01-2023-GM-MDT.pdf', [contrato])
        self.assertEqual((ficha['tipo'], ficha['numero'], ficha['siglas']), ('Contrato', '01', 'GM-MDT'))
        self.assertEqual(ficha['destinatario'], 'GRUPO MURILLO E.I.R.LTDA')
        self.assertEqual(ficha['fecha'], '2023-05-05')
        self.assertTrue(ficha['asunto'].startswith('ADQUISICIÓN DE CONCRETO'))
        # Certificado domiciliario en una carpeta mal escrita; el informe policial citado no es el código.
        cert = ('INFORME N*51-2023-HAH/PM/MDT, POLICÍA MUNICIPAL DE LA\nCERTIFICADO DOMICILIARIO\n'
                'GERENCIA MUNICIPAL DE LA MUNICIPALIDAD DISTRITAL DE TAMBURCO QUE SUSCRIBE CERTIFICA QUE:\n'
                'ELSR. HILTON ROMÁN SÁNCHEZ IDENTIFICADO CON DNI N* 41986221, TIENE SU\n'
                'DOMICILIO LEGAL EN LA URB. NUEVA RIOJA LOTE 33 DEL DISTRITO DE TAMBURCO\nTAMBURCO, 22 DE DICIEMBRE DEL 2023\n')
        ficha, ev = sugerir([cert])
        completar_desde_archivo(ficha, ev, 'CERTIFICADO DOMICILIARIO N° 64.pdf', 'CERTIFICADO DOMICILIAIO EMITIDO/CERTIFICADO DOMICILIARIO N° 64.pdf', [cert])
        self.assertEqual((ficha['tipo'], ficha['numero'], ficha['anio']), ('Certificado domiciliario', '64', 2023))
        self.assertFalse(ficha.get('siglas'))
        self.assertEqual(ficha['remitente'], 'Gerencia Municipal - Municipalidad Distrital de Tamburco')
        self.assertEqual(ficha['destinatario'], 'HILTON ROMÁN SÁNCHEZ')
        self.assertIn('LA URB. NUEVA RIOJA LOTE 33', ficha['asunto'])
        # Pedido del SIGA sin número en el título y con la primera letra cortada.
        pedido = ('istema Integrado de Gestión Administrativa\r\n\u00f3dulo de Logística\r\nPEDIDO DE SERVICIO N?\r\n'
                  'Dirección Solicitante: GERENCIA MUNICIPAL RECIBIDO\r\nFecha : 30/03/2023\r\nMotivo\r\n\r\n'
                  '+ SERVICIOS DE UN ASISTENTE ADMINISTRATIVO PARA ALCALDIA\r\n')
        ficha, ev = sugerir([pedido])
        completar_desde_archivo(ficha, ev, 'PEDIDO DE SERVICIO N° 000282.pdf', 'PEDIDOS DE SERVICIOS/PEDIDO DE SERVICIO N° 000282.pdf', [pedido])
        self.assertEqual((ficha['numero'], ficha['anio'], ficha['fecha']), ('0282', 2023, '2023-03-30'))
        self.assertEqual(ficha['asunto'], 'Pedido de servicio N° 282: SERVICIOS DE UN ASISTENTE ADMINISTRATIVO PARA ALCALDIA')
        self.assertEqual(ficha['remitente'], 'Gerencia Municipal - Municipalidad Distrital de Tamburco')
        self.assertEqual(ficha['destinatario'], 'Unidad de Logística - Municipalidad Distrital de Tamburco')
        self.assertEqual(ficha['movimiento'], 'Emitido')
        # «07 de diciembre del 20123»: el año de la fecha es el del código.
        conf = 'CONFORMIDAD DE SERVICIOS N* 096-2023-MDT/GM\nTamburco, 07 de diciembre del 20123.\nPARA + LIC. ROGER ARCOS BAUTISTA\n'
        ficha, ev = sugerir([conf])
        completar_desde_archivo(ficha, ev, 'CONFORMIDAD DE SERVICIO N° 096-2023-MDT-GM.pdf', 'CONFORMIDAD DE SERVICIOS/CONFORMIDAD DE SERVICIO N° 096-2023-MDT-GM.pdf', [conf])
        self.assertEqual(ficha['fecha'], '2023-12-07')
        self.assertIn('ROGER ARCOS BAUTISTA', ficha['destinatario'])

    def test_03g_terminos_de_referencia_y_lema(self):
        from titulos import elegir_titulo
        # El lema del año, aunque sea la línea más grande, no es el título del documento.
        lineas = [{'texto': '"Año de la Unidad, la Paz Y el Desarrollo"', 'x': 10, 'y': 100, 'tamano': 40},
                  {'texto': 'texto del cuerpo del documento aquí', 'x': 10, 'y': 900, 'tamano': 20}]
        self.assertIsNone(elegir_titulo(lineas, 3000))
        tdr = ('Gestión 2023- 2026\n“Año de la Unidad. la Paz Y el Desarrollo"\nTÉRMINOS DE REFERENCIA POR SERVICIOS DE TERCEROS\n'
               'Órgano o Unidad Orgánica que | SUB GERENCIA DE OBRA Y DESARROLLO URBANO RURAL\nRequiere\n'
               'Correlativo de meta 060-2023\nContratación de los servicios de un SUPERVISOR de actividades:\n'
               'e “LIMPIEZA Y MANTENIMIENTO DE LA FAJA MARGINAL DEL RIO”\n')
        ficha, ev = sugerir([tdr])
        ev['titulo_documento'] = {'linea': '“Año de la Unidad. la Paz Y el Desarrollo"'}
        completar_desde_archivo(ficha, ev, 'TERMINO DE REFERENICA 01.pdf', 'CONTRATOS/LOCACION SERVICIOS/TERMINO DE REFERENICA 01.pdf', [tdr])
        self.assertEqual((ficha['tipo'], ficha['numero'], ficha['anio'], ficha['movimiento']), ('Término de referencia', '060', 2023, 'Recibido'))
        self.assertTrue(ev['numero']['requiere_revision'])
        self.assertNotIn('titulo_documento', ev)
        self.assertEqual(ficha['asunto'], 'Términos de referencia para la contratación de SUPERVISOR: LIMPIEZA Y MANTENIMIENTO DE LA FAJA MARGINAL DEL RIO')
        self.assertTrue(ficha['remitente'].startswith('Sub Gerencia de Obra'))
        # Sin fecha escrita: la ficha lo explica en lugar de dejar el campo sin motivo.
        self.assertNotIn('fecha', ficha)
        self.assertTrue(ev['fecha']['no_identificado'])
        self.assertIn('no tiene fecha escrita', ev['fecha']['linea'])
        # El tiempo de lectura crece con las páginas (un TDR de 14 páginas quedaba leído hasta la 6.ª).
        import lectura
        self.assertGreaterEqual(lectura.MAX_SEGUNDOS_LECTURA + lectura.SEGUNDOS_POR_PAGINA * 13, 14 * 9)

    def test_03h_fechas_con_letras_y_firma_con_sello(self):
        import re
        from lectura import FECHA_FIRMA, _plano
        # Letra condensada: «Z4 de julio del ZUZa» es 24/07 del año del código (último dígito ilegible).
        conf = 'CONFORMIDAD DE SERVICIOS N* 046-2073-MDT/EM\nTamburco, Z4 de julio del ZUZa.\nPARA : CPC. FIDENCIO CHOQUE DURAND\n'
        ficha, ev = sugerir([conf])
        completar_desde_archivo(ficha, ev, 'CONFORMIDAD DE SERVICIO N° 046-2023-MDT-GM.pdf', 'CONFORMIDAD DE SERVICIOS/CONFORMIDAD DE SERVICIO N° 046-2023-MDT-GM.pdf', [conf])
        self.assertEqual(ficha['fecha'], '2023-07-24')
        self.assertTrue(ev['fecha']['requiere_revision'])
        # Un año legible distinto del código no se cambia («Z0Z4» es 2024, no 2023).
        otra = conf.replace('ZUZa', 'Z0Z4')
        ficha, ev = sugerir([otra])
        completar_desde_archivo(ficha, ev, 'CONFORMIDAD DE SERVICIO N° 046-2023-MDT-GM.pdf', 'CONFORMIDAD DE SERVICIOS/CONFORMIDAD DE SERVICIO N° 046-2023-MDT-GM.pdf', [otra])
        self.assertNotEqual(ficha.get('fecha'), '2023-07-24')
        # Sello sobre la línea de firma del contrato.
        linea = _plano('Se suscribe el presente documento en señal de conformidad, en dos (03) ejemplares, a los 7 S mnprafio |\ndías del mes de junio del año 2023.')
        self.assertEqual(re.search(FECHA_FIRMA, linea, re.I).groups(), ('7', 'junio', '2023'))

    def test_03e_codigo_del_acuerdo_y_no_del_informe_citado(self):
        # El OCR partió «0114» y leyó el «°» como comillas; el cuerpo cita un Informe al inicio de línea.
        pagina = ('Gestión 2023- 2026\nACUERDO DE CONCEJO N“01 14-2023-MDT/CM.\nTamburco, 17 de noviembre de 2023.\n'
                  'POR CUANTO EL ALCALDE DE LA MUNICIPALIDAD DISTRITAL DE TAMBURCO\nVISTO:\n'
                  'Que, en la Estación de Orden del Día, el Alcalde hace referencia el\n'
                  'Informe N*856-2023-MNC-SGDESC-MDT de fecha 09 de noviembre del 2023,\n')
        ficha, _ = sugerir([pagina])
        self.assertEqual((ficha['tipo'], ficha['numero'], ficha['anio']), ('Acuerdo', '0114', 2023))
        # Sin encabezado legible, un documento citado en el cuerpo tampoco se toma como código.
        ficha, _ = sugerir([pagina.replace('ACUERDO DE CONCEJO N“01 14-2023-MDT/CM.', 'ACUERDO DE CONCEJO ilegible')])
        self.assertNotEqual(ficha.get('numero'), '856')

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
        for variante in ('normal','borroso','girado','invertido'):
            with self.subTest(variante=variante):
                ficha,_,_,_=leer_pdf(escaneado(variante))
                self.assertEqual(ficha.get('tipo'),'Carta')
                self.assertEqual(ficha.get('numero'),'987')
                self.assertEqual(ficha.get('anio'),2026)
                self.assertEqual(ficha.get('asunto'),'SOLICITUD DE MANTENIMIENTO DE IMPRESORAS')

    @unittest.skipUnless(tesseract_ejecutable(), 'Tesseract no está instalado')
    def test_16b_dia_tapado_por_sello(self):
        import pypdfium2
        from PIL import Image, ImageDraw
        from fixture_escaneado import escaneado
        from lectura import fecha_por_zona
        # El borde de un sello atraviesa el día de la fecha.
        pagina=pypdfium2.PdfDocument(escaneado('normal'))[0].render(scale=150/72).to_pil()
        d=ImageDraw.Draw(pagina); d.line((330,513,700,520),fill='black',width=4)
        import io; salida=io.BytesIO(); pagina.save(salida,format='PDF',resolution=150)
        documento=pypdfium2.PdfDocument(salida.getvalue())
        self.assertEqual(fecha_por_zona(documento,0,tesseract_ejecutable())[0],'2026-11-27')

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

    def test_04a_cola_lee_varios_pdf_a_la_vez(self):
        import threading, time
        c = self.clientes['admin']
        lote = c.post('/api/lotes', json={'nombre': 'Carga en paralelo'}).json()['id']
        for i in range(3):
            c.post(f'/api/lotes/{lote}/archivos', files={'archivo': (f'p{i}.pdf', pdf(f'paralelo{i}'), 'application/pdf')})
        c.post(f'/api/lotes/{lote}/iniciar')
        leidos, activos, maximo = [], [0], [0]
        candado = threading.Lock()
        def lectura_lenta(contenido):
            with candado:
                activos[0] += 1; maximo[0] = max(maximo[0], activos[0]); leidos.append(contenido)
            time.sleep(1)
            with candado:
                activos[0] -= 1
            ficha, evidencia, paginas, avisos = lectura(contenido)
            # Mismo código en los tres: uno se archiva y los otros quedan pendientes, sin fallar.
            return {**ficha, 'numero': '97531'}, evidencia, paginas, avisos
        # La prueba mide el paralelismo de la cola: la IA local (relectura del código) queda fuera.
        with patch('app.leer_pdf', side_effect=lectura_lenta), patch.dict(os.environ, {'ARCHIVO_AUTOAPROBAR': '1'}), \
                patch('ia.transcribir_codigo', side_effect=RuntimeError('IA apagada en la prueba')):
            hilos = [threading.Thread(target=procesar_uno, args=(sistema.cargar,)) for _ in range(3)]
            inicio = time.monotonic()
            for h in hilos: h.start()
            for h in hilos: h.join()
        self.assertEqual(len(leidos), 3)                 # ningún PDF se leyó dos veces
        self.assertEqual(maximo[0], 3)                   # los tres a la vez
        self.assertLess(time.monotonic() - inicio, 2.8)
        detalle = c.get(f'/api/lotes/{lote}').json()
        self.assertEqual((detalle['estado'], detalle['procesados'], detalle['fallidos']), ('completado', 3, 0), detalle)
        estados = [c.get('/api/documentos/' + a['documento_id']).json()['estado'] for a in detalle['archivos']]
        self.assertEqual(sorted(estados), ['aprobado', 'pendiente', 'pendiente'])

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
        ficha={'tipo':'Carta','numero':'000952','anio':2026,'siglas':'G.M-MDT','fecha':'2026-11-27','movimiento':'Emitido','asunto':'MANTENIMIENTO','destinatario':'CPC. PERSONA DE PRUEBA'}
        with patch.dict(os.environ,{'ARCHIVO_AUTOAPROBAR':'1'}), patch('app.leer_pdf',return_value=(ficha,{},['CARTA N° 000952-2026-G.M-MDT'],[])):
            r=c.post('/api/documentos',files={'archivo':('CARTA N° 952-2026-G.M-MDT.pdf',pdf('auto952'),'application/pdf')})
        self.assertEqual(r.status_code,200,r.text)
        doc=r.json()['documento']
        self.assertEqual(doc['estado'],'aprobado')
        self.assertEqual(doc['carpeta'],['2026','Carta','Emitidos'])
        acuerdo={**ficha,'tipo':'Acuerdo','numero':'000953','siglas':'MDT/CM','movimiento':'','fecha':None}
        with patch.dict(os.environ,{'ARCHIVO_AUTOAPROBAR':'1'}), patch('app.leer_pdf',return_value=(acuerdo,{},['ACUERDO DE CONCEJO N° 000953-2026-MDT/CM'],[])):
            r=c.post('/api/documentos',files={'archivo':('ACUERDO DE CONSEJO N° 953-2026-MDT-CM.pdf',pdf('autoacuerdo953'),'application/pdf')})
        # Sin fecha legible no se archiva solo: queda para que alguien la busque en el PDF.
        self.assertEqual(r.json()['documento']['estado'],'pendiente',r.text)
        self.assertIn('la fecha',r.json()['documento']['motivo_revision'])
        con_fecha={**acuerdo,'numero':'000955','fecha':'2026-11-20'}
        with patch.dict(os.environ,{'ARCHIVO_AUTOAPROBAR':'1'}), patch('app.leer_pdf',return_value=(con_fecha,{},['ACUERDO DE CONCEJO N° 000955-2026-MDT/CM'],[])):
            r=c.post('/api/documentos',files={'archivo':('ACUERDO DE CONSEJO N° 955-2026-MDT-CM.pdf',pdf('autoacuerdo955'),'application/pdf')})
        self.assertEqual(r.json()['documento']['estado'],'aprobado',r.text)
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
        self.assertEqual(self.clientes['admin'].post('/api/documentos/aprobar-completas',json={},headers={'Origin':'https://no-autorizado.local'}).status_code,403)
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

    def test_06c_filtro_por_fecha_del_documento(self):
        import hashlib
        from repositorio_mysql import MySQL
        repo=MySQL()
        for numero,fecha in (('901','2097-03-05'),('902','2097-03-31'),('903','2097-04-01'),('904',None)):
            contenido=pdf('fecha-'+numero);clave=hashlib.sha256(contenido).hexdigest()
            ficha={'tipo':'Oficio','numero':numero,'anio':2097,'movimiento':'Recibido','asunto':'PRUEBA DE FECHA '+numero,**({'fecha':fecha} if fecha else {})}
            repo.crear({'id':clave,'estado':'aprobado','original':numero+'.pdf','nombre':numero+'.pdf','origen':numero+'.pdf','ficha':ficha,
                'paginas':[],'evidencia':{},'avisos':[],'creado_por':self.cuentas['admin'],'creado':sistema.ahora(),'aprobado':sistema.ahora(),'carpeta':['2097','Oficio','Recibidos']},contenido)
        c=self.clientes['admin']
        # Un mes completo (marzo), con y sin texto de búsqueda: el 904 no tiene fecha y no entra.
        for extra in ('','&q=PRUEBA+DE+FECHA'):
            r=c.get('/api/documentos?pagina=1&limite=10&anio=2097&desde=2097-03-01&hasta=2097-03-31'+extra)
            self.assertEqual(r.status_code,200,r.text)
            self.assertEqual(sorted(d['ficha']['numero'] for d in r.json()['items']),['901','902'],extra)
        r=c.get('/api/documentos?pagina=1&limite=10&anio=2097&desde=2097-03-31')
        self.assertEqual(sorted(d['ficha']['numero'] for d in r.json()['items']),['902','903'])
        r=c.get('/api/documentos?pagina=1&limite=10&anio=2097&hasta=2097-03-05')
        self.assertEqual([d['ficha']['numero'] for d in r.json()['items']],['901'])
        r=c.get('/api/documentos?pagina=1&limite=10&desde=2097-04-02&hasta=2097-03-01')
        self.assertEqual(r.status_code,422)
        self.assertIn('posterior',r.json()['detail'])
        self.assertEqual(c.get('/api/documentos?pagina=1&desde=no-es-fecha').status_code,422)

    def test_07_no_sobrescribir_otra_revision(self):
        doc=self.cargar('versiones'); vieja=copy.deepcopy(doc)
        self.assertTrue(sistema.repo.guardar_pendiente(doc,self.cuentas['admin']))
        self.assertFalse(sistema.repo.guardar_pendiente(vieja,self.cuentas['admin']))
        self.assertEqual(sincronizar_existentes(sistema.repo),0)

    def test_08b_carta_370_fecha_bajo_sello_y_destinatario(self):
        from lectura import fecha_suelta, extraer_intervinientes
        # Lecturas reales de «Tamburco, 10 de octubre del 2025» a través del sello RECIBIDO.
        for lectura in ('Tambutcel0 dé octubre del 2025','TamburcoiH0 de.ostbre del 2005','Tambútco +0 dé oćuibre del:2025-'):
            self.assertEqual(fecha_suelta(lectura,2025),'2025-10-10',lectura)
        # Lecturas ilegibles no inventan fecha.
        for lectura in ('Tamburcoi0 de oo el20os','Tambutcoid0 de osbre del 20257','Tamburc Ho de pobre del:2025-','Tambutte 0 desostbre del: 2095-'):
            self.assertIsNone(fecha_suelta(lectura,2025),lectura)
        self.assertIsNone(fecha_suelta('TamburcoiH0 de.ostbre',None))
        self.assertEqual(fecha_suelta('Tamburco, 29 de Octubre del 2024',2024),'2024-10-29')
        # La mancha «a. 4 / EME (NA» del sello no es la etiqueta «A:» ni una persona.
        texto=('CARTA N?370- 2025-MDT-GM. Ema 6 Ma\na. 4\nEME (NA\ni\nla =\nSEÑOR(A):\nCPC. EVELIA MORA SIERRA\n'
               'JEFE DE LA DIRECCIÓN DE PLANEAMIENTO Y PRESUPUESTO\nPresente.-\nASUNTO : REMITIR CERTIFICACIÓN DE CRÉDITO PRESUPUESTAL')
        ficha,evidencia={},{}
        extraer_intervinientes(texto,ficha,evidencia)
        self.assertEqual(ficha['destinatario'],'CPC. EVELIA MORA SIERRA · JEFE DE LA DIRECCIÓN DE PLANEAMIENTO Y PRESUPUESTO')
        for texto,esperado in (('A : CPC. JUAN PEREZ QUISPE\nGERENTE MUNICIPAL\nASUNTO: X','CPC. JUAN PEREZ QUISPE · GERENTE MUNICIPAL'),
                               ('A. ING. JUAN PEREZ QUISPE\nASUNTO: X','ING. JUAN PEREZ QUISPE'),('PARA: ALCALDE\nASUNTO: X','ALCALDE')):
            ficha,evidencia={},{}
            extraer_intervinientes(texto,ficha,evidencia)
            self.assertEqual(ficha.get('destinatario'),esperado,texto)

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
        from fixture_escaneado import fuente as cargar_fuente
        fuente=cargar_fuente(32)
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
        from fixture_escaneado import fuente as cargar_fuente
        grande=cargar_fuente(46,negrita=True)
        chica=cargar_fuente(24)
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
        with TestClient(sistema.app, headers=ORIGEN) as anonimo:
            self.assertEqual(anonimo.get('/api/ia/estado').status_code,401)

    def test_17_busqueda_indexada_fulltext(self):
        import hashlib
        from busqueda import consulta_booleana, palabras
        repo=sistema.repo
        for i,texto in enumerate(('Se aprueba el mantenimiento preventivo de las impresoras municipales.',
                                  'Informe sobre limpieza de canales de regadío.')):
            contenido=pdf('fulltext-'+str(i));clave=hashlib.sha256(contenido).hexdigest()
            repo.crear({'id':clave,'estado':'aprobado','original':f'ft{i}.pdf','nombre':f'INFORME N° 70{i}-2025.pdf','origen':f'ft{i}.pdf',
                'ficha':{'tipo':'Informe','numero':f'070{i}','anio':2025,'movimiento':'Recibido','asunto':'Documento indexado','siglas':'GM'},
                'paginas':[texto],'evidencia':{},'avisos':[],'creado_por':self.cuentas['admin'],'creado':sistema.ahora(),
                'aprobado':sistema.ahora(),'carpeta':['2025','Informe','Recibidos']},contenido)
        with conexion() as sql:
            sql.execute("SELECT COUNT(*) n FROM documentos WHERE texto_busqueda LIKE '%%impresoras%%'")
            self.assertEqual(sql.fetchone()['n'],1)
            sql.execute("SHOW INDEX FROM documentos WHERE Key_name='idx_documentos_texto'")
            self.assertEqual(sql.fetchone()['Index_type'],'FULLTEXT')
        c=self.clientes['consulta']
        for consulta,esperados in (('impresoras',1),('IMPRESORA',1),('regadio',1),('mantenim preventivo',1),('impresoras canales',0)):
            r=c.get('/api/documentos',params={'q':consulta,'pagina':1,'limite':10,'anio':2025})
            self.assertEqual(r.status_code,200,r.text)
            self.assertEqual(r.json()['total'],esperados,consulta)
        r=c.get('/api/documentos',params={'q':'701-2025','pagina':1,'limite':10})
        self.assertEqual([d['ficha']['numero'] for d in r.json()['items']],['0701'])
        self.assertEqual(consulta_booleana(palabras('de la ab impresoras 054 2025')),'+2025 +impresoras*')
        self.assertIsNone(consulta_booleana(palabras('de la ab')))
        # Una fila importada sin texto indexado sigue apareciendo y se completa al iniciar.
        with conexion() as sql:
            sql.execute("UPDATE documentos SET texto_busqueda=NULL WHERE nombre='INFORME N° 701-2025.pdf'")
        self.assertEqual(c.get('/api/documentos',params={'q':'regadio','pagina':1,'limite':10}).json()['total'],1)
        with conexion() as sql:
            from busqueda import completar_textos
            self.assertEqual(completar_textos(sql),1)

    def test_18_bloqueo_por_cuenta_no_por_red(self):
        with TestClient(sistema.app, headers=ORIGEN) as atacante:
            for _ in range(10):
                self.assertEqual(atacante.post('/api/auth/ingresar',json={'correo':'revisor@prueba.local','clave':'Incorrecta123'}).status_code,401)
            self.assertEqual(atacante.post('/api/auth/ingresar',json={'correo':'revisor@prueba.local','clave':'Incorrecta123'}).status_code,429)
        with TestClient(sistema.app, headers=ORIGEN) as legitimo:
            # Mismo equipo/IP, otra cuenta: puede entrar.
            self.assertEqual(legitimo.post('/api/auth/ingresar',json={'correo':'registro@prueba.local','clave':'ClaveParaPrueba99'}).status_code,200)
        with conexion() as sql:
            sql.execute('DELETE FROM intentos_acceso')
            sql.execute("SELECT direccion_ip FROM auditoria WHERE accion='inicio_sesion' ORDER BY id DESC LIMIT 1")
            self.assertTrue(sql.fetchone()['direccion_ip'])

    def test_19_fechas_tipos_y_permisos(self):
        from datetime import date
        doc=self.cargar('fechas-imposibles')
        maximo=date.today().year+1
        self.assertEqual(self.aprobar(doc,anio=2099,fecha=None).status_code,422)
        self.assertEqual(self.aprobar(doc,anio=2024,fecha='2099-01-01').status_code,422)
        sesion=self.clientes['consulta'].get('/api/sesion').json()
        self.assertIn('Resolución',sesion['tipos']); self.assertNotIn('Resolucion',sesion['tipos']); self.assertNotIn('Otros',sesion['tipos'])
        self.assertEqual(sesion['anio_maximo'],maximo)
        r=self.aprobar(doc,tipo='resolucion',numero='321',fecha=None,nombre_documento='Resolución 321.pdf')
        self.assertEqual(r.status_code,422,r.text)
        self.assertIn('Falta la fecha',r.json()['detail'])
        r=self.aprobar(doc,tipo='resolucion',numero='321',fecha=None,nombre_documento='Resolución 321.pdf',confirmar_incompleta=True)
        self.assertEqual(r.status_code,200,r.text)
        self.assertEqual(r.json()['ficha']['tipo'],'Resolución')
        otro=self.cargar('tipo-invalido')
        self.assertEqual(self.aprobar(otro,tipo='Inventado',fecha=None).status_code,422)
        with conexion() as sql:
            sql.execute("SELECT nombre FROM tipos_documentales WHERE activo=1")
            activos={f['nombre'] for f in sql.fetchall()}
        self.assertNotIn('Otros',activos); self.assertIn('Otro',activos)

    def test_20_pdf_faltante_y_paginas_como_imagen(self):
        doc=self.cargar('pdf-faltante')
        c=self.clientes['admin']
        r=c.get('/api/documentos/'+doc['id']+'/paginas/1')
        self.assertEqual(r.status_code,200,r.text)
        self.assertEqual(r.headers['content-type'],'image/png'); self.assertEqual(r.headers['x-total-paginas'],'1')
        self.assertEqual(c.get('/api/documentos/'+doc['id']+'/paginas/2').status_code,404)
        ruta=sistema.repo.pdf_local/doc['id']; original=ruta.read_bytes(); ruta.unlink()
        try:
            r=c.get('/api/documentos/'+doc['id']+'/pdf')
            self.assertEqual(r.status_code,410)
            self.assertIn('no se encuentra en el servidor',r.json()['detail'])
            self.assertIn('content-security-policy',r.headers)
        finally:
            ruta.write_bytes(original)

    def test_21_pdf_que_interrumpe_no_se_reintenta_sin_fin(self):
        from cargas import MAX_INTERRUPCIONES
        c=self.clientes['admin']
        lote=c.post('/api/lotes',json={'nombre':'Interrupciones'}).json()['id']
        r=c.post(f'/api/lotes/{lote}/archivos',files={'archivo':('cae.pdf',pdf('interrumpe'),'application/pdf')})
        archivo=r.json()['id']
        c.post(f'/api/lotes/{lote}/iniciar')
        with conexion() as sql:
            sql.execute("UPDATE carga_archivos SET estado='fallido' WHERE estado IN ('pendiente','procesando') AND id<>%s",(archivo,))
            sql.execute("UPDATE carga_archivos SET estado='procesando',interrupciones=%s WHERE id=%s",(MAX_INTERRUPCIONES-1,archivo))
        procesador=lambda **_: self.fail('No debe volver a procesar un PDF que interrumpe el servidor')
        procesar_uno(procesador)
        detalle=c.get(f'/api/lotes/{lote}').json()
        self.assertEqual(detalle['archivos'][0]['estado'],'fallido')
        self.assertIn('interrumpió',detalle['archivos'][0]['error'])

    def test_22_respaldo_cifrado_y_rotacion(self):
        from respaldos import rotar_respaldos, respaldos_existentes, directorio_respaldos
        with patch.dict(os.environ,{'ARCHIVO_RESPALDO_CLAVE':'frase-de-prueba-larga'}):
            archivo=crear_respaldo()
            self.assertTrue(archivo.name.endswith('.zip.cifrado'))
            self.assertNotIn(b'pbkdf2_sha256',archivo.read_bytes())
            _,datos=verificar_respaldo(archivo)
            self.assertGreater(len(datos['documentos']),0)
        with self.assertRaises(ValueError):
            verificar_respaldo(archivo,frase='otra-clave-cualquiera')
        listado=self.clientes['admin'].get('/api/gestion/respaldos').json()
        self.assertIn(archivo.name,[r['nombre'] for r in listado['items']])
        self.assertIn('mismo_disco',listado)
        for i in range(3):
            (directorio_respaldos()/f'archivo-2000010{i+1}-000000-0000000{i}.zip').write_bytes(b'viejo')
        rotar_respaldos(2)
        self.assertEqual(len(respaldos_existentes()),2)
        self.assertIn(archivo.name,[p.name for p in respaldos_existentes()])

    def test_24_fecha_con_setiembre_y_abreviaturas(self):
        from lectura import fecha_documental
        self.assertEqual(fecha_documental('Tamburco, 27 de setiembre del 2024'),'2024-09-27')
        self.assertEqual(fecha_documental('Tamburco, 3 de Dic. del 2025'),'2025-12-03')
        self.assertEqual(fecha_documental('Tamburco, 27/09/2024'),'2024-09-27')
        with self.assertRaises(ValueError): fecha_documental('Tamburco, 31 de setiembre del 2024')
        ficha,_=sugerir(['CARTA N° 383-2024-G.M-MDT\nTamburco, 27 de setiembre del 2024\nASUNTO: CERTIFICACIÓN DE CRÉDITO PRESUPUESTAL'])
        self.assertEqual(ficha.get('fecha'),'2024-09-27')

    def test_25_fecha_con_errores_de_ocr(self):
        from lectura import fecha_documental
        self.assertEqual(fecha_documental('Tamburco, 09 de Mavo del 2024'),'2024-05-09')
        self.assertEqual(fecha_documental('..Vamburco, 31 de Julio del 2024'),'2024-07-31')
        casos = [
            ('Año del Bicentenario\n..Vamburco, 31 de Julio del 2024\nCARTA N*278-2924-S.M-MDT\nSEÑOR(A):\nX', '2024-07-31'),
            ('SEDE ABANCAY\nTamburco, 05 de Marzó:\nSS | CARTA N* 084-2024-GM-MDT | x\nSEÑOR: X', '2024-03-05'),
            ('Tamb , 31 de Mayo del 2024\nCARTA N° 181-2024-G.M-MDT\nSEÑOR: X', '2024-05-31'),
            # Fechas citadas (referencias) no son la fecha de emisión; sin día no se inventa.
            ('CARTA N° 120-2024-GM/MDT\nREF: Oficio de fecha 11 de septiembre del 2023\nSEÑOR: X', None),
            ('Febrero del 2024\nCARTA N*043-2024-G.M-MDT.\nSEÑOR(A):\nX', None),
        ]
        for texto, esperada in casos:
            self.assertEqual(sugerir([texto])[0].get('fecha'), esperada, texto)

    def test_26_numero_ocr_confundido_usa_nombre_del_pdf(self):
        from lectura import digitos_confundibles
        self.assertTrue(digitos_confundibles('438','488'))
        self.assertFalse(digitos_confundibles('438','412'))
        ficha,evidencia=sugerir(['CARTA N? 438-2024-G.M-MDT.\nSEÑOR:\nX'])
        completar_desde_archivo(ficha,evidencia,'CARTA N° 488-2024-G.M-MDT.pdf','CARTAS EMITIDAS/CARTA N° 488-2024-G.M-MDT.pdf',['CARTA N? 438-2024-G.M-MDT.'])
        self.assertEqual(ficha['numero'],'488')
        self.assertFalse(evidencia['numero'].get('requiere_revision'))
        # Un número realmente distinto no se reemplaza: queda para revisión.
        ficha,evidencia=sugerir(['CARTA N° 412-2024-G.M-MDT.'])
        completar_desde_archivo(ficha,evidencia,'CARTA N° 488-2024-G.M-MDT.pdf','x/CARTA N° 488-2024-G.M-MDT.pdf',['CARTA N° 412-2024-G.M-MDT.'])
        self.assertEqual(ficha['numero'],'412')
        self.assertTrue(evidencia['numero'].get('requiere_revision'))

    def test_27_asunto_limpio_y_carta_anulada(self):
        from lectura import _limpiar_asunto
        self.assertEqual(_limpiar_asunto('CONVOCA A REUNIÓN VIRTUAL TO -'),'CONVOCA A REUNIÓN VIRTUAL')
        self.assertEqual(_limpiar_asunto('REMITIR INFORME N*26208-2024'),'REMITIR INFORME N° 26208-2024')
        ficha,_=sugerir(['CARTA N? 330-2024-GM-MDT\nSEÑOR:\nNO SE EMITIO — ERROR DE DIGITACIÓN\nSin otro'])
        self.assertEqual(ficha.get('asunto'),'NO SE EMITIO — ERROR DE DIGITACIÓN')

    def test_28_anio_siglas_y_destinatario_con_ruido_ocr(self):
        t='CARTA N*278-2924-S.M-MDT\nSEÑOR(A): Fins,\nCPC. EVELIA MORA SIERRA as yo\nJEFE DE LA DIRECCIÓN DE PLANEAMIENTO Y PRESUPUESTO —\nPresente.-'
        ficha,evidencia=sugerir([t])
        completar_desde_archivo(ficha,evidencia,'CARTA N° 278-2024-G.M-MDT.pdf','CARTAS EMITIDAS/CARTA N° 278-2024-G.M-MDT.pdf',[t])
        self.assertEqual(ficha['anio'],2024)
        self.assertEqual(ficha['siglas'],'G.M-MDT')
        self.assertEqual(ficha['destinatario'],'CPC. EVELIA MORA SIERRA · JEFE DE LA DIRECCIÓN DE PLANEAMIENTO Y PRESUPUESTO')

    def test_31_lote_inclinado_reverso_y_motivos_claros(self):
        from PIL import Image, ImageDraw
        from lectura import angulo_inclinacion, completar_desde_archivo, sugerir
        hoja = Image.new('L', (900, 1100), 255)
        dibujo = ImageDraw.Draw(hoja)
        for fila in range(80, 1000, 40):
            dibujo.rectangle((90, fila, 800, fila + 12), fill=0)
        self.assertAlmostEqual(angulo_inclinacion(hoja.rotate(-12, expand=True, fillcolor=255)), 12, delta=1)
        self.assertEqual(angulo_inclinacion(hoja), 0)
        # Primera página sin texto (reverso con sellos): el documento empieza en la segunda.
        ficha, evidencia = sugerir(['', 'CARTA MÚLTIPLE N* 017 - 2024 - MDT/GM\n\nASUNTO: CONVOCA A REUNIÓN'])
        self.assertEqual((ficha['numero'], ficha['asunto'], evidencia['numero']['pagina']), ('017', 'CONVOCA A REUNIÓN', 2))
        # Lecturas variables pero iguales al nombre del PDF: número confirmado y siglas limpias.
        ficha, evidencia = completar_desde_archivo(
            {'tipo': 'Carta múltiple', 'numero': '038', 'anio': 2024, 'siglas': 'MDT/ GM.'},
            {'numero': {'validacion': 'sin_consenso', 'requiere_revision': True}},
            'CARTAS MULTIPLES N° 038-2024-MDT-GM.pdf', 'CARTAS MULTIPLES/CARTAS MULTIPLES N° 038-2024-MDT-GM.pdf')
        self.assertNotIn('requiere_revision', evidencia['numero'])
        self.assertEqual((ficha['siglas'], ficha['movimiento']), ('MDT/GM', 'Emitido'))
        doc = {'original': 'CARTAS MULTIPLES N° 055-2024-MDT-GM.pdf', 'origen': 'CARTAS MULTIPLES N° 055-2024-MDT-GM.pdf',
               'ficha': {'tipo': 'Carta múltiple', 'numero': '054', 'anio': 2024, 'siglas': 'MDT-GM'}}
        self.assertIn('El PDF dice N° 054, pero el archivo se llama N° 055', sistema.motivo_numero(doc))
        try:
            sistema.Ficha.model_validate({'tipo': 'Carta', 'numero': '1', 'anio': 2024, 'movimiento': 'Emitido'})
        except sistema.ValidationError as error:
            self.assertEqual(sistema.motivo_validacion(error), 'Falta el asunto (no se pudo leer en el PDF).')

    def test_32_archivo_mal_nombrado_no_cambia_el_numero_impreso(self):
        from lectura import completar_desde_archivo
        base = {'tipo': 'Carta múltiple', 'anio': 2024, 'siglas': 'MDT/GM'}
        # El PDF dice 051 y el archivo se llama 052: vale lo impreso y se pide revisión.
        for leido, archivo, validacion in (('051', '052', 'sin_consenso'), ('050', '051', None), ('045', '046', None)):
            evidencia = {'numero': {'validacion': validacion}} if validacion else {}
            ficha, evidencia = completar_desde_archivo({**base, 'numero': leido}, evidencia,
                                                       f'CARTAS MULTIPLES N° {archivo}-2024-MDT-GM.pdf', 'CARTAS MULTIPLES/x.pdf')
            self.assertEqual(ficha['numero'], leido)
            self.assertTrue(evidencia['numero']['requiere_revision'])
        # 3 ↔ 8 sigue siendo un error típico del OCR: vale el nombre del archivo.
        ficha, evidencia = completar_desde_archivo({'tipo': 'Carta', 'numero': '438', 'anio': 2024, 'siglas': 'G.M-MDT'}, {},
                                                   'CARTA N° 488-2024-G.M-MDT.pdf', 'CARTA N° 488-2024-G.M-MDT.pdf')
        self.assertEqual(ficha['numero'], '488')

    def test_32e_conformidades_y_solicitud_cmn(self):
        from lectura import completar_desde_archivo as completar, sugerir
        def completar_desde_archivo(base, evidencia, original, origen, paginas):
            ficha, ev = sugerir(paginas)  # mismo recorrido que la carga: sugerir y luego completar
            return completar({**base, **ficha}, ev, original, origen, paginas)
        lema='"Año de la Recuperación y Consolidación\nde la Economía Peruana"\n'
        # Conformidad leída antes como «Carta» sin número; siglas con la palabra del sello pegada.
        texto=lema+'Tamburco, 12 de Marzo del 2025.\nCONFORMIDAD DE SERVICIOS N? 023-2025-MDT/GMRECIBIDO\nPARA : LIC. ADM. ROGER ARCOS BAUTISTA\n'
        ficha,ev=completar_desde_archivo({'tipo':'Carta'},{},'Scan1.pdf','CONFORMIDAD/Scan1.pdf',[texto])
        self.assertEqual((ficha['tipo'],ficha['numero'],ficha['anio'],ficha['siglas'],ficha['fecha'],ficha['movimiento']),
                         ('Conformidad de servicio','023',2025,'MDT/GM','2025-03-12','Emitido'))
        # Año ilegible en el código («20235») y siglas «MDT/6M»: año de la fecha, siglas corregidas.
        texto=lema+'Tamburco, 28 de octubre del 2025.\nCONFORMIDAD DE COMPRA N? 004-20235-MDT/6M\n'
        ficha,ev=completar_desde_archivo({'tipo':'Acta'},{},'Scan2.pdf','CONFORMIDAD/Scan2.pdf',[texto])
        self.assertEqual((ficha['tipo'],ficha['numero'],ficha['anio'],ficha['siglas']),('Conformidad de compra','004',2025,'MDT/GM'))
        self.assertTrue(ev['numero']['requiere_revision'])
        # Fecha imposible («2075») con código 2025: vale el año del código y se pide revisar.
        texto=lema+'Tamburco, 28 de mayo del 2075.\nCONFORMIDAD DE SERVICIOS N° 051-2025-MDT/GM\n'
        ficha,ev=completar_desde_archivo({},{},'Scan3.pdf','CONFORMIDAD/Scan3.pdf',[texto])
        self.assertEqual(ficha['fecha'],'2025-05-28'); self.assertTrue(ev['fecha']['requiere_revision'])
        # Solicitud de modificación del CMN impresa desde el SIGA, sin el prefijo «ANEXO N° 05».
        texto=('Sistema Integrado de Gestión Administrativa ( ( Fecha: 29/08/2025\nMódulo de Logística Hora : 15:57:19\n'
               'Mn SOLICITUD DE MODIFICACIÓN DEL CUADRO MULTIANUAL DE NECESIDADES N? 0000000799 Paginas: 3 de 3\n')
        ficha,ev=completar_desde_archivo({},{},'Scan4.pdf','CONFORMIDAD/Scan4.pdf',[texto])
        self.assertEqual((ficha['tipo'],ficha['numero'],ficha['fecha'],ficha['anio']),
                         ('Solicitud de modificación del cuadro multianual de necesidades','0799','2025-08-29',2025))
        self.assertNotIn('siglas',ficha)

    def test_32g_nombre_sin_titulos_ilegibles(self):
        from titulos import titulo_legible
        from nombres import sugerencia_nombre
        from lectura import orden_sin_titulo
        basura = 'F % % * * *+(ONCE MIL OCBOCIENTOS NOVENTA Y DOS Y 00/100 SOLES) * + x + 2% + |'
        self.assertFalse(titulo_legible(basura))
        for real in ('CARTA N° 095-2025-MDT/GM', 'CERTIFICADO DOMICILIARIO', 'RESOLUCIÓN DE GERENCIA MUNICIPAL N° 120-2024-MDT/GM'):
            self.assertTrue(titulo_legible(real), real)
        # Orden del SIGA con la franja del título cortada: se reconoce por su formato y el nombre no usa la basura.
        texto = ('N* Exp, SIAF : 0000000072 =\nUNIDAD EJECUTORA —: 009 MUNICIPALIDAD DISTRITAL DE TAMBURCO 2025\n'
                 '1. DATOS DEL PROVEEDOR 2. CONDICIONES GENERALES\nSeñor(es): MADERA DORADO JERICO N* Cuadro Adquisic: 000038\n'
                 'Concepto : SERVICIO DE PERSONAL COMO JEFE DE LA UNIDAD DE CONTABILIDAD\n' + basura + '\n-El Proveedor debe adjuntar la copia de la O/ S\n')
        ficha = {'tipo': 'Carta', 'anio': 2025, 'asunto': 'SERVICIO DE PERSONAL COMO JEFE DE LA UNIDAD DE CONTABILIDAD'}
        evidencia = {'titulo_documento': {'linea': basura, 'pagina': 1}}
        orden_sin_titulo(ficha, evidencia, [texto])
        self.assertEqual(ficha['tipo'], 'Orden de servicio'); self.assertTrue(evidencia['tipo']['requiere_revision'])
        self.assertEqual(sugerencia_nombre({'ficha': ficha, 'evidencia': {'titulo_documento': {'linea': basura}}})['nombre'],
                         'ORDEN DE SERVICIO S-N 2025 - SERVICIO DE PERSONAL COMO JEFE DE LA UNIDAD DE CONTABILIDAD.pdf')
        # Asunto dañado por el OCR: el nombre queda solo con el tipo y el año.
        dañado = {'tipo': 'Carta', 'anio': 2025, 'asunto': 'REMITO CUNFURMIDAU DE SERVICIOS NEFERTIAMAa mirámiur ao nf aan muo'}
        self.assertEqual(sugerencia_nombre({'ficha': dañado, 'evidencia': {}})['nombre'], 'CARTA S-N 2025.pdf')
        # Un asunto con «/» o «:» no rompe el nombre (antes hacía fallar la lista de pendientes).
        con_barra = {'tipo': 'Orden de servicio', 'anio': 2025, 'asunto': 'PAGO S/ 1692.00: SERVICIO'}
        self.assertEqual(sugerencia_nombre({'ficha': con_barra, 'evidencia': {}})['nombre'], 'ORDEN DE SERVICIO S-N 2025 - PAGO S- 1692.00- SERVICIO.pdf')

    def test_32h_declaracion_jurada_sin_numero(self):
        from lectura import completar_desde_archivo, sugerir
        from nombres import sugerencia_nombre
        texto = ('de la Economía Peruana”\n\nDECLARACIÓN JURADA\nSeñores:\n\nMUNICIPALIDAD DISTRITAL DE TAMBURCO\n'
                 'Yo:....Jerito.... VÁ 2 dera Desred.o Con DNIN?....18< F3£5Sg,\n\nDeclaro bajo juramento: A\n'
                 '“Año de la Recuperación y Consolidación\n2.- Conocer, aceptar y someterme a los Términos de Referencia de la presente contratación del Servicio.\n')
        ficha, ev = sugerir([texto])
        ficha, ev = completar_desde_archivo(ficha, ev, 'Scan20261201113725_3.pdf', 'CONFORMIDAD/Scan20261201113725_3.pdf', [texto])
        self.assertEqual((ficha['tipo'], ficha['numero'], ficha['anio'], ficha['destinatario'], ficha['movimiento']),
                         ('Declaración jurada', 'S/N', 2025, 'Municipalidad Distrital de Tamburco', 'Recibido'))
        self.assertNotIn('remitente', ficha)  # el nombre escrito a mano no se adivina con el OCR solo
        self.assertTrue(sugerencia_nombre({'ficha': ficha, 'evidencia': ev})['nombre'].startswith('DECLARACIÓN JURADA S-N 2025'))
        # «S/N» es un número válido para aprobar y no cuenta como código repetido.
        self.assertEqual(sistema.Ficha(tipo='Carta', numero='S/N', anio=2025, asunto='x', movimiento='Recibido').numero, 'S/N')
        self.assertIsNone(sistema.clave_codigo({'tipo': 'Declaración jurada', 'numero': 'S/N', 'anio': 2025}))

    def test_33_ordenes_y_anexos_del_siga(self):
        from lectura import completar_desde_archivo
        orden = ('Sistema Integrado de Gestión Administrativa\nMódulo de Logística\n'
                 'Versión 24.01.00.U1.MCMN ORDEN DE SERVICIO N* | 0000272\n(Dia [mes [Año )\n'
                 'UNIDAD EJECUTORA : 009 MUNICIPALIDAD DISTRITAL DE TAMBURCO [30 | 04 | 2024\n'
                 'Señor(es): CHECCLLO LOPEZ ELIANA N* Cuadro Adquisic: 000136\n'
                 'Concepto: SERVICIO DE AUXILIAR ADMINISTRATIVO DE GERENCIA MUNICIPAL\n\n'
                 'SE ADJUNTA: CARTA N* 052-2023-G.M-MDT.\n')
        ficha, evidencia = completar_desde_archivo({}, {}, 'ORDEN DE SERVICIO N° 00272.pdf',
                                                   'CONTRATOS EMITIDOS/ORDEN DE SERVICIO/ORDEN DE SERVICIO N° 00272.pdf', [orden])
        self.assertEqual((ficha['tipo'], ficha['numero'], ficha['anio'], ficha['fecha'], ficha['movimiento']),
                         ('Orden de servicio', '0272', 2024, '2024-04-30', 'Emitido'))
        self.assertEqual(ficha['asunto'], 'SERVICIO DE AUXILIAR ADMINISTRATIVO DE GERENCIA MUNICIPAL')
        self.assertEqual(ficha['destinatario'], 'CHECCLLO LOPEZ ELIANA')
        # Sin fecha legible: el año citado en un código ajeno (052-2023) no cuenta; sí «AÑO 2024».
        sin_fecha = orden.replace('[30 | 04 | 2024', '[ | | ').replace('Concepto:', 'Concepto: PLAZO HASTA EL PRESENTE AÑO 2024.\nX')
        ficha, _ = completar_desde_archivo({}, {}, 'ORDEN DE SERVICIO N° 0272.pdf', 'ORDEN DE SERVICIO/ORDEN DE SERVICIO N° 0272.pdf', [sin_fecha])
        self.assertEqual(ficha['anio'], 2024)
        self.assertNotIn('fecha', ficha)
        # Sin ningún año en el texto: vale la casilla «Año» leída aparte por leer_pdf.
        solo_casilla = orden.replace('[30 | 04 | 2024', '[ | | ') + '\nCasilla Año de la orden: 2024'
        ficha, evidencia = completar_desde_archivo({}, {}, 'ORDEN DE SERVICIO N° 0807.pdf', 'ORDEN DE SERVICIO/ORDEN DE SERVICIO N° 0807.pdf', [solo_casilla])
        self.assertEqual(ficha['anio'], 2024)
        self.assertIn('leída aparte', evidencia['anio']['origen'])
        # Con día, mes y año confirmados en las casillas, se llena la fecha completa.
        casillas = solo_casilla + '\nCasillas Fecha de la orden: 07/03/2024'
        ficha, _ = completar_desde_archivo({}, {}, 'ORDEN DE SERVICIO N° 0129.pdf', 'ORDEN DE SERVICIO/ORDEN DE SERVICIO N° 0129.pdf', [casillas])
        self.assertEqual((ficha['fecha'], ficha['anio']), ('2024-03-07', 2024))
        # Anexo 05: el «05» del nombre es el del formato; el número es el de la solicitud.
        anexo = ('Sistema Integrado de Gestión Administrativa\nMódulo de Logística\n'
                 'ANEXO N* 05: SOLICITUD DE MODIFICACIÓN DEL CUADRO MULTIANUAL DE NECESIDADES N* 0000000333 Página: 1 de 1\n'
                 'Fecha de Solicitud: 14/05/2024\n'
                 '701000020005 SERVICIO DE ELABORACIÓN DE JINGLE (SPOT PUBLICITARIO) Servicio 0.00 0.00 0.00 4,500.00\n')
        ficha, evidencia = completar_desde_archivo({}, {}, 'ANEXO N° 05-1.pdf', 'X/ANEXO 5/ANEXO N° 05-1.pdf', [anexo])
        self.assertEqual((ficha['tipo'], ficha['numero'], ficha['anio'], ficha['fecha']), ('Anexo', '0333', 2024, '2024-05-14'))
        self.assertTrue(evidencia['numero']['formulario'])
        self.assertNotIn('requiere_revision', evidencia['numero'])
        self.assertIn('JINGLE', ficha['asunto'])

    def test_30_tipo_y_anio_desde_la_carpeta(self):
        from lectura import completar_desde_archivo, tipo_desde_carpeta
        ficha, evidencia = completar_desde_archivo({'fecha': '2074-12-12'}, {}, 'CARTAS MULTIPLES N° 054-2024-MDT-GM.pdf',
                                                   'CARTAS MULTIPLES/CARTAS MULTIPLES N° 054-2024-MDT-GM.pdf')
        self.assertEqual((ficha['tipo'], ficha['numero'], ficha['anio'], ficha['fecha']), ('Carta múltiple', '054', 2024, '2024-12-12'))
        # «03 de Junio del 2774»: año imposible leído por el OCR; vale el del código (2024).
        ficha, evidencia = completar_desde_archivo({'tipo': 'Conformidad de servicio', 'numero': '049', 'anio': 2024, 'fecha': '2774-06-03'}, {},
                                                   'CONFORMIDAD DE SERVICIO N° 049-2024-MDT-GM.pdf', 'CONFORMIDAD DE SERVICIO/x.pdf')
        self.assertEqual(ficha['fecha'], '2024-06-03')
        self.assertIn('2774', evidencia['fecha']['origen'])
        # Una fecha posible de otro año (2002) no se cambia sola: queda para revisar.
        ficha, _ = completar_desde_archivo({'tipo': 'Conformidad de servicio', 'numero': '048', 'anio': 2024, 'fecha': '2002-05-29'}, {},
                                           'CONFORMIDAD DE SERVICIO N° 048-2024-MDT-GM.pdf', 'CONFORMIDAD DE SERVICIO/x.pdf')
        self.assertEqual(ficha['fecha'], '2002-05-29')
        self.assertEqual(tipo_desde_carpeta('INFORMES TECNICOS N° 12-2023-MDT.pdf', '2023/INFORMES TECNICOS EMITIDOS/INFORMES TECNICOS N° 12-2023-MDT.pdf')[:3],
                         ('Informe técnico', '12', 2023))
        self.assertEqual(tipo_desde_carpeta('ORDENANZA MUNICIPAL N° 3-2022-MDT.pdf', 'ORDENANZAS/ORDENANZA MUNICIPAL N° 3-2022-MDT.pdf')[0], 'Ordenanza')
        # Un PDF que no se llama como su carpeta no toma el nombre de la carpeta.
        self.assertIsNone(tipo_desde_carpeta('escaneo 3-2022.pdf', 'VARIOS/escaneo 3-2022.pdf'))

    def test_29_limpieza_y_unificacion_de_personas(self):
        from lectura import limpiar_persona
        from corregir_aprobados import Canonico
        self.assertEqual(limpiar_persona('CPC. EVELIA MORA SIERRA 19 JUN 2024'),'CPC. EVELIA MORA SIERRA')
        self.assertEqual(limpiar_persona('ING. HORACIO DAVILA ZAMALLOA'),'ING. HORACIO DAVILA ZAMALLOA')
        self.assertEqual(limpiar_persona('HIDROCONSULTING INGENIEROS ASOCIADOS S.R.L.'),'HIDROCONSULTING INGENIEROS ASOCIADOS S.R.L.')
        self.assertEqual(limpiar_persona('“Año del Bicentenario, de la consolidación'),'')
        self.assertEqual(limpiar_persona('RECIBIDO'),'')
        canon=Canonico(['CPCC. Fidencio Choque Durand']*10+['CPCC. Fidencio Ch','CPCC. Fidencio Choqué Durand',
                       'REGIDOR DE LA MUNICIPALIDAD']*1+['REGIDORA DE LA MUNICIPALIDAD']*5+['REGIDOR DE LA MUNICIPALIDAD']*2+['LIC. SUSSY TORRES RAMOS']+['SUSSY TORRES RAMOS']*4)
        self.assertEqual(canon('CPCC. Fidencio Ch'),'CPCC. Fidencio Choque Durand')
        self.assertEqual(canon('CPCC. Fidencio Choqué Durand'),'CPCC. Fidencio Choque Durand')
        self.assertEqual(canon('REGIDOR DE LA MUNICIPALIDAD'),'REGIDOR DE LA MUNICIPALIDAD')
        self.assertEqual(canon('LIC. SUSSY TORRES RAMOS'),'LIC. SUSSY TORRES RAMOS')

    def test_29e_carta_multiple_con_todos_los_destinatarios(self):
        from lectura import extraer_intervinientes
        from personas import normalizar_personas
        texto=('CARTA MÚLTIPLE N° 043-2024-MDT/GM\nA : E.P.E WILBERT KEVIN CHÁVEZ SAAVEDRA\n'
               'REGIDOR 1 DE LA MUNICIPALIDAD DISTRITAL DE TAMBURCO\nLIC. NATALY HUARACA VILLARROEL\n'
               'en REGIDOR 2 DE LA MUNICIPALIDAD DISTRITAL DE TAMBUREO\nCPC. EVELIA MORA SIERRA\n'
               'DIRECTORA DE PLANIFICACIÓN Y PRESUPUESTO.\n= ASUNTO : REMITE INFORME\n'
               'Por medio del presente me dirijo a ustedes, para saludarlos cordialmente y a la vez')
        ficha,evidencia={},{}
        extraer_intervinientes(texto,ficha,evidencia)
        self.assertEqual(normalizar_personas(ficha['destinatario']).split('; '),
            ['WILBERT KEVIN CHÁVEZ SAAVEDRA · REGIDOR 1 DE LA MUNICIPALIDAD DISTRITAL DE TAMBURCO',
             'LIC. NATALY HUARACA VILLARROEL · REGIDOR 2 DE LA MUNICIPALIDAD DISTRITAL DE TAMBURCO',
             'CPC. EVELIA MORA SIERRA · DIRECTORA DE PLANIFICACIÓN Y PRESUPUESTO.'])
        # Una carta a una sola persona, con razón social y dirección debajo, no se vuelve lista.
        ficha={}
        extraer_intervinientes('A : SUSSY TORRES RAMOS\nREPRESENTANTE LEGAL\nHIDROCONSULTING INGENIEROS ASOCIADOS S.R.L.\n'
                               'MZA. F Lote 15 - Urb. Jose Ortiz Vergara\nASUNTO : REMITE',ficha,{})
        self.assertNotIn('; ',ficha['destinatario'])

    def test_29d_pedido_del_siga_con_numero_en_recuadro(self):
        from nombres import sugerencia_nombre
        pagina=('Sistema Integrado de Gestión Administrativa Fecha : 12/08/2024\r\nMódulo de Logística\r\n\r\n'
                'PEDIDO DE SERVICIO N?\r\n\r\nUNIDAD EJECUTORA : 009 MUNICIPALIDAD DISTRITAL DE TAMBURCO\r\n'
                'Dirección Solicitante : GERENCIA MUNICIPAL\r\nFecha : 09/08/2024\r\n'
                'Motivo - REQUERIMIENTO DE SERVICIOS DE PERSONAL COMO RESPONSABLE DE GESTION DE RIESGOS Y\r\n\r\n'
                '* DEFENSA CIVIL DE LA MDT\r\n\r\nCódigo Descripción\r\nRecuadro Número del documento: 000509')
        ficha,evidencia={},{'titulo_documento':{'linea':'PEDIDO DE SERVICIO N?','pagina':1}}
        completar_desde_archivo(ficha,evidencia,'ANEXO N° 05-13.pdf','CONTRATOS/ANEXO 5/ANEXO N° 05-13.pdf',[pagina])
        # El «05» del nombre es el N° del anexo; el número del documento es el del pedido (recuadro).
        self.assertEqual(ficha['numero'],'0509')
        self.assertTrue(evidencia['numero']['formulario'])
        self.assertEqual(ficha['remitente'],'Gerencia Municipal - Municipalidad Distrital de Tamburco')
        self.assertTrue(ficha['asunto'].startswith('Pedido de servicio N° 509: REQUERIMIENTO'),ficha['asunto'])
        self.assertTrue(ficha['asunto'].endswith('Y DEFENSA CIVIL DE LA MDT'),ficha['asunto'])
        self.assertEqual(sugerencia_nombre({'ficha':ficha,'evidencia':evidencia})['nombre'],'ANEXO N° 0509-2024.pdf')
        # Una orden cita su pedido («SE ADJUNTA: - PEDIDO DE SERVICIO N* 582»): ese no es el número de la orden.
        orden=('Sistema Integrado de Gestión Administrativa\r\nVersión 24.02.01 ORDEN DE SERVICIO N?2 0000631\r\n'
               'Concepto: SERVICIO DE AUXILIAR ADMINISTRATIVO\r\nSE ADJUNTA:\r\n- PEDIDO DE SERVICIO N* 0582\r\n')
        ficha,evidencia={},{}
        completar_desde_archivo(ficha,evidencia,'ORDEN DE SERVICIO N° 0631.pdf','ORDEN DE SERVICIO/ORDEN DE SERVICIO N° 0631.pdf',[orden])
        self.assertEqual(ficha['numero'],'0631')

    def test_29c_siglas_confundidas_con_el_nombre_del_pdf(self):
        from lectura import siglas_confundidas
        for leidas in ('G.M-IMDT.','G-M-MDT.','GM-MIDT.','G.Mi-MDT.','G.M-MDI.','G.iVi','S.M-MDT'):
            self.assertTrue(siglas_confundidas(leidas,'G.M-MDT'),leidas)
        self.assertTrue(siglas_confundidas('MD','MDT-CM'))
        # Formas válidas del mismo código, sufijos del archivo y siglas distintas no se tocan.
        for leidas,nombre in (('MDT/CM','MDT-CM'),('GM-MDT','G.M-MDT'),('G.M-MDT','G.M-MDT-1'),
                              ('G.M-MDT','G.M-MDT-copia'),('MDT/GM','MDT/OPP'),('UL-MDT','G.M-MDT'),('G.M-MDT','G.M-MDT')):
            self.assertFalse(siglas_confundidas(leidas,nombre),(leidas,nombre))
        ficha,evidencia={'tipo':'Carta','numero':'399','anio':2024,'siglas':'G.iVi'},{}
        completar_desde_archivo(ficha,evidencia,'CARTA N° 399-2024-G.M-MDT.pdf','')
        self.assertEqual(ficha['siglas'],'G.M-MDT')
        self.assertTrue(evidencia['siglas']['corregido_por_nombre'])

    def test_29b_directorio_de_funcionarios(self):
        from personas import normalizar_persona
        from lectura import remitente_siga
        logistica = 'CPC. ZARAIN VILA BALLON · JEFE DE LA UNIDAD DE LOGÍSTICA DE LA MDT.'
        # Restos del sello «RECIBIDO» y título mal leído.
        self.assertEqual(normalizar_persona('CPE. ZARAIN VILA BALLON Feciaia A: EN · JEFE DE LA UNIDAD DE LOGÍSTICA DE LA MDT. ne E al ct LE'), logistica)
        self.assertEqual(normalizar_persona('ortena Se tésienica · cPC.ZARAIN VILA BALLON ¿ECISBIDO'), 'CPC. ZARAIN VILA BALLON')
        self.assertEqual(normalizar_persona('LIE. ADM. ROGER ARGOS BALTISTA · JEFE DE LA UNIDAD DE LOGÍSTICA DE LA MOT.'),
                         'LIC. ADM. ROGER ARCOS BAUTISTA · JEFE DE LA UNIDAD DE LOGÍSTICA DE LA MDT.')
        self.assertEqual(normalizar_persona('CPCC. Fidencio Choqu'), 'CPCC. Fidencio Choque Durand')
        # Un cargo limpio que no está en la lista se conserva; un nombre desconocido no se toca.
        self.assertEqual(normalizar_persona('ING. JULIO DUEÑAS DURAND · JEFE DE DEFENSA CIVIL Y GESTIÓN DE RIESGOS'),
                         'ING. JULIO DUEÑAS DURAND · JEFE DE DEFENSA CIVIL Y GESTIÓN DE RIESGOS')
        self.assertEqual(normalizar_persona('SR. RONALD AEDO POZO'), 'SR. RONALD AEDO POZO')
        # «GODO» del regidor 3 leído como número por el OCR.
        regidor3 = ' · REGIDOR 3 DE LA MUNICIPALIDAD DISTRITAL DE TAMBURCO'
        for leido in ('TEC. 6000 FREDO RAMOS PALOMINO', 'TEC. 8000 FREDO RAMOS PALOMINO',
                      'TEC. E000 FREDO RAMOS PALOMIND', 'TEC. 6000 FREDO RAMOS PÁLOMINO'):
            self.assertEqual(normalizar_persona(leido + regidor3), 'TEC. GODO FREDO RAMOS PALOMINO' + regidor3)
        self.assertEqual(normalizar_persona('SR. ALFREDO AEDO CABALLERO'), 'SR. ALFREDO AEDO CABALLERO')
        # Sin número en el papel no se inventa uno; un número mal leído se corrige con el directorio.
        sin_numero = ' · REGIDOR DE LA MUNICIPALIDAD DISTRITAL DE TAMBURCO'
        self.assertEqual(normalizar_persona('LIC. NATALY HUARACA VILLARROEL' + sin_numero), 'LIC. NATALY HUARACA VILLARROEL' + sin_numero)
        self.assertEqual(normalizar_persona('SRA. MARICRUZ SAAVEDRA PEREIRA · REGIDOR 3 DE LA MUNICIPALIDAD DISTRITAL DE TAMBURCO'),
                         'SRA. MARICRUZ SAAVEDRA PEREIRA · REGIDOR 5 DE LA MUNICIPALIDAD DISTRITAL DE TAMBURCO')
        self.assertEqual(normalizar_persona('SR. JUAN PEREZ · REGIDOR 2 DE LA MUNICIPALIDAD DISTRITAL DE TAMBURCO'),
                         'SR. JUAN PEREZ · REGIDOR 2 DE LA MUNICIPALIDAD DISTRITAL DE TAMBURCO')
        # Quien emite los documentos del SIGA.
        self.assertEqual(remitente_siga('UNIDAD EJECUTORA : 009 MUNICIPALIDAD DISTRITAL DE TAMBURCO\nCentro de Costo: 300259.06.01 GERENCIA MUNICIPAL\n')[0],
                         'Gerencia Municipal - Municipalidad Distrital de Tamburco')
        self.assertEqual(remitente_siga('UNIDAD EJECUTORA: MUNICIPALIDAD DISTRITAL DE TAMBURCO oia] mes | Año |')[0],
                         'MUNICIPALIDAD DISTRITAL DE TAMBURCO')

    def test_32_cambio_de_contrasena_propia(self):
        c=self.clientes['registro']
        r=c.post('/api/auth/clave',json={'actual':'Equivocada123','nueva':'OtraClaveSegura77'})
        self.assertEqual(r.status_code,403,r.text)
        r=c.post('/api/auth/clave',json={'actual':'ClaveParaPrueba99','nueva':'ClaveParaPrueba99'})
        self.assertEqual(r.status_code,422,r.text)
        self.assertEqual(c.post('/api/auth/clave',json={'actual':'ClaveParaPrueba99','nueva':'abcdefghijkl'}).status_code,422)
        # Otra sesión abierta de la misma cuenta se cierra; la de este equipo sigue.
        with TestClient(sistema.app, headers=ORIGEN) as otro:
            self.assertEqual(otro.post('/api/auth/ingresar',json={'correo':'registro@prueba.local','clave':'ClaveParaPrueba99'}).status_code,200)
            r=c.post('/api/auth/clave',json={'actual':'ClaveParaPrueba99','nueva':'OtraClaveSegura77'})
            self.assertEqual(r.status_code,200,r.text)
            self.assertEqual(otro.get('/api/auth/usuario').status_code,401)
        self.assertEqual(c.get('/api/auth/usuario').status_code,200)
        with TestClient(sistema.app, headers=ORIGEN) as nuevo:
            self.assertEqual(nuevo.post('/api/auth/ingresar',json={'correo':'registro@prueba.local','clave':'OtraClaveSegura77'}).status_code,200)
        self.assertEqual(c.post('/api/auth/clave',json={'actual':'OtraClaveSegura77','nueva':'ClaveParaPrueba99'}).status_code,200)

    def test_32c_notificaciones_y_perfil(self):
        # Notificaciones según el rol: el admin ve respaldos; todos, el aviso del código de recuperación.
        avisos=self.clientes['admin'].get('/api/panel/notificaciones').json()['items']
        self.assertTrue(any(a['id']=='sin-codigo-recuperacion' for a in avisos))
        self.assertTrue(all({'id','titulo','nivel','destino'}<=set(a) for a in avisos))
        consulta=self.clientes['consulta'].get('/api/panel/notificaciones').json()['items']
        self.assertFalse(any(a['destino']=='gestion' for a in consulta))
        # Perfil: datos propios, actividad, cambio de nombre y cierre de otras sesiones.
        c=self.clientes['revisor']
        perfil=c.get('/api/auth/perfil').json()
        self.assertEqual(perfil['correo'],'revisor@prueba.local')
        self.assertTrue(any(a['accion']=='inicio_sesion' for a in perfil['actividad']))
        self.assertEqual(c.patch('/api/auth/perfil',json={'nombre':' '}).status_code,422)
        self.assertEqual(c.patch('/api/auth/perfil',json={'nombre':'Revisora Principal','rol':'admin'}).status_code,422)
        self.assertEqual(c.patch('/api/auth/perfil',json={'nombre':'Revisora Principal'}).json()['nombre'],'Revisora Principal')
        self.assertEqual(c.get('/api/auth/usuario').json()['rol'],'revisor')
        with TestClient(sistema.app, headers=ORIGEN) as otro:
            otro.post('/api/auth/ingresar',json={'correo':'revisor@prueba.local','clave':'ClaveParaPrueba99'})
            self.assertGreaterEqual(c.get('/api/auth/perfil').json()['otras_sesiones'],1)
            self.assertEqual(c.post('/api/auth/cerrar-otras').status_code,200)
            self.assertEqual(otro.get('/api/auth/usuario').status_code,401)
        self.assertEqual(c.get('/api/auth/perfil').json()['otras_sesiones'],0)
        c.patch('/api/auth/perfil',json={'nombre':'revisor'})

    def test_32f_aprobar_completas_duplicados_y_reportes(self):
        def lectura_con(numero):
            def leer(contenido):
                ficha, ev, paginas, extra = lectura(contenido)
                return {**ficha, 'numero': numero, 'anio': 2023}, ev, [p.replace('019-2024', numero + '-2023') for p in paginas], extra
            return leer
        subidos = {}
        for etiqueta, numero in (('dup-a', '771'), ('dup-b', '771'), ('unica', '772')):
            with patch('app.leer_pdf', side_effect=lectura_con(numero)):
                r = self.clientes['registro'].post('/api/documentos', files={'archivo': (f'bloque-{etiqueta}.pdf', pdf('bloque-' + etiqueta), 'application/pdf')})
            self.assertEqual(r.status_code, 200, r.text)
            subidos[etiqueta] = r.json()['documento']
        c = self.clientes['revisor']
        self.assertEqual(self.clientes['registro'].post('/api/documentos/aprobar-completas', json={}).status_code, 403)
        duplicados = set(c.get('/api/documentos/pendientes/duplicados').json()['ids'])
        self.assertTrue({subidos['dup-a']['id'], subidos['dup-b']['id']} <= duplicados)
        self.assertNotIn(subidos['unica']['id'], duplicados)
        # Sin retirar copias, los dos con el mismo código quedan como posibles duplicados.
        vista = c.post('/api/documentos/aprobar-completas', json={'aplicar': False, 'retirar_duplicados': False}).json()
        self.assertGreaterEqual(vista['aprobables'], 1); self.assertGreaterEqual(vista['revisar'].get('posible duplicado', 0), 2)
        # Con la opción por defecto, la segunda copia (mismo código, fecha y asunto) va a la papelera y la otra se aprueba.
        vista = c.post('/api/documentos/aprobar-completas', json={'aplicar': False}).json()
        self.assertGreaterEqual(vista['copias'], 1)
        self.assertEqual(c.get('/api/documentos/' + subidos['unica']['id']).json()['estado'], 'pendiente')  # la vista previa no cambia nada
        r = c.post('/api/documentos/aprobar-completas', json={'aplicar': True}).json()
        self.assertGreaterEqual(r['aprobadas'], 2); self.assertGreaterEqual(r['retiradas'], 1)
        self.assertEqual(c.get('/api/documentos/' + subidos['unica']['id']).json()['estado'], 'aprobado')
        estados = sorted(c.get('/api/documentos/' + subidos[k]['id']).json().get('estado', 'eliminado') for k in ('dup-a', 'dup-b'))
        self.assertEqual(estados[0], 'aprobado')
        # Reportes de documentos: solo revisor y administrador, en los tres formatos.
        self.assertEqual(self.clientes['consulta'].get('/api/operaciones/reporte').status_code, 403)
        for formato, inicio in (('xlsx', b'PK'), ('pdf', b'%PDF'), ('csv', b'\xef\xbb\xbfDocumento')):
            r = c.get(f'/api/operaciones/reporte?formato={formato}&anio=2023')
            self.assertEqual(r.status_code, 200, r.text[:200]); self.assertTrue(r.content.startswith(inicio), formato)
        self.assertEqual(c.get('/api/operaciones/reporte?desde=2024-02-01&hasta=2024-01-01').status_code, 422)

    def test_32b_recuperar_contrasena_con_codigo(self):
        c=self.clientes['registro']
        self.assertFalse(c.get('/api/auth/codigo-recuperacion').json()['tiene'])
        # Generarlo pide la contraseña actual: una sesión abierta olvidada no basta.
        self.assertEqual(c.post('/api/auth/codigo-recuperacion',json={'actual':'Equivocada123'}).status_code,403)
        r=c.post('/api/auth/codigo-recuperacion',json={'actual':'ClaveParaPrueba99'})
        self.assertEqual(r.status_code,200,r.text)
        codigo=r.json()['codigo']
        self.assertRegex(codigo,r'^[A-Z2-9]{5}(-[A-Z2-9]{5}){3}$')
        self.assertTrue(c.get('/api/auth/codigo-recuperacion').json()['tiene'])
        with TestClient(sistema.app, headers=ORIGEN) as anonimo:
            malo={'correo':'registro@prueba.local','codigo':'AAAAA-BBBBB-CCCCC-DDDDD','nueva':'RecuperadaSegura55'}
            self.assertEqual(anonimo.post('/api/auth/recuperar',json=malo).status_code,403)
            otro={**malo,'correo':'nadie@prueba.local'}
            self.assertEqual(anonimo.post('/api/auth/recuperar',json=otro).json()['detail'],anonimo.post('/api/auth/recuperar',json=malo).json()['detail'])
            debil={**malo,'codigo':codigo,'nueva':'abcdefghijkl'}
            self.assertEqual(anonimo.post('/api/auth/recuperar',json=debil).status_code,422)
            # Minúsculas y sin guiones también vale; cierra todas las sesiones y el código se gasta.
            bueno={**malo,'codigo':codigo.lower().replace('-',' ')}
            r=anonimo.post('/api/auth/recuperar',json=bueno)
            self.assertEqual(r.status_code,200,r.text)
            self.assertEqual(c.get('/api/auth/usuario').status_code,401)
            self.assertEqual(anonimo.post('/api/auth/recuperar',json=bueno).status_code,403)
            self.assertEqual(anonimo.post('/api/auth/ingresar',json={'correo':'registro@prueba.local','clave':'RecuperadaSegura55'}).status_code,200)
            self.assertEqual(anonimo.post('/api/auth/clave',json={'actual':'RecuperadaSegura55','nueva':'ClaveParaPrueba99'}).status_code,200)
        self.assertEqual(c.post('/api/auth/ingresar',json={'correo':'registro@prueba.local','clave':'ClaveParaPrueba99'}).status_code,200)

    def test_33_fichas_incompletas_y_fechas_del_numero(self):
        from lectura import completar_desde_archivo, extraer_intervinientes
        doc=self.cargar('incompleta-033')
        r=self.aprobar(doc,numero='933',fecha=None,destinatario='',confirmar_incompleta=False)
        self.assertEqual(r.status_code,422); self.assertIn('la fecha y el destinatario',r.json()['detail'])
        r=self.aprobar(doc,numero='933',fecha=None,destinatario='',confirmar_incompleta=True)
        self.assertEqual(r.status_code,200,r.text)
        # Lo confirmado queda guardado: ya no sale en «Fichas incompletas» ni se vuelve a pedir la casilla.
        aprobada=r.json()
        self.assertEqual(aprobada['sin_dato_en_documento']['campos'],['la fecha','el destinatario'])
        r=self.clientes['consulta'].get('/api/documentos',params={'incompletas':'true','pagina':1})
        self.assertNotIn(doc['id'],[d['id'] for d in r.json()['items']])
        r=self.clientes['admin'].put('/api/documentos/'+doc['id']+'/ficha',json={**aprobada['ficha'],'asunto':'ASUNTO REVISADO OTRA VEZ',
            'version':aprobada['version'],'observacion':'Se corrige solo el asunto tras revisar el PDF.'})
        self.assertEqual(r.status_code,200,r.text)
        self.assertEqual(r.json()['sin_dato_en_documento']['campos'],['la fecha','el destinatario'])
        # Si después se escribe el dato, la confirmación de ese campo desaparece.
        corregida=r.json()
        r=self.clientes['admin'].put('/api/documentos/'+doc['id']+'/ficha',json={**corregida['ficha'],'fecha':'2024-05-02',
            'version':corregida['version'],'observacion':'Se encontró la fecha en el sello del PDF.'})
        self.assertEqual(r.status_code,200,r.text)
        self.assertEqual(r.json()['sin_dato_en_documento']['campos'],['el destinatario'])
        # Un acuerdo no lleva destinatario: solo falta la fecha.
        from app import datos_faltantes
        self.assertEqual(datos_faltantes({'tipo':'Acuerdo','fecha':None,'destinatario':''}),['la fecha'])
        # La CARTA N° 127-2024 dice «23 de abril del 2023»: se usa el año del número.
        ficha,evidencia={'tipo':'Carta','numero':'127','anio':2024,'fecha':'2023-04-23'},{}
        completar_desde_archivo(ficha,evidencia,'CARTA N° 127-2024-G.M-MDT.pdf','CARTA N° 127-2024-G.M-MDT.pdf')
        self.assertEqual(ficha['fecha'],'2024-04-23'); self.assertIn('dice «2023»',evidencia['fecha']['origen'])
        # Destinatario sin «SEÑOR:» debajo del número, y bloque «Á :» de carta múltiple.
        ficha={}
        extraer_intervinientes('Tamburco, 17 de Junio del 2024\nCARTA N*202-2024-G.M-MDT.\nCPC. ZARAIN VILA BALLON ont\n'
                               'JEFE DE LA UNIDAD DE LOGÍSTICA DE LA MDT.\nPresente.-\nASUNTO : REQUERIMIENTO',ficha,{})
        self.assertTrue(ficha['destinatario'].startswith('CPC. ZARAIN VILA BALLON'))
        self.assertIn('JEFE DE LA UNIDAD DE LOGÍSTICA',ficha['destinatario'])
        ficha={}
        extraer_intervinientes('CARTA MÚLTIPLE N? 048 - 2024\nÁ : ABOG. MARCOS E. SUAREZ VALDIVIA\nASESOR LEGAL EXTERNO\n'
                               'CPC. JERICÓ MADERA DORADO\nJEFE DE LA UNIDAD DE CONTABILIDAD\nASUNTO : CONVOCA',ficha,{})
        self.assertEqual(len(ficha['destinatario'].split('; ')),2)

    def test_34_fechas_con_digitos_confundidos_por_el_ocr(self):
        from lectura import fecha_documental, fecha_cabecera
        casos={'Tamburco, 0Í de marzo del 2024.':'2024-03-01','Tamburco, Dl de marzo del 2024.':'2024-03-01',
               ':Tamburco, 3D de octubre del 2024.':'2024-10-30','Tamburco, Z6 de marzo del 2024.':'2024-03-26',
               'Tamburca, ll de Junio del 2024,':'2024-06-11','Tamburco, 05 dexjulio del 2924.':'2024-07-05',
               'Tamburco, 0l de marzo del 2074.':'2024-03-01',
               # El «1» del día leído como «(» o «[» en letra estrecha (CARTA MÚLTIPLE 034: «18 de Julio»).
               'FECHA — : Tamburco, (8 de Julio del 2024.':'2024-07-18','Tamburco, [5 de Marzo del 2024':'2024-03-15',
               'Tamburco, (2 de marzo del 2074.':'2024-03-12'}
        for linea,esperada in casos.items():
            self.assertEqual(fecha_documental(linea,2024),esperada,linea)
        # Un año real distinto (una ley citada) no se cambia por el del documento.
        self.assertEqual(fecha_documental('Ley N* 30305 de fecha 10 de marzo de 2015',2024),'2015-03-10')
        # Carta múltiple: la fecha va rotulada debajo del ASUNTO; el «Fecha:» del sello no cuenta.
        f,e={'anio':2024},{}
        fecha_cabecera('CARTA MÚLTIPLE N° 006-2024-MDT/GM\nA : ING. JULIO DUEÑAS DURAN\nASUNTO : CITA\nFECHA\n'
                       ': Tamburco, 0Í de marzo del 2024.\nPor medio del presente',f,e)
        self.assertEqual(f['fecha'],'2024-03-01')
        f,e={'anio':2024},{}
        fecha_cabecera('Tamburco, 09 de Agosto del 2024.\nRECIBIDO\nFecha:..1.2 AGO\nCONFORMIDAD N* 071-2024',f,e)
        self.assertEqual(f['fecha'],'2024-08-09')
        # Acuerdo con la cabecera ilegible: fecha de la sesión si coincide el mes legible.
        texto=('Tamburco, Jorge abril del:2024.\nACUERDO DE CONCEJO N° 0028-2024-MDT/CM\nVISTO:\n'
               'El Acta de Sesión Ordinaria de Concejo Municipal N*08 de fecha 1 9 de abril del 2024,\n'
               'el Informe de fecha 22 de marzo del 2024')
        f,e={'anio':2024},{}
        fecha_cabecera(texto,f,e)
        self.assertEqual(f['fecha'],'2024-04-19'); self.assertIn('sesión',e['fecha']['origen'])
        f,e={'anio':2024},{}
        fecha_cabecera(texto.replace('Jorge abril','Jorge mayo'),f,e)
        self.assertNotIn('fecha',f)

    def test_35_buscar_faltantes_en_ficha_aprobada(self):
        doc=self.cargar('faltantes-035')
        r=self.aprobar(doc,numero='935',fecha=None,destinatario='',confirmar_incompleta=True)
        self.assertEqual(r.status_code,200,r.text)
        texto=('Tamburco, 0Í de marzo del 2024.\nCARTA N° 935-2024-G.M-MDT.\nSEÑOR(A):\nCPC. EVELIA MORA SIERRA\n'
               'JEFE DE LA DIRECCIÓN DE PLANEAMIENTO Y PRESUPUESTO\nPresente.-\nASUNTO : REMITE')
        with conexion() as sql:
            sql.execute("UPDATE documentos SET datos=JSON_SET(datos,'$.paginas',JSON_ARRAY(%s),'$.ficha.anio',2024) WHERE id=%s",(texto,doc['id']))
        r=self.clientes['admin'].post('/api/documentos/'+doc['id']+'/faltantes')
        self.assertEqual(r.status_code,200,r.text)
        datos=r.json()
        self.assertEqual(datos['valores']['fecha'],'2024-03-01')
        self.assertTrue(datos['valores']['destinatario'].startswith('CPC. EVELIA MORA SIERRA'))
        self.assertEqual(datos['siguen_faltando'],[])
        # Solo propone: la ficha guardada sigue igual hasta «Guardar corrección».
        self.assertIsNone(self.clientes['admin'].get('/api/documentos/'+doc['id']).json()['ficha']['fecha'])
        self.assertEqual(self.clientes['consulta'].post('/api/documentos/'+doc['id']+'/faltantes').status_code,403)

    def test_36_mes_abreviado_del_fechador(self):
        from lectura import mes_sello
        for palabra,mes in {'FEB':2,'FER':2,'F£B.':2,'SET':9,'AGO.':8,'DIC':12,'0CT':10}.items():
            self.assertEqual(mes_sello(palabra),mes,palabra)
        for palabra in ('CARGA.','Gettión','MAX','25','Fecha'):
            self.assertIsNone(mes_sello(palabra),palabra)

    def test_39_fecha_con_ia_solo_si_los_recortes_coinciden(self):
        from PIL import Image
        from lectura import fecha_con_ia
        pagina=Image.new('RGB',(2480,3508),'white')
        def lector(respuestas):
            cola=list(respuestas)
            return lambda imagen: cola.pop(0)
        # Dos o más recortes con la misma fecha: se acepta.
        self.assertEqual(fecha_con_ia(pagina,2024,lector(['Tamburco, 29 de noviembre de 2024','Tamburco','Tamburco 29 de Noviembre del 2024','']))[0],'2024-11-29')
        # Recortes que no coinciden (la IA leyó el fechador en uno): no se acepta nada.
        self.assertEqual(fecha_con_ia(pagina,2024,lector(['Tamburco, 08 de Mayo del 2024','Tamburco, 09 de Mayo del 2024','Tamburco, 09 de Mayo del 2024','Tamburco']))[0],None)
        # Tres coinciden frente a una sola distinta: se acepta la mayoritaria.
        self.assertEqual(fecha_con_ia(pagina,2024,lector(['Tamburco, 31 de Enero del 2024','Tamburco, 31 de Mayo del 2024','Tamburco, 31 de Enero del 2024','Tamburco, 31 de enero de 2024']))[0],'2024-01-31')
        # Una sola lectura no basta.
        self.assertEqual(fecha_con_ia(pagina,2024,lector(['Tamburco, 31 de Enero del 2024','','Tamburco','']))[0],None)
        # Año distinto del número del documento: fecha inventada por el modelo (CARTA MÚLTIPLE 045), no se acepta.
        self.assertEqual(fecha_con_ia(pagina,2024,lector(['Tamburco, 15 de octubre de 2023']*4))[0],None)
        # IA apagada u ocupada: sin fecha y sin error.
        def apagada(imagen): raise RuntimeError('sin IA')
        self.assertEqual(fecha_con_ia(pagina,2024,apagada),(None,''))

    def test_38_fecha_de_linea_tapada_por_el_sello(self):
        from lectura import fecha_suelta
        casos={'Tamburge..30.de-Mavo del 2024':'2024-05-30','Tamburco, 02- de Mayo del 2024':'2024-05-02',
               'Tamburco, 13 de.Diciembre del2024_—':'2024-12-13','Tamburgo,-30.de- Mayo del 2024':'2024-05-30',
               'Tamburco, Z9 de Octubre':'2024-10-29'}
        for linea,esperada in casos.items():
            self.assertEqual(fecha_suelta(linea,2024),esperada,linea)
        for linea in ('Tamburgp=29 desscridase del2o91__','Tamburse_21 4 RAR','Tamburco; 92-de-Mayo-del-2024'):
            self.assertIsNone(fecha_suelta(linea,2024),linea)

    def test_38c_certificado_con_numero_suelto_y_pdf_escaneado(self):
        # Certificados 2025 cargados como «Scan2026….pdf»: sin código «N° 061-2025-…»; el tipo es el título
        # y el número el «N*061» impreso junto a él. Los «N°» del cuerpo (DNI, informe citado) no cuentan.
        from lectura import completar_desde_archivo, sugerir
        pagina=('N*061\n\nCERTIFICADO DOMICILIARIO\n\nGERENCIA MUNICIPAL DE LA MUNICIPALIDAD DISTRITAL\n'
                'DE TAMBURCO QUE SUSCRIBE CERTIFICA QUE:\n\nLA SRA. ADELA FLORES ARRENDO IDENTIFICADA CON DNI\n'
                'N*42159031, Y EL SR. JORGE GONZALES FRANCO IDENTIFICADO CON\nDNI N*42354821, SE CONSTATÓ QUE LOS '
                'MENCIONADOS RECURRENTES\nTIENEN SU DOMICILIO EN LA AV. GARCILAZO DE LA VEGA S/N\n'
                'INFORME —N*041-2025-HAH/PM-MDT, POLICÍA MUNICIPAL\n\nTAMBURCO, 30 DE DICIEMBRE DEL 2025\n')
        def leer(texto):
            ficha,evidencia=sugerir([texto])
            return completar_desde_archivo(ficha,evidencia,'Scan20261202090409.pdf','CERTIFICADO DOMICILIARIO/Scan20261202090409.pdf',[texto])
        ficha,_=leer(pagina)
        self.assertEqual((ficha.get('tipo'),ficha.get('numero'),ficha.get('anio')),('Certificado domiciliario','061',2025))
        self.assertIn('ADELA FLORES ARRENDO',ficha.get('destinatario',''))
        self.assertEqual(leer(pagina.replace('N*061','N*0S0'))[0].get('numero'),'050')   # S leída en vez de 5
        self.assertEqual(leer(pagina.replace('N*061','N” 009'))[0].get('numero'),'009')
        # Sin el «N°» junto al título: el número queda vacío (no se toma el del DNI ni el del informe).
        self.assertIsNone(leer(pagina.replace('N*061\n',''))[0].get('numero'))
        # Título ilegible por un sello: la fórmula del certificado identifica el tipo.
        ficha,evidencia=leer(pagina.replace('CERTIFICADO DOMICILIARIO\n','A A A O ere\n'))
        self.assertEqual(ficha.get('tipo'),'Certificado domiciliario')
        self.assertTrue(evidencia['tipo'].get('requiere_revision'))
        # Lo expide la Gerencia: siempre emitido, aunque falte la firma legible.
        self.assertEqual(leer(pagina)[0].get('movimiento'),'Emitido')
        # «N? 0083» con el PDF «CERTIFICADO Nª 08.pdf»: vale el número del nombre, marcado para verificar.
        texto=pagina.replace('N*061','N? 0083')
        ficha,evidencia=sugerir([texto])
        ficha,evidencia=completar_desde_archivo(ficha,evidencia,'CERTIFICADO Nª 08.pdf','CERTIFICADOS DOMICILIARIOS/CERTIFICADO Nª 08.pdf',[texto])
        self.assertEqual(ficha.get('numero'),'008')
        self.assertTrue(evidencia['numero'].get('requiere_revision'))
        # La segunda línea del lema no es el título del documento.
        from titulos import LEMA
        self.assertTrue(LEMA.search('de la Economía Peruana”'))
        self.assertFalse(LEMA.search('DE LA ECONOMIA Y FINANZAS INFORME'))

    def test_38b_mes_con_letra_borrada_por_el_sello(self):
        # Carta 095-2025: el sello borró la «r» de «Marzo». «mazo» está a un error de «marzo» y de «mayo»,
        # pero solo «marzo» contiene todas sus letras en orden. Si ambos las contienen, no se adivina.
        from lectura import DIA_DE_MES, fecha_suelta, mes_ocr, normalizar
        self.assertEqual(mes_ocr('mazo'),3)
        self.assertEqual(mes_ocr('mayo'),5)
        self.assertEqual(mes_ocr('mrzo'),3)
        self.assertIsNone(mes_ocr('juio'))   # junio o julio
        self.assertIsNone(mes_ocr('manos'))
        self.assertEqual(fecha_suelta('Tamburco, 27 de Mazo del Ao',2025),'2025-03-27')
        # La línea se ubica por «día de mes» aunque el sello tape «Tamburco».
        self.assertEqual(DIA_DE_MES.search(normalizar('O, 27 de Marzo del 20455'))[1],'27')
        self.assertIsNone(DIA_DE_MES.search(normalizar('27 MAR 2025')))   # fecha del sello: no es la línea

    @unittest.skipUnless(tesseract_ejecutable() and Path('C:/Windows/Fonts/arialbd.ttf').is_file(), 'Requiere Tesseract y Arial')
    def test_37_fecha_del_sello_de_recepcion(self):
        from PIL import Image, ImageDraw, ImageFont
        from lectura import fecha_sello
        pagina=Image.new('RGB',(2480,3508),'white')
        dibujo=ImageDraw.Draw(pagina)
        dibujo.text((300,1100),'CARTA N° 071-2024-G.M-MDT.',fill='black',font=ImageFont.truetype('C:/Windows/Fonts/arialbd.ttf',60))
        dibujo.rectangle((1750,560,2350,980),outline=(40,40,170),width=6)
        dibujo.text((1800,600),'RECIBIDO',fill=(40,40,170),font=ImageFont.truetype('C:/Windows/Fonts/arialbd.ttf',70))
        dibujo.text((1850,740),'26 FEB 2024',fill=(200,30,40),font=ImageFont.truetype('C:/Windows/Fonts/arialbd.ttf',80))
        self.assertEqual(fecha_sello(pagina,tesseract_ejecutable(),2024),('2024-02-26','26 FEB 2024'))
        # Con su propia línea «Tamburco, …» junto al sello, la fecha del fechador (recepción) no se usa.
        dibujo.text((1150,600),'Tamburco, 25 de',fill='black',font=ImageFont.truetype('C:/Windows/Fonts/arial.ttf',50))
        self.assertEqual(fecha_sello(pagina,tesseract_ejecutable(),2024),(None,''))
        # Sin sello de color no se inventa una fecha.
        self.assertEqual(fecha_sello(Image.new('RGB',(2480,3508),'white'),tesseract_ejecutable(),2024),(None,''))

    @classmethod
    def tearDownClass(cls):
        for cliente in cls.clientes.values(): cliente.close()


def tearDownModule():
    """Al terminar (con «python test_gestion.py» o con «python -m unittest»): borra solo las bases creadas
    en ESTA ejecución, con prefijo de pruebas, y la carpeta temporal."""
    with conexion(base=False) as sql:
        for nombre in (BASE_RESTAURADA, BASE_PRUEBA):
            assert nombre.startswith('archivo_test_') and len(nombre) < 64
            sql.execute(f'DROP DATABASE IF EXISTS `{nombre}`')
    TEMPORAL.cleanup()


if __name__ == '__main__':
    resultado = unittest.main(exit=False, verbosity=2).result
    raise SystemExit(0 if resultado.wasSuccessful() else 1)
