import io
import os
import re
import shutil
import subprocess
import tempfile
import time
import unicodedata
from datetime import date
from pathlib import Path
from threading import Lock
from titulos import desde_pdf, desde_tsv

from pypdf import PdfReader

TIPOS = ("Carta", "Memorando múltiple", "Memorando", "Informe", "Oficio", "Resolución", "Acuerdo", "Contrato", "Otro")
PATRON_TIPOS = "|".join(map(re.escape, (*TIPOS[:-1], "Memorándum", "Memorándum múltiple", "Memorandum", "Resolucion")))
ENCABEZADO = re.compile(
    rf"^\s*(?:FE\s+DE\s+ERRATAS\s*[:\-]?\s*)?({PATRON_TIPOS})(?:\s+DE\s+(?:ALCALD[IÍ]A|GERENCIA(?:\s+MUNICIPAL)?|CON[CS]EJO(?:\s+MUNICIPAL)?))?"
    r"\s+N(?:[ÚU]MERO|[.°ºoOª?*\s])*\s*[:.]?\s*(\d{1,8}(?:-[A-Za-z]{1,4})?)\s*[-–]\s*((?:19|[2-9]\d)\d{2})"
    r"((?:\s*[-–/]\s*[\w.]+)*)", re.I,
)
ETIQUETAS = {
    "asunto": r"asunto",
    "remitente": r"de|remitente",
    "destinatario": r"para|a|destinatario",
    "fecha": r"fecha",
    "presentado_por": r"presentado\s+por",
}
MESES = "enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre diciembre".split()
MAX_PAGINAS = 100
MAX_TEXTO_PAGINA = 12000
MAX_TEXTO_TOTAL = 180000
MAX_SEGUNDOS_LECTURA = 45
PDFIUM_LOCK = Lock()


def normalizar(texto):
    return "".join(c for c in unicodedata.normalize("NFD", texto.casefold()) if not unicodedata.combining(c))


def fecha_documental(texto):
    if partes := re.fullmatch(r"(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})", texto):
        dia, mes, anio = map(int, partes.groups())
        return date(anio, mes, dia).isoformat()
    if partes := re.search(r"\b(\d{1,2})\s+de\s+(" + "|".join(MESES) + r")\s+de(?:l)?\s+(\d{4})\b", normalizar(texto)):
        dia, mes, anio = partes.groups()
        return date(int(anio), MESES.index(mes) + 1, int(dia)).isoformat()
    return date.fromisoformat(texto).isoformat()


def sugerir(paginas):
    ficha, evidencia = {}, {}
    # La ficha pertenece al documento principal (primera pagina).
    # Los encabezados y destinatarios de anexos no deben completar sus campos.
    for numero, pagina in enumerate(paginas[:1], 1):
        if 'asunto' not in ficha:
            asunto, fuente = extraer_asunto(pagina)
            if asunto:
                ficha['asunto'] = asunto
                evidencia['asunto'] = {'pagina': numero, 'linea': fuente}
        en_cabecera = True
        for linea in pagina.splitlines():
            if re.match(r'^\s*(?:SE[ÑN]OR|ASUNTO|REF\b|REFERENCIA|PRESENTE|A\s*:|DE\s*:)', linea, re.I):
                en_cabecera = False
            if en_cabecera and "tipo" not in ficha and (hallazgo := ENCABEZADO.match(linea)):
                tipo, correlativo, anio, siglas = hallazgo.groups()
                clave = normalizar(tipo).replace("memorandum", "memorando")
                tipo = next(valor for valor in TIPOS if normalizar(valor) == clave)
                ficha.update(tipo=tipo, numero=correlativo, anio=int(anio), siglas=re.sub(r"\s*[-–]\s*", "-", siglas).lstrip("-"))
                for campo in ("tipo", "numero", "anio", "siglas"):
                    if ficha[campo]:
                        evidencia[campo] = {"pagina": numero, "linea": linea.strip()[:500]}
            if numero == 1 and "fecha" not in ficha and re.match(r"^\s*tamburco\s*[,;]", linea, re.I):
                try:
                    ficha["fecha"] = fecha_documental(linea.strip())
                    evidencia["fecha"] = {"pagina": numero, "linea": linea.strip()[:500]}
                except ValueError:
                    pass
            for campo, etiquetas in ETIQUETAS.items():
                if campo in ficha:
                    continue
                match = re.match(rf"^\s*(?:{etiquetas})\s*:\s*(.+)$", linea, re.I)
                if match:
                    valor = match[1].strip()[:500]
                    if campo == "fecha":
                        try:
                            valor = fecha_documental(valor)
                        except ValueError:
                            continue
                    ficha[campo] = valor
                    evidencia[campo] = {"pagina": numero, "linea": linea.strip()[:500]}
    if not ficha.get('asunto') and paginas:
        # Si el OCR omite la etiqueta, conserva una accion explicita del cuerpo.
        # Sigue siendo una sugerencia: se muestra su fuente para revision humana.
        texto = re.sub(r'\s+', ' ', paginas[0])
        accion = re.search(r'\b(remitir\s+certificaci[oó]n\s+de\s+cr[eé]dito\s+presupuestal)(?:\s*\(CCP\))?', texto, re.I)
        if accion:
            ficha['asunto'] = accion[1]
            evidencia['asunto'] = {'pagina': 1, 'origen': 'Sugerencia del cuerpo del documento; confirmar', 'linea': accion[0]}
    if paginas:
        extraer_intervinientes(paginas[0], ficha, evidencia)
    return ficha, evidencia


