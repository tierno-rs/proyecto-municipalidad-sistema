"""Reportes PDF paginados con las bibliotecas ya instaladas del sistema."""
import io
import textwrap
from pypdf import PdfWriter
from pypdf.generic import DictionaryObject, NameObject, DecodedStreamObject


def reporte_documentos(registros, anio=None, titulo="Reporte documental"):
    escritor = PdfWriter()
    font = DictionaryObject({NameObject('/Type'): NameObject('/Font'), NameObject('/Subtype'): NameObject('/Type1'), NameObject('/BaseFont'): NameObject('/Helvetica'), NameObject('/Encoding'): NameObject('/WinAnsiEncoding')})
    fuente = escritor._add_object(font)
    paginas, lineas = [], []
    for indice, fila in enumerate(registros, 1):
        nombre, tipo, numero, periodo, movimiento, asunto, *detalles = fila
        contenido = [f'{indice}. {nombre}', f'{tipo} | N. {numero} | {periodo} | {movimiento}', *[d for d in detalles if d],
                     'Asunto: ' + str(asunto or 'Sin asunto')]
        bloque = [linea for texto in contenido for linea in (textwrap.wrap(' '.join(str(texto).split()), width=100) or [''])]
        if lineas and len(bloque) < 38 and len(lineas)+len(bloque)+1 > 38:
            paginas.append(lineas); lineas=[]
        for linea in bloque:
            if len(lineas) >= 38:
                paginas.append(lineas); lineas = []
            lineas.append(linea)
        lineas.append('')
    paginas.append(lineas or ['No hay documentos aprobados para este filtro.'])

    def literal(texto):
        return str(texto).encode('cp1252', errors='replace').hex()

    for numero, filas in enumerate(paginas, 1):
        pagina = escritor.add_blank_page(width=595, height=842)
        pagina[NameObject('/Resources')] = DictionaryObject({NameObject('/Font'): DictionaryObject({NameObject('/F1'): fuente})})
        comandos = ['q 0.08 0.28 0.21 rg 35 747 525 60 re f Q', f'BT /F1 17 Tf 1 1 1 rg 48 780 Td <{literal("Archivo de Gerencia")}> Tj ET', f'BT /F1 10 Tf 1 1 1 rg 48 762 Td <{literal(titulo + " | Año: " + str(anio or "Todos") + " | " + str(len(registros)) + " documentos")}> Tj ET', 'BT /F1 9 Tf 0.12 0.2 0.16 rg 48 724 Td 16 TL']
        for linea in filas:
            comandos.append(f'<{literal(linea)}> Tj T*')
        comandos.extend(['ET', f'BT /F1 9 Tf 0.4 0.5 0.44 rg 48 40 Td <{literal(f"Página {numero} de {len(paginas)} | Municipalidad Distrital de Tamburco")}> Tj ET'])
        flujo = DecodedStreamObject(); flujo.set_data('\n'.join(comandos).encode('ascii'))
        pagina[NameObject('/Contents')] = escritor._add_object(flujo)
    escritor.add_metadata({'/Title': 'Archivo de Gerencia - Reporte documental'})
    salida = io.BytesIO(); escritor.write(salida)
    return salida.getvalue()
