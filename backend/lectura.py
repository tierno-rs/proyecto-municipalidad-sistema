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
from titulos import desde_pdf, desde_tsv, titulo_legible

from personas import normalizar_persona, normalizar_personas

from pypdf import PdfReader

TIPOS = ("Carta múltiple", "Carta", "Memorando múltiple", "Memorando", "Informe", "Oficio", "Resolución", "Acuerdo", "Contrato", "Otro")
# Variantes escritas en los documentos y en los nombres de archivo (plural, sin tildes).
# Informes con calificativo («INFORME TÉCNICO N° 003-2023…», «INFORME LEGAL N° 92-2023…»): son tipos propios del
# archivo (la carpeta INFORME-LEGAL los separa), no un «Informe» más.
TIPOS_CALIFICADOS = ("Informe técnico", "Informe legal", "Proveído")
PATRON_TIPOS = "|".join(map(re.escape, (
    "Informe técnico", "Informe tecnico", "Informe legal", "Proveído", "Proveido",
    "Cartas múltiples", "Cartas multiples", "Carta multiple", "Memorandos múltiples", "Memorando multiple",
    *TIPOS[:-1], "Memorándum múltiple", "Memorándum", "Memorandum", "Resolucion")))


def tipo_de_texto(texto):
    """«CARTAS MULTIPLES» → «Carta múltiple»; None si no es un tipo conocido."""
    clave = normalizar(texto).replace("memorandum", "memorando")
    clave = " ".join(re.sub(r"(?<=[a-z])s$", "", palabra) if len(palabra) > 4 else palabra for palabra in clave.split())
    return next((valor for valor in (*TIPOS, *TIPOS_CALIFICADOS) if normalizar(valor) == clave), None)
# «N°», «Nº», «N*», «N?», «Nro.», «N*:» y comillas: el OCR lee el «°» de muchas formas.
MARCA_NUMERO = r"N(?:[ÚU]MERO|RO\.?|[.°ºoOª?*\s“”\"'`:_])*"
# Siglas: «RR. HH - MDT» (punto y espacio) y «SEG CIU/MDT» (dos palabras antes de una barra) son una sola sigla.
TOKEN_SIGLA = r"[\w.]+(?:(?:(?<=\.)\s+(?=[A-Z]{2})|\s(?=[A-Z]{2,4}\s*[-–—/|]))[A-Z][\w.]*)*"
ENCABEZADO = re.compile(
    rf"^[\s_]*(?:FE\s+DE\s+ERRATAS\s*[:\-]?\s*)?({PATRON_TIPOS})(?:\s+DE\s+(?:ALCALD[IÍ]A|GERENCIA(?:\s+MUNICIPAL)?|CON[CS]EJO(?:\s+MUNICIPAL)?|BIENES|SERVICIOS?|LOCACI[OÓ]N\s+DE\s+SERVICIOS|CONSULTOR[IÍ]A|OBRAS?))?"
    # «N“01 14-2023»: el OCR lee el «°» como comillas y parte el número con un espacio («01 14» es 0114).
    # El año no puede seguir con otro dígito: «20123» (dígito doblado por el OCR) no es 2012.
    # «CARTA 018-2023/DC-MDT/MVR»: a veces falta el «N°»; entonces el número va pegado al año.
    rf"(?:[\s_]+{MARCA_NUMERO}[\s_]*[:.]?\s*|\s+(?=\d{{1,6}}\s*[-–—]\s*20\d\d))(\d{{1,8}}(?: \d{{1,4}})?(?:-[A-Za-z]{{1,4}}(?![A-Za-z]))?)\s*[-–—]\s*((?:19|[2-9]\d)\d{{2}})(?!\d)"
    # Siglas pegadas al año («2023DC-MDT/MVR») o separadas por guion, barra o raya.
    # «| RRPP-MDT»: la barra «/» leída como «|»; otro «|» suele ser el borde de un sello («| OA MONEIEAN |»).
    rf"((?:[A-Za-z][\w.]*)?(?:(?:\s*[-–—/.]+\s*|\s*\|\s*(?=[A-Z]{{2,}}[-/]))(?-i:{TOKEN_SIGLA}))*)", re.I,
)
# «INFORME N° 087-EACH-RO-MDT-2023»: el año va al final de las siglas.
ENCABEZADO_ANIO_FINAL = re.compile(
    rf"^\s*({PATRON_TIPOS})\s+{MARCA_NUMERO}\s*[:.]?\s*(\d{{1,6}})\s*[-–—]\s*([A-Za-z][\w.]*(?:\s*[-–—/]\s*[A-Za-z][\w.]*)*)"
    r"\s*[-–—/]\s*((?:20)\d{2})(?!\d)\.?\s*$", re.I)
# «INFORME N° 249-MDT/ULBP/RAB»: sin año; se toma el de la fecha del documento.
ENCABEZADO_SIN_ANIO = re.compile(
    rf"^\s*({PATRON_TIPOS})\s+{MARCA_NUMERO}\s*[:.]?\s*(\d{{1,6}})\s*[-–—]\s*((?:MDT|[A-Z]{{2,}}(?=[/-]))[A-Z./\-]*)\s*$", re.I)


def linea_solo_codigo(linea):
    """La línea es solo el código del documento («MEMORANDO N° 0026-2023-MDT/GM/FCD»), sin frase alrededor."""
    limpia = linea.strip()
    hallazgo = ENCABEZADO.match(limpia)
    return bool(hallazgo) and len(limpia) <= 70 and re.fullmatch(r'[\s.:;,_\-–—|]*', limpia[hallazgo.end():]) is not None


def leer_encabezado(linea):
    """(tipo, numero, anio, siglas) del código del documento en una línea, o None."""
    # Nombre de archivo con guiones: «MEMORANDO-N°-0026-2023-MDT-GM» → «MEMORANDO N° 0026-2023-MDT-GM».
    linea = re.sub(r'^(\W*[A-Za-zÁÉÍÓÚáéíóúñÑ ]+?)[-_]+(N(?:RO|[°ºª*.o])\.?)[-_\s]*(?=\d)', r'\1 \2 ', linea)
    if hallazgo := ENCABEZADO.match(linea):
        tipo, correlativo, anio, siglas = hallazgo.groups()
    elif hallazgo := ENCABEZADO_ANIO_FINAL.match(linea):
        tipo, correlativo, siglas, anio = hallazgo.groups()
    elif hallazgo := ENCABEZADO_SIN_ANIO.match(linea):
        tipo, correlativo, siglas = hallazgo.groups()
        anio = None
    else:
        return None
    siglas = re.sub(r"\s*\|\s*", "/", siglas or "")
    siglas = re.sub(r"\s*[-–—]\s*", "-", siglas)
    siglas = re.sub(r"\s*([/.])\s*", r"\1", siglas)
    siglas = re.sub(r"^[-/.]+", "", siglas).strip(" -/")
    siglas = re.sub(r"\.(?=[/-])", "", siglas)  # «IMG./RRPP» → «IMG/RRPP»
    siglas = re.sub(r"(?<![\w.])0(?=[A-Z]{2})", "O", siglas)  # «0FC» → «OFC»
    # «MDI» es «MDT» mal leído (esa sigla no existe); una letra suelta al final («-Ó») es una mancha.
    siglas = re.sub(r"(?<![A-Za-z])M[DO0][IT1](?![A-Za-z])", "MDT", siglas)
    # «MDT/EM/FCD», «BM/MDT», «MDT/6M»: la G de «GM» (Gerencia Municipal) mal leída junto a MDT.
    if re.search(r'(?<![A-Za-z])MDT(?![A-Za-z])', siglas):
        siglas = re.sub(r"(?<![A-Za-z])[EB68]M(?![A-Za-z])", "GM", siglas)
    siglas = re.sub(r"[-/.](?:[^\x00-\x7f]|[a-z])$", "", siglas).rstrip(".")
    return tipo_de_texto(tipo), correlativo.replace(' ', ''), int(anio) if anio else None, re.sub(r"\s+", "-", siglas)


ETIQUETAS = {
    "asunto": r"asunto",
    "remitente": r"de|remitente",
    "destinatario": r"para|a|destinatario",
    "fecha": r"fecha",
    "presentado_por": r"presentado\s+por",
}
ETIQUETAS_AMPLIAS = {"remitente": r"de|del", "destinatario": r"para|al|a"}
TITULOS_PERSONA = (r"C\.?\s?P\.?\s?C\.?C?\.?|CPCC?\.?|CPE\.?|ING\.?|ABOG?\.?|LIC\.?|SR[A]?\.?|DR[A]?\.?|ECON\.?|ARQ\.?|MG\.?|"
                   r"PROF\.?|BACH\.?|TEC\.?|CAP\.?|SS\s+PNP")
MESES = "enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre diciembre".split()
MAX_PAGINAS = 100
MAX_TEXTO_PAGINA = 12000
MAX_TEXTO_TOTAL = 180000
MAX_SEGUNDOS_LECTURA = 45
# Cada página más suma tiempo de lectura: con un tope fijo, un PDF de 14 páginas quedaba leído hasta la 6.ª.
SEGUNDOS_POR_PAGINA = 9
PDFIUM_LOCK = Lock()


def anio_minimo_archivo():
    """Primer año que guarda el archivo (gestión 2023-2026). Un año anterior en un código es un error del
    OCR («013- 20123» leído como 2012). ARCHIVO_ANIO_MINIMO lo cambia si se digitalizan años anteriores."""
    try:
        return int(os.getenv('ARCHIVO_ANIO_MINIMO', '2023'))
    except ValueError:
        return 2023


def normalizar(texto):
    return "".join(c for c in unicodedata.normalize("NFD", texto.casefold()) if not unicodedata.combining(c))


# Nombres de mes y variantes usadas en Perú ("setiembre") y abreviaturas frecuentes.
NUMERO_MES = {**{mes: i + 1 for i, mes in enumerate(MESES)},
              'setiembre': 9, 'ene': 1, 'feb': 2, 'mar': 3, 'abr': 4, 'may': 5, 'jun': 6, 'jul': 7,
              'ago': 8, 'set': 9, 'sep': 9, 'sept': 9, 'oct': 10, 'nov': 11, 'dic': 12}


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
    empatados = [(mes, n) for mes, n in NUMERO_MES.items() if len(mes) >= 4 and distancia(palabra, mes) == error]
    if error <= permitido and len({n for _, n in empatados}) == 1:
        return numero
    # Empate («mazo»: a un error de «marzo» y de «mayo»): el sello suele borrar letras, no cambiarlas.
    # Gana el único mes que contiene todas las letras leídas en orden; si son varios, no se adivina.
    if error == 1:
        enteros = {n for mes, n in empatados if es_subsecuencia(palabra, mes)}
        if len(enteros) == 1:
            return enteros.pop()
    return None


def es_subsecuencia(corta, larga):
    letras = iter(larga)
    return all(letra in letras for letra in corta)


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
    if not re.fullmatch(r'[\d/.\-]+', texto):
        # «19? de Abril»: signo pegado al día. «Tamburco2ldejuliodel 2093»: palabras pegadas por el OCR.
        texto = re.sub(r'(\d)[?*°º]+(?=\s)', r'\1', texto)
        # «8l de enero»: el 3 del día leído como 8 (81 no existe) → «3l» → 31.
        texto = re.sub(r'\b8([1lIÍ])(?=\s*de\b)', r'3\1', texto)
        texto = re.sub(r'(?i)([a-z]{3})(\d)', r'\1 \2', texto)
        texto = re.sub(rf'(?i)\b([0-9][0-9lI]?)de({"|".join(MESES)}|setiembre)(del?)?', r'\1 de \2 \3 ', texto)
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


def normalizar_etiquetas(pagina):
    """«PARA —— : CPC. …», «ASUNTO — : …», «REFER. + INFORME…», «A :: CPC …»: etiquetas del encabezado con rayas o
    signos dobles en lugar de los dos puntos → «PARA : …»."""
    pagina = re.sub(r'(?im)^(\W{0,2}(?:PARA|PAR[AÁ]|ASUNTO|REFER\.?|REFERENCIA|REF\.?|FECHA|DE|DEL|AL|A))[ \t]*(?:[—–\-]+[ \t]*:?|::|\+)[ \t]*',
                    r'\1 : ', pagina or '')
    # «PARA» sola en una línea y «: DENIS GIOVANNI…» en la siguiente.
    pagina = re.sub(r'(?im)^(\W{0,2}(?:PARA|ASUNTO|DE|AL|A))[ \t]*(?:\r?\n[ \t]*)+:[ \t]*(?=\S)', r'\1 : ', pagina)
    # «FARA CPE. ERICO…», «PARA CPC. …» sin dos puntos, «FEGHA — :…»: etiqueta mal leída o sin separador.
    pagina = re.sub(r'(?m)^(\W{0,2})(?:FARA|PAPA|PARA)[ \t]*[<«]?[ \t]*(?=(?:C\.?\s?P|ING|ABOG|LIC|ECON|ARQ|SR|DR|MG|PROF|TEC)\w*[.,])', r'\1PARA : ', pagina)
    pagina = re.sub(r'(?m)^(\W{0,2})FEGHA\b', r'\1FECHA', pagina)
    if not re.search(r'(?im)^\W{0,2}A\s*S\s*U\s*N\s*T\s*O\b', pagina):
        # «PARA : CPC. EVELIA…», su cargo y luego «: REMITIR CERTIFICACIÓN…» sin la etiqueta ASUNTO (no se imprimió
        # o el OCR la perdió): la primera línea que empieza con «:» en las 4 siguientes a PARA es el asunto.
        lineas = pagina.split('\n')
        for i, linea in enumerate(lineas):
            if re.match(r'^\W{0,2}PARA\s*:', linea):
                for j in range(i + 1, min(i + 5, len(lineas))):
                    if re.match(r'^\W{0,2}(?:FECHA|REF)', lineas[j], re.I):
                        break
                    if re.match(r'^\s*:\s*[A-ZÁÉÍÓÚÑ¿]', lineas[j]):
                        lineas[j] = 'ASUNTO ' + lineas[j].strip()
                        break
                break
        pagina = '\n'.join(lineas)
    return pagina


def _sugerir(paginas):
    ficha, evidencia = {}, {}
    paginas = [normalizar_etiquetas(p) for p in paginas]
    # La ficha pertenece al documento principal (primera pagina).
    # Los encabezados y destinatarios de anexos no deben completar sus campos.
    for numero, pagina in enumerate(paginas[:1], 1):
        if 'asunto' not in ficha:
            asunto, fuente = extraer_asunto(pagina)
            if asunto:
                ficha['asunto'] = asunto
                evidencia['asunto'] = {'pagina': numero, 'linea': fuente}
        en_cabecera = True
        for orden, linea in enumerate(pagina.splitlines()):
            # El cuerpo de un acuerdo o resolución (VISTO, CONSIDERANDO, «Que, …») cita otros documentos
            # («el Informe N°856-2023-…»): su código nunca es el del documento.
            if re.match(r'^\s*(?:SE[ÑN]OR|ASUNTO|REF\b|REFERENCIA|PRESENTE|A\s*:|DE\s*:|VISTOS?\b|CONSIDERANDO|'
                        r'POR\s+CUANTO|SE\s+RESUELVE|ACUERDA\b|Que\s*[,:])', linea, re.I) \
                    or re.search(r'\bConste\s+por\b|\bCERTIFICA\s+QUE\b|\bHABIENDO\s+CONSTATADO\b|\bmediante\s*$', linea, re.I):
                # Contratos («Conste por el presente… mediante Resolución de Alcaldía N° 002-2023») y certificados
                # («…SEGÚN EL INFORME N° 025-2023-HAH/PM/MDT»): lo que sigue cita otros documentos.
                en_cabecera = False
            if en_cabecera and "tipo" not in ficha and (hallazgo := leer_encabezado(linea)):
                tipo, correlativo, anio, siglas = hallazgo
                ficha.update(tipo=tipo, numero=correlativo, anio=anio, siglas=siglas)
                if anio is None:
                    del ficha['anio']
                for campo in ("tipo", "numero", "anio", "siglas"):
                    if ficha.get(campo):
                        evidencia[campo] = {"pagina": numero, "linea": linea.strip()[:500]}
            if numero == 1 and not en_cabecera and "tipo" not in ficha and orden < 30 \
                    and not re.search(r'\b(?:VISTOS?|CONSIDERANDO|RESUELVE|ACUERDA)\b|^\s*Que\s*[,:]', pagina[:pagina.find(linea)], re.I | re.M) \
                    and linea_solo_codigo(linea) and (hallazgo := leer_encabezado(linea)):
                # El OCR leyó el código («MEMORANDO N° 0026-2023-MDT/GM/FCD») debajo de AL/ASUNTO/FECHA: una línea que
                # es solo el código vale como el del documento; las citas del texto van dentro de una frase.
                tipo, correlativo, anio, siglas = hallazgo
                ficha.update(tipo=tipo, numero=correlativo, anio=anio, siglas=siglas)
                if anio is None:
                    del ficha['anio']
                for campo in ("tipo", "numero", "anio", "siglas"):
                    if ficha.get(campo):
                        evidencia[campo] = {"pagina": numero, "linea": linea.strip()[:500], "origen": "Código del documento (el OCR lo leyó debajo de la cabecera)"}
            if numero == 1 and "fecha" not in ficha and re.match(r"^\s*tamburco\s*[,;]", linea, re.I):
                try:
                    ficha["fecha"] = fecha_documental(linea.strip())
                    evidencia["fecha"] = {"pagina": numero, "linea": linea.strip()[:500]}
                except ValueError:
                    pass
            for campo, etiquetas in ETIQUETAS.items():
                if campo in ficha:
                    continue
                match = re.match(rf"^\s*(?:{etiquetas})\s*:\s*(.+)$", linea, re.I) or (
                    # El OCR lee «PARA :» como «PARÁ :» o «PARA ¿LIC.».
                    campo == 'destinatario' and re.match(r"^\s*PAR[AÁ]\s*[:¿;+]\s*[¿]?\s*(.+)$", linea, re.I)) or (
                    # Bloque A/DE del encabezado con los dos puntos mal leídos: «AL :», «DEL :», «A 2 CPC.»,
                    # «DE + Abog.», «Para 7 C.P.C», «DE *:», o sin ellos delante de un título («A Cpc. Fidencio»).
                    orden < 40 and campo in ('remitente', 'destinatario') and re.match(
                        rf"^\W{{0,2}}(?:{ETIQUETAS_AMPLIAS[campo]})(?:\s*[:;+*'’]+\s*|\s+[237z]\s+|\s+(?=(?:{TITULOS_PERSONA})\s))(.+)$",
                        linea, re.I)) or (
                    # «Fecha 03/01/2023», «FECHA 2 Tamburco, …»: sin los dos puntos.
                    orden < 40 and campo == 'fecha' and re.match(r"^\W{0,2}fecha(?:\s+[23z]\s+|\s+(?=\d{1,2}[/.-]\d))(.+)$", linea, re.I))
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
    if not (isinstance(anio, int) and anio_minimo_archivo() <= anio <= date.today().year + 1):
        hallado = re.search(rf'(?:{PATRON_TIPOS})\s*N\W{{0,3}}\s*\d{{1,6}}\s*[-–]\s*((?:19|20)\d{{2}})\b', texto, re.I)
        anio = int(hallado[1]) if hallado and int(hallado[1]) <= date.today().year + 1 else None
    # «Lima, 21 de noviembre de 2023» (carta de otra ciudad) puede ir debajo del destinatario: la línea
    # completa «Ciudad, día de mes de año» vale aunque esté después de «Señor … Presente».
    lugar_fecha = [l for l in lineas[:40] if re.match(
        r'^\W{0,3}[A-ZÁÉÍÓÚÑ][a-záéíóúñ]+(?:\s+[A-ZÁÉÍÓÚÑa-záéíóúñ]+)?\s*,\s*\d{1,2}\s+de\s+[A-Za-záéíóúñ]+\s+(?:de|del)\s+(?:19|20)\d\d\b', l)
        and not re.search(r'\bfecha\b|\bref', l, re.I)]
    # Primero las líneas con el nombre del lugar; después cualquier otra línea de cabecera.
    for linea in [*rotuladas, *sorted(candidatas, key=lambda l: not LUGAR_OCR.search(l)), *lugar_fecha]:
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
# «C.C. :», «c/c», «CC :» (con copia) y «DE»/«DEL» con los dos puntos mal leídos también cierran el bloque «A:».
FIN_DESTINATARIOS = re.compile(r'^(?:(?:PRESENTE|ASUNTO|REF|FECHA|CARTA|OFICIO|DE\s*[:.]|POR\s+MEDIO|TENGO|ES\s+GRATO|ATENTAMENTE)\b'
                               r'|DE\s*[;+*]|DEL?\s+[:;+*23]\s|C\.?\s?C\.?\s*:|C/[CE]\b|CC\s*:|ATENCI[OÓ]N\b)', re.I)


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


