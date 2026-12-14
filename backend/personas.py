"""Nombres y cargos de los funcionarios que más se repiten en los documentos de la Gerencia.

El OCR suele mezclar el nombre con el sello «RECIBIDO» que se estampa encima
(«CPE. ZARAIN VILA BALLON Feciaia A: EN · JEFE DE LA UNIDAD DE LOGÍSTICA DE LA MOT.»).
Cuando una parte del remitente o destinatario se parece lo suficiente a un nombre o cargo
conocido, se reemplaza por su forma correcta y se descarta lo que quedó del sello.
Lo que no se reconoce se deja como está: nunca se inventa un nombre.
"""
import difflib
import functools
import re
import unicodedata

# (nombre, título habitual o '' si no se conoce con seguridad)
FUNCIONARIOS = (
    ('ZARAIN VILA BALLON', 'CPC.'),
    ('ROGER ARCOS BAUTISTA', ''),
    ('EVELIA MORA SIERRA', 'CPC.'),
    ('WILBERT KEVIN CHÁVEZ SAAVEDRA', ''),
    ('Fidencio Choque Durand', 'CPCC.'),
    ('LIBIA ALLCCA HUAMANI', 'ING.'),
    ('JERICO MADERA DORADO', 'CPC.'),
    ('DENIS GIOVANNI LICLA FLORES', 'ABOG.'),
    ('MARCO ANTONIO OSCCO ALDAZAVAL', 'ING.'),
    ('MARCOS ELOY SUAREZ VALDIVIA', 'ABOG.'),
    ('JULIO DUEÑAS DURAND', 'ING.'),
    ('CRISTHIAN QUINTANILLA TAYPE', 'ING.'),
    ('HAILY LISBETH PEÑA BAUTISTA', 'ING.'),
    # Regidores y responsables que reciben las cartas múltiples.
    ('NATALY HUARACA VILLARROEL', 'LIC.'),
    ('YULI GARCÍA CAMACHO', 'SRA.'),
    ('MARICRUZ SAAVEDRA PEREIRA', 'SRA.'),
    ('OSCAR JUVENAL GONZALES VIDAL', 'ING.'),
    ('MIYASHIRO JUAN CARLOS ORTIZ ALTAMIRANO', ''),
    ('EDWIN ANDRADE CHOQUENAYRA', 'ING.'),
    # Regidor 3: el OCR lee «GODO» como «6000», «8000» o «E000».
    ('GODO FREDO RAMOS PALOMINO', 'TEC.'),
    # Gestión 2023-2026: alcalde y jefes que firman los informes de los primeros 100 días.
    ('RAÚL SILVA CAMPOS', 'PROF.'),
    ('MICHAEL VALVERDE ROJAS', 'CAP.'),
    ('RICARDO HEINRICH PINTO YUPANQUI', 'ING.'),
    ('MIGUEL ÁNGEL CUSI PEDRAZA', 'ING.'),
    ('MARLENY NÚÑEZ CORRALES', 'ING.'),
    ('MARÍA ASUNTA ZANABRIA BACA', 'ABOG.'),
    ('LIGIA PATRICIA CHÁVEZ CÁRDENAS', 'ABOG.'),
    ('WALDIR MAMANI VILLENA', 'ING.'),
    ('YANETH FERRO PANIAGUA', 'LIC. ADM.'),
    ('LUIS RAYME PAREJA', ''),
    ('PABLO ORIHUELA RAMOS', 'ABOG.'),
    ('CIRO ALBERTO OLIVERA MORALES', 'SS PNP(R)'),
    ('ALEXANDER CABALLERO RAMÍREZ', 'ING.'),
    ('HECTOR HUGO GUTIERREZ PUMA', 'ING.'),
    ('JORGE ANIVAL TORRES GALLO', 'ING.'),
    ('CRISTIAN MOISÉS CHANI SEQUEIROS', 'ABOG.'),
    ('CARLOS ERNESTO SILVERA PASTOR', 'LIC.'),
    ('EDISON RAMOS CARTOLIN', 'ING.'),
)
# Número de cada regidor (concejo 2023-2026), comprobado en las cartas múltiples. El OCR confunde
# «REGIDOR 5» con «REGIDOR 3»: si se leyó un número, vale el del directorio.
REGIDORES = {
    'WILBERT KEVIN CHÁVEZ SAAVEDRA': 1,
    'NATALY HUARACA VILLARROEL': 2,
    'GODO FREDO RAMOS PALOMINO': 3,
    'YULI GARCÍA CAMACHO': 4,
    'MARICRUZ SAAVEDRA PEREIRA': 5,
}
CARGOS = (
    'JEFE DE LA UNIDAD DE LOGÍSTICA Y BIENES PATRIMONIALES DE LA MDT.',
    'JEFE DE LA UNIDAD DE LOGÍSTICA DE LA MDT.',
    'DIRECTORA DE PLANIFICACIÓN Y PRESUPUESTO.',
    'JEFE DE LA DIRECCIÓN DE PLANEAMIENTO Y PRESUPUESTO',
    'REGIDOR 1 DE LA MUNICIPALIDAD DISTRITAL DE TAMBURCO',
    'REGIDOR 2 DE LA MUNICIPALIDAD DISTRITAL DE TAMBURCO',
    'REGIDOR 3 DE LA MUNICIPALIDAD DISTRITAL DE TAMBURCO',
    'REGIDOR 4 DE LA MUNICIPALIDAD DISTRITAL DE TAMBURCO',
    'REGIDOR 5 DE LA MUNICIPALIDAD DISTRITAL DE TAMBURCO',
    # Sin número: algunos documentos no lo indican y no se debe inventar uno.
    'REGIDOR DE LA MUNICIPALIDAD DISTRITAL DE TAMBURCO',
    'RESPONSABLE DE LA UNIDAD FORMULADORA',
    'RESPONSABLE DE LA UNIDAD SEGURIDAD CIUDADANA',
    'RESPONSABLE DE IMAGEN INSTITUCIONAL.',
    'RESPONSABLE DE LA OFICINA DE INFORMATICA',
    'JEFE DE LA UNIDAD DE CONTABILIDAD',
    'RESPONSABLE DE LA OFICINA DE PROGRAMACIÓN MULTIANUAL DE INVERSIONES',
    'JEFE DE LA OFICINA DE GESTIÓN DE RIESGOS Y DEFENSA CIVIL',
    'JEFE DE LA UNIDAD DE CATASTRO',
    'ASESOR LEGAL EXTERNO',
    'RESPONSABLE DE ARCHIVO CENTRAL.',
    'ALCALDE DE LA MUNICIPALIDAD DISTRITAL DE TAMBURCO',
    'GERENTE MUNICIPAL',
    'SUB GERENTE DE OBRAS, DESARROLLO URBANO Y RURAL',
    'SUB GERENTE DE RECURSOS NATURALES Y GESTIÓN AMBIENTAL',
    'SUB GERENTE DE DESARROLLO ECONÓMICO, SOCIAL Y CULTURAL',
    'JEFE DE LA OFICINA DE DEFENSA CIVIL',
    'JEFE DE LA UNIDAD DE RECURSOS HUMANOS',
    'RESIDENTE DE OBRA',
    'SUPERVISOR DE OBRA',
)
# Títulos que se conservan tal como se leyeron; cualquier otra cosa antes del nombre es ruido del OCR.
TITULOS = {'CPC.': 'CPC.', 'CPCC.': 'CPCC.', 'LIC.': 'LIC.', 'LIC. ADM.': 'LIC. ADM.',
           'LIE. ADM.': 'LIC. ADM.', 'LIG. ADM.': 'LIC. ADM.', 'LIC, ADM.': 'LIC. ADM.', 'LIC. ADM,': 'LIC. ADM.',
           'ING.': 'ING.', 'ING,': 'ING.', 'ABOG.': 'ABOG.', 'ECON.': 'ECON.', 'SR.': 'SR.', 'SRA.': 'SRA.', 'SRTA.': 'SRTA.',
           'TEC.': 'TEC.', 'TEC. ENF.': 'TEC. ENF.', 'PROF.': 'PROF.', 'CAP.': 'CAP.', 'ABG.': 'ABOG.',
           'SS PNP(R)': 'SS PNP(R)', 'BACH.': 'BACH.'}


