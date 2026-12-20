"""Nombres de descarga; los PDF se conservan físicamente por su SHA-256."""
import re

from titulos import titulo_legible


def validar_nombre(valor):
    valor = valor.strip()
    if not valor.lower().endswith('.pdf'):
        valor += '.pdf'
    base = valor[:-4]
    if (not base.strip(' .') or len(valor) > 240 or base.endswith((' ', '.'))
            or re.search(r'[<>:"/\\|?*\x00-\x1f\x7f]', valor)
            or re.match(r'^(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|$)', base, re.I)):
        raise ValueError('Usa un nombre de hasta 240 caracteres, sin rutas ni caracteres < > : " / \\ | ? *.')
    return base + '.pdf'


def nombre_desde_ficha(ficha):
    if not all(ficha.get(campo) for campo in ('tipo','numero','anio')):
        return ''
    if str(ficha['numero']).upper() == 'S/N':
        return nombre_sin_numero(ficha)
    codigo = f"{ficha['numero']}-{ficha['anio']}"
    if ficha.get('siglas'):
        codigo += '-' + str(ficha['siglas']).strip(' ./-')
    # La barra pertenece al código documental, pero no puede formar una ruta al descargar.
    nombre = f"{ficha['tipo'].upper()} N° {codigo}.pdf"
    nombre = re.sub(r'[<>:"/\\|?*\x00-\x1f\x7f]', '-', nombre)
    return validar_nombre(nombre)


def asunto_limpio(asunto):
    """Un asunto en mayúsculas con palabras en minúscula intercaladas («NEFERTIAMAa mirámiur ao nf») es OCR dañado."""
    palabras = re.findall(r'[^\W\d_]{3,}', asunto or '')
    if len(palabras) < 2 or not titulo_legible(asunto):
        return False
    # Una palabra con mayúsculas seguidas de minúsculas («NEFERTIAMAa») es OCR dañado; un nombre en mayúsculas
    # dentro de una frase normal («… del proveedor MADERA DORADO JERICO para …») no lo es.
    if any(re.search(r'[A-ZÁÉÍÓÚÑ]{2,}[a-záéíóúñ]', p) for p in palabras):
        return False
    mayusculas = sum(p.isupper() for p in palabras)
    return not (mayusculas >= len(palabras) * 0.6 and len(palabras) - mayusculas >= 2)


def nombre_sin_numero(ficha):
    """Documento sin número legible: «ORDEN DE SERVICIO S-N 2025 - SERVICIO DE PERSONAL COMO JEFE….pdf».
    Nunca falla: si el asunto no sirve para un nombre de archivo, queda solo el tipo y el año."""
    if not ficha.get('tipo') or not ficha.get('anio'):
        return ''
    asunto = ' '.join(str(ficha.get('asunto') or '').split())
    asunto = re.sub(r'[<>:"/\\|?*\x00-\x1f\x7f]', '-', asunto)
    if len(asunto) > 90:
        asunto = asunto[:90].rsplit(' ', 1)[0]
    asunto = asunto.strip(' .-')
    if not asunto_limpio(asunto):
        asunto = ''  # asunto mal leído por el OCR: el nombre queda solo con el tipo y el año
    base = re.sub(r'[<>:"/\\|?*\x00-\x1f\x7f]', '-', f"{ficha['tipo'].upper()} S-N {ficha['anio']}")
    for nombre in (f'{base} - {asunto}' if asunto else base, base):
        try:
            return validar_nombre(nombre.strip(' .-'))
        except ValueError:
            continue
    return ''


def sugerencia_nombre(doc):
    ficha, evidencia = doc.get('ficha', {}), doc.get('evidencia', {})
    titulo = evidencia.get('titulo_documento', {})
    if titulo and not titulo_legible(titulo.get('linea')):
        titulo = {}  # basura del OCR («F % % *+(… SOLES) +»): no sirve como nombre
    cabecera = evidencia.get('tipo', {})
    if not titulo and all(evidencia.get(c, {}).get('pagina') == 1 for c in ('tipo','numero','anio')):
        titulo = {'linea':cabecera.get('linea',''), 'origen':'Encabezado literal de la primera página', 'metodo':'codigo_documental'}
    # Si el OCR leyó mal parte del código (MDT/EM por MDT/GM) y se corrigió, el encabezado literal ya no sirve.
    corregido = any(evidencia.get(c, {}).get('corregido_por_nombre') for c in ('numero', 'anio', 'siglas'))
    # Un título sin número («PEDIDO DE SERVICIO N°» con el número en un recuadro) no identifica el documento.
    sin_numero = bool(re.search(r'\bN\W{0,3}\s*$', (titulo.get('linea') or '').strip()))
    # Anexos y pedidos del SIGA: el número es el de la solicitud o del pedido, no el del encabezado leído.
    sin_numero = sin_numero or bool(evidencia.get('numero', {}).get('formulario'))
    # «S/N»: el título literal («DECLARACIÓN JURADA») no distingue un documento de otro; se arma con tipo, año y asunto.
    sin_numero = sin_numero or str(ficha.get('numero') or '').upper() == 'S/N'
    if titulo.get('linea') and not corregido and not sin_numero:
        literal = re.sub(r'\s+', ' ', titulo['linea']).strip()
        # El lema del año («Año del Bicentenario…») a veces queda en la misma línea: se empieza en el tipo.
        if ficha.get('tipo') and (inicio := re.search(re.escape(ficha['tipo'].split()[0][:5]), literal, re.I)):
            literal = literal[inicio.start():]
        seguro = re.sub(r'[<>:"/\\|\x00-\x1f\x7f]', '-', literal)
        seguro = re.sub(r'[?*]', '', seguro).strip(' .-')[:236].rstrip(' .')
        return {'nombre':validar_nombre(seguro), 'titulo':literal, 'faltantes':[],
                'fuente':titulo.get('origen','Texto de la primera página'),
                'metodo':titulo.get('metodo','ocr'),
                'requiere_revision':bool(titulo.get('requiere_revision') or doc.get('clasificacion_conflictiva'))}
    faltantes = [c for c in ('tipo','numero','anio','siglas') if not ficha.get(c)]
    nombre = nombre_desde_ficha(ficha) or nombre_sin_numero(ficha)
    desde_documento = all(evidencia.get(c, {}).get('pagina') == 1 for c in ('tipo','numero','anio'))
    return {'nombre': nombre, 'titulo':'', 'faltantes': faltantes,
            'fuente': 'Primera página del documento' if desde_documento else 'Datos de la ficha o del nombre original; verificar en el PDF',
            'requiere_revision': bool(faltantes or not desde_documento or doc.get('clasificacion_conflictiva'))}