def extraer_intervinientes(texto, ficha, evidencia):
    lineas = [linea.strip() for linea in texto.splitlines() if linea.strip()]
    for i, linea in enumerate(lineas):
        if not ficha.get('destinatario') or re.match(r'^(?:A|PARA|DESTINATARIO)\s*:', linea, re.I):
            etiqueta = re.match(r'^(?:SE[ÑN]OR(?:\(A\)|A|ES)?|DESTINATARIO|PARA|A)\s*[:.\-]\s*(.*)$', linea, re.I)
            if etiqueta:
                valores = [etiqueta[1]] if etiqueta[1] else []
                for siguiente in lineas[i + 1:i + 4]:
                    if re.match(r'^(?:PRESENTE|ASUNTO|REF|FECHA|CARTA|OFICIO|DE)\b', siguiente, re.I):
                        break
                    # No incluir sellos u otras etiquetas como si fueran personas.
                    if re.match(r'^(?:MUNICIPALIDAD|RECIBIDO|FIRMA|FOLIO)\b', siguiente, re.I):
                        break
                    valores.append(siguiente)
                    if len(valores) >= 2:
                        break
                if valores:
                    ficha['destinatario'] = ' · '.join(valores)[:500]
                    evidencia['destinatario'] = {'pagina': 1, 'linea': '\n'.join([linea, *valores])[:500]}
        if not ficha.get('remitente') and re.match(r'^ATENTAMENTE\b', linea, re.I):
            for j in range(i + 1, min(i + 9, len(lineas))):
                nombre = lineas[j]
                if re.match(r'^(?:CPC[C.]?|CCC\.?|CPCC\.?|ABOG\.?|ING\.?|LIC\.?|ECON\.?|DR\.?|SR\.?)\s+', nombre, re.I) and len(nombre.split()) >= 3:
                    ficha['remitente'] = nombre[:500]
                    evidencia['remitente'] = {'pagina': 1, 'origen': 'Firma del documento; verificar lectura OCR', 'linea': '\n'.join(lineas[j:j + 2])[:500]}
                    break
        if not ficha.get('fecha') and re.search(r'\btamburco\b', linea, re.I) and i < 20:
            try:
                ficha['fecha'] = fecha_documental(linea)
                evidencia['fecha'] = {'pagina': 1, 'linea': linea[:500]}
            except ValueError:
                pass