def etiqueta_a(linea):
    """«A : CPC. …» o «A. ING. …»: la etiqueta de una sola letra se confunde con manchas del sello
    («a. 4»), así que solo vale en mayúscula con «:» o «-», o con «.» seguido del título de una persona."""
    m = re.match(r'^[AÁ]\s*[:\-]\s*(.*)$', linea) or re.match(r'^[AÁ]\s*\.\s*(.*)$', linea)
    if m and (linea.lstrip('AÁ ').startswith((':', '-')) or TITULO_PERSONA.match(m[1])):
        return m
    return None


def persona_plausible(texto):
    """Dos palabras de tres o más letras, o una larga («ALCALDE»): «CPC. EVELIA MORA SIERRA» sí; «EME (NA», «4» no."""
    palabras = re.findall(r'[A-Za-zÁÉÍÓÚÑáéíóúñ]{3,}', texto or '')
    return len(palabras) >= 2 or any(len(p) >= 5 for p in palabras)


def extraer_intervinientes(texto, ficha, evidencia):
    lineas = [linea.strip() for linea in texto.splitlines() if linea.strip()]
    for i, linea in enumerate(lineas):
        if not ficha.get('destinatario') or re.match(r'^(?:[AÁ]|PARA|DESTINATARIO)\s*:', linea, re.I):
            etiqueta = re.match(r'^(?:SE[ÑN]OR(?:\(A\)|A|ES)?|DESTINATARIO|PARA)\s*[:.\-]\s*(.*)$', linea, re.I) \
                or etiqueta_a(linea)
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
                    if re.match(r'^(?:PRESENTE|ASUNTO|REF|FECHA|CARTA|OFICIO|DE)\b', siguiente, re.I) \
                            or FIN_DESTINATARIOS.match(re.sub(r'^[^\wÁÉÍÓÚÑ]+', '', siguiente)):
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
                # Una mancha del sello no es una persona: «a. 4 / EME (NA» se descarta y se sigue buscando.
                if valores and persona_plausible(' '.join(valores)):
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


def limpiar_asunto_ocr(asunto):
    """Quita lo que el OCR pega al asunto: los dos puntos o una letra suelta delante («z INFORME…»,
    «, PLAN…», «— NOMBRAMOS…») y restos de sellos detrás («| 2 1 JUL 202% |», «! 2 3 prop 2», «(AAA A)»)."""
    # Una «A», «Y», «O» o «E» delante puede ser parte del asunto («A FAVOR DE…»): esas se conservan.
    asunto = re.sub(r'^(?:[\s,:;.+—–\-_|>*]|[zZ3Éb-df-hj-np-xBCDFGHJ-NP-XZ]\s(?=[A-ZÁÉÍÓÚÑ¿]))+', '', asunto)
    asunto = re.sub(r'^Zdo\b', '2do', asunto)
    asunto = re.split(r'\s+[|!]\s|\s+\|\s*\d|\s>\.\s', asunto, maxsplit=1)[0]
    asunto = re.sub(r'\s*\(?\bA{2,}(?:\s+A{1,4})*\)?\s*$', '', asunto)
    while True:
        recortado = re.sub(r'\s+(?:\d{1,3}%?|[a-z]{1,3}|[A-Z]{1}|[^\w\s“”"().]+)\s*$', '', asunto)
        if recortado == asunto:
            break
        asunto = recortado
    return corregir_palabras_ocr(asunto.strip(' :;,|'))


# Palabras frecuentes de los asuntos municipales: el OCR las deforma («PRESIÓAAESTAL», «DESIENACIÓN», «INFURME»).
VOCABULARIO_ASUNTO = ('PRESUPUESTAL', 'PRESUPUESTO', 'CERTIFICACIÓN', 'CRÉDITO', 'DESIGNACIÓN', 'ACREDITACIÓN', 'RESOLUCIÓN',
                      'AUTORIZACIÓN', 'INFORME', 'INFORMACIÓN', 'REMITIR', 'DOCUMENTOS', 'DOCUMENTO', 'GIRADO', 'SOLICITO',
                      'MUNICIPALIDAD', 'TAMBURCO', 'GERENTES', 'ALCALDÍA', 'PLANEAMIENTO', 'CONTABILIDAD', 'TESORERÍA',
                      'ASIGNACIÓN', 'APROBACIÓN', 'RESPONSABLE', 'REGISTRO', 'PROCEDER', 'FACCIONAR', 'MUNICIPAL')
# Palabras válidas parecidas a las del vocabulario: nunca se «corrigen» (SOLICITUD no es SOLICITO).
PALABRAS_VALIDAS = frozenset(normalizar(p).upper() for p in (
    'SOLICITUD', 'SOLICITA', 'SOLICITAMOS', 'SOLICITAN', 'INFORMES', 'INFORMA', 'INFORMAR', 'INFORMATIVO', 'DOCUMENTARIO',
    'RESOLUCIONES', 'AUTORIZA', 'AUTORIZAR', 'REGISTROS', 'REGISTRAR', 'GERENTE', 'GERENCIA', 'MUNICIPALES', 'PRESUPUESTARIO',
    'PRESUPUESTARIA', 'PRESUPUESTOS', 'CERTIFICADO', 'CERTIFICA', 'CREDITOS', 'PROCEDE', 'PROCEDA', 'REMITE', 'REMITO', 'REMITA',
    'REMITIDO', 'DESIGNA', 'DESIGNAR', 'ASIGNA', 'ASIGNAR', 'APROBAR', 'APRUEBA', 'RESPONSABLES', 'DOCUMENTADO', 'DOCUMENTADA',
    'ACREDITA', 'ACREDITAR', 'GIRADOS', 'CONTABLE', 'TESORERO', 'ALCALDE', 'PLANEAR', 'MUNICIPIO', 'INFORMACIONES'))


def corregir_palabras_ocr(texto):
    """«CERTIFICACIÓN DE CRÉDITO PRESIÓAAESTAL» → «… PRESUPUESTAL»; «DESIENACIÓN» → «DESIGNACIÓN».
    Solo cambia palabras de 6+ letras muy parecidas (≥ 0,8) a una del vocabulario y que no sean ya una palabra
    del vocabulario o su plural."""
    import difflib
    claves = {normalizar(p).upper(): p for p in VOCABULARIO_ASUNTO}
    # «CRÉDITO PRESUPU», «CREDIT RRESUPUESTA», «CRÉDITO P ESUPUESTAL. 31 EN»: la frase fija completa.
    texto = re.sub(r'\bGON(?= LA\b| EL\b| LOS\b| LAS\b)', 'CON', texto)  # «PROCEDER GON LA FASE…»
    texto = re.sub(r'\s+[A-Z]{3}/\d{2,4}\s*$', '', texto)  # «… FEB/202»: fechador del sello pegado al final
    texto = re.sub(r'(?i)\b(CERTIFICACI[OÓ]N\s+DE\s+)CR[EÉ]DIT\w*\s+(?:PRE\s|P\s)?[^\s]*[PR]?\s?[^\s]*(?:\s+\S{1,3})*\s*$',
                   lambda m: m[1] + ('CRÉDITO PRESUPUESTAL' if m[0].isupper() or m[1].isupper() else 'crédito presupuestal'), texto)

    def cambiar(m):
        palabra = m[0]
        clave = normalizar(palabra).upper()
        if len(clave) < 6 or clave in claves or clave in PALABRAS_VALIDAS or any(clave.startswith(c) for c in claves):
            return palabra
        parecida = difflib.get_close_matches(clave, claves, n=1, cutoff=0.8)
        if not parecida:
            return palabra
        nueva = claves[parecida[0]]
        return nueva if palabra.isupper() else nueva.capitalize() if palabra[:1].isupper() else nueva.lower()
    return re.sub(r'[A-Za-zÁÉÍÓÚÑáéíóúñ]+', cambiar, texto)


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
                if re.match(r'^\s*(?:REF\b|REFER\b|REFERENCIA\b|FECHA\b)', candidata, re.I):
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
            if re.match(r'^(?:\S{1,3}\s+)?(?:REF(?:ER|ERENCIA)?\b|FECHA\b|OBRA\s*:|DE\s*[:.]|PARA\s*[:.]|A\s*[:.]|ANEXO\b|ADJUNTO\b|ATENTAMENTE\b|POR\s+MEDIO\b|TENGO\b|ME\s+DIRIJO\b|ES\s+GRATO\b|PRESENTE\b|[-_=]{3})', valor, re.I) \
                    or re.search(r'\b(?:tamburco|abancay)\s*,?\s*\d{1,2}\s+de\s+[a-z]', valor, re.I):
                break
            partes.append(valor)
            if len(partes) >= 4:
                break
        asunto = limpiar_asunto_ocr(re.sub(r'\s+', ' ', ' '.join(partes)).strip())[:500]
        if asunto:
            return asunto, (linea.strip() + ' ' + asunto)[:500]
    return '', ''


CONFUSIONES_OCR = {frozenset(par) for par in ('38', '08', '68', '58', '56', '17', '09', '69', '89', '35', '23', '27', '01', '14')}


# Único par que el OCR confunde de forma sistemática en estos encabezados (438 ↔ 488): solo con él
# prevalece el nombre del archivo. Con otros dígitos (051 ↔ 052, 045 ↔ 046) el archivo pudo estar
# mal nombrado: se pide revisión mostrando ambos números.
CONFUSION_CODIGO = frozenset({frozenset({'3', '8'})})


