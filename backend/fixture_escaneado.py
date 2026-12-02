"""Documento sintético escaneado para pruebas reales de OCR, sin datos personales."""
import io
from PIL import Image, ImageDraw, ImageFont, ImageFilter


def escaneado(variante='normal'):
    imagen=Image.new('RGB',(1654,2339),'white');d=ImageDraw.Draw(imagen)
    fuente=ImageFont.truetype('C:/Windows/Fonts/arial.ttf',32)
    titulo=ImageFont.truetype('C:/Windows/Fonts/arialbd.ttf',38)
    d.text((130,130),'MUNICIPALIDAD DISTRITAL DE TAMBURCO',font=titulo,fill='black')
    d.text((130,215),'GERENCIA MUNICIPAL',font=fuente,fill='black')
    d.text((130,365),'CARTA N° 987-2026-G.M-MDT',font=titulo,fill='black')
    lineas=['Tamburco, 27 de noviembre del 2026','SEÑOR:','PERSONA DE PRUEBA','Presente.-',
            'ASUNTO: SOLICITUD DE MANTENIMIENTO DE IMPRESORAS','REF.: DOCUMENTO DE PRUEBA',
            'Por medio del presente solicito mantenimiento de impresoras.',
            'Este documento es sintético y se usa únicamente para pruebas.',
            'Atentamente,','GERENCIA MUNICIPAL']
    y=480
    for linea in lineas:d.text((130,y),linea,font=fuente,fill='black');y+=85
    if variante=='borroso':imagen=imagen.filter(ImageFilter.GaussianBlur(1.2))
    if variante=='girado':imagen=imagen.rotate(3,resample=Image.Resampling.BICUBIC,fillcolor='white')
    salida=io.BytesIO();imagen.save(salida,format='PDF',resolution=150)
    return salida.getvalue()