def completar_personas_documento(ficha, evidencia, paginas):
    """Campos explícitos del documento principal; no tomar personas de antecedentes."""
    primera, _ = sugerir([paginas[0]]) if paginas else ({}, {})
    identidad=(primera.get('tipo'), str(primera.get('numero','')).lstrip('0'))
    for numero, pagina in enumerate(paginas,1):
        if numero>1:
            cabecera,_=sugerir([pagina])
            nueva=(cabecera.get('tipo'),str(cabecera.get('numero','')).lstrip('0'))
            if cabecera.get('tipo') and identidad[0] and nueva!=identidad: break
            if re.match(r'^\s*ANEXO\b',pagina,re.I): break
        lineas=[l.strip() for l in pagina.splitlines() if l.strip()]
        for i,linea in enumerate(lineas):
            for campo,etiqueta in (('remitente',r'DE|REMITENTE'),('presentado_por',r'PRESENTADO\s+POR|PRESENTANTE'),('ubicacion_fisica',r'UBICACI[ÓO]N\s+F[IÍ]SICA')):
                if ficha.get(campo): continue
                m=re.match(rf'^(?:{etiqueta})\s*[:：]\s*(.*)$',linea,re.I)
                if not m: continue
                valor=m[1].strip()
                if not valor and i+1<len(lineas):
                    candidata=lineas[i+1]
                    if not re.match(r'^(?:ASUNTO|REF|FECHA|PARA|A|DE)\s*[:：]',candidata,re.I): valor=candidata
                if valor:
                    ficha[campo]=valor[:200 if campo=='ubicacion_fisica' else 500]
                    evidencia[campo]={'pagina':numero,'linea':linea+' '+valor,'origen':'Etiqueta explícita del documento'}
        # La firma puede estar en la última página del documento principal.
        if not ficha.get('remitente') and re.search(r'(?im)^\s*ATENTAMENTE\b',pagina):
            temporal={}; fuentes={}; extraer_intervinientes(pagina,temporal,fuentes)
            if temporal.get('remitente'):
                ficha['remitente']=temporal['remitente']; evidencia['remitente']={**fuentes['remitente'],'pagina':numero}
        if numero==1 and not ficha.get('remitente'):
            texto='\n'.join(lineas)
            autoridad=re.search(r'POR\s+CUANTO\s+(?:EL\s+)?(ALCALDE\s+DE\s+LA\s+MUNICIPALIDAD[^\n]+)',texto,re.I)
            if autoridad:
                ficha['remitente']=autoridad[1].strip(' –-')[:500]
                evidencia['remitente']={'pagina':1,'linea':autoridad[0],'origen':'Autoridad emisora del encabezado; no indica nombre personal'}
        if not ficha.get('destinatario'):
            seccion=re.search(r'(?im)^\s*(?:SE\s+)?(?:ACUERDA|RESUELVE)\s*:',pagina)
            if seccion:
                texto=' '.join(pagina[seccion.end():].split())
                destino=re.search(r'\b(?:ORDENAR|NOTIFICAR|COMUNICAR|REMITIR)\s+(?:a\s+la|a\s+los|al|a)\s+(.+?)(?=,|\s+el\s+estricto|\s+para\s+su|\s+ART[IÍ]CULO|\.|$)',texto,re.I)
                if destino and len(destino[1])>=8:
                    ficha['destinatario']=destino[1].strip()[:500]
                    evidencia['destinatario']={'pagina':numero,'linea':destino[0][:500],'origen':'Destinatario explícito de la parte resolutiva'}


def extraer_asunto(texto):
    """Extrae el asunto explicito, sin resumir ni inventar el contenido."""
    lineas = texto.splitlines()
    for indice, linea in enumerate(lineas):
        match = re.match(r'^\s*(?:[^\w\n]*[a-zA-Z]{1,2}\s+|[\W_]+)?A\s*S\s*U\s*N\s*T\s*O\b\s*(?:[:：.\-–—]+\s*)?(.*)$', linea, re.I)
        if not match:
            continue
        # OCR puede separar etiqueta, ruido y valor en bloques distintos.
        if not match[1].strip():
            for desplazamiento, candidata in enumerate(lineas[indice + 1:indice + 7], 1):
                if re.match(r'^\s*(?:REF\b|REFERENCIA\b|FECHA\b)', candidata, re.I):
                    break
                valor_separado = re.match(r'^\s*[:：]\s*(\S.*)$', candidata)
                if valor_separado:
                    reconstruido = ['ASUNTO: ' + valor_separado[1], *lineas[indice + desplazamiento + 1:]]
                    return extraer_asunto('\n'.join(reconstruido))
        partes = [match[1].strip()] if match[1].strip() else []
        for siguiente in lineas[indice + 1:indice + 7]:
            valor = siguiente.strip()
            if not valor:
                if partes:
                    break
                continue
            if re.match(r'^(?:[a-zA-Z]{1,2}\s+)?(?:REF(?:ERENCIA)?\b|FECHA\b|DE\s*[:.]|PARA\s*[:.]|A\s*[:.]|ANEXO\b|ADJUNTO\b|ATENTAMENTE\b|POR\s+MEDIO\b|TENGO\b|ME\s+DIRIJO\b|ES\s+GRATO\b|PRESENTE\b|[-_=]{3})', valor, re.I):
                break
            partes.append(valor)
            if len(partes) >= 4:
                break
        asunto = re.sub(r'\s+', ' ', ' '.join(partes)).strip()[:500]
        if asunto:
            return asunto, (linea.strip() + ' ' + asunto)[:500]
    return '', ''