def _plano(texto):
    texto = unicodedata.normalize('NFKD', texto.upper()).encode('ascii', 'ignore').decode()
    return re.sub(r'[^A-Z0-9 ]', ' ', texto)


def _palabras(texto):
    return _plano(texto).split()


def _buscar(parte, objetivo, minimo):
    """Ventana de palabras de `parte` más parecida a `objetivo`: (parecido, inicio, fin) en palabras."""
    palabras, meta = parte.split(), ' '.join(_palabras(objetivo))
    n, mejor = len(meta.split()), (0, 0, 0)
    for largo in {max(1, n - 1), n, n + 1}:
        for inicio in range(0, max(1, len(palabras) - largo + 1)):
            ventana = ' '.join(_palabras(' '.join(palabras[inicio:inicio + largo])))
            comparador = difflib.SequenceMatcher(None, ventana, meta)
            # Cotas rápidas antes del cálculo exacto: descartan casi todas las ventanas sin calcular ratio().
            if comparador.real_quick_ratio() < max(minimo, mejor[0]) or comparador.quick_ratio() < max(minimo, mejor[0]):
                continue
            parecido = comparador.ratio()
            if parecido > mejor[0]:
                mejor = (parecido, inicio, inicio + largo)
    return mejor if mejor[0] >= minimo else None


