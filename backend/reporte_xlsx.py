"""Hoja de Excel (.xlsx) mínima sin dependencias: encabezado en negrita, filtros y columnas con ancho útil.

Un .xlsx es un ZIP con XML (Office Open XML). Todo el texto va como cadena en línea, así que
números con ceros («0631») y códigos se conservan tal cual, y una celda que empieza con «=» no
se interpreta como fórmula.
"""
import io
import zipfile
from datetime import date, datetime
from xml.sax.saxutils import escape

TIPOS_CONTENIDO = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    '<Default Extension="xml" ContentType="application/xml"/>'
    '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
    '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
    '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
    '</Types>')
RELACIONES = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
    '</Relationships>')
RELACIONES_LIBRO = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
    '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
    '</Relationships>')
ESTILOS = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
    '<fonts count="2"><font><sz val="11"/><name val="Calibri"/></font><font><b/><sz val="11"/><color rgb="FFFFFFFF"/><name val="Calibri"/></font></fonts>'
    '<fills count="3"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill>'
    '<fill><patternFill patternType="solid"><fgColor rgb="FF1B6B4A"/></patternFill></fill></fills>'
    '<borders count="1"><border/></borders>'
    '<cellStyleXfs count="1"><xf/></cellStyleXfs>'
    '<cellXfs count="3"><xf/><xf fontId="1" fillId="2" applyFont="1" applyFill="1"/>'
    '<xf applyAlignment="1"><alignment wrapText="1" vertical="top"/></xf></cellXfs>'
    '</styleSheet>')


def _columna(indice):
    letras = ''
    indice += 1
    while indice:
        indice, resto = divmod(indice - 1, 26)
        letras = chr(65 + resto) + letras
    return letras


def _texto(valor):
    if valor is None:
        return ''
    if isinstance(valor, datetime):
        return valor.strftime('%d/%m/%Y %H:%M')
    if isinstance(valor, date):
        return valor.strftime('%d/%m/%Y')
    # Caracteres de control no permitidos en XML 1.0.
    return ''.join(c for c in str(valor) if c in '\t\n\r' or ord(c) >= 32)


def libro_xlsx(encabezados, filas, hoja='Reporte'):
    filas = [[_texto(v) for v in fila] for fila in filas]
    anchos = [min(60, max([len(str(h))] + [len(f[i]) for f in filas[:500] if i < len(f)]) + 2) for i, h in enumerate(encabezados)]
    xml = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
           '<sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/></sheetView></sheetViews>'
           '<cols>' + ''.join(f'<col min="{i+1}" max="{i+1}" width="{a}" customWidth="1"/>' for i, a in enumerate(anchos)) + '</cols><sheetData>']
    for numero, fila in enumerate([list(map(_texto, encabezados)), *filas], 1):
        estilo = 1 if numero == 1 else 2
        celdas = ''.join(f'<c r="{_columna(i)}{numero}" t="inlineStr" s="{estilo}"><is><t xml:space="preserve">{escape(v)}</t></is></c>'
                         for i, v in enumerate(fila))
        xml.append(f'<row r="{numero}">{celdas}</row>')
    ultima = f'{_columna(max(len(encabezados) - 1, 0))}{len(filas) + 1}'
    xml.append(f'</sheetData><autoFilter ref="A1:{ultima}"/></worksheet>')
    libro = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
             '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
             'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
             f'<sheets><sheet name="{escape(hoja[:31])}" sheetId="1" r:id="rId1"/></sheets>'
             f'<definedNames><definedName name="_xlnm._FilterDatabase" localSheetId="0" hidden="1">\'{escape(hoja[:31])}\'!$A$1:${ultima.rstrip("0123456789")}${len(filas) + 1}</definedName></definedNames>'
             '</workbook>')
    salida = io.BytesIO()
    with zipfile.ZipFile(salida, 'w', zipfile.ZIP_DEFLATED) as z:
        z.writestr('[Content_Types].xml', TIPOS_CONTENIDO)
        z.writestr('_rels/.rels', RELACIONES)
        z.writestr('xl/workbook.xml', libro)
        z.writestr('xl/_rels/workbook.xml.rels', RELACIONES_LIBRO)
        z.writestr('xl/styles.xml', ESTILOS)
        z.writestr('xl/worksheets/sheet1.xml', ''.join(xml))
    return salida.getvalue()