def completar_desde_archivo(ficha, evidencia, original, origen, paginas=(), permitir_contexto=False):
    sugerencia, _ = sugerir([Path(original).stem])
    for campo in ("tipo", "numero", "anio", "siglas"):
        if not ficha.get(campo) and sugerencia.get(campo):
            ficha[campo] = sugerencia[campo]
            evidencia[campo] = {"origen": "Nombre del PDF", "linea": original}
        elif ficha.get(campo) and sugerencia.get(campo):
            def canon(valor):
                clave=re.sub(r'[^a-z0-9]','',normalizar(str(valor)))
                return clave.lstrip('0') or '0' if campo=='numero' else clave
            if canon(ficha[campo]) != canon(sugerencia[campo]):
                evidencia.setdefault(campo,{})['requiere_revision']=True
                evidencia[campo]['motivo']='El nombre del archivo y la lectura del PDF no coinciden; verifica el original.'
    carpetas = re.split(r"[/\\]", origen)[:-1]
    for carpeta in reversed(carpetas):
        match = re.search(r"\b(recibid[oa]s?|emitid[oa]s?)\b", normalizar(carpeta))
        if match and not ficha.get("movimiento"):
            ficha["movimiento"] = "Recibido" if match[1].startswith("recibid") else "Emitido"
            evidencia["movimiento"] = {"origen": "Carpeta de origen", "linea": carpeta}
            break
    if ficha.get('tipo') in ('Acuerdo', 'Resolución') and paginas and not ficha.get('asunto'):
        # No confundir normas citadas en VISTO/CONSIDERANDO con la decisión.
        for numero, pagina in enumerate(paginas, 1):
            texto='\n'.join(pagina.splitlines())
            seccion=re.search(r'(?im)^\s*(?:SE\s+)?(?:ACUERDA|RESUELVE)\s*[:.-]?\s*',texto)
            inicio=seccion.end() if seccion else 0
            articulo=re.search(r'(?im)^\s*ART[IÍ]CULO\s+(?:PRIMER[O0]|[ÚU]NICO|1(?:[.°º])?)\b[.°º:–\-\s]*',texto[inicio:])
            if articulo:
                comienzo=inicio+articulo.end()
                fin=re.search(r'(?im)^\s*(?:ART[IÍ]CULO\s+(?:SEGUNDO|TERCERO|CUARTO|2)|REG[IÍ]STRESE|COMUN[IÍ]QUESE)\b',texto[comienzo:])
                contenido=texto[comienzo:comienzo+fin.start() if fin else len(texto)]
                asunto=' '.join(contenido.split()).strip(' .:-')[:500]
                if asunto:
                    ficha['asunto']=asunto
                    evidencia['asunto']={'pagina':numero,'linea':asunto,'origen':'Parte resolutiva del documento'}
                    break
        if not ficha.get('asunto'):
            evidencia['asunto']={'pagina':1,'origen':'Asunto no identificado en el PDF',
                'linea':'No se encontró una etiqueta ASUNTO ni el artículo de decisión. Comprueba si faltan páginas de la parte resolutiva.',
                'requiere_revision':True,'no_identificado':True}
    if permitir_contexto and not ficha.get('asunto'):
        for numero, pagina in enumerate(paginas,1):
            texto='\n'.join(pagina.splitlines())
            visto=re.search(r'(?im)^\s*VIST[OA]S?\s*[:.-]\s*',texto)
            if not visto:
                continue
            bloque=texto[visto.end():]
            fin=re.search(r'(?im)^\s*(?:CONSIDERANDO|(?:SE\s+)?ACUERDA|(?:SE\s+)?RESUELVE)\s*[:.-]',bloque)
            if fin: bloque=bloque[:fin.start()]
            literal=' '.join(bloque.split()).strip(' .:-')
            literal=re.split(r',\s*(?:contando|con la participaci[oó]n|ante la presencia)|[.;](?:\s|$)',literal,1,flags=re.I)[0].strip()
            if len(literal)>=25:
                # Extracto literal del contexto; no es la decisión ausente del PDF.
                ficha['asunto']=literal[:500]
                evidencia['asunto']={'pagina':numero,'linea':literal[:500],
                    'origen':'Extracto del apartado VISTO; sugerencia de contexto',
                    'requiere_revision':True,'contextual':True}
                break
    completar_personas_documento(ficha, evidencia, paginas)
    identificar_movimiento(ficha, evidencia, paginas, origen)
    return ficha, evidencia


