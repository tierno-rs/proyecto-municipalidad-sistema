import collections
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

from personas import normalizar_persona, normalizar_personas

from pypdf import PdfReader

TIPOS = ("Carta múltiple", "Carta", "Memorando múltiple", "Memorando", "Informe", "Oficio", "Resolución", "Acuerdo", "Contrato", "Otro")
# Variantes escritas en los documentos y en los nombres de archivo (plural, sin tildes).
PATRON_TIPOS = "|".join(map(re.escape, (
    "Cartas múltiples", "Cartas multiples", "Carta multiple", "Memorandos múltiples", "Memorando multiple",
    *TIPOS[:-1], "Memorándum múltiple", "Memorándum", "Memorandum", "Resolucion")))


def tipo_de_texto(texto):
    """«CARTAS MULTIPLES» → «Carta múltiple»; None si no es un tipo conocido."""
    clave = normalizar(texto).replace("memorandum", "memorando")
    clave = " ".join(re.sub(r"(?<=[a-z])s$", "", palabra) if len(palabra) > 4 else palabra for palabra in clave.split())
    return next((valor for valor in TIPOS if normalizar(valor) == clave), None)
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


# Nombres de mes y variantes usadas en Perú ("setiembre") y abreviaturas frecuentes.
NUMERO_MES = {**{mes: i + 1 for i, mes in enumerate(MESES)},
              'setiembre': 9, 'ene': 1, 'feb': 2, 'mar': 3, 'abr': 4, 'may': 5, 'jun': 6, 'jul': 7,
              'ago': 8, 'set': 9, 'sep': 9, 'sept': 9, 'oct': 10, 'nov': 11, 'dic': 12}
PATRON_MES = "|".join(sorted(NUMERO_MES, key=len, reverse=True))


def distancia(a, b):
    previa = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        actual = [i]
        for j, y in enumerate(b, 1):
            actual.append(min(previa[j] + 1, actual[j - 1] + 1, previa[j - 1] + (x != y)))
        previa = actual
    return previa[-1]


