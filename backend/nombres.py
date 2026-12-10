"""Nombres de descarga; los PDF se conservan físicamente por su SHA-256."""
import re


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
    codigo = f"{ficha['numero']}-{ficha['anio']}"
    if ficha.get('siglas'):
        codigo += '-' + str(ficha['siglas']).strip(' ./-')
    # La barra pertenece al código documental, pero no puede formar una ruta al descargar.
    nombre = f"{ficha['tipo'].upper()} N° {codigo}.pdf"
    nombre = re.sub(r'[<>:"/\\|?*\x00-\x1f\x7f]', '-', nombre)
    return validar_nombre(nombre)


def sugerencia_nombre(doc):
    ficha, evidencia = doc.get('ficha', {}), doc.get('evidencia', {})
    titulo = evidencia.get('titulo_documento', {})
    cabecera = evidencia.get('tipo', {})
    if not titulo and all(evidencia.get(c, {}).get('pagina') == 1 for c in ('tipo','numero','anio')):
        titulo = {'linea':cabecera.get('linea',''), 'origen':'Encabezado literal de la primera página', 'metodo':'codigo_documental'}
    # Si el OCR leyó mal parte del código (MDT/EM por MDT/GM) y se corrigió, el encabezado literal ya no sirve.
    corregido = any(evidencia.get(c, {}).get('corregido_por_nombre') for c in ('numero', 'anio', 'siglas'))
    # Un título sin número («PEDIDO DE SERVICIO N°» con el número en un recuadro) no identifica el documento.
    sin_numero = bool(re.search(r'\bN\W{0,3}\s*$', (titulo.get('linea') or '').strip()))
    # Anexos y pedidos del SIGA: el número es el de la solicitud o del pedido, no el del encabezado leído.
    sin_numero = sin_numero or bool(evidencia.get('numero', {}).get('formulario'))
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
    desde_documento = all(evidencia.get(c, {}).get('pagina') == 1 for c in ('tipo','numero','anio'))
    return {'nombre': nombre_desde_ficha(ficha), 'titulo':'', 'faltantes': faltantes,
            'fuente': 'Primera página del documento' if desde_documento else 'Datos de la ficha o del nombre original; verificar en el PDF',
            'requiere_revision': bool(faltantes or not desde_documento or doc.get('clasificacion_conflictiva'))}