def identificar_movimiento(ficha, evidencia, paginas, origen):
    """Movimiento relativo a Gerencia; un sello de recepcion no define el sentido."""
    senales = []
    # La sigla debe pertenecer al codigo principal, nunca a una referencia.
    primera, pruebas = sugerir([paginas[0]]) if paginas else ({}, {})
    codigo = primera.get('siglas') or ficha.get('siglas', '')
    codigo_normalizado = re.sub(r'g\s*\.\s*m\s*\.?', 'gm', normalizar(codigo))
    if re.search(r'(?:^|[^a-z0-9])gm(?:$|[^a-z0-9])', codigo_normalizado):
        ficha['movimiento'] = 'Emitido'
        evidencia['movimiento'] = {'origen': 'Sigla GM del codigo principal: emitido por Gerencia',
            'linea': pruebas.get('siglas', {}).get('linea') or codigo}
        return
    tipo_principal=primera.get('tipo') or ficha.get('tipo')
    codigo_compacto=re.sub(r'[^a-z]','',codigo_normalizado)
    if tipo_principal=='Acuerdo' or codigo_compacto in ('mdtcm','cmmdt','mdial','mdtal','almdt'):
        ficha['movimiento']='Recibido'
        evidencia['movimiento']={'origen':'Código principal sin GM, emitido por Concejo o Alcaldía: recibido en Gerencia',
            'linea':pruebas.get('siglas',{}).get('linea') or codigo}
        return
    # Dependencias distintas de GM: recibido por Gerencia, aunque esté en una carpeta errónea.
    codigo_unidad = codigo_normalizado
    if paginas and not codigo_unidad:
        for linea in paginas[0].splitlines():
            if re.match(r'^\s*(?:INFORME|CARTA|OFICIO|MEMORANDO)\s+N', linea, re.I):
                codigo_unidad = normalizar(linea)
                break
    if re.search(r'\b(?:sgodur|rrhh|sgatr|sgdesc)\b', codigo_unidad):
        ficha['movimiento'] = 'Recibido'
        evidencia['movimiento'] = {'origen': 'Código principal de otra dependencia: recibido por Gerencia',
                                  'linea': pruebas.get('siglas', {}).get('linea') or codigo_unidad}
        return
    if paginas:
        primera, pruebas = sugerir([paginas[0]])
        siglas = re.sub(r'[^a-z]', '', normalizar(primera.get('siglas', '')))
        destinatario = normalizar(primera.get('destinatario', ''))
        firma = normalizar(primera.get('remitente', ''))
        texto = normalizar(paginas[0])
        # Solo considerar cargo en el bloque de cierre, nunca menciones del cuerpo.
        cierre = texto.split('atentamente', 1)[-1] if 'atentamente' in texto else ''
        firma_gerencia = bool(re.search(r'\bgerente\s+municipa[l]?\b', cierre[:650]))
        codigo_gerencia = siglas in ('gmmdt', 'mdtgm')
        destino_gerencia = bool(re.search(r'\b(?:gerencia\s+municipal|gerente\s+(?:municipal|de\s+la\s+municipalidad))\b', destinatario))
        if codigo_gerencia or firma_gerencia:
            senales.append(('Emitido', 'Codigo o firma de Gerencia Municipal',
                pruebas.get('siglas', {}).get('linea') or ficha.get('siglas', '')))
        if destino_gerencia:
            senales.append(('Recibido', 'Dirigido a Gerencia Municipal', primera['destinatario']))
    if not senales:
        carpetas = re.split(r'[/\\]', origen)[:-1]
        for carpeta in reversed(carpetas):
            coincidencia = re.search(r'\b(recibid[oa]s?|emitid[oa]s?)\b', normalizar(carpeta))
            if coincidencia:
                senales.append(('Recibido' if coincidencia[1].startswith('recibid') else 'Emitido', 'Carpeta de origen; confirmar', carpeta))
                break
    sentidos = {s[0] for s in senales}
    if len(sentidos) > 1:
        ficha['movimiento'] = ''
        evidencia['movimiento'] = {'origen': 'Movimiento ambiguo; confirmar manualmente', 'linea': ' · '.join(s[1] + ': ' + s[2] for s in senales)[:500]}
    elif senales:
        sentido, fuente, linea = senales[0]
        ficha['movimiento'] = sentido
        evidencia['movimiento'] = {'origen': fuente, 'linea': linea[:500]}