def siglas_confundidas(leidas, del_nombre):
    """Siglas leídas por el OCR que son una variante mal leída de las del nombre del PDF:
    letras cambiadas o de más (G.M-IMDT, G.M-MDI), puntuación distinta (G-M-MDT), cortadas (MD por MDT-CM)
    o la M partida en trazos (G.iVi por G.M-MDT)."""
    def plano(valor):
        return re.sub(r'[^a-z0-9]', '', normalizar(str(valor or '')))
    leidas_plano, nombre_plano = plano(leidas), plano(del_nombre)
    if not leidas_plano or not nombre_plano or leidas_plano == nombre_plano and str(leidas).strip(' .') == str(del_nombre).strip(' .'):
        return False
    if leidas_plano == nombre_plano:
        # Solo cambia la puntuación: el punto leído como guion (G-M-MDT por G.M-MDT) es confusión del OCR;
        # MDT/CM frente a MDT-CM es una forma válida de escribir el mismo código y se respeta.
        return str(leidas).strip(' .') == str(del_nombre).strip(' .').replace('.', '-') != str(del_nombre).strip(' .')
    trazos = re.sub(r'ivi|iv|rn|nn', 'm', leidas_plano)
    for inicio in (leidas_plano, trazos):
        if len(inicio) >= 2 and nombre_plano.startswith(inicio):
            # Cortadas por el OCR (MD por MDT-CM): faltan pocas letras al final. Un sufijo del nombre
            # del archivo («G.M-MDT-1», «G.M-MDT-copia») no es parte de las siglas.
            resto = nombre_plano[len(inicio):]
            return len(resto) <= 4 and resto.isalpha()
    return min(distancia(leidas_plano, nombre_plano), distancia(trazos, nombre_plano)) <= max(1, min(2, len(nombre_plano) // 3))


def mes_ocr(palabra):
    """Número de mes tolerando errores típicos del OCR: «Mavo», «Setiernbre», «Jullo»."""
    palabra = normalizar(palabra).replace('rn', 'm')
    if palabra in NUMERO_MES:
        return NUMERO_MES[palabra]
    if len(palabra) < 4:
        return None
    candidatos = [(distancia(palabra, mes), numero) for mes, numero in NUMERO_MES.items() if len(mes) >= 4]
    error, numero = min(candidatos)
    permitido = 1 if len(palabra) <= 6 else 2
    if error <= permitido and sum(1 for e, _ in candidatos if e == error) == 1:
        return numero
    return None


MESES_OCR = r'(?:de\s*\w{0,2})?(?:ene|feb|mar|abr|may|jun|jul|ago|set|sep|oct|nov|dic|[a-z]?jul|[a-z]?jun)'
DIGITOS_OCR = str.maketrans({'o': '0', 'd': '0', 'q': '0', 'l': '1', 'i': '1', '|': '1', '!': '1', 'z': '2', 's': '5', 'b': '8'})


def dia_legible(texto):
    """El día de «Tamburco, 0Í de marzo», «Dl de julio», «3D de octubre», «Z6 de marzo», «ll de junio»:
    el OCR confunde 0↔O/D, 1↔l/I/Í, 2↔Z. Solo se corrige un token de 1-2 caracteres justo antes de «de <mes>»."""
    def corregir(m):
        convertido = m[1].translate(DIGITOS_OCR)
        return (convertido if convertido.isdigit() and 1 <= int(convertido) <= 31 else m[1]) + m[2]
    # Letra estrecha (cartas múltiples, conformidades): el «1» del día se lee «(» o «[»: «Tamburco, (8 de Julio»
    # es el 18, «[5 de Marzo» el 15. Sin esto se guardaba el 8 o el 5.
    texto = re.sub(rf'(?<![\w(\[{{])[(\[{{]\s?([0-9])(?=\s*[.,]?\s*{MESES_OCR})', lambda m: '1' + m[1], texto)
    return re.sub(rf'(?<![\w/])([0-9odqlizsb|!]{{1,2}})(\s*[.,]?\s*{MESES_OCR})', corregir, texto)


def fecha_documental(texto, anio_defecto=None):
    texto = texto.strip()
    fecha = _fecha_documental(dia_legible(normalizar(texto)) if not re.fullmatch(r'[\d/.\-]+', texto) else texto, anio_defecto)
    if anio_defecto and anio_fecha_corregible(fecha[:4], anio_defecto):
        # Año imposible del OCR («del 2924», «del 2074»): se usa el del número del documento.
        # Un año real distinto (una ley de 2015 citada) no se toca.
        try:
            return date(int(anio_defecto), int(fecha[5:7]), int(fecha[8:10])).isoformat()
        except ValueError:
            pass
    return fecha


def _fecha_documental(texto, anio_defecto=None):
    texto = texto.strip()
    if partes := re.fullmatch(r"(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})", texto):
        dia, mes, anio = map(int, partes.groups())
        return date(anio, mes, dia).isoformat()
    # "27 de setiembre del 2024", "27 de Setiembre de 2024", "27 set. 2024", "27 de septiembre, 2024"
    # y variantes del OCR: "09 de Mavo del 2024", "31 de Julio dell 2024".
    # Sin año legible ("05 de Marzó:") se usa anio_defecto, el año del número del documento.
    for partes in re.finditer(r"\b(\d{1,2})\s*(?:de\s*)?([a-z]{3,11})\b\.?\s*[,:;.]?\s*(?:de[l1i]*\s+)?(\d{4})?", normalizar(texto)):
        dia, palabra, anio = partes.groups()
        mes = mes_ocr(palabra)
        anio = int(anio) if anio else anio_defecto
        if mes and anio and 1 <= int(dia) <= 31:
            try:
                return date(int(anio), mes, int(dia)).isoformat()
            except ValueError:
                continue
    # Fecha numérica dentro de una línea: "Tamburco, 27/09/2024"
    if partes := re.search(r"\b(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})\b", texto):
        dia, mes, anio = map(int, partes.groups())
        return date(anio, mes, dia).isoformat()
    return date.fromisoformat(texto).isoformat()


def sugerir(paginas):
    """Ficha sugerida a partir del texto; empieza en la primera página con texto.

    Hay escaneos cuya primera página es el reverso (sellos y firmas de cargo, sin texto):
    el documento principal empieza en la siguiente.
    """
    paginas = list(paginas)
    inicio = next((i for i, p in enumerate(paginas) if len((p or '').strip()) >= 25), 0)
    if not inicio:
        return _sugerir(paginas)
    ficha, evidencia = _sugerir(paginas[inicio:])
    for dato in evidencia.values():
        if isinstance(dato, dict) and isinstance(dato.get('pagina'), int):
            dato['pagina'] += inicio
    return ficha, evidencia


def _sugerir(paginas):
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
                tipo = tipo_de_texto(tipo)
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
    if not ficha.get('asunto') and paginas:
        # Carta anulada: el propio documento dice que no se emitió; ese es su contenido.
        if anulada := re.search(r'^.*\bNO\s+SE\s+EMITI[OÓ]\b.*$', paginas[0], re.I | re.M):
            ficha['asunto'] = anulada[0].strip()[:500]
            evidencia['asunto'] = {'pagina': 1, 'linea': anulada[0].strip()[:500], 'origen': 'Documento anulado según su propio texto'}
    if paginas:
        extraer_intervinientes(paginas[0], ficha, evidencia)
    if paginas and not ficha.get('fecha'):
        fecha_cabecera(paginas[0], ficha, evidencia)
    return ficha, evidencia


# «Tamburco», «Tamb», «Vamburco», «Tarnburco»: el lugar con que empieza la fecha de la carta.
LUGAR_OCR = re.compile(r'\b[tvj1l]?a[mn]r?n?bur[ct][oa0]\b|\btamb\b|\babancay\b', re.I)


def fecha_cabecera(texto, ficha, evidencia):
    """Busca la fecha de emisión en la cabecera aunque el OCR haya deformado el lugar o el mes.

    Solo mira las primeras líneas y descarta las que citan otra fecha («de fecha…»,
    referencias, sellos de recepción). Si el año es ilegible usa el año del número del
    documento (CARTA N° 368-2024), que coincide con el año de emisión.
    """
    lineas = [l.strip() for l in texto.splitlines() if l.strip()]
    # Cartas múltiples: «FECHA : Tamburco, 0Í de marzo del 2024.» va debajo del ASUNTO, a veces
    # con la etiqueta sola en la línea anterior. Esa etiqueta manda sobre cualquier otra línea.
    # «Fecha:..1.2 AGO» del sello RECIBIDO no cuenta: la fecha del documento lleva el lugar o el año.
    rotuladas = []
    for i, linea in enumerate(lineas[:60]):
        if m := re.match(r'^\W*FECHA\W{0,6}[:;]\s*(.+)$', linea, re.I):
            rotuladas.append(m[1])
        elif re.fullmatch(r'\W*FECHA\W*', linea, re.I) and i + 1 < len(lineas):
            rotuladas.append(lineas[i + 1].lstrip(' :;—-'))
    rotuladas = [r for r in rotuladas if LUGAR_OCR.search(r) or re.search(r'(?:19|20)\d\d', r)]
    candidatas = []
    for linea in lineas[:25]:
        if re.match(r'^(?:ASUNTO|SE[ÑN]OR|PRESENTE|REF)', linea, re.I) and candidatas:
            break
        # «Tamburco, 31 de Enero del 2024 RECIBIDO…»: el sello pegado a la línea del lugar no la invalida.
        if not LUGAR_OCR.match(linea) and \
                re.search(r'\b(?:de|con)\s+fecha\b|\bref\b|referencia|recib|hora|folio|mediante|seg[uú]n', linea, re.I):
            continue
        candidatas.append(linea)
    # Año del número del documento, aunque el OCR lo haya leído fuera del inicio de línea
    # («SS | CARTA N* 084-2024-GM-MDT»). Un año imposible del OCR (2924) no cuenta.
    anio = ficha.get('anio')
    if not (isinstance(anio, int) and 1900 <= anio <= date.today().year + 1):
        hallado = re.search(rf'(?:{PATRON_TIPOS})\s*N\W{{0,3}}\s*\d{{1,6}}\s*[-–]\s*((?:19|20)\d{{2}})\b', texto, re.I)
        anio = int(hallado[1]) if hallado and int(hallado[1]) <= date.today().year + 1 else None
    # Primero las líneas con el nombre del lugar; después cualquier otra línea de cabecera.
    for linea in [*rotuladas, *sorted(candidatas, key=lambda l: not LUGAR_OCR.search(l))]:
        try:
            fecha = fecha_documental(linea, anio_defecto=anio)
        except ValueError:
            continue
        if anio and abs(int(fecha[:4]) - anio) > 1:
            continue
        ficha['fecha'] = fecha
        evidencia['fecha'] = {'pagina': 1, 'linea': linea[:500], 'origen': 'Fecha de la cabecera; verificar lectura OCR'}
        if re.search(r'[(\[{]\s?\d\s*[.,]?\s*de\b', linea, re.I):
            # «(8 de Julio» se interpreta 18, pero la letra estrecha también puede ser 16: se pide mirarlo.
            evidencia['fecha']['origen'] = ('Fecha de la cabecera; el día se leyó «' + re.search(r'[(\[{]\s?\d', linea)[0] +
                                            '» y se interpretó como ' + ficha['fecha'][8:10] + ': comprobar el día en el PDF')
        return
    if anio and re.search(r'ACUERDO\s+DE\s+CONCEJO', texto[:2500], re.I):
        if sesion := fecha_sesion_acuerdo(lineas, anio):
            ficha['fecha'], evidencia['fecha'] = sesion


def fecha_sesion_acuerdo(lineas, anio):
    """Acuerdo de concejo con la cabecera ilegible («Tamburco, Jorge abril del:2024»): se usa la fecha
    de la sesión que lo aprobó («Acta de Sesión Ordinaria … de fecha 19 de abril del 2024»), solo si
    coincide con el mes o el día que sí se leen en la cabecera."""
    cabecera = next((l for l in lineas[:15] if LUGAR_OCR.match(l)), '')
    plano = dia_legible(normalizar(cabecera))
    meses = {mes_ocr(p) for p in re.findall(r'[a-z]{3,}', plano)} - {None}
    dias = {int(d) for d in re.findall(r'\b(\d{1,2})\b', plano) if 1 <= int(d) <= 31}
    if not (meses or dias):
        return None
    for linea_actual, siguiente in zip(lineas[:40], [*lineas[1:41], '']):
        unida = dia_legible(normalizar(linea_actual + ' ' + siguiente))
        unida = re.sub(r'\b(\d) (\d)\b(?=\s*de\b)', r'\1\2', unida)  # «de fecha 1 9 de abril»
        m = re.search(r'sesion\s+(?:ordinaria|extraordinaria)\b.{0,60}?de\s+fecha\s+(\d{1,2})\s*de\s*([a-z]{3,11})\s*(?:de[l1i]*)?\s*((?:19|20)\d{2})', unida)
        if not m:
            continue
        mes = mes_ocr(m[2])
        if not mes or int(m[3]) != anio or not (mes in meses or int(m[1]) in dias):
            return None
        try:
            fecha = date(anio, mes, int(m[1])).isoformat()
        except ValueError:
            return None
        return fecha, {'pagina': 1, 'linea': (cabecera + '\n' + linea_actual)[:500],
                       'origen': 'Fecha de la sesión de concejo que aprobó el acuerdo (la cabecera es ilegible); verificar'}
    return None


def limpiar_persona(valor):
    """Quita restos del OCR alrededor de un nombre o cargo: «Fins,», «CPC. EVELIA MORA SIERRA as yo»."""
    valor = valor.strip()
    # Membrete, línea de fecha o pie de página leídos como si fueran una persona.
    if re.search(r'a[ñn]o\s+del\s+bicentenario|conme[mn]oraci[oó]n|gesti[oó]n\s+20\d\d|\bemail\b|^\W*tamburco\s*,\s*\d'
                 r'|gob\.pe|plaza\s+de\s+armas|^\W*re[cç]ib', valor, re.I):
        return ''
    # Sello de recepción o etiquetas pegadas al final: «19 JUN 2024», «Ref. No», «Folio:», «[Firma».
    valor = re.sub(r'\s+\S{0,2}\s*\d{1,2}\s*\d?\s*,?\s*(?:ENE|FEB|MAR|ABR|MAY|JUN|JUL|AGO|SET|SEP|OCT|NOV|DIC)\b.*$', '', valor, flags=re.I)
    valor = re.sub(r'\s+(?:Ref\.|\[Fir|\[Fin|Firma\b|Folio\b|Hora\s*:|Recibid)\S*.*$', '', valor, flags=re.I)
    # Basura al inicio: «-CPC.», ««CPC.», «| ».
    valor = re.sub(r'^[^\wÁÉÍÓÚÑáéíóúñ]+', '', valor)
    palabras = valor.split()
    # Al final: fragmentos de 1-2 letras en minúscula (manchas, firmas, sellos).
    # Al final también: fichas sin letras ni número de identificación («.-», «|», «2%:»).
    while palabras and ((re.fullmatch(r'[a-záéíóúñ]{1,2}[.,;:]?|[^\wÁÉÍÓÚÑáéíóúñ]+', palabras[-1])
                         or (not re.search(r'[A-Za-zÁÉÍÓÚÑáéíóúñ]{2}|\d{8}', palabras[-1])
                             # Se conservan siglas de razón social: S.A.C., S.R.L., E.I.R.L.
                             and not re.fullmatch(r'(?:[A-Z]\.){1,3}[A-Z]{0,2}\.?', palabras[-1])))
                        and palabras[-1].strip('.,;:') not in ('de', 'la', 'el', 'y', 'e', 'o', 'a', 'en', 'del', 'al')):
        palabras.pop()
    valor = ' '.join(palabras).strip(' ,;:·-–—|')
    letras = re.findall(r'[A-Za-zÁÉÍÓÚÑáéíóúñ]{2,}', valor)
    # Una sola palabra que no está en mayúsculas («Fins,») no es un nombre ni un cargo;
    # se conservan los números de identificación (RUC, DNI).
    if len(letras) < 2 and not (letras and letras[0].isupper() and len(letras[0]) >= 4) and not re.search(r'\d{8}', valor):
        return ''
    return valor


CARGO_INICIO = re.compile(r'^(?:JEF[EA]|REGIDOR|RESPONSABLE|DIRECTOR|ASESOR|GERENTE|SUB\s*GERENTE|SECRETARI[OA]|ALCALDE|'
                          r'PRESIDENT|COORDINADOR|ENCARGAD|TESORER|CONTADOR|ESPECIALISTA|ASISTENTE|PROCURADOR|PROYECTISTA|'
                          r'SUPERVISOR|RESIDENTE|ADMINISTRADOR|ABOGAD|T[EÉ]CNICO\s+DE|REPRESENTANTE|CONSULTOR|RESP[A-Z]NSABLE)'
                          r'[A-ZÁÉÍÓÚÑ]*\b')  # DIRECTORA, REGIDORA, PRESIDENTE…
FIN_DESTINATARIOS = re.compile(r'^(?:PRESENTE|ASUNTO|REF|FECHA|CARTA|OFICIO|DE\s*[:.]|POR\s+MEDIO|TENGO|ES\s+GRATO|ATENTAMENTE)\b', re.I)


def destinatarios_del_bloque(lineas):
    """Personas del bloque «A:» de una carta múltiple: cada una es una línea con el nombre y, debajo, su cargo.
    «A : CPC. EVELIA MORA SIERRA / DIRECTORA DE … / CPC. JERICÓ MADERA DORADO / JEFE DE …» →
    [('CPC. EVELIA MORA SIERRA', 'DIRECTORA DE …'), ('CPC. JERICÓ MADERA DORADO', 'JEFE DE …')]"""
    personas = []
    for linea in lineas[:24]:
        # «= ASUNTO :» o el primer párrafo del cuerpo (mayormente en minúsculas) cierran el bloque.
        if FIN_DESTINATARIOS.match(re.sub(r'^[^\wÁÉÍÓÚÑ]+', '', linea)) \
                or len(re.findall(r'[a-záéíóúñ]', linea)) > len(re.findall(r'[A-ZÁÉÍÓÚÑ]', linea)) + 10:
            break
        if re.match(r'^(?:MUNICIPALIDAD|RECIBIDO|FIRMA|FOLIO)\b', linea, re.I) \
                or re.search(r'a[ñn]o\s+del\s+bicentenario|conme[mn]oraci[oó]n|heroicas\s+batallas', linea, re.I):
            continue
        # Manchas del escaneo delante del cargo: «en REGIDOR 4 DE …».
        linea = re.sub(r'^(?:[a-zñ][A-Za-zñ]?\s+)+(?=[A-ZÁÉÍÓÚÑ])', '', linea)
        limpio = limpiar_persona(linea)
        if not limpio:
            continue
        limpio = re.sub(r'\s+[+*]$', '', limpio)
        if CARGO_INICIO.match(limpio):
            if personas and not personas[-1][1]:
                personas[-1][1] = limpio.rstrip(' ,')
            continue
        if len(re.findall(r'[A-ZÁÉÍÓÚÑ]{2,}', limpio)) >= 2:
            personas.append([limpio, ''])
    # Solo cuentan las personas con su cargo debajo: una razón social o una dirección no es un destinatario más.
    return [(nombre, cargo) for nombre, cargo in personas if cargo]


def extraer_intervinientes(texto, ficha, evidencia):
    lineas = [linea.strip() for linea in texto.splitlines() if linea.strip()]
    for i, linea in enumerate(lineas):
        if not ficha.get('destinatario') or re.match(r'^(?:[AÁ]|PARA|DESTINATARIO)\s*:', linea, re.I):
            etiqueta = re.match(r'^(?:SE[ÑN]OR(?:\(A\)|A|ES)?|DESTINATARIO|PARA|[AÁ])\s*[:.\-]\s*(.*)$', linea, re.I)
            if etiqueta:
                # Carta múltiple: varias personas (nombre y cargo) hasta el ASUNTO.
                varias = destinatarios_del_bloque([etiqueta[1], *lineas[i + 1:]])
                if len(varias) >= 2:
                    ficha['destinatario'] = '; '.join(n + (' · ' + c if c else '') for n, c in varias)[:2000]
                    evidencia['destinatario'] = {'pagina': 1, 'origen': f'Destinatarios de la carta ({len(varias)} personas)',
                                                 'linea': '\n'.join([linea, *lineas[i + 1:i + 2 * len(varias)]])[:1000]}
                    continue
                valores = [limpio] if (limpio := limpiar_persona(etiqueta[1])) else []
                for siguiente in lineas[i + 1:i + 4]:
                    if re.match(r'^(?:PRESENTE|ASUNTO|REF|FECHA|CARTA|OFICIO|DE)\b', siguiente, re.I):
                        break
                    # No incluir sellos u otras etiquetas como si fueran personas.
                    if re.match(r'^(?:MUNICIPALIDAD|RECIBIDO|FIRMA|FOLIO)\b', siguiente, re.I):
                        break
                    # Lema del año impreso en el membrete: no es una persona.
                    if re.search(r'a[ñn]o\s+del\s+bicentenario|conme[mn]oraci[oó]n|heroicas\s+batallas', siguiente, re.I):
                        continue
                    if limpio := limpiar_persona(siguiente):
                        valores.append(limpio)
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
    if not ficha.get('destinatario'):
        destinatario_sin_etiqueta(lineas, ficha, evidencia)


TITULO_PERSONA = re.compile(r'^(?:C\.?P\.?C\.?C?|CPC[C.]?|C\.P\.E|ING\.?|ABOG\.?|LIC\.?|SR[A]?\.?|SE[ÑN]OR[A]?|DR[A]?\.?|'
                            r'ECON\.?|ARQ\.?|MG\.?|PROF\.?|BACH\.?|TEC\.?)\s+\S', re.I)


def destinatario_sin_etiqueta(lineas, ficha, evidencia):
    """Cartas sin «SEÑOR:» ni «A:»: debajo del número va el nombre con su título y, en la línea
    siguiente, el cargo, hasta «Presente». «CARTA N°202-2024… / CPC. ZARAIN VILA BALLON / JEFE DE LA UNIDAD…»"""
    inicio = next((i for i, l in enumerate(lineas[:30])
                   if re.match(rf'^\W*(?:{PATRON_TIPOS})\s*N\W', l, re.I)), None)
    if inicio is None:
        return
    for j in range(inicio + 1, min(inicio + 6, len(lineas))):
        linea = re.sub(r'^[^\wÁÉÍÓÚÑ]+', '', lineas[j])
        if FIN_DESTINATARIOS.match(linea) and not linea.upper().startswith('DE '):
            return
        if not TITULO_PERSONA.match(linea):
            continue
        nombre = limpiar_persona(linea)
        if len(re.findall(r'[A-ZÁÉÍÓÚÑ]{2,}', nombre)) < 3:
            continue
        cargo = limpiar_persona(lineas[j + 1]) if j + 1 < len(lineas) else ''
        if not CARGO_INICIO.match(cargo):
            cargo = ''
        ficha['destinatario'] = (nombre + (' · ' + cargo if cargo else ''))[:500]
        evidencia['destinatario'] = {'pagina': 1, 'origen': 'Destinatario debajo del número del documento',
                                     'linea': '\n'.join(lineas[j:j + 2])[:500]}
        return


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


CONFUSIONES_OCR = {frozenset(par) for par in ('38', '08', '68', '58', '56', '17', '09', '69', '89', '35', '23', '27', '01', '14')}


# Único par que el OCR confunde de forma sistemática en estos encabezados (438 ↔ 488): solo con él
# prevalece el nombre del archivo. Con otros dígitos (051 ↔ 052, 045 ↔ 046) el archivo pudo estar
# mal nombrado: se pide revisión mostrando ambos números.
CONFUSION_CODIGO = frozenset({frozenset({'3', '8'})})


def digitos_confundibles(leido, esperado, pares=None):
    """True si dos números difieren solo en dígitos que el OCR suele confundir (438 ↔ 488)."""
    leido, esperado = re.sub(r'\D', '', str(leido)), re.sub(r'\D', '', str(esperado))
    ancho = max(len(leido), len(esperado))
    leido, esperado = leido.zfill(ancho), esperado.zfill(ancho)
    diferencias = [(a, b) for a, b in zip(leido, esperado) if a != b]
    return bool(leido) and 0 < len(diferencias) <= 2 and all(frozenset(par) in (pares or CONFUSIONES_OCR) for par in diferencias)


ACENTOS_TIPO = {'multiple': 'múltiple', 'resolucion': 'resolución', 'tecnico': 'técnico', 'notarial': 'notarial',
                'circular': 'circular', 'directoral': 'directoral', 'informacion': 'información', 'solicitud': 'solicitud',
                'opinion': 'opinión', 'notificacion': 'notificación', 'decreto': 'decreto'}
# El año es opcional: las órdenes del SIGA se nombran «ORDEN DE SERVICIO N° 0631.pdf» y el año sale del PDF.
CODIGO_LIBRE = re.compile(r'^\s*(.+?)\s+N(?:[ÚU]MERO|[.°ºoOª?*\s])*\s*[:.]?\s*(\d{1,8}(?:-[A-Za-z]{1,4})?)'
                          r'(?:\s*[-–]\s*((?:19|20)\d{2})((?:\s*[-–/]\s*[\w.]+)*))?', re.I)


def singular_palabra(palabra):
    """«multiples» → «multiple», «ordenes» → «orden», «resoluciones» → «resolucion»."""
    if len(palabra) <= 4:
        return palabra
    if re.search(r'[aeiou]nes$', palabra):
        return palabra[:-2]
    return re.sub(r'(?<=[a-z])s$', '', palabra)


def tipo_desde_carpeta(original, origen):
    """Tipo documental tomado del nombre de la carpeta cargada.

    Solo cuando los PDF se llaman como su carpeta («CARTAS MULTIPLES/CARTAS MULTIPLES N° 004-2024-MDT-GM.pdf»):
    así la carpeta dice qué clase de documento es y el nombre trae número, año y siglas.
    Devuelve (tipo, numero, anio, siglas, carpeta) o None.
    """
    codigo = CODIGO_LIBRE.match(Path(original).stem)
    if not codigo:
        return None
    prefijo, numero, anio, siglas = codigo.groups()
    clave_prefijo = re.sub(r'[^a-z ]', '', normalizar(prefijo)).split()
    for carpeta in reversed(re.split(r'[/\\]', origen)[:-1]):
        palabras = re.sub(r'[^a-z ]', '', normalizar(carpeta)).split()
        # Se ignoran «emitidas/recibidas» y el año que suelen acompañar al nombre de la carpeta.
        palabras = [p for p in palabras if not re.fullmatch(r'emitid[oa]s?|recibid[oa]s?|\d+', p)]
        # «ORDENANZAS» y «ORDENANZA MUNICIPAL N° 3…»: se compara en singular.
        singular = lambda ps: [singular_palabra(p) for p in ps]
        if not palabras or singular(palabras) != singular(clave_prefijo)[:len(palabras)]:
            continue
        tipo = tipo_de_texto(' '.join(palabras))
        if not tipo:
            tipo = ' '.join(ACENTOS_TIPO.get(p, p) for p in singular(palabras)).capitalize()
        return (tipo, numero, int(anio) if anio else None,
                re.sub(r'\s*[-–]\s*', '-', siglas or '').lstrip('-'), carpeta)
    return None


def anio_fecha_corregible(anio_fecha, anio_doc):
    """El año de la fecha es imposible (futuro o anterior a 1990) y es una mala lectura del año del
    documento: dígitos que el OCR confunde (7074) o el mismo milenio con 1-2 dígitos distintos (2774)."""
    anio_fecha, anio_doc = str(anio_fecha), str(anio_doc)
    if not (re.fullmatch(r'\d{4}', anio_fecha) and re.fullmatch(r'\d{4}', anio_doc)) or anio_fecha == anio_doc \
            or 1990 <= int(anio_fecha) <= date.today().year + 1:
        return False
    return digitos_confundibles(anio_fecha, anio_doc) or (
        anio_fecha[0] == anio_doc[0] and sum(a != b for a, b in zip(anio_fecha, anio_doc)) <= 2)


AÑOS_TEXTO = re.compile(r'(?<![\d\-/.])((?:19|20)\d{2})(?![\d\-/])')
SIGA = re.compile(r'Sistema\s+Integrado\s+de\s+Gest|M[oó]dulo\s+de\s+Log[ií]stica|Cuadro\s+Adquisic', re.I)
# Líneas que no son el asunto de una orden: condiciones, adjuntos, cabeceras de la tabla.
NO_ASUNTO = re.compile(r'^\W*(?:SE\s+ADJUNTA|EL\s+SERVICIO\s+SE|EL\s+SERVICIO\s+SER|PLAZO|LUGAR|FUNCIONES|DESCRIPCI|VALOR|TOTAL|\d)', re.I)


def es_documento_siga(paginas):
    texto = next((p for p in paginas if len((p or '').strip()) >= 25), '') or ''
    return bool(SIGA.search(texto[:1500]))


def asunto_legible(texto):
    texto = ' '.join(str(texto or '').split()).strip(' .,;:-*|')
    letras = sum(c.isalpha() for c in texto)
    if len(texto) < 10 or letras < len(texto) * .6 or NO_ASUNTO.match(texto):
        return ''
    return texto[:500]


def remitente_siga(texto):
    """Quien emite un documento del SIGA: el centro de costo que pide (anexos) o la unidad ejecutora (órdenes)."""
    # «Centro de Costo: 300259.06.01 GERENCIA MUNICIPAL» (anexos) o «Dirección Solicitante : GERENCIA MUNICIPAL» (pedidos).
    centro = re.search(r'(?:Centro\s+de\s+Costo|Direcci[oó]n\s+Solicitante)\s*[:;]?\s*[\d.]*\s*([A-ZÁÉÍÓÚÑ][A-ZÁÉÍÓÚÑ ,.-]{4,80}?)\s*$', texto, re.M)
    # «UNIDAD EJECUTORA —: 009 …»: el OCR a veces lee una raya antes de los dos puntos.
    ejecutora = re.search(r'UNIDAD\s+EJECUTORA[\s—–\-]*[:;]?\s*\d*\s*(MUNICIPALIDAD\s+(?:DISTRITAL|PROVINCIAL)\s+DE\s+[A-ZÁÉÍÓÚÑ]{4,})', texto)
    if not (hallado := centro or ejecutora):
        return None
    nombre = ' '.join(hallado[1].split()).strip(' .,-')
    if normalizar(nombre) == 'gerencia municipal':
        nombre = 'Gerencia Municipal - Municipalidad Distrital de Tamburco'
    return nombre, {'pagina': 1, 'linea': hallado[0].strip(),
                    'origen': ('Dirección solicitante del pedido' if re.match(r'Direc', hallado[0].strip(), re.I)
                               else 'Centro de costo del anexo') if centro else 'Unidad ejecutora de la orden'}


def completar_orden_siga(ficha, evidencia, paginas, numero_archivo=None):
    """Órdenes de servicio/compra y anexos impresos desde el SIGA (Módulo de Logística).

    No tienen el encabezado «TIPO N° 000-2024-SIGLAS» de las cartas: el número va en un recuadro
    («ORDEN DE SERVICIO N° 0000631»), la fecha en casillas (Día | Mes | Año) o como «Fecha: dd/mm/aaaa»
    y el asunto en «Concepto:». Tampoco llevan siglas.
    """
    texto = next((p for p in paginas if len((p or '').strip()) >= 25), '') or ''
    # «ANEXO N° 05: SOLICITUD DE MODIFICACIÓN DEL CUADRO MULTIANUAL DE NECESIDADES N° 0000000333»:
    # el 05 del nombre del archivo es el número del formato; el del documento es el de la solicitud.
    anexo = re.search(r'ANEXO\s+N\W{0,3}\s*0*(\d{1,2})\s*[:.]\s*([^\n]+?)\s+N\W{0,3}\s*(\d{3,12})', texto, re.I)
    if anexo and (not numero_archivo or int(re.sub(r'\D', '', numero_archivo) or -1) == int(anexo[1])):
        ficha['numero'] = str(int(anexo[3])).zfill(4)
        evidencia['numero'] = {'pagina': 1, 'linea': anexo[0], 'formulario': True,
                               'origen': f'Número de la solicitud impreso (el «{numero_archivo or anexo[1]}» del nombre es el N° del anexo)'}
        titulo = ' '.join(anexo[2].split()).strip(' .:').capitalize()
        detalle = re.search(r'^\s*\d{9,14}\s+(.+?)(?:\s+(?:Servicio|Gal[oó]n|Unidad|Kilogramo|Litro|Metro|Global|Millar|Ciento|Caja|Paquete)\b.*)?$', texto, re.M)
        detalle = asunto_legible(re.sub(r'(?:\s+[\d.,]+)+\s*$', '', detalle[1])) if detalle else ''
        if not ficha.get('asunto') and titulo:
            ficha['asunto'] = (f'{titulo} N° {int(anexo[3])}' + (f': {detalle}' if detalle else ''))[:500]
            evidencia['asunto'] = {'pagina': 1, 'linea': anexo[0], 'origen': 'Título y detalle del anexo'}
    # «PEDIDO DE SERVICIO N° 000509» (en la línea o leído aparte del recuadro): como en los anexos,
    # el «05» del nombre del archivo es el N° del anexo y el número del documento es el del pedido.
    # Solo cuando el documento ES el pedido: las órdenes citan su pedido en el texto
    # («SE ADJUNTA: - PEDIDO DE SERVICIO N° 582») y ese número no es el de la orden.
    es_pedido = not anexo and re.search(r'^[ \t]*PEDIDO\s+DE\s+(?:SERVICIO|COMPRA)\s+N', texto[:1200], re.I | re.M) \
        and not re.search(r'ORDEN\s+DE\s+(?:SERVICIO|COMPRA)\s+N', texto[:1200], re.I)
    pedido = None if not es_pedido else (
        re.search(r'^[ \t]*PEDIDO\s+DE\s+\S+\s+N\W{0,4}[ \t]*\|?[ \t]*(\d{4,10})', texto[:1200], re.I | re.M)
        or re.search(r'Recuadro Número del documento: (\d{4,10})', texto))
    if pedido and int(pedido[1]):
        ficha['numero'] = str(int(pedido[1])).zfill(4)
        evidencia['numero'] = {'pagina': 1, 'linea': pedido[0], 'formulario': True,
                               'origen': 'Número del pedido impreso en el recuadro'
                                         + (f' (el «{numero_archivo}» del nombre es el N° del anexo)' if numero_archivo else '')}
        if not ficha.get('asunto') and (motivo := re.search(r'^\W*Motivo\s*[:;.\-]*\s*([^\r\n]+)(\s*\n\s*[*]?[ \t]*[A-ZÁÉÍÓÚÑ][A-ZÁÉÍÓÚÑ ,.]+?\r?$)?', texto, re.M)):
            contenido = asunto_legible(motivo[1] + ' ' + re.sub(r'^\s*\*?\s*', '', motivo[2] or ''))
            if contenido:
                clase = ' '.join(re.search(r'PEDIDO\s+DE\s+\S+', texto, re.I)[0].split()).capitalize()
                ficha['asunto'] = f'{clase} N° {int(pedido[1])}: {contenido}'[:500]
                evidencia['asunto'] = {'pagina': 1, 'linea': motivo[0].strip(), 'origen': 'Motivo del pedido'}
        # Quien pide es la dirección solicitante, no la unidad ejecutora impresa en todos los formatos.
        if (emisor := remitente_siga(texto)) and emisor[1]['origen'].startswith('Dirección'):
            ficha['remitente'], evidencia['remitente'] = emisor
    if numero_archivo and not ficha.get('numero'):
        ficha['numero'] = str(int(re.sub(r'\D', '', numero_archivo) or 0)).zfill(4)
        evidencia['numero'] = {'origen': 'Nombre del PDF', 'linea': numero_archivo}
    impreso = None if anexo else re.search(r'ORDEN\s+DE\s+\S+\s+N\W{0,4}\s*\|?\s*(\d{4,8})', texto, re.I)
    if impreso and ficha.get('numero') and int(impreso[1]) != int(re.sub(r'\D', '', ficha['numero']) or 0):
        # Como en las cartas, vale el número impreso y la diferencia queda para revisar.
        ficha['numero'] = str(int(impreso[1])).zfill(4)
        evidencia['numero'] = {'requiere_revision': True, 'pagina': 1, 'linea': impreso[0],
                               'origen': 'Número impreso en la orden',
                               'motivo': 'El nombre del archivo y la lectura del PDF no coinciden; verifica el original.'}
    # Casillas de la fecha: «(Dia [mes] Año) … [30 | 04 | 2024»; en los anexos, «Fecha de Solicitud: 14/05/2024».
    zona = ''
    if (cabecera := re.search(r'D[ií1]a\W{0,4}\s*m[e3]s\W{0,4}\s*A[ñn]o', texto, re.I)):
        zona = texto[cabecera.end():cabecera.end() + 260]
    # Línea que agrega leer_pdf tras leer aparte la casilla del año: «Casilla Año de la orden: 2024».
    leidas = re.search(r'Casilla A[ñn]o de la orden: ((?:19|20)\d{2})', texto)
    casillas = (re.search(r'Fecha\s+de\s+Solicitud\s*[:;]?\s*(\d{1,2})/(\d{1,2})/((?:19|20)\d{2})', texto, re.I)
                or re.search(r'Casillas Fecha de la orden: (\d{2})/(\d{2})/((?:19|20)\d{2})', texto)
                or re.search(r'(\d{1,2})\s*[|\]\[\s]\s*(\d{1,2})\s*[|\]\[\s]\s*((?:19|20)\d{2})', zona)
                or re.search(r'^\W*Fecha\s*[:;]\s*(\d{1,2})/(\d{1,2})/((?:19|20)\d{2})', texto, re.I | re.M))
    if not ficha.get('fecha') and casillas:
        try:
            fecha = date(int(casillas[3]), int(casillas[2]), int(casillas[1]))
        except ValueError:
            fecha = None
        if fecha and 1990 <= fecha.year <= date.today().year + 1:
            ficha['fecha'] = fecha.isoformat()
            evidencia['fecha'] = {'pagina': 1, 'linea': casillas[0].strip(), 'origen': 'Fecha impresa en el documento del SIGA'}
    if not ficha.get('anio'):
        anio, origen = None, ''
        if ficha.get('fecha'):
            anio, origen = int(str(ficha['fecha'])[:4]), 'Año de la fecha del documento'
        elif leidas:
            anio, origen = int(leidas[1]), 'Casilla «Año» de la orden (leída aparte)'
        elif (casilla := AÑOS_TEXTO.search(zona)) and 1990 <= int(casilla[1]) <= date.today().year + 1:
            anio, origen = int(casilla[1]), 'Casilla «Año» de la orden'
        else:
            # Años sueltos («DEL PRESENTE AÑO 2024»). Se descartan los de códigos citados («CARTA N° 052-2023-…»).
            hallados = {int(a) for a in AÑOS_TEXTO.findall(texto) if 1990 <= int(a) <= date.today().year + 1}
            if len(hallados) == 1:
                anio, origen = hallados.pop(), 'Año mencionado en el texto de la orden'
        if anio:
            ficha['anio'] = anio
            evidencia['anio'] = {'pagina': 1, 'origen': origen}
    if not ficha.get('asunto'):
        # «Concepto: SERVICIO DE …» y, si sigue en la línea de abajo, su continuación.
        concepto = re.search(r'Concepto\s*[:;.]?[ \t]*([^\n]*\S[^\n]*)(\n[ \t]*[A-ZÁÉÍÓÚÑ][^\n]*)?', texto, re.I)
        candidatos = []
        if concepto:
            continuacion = concepto[2] or ''
            if not re.match(r'\s*(?:C[oó]digo|Unid|Item|Cant|Descrip|\d)', continuacion, re.I) and len(continuacion.strip()) < 120:
                candidatos.append(concepto[1] + ' ' + continuacion)
            candidatos.append(concepto[1])
        for linea in re.finditer(r'^\s*((?:SERVICIO\s*\|\s*)?(?:CONTRATACI[OÓ]N|ADQUISICI[OÓ]N|SERVICIO)\s+(?:DE|PROFESIONAL|COMO|ESPECIALIZADO)\b[^\n]+)', texto, re.M):
            candidatos.append(re.sub(r'^SERVICIO\s*\|\s*', '', linea[1]))
        if (asunto := next((a for a in map(asunto_legible, candidatos) if a), '')):
            ficha['asunto'] = asunto
            evidencia['asunto'] = {'pagina': 1, 'linea': asunto, 'origen': 'Concepto de la orden'}
    if not ficha.get('destinatario') and (proveedor := re.search(r'Se[ñn]or\s*\(?\s*es\s*\)?\s*[:;.]?\s*([A-ZÁÉÍÓÚÑ][A-ZÁÉÍÓÚÑ .,&!-]{3,120}?)\s*(?:N\W{0,3}\s*Cuadro|\n|$)', texto)):
        ficha['destinatario'] = ' '.join(proveedor[1].replace('!', '').split()).strip(' .,')
        evidencia['destinatario'] = {'pagina': 1, 'linea': proveedor[0].strip(), 'origen': 'Proveedor de la orden'}
    if not ficha.get('remitente') and (emisor := remitente_siga(texto)):
        ficha['remitente'], evidencia['remitente'] = emisor


def completar_desde_archivo(ficha, evidencia, original, origen, paginas=(), permitir_contexto=False):
    sugerencia, _ = sugerir([Path(original).stem])
    if not sugerencia.get('tipo') and (desde_carpeta := tipo_desde_carpeta(original, origen)):
        tipo, numero, anio, siglas, carpeta = desde_carpeta
        sugerencia.update(tipo=tipo, numero=numero, anio=anio, siglas=siglas)
        if not ficha.get('tipo') or ficha.get('tipo') == 'Otro':
            ficha['tipo'] = tipo
            evidencia['tipo'] = {'origen': f'Nombre de la carpeta «{carpeta}»', 'linea': original, 'desde_carpeta': True}
    if paginas and (normalizar(str(ficha.get('tipo') or '')).startswith(('orden de servicio', 'orden de compra'))
                    or es_documento_siga(paginas)):
        completar_orden_siga(ficha, evidencia, paginas, sugerencia.get('numero'))
    for campo in ("tipo", "numero", "anio", "siglas"):
        if campo == 'numero' and evidencia.get('numero', {}).get('formulario'):
            continue  # Anexo del SIGA: el número del nombre es el del formato.
        if not ficha.get(campo) and sugerencia.get(campo):
            ficha[campo] = sugerencia[campo]
            evidencia[campo] = {"origen": "Nombre del PDF", "linea": original}
        elif ficha.get(campo) and sugerencia.get(campo):
            def canon(valor):
                clave=re.sub(r'[^a-z0-9]','',normalizar(str(valor)))
                return clave.lstrip('0') or '0' if campo=='numero' else clave
            if canon(ficha[campo]) != canon(sugerencia[campo]) and (
                    (campo == 'numero' and digitos_confundibles(ficha[campo], sugerencia[campo], CONFUSION_CODIGO)
                     and evidencia.get('numero', {}).get('validacion') != 'consenso_ocr')
                    # Año imposible (2924) o con dígitos confundidos (2O24, 2D24): vale el del nombre.
                    or (campo == 'anio' and (not 1900 <= int(re.sub(r'\D', '', str(ficha[campo])) or 0) <= date.today().year + 1
                                             or digitos_confundibles(ficha[campo], sugerencia[campo])
                                             # La fecha del documento y el nombre del PDF coinciden entre sí.
                                             or str(ficha.get('fecha') or '')[:4] == str(sugerencia[campo])))
                    # Siglas con letras confundidas (S.M-MDT por G.M-MDT): misma forma, 1-2 letras distintas.
                    or (campo == 'siglas' and siglas_confundidas(ficha[campo], sugerencia[campo]))):
                # El OCR confunde 8/3, 8/0, 6/5…: el nombre del PDF lo escribió una persona leyendo
                # el documento, así que prevalece sobre una lectura dudosa del escaneo.
                leido = ficha[campo]
                ficha[campo] = sugerencia[campo]
                evidencia[campo] = {'origen': (f'Nombre del PDF y fecha del documento (en el código se leyó «{leido}»)'
                                               if campo == 'anio' and str(ficha.get('fecha') or '')[:4] == str(sugerencia[campo]) else
                                               f'Nombre del PDF (el OCR leyó «{leido}», caracteres que se confunden en el escaneo)'),
                                    'linea': original, 'corregido_por_nombre': True}
            elif campo == 'numero' and canon(ficha[campo]) == canon(sugerencia[campo]) \
                    and evidencia.get('numero', {}).get('validacion') == 'sin_consenso':
                # Las relecturas de la zona del código variaron, pero la lectura principal y el
                # nombre del PDF dicen lo mismo: el número queda confirmado.
                evidencia['numero'] = {**evidencia['numero'], 'validacion': 'confirmado_por_nombre',
                                       'origen': 'Lectura del PDF confirmada por el nombre del archivo'}
                evidencia['numero'].pop('requiere_revision', None)
            elif canon(ficha[campo]) != canon(sugerencia[campo]):
                evidencia.setdefault(campo,{})['requiere_revision']=True
                evidencia[campo]['motivo']='El nombre del archivo y la lectura del PDF no coinciden; verifica el original.'
    # Año de la fecha imposible por dígitos mal leídos (2074 o 2774 por 2024): vale el año del documento.
    # Un año futuro no puede ser correcto; basta con que empiece igual y difiera en uno o dos dígitos.
    fecha_texto = str(ficha.get('fecha') or '')
    if re.fullmatch(r'\d{4}-\d{2}-\d{2}', fecha_texto) and ficha.get('anio'):
        anio_fecha, anio_doc = fecha_texto[:4], str(ficha['anio'])
        if anio_fecha_corregible(anio_fecha, anio_doc):
            ficha['fecha'] = anio_doc + fecha_texto[4:]
            evidencia['fecha'] = {**evidencia.get('fecha', {}), 'corregido_por_nombre': True,
                                  'origen': f'Fecha del documento con el año del código (el OCR leyó «{anio_fecha}»)'}
        elif anio_fecha != anio_doc and 1 <= abs(int(anio_fecha) - int(anio_doc)) <= 3:
            # La numeración se reinicia cada año: la CARTA N° 127-2024 no pudo emitirse en 2023.
            # Es un error del papel («23 de abril del 2023», típico a inicios de año) o un sello mal leído.
            try:
                ficha['fecha'] = date(int(anio_doc), int(fecha_texto[5:7]), int(fecha_texto[8:10])).isoformat()
                evidencia['fecha'] = {**evidencia.get('fecha', {}), 'corregido_por_nombre': True,
                                      'origen': f'En el documento dice «{anio_fecha}», pero su número es de {anio_doc}; '
                                                f'se usa el año del número'}
            except ValueError:  # 29 de febrero en un año no bisiesto: se deja para revisión
                pass
    # Siglas sin espacios ni puntuación suelta del OCR: «MDT/ GM.» -> «MDT/GM».
    if ficha.get('siglas'):
        ficha['siglas'] = re.sub(r'\s*([/.\-])\s*', r'\1', str(ficha['siglas'])).strip(' .,;:')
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
    # Un documento emitido con la sigla G.M lo firma la Gerencia Municipal.
    if not ficha.get('remitente') and ficha.get('movimiento') == 'Emitido' and ficha.get('siglas') \
            and re.search(r'(?:^|[^a-z0-9])gm(?:$|[^a-z0-9])', re.sub(r'g\s*\.\s*m\s*\.?', 'gm', normalizar(ficha['siglas']))):
        ficha['remitente'] = 'Gerencia Municipal - Municipalidad Distrital de Tamburco'
        evidencia['remitente'] = {'origen': 'Sigla G.M del código del documento (emitido por Gerencia Municipal)', 'linea': ficha['siglas']}
    # Funcionarios conocidos: se corrige el nombre y se quitan restos del sello «RECIBIDO».
    for campo in ('remitente', 'destinatario'):
        if ficha.get(campo) and (limpio := normalizar_personas(ficha[campo])) != ficha[campo]:
            ficha[campo] = limpio
            evidencia.setdefault(campo, {})['normalizado'] = 'Nombre y cargo corregidos con el directorio de funcionarios'
    return ficha, evidencia


def identificar_movimiento(ficha, evidencia, paginas, origen):
    """Movimiento relativo a Gerencia; un sello de recepcion no define el sentido."""
    senales = []
    # La sigla debe pertenecer al codigo principal, nunca a una referencia.
    primera, pruebas = sugerir([paginas[0]]) if paginas else ({}, {})
    # Siglas corregidas con el nombre del PDF (MDT/EM leído por MDT/GM): valen las corregidas.
    codigo = (ficha.get('siglas') if evidencia.get('siglas', {}).get('corregido_por_nombre') else None) \
        or primera.get('siglas') or ficha.get('siglas', '')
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
    fecha_zona = linea_zona = None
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
                    inclinacion = inclinacion_pagina(imagenes, indice)
                    if inclinacion:
                        avisos.append(f"La página {indice + 1} estaba escaneada inclinada ({abs(inclinacion):.1f}°); se enderezó para leerla.")
                    reconocido = reconocer_pagina(imagenes, indice, min(25, segundos), tesseract)
                    if texto_ilegible(reconocido) and limite_tiempo - time.monotonic() > 8:
                        # Escaneo al revés o de costado: se gira la página y se vuelve a leer.
                        giro = giro_pagina(imagenes, indice, tesseract, min(20, limite_tiempo - time.monotonic() - 4))
                        if giro:
                            reconocido = reconocer_pagina(imagenes, indice, min(25, limite_tiempo - time.monotonic()), tesseract)
                            avisos.append(f"La página {indice + 1} estaba escaneada girada ({giro}°); se leyó corregida.")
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
                        datos_cabecera, evidencia_cabecera = sugerir([cabecera])
                        if datos_cabecera.get('fecha'):
                            linea_fecha = evidencia_cabecera.get('fecha', {}).get('linea', '')
                            texto = linea_fecha + '\n' + texto
                    except (RuntimeError, subprocess.SubprocessError, pypdfium2.PdfiumError, FileNotFoundError):
                        pass
            if indice == 0 and ocr_disponible and imagenes is not None and not extraer_asunto(texto)[0] \
                    and limite_tiempo - time.monotonic() > 8:
                try:
                    asunto_zona = asunto_por_zona(imagenes, indice, tesseract, min(25, limite_tiempo - time.monotonic() - 5))
                except (RuntimeError, subprocess.SubprocessError, OSError):
                    asunto_zona = None
                if asunto_zona:
                    # Al final, para no alterar la lectura de la cabecera (tipo, número, destinatario).
                    texto = texto + '\n\nASUNTO: ' + asunto_zona
            if indice == 0 and ocr_disponible and imagenes is not None and limite_tiempo - time.monotonic() > 6:
                preliminar, _ = sugerir([texto])
                if not preliminar.get('fecha'):
                    # El día suele quedar tapado por el sello de recepción: se lee ampliado.
                    try:
                        encontrada = fecha_por_zona(imagenes, indice, tesseract, min(20, limite_tiempo - time.monotonic() - 3),
                                                    anio_defecto=preliminar.get('anio'))
                    except (RuntimeError, subprocess.SubprocessError, OSError):
                        encontrada = None
                    if encontrada:
                        fecha_zona, linea_zona = encontrada
                        texto = linea_zona + '\n' + texto
                    elif limite_tiempo - time.monotonic() > 6:
                        # Sello de color encima de la fecha: se lee la cabecera solo con la tinta negra.
                        try:
                            limpia = reconocer_pagina(imagenes, indice, min(15, limite_tiempo - time.monotonic() - 2),
                                                      tesseract, psm=6, cabecera=True, tinta=True)
                            hallada, prueba = {'anio': preliminar.get('anio')}, {}
                            fecha_cabecera(limpia, hallada, prueba)
                            if hallada.get('fecha'):
                                texto = prueba['fecha']['linea'] + '\n' + texto
                        except (RuntimeError, subprocess.SubprocessError, OSError):
                            pass
                        if not re.search(r'(?m)^\W*[tvj1l]?a[mn]r?n?bur[ct][oa0]\W+\d', texto[:200]) and limite_tiempo - time.monotonic() > 12:
                            # Borde y texto del sello RECIBIDO sobre «Tamburco, 29 de Octubre del 2024»:
                            # se lee solo esa línea en varias versiones y se acepta la fecha que más se repite.
                            try:
                                with PDFIUM_LOCK:
                                    pagina = imagenes[indice]
                                    pil = pagina.render(scale=min(300 / 72, 3600 / max(pagina.get_size()))).to_pil()
                                fecha_linea, _, _ = fecha_linea_lugar(pil, tesseract, preliminar.get('anio'),
                                                                   min(15, limite_tiempo - time.monotonic() - 2))
                                if fecha_linea:
                                    anio_l, mes_l, dia_l = map(int, fecha_linea.split('-'))
                                    texto = f'Tamburco, {dia_l:02d} de {MESES[mes_l - 1].capitalize()} del {anio_l}\n' + texto
                            except (RuntimeError, subprocess.SubprocessError, OSError):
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
            # En algunos escaneos el pie «Sistema Integrado de Gestión…» no se lee; basta el título de la orden.
            if indice == 0 and ocr_disponible and limite_tiempo - time.monotonic() > 4 \
                    and (es_documento_siga([texto]) or re.search(r'ORDEN\s+DE\s+(?:SERVICIO|COMPRA)', texto[:400], re.I)) \
                    and not re.search(r'Fecha\s+de\s+Solicitud', texto, re.I):
                # Órdenes del SIGA: la fecha va en casillas Día | Mes | Año que el OCR de la página suele perder.
                import pypdfium2
                try:
                    if imagenes is None:
                        with PDFIUM_LOCK:
                            imagenes = pypdfium2.PdfDocument(contenido)
                    casillas = casillas_fecha_siga(imagenes, 0, tesseract, min(12, limite_tiempo - time.monotonic() - 2))
                    if not all(casillas.get(c) for c in ('dia', 'mes', 'anio')) and INCLINACIONES.get((id(imagenes), 0)) \
                            and limite_tiempo - time.monotonic() > 6:
                        # Enderezar una inclinación leve a veces deforma las casillas chicas: se leen otra vez sin girar.
                        otra = casillas_fecha_siga(imagenes, 0, tesseract, min(12, limite_tiempo - time.monotonic() - 2), enderezar=False)
                        if sum(bool(otra.get(c)) for c in ('dia', 'mes', 'anio')) > sum(bool(casillas.get(c)) for c in ('dia', 'mes', 'anio')):
                            casillas = otra
                    if casillas.get('anio'):
                        texto += '\nCasilla Año de la orden: ' + casillas['anio']
                    if all(casillas.get(c) for c in ('dia', 'mes', 'anio')):
                        # Día y mes solo cuando dos lecturas coinciden (ver casillas_fecha_siga).
                        texto += f"\nCasillas Fecha de la orden: {casillas['dia']}/{casillas['mes']}/{casillas['anio']}"
                except (RuntimeError, subprocess.SubprocessError, pypdfium2.PdfiumError, FileNotFoundError, ValueError):
                    pass
            # «PEDIDO DE SERVICIO N° [000509]»: el número va en un recuadro que el OCR de la página no lee.
            if indice == 0 and ocr_disponible and limite_tiempo - time.monotonic() > 4 \
                    and re.search(r'^[ \t]*PEDIDO\s+DE\s+\S+\s+N\W{0,4}[ \t]*\r?$', texto[:1200], re.I | re.M):
                import pypdfium2
                try:
                    if imagenes is None:
                        with PDFIUM_LOCK:
                            imagenes = pypdfium2.PdfDocument(contenido)
                    if (recuadro := numero_recuadro_siga(imagenes, 0, tesseract, min(10, limite_tiempo - time.monotonic() - 2))):
                        texto += '\nRecuadro Número del documento: ' + recuadro
                except (RuntimeError, subprocess.SubprocessError, pypdfium2.PdfiumError, FileNotFoundError, ValueError):
                    pass
            limite = min(restante, MAX_TEXTO_PAGINA)
            if len(texto) > limite:
                avisos.append(f"El texto indexado de la página {indice + 1} se recortó.")
            paginas.append(texto[:limite])
            restante -= len(paginas[-1])
    finally:
        if imagenes is not None:
            for clave in [c for c in (*GIROS, *INCLINACIONES) if c[0] == id(imagenes)]:
                GIROS.pop(clave, None)
                INCLINACIONES.pop(clave, None)
            with PDFIUM_LOCK:
                imagenes.close()
    if total_paginas > MAX_PAGINAS:
        avisos.append(f"Se analizaron como máximo {MAX_PAGINAS} páginas. El PDF conserva todas las páginas.")
    ficha, evidencia = sugerir(paginas)
    if fecha_zona and ficha.get('fecha') == fecha_zona:
        evidencia['fecha'] = {'pagina': 1, 'linea': linea_zona,
                              'origen': 'Día leído ampliando la línea de fecha (tapada por un sello); verificar en el PDF'}
    if comprobacion_codigo and evidencia.get('numero'):
        evidencia['numero'].update(validacion='consenso_ocr',lecturas=comprobacion_codigo['lecturas'],origen='Encabezado ampliado, comprobado con varios modos OCR')
    elif validacion_geometrica and evidencia.get('numero'):
        evidencia['numero'].update(validacion='geometria_superindice',origen='Símbolo elevado separado del correlativo por posición y tamaño')
    elif codigo_discrepante and evidencia.get('numero'):
        evidencia['numero'].update(requiere_revision=True,validacion='sin_consenso',origen='Lecturas OCR del código sin consenso; verificar el PDF')
    if titulo_detectado and not ficha.get('tipo'):
        evidencia['titulo_documento'] = titulo_detectado
    return ficha, evidencia, paginas, list(dict.fromkeys(avisos))


PALABRAS_COMUNES = frozenset((
    'de la el en que los las del por con para una se al su lo como mas este esta presente asunto senor '
    'municipalidad distrital tamburco gerencia municipal carta oficio informe atentamente referencia '
    'presupuesto presupuestal credito certificacion fecha documento ano jefe direccion solicito '
    'remito saludarle mediante cual hago llegar sin otro particular').split())
GIROS = {}


def legibilidad(texto):
    """Cantidad de palabras frecuentes del castellano: alta si el texto se leyó al derecho."""
    return sum(1 for palabra in re.findall(r'[a-zñ]+', normalizar(texto)) if palabra in PALABRAS_COMUNES)


def texto_ilegible(texto):
    palabras = re.findall(r'[a-zñ]{2,}', normalizar(texto))
    return len(palabras) >= 30 and legibilidad(texto) < max(6, len(palabras) * .06)


INCLINACIONES = {}


def angulo_inclinacion(gris):
    """Ángulo (grados) que endereza un escaneo torcido unos pocos grados.

    Las líneas de texto bien alineadas concentran la tinta en filas: se busca el giro con el
    perfil horizontal más marcado. Devuelve 0 si la página ya está derecha o no hay mejora clara.
    """
    from PIL import Image
    pequena = gris.copy()
    pequena.thumbnail((900, 900))
    tinta = pequena.point(lambda v: 255 if v < 160 else 0)

    def puntaje(angulo):
        filas = list(tinta.rotate(angulo, fillcolor=0).resize((1, tinta.height), Image.BOX).getdata())
        media = sum(filas) / len(filas)
        return sum((f - media) ** 2 for f in filas)

    puntajes = {a: puntaje(a) for a in range(-25, 26)}
    grueso = max(puntajes, key=puntajes.get)
    fino = {a: puntaje(a) for a in (grueso - .75, grueso - .5, grueso - .25, grueso + .25, grueso + .5, grueso + .75)}
    fino[grueso] = puntajes[grueso]
    mejor = max(fino, key=fino.get)
    if abs(mejor) < 1.5 or fino[mejor] < puntajes[0] * 1.3:
        return 0
    return mejor


def inclinacion_pagina(documento, indice):
    clave = (id(documento), indice)
    if clave not in INCLINACIONES:
        try:
            with PDFIUM_LOCK:
                pagina = documento[indice]
                try:
                    imagen = pagina.render(scale=min(100 / 72, 1200 / max(pagina.get_size())))
                    try:
                        from PIL import ImageOps
                        gris = ImageOps.autocontrast(ImageOps.grayscale(imagen.to_pil()))
                    finally:
                        imagen.close()
                finally:
                    pagina.close()
            INCLINACIONES[clave] = angulo_inclinacion(gris)
        except Exception:
            INCLINACIONES[clave] = 0
    return INCLINACIONES[clave]


def giro_pagina(documento, indice, tesseract, tiempo=20):
    """Grados que hay que girar la página para leerla (escaneos al revés o de costado).

    Se prueba la orientación normal y, si se lee mal, las giradas; se queda la que tenga
    más palabras reconocibles. El resultado se recuerda para no repetir la prueba.
    """
    clave = (id(documento), indice)
    if clave in GIROS:
        return GIROS[clave]
    with PDFIUM_LOCK:
        pagina = documento[indice]
        try:
            imagen = pagina.render(scale=min(150 / 72, 1800 / max(pagina.get_size())))
            try:
                from PIL import ImageOps
                base = ImageOps.autocontrast(ImageOps.grayscale(imagen.to_pil()))
            finally:
                imagen.close()
        finally:
            pagina.close()
    limite = time.monotonic() + tiempo
    puntajes = {}
    with tempfile.TemporaryDirectory() as temporal:
        for grados in (0, 180, 90, 270):
            # Solo se corta antes con una lectura claramente buena: una página de costado puede dar
            # ~20 palabras sueltas al derecho (tablas, columnas) y la orientación real más de 70.
            if puntajes and (max(puntajes.values()) >= 60 or time.monotonic() > limite - 2):
                break
            ruta = Path(temporal) / f'giro{grados}.png'
            base.rotate(grados, expand=True).save(ruta)
            argumentos = [tesseract, str(ruta), 'stdout', '-l', 'spa', '--psm', '6']
            modelos_locales = Path(__file__).parent / 'data' / 'tessdata'
            if (modelos_locales / 'spa.traineddata').is_file():
                argumentos.extend(['--tessdata-dir', str(modelos_locales)])
            try:
                salida = subprocess.run(argumentos, check=True, capture_output=True, timeout=max(2, limite - time.monotonic()),
                                        env={**os.environ, 'OMP_THREAD_LIMIT': '1'}).stdout.decode('utf-8', errors='replace')
            except subprocess.SubprocessError:
                continue
            puntajes[grados] = legibilidad(salida)
    mejor = max(puntajes, key=lambda g: (puntajes[g], g == 0)) if puntajes else 0
    # Solo girar con una mejora clara: una página casi en blanco se deja como está.
    if puntajes.get(mejor, 0) < max(5, puntajes.get(0, 0) * 2):
        mejor = 0
    GIROS[clave] = mejor
    return mejor


def _tesseract_imagen(imagen, tesseract, ruta, tiempo, *extra):
    imagen.save(ruta)
    argumentos = [tesseract, str(ruta), 'stdout', '-l', 'spa', *extra]
    modelos_locales = Path(__file__).parent / 'data' / 'tessdata'
    if (modelos_locales / 'spa.traineddata').is_file():
        argumentos.extend(['--tessdata-dir', str(modelos_locales)])
    return subprocess.run(argumentos, check=True, capture_output=True, timeout=max(1, tiempo),
                          env={**os.environ, 'OMP_THREAD_LIMIT': '1'}).stdout.decode('utf-8', errors='replace')


def _sin_lineas(imagen, largo):
    """Borra trazos horizontales largos (borde de un sello, subrayado) que tapan los números."""
    imagen = imagen.copy()
    pixeles = imagen.load()
    ancho, alto = imagen.size
    for y in range(alto):
        inicio = None
        for x in range(ancho + 1):
            oscuro = x < ancho and pixeles[x, y] < 140
            if oscuro and inicio is None:
                inicio = x
            elif not oscuro and inicio is not None:
                if x - inicio >= largo:
                    for borrar in range(inicio, x):
                        pixeles[borrar, y] = 255
                inicio = None
    return imagen


def fecha_por_zona(documento, indice, tesseract, tiempo=20, anio_defecto=None):
    """Lee el día de «Tamburco, __ de Febrero del 2024» cuando un sello o firma lo tapa.

    Ubica en la imagen el lugar y el mes, recorta solo el espacio del día, quita las
    líneas del sello y lo lee varias veces con distintos ajustes. Solo acepta el día si
    las lecturas coinciden claramente; si no, devuelve None y la fecha queda para revisión.
    """
    limite = time.monotonic() + tiempo
    giro = GIROS.get((id(documento), indice), 0) + INCLINACIONES.get((id(documento), indice), 0)
    with PDFIUM_LOCK:
        pagina = documento[indice]
        try:
            render = pagina.render(scale=min(450 / 72, 5200 / max(pagina.get_size())))
            try:
                imagen = render.to_pil()
            finally:
                render.close()
        finally:
            pagina.close()
    from PIL import Image, ImageOps
    if giro:
        imagen = imagen.rotate(giro, expand=True, fillcolor='white')
    superior = ImageOps.autocontrast(ImageOps.grayscale(imagen.crop((0, 0, imagen.width, int(imagen.height * .35)))))
    with tempfile.TemporaryDirectory() as temporal:
        ruta = Path(temporal) / 'zona.png'
        tsv = _tesseract_imagen(superior, tesseract, ruta, limite - time.monotonic(), '--psm', '11',
                                '-c', 'tessedit_create_tsv=1', '-c', 'tessedit_create_txt=0')
        palabras = []
        for fila in tsv.splitlines()[1:]:
            campos = fila.split('\t')
            if len(campos) >= 12 and campos[11].strip():
                palabras.append((int(campos[6]), int(campos[7]), int(campos[8]), int(campos[9]), campos[11].strip()))
        for lugar in [p for p in palabras if LUGAR_OCR.search(p[4]) or re.search(r'amburc', p[4], re.I)]:
            x, y, ancho, alto, _ = lugar
            misma_linea = sorted((p for p in palabras if p[0] > x and abs(p[1] - y) < alto), key=lambda p: p[0])
            mes = next((p for p in misma_linea if len(p[4]) >= 4 and mes_ocr(re.sub(r'[^A-Za-zÁÉÍÓÚáéíóúñÑ]', '', p[4]))), None)
            if not mes or mes[0] - (x + ancho) < alto * .6:
                continue
            anio = next((int(m[0]) for p in misma_linea if p[0] > mes[0] and (m := re.search(r'(?:19|20)\d{2}', p[4]))), anio_defecto)
            if not anio:
                continue
            zona = superior.crop((x + ancho, max(0, mes[1] - alto // 3), mes[0], mes[1] + mes[3] + 3))
            zona = _sin_lineas(zona, int(alto * .7))
            votos = {}
            for escala in (1, 2):
                ampliada = zona.resize((zona.width * escala, zona.height * escala), Image.Resampling.LANCZOS)
                for umbral in (None, 150):
                    variante = ampliada.point(lambda v, u=umbral: 255 if v > u else 0) if umbral else ampliada
                    for psm in ('7', '8'):
                        if time.monotonic() > limite - 1:
                            break
                        try:
                            leido = _tesseract_imagen(variante, tesseract, ruta, limite - time.monotonic(), '--psm', psm)
                        except subprocess.SubprocessError:
                            continue
                        if dia := re.search(r'\b(\d{1,2})\b', leido):
                            votos[int(dia[1])] = votos.get(int(dia[1]), 0) + 1
            if not votos:
                continue
            orden = sorted(votos.items(), key=lambda v: -v[1])
            dia, apoyo = orden[0]
            segundo = orden[1][1] if len(orden) > 1 else 0
            if apoyo >= 4 and apoyo >= 3 * segundo:
                try:
                    fecha = date(anio, mes_ocr(re.sub(r'[^A-Za-zÁÉÍÓÚáéíóúñÑ]', '', mes[4])), dia).isoformat()
                except ValueError:
                    continue
                nombre_mes = MESES[int(fecha[5:7]) - 1]
                return fecha, f'Tamburco, {dia:02d} de {nombre_mes} del {anio}'
    return None


RUIDO_ASUNTO = re.compile(r'[)\]\[|{}~@#$%^_=<>»«¿¡]')


def _limpiar_asunto(asunto):
    # Restos del OCR al final: «CONVOCA A REUNIÓN VIRTUAL TO -» → «CONVOCA A REUNIÓN VIRTUAL».
    asunto = re.sub(r'\bN\s*[*?º°]\s*(?=\d)', 'N° ', asunto)
    palabras = asunto.split()
    while palabras and (len(re.sub(r'[^A-Za-zÁÉÍÓÚÑáéíóúñ0-9]', '', palabras[-1])) <= 2 and not re.fullmatch(r'[YyOoAaEe]|DE|EN|Y/O', palabras[-1])):
        palabras.pop()
    return ' '.join(palabras).strip(' -–—,;:')


def asunto_por_zona(documento, indice, tesseract, tiempo=25):
    """Relee solo la zona del ASUNTO cuando el OCR de la página completa la omitió.

    En muchas cartas el bloque ASUNTO/REF está sangrado a la derecha y la lectura de toda
    la página lo salta. Se recorta la parte central de la cabecera, se lee con varios modos
    y se queda la lectura más completa y limpia, reparando palabras con ruido con las demás.
    """
    limite = time.monotonic() + tiempo
    giro = GIROS.get((id(documento), indice), 0) + INCLINACIONES.get((id(documento), indice), 0)
    with PDFIUM_LOCK:
        pagina = documento[indice]
        try:
            render = pagina.render(scale=min(300 / 72, 3600 / max(pagina.get_size())))
            try:
                imagen = render.to_pil()
            finally:
                render.close()
        finally:
            pagina.close()
    from PIL import ImageOps
    if giro:
        imagen = imagen.rotate(giro, expand=True, fillcolor='white')
    imagen = ImageOps.autocontrast(ImageOps.grayscale(imagen))
    candidatos = []
    with tempfile.TemporaryDirectory() as temporal:
        ruta = Path(temporal) / 'asunto.png'
        for caja, psm in (((.3, .25, 1, .5), '4'), ((0, .2, 1, .55), '4'), ((0, .2, 1, .55), '11'),
                          ((.3, .25, 1, .5), '6'), ((0, .2, 1, .55), '6')):
            if time.monotonic() > limite - 2:
                break
            zona = imagen.crop((int(imagen.width * caja[0]), int(imagen.height * caja[1]),
                                int(imagen.width * caja[2]), int(imagen.height * caja[3])))
            try:
                leido = _tesseract_imagen(zona, tesseract, ruta, limite - time.monotonic(), '--psm', psm)
            except subprocess.SubprocessError:
                continue
            asunto = _limpiar_asunto(extraer_asunto(leido)[0])
            if len(asunto.split()) >= 2:
                candidatos.append(asunto)
            limpios = [c for c in candidatos if not RUIDO_ASUNTO.search(c)]
            if len(limpios) >= 2 and limpios[-1] == limpios[-2]:
                break
    if not candidatos:
        return None
    # La lectura más larga; si tiene ruido, se repara con el inicio de una lectura limpia.
    mejor = max(candidatos, key=lambda c: len(c) - 25 * len(RUIDO_ASUNTO.findall(c)))
    if RUIDO_ASUNTO.search(mejor):
        largo = max(candidatos, key=len)
        for limpio in sorted((c for c in candidatos if not RUIDO_ASUNTO.search(c)), key=len, reverse=True):
            ultima = limpio.split()[-1]
            posicion = largo.find(' ' + ultima + ' ')
            if limpio.split()[0] == largo.split()[0] and posicion > 0 and not RUIDO_ASUNTO.search(largo[posicion:]):
                mejor = limpio + largo[posicion + len(ultima) + 1:]
                break
    return mejor[:500]


def _ocr_zona(tesseract, imagen, argumentos, tiempo=15, idioma='spa'):
    with tempfile.TemporaryDirectory() as temporal:
        ruta = Path(temporal) / 'zona.png'
        imagen.save(ruta)
        comando = [tesseract, str(ruta), 'stdout', '-l', idioma, *argumentos]
        modelos_locales = Path(__file__).parent / 'data' / 'tessdata'
        if (modelos_locales / f'{idioma}.traineddata').is_file():
            comando.extend(['--tessdata-dir', str(modelos_locales)])
        return subprocess.run(comando, check=True, capture_output=True, timeout=max(2, tiempo),
                              env={**os.environ, 'OMP_THREAD_LIMIT': '1'}).stdout.decode('utf-8', errors='replace')


def _borrar_bordes(imagen, horizontal, vertical):
    """Borra los bordes de una tabla (trazos negros largos) para que el OCR lea solo los números."""
    from PIL import Image

    def borrar(img, largo):
        ancho, alto = img.size
        datos = bytearray(img.tobytes())
        for y in range(alto):
            for tramo in re.finditer(rb'\x00{%d,}' % max(2, largo), bytes(datos[y * ancho:(y + 1) * ancho])):
                datos[y * ancho + tramo.start():y * ancho + tramo.end()] = b'\xff' * (tramo.end() - tramo.start())
        return Image.frombytes('L', (ancho, alto), bytes(datos))

    binaria = imagen.point(lambda v: 0 if v < 160 else 255)
    binaria = borrar(binaria, horizontal)
    return borrar(binaria.transpose(Image.Transpose.TRANSPOSE), vertical).transpose(Image.Transpose.TRANSPOSE)


def casillas_fecha_siga(documento, indice, tesseract, tiempo=12, enderezar=True):
    """Lee las casillas «Día | Mes | Año» de una orden del SIGA (arriba a la derecha).

    En la página completa el OCR suele perder esos números porque quedan encerrados por los bordes
    de la tabla. Se ubica el encabezado de cada casilla, se recorta la celda de abajo, se borran los
    bordes y se lee solo con dígitos. Devuelve {'dia': '03', 'mes': '12', 'anio': '2024'} con lo que
    se haya podido leer con seguridad.
    """
    import csv
    from PIL import ImageOps
    limite = time.monotonic() + tiempo
    giro = GIROS.get((id(documento), indice), 0) + (INCLINACIONES.get((id(documento), indice), 0) if enderezar else 0)
    with PDFIUM_LOCK:
        pagina = documento[indice]
        try:
            render = pagina.render(scale=min(300 / 72, 3600 / max(pagina.get_size())))
            try:
                pil = render.to_pil()
            finally:
                render.close()
        finally:
            pagina.close()
    if giro:
        pil = pil.rotate(giro, expand=True, fillcolor='white')
    pil = ImageOps.autocontrast(ImageOps.grayscale(pil))
    zona = pil.crop((int(pil.width * .5), 0, pil.width, int(pil.height * .2)))
    cabeceras, palabras = {}, []
    patrones = (('dia', r'^\W*d[i1l]a\W*$'), ('mes', r'^\W*mes\W*$'), ('anio', r'^\W*a[ñn]o\W*$'))
    # Cuatro lecturas de la zona (con y sin bordes, dos modos de página). Se guardan todas las palabras:
    # los números que caen debajo de cada encabezado también cuentan como lecturas de la casilla.
    for fuente in (zona, None):
        for psm in ('11', '6'):
            if time.monotonic() > limite - 3:
                break
            imagen = zona if fuente is not None else _borrar_bordes(zona, 120, 90)
            tsv = _ocr_zona(tesseract, imagen, ['--psm', psm, '-c', 'tessedit_create_tsv=1'], limite - time.monotonic())
            for fila in csv.DictReader(io.StringIO(tsv), delimiter='\t', quoting=csv.QUOTE_NONE):
                palabra = normalizar(fila.get('text') or '')
                if not palabra.strip():
                    continue
                caja = tuple(int(fila[k]) for k in ('left', 'top', 'width', 'height'))
                palabras.append((palabra, caja))
                for clave, patron in patrones:
                    if clave not in cabeceras and re.match(patron, palabra):
                        cabeceras[clave] = caja

    def valor(clave, digitos):
        if clave == 'anio':
            # Un borde leído como «1» delante del año («12024»): vale el año de 4 cifras al final.
            anio = re.search(r'((?:19|20)\d{2})$', digitos)
            return anio[1] if anio and 1990 <= int(anio[1]) <= date.today().year + 1 else None
        if re.fullmatch(r'\d{1,2}', digitos) and 1 <= int(digitos) <= (31 if clave == 'dia' else 12):
            return digitos.zfill(2)
        return None

    resultado, fila_leida = {}, collections.defaultdict(list)
    if 'dia' in cabeceras and 'anio' in cabeceras:
        # La fila completa de números («07 | 03 | 2024») en una sola lectura, ampliada: sirve en las casillas
        # chicas, donde cada celda por separado tiene muy poco para leer.
        (xd, yd, _, hd), (xa, ya, wa, ha) = cabeceras['dia'], cabeceras['anio']
        alto = min(hd, ha, 40)
        abajo = max(yd + hd, ya + min(ha, 40))
        fila = zona.crop((max(0, xd - alto), abajo - int(alto * .1), xa + wa + alto, abajo + int(alto * 1.6)))
        for vertical, escala in ((int(alto * 1.2), 3), (int(fila.height * .55), 2)):
            if time.monotonic() > limite:
                break
            limpia = _borrar_bordes(fila, int(alto * 4), vertical)
            limpia = limpia.resize((limpia.width * escala, limpia.height * escala))
            texto = _ocr_zona(tesseract, limpia, ['--psm', '7', '-c', 'tessedit_char_whitelist=0123456789 '], limite - time.monotonic())
            if (partes := re.fullmatch(r'\s*(\d{1,2})\s+(\d{1,2})\s+(\d{4,5})\s*', texto)):
                for clave, digitos in zip(('dia', 'mes', 'anio'), partes.groups()):
                    if (v := valor(clave, digitos)):
                        fila_leida[clave].append(v)
    for clave, (x, y, ancho, alto) in cabeceras.items():
        lecturas = list(fila_leida[clave])
        alto = min(alto, 40)  # «Año» con la tilde o pegado al borde sale más alto de lo que es.
        abajo = y + cabeceras[clave][3]
        for palabra, (px, py, pw, ph) in palabras:
            centro = px + pw / 2
            if x - alto * 1.5 <= centro <= x + ancho + alto * 1.5 and abajo + alto * .2 <= py <= abajo + alto * 2.5 \
                    and (v := valor(clave, re.sub(r'\D', '', palabra))):
                lecturas.append(v)
        celda = zona.crop((max(0, x - int(alto * .6)), abajo - int(alto * .1), x + ancho + int(alto * .9), abajo + int(alto * 1.6)))
        # Dos limpiezas: una borra bordes más cortos (celdas angostas), otra solo los largos.
        for vertical in (int(alto * 1.2), int(celda.height * .55)):
            if time.monotonic() > limite:
                break
            limpia = _borrar_bordes(celda, int(alto * 1.6), vertical)
            limpia = limpia.resize((limpia.width * 2, limpia.height * 2))
            texto = _ocr_zona(tesseract, limpia, ['--psm', '7', '-c', 'tessedit_char_whitelist=0123456789'], limite - time.monotonic())
            if (v := valor(clave, re.sub(r'\D', '', texto))):
                lecturas.append(v)
        conteo = collections.Counter(lecturas).most_common()
        if not conteo:
            continue
        mayor, otras = conteo[0][1], sum(c for _, c in conteo[1:])
        if clave == 'anio':
            seguro = mayor > (conteo[1][1] if otras else 0)  # La lectura que más se repite, sin empate.
        else:
            # Día y mes fallan más (3↔8, 0↔8): dos lecturas iguales y una clara mayoría si alguna discrepa.
            seguro = mayor >= 2 and mayor >= 3 * otras
        if seguro:
            resultado[clave] = conteo[0][0]
    return resultado


def numero_recuadro_siga(documento, indice, tesseract, tiempo=10):
    """Número de un pedido u orden del SIGA impreso en un recuadro a la derecha del título
    («PEDIDO DE SERVICIO N° [000509]»). En la página completa el OCR lo pierde por el borde redondeado.
    Se ubica el «N°» del título, se recorta el recuadro, se borran los bordes y se lee solo con dígitos.
    Devuelve el número cuando al menos dos lecturas coinciden; si no, None."""
    import csv
    from PIL import ImageOps
    limite = time.monotonic() + tiempo
    giro = GIROS.get((id(documento), indice), 0) + INCLINACIONES.get((id(documento), indice), 0)
    with PDFIUM_LOCK:
        pagina = documento[indice]
        try:
            render = pagina.render(scale=min(300 / 72, 3600 / max(pagina.get_size())))
            try:
                pil = render.to_pil()
            finally:
                render.close()
        finally:
            pagina.close()
    if giro:
        pil = pil.rotate(giro, expand=True, fillcolor='white')
    pil = ImageOps.autocontrast(ImageOps.grayscale(pil))
    zona = pil.crop((0, 0, pil.width, int(pil.height * .25)))
    tsv = _ocr_zona(tesseract, zona, ['--psm', '11', '-c', 'tessedit_create_tsv=1'], limite - time.monotonic())
    palabras = [(normalizar(f.get('text') or ''), tuple(int(f[k]) for k in ('left', 'top', 'width', 'height')))
                for f in csv.DictReader(io.StringIO(tsv), delimiter='\t', quoting=csv.QUOTE_NONE) if (f.get('text') or '').strip()]
    titulo = next((caja for palabra, caja in palabras if re.fullmatch(r'\W*(?:pedido|orden)\W*', palabra)), None)
    if not titulo:
        return None
    # El «N°» que sigue al título en la misma línea (a lo sumo a 12 alturas de letra).
    _, ty, _, th = titulo
    marca = next((caja for palabra, caja in palabras if re.fullmatch(r'n\W{0,3}', palabra) and abs(caja[1] - ty) < th
                  and titulo[0] < caja[0] < titulo[0] + 16 * th), None)
    if not marca:
        return None
    x, y, w, h = marca
    recuadro = zona.crop((x + w, max(0, y - h), min(zona.width, x + w + 14 * h), min(zona.height, y + 2 * h)))
    lecturas = []
    for imagen in (recuadro, _borrar_bordes(recuadro, 3 * h, int(1.5 * h))):
        imagen = imagen.resize((imagen.width * 2, imagen.height * 2))
        for psm in ('7', '6'):
            if time.monotonic() > limite - 1:
                break
            leido = re.sub(r'\D', '', _ocr_zona(tesseract, imagen, ['--psm', psm, '-c', 'tessedit_char_whitelist=0123456789'],
                                                  limite - time.monotonic()))
            if 4 <= len(leido) <= 10:
                lecturas.append(leido)
    if not lecturas:
        return None
    numero, veces = collections.Counter(lecturas).most_common(1)[0]
    return numero if veces >= 2 else None


def solo_tinta_negra(pil):
    """Deja solo la tinta negra o gris oscuro del documento: los sellos de recepción (azul, morado),
    el «CARGO» rojo, los logos de colores y las firmas en tinta azul desaparecen, y el texto que
    tapaban («Tamburco, 31 de Enero del 2024» bajo el sello RECIBIDO) vuelve a leerse."""
    from PIL import ImageChops, ImageOps
    rojo, verde, azul = pil.convert('RGB').split()
    claro = ImageChops.lighter(rojo, ImageChops.lighter(verde, azul))
    oscuro = ImageChops.darker(rojo, ImageChops.darker(verde, azul))
    saturacion = ImageChops.subtract(claro, oscuro)
    tinta = ImageChops.multiply(claro.point(lambda v: 255 if v < 140 else 0),
                                saturacion.point(lambda v: 255 if v < 45 else 0))
    return ImageOps.invert(tinta)


MESES_SELLO = {'ENE': 1, 'FEB': 2, 'MAR': 3, 'ABR': 4, 'MAY': 5, 'JUN': 6, 'JUL': 7, 'AGO': 8,
               'SET': 9, 'SEP': 9, 'OCT': 10, 'NOV': 11, 'DIC': 12}


def mes_sello(palabra):
    """Mes abreviado de un fechador («FEB», «FER», «F£B.»): el más parecido, si es el único a esa distancia."""
    # Solo una palabra de tres letras («CARGA», «Gestión» no son meses aunque empiecen parecido).
    palabra = re.sub(r'[.,:;]+$', '', normalizar(palabra).upper()).replace('8', 'B').replace('0', 'O')
    if not re.fullmatch(r'[A-Z£€]{3}', palabra):
        return None
    if palabra in MESES_SELLO:
        return MESES_SELLO[palabra]
    distancias = sorted((distancia(palabra, abrev), mes) for abrev, mes in MESES_SELLO.items())
    error, mes = distancias[0]
    otros = {m for e, m in distancias if e == error}
    return mes if error <= 1 and otros == {mes} else None


def solo_tinta_color(pil, umbral=60):
    """Lo contrario de solo_tinta_negra: deja la tinta de color (sellos azules, morados, rojos)."""
    from PIL import ImageChops, ImageFilter, ImageOps
    rojo, verde, azul = pil.convert('RGB').split()
    claro = ImageChops.lighter(rojo, ImageChops.lighter(verde, azul))
    oscuro = ImageChops.darker(rojo, ImageChops.darker(verde, azul))
    saturacion = ImageChops.subtract(claro, oscuro)
    return ImageOps.invert(saturacion.point(lambda v: 255 if v > umbral else 0)).filter(ImageFilter.MedianFilter(3))


def tinta_junto_al_sello(pil, x_dia, y_mes, alto_txt):
    """Proporción de tinta negra en la franja a la izquierda del sello, por encima del fechador: ahí va
    «Tamburco, 29 de Octubre del 2024» cuando el documento tiene fecha propia (aunque el sello la tape)."""
    x0, x1 = int(pil.width * .45), int(x_dia - 1.5 * alto_txt)
    y0, y1 = int(y_mes - 2.8 * alto_txt), int(y_mes - .3 * alto_txt)
    if x1 - x0 < 50 or y1 - y0 < 10 or y0 < 0:
        return 1.0
    franja = solo_tinta_negra(pil.convert('RGB').crop((x0, y0, x1, y1))).convert('L')
    oscuros = sum(franja.histogram()[:128])
    return oscuros / (franja.width * franja.height)


def fecha_sello(pil, tesseract, anio=None, tiempo=20):
    """Fecha del fechador del sello de recepción («26 FEB 2024»), para documentos sin fecha de emisión.
    Se aísla la tinta de color, se ubica el mes abreviado y se leen el día y el año recortados con varias
    pasadas solo de dígitos (el modelo inglés distingue mejor el «6» del fechador que el español, que lo
    lee «5»). Solo se acepta si la mayoría de las lecturas coincide. Devuelve (fecha ISO, línea) o (None, '')."""
    import csv
    alto = pil.height
    zona = solo_tinta_color(pil.crop((0, 0, pil.width, int(alto * .5))))
    filas = []
    for psm in ('6', '11'):
        try:
            tsv = _ocr_zona(tesseract, zona, ['--psm', psm, '-c', 'tessedit_create_tsv=1'], tiempo)
        except (subprocess.SubprocessError, OSError):
            continue
        filas += [f for f in csv.DictReader(io.StringIO(tsv), delimiter='\t', quoting=csv.QUOTE_NONE)
                  if (f.get('text') or '').strip() and str(f.get('left', '')).isdigit()]
    vistos = set()
    for fila in filas:
        mes = mes_sello(fila['text'])
        x, y, ancho, alto_txt = (int(fila[k]) for k in ('left', 'top', 'width', 'height'))
        if not mes or alto_txt < 15 or (x // 40, y // 40) in vistos:
            continue
        # El fechador pone el día justo a la izquierda del mes, en la misma línea.
        if not any(re.search(r'\d', f['text']) and 0 <= x - (int(f['left']) + int(f['width'])) < ancho * 1.5
                   and abs(int(f['top']) - y) < alto_txt for f in filas):
            continue
        vistos.add((x // 40, y // 40))
        margen = int(alto_txt * .35)

        def leer(caja, largo):
            recorte = zona.crop(caja)
            if recorte.width < 5 or recorte.height < 5:
                return None
            votos = collections.Counter()
            for idioma, peso in (('eng', 2), ('spa', 1)):
                for escala in (1, 2):
                    imagen = recorte.resize((recorte.width * escala, recorte.height * escala))
                    for psm in ('7', '8', '13'):
                        try:
                            texto = _ocr_zona(tesseract, imagen, ['--psm', psm, '-c', 'tessedit_char_whitelist=0123456789'],
                                              tiempo, idioma=idioma)
                        except (subprocess.SubprocessError, OSError):
                            continue
                        if re.fullmatch(largo, digitos := re.sub(r'\D', '', texto)):
                            votos[digitos] += peso
            if not votos:
                return None
            valor, cuenta = votos.most_common(1)[0]
            return valor if cuenta * 2 > sum(votos.values()) else None

        dia = leer((max(0, x - int(ancho * 1.7)), max(0, y - margen), max(0, x - int(ancho * .08)), y + alto_txt + margen), r'\d{1,2}')
        if not dia or not 1 <= int(dia) <= 31:
            continue
        leido = leer((x + ancho, max(0, y - margen), min(zona.width, x + ancho + int(ancho * 2.4)), y + alto_txt + margen), r'(?:19|20)\d\d')
        anio_sello = int(leido) if leido and (not anio or int(leido) in (int(anio), int(anio) + 1)) else anio
        if not anio_sello:
            continue
        try:
            fecha = date(int(anio_sello), mes, int(dia)).isoformat()
        except ValueError:
            continue
        # Si junto al sello hay una línea de texto, el documento tiene su propia fecha (tapada):
        # la del fechador es otra (la de recepción) y no se usa.
        if tinta_junto_al_sello(pil, x - int(ancho * 1.7), y, alto_txt) > .004:
            return None, ''
        abrev = next(a for a, m in MESES_SELLO.items() if m == mes)
        return fecha, f'{int(dia):02d} {abrev} {anio_sello}'
    return None, ''


ANCLA_LUGAR = re.compile(r'^\W*[tvj1l]?a[mn]r?n?bu[rn]', re.I)


def fecha_suelta(texto, anio):
    """«Tamburgo,-30.de- Mayo del 2024», «Tamburco; 92-de-Mayo-del-2024» → fecha ISO o None.
    Más tolerante que fecha_documental: guiones y puntos del sello en medio, día con letras confundidas."""
    plano = re.sub(r'[^a-z0-9|!]+', ' ', normalizar(texto))
    for m in re.finditer(r'(?<![a-z0-9])([0-9odqlizsb|!]{1,2}) ?d[eoa]? ?([a-z]{3,11}) ?(?:d[eo]l?[1i]? ?)?(\d{4})?', plano):
        dia = m[1].translate(DIGITOS_OCR)
        mes = mes_ocr(m[2])
        if not dia.isdigit() or not mes or not 1 <= int(dia) <= 31:
            continue
        # Con el año del número del documento se usa ese (una carta 2024 fechada «2023» por error).
        año = anio or (int(m[3]) if m[3] else None)
        if not año:
            continue
        try:
            return date(int(año), mes, int(dia)).isoformat()
        except ValueError:
            continue
    return None


def fecha_linea_lugar(pil, tesseract, anio=None, tiempo=20):
    """Fecha de «Tamburco, 29 de Octubre del 2024» cuando el sello RECIBIDO está estampado encima
    (su borde la tacha y su texto negro se mezcla). Se ubica la palabra «Tambur…» en la cabecera,
    se recorta solo esa línea y se lee en varias versiones: con y sin los trazos horizontales del sello,
    con y sin tinta de color, a dos escalas. Solo se acepta la fecha que se repite en al menos dos lecturas
    y supera a cualquier otra. Devuelve (fecha ISO o None, mejor lectura, si se halló la línea del lugar)."""
    import csv
    from PIL import ImageOps
    cabecera = pil.convert('RGB').crop((0, 0, pil.width, int(pil.height * .45)))
    gris = ImageOps.autocontrast(ImageOps.grayscale(cabecera))
    negra = ImageOps.autocontrast(ImageOps.grayscale(solo_tinta_negra(cabecera)))
    largo = max(60, pil.width // 20)
    versiones = [gris, _sin_lineas(gris, largo), negra, _sin_lineas(negra, largo)]
    anclas = {}
    for imagen in versiones[:2]:
        for psm in ('11', '6'):
            try:
                tsv = _ocr_zona(tesseract, imagen, ['--psm', psm, '-c', 'tessedit_create_tsv=1'], tiempo)
            except (subprocess.SubprocessError, OSError):
                continue
            for fila in csv.DictReader(io.StringIO(tsv), delimiter='\t', quoting=csv.QUOTE_NONE):
                if ANCLA_LUGAR.match(fila.get('text') or '') and str(fila.get('top', '')).isdigit():
                    x, y, alto = int(fila['left']), int(fila['top']), int(fila['height'])
                    # La fecha va en la cabecera (no «Municipalidad Distrital de Tamburco» del cuerpo).
                    # Va alineada a la derecha: el «TAMBURCO» del logo, a la izquierda, no cuenta.
                    if 12 <= alto <= pil.height // 40 and y < pil.height * .32 and x > pil.width * .35:
                        anclas.setdefault(y // max(alto, 1), (x, y, alto))
    votos, lecturas = collections.Counter(), {}
    for x, y, alto in list(anclas.values())[:3]:
        for arriba, abajo in ((.35, .35), (.25, .15)):
            caja = (max(0, x - 10), max(0, y - int(alto * arriba)), pil.width, min(gris.height, y + alto + int(alto * abajo)))
            for imagen in versiones:
                recorte = imagen.crop(caja)
                for escala in (1, 2):
                    try:
                        texto = _ocr_zona(tesseract, recorte.resize((recorte.width * escala, recorte.height * escala)),
                                          ['--psm', '7'], tiempo).strip()
                    except (subprocess.SubprocessError, OSError):
                        continue
                    if fecha := fecha_suelta(texto, anio):
                        votos[fecha] += 1
                        lecturas.setdefault(fecha, texto)
    if not votos:
        return None, '', bool(anclas)
    (mejor, cuenta), *resto = votos.most_common(2)
    if cuenta < 2 or (resto and resto[0][1] * 2 > cuenta):
        return None, '', True
    return mejor, lecturas[mejor], True


# «FECHA : Tamburco, 16 octubre del 2024» (cartas múltiples, informes): esa línea la lee el OCR normal;
# los recortes de la IA están pensados para la línea suelta «Tamburco, …» de las cartas.
FECHA_ROTULADA = re.compile(r'(?im)^\W*FECHA\W{0,6}[:;]')
CAJAS_LINEA_FECHA = ((.45, .145, .97, .215), (.40, .13, 1, .23), (.50, .15, .95, .20), (.45, .14, .97, .25))


def fecha_con_ia(pil, anio, transcribir):
    """Fecha de la línea «Tamburco, …» tapada por el sello, leída por el modelo visual local en cuatro
    recortes distintos de la cabecera. El modelo a veces confunde la fecha impresa con la del sello
    (lee «09» del fechador en vez del «08» impreso): por eso solo se acepta si al menos dos recortes dan
    una fecha y todas coinciden. Devuelve (fecha ISO, lectura) o (None, '')."""
    import base64
    pil = pil.convert('RGB')
    lecturas = []
    for x0, y0, x1, y1 in CAJAS_LINEA_FECHA:
        recorte = pil.crop((int(pil.width * x0), int(pil.height * y0), int(pil.width * x1), int(pil.height * y1)))
        salida = io.BytesIO()
        recorte.save(salida, format='PNG')
        try:
            texto = transcribir(base64.b64encode(salida.getvalue()).decode())
        except Exception:  # IA apagada, ocupada o sin respuesta válida: no se usa
            continue
        if fecha := fecha_suelta(texto or '', anio):
            leido = re.search(r'\b(?:19|20)\d\d\b', texto)
            if leido and anio and int(leido[0]) != int(anio):
                # Un año distinto del número del documento suele ser una fecha inventada por el modelo
                # (pasó con una carta múltiple cuya fecha no estaba en el recorte): se desconfía de todo.
                return None, ''
            lecturas.append((fecha, texto))
    if not lecturas:
        return None, ''
    votos = collections.Counter(fecha for fecha, _ in lecturas)
    (mejor, cuenta), *_ = votos.most_common(1)
    otras = len(lecturas) - cuenta
    # Todas iguales (dos o más), o tres o más contra una sola discrepante.
    if (cuenta >= 2 and otras == 0) or (cuenta >= 3 and otras <= 1):
        return next(lectura for lectura in lecturas if lectura[0] == mejor)
    return None, ''


def reconocer_pagina(documento, indice, tiempo, tesseract, psm=None, cabecera=False, salida=None, franja=False, binaria=False, tinta=False):
    giro = GIROS.get((id(documento), indice), 0) + INCLINACIONES.get((id(documento), indice), 0)
    with tempfile.TemporaryDirectory() as temporal:
        ruta = Path(temporal) / "pagina.png"
        with PDFIUM_LOCK:
            pagina = documento[indice]
            try:
                escala = min(450 / 72, 5200 / max(pagina.get_size())) if franja else min(300 / 72, 3600 / max(pagina.get_size()))
                imagen = pagina.render(scale=escala)
                try:
                    pil = imagen.to_pil()
                    if giro:
                        pil = pil.rotate(giro, expand=True, fillcolor='white')
                    if franja:
                        pil = pil.crop((0, int(pil.height * .07), pil.width, int(pil.height * .38)))
                    elif cabecera:
                        pil = pil.crop((0, 0, pil.width, int(pil.height * .50)))
                    from PIL import ImageOps, ImageFilter
                    if tinta:
                        pil = solo_tinta_negra(pil)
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


def buscar_faltantes(ficha, paginas, obtener_pdf, buscar_destinatario=True, con_ocr=True, transcribir=None):
    """Busca en el PDF la fecha y el destinatario que la ficha tiene vacíos, de lo más barato a lo más
    caro: texto guardado → cabecera solo con tinta negra (sin sellos de color) → lectura OCR completa.
    Devuelve (valores, evidencia) solo con lo encontrado; nunca toca un campo que ya tiene valor.
    Un destinatario leído de la imagen solo se acepta si el directorio de funcionarios lo confirma.
    `transcribir` (opcional) lee una imagen con el modelo visual local para la fecha tapada por el sello."""
    import pypdfium2
    from personas import personas_conocidas
    anio = ficha.get('anio')
    anio = int(anio) if str(anio or '').isdigit() else None
    valores, evidencia, cache = {}, {}, {}

    def aceptable(fecha):
        return bool(fecha) and anio and int(str(fecha)[:4]) in (anio, anio - 1)

    def tinta():
        if 'tinta' not in cache:
            cache['tinta'] = ''
            if tesseract := tesseract_ejecutable():
                try:
                    with PDFIUM_LOCK:
                        documento = pypdfium2.PdfDocument(obtener_pdf())
                    cache['tinta'] = reconocer_pagina(documento, 0, 40, tesseract, psm=6, cabecera=True, tinta=True)
                except (RuntimeError, subprocess.SubprocessError, OSError, pypdfium2.PdfiumError):
                    pass
        return cache['tinta']

    if not ficha.get('fecha'):
        for numero, texto in enumerate(list(paginas or [])[:2], 1):
            hallada, prueba = {'anio': anio}, {}
            fecha_cabecera(texto, hallada, prueba)
            if aceptable(hallada.get('fecha')):
                valores['fecha'], evidencia['fecha'] = hallada['fecha'], {**prueba['fecha'], 'pagina': numero}
                break
        if 'fecha' not in valores and con_ocr:
            hallada, prueba = {'anio': anio}, {}
            fecha_cabecera(tinta(), hallada, prueba)
            if aceptable(hallada.get('fecha')):
                valores['fecha'] = hallada['fecha']
                evidencia['fecha'] = {**prueba['fecha'], 'origen': 'Cabecera leída sin sellos de color; verificar lectura OCR'}
        if 'fecha' not in valores and con_ocr:
            try:
                leida, pruebas, _, _ = leer_pdf(obtener_pdf())
            except Exception:  # PDF dañado o ausente: no se completa
                leida, pruebas = {}, {}
            fuente = pruebas.get('fecha') or {'origen': 'Nueva lectura OCR del PDF'}
            # «…de fecha 22 de marzo del 2024, emitido por…» cita otro documento: no es la fecha de este.
            if aceptable(leida.get('fecha')) and not re.search(r'\bfecha\s+\d|\bde\s+fecha\b', fuente.get('linea') or '', re.I):
                valores['fecha'], evidencia['fecha'] = leida['fecha'], fuente
        if 'fecha' not in valores and con_ocr and (tesseract := tesseract_ejecutable()):
            try:
                with PDFIUM_LOCK:
                    documento = pypdfium2.PdfDocument(obtener_pdf())
                    pagina = documento[0]
                    pil = pagina.render(scale=min(300 / 72, 3600 / max(pagina.get_size()))).to_pil()
            except (RuntimeError, OSError, pypdfium2.PdfiumError):
                pil = None
            fecha, linea, con_lugar = None, '', False
            if pil is not None:
                try:
                    fecha, linea, con_lugar = fecha_linea_lugar(pil, tesseract, anio)
                except (subprocess.SubprocessError, OSError):
                    pass
            if fecha:
                valores['fecha'] = fecha
                evidencia['fecha'] = {'linea': linea, 'pagina': 1, 'origen':
                    'Línea «Tamburco, …» tapada por el sello, leída en varias versiones; verificar en el PDF'}
            elif (pil is not None and transcribir and not FECHA_ROTULADA.search(chr(10).join(list(paginas or [])[:1]))
                  and (con_ia := fecha_con_ia(pil, anio, transcribir))[0]):
                fecha, linea = con_ia
                valores['fecha'] = fecha
                evidencia['fecha'] = {'linea': linea, 'pagina': 1, 'origen':
                    'Línea «Tamburco, …» tapada por el sello, leída por la IA local en varios recortes que coinciden; verificar en el PDF'}
            elif pil is not None and not con_lugar:
                # Sin línea de fecha en el documento: la del fechador del sello de recepción, rotulada como tal.
                # Si la línea existe pero no se pudo leer, no se usa el sello (es otra fecha, la de recepción).
                try:
                    fecha, linea = fecha_sello(pil, tesseract, anio)
                except (subprocess.SubprocessError, OSError):
                    fecha, linea = None, ''
            if fecha and 'fecha' not in valores:
                valores['fecha'] = fecha
                evidencia['fecha'] = {'linea': linea, 'pagina': 1, 'origen':
                    'Sello de recepción: el documento no indica su fecha de emisión; verificar el fechador en el PDF'}
    if buscar_destinatario and not str(ficha.get('destinatario') or '').strip():
        leido, fuentes = {}, {}
        extraer_intervinientes((list(paginas or []) or [''])[0], leido, fuentes)
        valor = leido.get('destinatario')
        if not valor and con_ocr:
            leido, fuentes = {}, {}
            extraer_intervinientes(tinta(), leido, fuentes)
            # De la imagen solo se conservan las personas que el directorio confirma (nombre y cargo).
            confirmadas = [p for p in normalizar_personas(leido.get('destinatario') or '').split('; ')
                           if p and personas_conocidas(p)]
            valor = '; '.join(confirmadas) or None
            if valor:
                fuentes['destinatario'] = {**fuentes.get('destinatario', {}), 'origen':
                    'Cabecera leída sin sellos de color; solo personas confirmadas por el directorio, verificar si hay más'}
        # Un nombre con cifras («TEC. 6000 FREDO…») es una mala lectura: mejor dejarlo para revisión.
        if valor and not re.search(r'\d{2}', valor.split(' · ')[0]):
            valores['destinatario'] = normalizar_personas(valor)
            evidencia['destinatario'] = fuentes.get('destinatario', {})
    return valores, evidencia
