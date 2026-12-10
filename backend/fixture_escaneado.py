"""Documento sintético escaneado para pruebas reales de OCR, sin datos personales."""
import io
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageFilter

# Fuentes habituales en Windows, Linux y macOS. Si no hay ninguna se usa la
# fuente escalable incluida en Pillow, de modo que las pruebas corren en cualquier equipo.
_FUENTES = {
    False: ('C:/Windows/Fonts/arial.ttf', '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf',
            '/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf',
            '/usr/share/fonts/dejavu/DejaVuSans.ttf', '/Library/Fonts/Arial.ttf',
            '/System/Library/Fonts/Supplemental/Arial.ttf'),
    True: ('C:/Windows/Fonts/arialbd.ttf', '/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf',
           '/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf',
           '/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf', '/Library/Fonts/Arial Bold.ttf',
           '/System/Library/Fonts/Supplemental/Arial Bold.ttf'),
}


def fuente(tamano, negrita=False):
    for ruta in _FUENTES[negrita]:
        if Path(ruta).is_file():
            return ImageFont.truetype(ruta, tamano)
    return ImageFont.load_default(size=tamano)


def escaneado(variante='normal'):
    imagen=Image.new('RGB',(1654,2339),'white');d=ImageDraw.Draw(imagen)
    fuente_texto=fuente(32)
    titulo=fuente(38,negrita=True)
    d.text((130,130),'MUNICIPALIDAD DISTRITAL DE TAMBURCO',font=titulo,fill='black')
    d.text((130,215),'GERENCIA MUNICIPAL',font=fuente_texto,fill='black')
    d.text((130,365),'CARTA N° 987-2026-G.M-MDT',font=titulo,fill='black')
    lineas=['Tamburco, 27 de noviembre del 2026','SEÑOR:','PERSONA DE PRUEBA','Presente.-',
            'ASUNTO: SOLICITUD DE MANTENIMIENTO DE IMPRESORAS','REF.: DOCUMENTO DE PRUEBA',
            'Por medio del presente solicito mantenimiento de impresoras.',
            'Este documento es sintético y se usa únicamente para pruebas.',
            'Atentamente,','GERENCIA MUNICIPAL']
    y=480
    for linea in lineas:d.text((130,y),linea,font=fuente_texto,fill='black');y+=85
    if variante=='borroso':imagen=imagen.filter(ImageFilter.GaussianBlur(1.2))
    if variante=='girado':imagen=imagen.rotate(3,resample=Image.Resampling.BICUBIC,fillcolor='white')
    if variante=='invertido':imagen=imagen.rotate(180)
    salida=io.BytesIO();imagen.save(salida,format='PDF',resolution=150)
    return salida.getvalue()