def _titulo(antes, habitual):
    plano = re.sub(r'[\s.,]', '', antes.upper())
    for leido, correcto in sorted(TITULOS.items(), key=lambda t: -len(t[0])):
        if plano.endswith(re.sub(r'[\s.,]', '', leido)):
            return correcto
    return habitual


@functools.lru_cache(maxsize=8192)
def normalizar_persona(valor):
    """«EPC. ZARAIN VILA BALON Fecha · JEFE DE LA UNIDAD DE LOGÍSTICA DE LA MOT.» →
    «CPC. ZARAIN VILA BALLON · JEFE DE LA UNIDAD DE LOGÍSTICA DE LA MDT.»"""
    valor = str(valor or '').strip()
    if not valor:
        return valor
    partes = [p.strip() for p in valor.split(' · ') if p.strip()]
    # Letras del cargo mal leídas: «dete de la Unidad» (Jefe), «JEFE DELLA DIRECCIÓN» (DE LA).
    partes = [re.sub(r'(?i)\bJEFE\s?DE\s?LA(?=\s)', lambda m: 'JEFE DE LA' if m[0].isupper() else 'Jefe de la', p) for p in partes]
    partes = [re.sub(r'(?i)\bDE?LA\b(?=\s+(?:UNIDAD|DIRECCI|OFICINA|SUB|GERENCIA))', lambda m: 'DE LA' if m[0].isupper() else 'de la', p) for p in partes]
    partes = [re.sub(r'(?i)\bDELLA\b', lambda m: 'DE LA' if m[0].isupper() else 'de la',
                     re.sub(r'^[dDJj][eE][tT][eE]\b', lambda m: 'JEFE' if m[0].isupper() else 'Jefe', p)) for p in partes]
    nombre, cargo, persona = None, None, None
    for parte in partes:
        if nombre is None:
            for conocido, habitual in FUNCIONARIOS:
                if (hallado := _buscar(parte, conocido, .82)):
                    palabras = parte.split()
                    nombre = (_titulo(' '.join(palabras[:hallado[1]]), habitual) + ' ' + conocido).strip()
                    persona = conocido
                    break
        if cargo is None:
            # El cargo va al inicio de su parte; lo que sigue es el sello. Vale el más parecido:
            # «REGIDOR 2 …» se parece mucho a «REGIDOR 1 …», pero más a sí mismo.
            hallados = [(h[0], conocido) for conocido in CARGOS
                        if (h := _buscar(parte, conocido, .86)) and h[1] <= 1]
            if hallados:
                cargo = max(hallados, key=lambda par: par[0])[1]
            elif re.match(r'(?:JEFE|DIRECTOR|SUB\s*GERENTE|GERENTE)\b', _plano(parte)):
                # «JEFE DE LA DIRECCIÓN DE PLANEAN Y», «… PLANEAMIENTO PLACAS VU»: el inicio del cargo se leyó bien y
                # el final se perdió en el sello. Vale el cargo conocido cuyo inicio (30 letras) coincide.
                plano = _plano(parte)
                parecidos = [(difflib.SequenceMatcher(None, plano[:30], _plano(c)[:30]).ratio(), c) for c in CARGOS]
                mejor = max(parecidos, default=(0, None))
                if mejor[0] >= .93 and sum(1 for r, _ in parecidos if r >= mejor[0] - .01) == 1:
                    cargo = mejor[1]
    if nombre is None and (re.match(r'CPCC\b', _plano(valor)) and re.search(r'IDEN|CHOQ|DURAN', _plano(valor))
                           or re.match(r'C ?P ?C', _plano(valor)) and re.search(r'IDENC', _plano(valor)) and re.search(r'\bCHO', _plano(valor))):
        # La firma del Gerente Municipal suele leerse a medias («CPCC. Fidencio Choqu», «CPCC. Eidenclo …»):
        # es el único CPCC. que firma estos documentos.
        nombre = 'CPCC. Fidencio Choque Durand'
    if nombre is None:
        return ' · '.join(partes)
    if cargo is None:
        # Un cargo que no está en la lista se conserva si se leyó limpio («JEFE DE DEFENSA CIVIL…»).
        for parte in partes[1:]:
            if re.match(r'^(?:JEFE|DIRECTOR|RESPONSABLE|REGIDOR|GERENTE|PRESIDENTE|SECRETARI|ASESOR|CONSULTOR|'
                        r'REPRESENTANTE|PROYECTISTA|SUB\s*GERENTE)', parte) \
                    and all(re.fullmatch(r'[A-ZÁÉÍÓÚÑ0-9().,:/–—-]+', p) for p in parte.split()):
                cargo = parte
                break
    if cargo and persona in REGIDORES and re.match(r'REGIDOR \d', cargo):
        cargo = f'REGIDOR {REGIDORES[persona]} DE LA MUNICIPALIDAD DISTRITAL DE TAMBURCO'
    return nombre + (' · ' + cargo if cargo else '')


def normalizar_personas(valor):
    """Varios destinatarios separados por «; » (cartas múltiples): se normaliza cada uno por separado."""
    partes = [p.strip() for p in str(valor or '').split('; ') if p.strip()]
    return '; '.join(normalizar_persona(p) for p in partes) if len(partes) > 1 else normalizar_persona(valor)


def personas_conocidas(valor):
    """True si cada persona («nombre · cargo», separadas por «; ») es un funcionario del directorio y su
    cargo, si lo tiene, también está en él. Sirve para aceptar solo lecturas OCR dudosas que el
    directorio confirma («NAT AND ARACA VILLARROEL · REGIDOR DEA MLNICIFALIDAD» no pasa)."""
    plano = lambda texto: ' '.join(_plano(texto).split())
    nombres = {plano(n) for n, _ in FUNCIONARIOS}
    cargos = {plano(c) for c in CARGOS}
    partes = [p for p in str(valor or '').split('; ') if p.strip()]
    for parte in partes:
        nombre, _, cargo = parte.partition(' · ')
        if not any(plano(nombre).endswith(n) for n in nombres) or (cargo and plano(cargo) not in cargos):
            return False
    return bool(partes)