def tesseract_ejecutable():
    configurado = os.getenv("TESSERACT_CMD")
    if configurado:
        return shutil.which(configurado)
    instalado = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Tesseract-OCR" / "tesseract.exe"
    return shutil.which("tesseract") or (str(instalado) if os.name == "nt" and instalado.is_file() else None)


def seleccionar_codigo_ocr(lecturas):
    """Consenso de modos OCR sobre el encabezado; sin usar el nombre como verdad."""
    grupos={}
    for texto in lecturas:
        ficha,evidencia=sugerir([texto])
        if not all(ficha.get(k) for k in ('tipo','numero','anio')):continue
        clave=(ficha['tipo'],str(ficha['numero']).upper().lstrip('0') or '0',ficha['anio'],re.sub(r'[^A-Z0-9]','',ficha.get('siglas','').upper()))
        grupos.setdefault(clave,[]).append((ficha,evidencia))
    if not grupos:return None
    orden=sorted(grupos.values(),key=len,reverse=True)
    if len(orden[0])<2 or (len(orden)>1 and len(orden[0])==len(orden[1])):return None
    ficha,evidencia=orden[0][0]
    return {'linea':evidencia['numero']['linea'],'lecturas':len(orden[0]),'numero':ficha['numero']}


def corregir_superindice_numero(texto, cajas):
    """Separa el º de N.º si OCR lo leyó como dígito elevado; conserva dígitos normales."""
    ficha, pruebas=sugerir([texto])
    numero=str(ficha.get('numero',''))
    if not numero.isdigit() or len(numero)<4: return texto
    caracteres=[]
    for linea in cajas.splitlines():
        partes=linea.split()
        if len(partes)==6:
            try: caracteres.append((partes[0],*[int(v) for v in partes[1:5]]))
            except ValueError: pass
    secuencia=''.join(c[0] for c in caracteres)
    marcador='N'+numero+'-'+str(ficha.get('anio',''))
    inicio=secuencia.upper().find(marcador)
    if inicio<0:return texto
    n=caracteres[inicio];simbolo=caracteres[inicio+1]
    digitos=caracteres[inicio+2:inicio+1+len(numero)]
    if not digitos:return texto
    alturas=sorted(c[4]-c[2] for c in digitos)
    bases=sorted(c[2] for c in digitos)
    alto=alturas[len(alturas)//2];base=bases[len(bases)//2]
    if alto<=0 or simbolo[4]-simbolo[2]>.70*alto or simbolo[2]<base+.25*alto or n[4]-n[2]<1.4*(simbolo[4]-simbolo[2]):return texto
    linea=pruebas['numero']['linea']
    corregida=re.sub(r'(\bN[^0-9]*?)'+re.escape(numero)+r'(?=\s*[-–])',lambda m:m[1]+'° '+numero[1:],linea,count=1,flags=re.I)
    return texto.replace(linea,corregida,1)


def leer_pdf(contenido):
    pdf = PdfReader(io.BytesIO(contenido))
    if pdf.is_encrypted or len(pdf.pages) == 0:
        raise ValueError("El PDF está protegido o no contiene páginas.")

    paginas, avisos = [], []
    imagenes = None
    restante = MAX_TEXTO_TOTAL
    total_paginas = len(pdf.pages)
    limite_tiempo = time.monotonic() + MAX_SEGUNDOS_LECTURA
    tesseract = tesseract_ejecutable()
    ocr_disponible = bool(tesseract)
    titulo_detectado = desde_pdf(pdf.pages[0])
    comprobacion_codigo = None
    codigo_discrepante = False
    validacion_geometrica = False
    try:
        for indice in range(min(MAX_PAGINAS, total_paginas)):
            segundos = limite_tiempo - time.monotonic()
            if segundos <= 1:
                avisos.append("Se alcanzó el tiempo de lectura. Revisa las páginas restantes en el PDF original.")
                break
            if restante <= 0:
                avisos.append("Se alcanzó el límite de texto indexado.")
                break
            texto = pdf.pages[indice].extract_text() or ""
            if len(texto.strip()) < 25 and not ocr_disponible:
                avisos.append("Tesseract no está disponible. Revisa los campos que el sistema no pudo extraer del escaneo.")
            if ocr_disponible and (len(texto.strip()) < 25 or (indice == 0 and not titulo_detectado and not extraer_asunto(texto)[0])):
                import pypdfium2

                try:
                    if imagenes is None:
                        with PDFIUM_LOCK:
                            imagenes = pypdfium2.PdfDocument(contenido)
                    reconocido = reconocer_pagina(imagenes, indice, min(25, segundos), tesseract)
                    if len(texto.strip()) < 25 or extraer_asunto(reconocido)[0]:
                        texto = reconocido or texto
                    elif indice == 0 and limite_tiempo - time.monotonic() > 5:
                        alternativo = reconocer_pagina(imagenes, indice, min(15, limite_tiempo - time.monotonic()), tesseract, psm=6)
                        if extraer_asunto(alternativo)[0]:
                            texto = alternativo
                except FileNotFoundError:
                    ocr_disponible = False
                    avisos.append("Tesseract no está instalado. Las páginas escaneadas requieren revisión manual.")
                except (RuntimeError, subprocess.SubprocessError, pypdfium2.PdfiumError):
                    avisos.append(f"No se pudo reconocer el texto de la página {indice + 1}.")
            if indice == 0 and ocr_disponible and not titulo_detectado and limite_tiempo - time.monotonic() > 5:
                preliminar, _ = sugerir([texto])
                if not preliminar.get('tipo'):
                    import pypdfium2
                    try:
                        if imagenes is None:
                            with PDFIUM_LOCK:
                                imagenes = pypdfium2.PdfDocument(contenido)
                        tsv = reconocer_pagina(imagenes, indice, min(12, limite_tiempo-time.monotonic()), tesseract, salida='tsv')
                        titulo_detectado = desde_tsv(tsv)
                    except (RuntimeError, subprocess.SubprocessError, pypdfium2.PdfiumError, FileNotFoundError):
                        pass
                if not all(preliminar.get(c) for c in ('tipo','numero','anio')):
                    import pypdfium2
                    try:
                        if imagenes is None:
                            with PDFIUM_LOCK:
                                imagenes = pypdfium2.PdfDocument(contenido)
                        cabecera_codigo = reconocer_pagina(imagenes, indice, min(12, limite_tiempo - time.monotonic()), tesseract, psm=6, cabecera=True)
                        datos_codigo, pruebas_codigo = sugerir([cabecera_codigo])
                        if datos_codigo.get('tipo'):
                            # Solo añadir la línea del encabezado realmente reconocida.
                            texto = pruebas_codigo['tipo']['linea'] + '\n' + texto
                            preliminar.update(datos_codigo)
                    except (RuntimeError, subprocess.SubprocessError, pypdfium2.PdfiumError, FileNotFoundError):
                        pass
                if not preliminar.get('fecha'):
                    import pypdfium2
                    try:
                        if imagenes is None:
                            with PDFIUM_LOCK:
                                imagenes = pypdfium2.PdfDocument(contenido)
                        cabecera = reconocer_pagina(imagenes, indice, min(12, limite_tiempo - time.monotonic()), tesseract, psm=6, cabecera=True)
                        # Solo incorporar una fecha documental valida, no fechas de sellos.
                        datos_cabecera, _ = sugerir([cabecera])
                        if datos_cabecera.get('fecha'):
                            linea_fecha = next((l for l in cabecera.splitlines() if re.search(r'\btamburco\b', l, re.I) and re.search(r'\d', l)), '')
                            texto = linea_fecha + '\n' + texto
                    except (RuntimeError, subprocess.SubprocessError, pypdfium2.PdfiumError, FileNotFoundError):
                        pass
            if indice==0 and ocr_disponible and imagenes is not None and limite_tiempo-time.monotonic()>4:
                lecturas=[]
                import pypdfium2
                for modo,binaria in ((6,False),(11,False),(6,True)):
                    if limite_tiempo-time.monotonic()<3:break
                    try:
                        variante=reconocer_pagina(imagenes,0,min(8,limite_tiempo-time.monotonic()),tesseract,psm=modo,franja=True,binaria=binaria)
                        lecturas.append(variante)
                    except (RuntimeError, subprocess.SubprocessError, pypdfium2.PdfiumError, FileNotFoundError):pass
                    comprobacion_codigo=seleccionar_codigo_ocr(lecturas)
                    if comprobacion_codigo:break
                if comprobacion_codigo:
                    _,antes=sugerir([texto])
                    linea_anterior=antes.get('numero',{}).get('linea')
                    texto=texto.replace(linea_anterior,comprobacion_codigo['linea'],1) if linea_anterior else comprobacion_codigo['linea']+'\n'+texto
                elif lecturas:
                    codigo_discrepante=True
            if indice==0 and ocr_disponible and limite_tiempo-time.monotonic()>3:
                candidato,_=sugerir([texto])
                if len(str(candidato.get('numero','')))>=4:
                    import pypdfium2
                    try:
                        if imagenes is None:
                            with PDFIUM_LOCK: imagenes=pypdfium2.PdfDocument(contenido)
                        cajas=reconocer_pagina(imagenes,0,min(10,limite_tiempo-time.monotonic()),tesseract,psm=6,cabecera=True,salida='box')
                        numero_anterior=sugerir([texto])[0].get('numero')
                        texto=corregir_superindice_numero(texto,cajas)
                        validacion_geometrica=numero_anterior!=sugerir([texto])[0].get('numero')
                    except (RuntimeError, subprocess.SubprocessError, pypdfium2.PdfiumError, FileNotFoundError):
                        pass
            limite = min(restante, MAX_TEXTO_PAGINA)
            if len(texto) > limite:
                avisos.append(f"El texto indexado de la página {indice + 1} se recortó.")
            paginas.append(texto[:limite])
            restante -= len(paginas[-1])
    finally:
        if imagenes is not None:
            with PDFIUM_LOCK:
                imagenes.close()
    if total_paginas > MAX_PAGINAS:
        avisos.append(f"Se analizaron como máximo {MAX_PAGINAS} páginas. El PDF conserva todas las páginas.")
    ficha, evidencia = sugerir(paginas)
    if comprobacion_codigo and evidencia.get('numero'):
        evidencia['numero'].update(validacion='consenso_ocr',lecturas=comprobacion_codigo['lecturas'],origen='Encabezado ampliado, comprobado con varios modos OCR')
    elif validacion_geometrica and evidencia.get('numero'):
        evidencia['numero'].update(validacion='geometria_superindice',origen='Símbolo elevado separado del correlativo por posición y tamaño')
    elif codigo_discrepante and evidencia.get('numero'):
        evidencia['numero'].update(requiere_revision=True,validacion='sin_consenso',origen='Lecturas OCR del código sin consenso; verificar el PDF')
    if titulo_detectado and not ficha.get('tipo'):
        evidencia['titulo_documento'] = titulo_detectado
    return ficha, evidencia, paginas, list(dict.fromkeys(avisos))


def reconocer_pagina(documento, indice, tiempo, tesseract, psm=None, cabecera=False, salida=None, franja=False, binaria=False):
    with tempfile.TemporaryDirectory() as temporal:
        ruta = Path(temporal) / "pagina.png"
        with PDFIUM_LOCK:
            pagina = documento[indice]
            try:
                escala = min(450 / 72, 5200 / max(pagina.get_size())) if franja else min(300 / 72, 3600 / max(pagina.get_size()))
                imagen = pagina.render(scale=escala)
                try:
                    pil = imagen.to_pil()
                    if franja:
                        pil = pil.crop((0, int(pil.height * .07), pil.width, int(pil.height * .38)))
                    elif cabecera:
                        pil = pil.crop((0, 0, pil.width, int(pil.height * .50)))
                    from PIL import ImageOps, ImageFilter
                    pil = ImageOps.autocontrast(ImageOps.grayscale(pil))
                    if franja:
                        pil=pil.filter(ImageFilter.UnsharpMask(radius=1.5,percent=160,threshold=3))
                    if binaria:
                        pil=pil.point(lambda v: 255 if v>170 else 0)
                    pil.save(ruta)
                finally:
                    imagen.close()
            finally:
                pagina.close()
        argumentos = [tesseract, str(ruta), "stdout", "-l", "spa"]
        if psm is not None:
            argumentos.extend(['--psm', str(psm)])
        modelos_locales = Path(__file__).parent / "data" / "tessdata"
        if (modelos_locales / "spa.traineddata").is_file():
            argumentos.extend(["--tessdata-dir", str(modelos_locales)])
        if salida == 'box':
            argumentos.extend(['-c', 'tessedit_create_boxfile=1', '-c', 'tessedit_create_txt=0'])
        if salida == 'tsv':
            # No depender del archivo configs/tsv: el modelo spa local puede no incluirlo.
            argumentos.extend(['-c', 'tessedit_create_tsv=1', '-c', 'tessedit_create_txt=0'])
        resultado = subprocess.run(
            argumentos,
            check=True, capture_output=True, timeout=tiempo,
            env={**os.environ, "OMP_THREAD_LIMIT": "1"},
        )
        return resultado.stdout.decode("utf-8", errors="replace")