def ceros_mal_leidos(leido, esperado):
    """«901» leído donde el nombre del PDF dice «001»: el número escrito a mano en el espacio del sello
    («OFICIO N° __-2023») y los ceros de relleno mal leídos. Solo difieren los ceros iniciales del nombre."""
    leido, esperado = str(leido), str(esperado)
    if len(leido) != len(esperado) or not (leido.isdigit() and esperado.isdigit()) or not esperado.startswith('0'):
        return False
    ceros = len(esperado) - len(esperado.lstrip('0'))
    return leido[ceros:] == esperado[ceros:] and leido[:ceros] != esperado[:ceros]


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
CODIGO_LIBRE = re.compile(r'^\s*(.+?)\s+N(?:[ÚU]MERO|[.°ºoOª?*\s])*\s*[:.]?\s*(\d{1,8}(?:-[A-Za-z]{1,4}(?![A-Za-z]))?)'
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
        # «CERTIFICADO DOMICILIAIO»: una carpeta escrita con una falta sigue nombrando el tipo.
        parecidas = lambda a, b: a == b or (len(a) > 5 and distancia(a, b) <= (2 if len(a) >= 9 else 1))
        esperado = singular(clave_prefijo)[:len(palabras)]
        if not palabras or len(esperado) != len(palabras) or not all(map(parecidas, singular(palabras), esperado)):
            continue
        if singular(palabras) != esperado:
            palabras = clave_prefijo[:len(palabras)]  # se toma la ortografía del nombre del PDF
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
# El OCR suele cortar la primera letra del margen («istema Integrado», «ódulo de Logística»).
SIGA = re.compile(r'S?istema\s+Integrado\s+de\s+Gest|Integrado\s+de\s+Gesti[oó]n\s+Administrativa|M?[oó]dulo\s+\w{2}\s+Log[ií]stica|Cuadro\s+Adquisic', re.I)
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
    # Sin restos del sello al final de la línea («GERENCIA MUNICIPAL ' PS CEMIS»).
    centro = re.search(r"(?:Centro\s+de\s+Costo|Direcci[oó]n\s+Solicitante)\s*[:;]?\s*[\d.]*\s*([A-ZÁÉÍÓÚÑ][A-ZÁÉÍÓÚÑ ,.-]{4,80}?)\s*(?:[\'’|].*)?$", texto, re.M)
    # «UNIDAD EJECUTORA —: 009 …»: el OCR a veces lee una raya antes de los dos puntos.
    ejecutora = re.search(r'UNIDAD\s+EJECUTORA[\s—–\-]*[:;]?\s*\d*\s*(MUNICIPALIDAD\s+(?:DISTRITAL|PROVINCIAL)\s+DE\s+[A-ZÁÉÍÓÚÑ]{4,})', texto)
    if not (hallado := centro or ejecutora):
        return None
    nombre = re.sub(r'\s+RECIBID[OA]?\b.*$', '', ' '.join(hallado[1].split()), flags=re.I).strip(' .,-')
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
    es_pedido = not anexo and (re.search(r'^[ \t]*PEDIDO\s+DE\s+(?:SERVICIO|COMPRA)\s+N', texto[:1200], re.I | re.M)
                               or normalizar(str(ficha.get('tipo') or '')).startswith('pedido de')) \
        and not re.search(r'ORDEN\s+DE\s+(?:SERVICIO|COMPRA)\s+N', texto[:1200], re.I)
    pedido = None if not es_pedido else (
        re.search(r'^[ \t]*PEDIDO\s+DE\s+\S+\s+N\W{0,4}[ \t]*\|?[ \t]*(\d{4,10})', texto[:1200], re.I | re.M)
        or re.search(r'Recuadro Número del documento: (\d{4,10})', texto))
    if pedido and int(pedido[1]):
        ficha['numero'] = str(int(pedido[1])).zfill(4)
        evidencia['numero'] = {'pagina': 1, 'linea': pedido[0], 'formulario': True,
                               'origen': 'Número del pedido impreso en el recuadro'
                                         + (f' (el «{numero_archivo}» del nombre es el N° del anexo)' if numero_archivo else '')}
    if es_pedido:
        numero_pedido = int(pedido[1]) if pedido and int(pedido[1]) else int(re.sub(r'\D', '', str(ficha.get('numero') or numero_archivo or '0')) or 0)
        clase = re.search(r'PEDIDO\s+DE\s+(?:SERVICIO|COMPRA)', texto, re.I)
        clase = ' '.join(clase[0].split()).capitalize() if clase else str(ficha.get('tipo') or 'Pedido')
        # «Motivo : …», «Moiivo « …» (OCR) o el motivo impreso justo encima de la etiqueta.
        motivos = [m for m in (
            re.search(r'^\W*M[o0][tiíl1]{1,3}vo[ \t]*[:;.\-«"“]*[ \t]*([^\r\n]{8,})(\s*\n\s*[*]?[ \t]*[A-ZÁÉÍÓÚÑ][A-ZÁÉÍÓÚÑ ,.]+?\r?$)?', texto, re.M),
            re.search(r'^\W*-?\s*((?:SERVICIO|REQUERIMIENTO|ADQUISICI[OÓ]N|CONTRATACI[OÓ]N)\b[^\n]{10,})\n\s*Motivo\s*$()', texto, re.M),
            re.search(r'^[ \t]*Motivo[ \t\r]*\n\s*[+*\-]?\s*([^\n]{10,})()', texto, re.M)) if m]
        for motivo in motivos if not ficha.get('asunto') else ():
            contenido = asunto_legible(motivo[1] + ' ' + re.sub(r'^\s*\*?\s*', '', motivo[2] or ''))
            # Un motivo dice qué se pide: sin restos del OCR delante («+ », «pri », «dolo poo») y con la
            # palabra que lo nombra; si no, es otra línea («ntregar a Sría)», «Fl ccacono») y se prueba la siguiente.
            clave = re.search(r'\b(?:SERVICIOS?|REQUERIMIENTO|ADQUISICI[OÓ]N|CONTRATACI[OÓ]N|COMPRA)\b', contenido or '', re.I)
            contenido = contenido[clave.start():] if clave and clave.start() <= 25 else ''
            if contenido:
                ficha['asunto'] = (f'{clase} N° {numero_pedido}: {contenido}' if numero_pedido else contenido)[:500]
                evidencia['asunto'] = {'pagina': 1, 'linea': motivo[0].strip(), 'origen': 'Motivo del pedido'}
                break
        # Quien pide es la dirección solicitante, no la unidad ejecutora impresa en todos los formatos.
        if (emisor := remitente_siga(texto)) and emisor[1]['origen'].startswith('Dirección'):
            ficha['remitente'], evidencia['remitente'] = emisor
        # El pedido se imprime en el Módulo de Logística y va a esa unidad, que lo atiende.
        if not ficha.get('destinatario') and SIGA.search(texto[:1500] + ' Módulo de Logística' * (not pedido is None)):
            ficha['destinatario'] = 'Unidad de Logística - Municipalidad Distrital de Tamburco'
            evidencia['destinatario'] = {'pagina': 1, 'linea': (pedido[0] if pedido else 'Módulo de Logística').strip(),
                                         'origen': 'Pedido del SIGA (Módulo de Logística): se dirige a la Unidad de Logística'}
        # Lo pide la Gerencia Municipal: lo emite la Gerencia. Si lo pide otra área, la Gerencia lo recibe.
        if not ficha.get('movimiento') and ficha.get('remitente'):
            propio = 'gerencia municipal' in normalizar(ficha['remitente']) and 'sub' not in normalizar(ficha['remitente'])
            ficha['movimiento'] = 'Emitido' if propio else 'Recibido'
            evidencia['movimiento'] = {'pagina': 1, 'origen': f'Dirección solicitante: {ficha["remitente"]}'}
    if numero_archivo and not ficha.get('numero'):
        ficha['numero'] = str(int(re.sub(r'\D', '', numero_archivo) or 0)).zfill(4)
        evidencia['numero'] = {'origen': 'Nombre del PDF', 'linea': numero_archivo}
    impreso = None if anexo else re.search(r'ORDEN\s+DE\s+\S+\s+N\W{0,4}\s*\|?\s*(\d{4,8})', texto, re.I)
    if not impreso and not anexo and (recuadro := re.search(r'ORDEN\s+DE\s+\S+\s+N\W{0,4}\s*\|?\s*_?([oO0]{1,4}\d{3,7})\b', texto, re.I)):
        impreso = recuadro  # «N*[_oo01074 |]»: los ceros del recuadro leídos como «o»
    # El recuadro del SIGA tiene siete cifras: «00000107» (ocho) es una lectura con una cifra perdida o de más.
    if impreso and not ficha.get('numero') and len(impreso[1]) == 7 and int(impreso[1].lower().replace('o', '0')):
        ficha['numero'] = str(int(impreso[1].lower().replace('o', '0'))).zfill(4)
        evidencia['numero'] = {'pagina': 1, 'linea': impreso[0].strip(), 'origen': 'Número impreso en el recuadro de la orden'}
    if impreso and ficha.get('numero') and int(impreso[1].lower().replace('o', '0')) != int(re.sub(r'\D', '', ficha['numero']) or 0):
        # Como en las cartas, vale el número impreso y la diferencia queda para revisar.
        ficha['numero'] = str(int(impreso[1].lower().replace('o', '0'))).zfill(4)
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
    if not casillas and impreso:
        # Sin la cabecera «Día Mes Año» leída: las casillas con dos barras junto al título («[os | 06 | 2025»).
        # El OCR lee el 0 como «o» y el 5 como «s»: solo se corrige el día, de dos caracteres.
        cerca = texto[impreso.end():impreso.end() + 260]
        if (barras := re.search(r'([0-9oOsSlIzZ]{1,2})\s*\|\s*(\d{1,2})\s*\|\s*((?:19|20)\d{2})\b', cerca)):
            dia = barras[1].lower().translate(DIGITOS_OCR)
            if dia.isdigit():
                casillas = [barras[0], dia, barras[2], barras[3]]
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


from titulos import LEMA
TAMBURCO_GM = 'Gerencia Municipal - Municipalidad Distrital de Tamburco'
MESES_FECHA = r'(\d{1,2})\s*(?:d[ií]as\s+del\s+mes\s+)?de\s+([A-Za-zé]+)\s+(?:del?\s+)?(?:a[ñn]o\s+)?((?:19|20)\d{2})'
# Entre el día y «días del mes» puede quedar ruido del sello que cae encima («a los 7 S mnprafio | días…»).
FECHA_FIRMA = (r'(?:suscribe|firman)\b.{0,160}?(?:al|a\s+los|el)\s+(\d{1,2})\s*(?:[^\d\n]{0,25}?d[ií]as\s+del\s+mes\s+)?'
               r'de\s+([A-Za-zé]+)\s+(?:del?\s+)?(?:a[ñn]o\s+)?((?:19|20)\d{2})')


def _plano(texto):
    return ' '.join(str(texto or '').split())


def _fecha_texto(dia, mes, anio):
    numero = NUMERO_MES.get(normalizar(mes)) or mes_ocr(normalizar(mes))
    try:
        return date(int(anio), int(numero), int(dia)).isoformat() if numero else None
    except ValueError:
        return None


# Documentos que se titulan solo con su tipo y llevan el número aparte («N*061»).
TITULOS_CON_NUMERO_SUELTO = ('Certificado domiciliario',)
# «N*061», «N° 061», «Nº 61»: el número suelto que llevan algunos documentos sin código (certificados).
NUMERO_SUELTO = re.compile(r"""^\W*N(?:RO\.?|[°º*o.?ª“”„"'`%\s])*\s*[:.]?\s*([0-9OoIlSsZz]{1,5})\W*$""")


def titulo_con_numero_suelto(ficha, evidencia, paginas, original=''):
    """«N*061» / «CERTIFICADO DOMICILIARIO» al inicio de la página 1, sin código «N° 061-2025-…»
    ni nombre de PDF útil («Scan2026….pdf»): el tipo sale del título, que ocupa toda la línea,
    y el número de una línea que solo dice «N° 061» pegada a ese título (no del cuerpo)."""
    if ficha.get('tipo') or not paginas:
        return
    lineas = [l.strip() for l in (paginas[0] or '').splitlines() if l.strip()][:12]
    for i, linea in enumerate(lineas):
        limpia = re.sub(r'[^\wÁÉÍÓÚÑáéíóúñ ]', ' ', linea)
        if not (tipo := tipo_de_texto(limpia) or next((t for t in TITULOS_CON_NUMERO_SUELTO if normalizar(t) == ' '.join(normalizar(limpia).split())), None)):
            continue
        ficha['tipo'] = tipo
        evidencia['tipo'] = {'pagina': 1, 'linea': linea[:300], 'origen': 'Título del documento'}
        evidencia.pop('titulo_documento', None)  # el nombre sale del tipo y el número, no de la primera frase
        nombre_pdf = re.search(r'\bN(?:[ªº°.]|\W){0,3}\s*(\d{1,5})\s*$', Path(original or '').stem)
        if not ficha.get('numero'):
            for cercana in lineas[max(0, i - 3):i] + lineas[i + 1:i + 3]:
                if (m := NUMERO_SUELTO.match(cercana)) and any(c.isdigit() for c in m[1]):
                    ficha['numero'] = m[1].lower().translate(DIGITOS_OCR)
                    evidencia['numero'] = {'pagina': 1, 'linea': cercana, 'origen': 'Número junto al título del documento'}
                    break
        if nombre_pdf and ficha.get('numero') and ficha['numero'].lstrip('0') != nombre_pdf[1].lstrip('0'):
            # «N? 0083» (una marca leída como 3) y el PDF se llama «CERTIFICADO Nª 08»: vale el del nombre.
            evidencia['numero'] = {'pagina': 1, 'linea': original, 'requiere_revision': True, 'corregido_por_nombre': True,
                                   'origen': f'Número del nombre del PDF (el OCR leyó «{ficha["numero"]}»); verificar en el PDF'}
            ficha['numero'] = nombre_pdf[1].zfill(3) if len(nombre_pdf[1]) < 3 else nombre_pdf[1]
        elif nombre_pdf and not ficha.get('numero'):
            ficha['numero'] = nombre_pdf[1].zfill(3) if len(nombre_pdf[1]) < 3 else nombre_pdf[1]
            evidencia['numero'] = {'linea': original, 'origen': 'Número del nombre del PDF'}
        return
    # Título ilegible (sello o mancha encima): la fórmula fija del certificado domiciliario lo identifica.
    plano = _plano((paginas[0] or '')[:3000])
    if (formula := re.search(r'QUE\s+SUSCRIBE\s+CERTIFICA\s+QUE\b.{0,600}?\bTIENEN?\s+SU\s+DOMICILIO\b', plano, re.I)):
        ficha['tipo'] = 'Certificado domiciliario'
        evidencia['tipo'] = {'pagina': 1, 'linea': formula[0][:300], 'requiere_revision': True,
                             'origen': 'Fórmula del certificado domiciliario (el título no se leyó); verificar en el PDF'}
        evidencia.pop('titulo_documento', None)


# «Versión 25.01.00.U1.MCMN ORDEN DE SERVICIO N* | 0000481»: el título del SIGA comparte la línea con la versión.
# El número va en un recuadro que el OCR a veces no lee («ORDEN DE SERVICIO NO»): basta el título con su «N°».
ORDEN_SIGA = re.compile(r'(?:^|MCMN|Versi[oó]n\b[^\n]{0,40}?)[ \t]*(ORDEN\s+DE\s+(?:SERVICIO|COMPRA))(?:\s*-\s*GU[IÍ]A\s+DE\s+INTERNAMIENTO)?\s+N(?:[°º*?oO92]|\W|$)', re.I | re.M)


def completar_documento_especial(ficha, evidencia, paginas):
    """Contratos, certificados domiciliarios y términos de referencia: no llevan las etiquetas
    PARA/DE/ASUNTO de las cartas, así que sus datos salen de frases fijas del propio documento."""
    if not paginas:
        return
    primera = paginas[0] or ''
    plano = _plano(primera)
    # Un «título» que es el lema del año no nombra el documento («Año de la Unidad, la Paz y el Desarrollo.pdf»).
    if LEMA.search(str(evidencia.get('titulo_documento', {}).get('linea') or '')):
        evidencia.pop('titulo_documento')
    tipo = normalizar(str(ficha.get('tipo') or ''))
    if (not tipo or tipo.startswith('termino de referencia')) and (
            not ORDEN_SIGA.search(primera[:1500]) and
            # «SE ADJUNTA: *TERMINOS DE REFERENCIA»: una viñeta de la lista de adjuntos no es el título.
            (encabezado := re.search(r'^[ \t"“\'.]*(T[EÉ]RMINOS?\s+DE\s+REFERENCIA\b[^\n]*)', primera[:1500], re.I | re.M))):
        ficha['tipo'], tipo = 'Término de referencia', 'termino de referencia'
        evidencia['tipo'] = {'pagina': 1, 'linea': encabezado[1].strip()[:300], 'origen': 'Título del documento'}
        evidencia.pop('titulo_documento', None)  # el nombre sale del tipo y la meta: el título es igual en todos los TDR
    if tipo.startswith('certificado domiciliario'):
        if re.search(r'GERENCIA\s+MUNICIPAL\b.{0,120}CERTIFICA', plano, re.I):
            # Lo firma el Gerente Municipal; el «DE:» de la página siguiente es el informe policial adjunto.
            ficha['remitente'] = TAMBURCO_GM
            evidencia['remitente'] = {'pagina': 1, 'linea': re.search(r'GERENCIA\s+MUNICIPAL\b.{0,120}?CERTIFICA', plano, re.I)[0],
                                      'origen': 'Quien certifica (Gerencia Municipal)'}
        # «EL SR.», «ELSR.», «LASRA.», «eL se.», «LASEÑORA» …, hasta «IDENTIFICADO» («¡DENTIFICADO», «meNTIFICADO»).
        personas = re.findall(r'\b(?i:EL|LA)\s*(?i:SR|SRA|SE|SE[ÑN]OR|SE[ÑN]ORA|SRTA)\.?\s+([A-ZÁÉÍÓÚÑ][A-ZÁÉÍÓÚÑ ]{5,80}?)\s*,?\s*(?:[a-z]{1,3}\s+)?(?i:[¡I]?\w{0,2}NTIFICAD)', plano)
        # Sin letras sueltas que el OCR deja al final («EDWIN MENA UTAN L»).
        personas = [re.sub(r'(?:\s+[A-ZÁÉÍÓÚÑ])+$', '', ' '.join(p.split())) for p in personas]
        if personas:
            ficha['destinatario'] = ' y '.join(dict.fromkeys(personas))
            evidencia['destinatario'] = {'pagina': 1, 'linea': ficha['destinatario'], 'origen': 'Interesado a quien se expide el certificado'}
            domicilio = re.search(r'DOMICILIO\s+LEGAL\s+EN\s+(.{4,220}?)(?:,?\s*DEL\s+DISTRITO|,\s*DISTRITO|,\s*PROVINCIA|,\s*QUIEN|,\s*JURISDICCI)', plano, re.I)
            if not ficha.get('asunto') or evidencia.get('asunto', {}).get('requiere_revision'):
                ficha['asunto'] = (f'Certificado domiciliario de {ficha["destinatario"]}'
                                   + (f': domicilio legal en {domicilio[1].strip(" ,.")}' if domicilio else ''))[:500]
                evidencia['asunto'] = {'pagina': 1, 'linea': (domicilio[0] if domicilio else ficha['destinatario'])[:500],
                                       'origen': 'Interesado y domicilio que certifica el documento'}
    if not ficha.get('fecha') and ficha.get('anio') and (
            leida := re.search(r'Tamburco,?\s+([0-9ZzOo]{1,2})\s+de\s+([A-Za-zé]+)\s+del?\s+([0-9A-Za-z]{4})\b', primera)):
        # «24 de julio del Z0Z3» o «Z4 … ZUZa» (letra condensada): el OCR lee el 2 como Z y el 0 como O/U.
        # Vale solo si el año resultante es el del código; un último dígito ilegible se toma del código.
        corregir = str.maketrans('ZzOoUuSs', '22000055')
        anio_leido, anio_doc = leida[3].translate(corregir), str(ficha['anio'])
        coincide = anio_leido == anio_doc or (anio_leido[:3] == anio_doc[:3] and not anio_leido[3].isdigit())
        if coincide and leida[1].translate(corregir).isdigit() and (fecha := _fecha_texto(leida[1].translate(corregir), leida[2], ficha['anio'])):
            ficha['fecha'] = fecha
            evidencia['fecha'] = {'pagina': 1, 'linea': leida[0], 'requiere_revision': anio_leido != anio_doc,
                                  'origen': 'Fecha del documento (dígitos leídos como letras por el OCR'
                                            + ('; año completado con el del código' if anio_leido != anio_doc else '') + ')'}
    if tipo.startswith('conformidad') and not ficha.get('destinatario'):
        # Etiquetas en una columna y valores en otra: «PARA / ASUNTO … : CPCC. FIDENCIO … / Jefe(e) de la Unidad…».
        if (valor := re.search(r'^\s*:\s*([^\n]{6,120})\n\s*(Jef[ea][^\n]{5,120})', primera, re.M)):
            ficha['destinatario'] = f'{valor[1].strip()} · {valor[2].strip()}'
            evidencia['destinatario'] = {'pagina': 1, 'linea': valor[0].strip()[:300], 'origen': 'Destinatario (etiqueta PARA en otra columna)'}
    elif tipo.startswith('contrato'):
        texto = _plano('\n'.join(paginas))
        if not ficha.get('asunto'):
            objeto = (re.search(r'tiene\s+por\s+objeto\s+(?:contratar\s+al\s+CONTRATISTA,?\s*)?(.{15,400}?)(?:\.\s|CL[AÁ]USULA)', texto, re.I)
                      or re.search(r'Conste\s+por\s+el\s+presente\s+documento,?\s*(?:para\s+)?la\s+contrataci[oó]n\s+de\s+(.{15,400}?)(?:,?\s+que\s+celebra|\.\s)', texto, re.I)
                      or re.search(r'LOCACI[OÓ]N\s+DE\s+SERVICIOS\s+N\W{0,4}[\w-]+\s*\.?\s*(.{15,500}?)\s*Conste\s+por', _plano(primera), re.I))
            if objeto:
                # Sin el resto del código («2023-GM-MDT.») ni el «PARA LA» con que empieza el objeto.
                limpio = re.sub(r'^[\s\-–]*(?:\d{4}\s*)?[-–]?\s*(?:[A-Z]{1,5}[/\-])*MDT\.?\s*', '', objeto[1])
                limpio = re.sub(r'^PARA\s+(?:LA|EL)\s+', '', limpio, flags=re.I)
                limpio = re.sub(r'(?<=[”"])\s*\.?\s*\w{0,2}$', '', limpio)  # restos tras la comilla final
                ficha['asunto'] = limpio.strip(' .,;:')[:500]
                evidencia['asunto'] = {'linea': objeto[0][:500], 'origen': 'Objeto del contrato'}
        if not ficha.get('destinatario'):
            parte = re.search(r'(?:de\s+)?(?:la\s+)?otra\s+parte\s*[;:,]?\s*(?:a\s+)?(?:el|la)?\s*'
                              r'(?:(?:Ingenier[oa]|Señor[a]?|Sr[a]?\.?|Lic\.?|Abog\.?|Arq\.?|CPC\.?)\s*[A-Za-zÁÉÍÓÚáéíóúñÑ ]{0,30}?,\s*)?'
                              r'([A-ZÁÉÍÓÚÑ][A-ZÁÉÍÓÚÑ0-9 .&/-]{3,90}?)[\s,;“"]*(?:ss\s+)?(?:con\s+R\.?U\.?C|identificad|Representad)', texto)
            if parte:
                ficha['destinatario'] = re.sub(r'E\s*\./\.\s*R', 'E.I.R', parte[1]).strip(' .,;')
                evidencia['destinatario'] = {'linea': parte[0][:500], 'origen': 'Contratista («la otra parte» del contrato)'}
        if not ficha.get('remitente') and re.search(r'en\s+su\s+calidad\s+de\s+Gerente\s+Municipal|representado\s+por\s+su\s+GERENTE\s+MUNICIPAL', texto, re.I):
            ficha['remitente'] = TAMBURCO_GM
            evidencia['remitente'] = {'linea': 'en su calidad de Gerente Municipal', 'origen': 'Firma el contrato por la Municipalidad'}
        if not ficha.get('fecha'):
            firma = (re.search(r'Fecha de firma: ' + MESES_FECHA, texto)
                     or re.search(r'(?:ciudad\s+de\s+Tamburco|ejemplares,?)\s*,?\s*(?:al|a\s+los|el)\s+' + MESES_FECHA, texto, re.I)
                     or re.search(r'Tamburco,?\s+(?:el\s+|al\s+)?' + MESES_FECHA, texto, re.I))
            if firma and (fecha := _fecha_texto(*firma.groups())):
                ficha['fecha'] = fecha
                evidencia['fecha'] = {'linea': firma[0][:300], 'origen': 'Fecha de suscripción del contrato'}
    elif tipo.startswith('termino de referencia'):
        unidad = re.search(r'Unidad\s+Org[aá]nica\s+que\s*\|?\s*([A-ZÁÉÍÓÚÑ][A-ZÁÉÍÓÚÑ \-]{8,90}?)\s*Requiere', plano, re.I) \
            or re.search(r'[ÓO]rgano\s+y/o\s+Unidad\s+Org[aá]nica\s*:\s*([A-ZÁÉÍÓÚÑ][A-ZÁÉÍÓÚÑ \-]{8,90})', primera, re.I)
        if unidad and not ficha.get('remitente'):
            ficha['remitente'] = unidad[1].strip(' -').title().replace(' De ', ' de ').replace(' Y ', ' y ') + ' - Municipalidad Distrital de Tamburco'
            evidencia['remitente'] = {'pagina': 1, 'linea': unidad[0][:300], 'origen': 'Unidad orgánica que requiere'}
        # El TDR no lleva número propio: lo identifica el correlativo de la meta presupuestal («060-2023»).
        meta = re.search(r'(?:Correlativo\s+de\s+meta|N\W{0,2}\s*Meta)\s*:?\s*(\d{2,4})\s*[-–]\s*((?:19|20)\d{2})(?!\d)', primera, re.I) \
            or re.search(r'^\s*(\d{3})\s*[-–]\s*((?:19|20)\d{2})\s*$', primera, re.M)
        if meta and not ficha.get('numero'):
            ficha['numero'] = meta[1]
            evidencia['numero'] = {'pagina': 1, 'linea': meta[0].strip(), 'requiere_revision': True,
                                   'origen': 'Correlativo de la meta (el TDR no lleva número propio); confirmar'}
        if meta and not ficha.get('anio') and anio_minimo_archivo() <= int(meta[2]) <= date.today().year + 1:
            ficha['anio'] = int(meta[2])
            evidencia['anio'] = {'pagina': 1, 'linea': meta[0].strip(), 'origen': 'Año de la meta presupuestal'}
        if not ficha.get('movimiento') and unidad:
            ficha['movimiento'] = 'Recibido'
            evidencia['movimiento'] = {'pagina': 1, 'linea': unidad[0][:300], 'origen': 'Lo requiere otra unidad orgánica; la Gerencia lo recibe'}
        cargo = re.search(r'Contrataci[oó]n\s+de\s+los\s+servicios\s+de\s+(?:un\s+|una\s+)?([A-ZÁÉÍÓÚÑ][A-ZÁÉÍÓÚÑ ]{3,40}?)\s+(?:de\s+actividad|para\s+la)', plano)
        actividad = next((a for a in re.finditer(r'[“"]([A-ZÁÉÍÓÚÑ][^”"]{20,400})[”"]', plano)
                          if not re.match(r'A[ñn]o\s+de', a[1], re.I)), None)
        if not ficha.get('fecha'):
            # Los TDR se firman sin fecha: se dice así en lugar de dejar el campo sin explicación.
            evidencia['fecha'] = {'no_identificado': True, 'origen': 'Revisión del documento',
                                  'linea': f'Este TDR no tiene fecha escrita (revisadas sus {len(paginas)} páginas). '
                                           'Si la necesitas, tómala del contrato o requerimiento que lo acompaña.'}
        if actividad and not ficha.get('asunto'):
            ficha['asunto'] = (f'Términos de referencia para la contratación de {cargo[1].strip()}: ' if cargo else 'Términos de referencia: ') \
                + actividad[1].strip(' .')
            ficha['asunto'] = ficha['asunto'][:500]
            evidencia['asunto'] = {'pagina': 1, 'linea': actividad[0][:500], 'origen': 'Denominación de la contratación'}


# Documentos sin el código «TIPO N° 000-2023-SIGLAS»: el tipo sale de su título (o del nombre del PDF).
TITULOS_SIN_CODIGO = (
    (r'C?[EÉ]DULA\s+DE\s+NOTIFICACI[OÓ]N', 'Cédula de notificación'),
    (r'SOLICITUD\s+DE\s+CERTIFICACI[OÓ]N\s+DE\s+CR[EÉ]DITO', 'Solicitud de certificación de crédito presupuestario'),
    (r'ACTA\s+DE\s+\w', 'Acta'),
    (r'CONSTANCIA\s+DE\s+\w', 'Constancia'),
    (r'REPORTE\s+DE\s+ENTREGABLE', 'Reporte'),
    (r'FORMATO\s+DE\s+FICHA', 'Formato'),
    (r'^\W*(?:SOLICIT(?:O|AMOS)\b|SOLICITUD\b|SOLIGITO\b)|\bSOLIGITO\s*:', 'Solicitud'),
)


# Tipos que la lectura propone fuera de lectura.TIPOS: la API los registra en el catálogo para que la ficha
# se pueda aprobar sin que el revisor tenga que crearlos a mano.
TIPOS_RECONOCIDOS = frozenset({*TIPOS_CALIFICADOS, *(tipo for _, tipo in TITULOS_SIN_CODIGO), *TITULOS_CON_NUMERO_SUELTO, 'Correo electrónico',
                               'Pedido de servicio', 'Pedido de compra', 'Orden de servicio', 'Orden de compra',
                               'Conformidad de servicio', 'Conformidad de compra', 'Declaración jurada',
                               'Solicitud de modificación del cuadro multianual de necesidades'})


def _titulo_documento(paginas, original):
    """(tipo, línea del título, página) del título del documento, o del nombre del PDF; None si no se reconoce."""
    for numero, pagina in enumerate(paginas[:2], 1):
        lineas = [l.strip() for l in (pagina or '').splitlines() if l.strip()]
        for i, linea in enumerate(lineas[:25]):
            for patron, tipo in TITULOS_SIN_CODIGO:
                if re.search(patron, linea, re.I) and (tipo != 'Solicitud' or i < 15):
                    return tipo, linea, numero, lineas[i:i + 4]
    nombre = Path(original).stem
    if paginas and re.search(r'me\s+presento\s+y\s+expongo|con\s+el\s+debido\s+respeto\s+me\s+presento', paginas[0], re.I):
        # Solicitud de un administrado (formulario llenado a mano): el asunto es el que puso quien archivó.
        return 'Solicitud', nombre, None, [nombre]
    for patron, tipo in TITULOS_SIN_CODIGO:
        if re.search(patron, nombre, re.I):
            return tipo, nombre, None, [nombre]
    return None


def _oracion(texto):
    texto = ' '.join(str(texto).split()).strip(' .:-–—')
    return texto[:1].upper() + texto[1:].lower() if texto.isupper() else texto


def completar_por_titulo(ficha, evidencia, original, paginas):
    """Cédulas de notificación, actas, constancias, solicitudes, reportes, fe de erratas y el informe de los
    100 días: documentos sin código que antes quedaban con la ficha vacía."""
    texto = '\n'.join(paginas[:2]) if paginas else ''
    plano = ' '.join(texto.split())
    revisar = {'requiere_revision': True}
    # Fe de erratas: su ficha es la del documento que corrige (así se vincula a él al aprobarla).
    if re.search(r'^\W*FE\s+DE\s+ERRATAS\b', texto, re.I | re.M) or normalizar(Path(original).stem).startswith('fe de erratas'):
        if not ficha.get('tipo') and (citado := re.search(rf'(?:integraci[oó]n|correcci[oó]n|rectificaci[oó]n)\s+(?:en|de)\s+la\s+'
                                                          rf'((?:{PATRON_TIPOS})(?:\s+de\s+[\w ]+?)?\s+N\W{{0,3}}\s*\d+\s*-\s*20\d\d[\w/.\-]*)', plano, re.I)):
            if codigo := leer_encabezado(citado[1]):
                for campo, valor in zip(('tipo', 'numero', 'anio', 'siglas'), codigo):
                    if valor:
                        ficha[campo] = valor
                        evidencia[campo] = {'pagina': 1, 'linea': citado[0], 'origen': 'Documento que corrige la fe de erratas'}
                ficha.setdefault('asunto', f'Fe de erratas de la {" ".join(citado[1].split())}')
                evidencia.setdefault('asunto', {'pagina': 1, 'linea': citado[0], 'origen': 'Documento que corrige la fe de erratas'})
                if re.search(r'GM|G\.M', codigo[3] or ''):
                    ficha.setdefault('remitente', TAMBURCO_GM)
                    ficha['movimiento'] = 'Emitido'
                    evidencia['movimiento'] = {'pagina': 1, 'linea': citado[1], 'origen': 'Corrige una resolución de la Gerencia Municipal'}
        return
    # Informe de los primeros 100 días de gestión (carátula sin número ni fecha).
    if not ficha.get('tipo') and re.search(r'\b100\s*d[ií]as\s+de\s+gesti[oó]n|informe\s+de\s+los\s+primeros\s+10', texto[:600] + ' ' + original, re.I) \
            and not re.search(rf'^\W*(?:{PATRON_TIPOS})\s+N', texto[:1500], re.I | re.M):
        ficha.update(tipo='Informe', asunto='Informe de los primeros 100 días de gestión (gestión municipal 2023-2026)')
        evidencia['tipo'] = {'pagina': 1, 'linea': 'Informe de los primeros 100 días de gestión', 'origen': 'Carátula del documento'}
        evidencia['asunto'] = dict(evidencia['tipo'])
        if re.search(r'abril\s+del?\s+2023|gesti[oó]n\s+20[27]3', texto, re.I) or '2023' in plano:
            ficha.setdefault('anio', 2023)
            evidencia.setdefault('anio', {'pagina': 2, 'linea': 'Gestión 2023-2026; datos al 30 de abril del 2023', 'origen': 'Contenido del informe'})
        ficha.setdefault('remitente', 'Municipalidad Distrital de Tamburco')
        evidencia.setdefault('remitente', {'pagina': 2, 'linea': 'Exposición del Gerente general', 'origen': 'Informe institucional; confirmar quién lo firma', **revisar})
        ficha['movimiento'] = 'Emitido'
        evidencia['movimiento'] = {'origen': 'Informe de la propia municipalidad', 'linea': 'Informe de los primeros 100 días de gestión', **revisar}
        evidencia['numero'] = {'no_identificado': True, 'linea': 'El informe no tiene número impreso en la carátula ni en sus páginas.'}
        evidencia['fecha'] = {'no_identificado': True, 'linea': 'El informe no tiene fecha escrita; los datos llegan al 30 de abril del 2023.'}
        return
    if ficha.get('tipo'):
        return
    # Correo electrónico impreso: «Asunto» en la primera línea, «De Nombre <correo@…>», «Fecha 2023-05-22 22:19».
    if paginas and (de := re.search(r'^\s*De\s+([^<\n]+?)\s*<[^>\n]*?(?:@|\(B)([\w.]+)>', paginas[0], re.M)) and re.search(r'^\s*Destinatario\b', paginas[0], re.M):
        antes = [l.strip() for l in paginas[0][:de.start()].splitlines() if len(l.strip()) > 8 and not re.search(r'https?:|\.gob\.pe/|www\.', l)]
        ficha['tipo'] = 'Correo electrónico'
        evidencia['tipo'] = {'pagina': 1, 'linea': de[0].strip(), 'origen': 'Correo electrónico impreso'}
        dominio = {'contraloria.gob.pe': 'Contraloría General de la República'}.get(de[2].lower(), de[2])
        ficha['remitente'] = f"{' '.join(de[1].split())} - {dominio}"
        evidencia['remitente'] = {'pagina': 1, 'linea': de[0].strip()}
        if antes:
            ficha['asunto'] = limpiar_asunto_ocr(antes[-1])[:500]
            evidencia['asunto'] = {'pagina': 1, 'linea': antes[-1]}
        if f := re.search(r'^\s*Fecha\s+(20\d\d)-(\d\d)-(\d\d)', paginas[0], re.M):
            ficha['fecha'], ficha['anio'] = f'{f[1]}-{f[2]}-{f[3]}', int(f[1])
            evidencia['fecha'] = evidencia['anio'] = {'pagina': 1, 'linea': f[0].strip()}
        evidencia['numero'] = {'no_identificado': True, 'linea': 'Un correo electrónico no tiene número de documento.'}
        return
    hallado = _titulo_documento(paginas, original)
    if not hallado:
        # Carta sin título ni código (invitaciones, cartas de terceros): tiene «Asunto» y va dirigida a alguien.
        if ficha.get('asunto') and (ficha.get('destinatario') or ficha.get('remitente')):
            ficha['tipo'] = 'Carta'
            evidencia['tipo'] = {'pagina': 1, 'linea': ficha['asunto'][:200], 'origen': 'Carta sin número: tiene asunto y destinatario', **revisar}
            evidencia['numero'] = {'no_identificado': True, 'linea': 'La carta no tiene número impreso.'}
        return
    tipo, linea, pagina, siguientes = hallado
    ficha['tipo'] = tipo
    evidencia['tipo'] = {'pagina': pagina, 'linea': linea[:500], 'origen': 'Título del documento' if pagina else 'Nombre del PDF'}
    if tipo == 'Cédula de notificación':
        # Ministerio Público: «NOTIFICACION N° 00012-2023», «NOMBRE: …», «Fecha de Emisión: …», «MATERIA: …».
        if n := re.search(r'NOTIFICACI[OÓ]N\s+N\W{0,3}\s*(\d{3,6})\s*-\s*(20\d\d)', texto, re.I):
            ficha['numero'], ficha['anio'] = n[1], int(n[2])
            evidencia['numero'] = evidencia['anio'] = {'pagina': 1, 'linea': n[0]}
        if f := re.search(r'Fecha\s+de\s+Emisi[oó]n\s*:\s*([^\n]+)', texto, re.I):
            try:
                ficha['fecha'] = fecha_documental(f[1])
                evidencia['fecha'] = {'pagina': 1, 'linea': f[0]}
            except ValueError:
                pass
        if d := re.search(r'NOMBRE\s*:\s*([A-ZÁÉÍÓÚÑ][A-ZÁÉÍÓÚÑ ]{5,60}?)(?=\s+[a-z]|\s*$)', texto, re.M):
            cargo = re.search(r'DIRECCI[OÓ]N\s*:.*?\(\s*((?:GERENTE|JEF[EA])[^)]*?)(?:\s+DE\s+LA\s*$|\))', texto, re.I | re.S | re.M)
            # «(GERENTE DE DE TAMBURCO)», «(GERENTE DELAM YUNIIRALIDAD…)»: el cargo es el de Gerente Municipal.
            cargo = 'GERENTE MUNICIPAL' if cargo and cargo[1].upper().startswith('GERENTE') else (' '.join(cargo[1].split()) if cargo else '')
            ficha['destinatario'] = d[1].strip() + (f' · {cargo}' if cargo else '')
            evidencia['destinatario'] = {'pagina': 1, 'linea': d[0]}
        fiscalia = re.search(r'(Fisca\s?l[ií]a\s+Provincial\s+Penal\s+De\s+Abancay\s*-\s*\w+\s+DESPACHO)', texto, re.I)
        despacho = re.sub(r'(?i)fisca\s?l[ií]a', 'Fiscalía', ' '.join(fiscalia[1].split())) if fiscalia else 'Fiscalía de la Nación'
        ficha['remitente'] = 'Ministerio Público - ' + despacho
        evidencia['remitente'] = {'pagina': 1, 'linea': fiscalia[0] if fiscalia else 'MINISTERIO PÚBLICO - FISCALÍA DE LA NACIÓN'}
        materia = re.search(r'MATERIA\s*:\s*([^\n]+)', texto)
        finalidad = re.search(r'FINALIDAD\s*:\s*([^\n]+)', texto)
        # Lo que sigue al dato en la misma línea es el sello del cargo («Preliminar eb Y LR», «autoridad NN»).
        sin_sello = lambda valor: re.sub(r'(?:\s+\S{1,2})+\s*$', '', limpiar_asunto_ocr(valor))
        partes = [f'Finalidad: {sin_sello(finalidad[1])}' if finalidad else '', f'materia: {sin_sello(materia[1])}' if materia else '']
        ficha['asunto'] = ('Notificación fiscal. ' + '; '.join(p for p in partes if p)).strip()[:500]
        evidencia['asunto'] = {'pagina': 1, 'linea': ' / '.join(m[0] for m in (finalidad, materia) if m)}
        ficha['movimiento'] = 'Recibido'
        evidencia['movimiento'] = {'pagina': 1, 'linea': ficha['remitente'], 'origen': 'Notificación del Ministerio Público'}
        return
    if tipo == 'Solicitud de certificación de crédito presupuestario':
        if n := re.search(r'Nro\s+CCMN\s*:\s*(\d{3,8})', texto, re.I):
            ficha['numero'] = n[1]
            evidencia['numero'] = {'pagina': 1, 'linea': n[0]}
        if s := re.search(r'S[ií]ntesis\s+de\s+Especificaciones\s+T[eé]cnicas\s*:\s*([^\n]+)', texto, re.I):
            ficha['asunto'] = f'Certificación de crédito presupuestario: {_oracion(s[1])}'[:500]
            evidencia['asunto'] = {'pagina': 1, 'linea': s[0]}
    # Número del título («ACTA DE ENTREGA DE CARGO N° 01-2023», «Numero de Documento 0001-2023»).
    if not ficha.get('numero') and (n := re.search(r'\bN(?:[uú]mero\s+de\s+Documento|\W{1,3})\s*(\d{1,6})(?:\s*-\s*(20\d\d))?',
                                                    ' '.join([linea, *siguientes[:2]]) if pagina else linea, re.I)):
        ficha['numero'] = n[1]
        evidencia['numero'] = {'pagina': pagina, 'linea': n[0], 'origen': 'Número del título del documento'}
        if n[2] and not ficha.get('anio'):
            ficha['anio'] = int(n[2])
    if not ficha.get('asunto'):
        if pagina:
            # El título puede seguir en las líneas de abajo («ACTA DE APOYO … ENTRE PROVIAS NACIONAL - / ZONAL … / TAMBURCO.»).
            bloque = [linea]
            for siguiente in siguientes[1:]:
                if re.match(r'^[A-ZÁÉÍÓÚÑ0-9 ,.\-–—/()“”"]{4,}$', siguiente) and not re.search(r'\b(?:SE[ÑN]OR|USUARIO|NOMBRE)\b', siguiente):
                    bloque.append(siguiente)
                else:
                    break
            asunto = _oracion(re.sub(r'\s*N\W{0,3}\s*\d.*$', '', ' '.join(bloque))) if tipo != 'Solicitud' else \
                _oracion(re.sub(r'^\W*SOLICIT(?:O|AMOS|UD)\s*:?\s*', '', re.sub(r'\s*/\s*', ' ', ' '.join(bloque)), flags=re.I))
            if len(asunto) < 25 and len(Path(original).stem) > len(asunto):
                # Título genérico («Constancia de Recepción»): el nombre del PDF lo precisa («… de visita Electro Sur»).
                asunto = _oracion(re.sub(r'\s*(?:N\W{0,3}\s*)?\d[\d\s-]*$', '', Path(original).stem))
        else:
            asunto = _oracion(re.sub(r'\s*N[°º]?\s*\d.*$', '', linea))
        if pagina and asunto != _oracion(Path(original).stem):
            asunto = limpiar_asunto_ocr(asunto)
            if re.search(r'\.\.|[^\w\s,.;:()\-–—/“”"]', asunto):
                # Título escrito a mano e ilegible («SOLIGITO: Agos 0... Vol nTaRio»): vale el nombre del PDF.
                asunto, pagina = _oracion(Path(original).stem), None
        if len(asunto) >= 8:
            ficha['asunto'] = asunto[:500]
            evidencia['asunto'] = {'pagina': pagina, 'linea': linea[:500], 'origen': 'Título del documento' if pagina else 'Nombre del PDF; confirmar', **({} if pagina else revisar)}
    if not ficha.get('anio') and (a := re.search(r'\bA[ÑN]O\s*:?\s*(20\d\d)\b', texto, re.I)):
        ficha['anio'] = int(a[1])
        evidencia['anio'] = {'pagina': 1, 'linea': a[0]}
    if not ficha.get('numero'):
        evidencia['numero'] = {'no_identificado': True, 'linea': f'Este documento ({tipo.lower()}) no tiene número impreso.'}
    if tipo == 'Constancia' and (propia := re.search(r'que\s+brinda\s+la\s+entidad\s+\d+\s*-\s*MUNICIPALIDAD\s+DISTRITAL\s+DE\s+TAMBURCO', plano, re.I)):
        # Formato del aplicativo de control interno de la Contraloría que llena y firma la propia municipalidad.
        ficha['movimiento'] = 'Emitido'
        ficha.setdefault('remitente', 'Municipalidad Distrital de Tamburco')
        evidencia['movimiento'] = {'pagina': 1, 'linea': propia[0], 'origen': 'Constancia que emite la propia municipalidad', **revisar}
        evidencia.setdefault('remitente', {'pagina': 1, 'linea': propia[0], **revisar})
    fecha =str(ficha.get('fecha') or '')
    if re.fullmatch(r'\d{4}-\d\d-\d\d', fecha) and int(fecha[:4]) < anio_minimo_archivo():
        # «… RESOLUCIÓN DIRECTORAL N° 2125-2021 … del 19 de Octubre del 2021»: es la fecha de un documento citado.
        ficha.pop('fecha')
        evidencia['fecha'] = {'no_identificado': True, 'requiere_revision': True,
                              'linea': f'La única fecha legible ({fecha}) es de un documento citado; el documento no tiene fecha propia legible.'}


def fecha_de_contenido(ficha, evidencia, paginas):
    """Actas, formatos, constancias y reportes sin la línea «Tamburco, …» en la cabecera: su fecha está en
    frases fijas propias del documento. Nunca se usa una fecha citada («de fecha…», «Resolución … del…»)."""
    if ficha.get('fecha') or not paginas or normalizar(str(ficha.get('tipo') or '')) not in (
            'acta', 'formato', 'constancia', 'reporte', 'carta', 'informe'):
        return
    meses = '|'.join([*MESES, 'setiembre'])
    patrones = (
        (rf'\bSiendo\b[^.]{{0,80}}?\bd[ií]a\s+(\d{{1,2}}\s+de\s+(?:{meses})\s+(?:de|del)\s+(?:19|20)\d\d)', 'Fecha en que se realizó el acto («Siendo … del día …»)'),
        (rf'^\W*TAMBURCO\s*,?\s*(\d{{1,2}}\s+DE\s+(?:{meses})\s+DEL?\s+(?:19|20)\d\d)', 'Lugar y fecha al cierre del documento'),
        (r'\bFECHA\s*:\s*(\d{1,2}\s*/\s*\d{1,2}\s*/\s*(?:19|20)\d\d)\b', 'Campo «FECHA» del formato'),
        (r'Fecha\s+de\s+generaci[oó]n\s*:\s*(\d{1,2}/\d{1,2}/(?:19|20)\d\d)', 'Fecha de generación del formato en el aplicativo'),
    )
    for patron, origen in patrones:
        for numero, pagina in enumerate(paginas, 1):
            for m in re.finditer(patron, pagina or '', re.I | re.M):
                antes = (pagina or '')[max(0, m.start() - 40):m.start()]
                if re.search(r'\bde\s+fecha\b|\bnotificad[oa]\b|resoluci[oó]n', antes, re.I):
                    continue
                valor = re.sub(r'\s+', '', m[1]) if '/' in m[1] else m[1]
                try:
                    fecha = fecha_documental(valor)
                except ValueError:
                    continue
                if not anio_minimo_archivo() <= int(fecha[:4]) <= date.today().year:
                    continue
                if ficha.get('anio') and abs(int(ficha['anio']) - int(fecha[:4])) > 1:
                    continue
                ficha['fecha'] = fecha
                evidencia['fecha'] = {'pagina': numero, 'linea': m[0].strip()[:300], 'origen': origen + '; verificar en el PDF'}
                if not ficha.get('anio'):
                    ficha['anio'] = int(fecha[:4])
                    evidencia['anio'] = {**evidencia['fecha'], 'origen': 'Año de la fecha del documento'}
                return


def documento_no_emitido(ficha, evidencia, paginas):
    """Formato con número reservado pero sin contenido («NO SE EMITIDO», PARA y ASUNTO vacíos, cuerpo que
    pasa de «me dirijo a usted,» a «Sin otro en particular»): se rotula así en vez de dejar la ficha vacía."""
    if ficha.get('asunto') or not paginas:
        return
    texto = paginas[0] or ''
    sin_cuerpo = re.search(r'me\s+dirijo\s+a\s+usted\s*,?\s*\n(?:\s*\S{0,6}\s*\n){0,3}\s*Sin\s+otro\s+en\s+particular', texto, re.I)
    if re.search(r'\bNO\s+SE\s+EMITI', texto, re.I) or sin_cuerpo:
        ficha['asunto'] = f'{ficha.get("tipo") or "Documento"} no emitido: número reservado sin contenido'
        evidencia['asunto'] = {'pagina': 1, 'requiere_revision': True,
                               'linea': (re.search(r'NO\s+SE\s+EMITI\w*', texto, re.I) or sin_cuerpo)[0][:200],
                               'origen': 'El formato tiene PARA y ASUNTO vacíos; confirmar que el número no se usó'}
        evidencia.setdefault('destinatario', {'no_identificado': True, 'linea': 'El formato no tiene destinatario.'})


def completar_solicitud(ficha, evidencia, paginas):
    """Solicitud (formulario o carta de un ciudadano): destinatario impreso, «Yo, … con DNI», sin siglas."""
    if normalizar(str(ficha.get('tipo') or '')) != 'solicitud' or not paginas:
        return
    texto = '\n'.join(paginas[:2])
    plano = ' '.join(texto.split())
    # «SEÑOR ALCALDE DE LA MUNICIPALIDAD…», «Señor: GERENTE DE LA MUNICIPALIDAD…» (impreso en el formulario).
    if not ficha.get('destinatario') and (a := re.search(r'^\W*SE[ÑN]OR\W{0,3}\s*((?:ALCALDE|GERENTE)\s+DE\s+LA\s+MUNICIPALIDAD\s+DISTRITAL\s+DE\s+TAMBURCO)',
                                                         texto, re.I | re.M)):
        ficha['destinatario'] = ' '.join(a[1].split()).upper()
        evidencia['destinatario'] = {'pagina': 1, 'linea': a[0].strip()}
    # Carta mecanografiada: «Yo, Jericó Madera Dorado identificada con DNI Nº 48573856 …».
    if not ficha.get('remitente') and (y := re.search(r'\bYo,?\s+([A-ZÁÉÍÓÚÑ][a-záéíóúñ]+(?:\s+[A-ZÁÉÍÓÚÑ][a-záéíóúñ]+){1,4}),?\s+'
                                                      r'identificad[oa]\s+con\s+DNI\s*N\W{0,2}\s*(\d{8})', plano)):
        ficha['remitente'] = f'{y[1]} · DNI {y[2]}'
        evidencia['remitente'] = {'pagina': 1, 'linea': y[0]}
    if not ficha.get('siglas'):
        evidencia['siglas'] = {'no_identificado': True, 'linea': 'Solicitud de un ciudadano: no lleva siglas de oficina.'}
    if ficha.get('fecha') and re.search(r'\bdesde\s+el\b|\bhasta\s+el\b|\bcesad[oa]\b|\bde\s+fecha\b|\bmediante\b',
                                        str(evidencia.get('fecha', {}).get('linea') or ''), re.I):
        # «…de Tamburco desde el 03 de enero del 2023 hasta…»: es una fecha citada en el texto, no la de la solicitud.
        ficha.pop('fecha')
        evidencia['fecha'] = {'no_identificado': True, 'linea': 'La única fecha leída es una citada en el texto; la solicitud no tiene fecha legible propia.'}


# «CONFORMIDAD DE SERVICIOS N° 023-2025-MDT/GM», «CONFORMIDAD DE COMPRA N? 004-20235-MDT/6M»: las emite la
# Gerencia Municipal. El OCR suele dañar el año («20025», «20Z5») y las siglas («MOT/GM», «MDT/6M»).
CONFORMIDAD = re.compile(r'^\W*CONFORMIDAD\s+DE\s+(SERVICIOS?|COMPRAS?)\s+N(?:RO|e(?=\s))?\W{0,4}\s*([0-9OoIlSZD]{1,4})\s*[-–]\s*'
                         r'([0-9OoIlSZ]{4,5})\s*[-–]\s*([A-Z0-9][A-Z0-9/.\- ]{1,14})', re.I | re.M)


def conciliar_anio_y_fecha(ficha, evidencia):
    """Año del código y año de la fecha: «Tamburco, 28 de mayo del 2075» con «…-2025-MDT/GM» es un 2 leído como 7.
    Una fecha futura toma el año del código; si ambos son posibles y distintos («2023» y «2025», el 3 y el 5
    se confunden) se conservan y se piden revisar."""
    fecha, anio = str(ficha.get('fecha') or ''), ficha.get('anio')
    if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', fecha) or not anio:
        return
    del_texto = int(fecha[:4])
    if del_texto == anio:
        return
    # Solo una fecha futura es imposible; una antigua («2002») puede ser la real y se deja para revisar.
    if del_texto > date.today().year:
        try:
            ficha['fecha'] = date(anio, int(fecha[5:7]), int(fecha[8:10])).isoformat()
        except ValueError:
            return
        evidencia['fecha'] = {**evidencia.get('fecha', {}), 'requiere_revision': True,
                              'origen': f"{evidencia.get('fecha', {}).get('origen', 'Fecha del documento')} (año «{del_texto}» imposible: se usa {anio}, el del código)"}
    else:
        for campo in ('anio', 'fecha'):
            evidencia[campo] = {**evidencia.get(campo, {}), 'requiere_revision': True, 'conflicto_anio': [anio, del_texto]}


def orden_sin_titulo(ficha, evidencia, paginas):
    """Orden del SIGA escaneada sin su franja superior: no se ve «ORDEN DE SERVICIO N°», pero sí su formato
    (N° Exp. SIAF, «1. DATOS DEL PROVEEDOR / 2. CONDICIONES GENERALES», Concepto). Servicio o compra según
    la nota «copia de la O/S» u «O/C», la guía de internamiento o el concepto. Se pide verificar."""
    if not paginas or ficha.get('tipo') not in (None, '', 'Carta', 'Otro') or ficha.get('numero'):
        return
    texto = paginas[0][:4000]
    if not (re.search(r'DATOS\s+DEL\s+PROVEEDOR', texto, re.I) and re.search(r'CONDICIONES\s+GENERALES', texto, re.I)
            and re.search(r'Exp\W{0,3}\s*SIAF|Cuadro\s+Adquisic', texto, re.I)):
        return
    compra = re.search(r'GU[IÍ]A\s+DE\s+INTERNAMIENTO|\bO\s*/\s*C\b|ADQUISICI[OÓ]N', texto, re.I) \
        and not re.search(r'\bO\s*/\s*S\b|Concepto\s*:\s*SERVICIO', texto, re.I)
    leido = ficha.get('tipo') or 'sin tipo'
    ficha['tipo'] = 'Orden de compra' if compra else 'Orden de servicio'
    evidencia['tipo'] = {'pagina': 1, 'linea': 'Formato de orden del SIGA (DATOS DEL PROVEEDOR / CONDICIONES GENERALES)',
                         'requiere_revision': True,
                         'origen': f'El título no se ve en el escaneo: se reconoce por el formato (se había leído «{leido}»); verificar'}
    ficha.pop('siglas', None); evidencia.pop('siglas', None); evidencia.pop('titulo_documento', None)


# Nombre oficial del año en el Perú, impreso en el encabezado: fija el año cuando el documento no tiene código.
LEMAS_DEL_ANIO = (
    (r'A[ñn]o\s+de\s+la\s+unidad,?\s+la\s+paz\s+y\s+el\s+desarrollo', 2023),
    (r'A[ñn]o\s+del\s+Bicentenario,?\s+de\s+la\s+consolidaci[oó]n', 2024),
    (r'Recuperaci[oó]n\s+y\s+Consolidaci[oó]n', 2025),  # el OCR a veces separa «de la Economía Peruana»
)


def anio_por_lema(texto):
    plano = ' '.join(str(texto or '').split())
    for patron, anio in LEMAS_DEL_ANIO:
        if (m := re.search(patron, plano, re.I)):
            return anio, m[0]
    return None, ''


def completar_declaracion_jurada(ficha, evidencia, paginas):
    """«DECLARACIÓN JURADA» de un proveedor o postor: no lleva número (S/N), va dirigida a la municipalidad
    («Señores: MUNICIPALIDAD DISTRITAL DE TAMBURCO») y la firma quien declara («Yo: …», casi siempre a mano)."""
    if not paginas or ficha.get('tipo') not in (None, '', 'Carta', 'Otro', 'Acta'):
        return
    texto = paginas[0][:3000]
    if not (titulo := re.search(r'^\W*DECLARACI[OÓ]N\s+JURADA\b[^\n]*', texto, re.I | re.M)):
        return
    linea = ' '.join(titulo[0].split())
    ficha['tipo'] = 'Declaración jurada'
    evidencia['tipo'] = {'pagina': 1, 'linea': linea, 'origen': 'Título del documento'}
    if not ficha.get('numero') or not re.search(r'N\W{0,3}\s*\d', linea):
        ficha['numero'] = 'S/N'
        evidencia['numero'] = {'pagina': 1, 'linea': linea, 'origen': 'La declaración jurada no tiene número (S/N)'}
    ficha.pop('siglas', None); evidencia.pop('siglas', None); evidencia.pop('titulo_documento', None)
    if (destino := re.search(r'Se[ñn]or(?:es|a)?\s*:?\s*\n+\s*([A-ZÁÉÍÓÚÑ][A-ZÁÉÍÓÚÑ .]{5,80})', texto)):
        nombre = ' '.join(destino[1].split()).strip(' .')
        ficha['destinatario'] = 'Municipalidad Distrital de Tamburco' if re.search(r'TAMBURCO', nombre, re.I) else nombre.title()
        evidencia['destinatario'] = {'pagina': 1, 'linea': ' '.join(destino[0].split()), 'origen': 'Destinatario («Señores:») de la declaración'}
    if (yo := re.search(r'^\W*Yo\s*:?\s*([^\n]{3,120})', texto, re.I | re.M)):
        nombre = re.split(r'\bcon\s+DNI|\bDNI\b|,', yo[1], 1, flags=re.I)[0]
        nombre = ' '.join(re.sub(r'[^A-Za-zÁÉÍÓÚÑáéíóúñ ]', ' ', nombre).split())
        palabras = [p for p in nombre.split() if len(p) >= 3]
        # Solo si se lee claro (palabras reales, sin restos de puntos); a mano suele salir ilegible.
        if len(palabras) >= 2 and all(p[0].isupper() for p in palabras) and not re.search(r'\.{3,}', yo[1]):
            ficha['remitente'] = nombre.title()
            evidencia['remitente'] = {'pagina': 1, 'linea': ' '.join(yo[0].split()), 'origen': 'Quien declara («Yo: …»)', 'requiere_revision': True}
        else:
            evidencia['remitente_leido'] = {'pagina': 1, 'linea': ' '.join(yo[0].split()), 'origen': 'Nombre escrito a mano: lectura dudosa'}
    if not ficha.get('anio') and (anio := anio_por_lema(texto))[0]:
        ficha['anio'] = anio[0]
        evidencia['anio'] = {'pagina': 1, 'linea': anio[1], 'origen': f'Lema oficial del año {anio[0]} en el encabezado'}
    ficha['movimiento'] = 'Recibido'
    evidencia['movimiento'] = {'pagina': 1, 'linea': linea, 'origen': 'La presenta un proveedor o postor a la municipalidad'}
    if not ficha.get('asunto'):
        ficha['asunto'] = 'Declaración jurada del proveedor para la contratación' + (f" (servicio)" if re.search(r'del\s+Servicio|orden\s+de\s+compra\s*o\s*servicio', texto, re.I) else '')
        evidencia['asunto'] = {'pagina': 1, 'linea': linea, 'origen': 'Tipo y contenido de la declaración', 'requiere_revision': True}


def completar_conformidad(ficha, evidencia, paginas):
    if not paginas or ficha.get('tipo') not in (None, '', 'Carta', 'Acta', 'Otro', 'Informe'):
        return
    texto = paginas[0][:2500]
    if not (m := CONFORMIDAD.search(texto)):
        return
    leido = f"{ficha.get('tipo') or 'sin tipo'}{' ' + ficha['numero'] if ficha.get('numero') else ''}"
    clase = 'servicio' if m[1].upper().startswith('SERV') else 'compra'
    linea = ' '.join(m[0].split())
    ficha['tipo'] = 'Conformidad de ' + clase
    evidencia['tipo'] = {'pagina': 1, 'linea': linea, 'origen': f'Título del documento (se había leído «{leido}»)'}
    ficha['numero'] = str(int(m[2].lower().translate(DIGITOS_OCR))).zfill(3)
    evidencia['numero'] = {'pagina': 1, 'linea': linea, 'origen': 'Número de la conformidad'}
    anio = m[3].lower().translate(DIGITOS_OCR)
    if len(anio) == 4 and anio.isdigit() and anio_minimo_archivo() <= int(anio) <= date.today().year + 1:
        ficha['anio'] = int(anio)
        evidencia['anio'] = {'pagina': 1, 'linea': linea, 'origen': 'Año del código de la conformidad'}
    else:
        # «20025» o «20235»: el año sale de la fecha («Tamburco, 28 de octubre del 2025»).
        ficha.pop('anio', None); evidencia.pop('anio', None)
        evidencia['numero']['requiere_revision'] = True
        evidencia['numero']['origen'] += f' (año ilegible «{m[3]}»: se toma de la fecha)'
    siglas = re.sub(r'\s+', '', m[4]).upper().rstrip('.-/')
    # «MDT/GMRECIBIDO», «MDT/EMTA», «MOT/6M»: las conformidades son de la Gerencia (MDT/GM); el OCR pega la
    # palabra siguiente del sello y confunde la G con E, B, C o 6.
    if (gm := re.match(r'^M[O0D]T([/.-])[GEBC6][MN]', siglas)):
        arreglado = 'MDT' + gm[1].replace('.', '/') + 'GM'
    else:
        arreglado = siglas
    ficha['siglas'] = arreglado
    evidencia['siglas'] = {'pagina': 1, 'linea': linea, 'origen': 'Siglas de la conformidad'}
    if arreglado not in ('MDT/GM', 'MDT-GM'):
        evidencia['siglas']['requiere_revision'] = True
    if arreglado != siglas:
        evidencia['siglas']['origen'] += f' (el OCR leyó «{siglas}»)'
    ficha['movimiento'] = 'Emitido'
    evidencia['movimiento'] = {'pagina': 1, 'linea': linea, 'origen': 'La conformidad la emite la Gerencia Municipal'}
    ficha['remitente'] = TAMBURCO_GM
    evidencia['remitente'] = {'pagina': 1, 'linea': linea, 'origen': 'Siglas MDT/GM'}


# «SOLICITUD DE MODIFICACIÓN DEL CUADRO MULTIANUAL DE NECESIDADES N° 0000000799» impresa desde el SIGA
# (sin el prefijo «ANEXO N° 05:», que ya lee completar_orden_siga). La fecha va arriba: «Fecha: 29/08/2025».
SOLICITUD_CMN = re.compile(r'SOLICITUD\s+DE\s+MODIFICACI[OÓ]N\s+DEL\s+CUADRO\s+MULTIANUAL\s+DE\s+NECESIDADES\s+N\W{0,4}\s*(\d{3,12})', re.I)


def completar_solicitud_cmn(ficha, evidencia, paginas):
    if not paginas or ficha.get('tipo') not in (None, '', 'Carta', 'Acta', 'Otro', 'Solicitud'):
        return
    texto = paginas[0][:1500]
    if not (m := SOLICITUD_CMN.search(texto)):
        return
    ficha['tipo'] = 'Solicitud de modificación del cuadro multianual de necesidades'
    evidencia['tipo'] = {'pagina': 1, 'linea': ' '.join(m[0].split()), 'origen': 'Título del formato del SIGA'}
    ficha['numero'] = str(int(m[1])).zfill(4)
    evidencia['numero'] = {'pagina': 1, 'linea': ' '.join(m[0].split()), 'origen': 'Número impreso de la solicitud'}
    ficha.pop('siglas', None); evidencia.pop('siglas', None)
    if (fecha := re.search(r'Fecha\s*[:;]\s*(\d{1,2})/(\d{1,2})/((?:19|20)\d{2})', texto)):
        try:
            ficha['fecha'] = date(int(fecha[3]), int(fecha[2]), int(fecha[1])).isoformat()
            evidencia['fecha'] = {'pagina': 1, 'linea': fecha[0], 'origen': 'Fecha de impresión del SIGA'}
            ficha['anio'] = int(fecha[3])
            evidencia['anio'] = {'pagina': 1, 'linea': fecha[0], 'origen': 'Año de la fecha del SIGA'}
        except ValueError:
            pass


def completar_desde_archivo(ficha, evidencia, original, origen, paginas=(), permitir_contexto=False):
    sugerencia, _ = sugerir([Path(original).stem])
    if not sugerencia.get('tipo') and (desde_carpeta := tipo_desde_carpeta(original, origen)):
        tipo, numero, anio, siglas, carpeta = desde_carpeta
        sugerencia.update(tipo=tipo, numero=numero, anio=anio, siglas=siglas)
        if not ficha.get('tipo') or ficha.get('tipo') == 'Otro':
            ficha['tipo'] = tipo
            evidencia['tipo'] = {'origen': f'Nombre de la carpeta «{carpeta}»', 'linea': original, 'desde_carpeta': True}
    titulo = sugerencia.get('tipo')
    if titulo and ficha.get('tipo') and normalizar(titulo) != normalizar(ficha['tipo']) and paginas \
            and re.search(r'^\W*' + r'\s+'.join(map(re.escape, normalizar(titulo).split())) + r'\b', normalizar(paginas[0][:2500]), re.M):
        # «CERTIFICADO DOMICILIARIO» es el título y el «INFORME N° 51-2023-…» leído arriba es el informe
        # policial que cita: vale el tipo del título, que coincide con el nombre del PDF.
        leido = f"{ficha.get('tipo')} {ficha.get('numero') or ''}".strip()
        for campo in ('tipo', 'numero', 'anio', 'siglas'):
            ficha.pop(campo, None)
            if sugerencia.get(campo):
                ficha[campo] = sugerencia[campo]
                evidencia[campo] = {'origen': f'Título del documento y nombre del PDF (se había leído «{leido}», un documento citado)', 'linea': original}
    if paginas and (normalizar(str(ficha.get('tipo') or '')).startswith(('orden de servicio', 'orden de compra', 'pedido de'))
                    or es_documento_siga(paginas) or ORDEN_SIGA.search(paginas[0][:400])):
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
                    (campo == 'numero' and (digitos_confundibles(ficha[campo], sugerencia[campo], CONFUSION_CODIGO)
                                            or ceros_mal_leidos(ficha[campo], sugerencia[campo])
                                            # «0076-A»: la letra se añadió a mano junto al número y el OCR no la ve.
                                            or re.fullmatch(re.escape(str(ficha[campo])) + r'-[A-Za-z]', str(sugerencia[campo])))
                     and evidencia.get('numero', {}).get('validacion') != 'consenso_ocr')
                    # Año imposible (2924) o con dígitos confundidos (2O24, 2D24): vale el del nombre.
                    or (campo == 'anio' and (not anio_minimo_archivo() <= int(re.sub(r'\D', '', str(ficha[campo])) or 0) <= date.today().year + 1
                                             # (salvo que la fecha escrita del documento confirme el año leído)
                                             or (digitos_confundibles(ficha[campo], sugerencia[campo])
                                                 and str(ficha.get('fecha') or '')[:4] != str(ficha[campo]))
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
            elif campo == 'siglas' and set(re.findall(r'[A-Z0-9]+', str(sugerencia[campo]).upper())) \
                    <= set(re.findall(r'[A-Z0-9]+', str(ficha[campo]).upper())):
                # «MDT-GM» en el nombre y «MDT/GM/FCD» en el documento: el documento solo añade las iniciales.
                pass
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
    # «07 de diciembre del 20123»: un año anterior al archivo en la fecha es un dígito doblado o
    # confundido; el documento es del año de su código.
    fecha_texto = str(ficha.get('fecha') or '')
    if re.fullmatch(r'\d{4}-\d{2}-\d{2}', fecha_texto) and ficha.get('anio') \
            and int(fecha_texto[:4]) < anio_minimo_archivo() <= int(ficha['anio']) \
            and re.search(r'(?<!\d)(?:19|20)\d{3}(?!\d)', str(evidencia.get('fecha', {}).get('linea') or '')):
        # Solo con un año de cinco dígitos en el papel; una fecha antigua legible (2002) queda para revisar.
        try:
            ficha['fecha'] = date(int(ficha['anio']), int(fecha_texto[5:7]), int(fecha_texto[8:10])).isoformat()
            evidencia['fecha'] = {**evidencia.get('fecha', {}), 'corregido_por_nombre': True,
                                  'origen': f'Fecha con el año del código (el OCR leyó «{fecha_texto[:4]}», anterior al archivo)'}
        except ValueError:
            pass
    titulo_con_numero_suelto(ficha, evidencia, paginas, original)
    completar_documento_especial(ficha, evidencia, paginas)
    if paginas and ficha.get('tipo') in ('Carta', 'Término de referencia') \
            and (es_documento_siga(paginas) or re.search(r'D[ií1]a\W{0,4}\s*m[e3]s\W{0,4}\s*A[ñn]o', paginas[0][:800], re.I)) \
            and (titulo := re.search(r'(ORDEN\s+DE\s+(?:SERVICIO|COMPRA))(?:\s*-\s*GU[IÍ]A\s+DE\s+INTERNAMIENTO)?\s+N(?:[°º*?oO92]|\W|$)',
                                     paginas[0][:800], re.I | re.M)):
        # Formato del SIGA con «ORDEN DE SERVICIO N° …» en la cabecera: es la orden, aunque arriba se haya leído
        # el código de la carta que la remite («CARTA N° 0251-2025-MDT-GM») o «TÉRMINOS DE REFERENCIA» adjuntos.
        leido = f"{ficha['tipo']} {ficha.get('numero') or ''}".strip()
        ficha['tipo'] = ' '.join(titulo[1].split()).capitalize()
        evidencia['tipo'] = {'pagina': 1, 'linea': titulo[0].strip(), 'origen': f'Título del formato del SIGA (se había leído «{leido}»)'}
        ficha.pop('siglas', None); evidencia.pop('siglas', None)
        impreso = re.search(r'ORDEN\s+DE\s+\S+[^\n]{0,40}?\s+N\W{0,4}\s*\|?\s*(\d{4,8})', paginas[0][:800], re.I)
        if impreso and int(impreso[1]):
            ficha['numero'] = str(int(impreso[1])).zfill(4)
            evidencia['numero'] = {'pagina': 1, 'linea': impreso[0].strip(), 'origen': 'Número impreso en el recuadro de la orden'}
        elif evidencia.get('numero', {}).get('origen') != 'Número impreso en el recuadro de la orden':
            ficha.pop('numero', None); evidencia.pop('numero', None)
    if paginas and not ficha.get('tipo') and (es_documento_siga(paginas) or ORDEN_SIGA.search(paginas[0][:400])) \
            and (clase := re.search(r'^[ \t]*(PEDIDO\s+DE\s+(?:SERVICIO|COMPRA)|ORDEN\s+DE\s+(?:SERVICIO|COMPRA))\b', paginas[0][:1500], re.I | re.M)
                 or ORDEN_SIGA.search(paginas[0][:1500])
                 or (es_documento_siga(paginas) and re.search(
                     r'(ORDEN\s+DE\s+(?:SERVICIO|COMPRA))(?:\s*-\s*GU[IÍ]A\s+DE\s+INTERNAMIENTO)?\s+N(?:[°º*?oO92]|\W|$)', paginas[0][:800], re.I | re.M))):
        ficha['tipo'] = ' '.join(clase[1].split()).capitalize()
        evidencia['tipo'] = {'pagina': 1, 'linea': clase[0].strip(), 'origen': 'Título del formato del SIGA'}
    completar_conformidad(ficha, evidencia, paginas)
    completar_solicitud_cmn(ficha, evidencia, paginas)
    orden_sin_titulo(ficha, evidencia, paginas)
    completar_declaracion_jurada(ficha, evidencia, paginas)
    completar_por_titulo(ficha, evidencia, original, paginas)
    completar_solicitud(ficha, evidencia, paginas)
    fecha_de_contenido(ficha, evidencia, paginas)
    documento_no_emitido(ficha, evidencia, paginas)
    if str(ficha.get('tipo') or '').startswith('Conformidad de'):
        conciliar_anio_y_fecha(ficha, evidencia)
    # Documentos sin año en el código (certificados, pedidos del SIGA): el año es el de su fecha.
    fecha_texto = str(ficha.get('fecha') or '')
    if not ficha.get('anio') and re.fullmatch(r'\d{4}-\d{2}-\d{2}', fecha_texto) \
            and anio_minimo_archivo() <= int(fecha_texto[:4]) <= date.today().year + 1:
        ficha['anio'] = int(fecha_texto[:4])
        evidencia['anio'] = {'origen': 'Año de la fecha del documento (el código no lleva año)', 'linea': fecha_texto}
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
    if not ficha.get('remitente') and paginas and ficha.get('movimiento') != 'Emitido' \
            and (entidad := remitente_membrete(ficha, paginas)):
        ficha['remitente'] = entidad
        evidencia['remitente'] = {'pagina': 1, 'origen': 'Entidad del membrete o de las siglas del código (la firma no se leyó)',
                                  'linea': entidad}
    if ficha.get('tipo') in TITULOS_CON_NUMERO_SUELTO:
        # El certificado domiciliario lo expide y firma la Gerencia Municipal: siempre es emitido, aunque el
        # título leído como destinatario («CERTIFICADO … GERENCIA MUNICIPAL») sugiera lo contrario.
        if not ficha.get('remitente') or not re.search(r'gerencia\s+municipal', normalizar(ficha['remitente'])):
            ficha['remitente'] = TAMBURCO_GM
            evidencia['remitente'] = {'pagina': 1, 'linea': TAMBURCO_GM, 'requiere_revision': True,
                                      'origen': 'Los certificados domiciliarios los expide la Gerencia Municipal'}
        ficha['movimiento'] = 'Emitido'
        evidencia['movimiento'] = {'origen': 'Lo certifica la Gerencia Municipal: documento emitido', 'linea': ficha['remitente']}
    if not ficha.get('movimiento') and paginas and any(ficha.get(c) for c in ('tipo', 'asunto', 'remitente')):
        # El archivo es el de la Gerencia Municipal: lo que no emite la Gerencia (sin sigla GM ni su firma) lo recibe.
        externo = bool(ficha.get('remitente')) and not re.search(r'gerencia\s+municipal|gerente\s+municipal|choque\s+durand',
                                                                normalizar(ficha['remitente']))
        dirigido = re.search(r'alcalde|gerente|gerencia|choque\s+durand|silva\s+campos|municipalidad', normalizar(ficha.get('destinatario') or ''))
        ficha['movimiento'] = 'Recibido'
        evidencia['movimiento'] = {'origen': 'No lo emite la Gerencia Municipal: documento recibido',
                                   'linea': ficha.get('remitente') or ficha.get('siglas') or ''}
        if not (externo and dirigido):
            evidencia['movimiento']['requiere_revision'] = True
            evidencia['movimiento']['motivo'] = 'Confirma si la Gerencia lo recibió o lo emitió.'
    if not ficha.get('tipo') and ficha.get('asunto') and ficha.get('remitente') and paginas:
        # Carta de una entidad externa sin número (membrete + asunto): se propone «Carta» para revisar.
        ficha['tipo'] = 'Carta'
        evidencia['tipo'] = {'pagina': 1, 'linea': ficha['asunto'][:200], 'origen': 'Carta sin número: tiene membrete y asunto',
                             'requiere_revision': True}
        evidencia.setdefault('numero', {'no_identificado': True, 'linea': 'La carta no tiene número impreso.'})
    for campo in ('remitente', 'destinatario'):
        if ficha.get(campo) and (limpio := recortar_ruido_personas(ficha[campo])) != ficha[campo] and limpio:
            ficha[campo] = limpio
    # Funcionarios conocidos: se corrige el nombre y se quitan restos del sello «RECIBIDO».
    for campo in ('remitente', 'destinatario'):
        if ficha.get(campo) and (limpio := normalizar_personas(ficha[campo])) != ficha[campo]:
            ficha[campo] = limpio
            evidencia.setdefault(campo, {})['normalizado'] = 'Nombre y cargo corregidos con el directorio de funcionarios'
    return ficha, evidencia


PARTICULAS = {'de', 'la', 'el', 'y', 'e', 'del', 'al', 'las', 'los', 'en', 'a'}
# Entidades externas reconocibles por su membrete o por las siglas del código: (patrón, remitente).
MEMBRETES = (
    (r'OCI[-\s]?0?347|[OÓ]rgano\s+de\s+Contro[l!]\s+Institucional', 'Órgano de Control Institucional - Contraloría General de la República'),
    (r'CONTRAL[OÓ]R[IÍ]A|\bCG/GRAP\b', 'Gerencia Regional de Control de Apurímac - Contraloría General de la República'),
    (r'^EF/|Ministerio\s+de\s+Econom[ií]a', 'Ministerio de Economía y Finanzas'),
    (r'UNIVERSIDAD\s+NACIONAL\s+MICAELA\s+BASTIDAS|UNAMBA', 'Universidad Nacional Micaela Bastidas de Apurímac (UNAMBA)'),
    (r'Estudios\s+Definitivos', 'Sub Gerencia de Estudios Definitivos - Gobierno Regional de Apurímac'),
    (r'DIRCOCOR|Contra\s+la\s+Corrupci[oó]n\s+de\s+la\s+PNP', 'Policía Nacional del Perú - DIRCOCOR (Dpto. de Investigación Contra la Corrupción Apurímac)'),
    (r'DIRINCRI|DIVINCRI', 'Policía Nacional del Perú - DIVINCRI Apurímac'),
    (r'\bMP-FN\b|Fiscal[ií]a\s+Provincial', 'Ministerio Público - Fiscalía'),
    (r'GFP\s+Subnacional', 'Programa GFP Subnacional - Cooperación Suiza (SECO)'),
    (r'PROVIAS', 'Provías Nacional - Ministerio de Transportes y Comunicaciones'),
    (r'ELECTRO\s*SUR', 'Electro Sur Este S.A.A.'),
)


def remitente_membrete(ficha, paginas):
    """Entidad que emite un oficio externo, por su membrete o las siglas del código; None si no se reconoce."""
    texto = '\n'.join((paginas[0] if paginas else '').splitlines()[:18])
    for patron, entidad in MEMBRETES:
        if re.search(patron, str(ficha.get('siglas') or ''), re.I) or re.search(patron, texto, re.I | re.M):
            return entidad
    if empresa := re.search(r'^\s*([A-ZÁÉÍÓÚÑ][A-ZÁÉÍÓÚÑ&.\s]{6,80}?(?:S\.?A\.?C|S\.?R\.?L|E\.?I\.?R\.?L|S\.?A)\.?)\s*$\s*^\s*RUC\s*:?\s*(\d{11})',
                            texto, re.M):
        return f"{' '.join(empresa[1].split())} (RUC {empresa[2]})"
    return None


def recortar_ruido_personas(valor):
    """«Raúl Silva Campos e. 16 EE 2072. Sue. a» → «Raúl Silva Campos»; «CAP. MICHAEL VALVERDE ROJAS. Ref. (056 …»
    → «CAP. MICHAEL VALVERDE ROJAS»: lo que sigue al nombre es el sello de recepción encima del texto.
    Se corta en el primer número, signo raro o par de fragmentos cortos; los cargos («· JEFE DE …») se conservan."""
    def recortar(parte):
        palabras, cortas = parte.split(), 0
        for i, palabra in enumerate(palabras):
            limpia = palabra.strip('.,;:')
            if i >= 2 and (re.search(r'\d|[|¡!\[\]{}<>$%=_¿]', palabra) and not re.fullmatch(r'N[°º]?|\d[°º]?|\d{8,11}', limpia)
                           or re.fullmatch(r'Ref|Fecha|Firma|Hora|Folio|irecha|lrecha|Reg', limpia, re.I)
                           # «… Tamburco Os: Cargon/dZS»: rótulo corto con dos puntos del sello de recepción.
                           or re.fullmatch(r'[A-Za-z]{1,3}:', palabra) or re.search(r'[a-z]/[a-z]|[a-z][A-Z]{2}', palabra)):
                return ' '.join(palabras[:i])
            cortas = cortas + 1 if (len(limpia) <= 2 and limpia.lower() not in PARTICULAS and not re.fullmatch(r'[A-Z]\.?', palabra)) else 0
            if i >= 2 and cortas >= 2:
                return ' '.join(palabras[:i - 1])
        return parte
    personas = []
    for persona in str(valor).split('; '):
        partes = [recortar(p.strip()).strip(' ,;:·-–—|') for p in persona.split(' · ')]
        personas.append(' · '.join(p for p in partes if p))
    return '; '.join(p for p in personas if p)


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


def carpeta_modelos_ocr():
    """Modelos de Tesseract del sistema (español e inglés «fast»): los mismos en Windows y en el servidor, para que
    el OCR lea igual en todas partes. backend/tessdata viaja con el código; backend/data/tessdata es la ubicación
    anterior y sigue valiendo."""
    for carpeta in (Path(__file__).parent / 'tessdata', Path(__file__).parent / 'data' / 'tessdata'):
        if (carpeta / 'spa.traineddata').is_file():
            return carpeta
    return Path(__file__).parent / 'tessdata'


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
    limite_tiempo = time.monotonic() + MAX_SEGUNDOS_LECTURA + SEGUNDOS_POR_PAGINA * max(0, min(total_paginas, MAX_PAGINAS) - 1)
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
        # Contratos: la fecha está en la línea de firma de la última página («Se suscribe… a los 7 días del mes
        # de junio del año 2023»). Si el OCR normal la perdió (sellos, firma encima), se relee esa página en bloque.
        ultima = len(paginas) - 1
        if ultima > 0 and ocr_disponible and imagenes is not None \
                and (re.search(r'suscribe|firman\s+por', paginas[ultima], re.I) or re.search(r'\bCONTRATO\b', paginas[0][:1500], re.I)) \
                and not re.search(FECHA_FIRMA, _plano('\n'.join(paginas)), re.I):
            try:
                if (en_bloque := re.search(FECHA_FIRMA, _plano(reconocer_pagina(imagenes, ultima, 30, tesseract, psm=6)), re.I)):
                    paginas[ultima] += (f'\nLínea de firma (relectura OCR): {en_bloque[0]}'
                                        f'\nFecha de firma: {en_bloque[1]} de {en_bloque[2]} de {en_bloque[3]}')
            except (RuntimeError, subprocess.SubprocessError, pypdfium2.PdfiumError, FileNotFoundError, ValueError):
                pass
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
    if titulo_detectado and not ficha.get('tipo') and titulo_legible(titulo_detectado.get('linea')):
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
            modelos_locales = carpeta_modelos_ocr()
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
    modelos_locales = carpeta_modelos_ocr()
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
        modelos_locales = carpeta_modelos_ocr()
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
# «27 de marzo», «27 de Marzo del 2045»: ubica la línea de la fecha aunque el sello tape «Tamburco».
DIA_DE_MES = re.compile(r'(?<![0-9a-z])(\d{1,2}) ?d[eo] ?([a-z]{4,10})\b')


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
    return fecha_lugar_tolerante(texto, anio)


# Solo en la línea «Tamburco, 10 de octubre…» tapada por el sello: el «1» del día sale como i/l/h/+
# pegado a la palabra del lugar («Tamburcoi0», «TamburcoiH0», «Tambútco +0»).
DIGITOS_DIA_LUGAR = str.maketrans({'o': '0', 'd': '0', 'q': '0', 'l': '1', 'i': '1', '|': '1', '!': '1', 'h': '1', '+': '1',
                                   'z': '2', 's': '5', 'b': '8'})
# «ostbre», «osbre», «ocuibre» → octubre: la terminación «bre» y la inicial bastan para los cuatro meses en -bre.
INICIAL_MES_BRE = {'s': 9, 'o': 10, 'n': 11, 'd': 12}


def fecha_lugar_tolerante(texto, anio):
    """Segunda oportunidad para «Tamburco, 10 de octubre del 2025» leída a través del sello RECIBIDO:
    'Tambutcel0 dé octubre del 2025', 'TamburcoiH0 de.ostbre del 2005', 'Tambútco +0 dé oćuibre'.
    Exige la palabra del lugar al inicio y el año del número del documento (el de la lectura suele salir mal).
    Una sola lectura no basta: fecha_linea_lugar y fecha_con_ia votan entre varias."""
    if not anio:
        return None
    plano = re.sub(r'[^a-z0-9|!+]+', ' ', normalizar(texto)).strip()
    m = re.match(r'([tvj1l]?a[mn]r?n?bu\S*?)(?:\s+([0-9odqlizsbh|!+]{1,2})|([0-9odqlizsbh|!+]{2}))\s*d[eoa]?\s+([a-z]{4,10})\b', plano)
    if not m:
        return None
    dia = (m[2] or m[3]).translate(DIGITOS_DIA_LUGAR)
    palabra = m[4]
    mes = mes_ocr(palabra)
    if not mes and palabra.endswith('bre') and 5 <= len(palabra) <= 10:
        mes = INICIAL_MES_BRE.get(palabra[0])
    if not dia.isdigit() or not mes:
        return None
    try:
        return date(int(anio), mes, int(dia)).isoformat()
    except ValueError:
        return None


def numero_junto_al_titulo(pil, tesseract, tiempo=15):
    """«N° 003» impreso solo, a la derecha y encima del título (certificados domiciliarios): la lectura de la
    página entera lo salta por pequeño. Se recorta la esquina superior derecha y se lee en varias versiones
    (con y sin tinta de color, p. ej. el sello rojo «CARGO»; dos escalas). Solo se acepta el número que se
    repite en al menos dos lecturas y supera a cualquier otro. Devuelve (número o None, línea leída)."""
    from PIL import Image, ImageOps
    esquina = pil.convert('RGB').crop((int(pil.width * .5), int(pil.height * .04), pil.width, int(pil.height * .3)))
    gris = ImageOps.autocontrast(ImageOps.grayscale(esquina))
    negra = ImageOps.autocontrast(ImageOps.grayscale(solo_tinta_negra(esquina)))
    versiones = [gris, negra]
    if esquina.width < 1600:  # escaneo de baja resolución: se amplía
        versiones += [v.resize((v.width * 2, v.height * 2), Image.LANCZOS) for v in (gris, negra)]
    votos, lineas = collections.Counter(), {}
    for imagen in versiones:
        for psm in ('6', '11'):
            try:
                texto = _ocr_zona(tesseract, imagen, ['--psm', psm], tiempo)
            except (subprocess.SubprocessError, OSError):
                continue
            for linea in texto.splitlines():
                if (m := NUMERO_SUELTO.match(linea.strip())) and any(c.isdigit() for c in m[1]):
                    numero = m[1].lower().translate(DIGITOS_OCR)
                    votos[numero] += 1
                    lineas.setdefault(numero, linea.strip())
    if not votos:
        return None, ''
    (numero, cuenta), *resto = votos.most_common(2)
    if cuenta >= 2 and (not resto or cuenta > resto[0][1]):
        return numero, lineas[numero]
    return None, ' / '.join(lineas.values())


def fecha_cierre_certificado(pil, tesseract, tiempo=15):
    """«TAMBURCO, 15 DE SEPTIEMBRE DEL 2025» sobre la firma de un certificado: a veces la lectura de la página
    entera se corta antes (firma, sello y pie de página). Se lee la mitad inferior derecha en varias versiones;
    solo vale la fecha que se repite en al menos dos lecturas y supera a cualquier otra. (fecha o None, línea)."""
    from PIL import ImageOps
    zona = pil.convert('RGB').crop((int(pil.width * .3), int(pil.height * .45), pil.width, int(pil.height * .9)))
    gris = ImageOps.autocontrast(ImageOps.grayscale(zona))
    negra = ImageOps.autocontrast(ImageOps.grayscale(solo_tinta_negra(zona)))
    votos, lineas = collections.Counter(), {}
    for imagen in (gris, negra):
        for psm in ('6', '4'):
            try:
                texto = _ocr_zona(tesseract, imagen, ['--psm', psm], tiempo)
            except (subprocess.SubprocessError, OSError):
                continue
            for linea in texto.splitlines():
                if re.search(r'\b[tvj1l]?a[mn]r?n?bu[rn]', linea, re.I) and (fecha := fecha_suelta(linea, None)) \
                        and anio_minimo_archivo() <= int(fecha[:4]) <= date.today().year + 1:
                    votos[fecha] += 1
                    lineas.setdefault(fecha, linea.strip())
    if not votos:
        return None, ''
    (fecha, cuenta), *resto = votos.most_common(2)
    if cuenta >= 2 and (not resto or cuenta > resto[0][1]):
        return fecha, lineas[fecha]
    return None, ''


def recuadros_orden_siga(pil, tesseract, tiempo=15):
    """Recuadros de la cabecera de una orden del SIGA: «ORDEN DE SERVICIO N° [0000854]» y las casillas
    «Día | Mes | Año [13 | 10 | 2025]». La lectura de la página entera suele saltarlos por estar enmarcados.
    Se lee solo la franja superior en varias versiones; vale lo que se repite en al menos dos lecturas y supera
    a cualquier otra lectura. El N° Exp. SIAF (diez cifras) no se confunde con el de la orden (siete)."""
    from PIL import Image, ImageOps
    franja = pil.convert('RGB').crop((int(pil.width * .3), int(pil.height * .02), pil.width, int(pil.height * .17)))
    gris = ImageOps.autocontrast(ImageOps.grayscale(franja))
    versiones = [gris, _sin_lineas(gris, max(40, franja.width // 30))]
    if franja.width < 1800:
        versiones += [v.resize((v.width * 2, v.height * 2), Image.LANCZOS) for v in versiones]
    # Las casillas Día/Mes/Año, recortadas solas y ampliadas: sus bordes confunden la lectura de la franja.
    casillas = ImageOps.autocontrast(ImageOps.grayscale(pil.convert('RGB').crop(
        (int(pil.width * .72), int(pil.height * .055), int(pil.width * .99), int(pil.height * .16)))))
    casillas = casillas.resize((casillas.width * 2, casillas.height * 2), Image.LANCZOS)
    versiones += [casillas, _sin_lineas(casillas, max(40, casillas.width // 12))]
    # Binarizadas a tres umbrales: separan mejor las cifras finas del borde de las casillas.
    versiones += [casillas.point(lambda x, u=umbral: 255 if x > u else 0) for umbral in (120, 160, 200)]
    numeros, fechas, lineas, con_barras = collections.Counter(), collections.Counter(), {}, set()
    for imagen in versiones:
        for psm in ('6', '11'):
            try:
                texto = _ocr_zona(tesseract, imagen, ['--psm', psm], tiempo)
            except (subprocess.SubprocessError, OSError):
                continue
            for m in re.finditer(r'(?<!\d)(0{2,4}\d{3,5})(?!\d)', texto):
                if len(m[1]) == 7 and int(m[1]):
                    numeros[str(int(m[1])).zfill(4)] += 1
                    lineas.setdefault('n' + str(int(m[1])).zfill(4), m[0])
            for m in re.finditer(r'(?<!\d)([0-3]?\d)\s*[|\]\[ .]{1,3}\s*([01]?\d)\s*[|\]\[ .]{1,3}\s*(20\d{2})(?!\d)', texto):
                try:
                    fecha = date(int(m[3]), int(m[2]), int(m[1])).isoformat()
                except ValueError:
                    continue
                fechas[fecha] += 1
                lineas.setdefault('f' + fecha, m[0])
                if re.fullmatch(r'\d+\s*[|\]]\s*\d+\s*[|\]]\s*\d+', m[0]):
                    con_barras.add(fecha)
    def ganador(votos, prefijo):
        if not votos:
            return None, ''
        (valor, cuenta), *resto = votos.most_common(2)
        # Dos lecturas iguales y ninguna mayor en contra; o una sola si no hay ninguna otra lectura (verificar).
        # Una lectura única vale solo con las dos barras de las casillas («30 | 07 | 2025»); «02 1 2025» no basta.
        unica = cuenta == 1 and not resto and (prefijo == 'n' or valor in con_barras)
        return (valor, lineas[prefijo + valor]) if (cuenta >= 2 and (not resto or cuenta > resto[0][1])) or unica else (None, '')
    numero, fecha = ganador(numeros, 'n'), ganador(fechas, 'f')
    return numero, fecha, {'numero': numeros.get(numero[0], 0), 'fecha': fechas.get(fecha[0], 0)}


def completar_numero_junto_al_titulo(ficha, evidencia, obtener_pdf, paginas=None):
    """Certificado u orden del SIGA sin número o sin fecha: los busca en la imagen (esquina del título y línea del
    cierre; recuadros de la orden). Un formato del SIGA cuyo título no salió en el texto se identifica en la imagen.
    True si se intentó leer."""
    import pypdfium2
    sin_titulo = bool(paginas) and ficha.get('tipo') in (None, '', 'Carta') and not ficha.get('numero') \
        and es_documento_siga(paginas) and re.search(r'D[ií1]a\W{0,4}\s*m[e3]s\W{0,4}\s*A[ñn]o', paginas[0][:1200], re.I)
    orden = normalizar(str(ficha.get('tipo') or '')).startswith(('orden de servicio', 'orden de compra'))
    # En una orden vale la fecha de sus casillas; otra («Tamburco, 31 de diciembre…» de una nota posterior) se revisa.
    origen_fecha = str(evidencia.get('fecha', {}).get('origen') or '')
    fecha_de_casillas = 'SIGA' in origen_fecha or 'Casillas' in origen_fecha
    falta = not ficha.get('numero') or not ficha.get('fecha') or (orden and not fecha_de_casillas)
    # Sin código en el texto (sello encima, letra borrosa): el título «CONFORMIDAD DE SERVICIOS N° …» se busca en la imagen.
    sin_codigo = not sin_titulo and ficha.get('tipo') in (None, '', 'Carta', 'Acta', 'Otro') and not ficha.get('numero')
    if not (sin_titulo or sin_codigo or (falta and (orden or ficha.get('tipo') in TITULOS_CON_NUMERO_SUELTO))) or not (tesseract := tesseract_ejecutable()):
        return False
    try:
        with PDFIUM_LOCK:
            pagina = pypdfium2.PdfDocument(obtener_pdf())[0]
            pil = pagina.render(scale=min(300 / 72, 3600 / max(pagina.get_size()))).to_pil()
    except (RuntimeError, OSError, pypdfium2.PdfiumError):
        return False
    if sin_codigo:
        from PIL import ImageOps
        cabecera = ImageOps.autocontrast(ImageOps.grayscale(pil.convert('RGB').crop((0, int(pil.height * .12), pil.width, int(pil.height * .40)))))
        try:
            texto = _ocr_zona(tesseract, cabecera, ['--psm', '6'])
        except (subprocess.SubprocessError, OSError):
            return True
        if CONFORMIDAD.search(texto):
            completar_conformidad(ficha, evidencia, [texto])
            for campo in ('tipo', 'numero'):
                evidencia[campo] = {**evidencia.get(campo, {}), 'requiere_revision': True,
                                    'origen': evidencia.get(campo, {}).get('origen', '') + ' · leído en la imagen; verificar'}
            if not ficha.get('anio') and re.fullmatch(r'\d{4}-\d{2}-\d{2}', str(ficha.get('fecha') or '')):
                ficha['anio'] = int(ficha['fecha'][:4])
            conciliar_anio_y_fecha(ficha, evidencia)
        return True
    if sin_titulo:
        from PIL import ImageOps
        franja = ImageOps.autocontrast(ImageOps.grayscale(pil.convert('RGB').crop((int(pil.width * .2), 0, pil.width, int(pil.height * .14)))))
        lecturas = []
        for psm in ('6', '11'):
            try:
                lecturas.append(_ocr_zona(tesseract, franja, ['--psm', psm]))
            except (subprocess.SubprocessError, OSError):
                pass
        titulos = [m for texto in lecturas if (m := re.search(r'(ORDEN\s+DE\s+(?:SERVICIO|COMPRA))\b', texto, re.I))]
        if len(titulos) < 2 or len({' '.join(t[1].upper().split()) for t in titulos}) != 1:
            return True  # el título no se lee igual en las dos lecturas: no se adivina
        ficha['tipo'] = ' '.join(titulos[0][1].split()).capitalize()
        evidencia['tipo'] = {'pagina': 1, 'linea': titulos[0][0], 'requiere_revision': True,
                             'origen': 'Título del formato del SIGA, leído en la imagen (no salió en el texto); verificar'}
        orden = True
    if orden:
        (numero, linea_n), (fecha, linea_f), votos = recuadros_orden_siga(pil, tesseract)
        if numero and not ficha.get('numero'):
            ficha['numero'] = numero
            evidencia['numero'] = {'pagina': 1, 'linea': linea_n, 'requiere_revision': True,
                                   'origen': 'Número del recuadro de la orden, leído en la imagen; verificar en el PDF'}
        if fecha and (not ficha.get('fecha') or not fecha_de_casillas):
            if ficha.get('fecha') and ficha['fecha'] != fecha:
                linea_f += f" (antes se tomó {ficha['fecha']} de: «{str(evidencia.get('fecha', {}).get('linea') or '')[:80]}»)"
            ficha['fecha'] = fecha
            evidencia['fecha'] = {'pagina': 1, 'linea': linea_f, 'origen': 'Casillas Día/Mes/Año de la orden, leídas en la imagen',
                                  **({'requiere_revision': True} if votos['fecha'] < 2 else {})}
            if ficha.get('anio') != int(fecha[:4]):
                # La fecha de las casillas manda sobre un año suelto leído en otra parte («2023» por «2025»).
                ficha['anio'] = int(fecha[:4])
                evidencia['anio'] = {'origen': 'Año de la fecha de la orden', 'linea': fecha}
        return True
    if not ficha.get('numero'):
        numero, linea = numero_junto_al_titulo(pil, tesseract)
        if numero:
            ficha['numero'] = numero
            evidencia['numero'] = {'pagina': 1, 'linea': linea, 'requiere_revision': True,
                                   'origen': 'Número impreso junto al título, leído en la esquina de la página; verificar en el PDF'}
    if not ficha.get('fecha'):
        fecha, linea = fecha_cierre_certificado(pil, tesseract)
        if fecha:
            ficha['fecha'] = fecha
            evidencia['fecha'] = {'pagina': 1, 'linea': linea, 'origen': 'Lugar y fecha sobre la firma, leídos en la imagen; verificar en el PDF'}
            if not ficha.get('anio'):
                ficha['anio'] = int(fecha[:4])
                evidencia['anio'] = {'origen': 'Año de la fecha del documento (el código no lleva año)', 'linea': fecha}
    return True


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
    # Si el sello tapa justo «Tamburco» («O, 27 de Marzo del 20455»), la línea se ubica por
    # «<día> de <mes>»; luego pasa por la misma votación que las demás.
    por_fecha = {}
    for imagen in versiones[:2]:
        for psm in ('11', '6'):
            try:
                tsv = _ocr_zona(tesseract, imagen, ['--psm', psm, '-c', 'tessedit_create_tsv=1'], tiempo)
            except (subprocess.SubprocessError, OSError):
                continue
            lineas = collections.defaultdict(list)
            for fila in csv.DictReader(io.StringIO(tsv), delimiter='\t', quoting=csv.QUOTE_NONE):
                if not str(fila.get('top', '')).isdigit() or not (fila.get('text') or '').strip():
                    continue
                x, y, alto = int(fila['left']), int(fila['top']), int(fila['height'])
                # La fecha va en la cabecera (no «Municipalidad Distrital de Tamburco» del cuerpo).
                # Va alineada a la derecha: el «TAMBURCO» del logo, a la izquierda, no cuenta.
                if not (12 <= alto <= pil.height // 40 and y < pil.height * .32 and x > pil.width * .35):
                    continue
                if ANCLA_LUGAR.match(fila['text']):
                    anclas.setdefault(y // max(alto, 1), (x, y, alto))
                lineas[(fila.get('block_num'), fila.get('par_num'), fila.get('line_num'))].append((x, y, alto, fila['text']))
            for palabras in lineas.values():
                palabras.sort()
                texto = normalizar(' '.join(p[3] for p in palabras))
                m = DIA_DE_MES.search(texto)
                if m and mes_ocr(m[2]) and 1 <= int(m[1]) <= 31:
                    x, y, alto = palabras[0][0], min(p[1] for p in palabras), sorted(p[2] for p in palabras)[len(palabras) // 2]
                    por_fecha.setdefault(y // max(alto, 1), (max(0, x - 3 * alto), y, alto))
    for clave, valor in por_fecha.items():
        if not any(abs(clave - otra) <= 1 for otra in anclas):
            anclas[clave] = valor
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
        modelos_locales = carpeta_modelos_ocr()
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


FRASES_FORMULARIO = re.compile(r'me\s+presento\s+y\s+expongo|Identificado\W{0,4}\s*con\s+DNI|Con\s+domicilio\s+legal|'
                               r'adjunto\s+los\s+siguientes\s+documentos|Acceda\s+mi\s+petici|SOLICIT[OA]\s*:', re.I)


def es_solicitud_de_administrado(ficha, paginas):
    """Solicitud de un ciudadano (formulario municipal llenado a mano o carta «Solicito:»): no lleva número
    ni siglas propias; sus datos están escritos a mano y en los sellos de recepción."""
    texto = (list(paginas or []) or [''])[0]
    frases = {normalizar(m[0])[:12] for m in FRASES_FORMULARIO.finditer(texto)}
    tipo = normalizar(str(ficha.get('tipo') or ''))
    return tipo == 'solicitud' or (not tipo and len(frases) >= 2)


def _fecha_sello_texto(valor, anio=None):
    """«10-02-23», «13 FEB 2023», «20 NOV. 2023» → fecha ISO o None."""
    valor = str(valor or '').strip()
    if m := re.search(r'\b(\d{1,2})\s*[-/.]\s*(\d{1,2})\s*[-/.]\s*(\d{2}|\d{4})\b', valor):
        dia, mes, año = int(m[1]), int(m[2]), int(m[3])
        año += 2000 if año < 100 else 0
    elif m := re.search(r'\b(\d{1,2})\s*([A-Za-z]{3})[A-Za-z.]*\s*(\d{4})\b', valor):
        meses = {normalizar(nombre)[:3]: i for i, nombre in enumerate(MESES, 1)} | {'set': 9}
        if normalizar(m[2])[:3] not in meses:
            return None
        dia, mes, año = int(m[1]), meses[normalizar(m[2])[:3]], int(m[3])
    else:
        return None
    try:
        return date(año, mes, dia).isoformat()
    except ValueError:
        return None


def validar_formulario(leido, anio=None):
    """Valores que se pueden proponer de la lectura visual de una solicitud, con su evidencia.
    La fecha escrita a mano solo se acepta si los sellos de recepción la confirman (recibida entre 0 y 60
    días después); si no se lee, se propone la fecha del primer sello, rotulada como tal. El número es el
    registro del sello de la Gerencia (la solicitud de un ciudadano no tiene número propio)."""
    valores, evidencia = {}, {}
    revisar = {'requiere_revision': True}
    sellos = [(f, etiqueta, registro) for f, etiqueta, registro in (
        (_fecha_sello_texto(leido.get('sello_alcaldia_fecha')), 'sello de recepción', leido.get('sello_alcaldia_registro')),
        (_fecha_sello_texto(leido.get('sello_gerencia_fecha')), 'sello de recepción', leido.get('sello_gerencia_ref'))) if f]
    escrita = None
    texto = str(leido.get('fecha_escrita') or '').strip()
    # «Tamburco 01 AGO 2023»: es el fechador del sello (mes abreviado en mayúsculas), no una fecha escrita.
    if texto and not re.search(r'\b\d{1,2}\s+[A-Z]{3}\.?\s+\d{4}\b', texto):
        try:
            escrita = fecha_documental(texto)
        except ValueError:
            escrita = None
    if escrita and (not anio or int(escrita[:4]) in (int(anio), int(anio) - 1)):
        confirmada = [s for s in sellos if 0 <= (date.fromisoformat(s[0]) - date.fromisoformat(escrita)).days <= 60]
        if confirmada or not sellos:
            valores['fecha'] = escrita
            evidencia['fecha'] = {'pagina': 1, 'linea': texto, 'origen': 'Fecha escrita a mano, leída por la IA local' +
                                  (f'; coincide con el {confirmada[0][1]} ({confirmada[0][0]})' if confirmada else '; verificar en el PDF'),
                                  **({} if confirmada else revisar)}
    if 'fecha' not in valores and sellos:
        primera = min(sellos)
        if not anio or int(primera[0][:4]) == int(anio):
            valores['fecha'] = primera[0]
            evidencia['fecha'] = {'pagina': 1, 'linea': f'{primera[1]}: {primera[0]}',
                                  'origen': 'La fecha escrita no se lee: se usa la del primer sello de recepción; verificar', **revisar}
    nombre = ' '.join(re.sub(r'[^A-Za-zÁÉÍÓÚÜÑáéíóúüñ\s]', ' ', str(leido.get('nombre_solicitante') or '')).split())
    if 2 <= len(nombre.split()) <= 6:
        dni = re.sub(r'\D', '', str(leido.get('dni') or ''))
        valores['remitente'] = nombre.title() + (f' · DNI {dni}' if len(dni) == 8 else '')
        evidencia['remitente'] = {'pagina': 1, 'linea': f"Yo {leido.get('nombre_solicitante')}" + (f" — DNI {leido.get('dni')}" if dni else ''),
                                  'origen': 'Nombre escrito a mano, leído por la IA local; verificar la ortografía', **revisar}
    solicito = limpiar_asunto_ocr(' '.join(str(leido.get('solicito') or '').split()))
    if len(solicito) >= 6:
        valores['asunto'] = (lambda a: a[:1].upper() + a[1:])(_oracion(solicito))[:500]
        evidencia['asunto'] = {'pagina': 1, 'linea': f'SOLICITO: {solicito}', 'origen': 'Lo que se solicita, leído por la IA local', **revisar}
    for registro, etiqueta in ((leido.get('sello_gerencia_ref'), 'Ref. N° del sello de recepción de la Gerencia Municipal'),
                               (leido.get('sello_alcaldia_registro'), 'N° de registro del sello de recepción de Alcaldía / Mesa de Partes')):
        if m := re.match(r'\D{0,6}(\d{2,6})\b', str(registro or '')):
            valores['numero'] = m[1]
            evidencia['numero'] = {'pagina': 1, 'linea': f'{etiqueta}: {registro}', 'registro_recepcion': True,
                                   'origen': f'La solicitud no tiene número propio: se usa el {etiqueta}; verificar en el PDF', **revisar}
            break
    evidencia['siglas'] = {'no_identificado': True, 'linea': 'Solicitud de un ciudadano: no lleva siglas de oficina.'}
    return valores, evidencia


AÑOS_EN_LETRAS = {'veintidos': 2022, 'veintitres': 2023, 'veinticuatro': 2024, 'veinticinco': 2025, 'veintiseis': 2026}


def fecha_frase_acta(frase, anio=None):
    """«Siendo las 12:15 horas del día 22 de febrero del Año Dos Mil Veintitres…» → '2023-02-22'."""
    plano = normalizar(frase or '')
    if not plano or 'ninguna' in plano:
        return None
    for palabra, numero in AÑOS_EN_LETRAS.items():
        plano = re.sub(rf'\b(?:del?\s+)?(?:ano\s+)?dos\s+mil\s+{palabra}\b', f'del {numero}', plano)
    if re.search(r'\bde\s+fecha\b|resolucion|\bley\b|oficio', plano):
        return None
    m = re.search(rf'\b(\d{{1,2}})\s+de\s+({"|".join([*MESES, "setiembre"])})\s+(?:de|del)\s+((?:19|20)\d\d)\b', plano)
    if not m:
        return None
    try:
        fecha = fecha_documental(m[0])
    except ValueError:
        return None
    if not anio_minimo_archivo() <= int(fecha[:4]) <= date.today().year or (anio and abs(int(anio) - int(fecha[:4])) > 1):
        return None
    return fecha


def fecha_acta_con_ia(obtener_pdf, anio, transcribir):
    """Fecha de un acta o constancia escrita a mano o tapada por firmas: el modelo visual local lee la
    cabecera de la primera página y el cierre de la última. Devuelve (fecha, frase, página) o (None, '', None)."""
    import base64
    import pypdfium2
    try:
        with PDFIUM_LOCK:
            documento = pypdfium2.PdfDocument(obtener_pdf())
            total = len(documento)
            recortes = [(0, documento[0].render(scale=200 / 72).to_pil().convert('RGB'), (0, 0, 1, .45))]
            if total > 1:
                recortes.append((total - 1, documento[total - 1].render(scale=200 / 72).to_pil().convert('RGB'), (0, .4, 1, 1)))
            else:
                recortes.append((0, recortes[0][1], (0, .4, 1, 1)))
    except (RuntimeError, OSError, pypdfium2.PdfiumError):
        return None, '', None
    for indice, pil, (x0, y0, x1, y1) in recortes:
        recorte = pil.crop((int(pil.width * x0), int(pil.height * y0), int(pil.width * x1), int(pil.height * y1)))
        recorte.thumbnail((1400, 1400))
        salida = io.BytesIO()
        recorte.save(salida, format='PNG')
        try:
            frase = transcribir(base64.b64encode(salida.getvalue()).decode())
        except Exception:  # IA apagada, ocupada o sin respuesta válida
            continue
        if fecha := fecha_frase_acta(frase, anio):
            return fecha, frase, indice + 1
    return None, '', None


def desempatar_numero(ficha, evidencia, original, obtener_pdf, transcribir, paginas=None, origen=None):
    """El OCR y el nombre del PDF dan números distintos (0055 / 0065, 001 / 0011): el modelo visual local
    vuelve a leer la línea del código y decide solo si coincide con uno de los dos. Devuelve True si resolvió,
    False si la IA leyó pero no coincide con ninguno y None si no se pudo consultar (IA apagada u ocupada)."""
    import base64
    import pypdfium2
    esperado = (sugerir([Path(original).stem])[0] or {}).get('numero')
    leido = ficha.get('numero')
    canon = lambda valor: re.sub(r'\D', '', str(valor or '')).lstrip('0')
    if not esperado and transcribir and paginas is not None and (leido or re.search(
            r'(?im)^\W{0,3}(?:PARA|ASUNTO|REF(?:ERENCIA)?)\b', normalizar_etiquetas(paginas[0] if paginas else ''))):
        # «Scan20261001095943.pdf»: sin código en el nombre no hay con qué contrastar el OCR (que confunde 6/8 y 9/8
        # en estas tipografías, o pierde la línea del código en páginas inclinadas): lo lee la IA local.
        return verificar_codigo_sin_nombre(ficha, evidencia, original, origen or original, paginas, obtener_pdf, transcribir)
    if not (esperado and leido and transcribir) or canon(esperado) == canon(leido):
        return False
    try:
        with PDFIUM_LOCK:
            pil = pypdfium2.PdfDocument(obtener_pdf())[0].render(scale=200 / 72).to_pil().convert('RGB')
    except (RuntimeError, OSError, pypdfium2.PdfiumError):
        return None
    recorte = pil.crop((0, 0, pil.width, int(pil.height * .3)))
    recorte.thumbnail((1400, 1400))
    salida = io.BytesIO()
    recorte.save(salida, format='PNG')
    try:
        linea = transcribir(base64.b64encode(salida.getvalue()).decode())
    except Exception:  # IA apagada, ocupada o sin respuesta válida: se reintentará en otra apertura
        return None
    codigo = leer_encabezado(linea or '')
    if not codigo or (ficha.get('tipo') and normalizar(codigo[0]) != normalizar(ficha['tipo'])):
        return False
    if canon(codigo[1]) == canon(esperado):
        ficha['numero'] = esperado
        evidencia['numero'] = {'pagina': 1, 'linea': linea[:300], 'validacion': 'confirmado_ia', 'corregido_por_nombre': True,
                               'origen': f'El OCR leyó «{leido}»; la relectura con IA local coincide con el nombre del PDF'}
        return True
    if canon(codigo[1]) == canon(leido):
        evidencia['numero'] = {'pagina': 1, 'linea': linea[:300], 'validacion': 'confirmado_ia', 'requiere_revision': True,
                               'origen': f'El nombre del PDF dice «{esperado}», pero el documento dice «{leido}» (confirmado con IA local)'}
        return True
    return False


def _linea_codigo_con_ia(obtener_pdf, transcribir):
    """Transcripción con el modelo visual local de la parte superior (30 %) de la página 1; None si no se pudo."""
    import base64
    import pypdfium2
    try:
        with PDFIUM_LOCK:
            pil = pypdfium2.PdfDocument(obtener_pdf())[0].render(scale=200 / 72).to_pil().convert('RGB')
    except (RuntimeError, OSError, pypdfium2.PdfiumError):
        return None
    recorte = pil.crop((0, 0, pil.width, int(pil.height * .3)))
    recorte.thumbnail((1400, 1400))
    salida = io.BytesIO()
    recorte.save(salida, format='PNG')
    try:
        return transcribir(base64.b64encode(salida.getvalue()).decode()) or ''
    except Exception:  # IA apagada, ocupada o sin respuesta válida
        return None


def verificar_codigo_sin_nombre(ficha, evidencia, original, origen, paginas, obtener_pdf, transcribir):
    """PDF sin código en el nombre: la IA local lee la línea del código. Si el OCR no la encontró, la ficha se
    vuelve a armar con esa línea; si leyó otro número, vale el de la IA (marcado para mirar). None si la IA no
    respondió; False si no leyó un código; True si confirmó o corrigió."""
    linea = _linea_codigo_con_ia(obtener_pdf, transcribir)
    if linea is None:
        return None
    codigo = leer_encabezado(linea)
    if not codigo or not codigo[1] or (codigo[2] and not anio_minimo_archivo() <= codigo[2] <= date.today().year):
        return False
    tipo_ia, numero_ia, anio_ia, siglas_ia = codigo
    canon = lambda valor: re.sub(r'\D', '', str(valor or '')).lstrip('0')
    leido = ficha.get('numero')
    if not leido or not ficha.get('siglas') or (evidencia.get('tipo') or {}).get('requiere_revision'):
        # El OCR perdió el código: se relee la página con la línea transcrita por la IA delante.
        nuevas = [linea + '\n' + (paginas[0] if paginas else ''), *list(paginas)[1:]]
        nueva_ficha, nueva_evidencia = sugerir(nuevas)
        completar_desde_archivo(nueva_ficha, nueva_evidencia, original, origen, nuevas, permitir_contexto=True)
        if canon(nueva_ficha.get('numero')) != canon(numero_ia):
            return False
        ficha.clear(); ficha.update(nueva_ficha)
        evidencia.clear(); evidencia.update(nueva_evidencia)
        evidencia['numero'] = {'pagina': 1, 'linea': linea[:300], 'validacion': 'leido_ia', 'requiere_revision': True,
                               'origen': 'El OCR no leyó la línea del código; la transcribió la IA local'}
        return True
    if canon(leido) == canon(numero_ia) and (not anio_ia or ficha.get('anio') == anio_ia):
        evidencia['numero'] = {**(evidencia.get('numero') or {}), 'validacion': 'confirmado_ia',
                               'origen': 'Lectura del OCR confirmada por la IA local'}
        evidencia['numero'].pop('requiere_revision', None)
        return True
    # La IA también se equivoca a veces (1685 → «1635»): desempata una tercera lectura OCR a 300 ppp de la cabecera.
    tercera = _numero_ocr_alta_resolucion(obtener_pdf)
    if tercera and canon(tercera) == canon(leido) and canon(tercera) != canon(numero_ia):
        evidencia['numero'] = {**(evidencia.get('numero') or {}), 'validacion': 'confirmado_ocr', 'requiere_revision': True,
                               'origen': f'El OCR leyó «{leido}» dos veces; la IA local leyó «{numero_ia}». Verifica el PDF.'}
        return True
    confirmado = bool(tercera) and canon(tercera) == canon(numero_ia)
    ficha['numero'] = numero_ia
    if anio_ia and ficha.get('anio') != anio_ia:
        ficha['anio'] = anio_ia
        evidencia['anio'] = {'pagina': 1, 'linea': linea[:300], 'origen': 'Año del código leído por la IA local'}
    if siglas_ia and not ficha.get('siglas'):
        ficha['siglas'] = siglas_ia
    evidencia['numero'] = {'pagina': 1, 'linea': linea[:300], 'validacion': 'leido_ia',
                           'origen': f'El OCR leyó «{leido}»; la IA local leyó «{numero_ia}»'
                                     + (' y una segunda lectura OCR lo confirma' if confirmado else ' (sin confirmar: verifica el PDF)')}
    if not confirmado:
        evidencia['numero']['requiere_revision'] = True
    return True


def _numero_ocr_alta_resolucion(obtener_pdf):
    """Número del código leído con Tesseract en la parte superior (30 %) de la página 1 a 300 ppp; None si no se pudo."""
    import pypdfium2
    tesseract = tesseract_ejecutable()
    if not tesseract:
        return None
    try:
        with PDFIUM_LOCK:
            pil = pypdfium2.PdfDocument(obtener_pdf())[0].render(scale=300 / 72).to_pil().convert('L')
        texto = _ocr_zona(tesseract, pil.crop((0, 0, pil.width, int(pil.height * .3))), ['--psm', '6'], 30)
    except (RuntimeError, OSError, subprocess.SubprocessError, pypdfium2.PdfiumError):
        return None
    for linea in texto.splitlines():
        codigo = leer_encabezado(linea.strip())
        if codigo and codigo[1]:
            return codigo[1]
    return None


def leer_solicitud_con_ia(obtener_pdf, anio, leer):
    """Lee con el modelo visual local la parte superior (75 %) de la primera página de una solicitud."""
    import base64
    import pypdfium2
    try:
        with PDFIUM_LOCK:
            pagina = pypdfium2.PdfDocument(obtener_pdf())[0]
            pil = pagina.render(scale=200 / 72).to_pil().convert('RGB')
    except (RuntimeError, OSError, pypdfium2.PdfiumError):
        return {}, {}
    pil = pil.crop((0, 0, pil.width, int(pil.height * 0.75)))
    pil.thumbnail((1400, 1400))
    salida = io.BytesIO()
    pil.save(salida, format='PNG')
    try:
        leido = leer(base64.b64encode(salida.getvalue()).decode())
    except Exception:  # IA apagada, ocupada o sin respuesta válida: no se completa
        return {}, {}
    return validar_formulario(leido or {}, anio)


def buscar_faltantes(ficha, paginas, obtener_pdf, buscar_destinatario=True, con_ocr=True, transcribir=None, leer_formulario=None, fecha_acta=None):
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

    if leer_formulario and con_ocr and es_solicitud_de_administrado(ficha, paginas) \
            and any(not ficha.get(c) for c in ('fecha', 'remitente', 'numero')):
        # Solicitud llenada a mano: el OCR no lee la letra manuscrita; la lee el modelo visual local.
        leidos, pruebas = leer_solicitud_con_ia(obtener_pdf, anio, leer_formulario)
        if (dni := re.search(r'DNI (\d{8})$', str(leidos.get('remitente') or ''))):
            # DNI mecanografiado: vale el leído por el OCR si difiere en una cifra (la IA a veces cambia un dígito).
            for impreso in re.findall(r'(?<!\d)\d{8}(?!\d)', '\n'.join(list(paginas or [])[:1])):
                if sum(a != b for a, b in zip(impreso, dni[1])) == 1:
                    leidos['remitente'] = leidos['remitente'][:dni.start(1)] + impreso
                    break
        for campo, valor in leidos.items():
            if not ficha.get(campo) or (campo == 'asunto' and ficha.get(campo) and len(valor) > len(str(ficha[campo])) + 10):
                valores[campo], evidencia[campo] = valor, pruebas[campo]
        if valores.get('fecha') and not ficha.get('anio'):
            valores['anio'] = int(valores['fecha'][:4])
            evidencia['anio'] = {**evidencia['fecha'], 'origen': 'Año de la fecha de la solicitud'}
        if 'siglas' in pruebas and not ficha.get('siglas'):
            evidencia['siglas'] = pruebas['siglas']
    if fecha_acta and con_ocr and not ficha.get('fecha') and 'fecha' not in valores \
            and normalizar(str(ficha.get('tipo') or '')) in ('acta', 'constancia'):
        # Acta o constancia: la fecha va escrita a mano o en el cierre, tapada por las firmas.
        fecha, frase, pagina = fecha_acta_con_ia(obtener_pdf, anio, fecha_acta)
        if fecha:
            valores['fecha'] = fecha
            evidencia['fecha'] = {'pagina': pagina, 'linea': frase[:300], 'requiere_revision': True,
                                  'origen': 'Frase de lugar y fecha leída por la IA local (escrita a mano o tapada por firmas); verificar en el PDF'}
            if not ficha.get('anio'):
                valores['anio'] = int(fecha[:4])
                evidencia['anio'] = {**evidencia['fecha'], 'origen': 'Año de la fecha del documento'}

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

    if not ficha.get('fecha') and 'fecha' not in valores:
        for numero, texto in enumerate(list(paginas or [])[:2], 1):
            hallada, prueba = {'anio': anio}, {}
            fecha_cabecera(texto, hallada, prueba)
            # «…desde el 03 de enero del 2023 hasta…»: fecha citada en el texto, no la del documento.
            if aceptable(hallada.get('fecha')) and not re.search(r'\b(?:desde|hasta)\s+el\b', prueba.get('fecha', {}).get('linea') or '', re.I):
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
