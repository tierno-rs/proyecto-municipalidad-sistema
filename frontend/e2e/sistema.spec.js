import {mkdir,readFile,writeFile} from 'node:fs/promises';
import path from 'node:path';
import {test,expect} from '@playwright/test';

test('recorrido municipal completo en base aislada',async({page})=>{
  const listadosCompletos=[];
  page.on('request',r=>{const u=new URL(r.url());if(u.pathname==='/api/documentos'&&!u.search&&r.method()==='GET')listadosCompletos.push(r.url());});
  page.on('pageerror',error=>console.error('Error de interfaz:',error.message));
  await page.goto('/');
  await page.getByLabel('Correo electrónico').fill('admin@e2e.local');
  await page.locator('input[name="password"]').fill('PruebaE2E2026!');
  await page.getByRole('button',{name:'Ingresar al archivo'}).click();
  await expect(page.getByRole('heading',{name:/^Buen(os|as) (días|tardes|noches)/})).toBeVisible();
  await page.screenshot({path:'test-results/inicio-ux-desktop.png',fullPage:true});
  // Cambiar la contraseña propia: con la actual equivocada se rechaza y no cambia nada.
  await page.getByRole('button',{name:'Cambiar contraseña'}).click();
  const dialogo=page.getByRole('dialog',{name:'Cambiar contraseña'});
  await dialogo.getByLabel('Contraseña actual').fill('NoEsLaClave123');
  await dialogo.getByLabel('Nueva contraseña',{exact:true}).fill('NuevaClaveE2E2027');
  await dialogo.getByLabel('Repite la nueva contraseña').fill('NuevaClaveE2E2027');
  await dialogo.getByRole('button',{name:'Cambiar contraseña'}).click();
  await expect(dialogo.getByRole('alert')).toContainText('La contraseña actual no es correcta');
  await page.screenshot({path:'test-results/cambiar-clave.png'});
  await page.keyboard.press('Escape');
  await expect(dialogo).toBeHidden();
  await page.setViewportSize({width:390,height:844});
  await expect.poll(()=>page.evaluate(()=>document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  await page.screenshot({path:'test-results/inicio-ux-movil.png',fullPage:true});
  await page.setViewportSize({width:1280,height:800});
  await page.getByRole('button',{name:'Administración',exact:true}).click();
  await page.getByRole('button',{name:'Crear usuario',exact:true}).click();
  const form=page.locator('form.formulario-usuario');
  await form.getByLabel('Nombre completo').fill('Usuario de navegador');
  await form.getByLabel('Correo electrónico').fill('navegador@e2e.local');
  await form.getByLabel('Contraseña inicial').fill('ArchivoSeguro-2026');
  await form.getByRole('button',{name:'Mostrar contraseña'}).click();
  await expect(form.locator('input[name="clave"]')).toHaveAttribute('type','text');
  await form.getByRole('button',{name:'Ocultar contraseña'}).click();
  await form.getByRole('button',{name:'Crear cuenta'}).click();
  await expect(page.getByText('Usuario creado con los permisos seleccionados.')).toBeVisible();
  const usuario=page.getByRole('row').filter({hasText:'navegador@e2e.local'});
  page.once('dialog',d=>d.accept());
  await usuario.getByRole('button',{name:'Desactivar',exact:true}).click();
  await expect(usuario.getByText('Desactivado',{exact:true})).toBeVisible();
  await page.getByRole('button',{name:/^Carga y revisión/}).click();
  await page.screenshot({path:'test-results/carga-desktop.png',fullPage:true});
  await page.setViewportSize({width:390,height:844});
  await page.screenshot({path:'test-results/carga-mobile.png',fullPage:true});
  await page.setViewportSize({width:1280,height:720});
  let corteSimulado = false;
  await page.route('**/api/lotes/*/archivos', async route => {
    if (!corteSimulado) { corteSimulado = true; await route.abort('connectionfailed'); }
    else await route.continue();
  });
  await page.locator('input[type="file"]').first().setInputFiles(process.env.E2E_FIXTURE);
  await page.getByRole('button',{name:'Subir 1 PDF',exact:true}).click();
  await expect(page.locator('.panel-pendientes').getByRole('button',{name:'Revisar',exact:true})).toBeVisible({timeout:90000});
  page.once('dialog',d=>d.accept());
  await page.locator('.panel-pendientes').getByRole('button',{name:'Eliminar',exact:true}).click();
  await expect(page.locator('.panel-pendientes').getByRole('button',{name:'Revisar',exact:true})).toHaveCount(0);
  await page.getByRole('button',{name:'Administración',exact:true}).click();
  await page.getByRole('button',{name:'Papelera',exact:true}).click();
  const pdfRespuesta=page.waitForResponse(r=>r.url().includes('/operaciones/papelera/')&&r.url().endsWith('/pdf'));
  await page.getByRole('button',{name:'Ver PDF',exact:true}).click();
  await expect(page.getByRole('dialog',{name:'Vista previa de la papelera'})).toBeVisible();
  expect((await pdfRespuesta).status()).toBe(200);
  await page.getByRole('button',{name:'Cerrar vista previa'}).click();
  page.once('dialog',d=>d.accept());
  await page.getByRole('button',{name:'Restaurar',exact:true}).click();
  await expect(page.getByText('Documento restaurado y enviado a revisión.')).toBeVisible();
  await page.getByRole('button',{name:/^Carga y revisión/}).click();
  await page.locator('.panel-pendientes').getByRole('button',{name:'Revisar',exact:true}).click();
  const ficha=page.locator('form').filter({has:page.getByRole('heading',{name:'Ficha sugerida'})});
  await expect(ficha.getByLabel('Número',{exact:true})).toHaveValue('987',{timeout:60000});
  await ficha.getByLabel('Tipo documental',{exact:true}).selectOption('Carta');
  await ficha.getByLabel('Año',{exact:true}).fill('2026');
  await ficha.getByLabel('Siglas',{exact:true}).fill('G.M-MDT');
  await ficha.getByLabel('Fecha',{exact:true}).fill('2026-11-27');
  await ficha.getByLabel('Movimiento',{exact:true}).selectOption('Emitido');
  await ficha.getByLabel('Asunto',{exact:true}).fill('SOLICITUD DE MANTENIMIENTO DE IMPRESORAS VERIFICADA');
  await expect(page.getByText('Hay cambios sin guardar',{exact:true})).toBeVisible();
  page.once('dialog',d=>d.dismiss());
  await page.getByRole('button',{name:'Inicio',exact:true}).click();
  await expect(ficha.getByLabel('Asunto',{exact:true})).toHaveValue('SOLICITUD DE MANTENIMIENTO DE IMPRESORAS VERIFICADA');
  await ficha.getByRole('button',{name:'Aprobar ficha',exact:true}).click();
  await expect(page.getByText(/Documento archivado como/)).toBeVisible();
  await expect(page.getByRole('button',{name:/^Carga y revisión/})).toHaveAttribute('aria-current','page');
  await expect(page.locator('.espacio-carga .panel-pendientes')).toBeInViewport();
  await expect(page.locator('.espacio-carga .panel-pendientes').getByRole('button',{name:'Revisar',exact:true})).toHaveCount(0);
  await page.getByRole('button',{name:'Inicio',exact:true}).click();
  await page.locator('.busqueda-portada input[name="q"]').fill('987');
  await page.locator('.busqueda-portada select[name="anio"]').selectOption('2026');
  await page.locator('.busqueda-portada select[name="tipo"]').selectOption('Carta');
  await page.locator('.busqueda-portada').getByRole('button',{name:'Buscar',exact:true}).click();
  await expect(page.getByText('1 documento',{exact:true})).toBeVisible();
  // Corregir una ficha aprobada: el motivo de la revisión se escribe solo con lo que cambió.
  await page.locator('.registro-documento .documento-titulo').first().click();
  await page.getByRole('button',{name:'Corregir ficha',exact:true}).click();
  const correccion=page.locator('form').filter({hasText:'Corregir ficha aprobada'});
  await correccion.getByLabel('Asunto',{exact:true}).fill('SOLICITUD DE MANTENIMIENTO DE IMPRESORAS ATENDIDA');
  const motivo=correccion.getByLabel(/Motivo de la revisión/);
  await expect(motivo).toHaveValue('Corrección verificada en el PDF. Asunto: «SOLICITUD DE MANTENIMIENTO DE IMPRESORAS VERIFICADA» → «SOLICITUD DE MANTENIMIENTO DE IMPRESORAS ATENDIDA».');
  await page.screenshot({path:'test-results/motivo-automatico.png',fullPage:true});
  await correccion.getByRole('button',{name:'Guardar corrección',exact:true}).click();
  await expect(page.getByText(/Ficha corregida/)).toBeVisible();
  await page.getByRole('button',{name:'Inicio',exact:true}).click();
  await page.locator('.busqueda-portada input[name="q"]').fill('987');
  await page.locator('.busqueda-portada').getByRole('button',{name:'Buscar',exact:true}).click();
  await expect(page.getByText('1 documento',{exact:true})).toBeVisible();
  await page.locator('.panel-busqueda input[type="search"]').first().fill('');
  await page.locator('.panel-busqueda').getByRole('button',{name:'Buscar',exact:true}).click();
  await expect(page.getByText('Página 1 de 2',{exact:true})).toBeVisible();
  await page.getByRole('navigation',{name:'Páginas de resultados'}).getByRole('button',{name:'Siguiente'}).click();
  await expect(page.getByText('Página 2 de 2',{exact:true})).toBeVisible();
  await page.getByRole('button',{name:'Expedientes',exact:true}).click();
  await page.getByRole('button',{name:'Nuevo expediente',exact:true}).click();
  await page.getByLabel('Código',{exact:true}).fill('EXP-E2E-001');
  await page.getByLabel('Título',{exact:true}).fill('Mantenimiento de impresoras');
  await page.getByLabel('Responsable',{exact:true}).selectOption({label:'Administrador de prueba'});
  await page.getByLabel('Fecha límite',{exact:true}).fill('2020-01-01');
  await page.getByRole('button',{name:'Guardar expediente'}).click();
  await expect(page.getByText('Expediente creado.',{exact:true})).toBeVisible();
  await expect(page.getByText(/días vencido/)).toBeVisible();
  await page.getByRole('button',{name:'Ver expediente',exact:true}).click();
  await page.getByLabel('Agregar documento aprobado').fill('987');
  await page.getByRole('button',{name:'Buscar en archivo'}).click();
  await page.getByRole('button',{name:'Agregar al expediente'}).click();
  await expect(page.getByRole('button',{name:'Ver PDF',exact:true})).toBeVisible();
  const descarga=page.waitForEvent('download');
  await page.getByRole('link',{name:'Descargar PDF',exact:true}).click();
  expect((await descarga).suggestedFilename()).toBe('archivo-gerencia.pdf');
  await page.getByRole('button',{name:'Editar',exact:true}).click();
  await page.getByLabel('Estado',{exact:true}).selectOption('concluido');
  await page.getByLabel('Motivo de cierre',{exact:true}).fill('Mantenimiento completado y respuesta entregada al solicitante.');
  await page.getByRole('button',{name:'Guardar expediente'}).click();
  await expect(page.getByText('Expediente actualizado.',{exact:true})).toBeVisible();
  await page.getByRole('button',{name:'Ver expediente',exact:true}).click();
  await expect(page.getByText('Trámite concluido',{exact:true})).toBeVisible();
  await page.getByText(/Historial del trámite/).click();
  await expect(page.getByText('editar expediente',{exact:true})).toBeVisible();
  // Ubicación física en bloque: primero la vista previa, luego la asignación.
  const ubicacion=page.locator('.ubicacion-bloque');
  await ubicacion.getByLabel('Año de los documentos').selectOption('2026');
  await ubicacion.getByLabel('Tipo para ubicación').selectOption('Carta');
  await ubicacion.getByLabel('Desde el N°').fill('987');
  await ubicacion.getByLabel('Hasta el N°').fill('987');
  await ubicacion.getByLabel('Ubicación física',{exact:true}).fill('Estante 2, Caja 5');
  await ubicacion.getByRole('button',{name:'Ver cuántos cambian'}).click();
  await expect(ubicacion.getByText(/1 documento recibirá la ubicación/)).toBeVisible();
  await ubicacion.getByRole('button',{name:'Asignar a 1 documento'}).click();
  await expect(ubicacion.getByText('Ubicación «Estante 2, Caja 5» asignada a 1 de 1 documento.')).toBeVisible();
  await page.evaluate(()=>window.scrollTo(0,0));
  await page.screenshot({path:'test-results/expedientes-desktop.png',fullPage:true});
  await page.setViewportSize({width:390,height:844});
  await page.getByRole('button',{name:'Inicio',exact:true}).click();
  await expect(page.getByRole('heading',{name:/^Buen(os|as) (días|tardes|noches)/})).toBeVisible();
  await page.screenshot({path:'test-results/inicio-mobile.png',fullPage:true});
  expect(listadosCompletos).toEqual([]);
});

for(const rol of ['consulta','registro','revisor']){
  test('permisos reales de interfaz: '+rol,async({page})=>{
    await page.goto('/');
    await page.getByLabel('Correo electrónico').fill(rol+'@e2e.local');
    await page.locator('input[name="password"]').fill('PruebaE2E2026!');
    await page.getByRole('button',{name:'Ingresar al archivo'}).click();
    await expect(page.getByRole('heading',{name:/^Buen(os|as) (días|tardes|noches)/})).toBeVisible();
    await expect(page.getByRole('button',{name:'Administración',exact:true})).toHaveCount(0);
    expect((await page.request.get('/api/gestion/usuarios')).status()).toBe(403);
    expect((await page.request.get('/api/operaciones/papelera')).status()).toBe(403);
    // El rol consulta no puede cargar ni revisar: el menú no muestra «Carga y revisión».
    if(rol==='consulta')await expect(page.getByRole('button',{name:/^Carga y revisión/})).toHaveCount(0);
    else {
      await page.getByRole('button',{name:/^Carga y revisión/}).click();
      await expect(page.getByRole('button',{name:'Elegir PDF',exact:true})).toBeVisible();
    }
    await page.getByRole('navigation',{name:'Secciones del archivo'}).getByRole('button',{name:/^Expedientes/}).click();
    if(rol==='consulta'){
      await expect(page.getByRole('button',{name:'Nuevo expediente',exact:true})).toHaveCount(0);
      await expect(page.getByRole('link',{name:'Descargar PDF',exact:true})).toHaveCount(0);
    }else{
      await page.getByRole('button',{name:'Nuevo expediente',exact:true}).click();
      if(rol==='registro')await expect(page.getByLabel('Responsable',{exact:true})).toBeDisabled();
      else await expect(page.getByLabel('Responsable',{exact:true})).toBeEnabled();
      await page.getByRole('button',{name:'Cancelar',exact:true}).click();
    }
  });
}


test('carpeta con nueve PDF y paginación de pendientes sin pantalla en blanco',async({page})=>{
  const errores=[];
  page.on('pageerror',e=>errores.push(e.message));
  const pendientes=Array.from({length:9},(_,i)=>({id:String(i).padStart(64,'0'),estado:'pendiente',original:`INFORME-${i}.pdf`,origen:`RECIBIDOS/INFORME-${i}.pdf`,ficha:{anio:2026,tipo:'Informe',movimiento:'Recibido'},evidencia:{},avisos:[]}));
  await page.route('**/api/documentos?estado=pendiente',route=>route.fulfill({json:pendientes}));
  await page.goto('/');
  await page.getByLabel('Correo electrónico').fill('admin@e2e.local');
  await page.locator('input[name="password"]').fill('PruebaE2E2026!');
  await page.getByRole('button',{name:'Ingresar al archivo'}).click();
  await page.getByRole('button',{name:/^Carga y revisión/}).click();
  const panel=page.locator('.panel-pendientes');
  await expect(panel.getByText('9 PDF',{exact:true})).toBeVisible();
  await panel.getByRole('button',{name:'Página siguiente',exact:true}).click();
  await expect(panel.getByText('9–9 de 9 archivos',{exact:true})).toBeVisible();
  await panel.getByRole('button',{name:'Página anterior',exact:true}).click();
  const carpeta=path.resolve('test-results/carpeta-prueba/RECIBIDOS');
  await mkdir(carpeta,{recursive:true});
  const pdf=await readFile(process.env.E2E_FIXTURE);
  for(let i=0;i<9;i++)await writeFile(path.join(carpeta,`INFORME-${i}.pdf`),pdf);
  await page.locator('input[webkitdirectory]').setInputFiles(path.dirname(carpeta));
  await expect(page.getByRole('region',{name:'Carpeta lista para subir'})).toBeVisible();
  await page.getByRole('button',{name:'Subir 9 PDF',exact:true}).click();
  await expect(page.getByText(/Lote #.*recibido\. El servidor/)).toBeVisible({timeout:60000});
  await expect(page.getByRole('heading',{name:'Carga y revisión',exact:true})).toBeVisible();
  await expect(panel.getByRole('heading',{name:'Pendientes de revisión'})).toBeVisible();
  expect(errores).toEqual([]);
  await page.screenshot({path:'test-results/carpeta-nueve-sin-error.png',fullPage:true});
});


test('selección clara: no envía antes de confirmar y permite cancelar',async({page})=>{
  let envios=0;
  page.on('request',r=>{if(/\/api\/lotes$/.test(new URL(r.url()).pathname)&&r.method()==='POST')envios++;});
  await page.goto('/');
  await page.getByLabel('Correo electrónico').fill('admin@e2e.local');
  await page.locator('input[name="password"]').fill('PruebaE2E2026!');
  await page.getByRole('button',{name:'Ingresar al archivo'}).click();
  await page.getByRole('button',{name:/^Carga y revisión/}).click();
  await page.locator('input[type="file"]').first().setInputFiles([
    {name:'carta.pdf',mimeType:'application/pdf',buffer:await readFile(process.env.E2E_FIXTURE)},
    {name:'notas.txt',mimeType:'text/plain',buffer:Buffer.from('No es PDF')}
  ]);
  const seleccion=page.getByRole('region',{name:'Carpeta lista para subir'});
  await expect(seleccion.getByRole('button',{name:'Subir 1 PDF',exact:true})).toBeVisible();
  await expect(seleccion.getByText(/Se omitirán 1 archivos que no son PDF/)).toBeVisible();
  expect(envios).toBe(0);
  await seleccion.getByRole('button',{name:'Cancelar selección'}).click();
  await expect(seleccion).toHaveCount(0);
  expect(envios).toBe(0);
  await expect(page.getByRole('region',{name:'Asistente de carga y archivo'})).toHaveCount(0);
});


test('al completar una ficha incompleta se abre la siguiente de la cola',async({page})=>{
  const errores=[];
  page.on('pageerror',e=>errores.push(e.message));
  const ficha=(n,extra={})=>({id:String(n).padStart(64,'a'),estado:'aprobado',original:`CARTA-${n}.pdf`,nombre:`CARTA N° 0${n}-2024-MDT-GM.pdf`,
    carpeta:['2024','Carta','Emitidos'],paginas:[],evidencia:{},avisos:[],
    ficha:{tipo:'Carta',numero:`0${n}`,anio:2024,siglas:'MDT-GM',movimiento:'Emitido',asunto:`ASUNTO DE PRUEBA ${n}`,fecha:'2024-07-08',remitente:'Gerencia Municipal',...extra},
    faltantes:['destinatario']});
  let cola=[ficha(1),ficha(2)];
  await page.route('**/api/documentos?incompletas=true*',route=>route.fulfill({json:{items:cola,total:cola.length,pagina:1}}));
  await page.route('**/api/documentos/*/faltantes',route=>route.fulfill({json:{valores:{},evidencia:{},siguen_faltando:['destinatario']}}));
  await page.route('**/api/documentos/*/ficha',async route=>{
    const id=route.request().url().split('/documentos/')[1].split('/')[0];
    const datos=route.request().postDataJSON();
    cola=cola.filter(d=>d.id!==id);
    const doc=ficha(id===ficha(1).id?1:2,datos);
    await route.fulfill({json:{...doc,ficha:{...doc.ficha,...datos}}});
  });
  await page.goto('/');
  await page.getByLabel('Correo electrónico').fill('admin@e2e.local');
  await page.locator('input[name="password"]').fill('PruebaE2E2026!');
  await page.getByRole('button',{name:'Ingresar al archivo'}).click();
  await page.locator('.fichas-incompletas').getByRole('button',{name:/CARTA N° 01/}).click();
  const correccion=page.locator('form').filter({hasText:'Corregir ficha aprobada'});
  await expect(correccion.getByLabel('Número',{exact:true})).toHaveValue('01');
  await correccion.getByLabel('Destinatario',{exact:true}).fill('ING. PERSONA DE PRUEBA');
  await correccion.getByRole('button',{name:'Guardar corrección',exact:true}).click();
  await expect(page.getByText(/Ficha corregida: CARTA N° 01.*Continúa con la siguiente: queda 1 ficha incompleta/)).toBeVisible();
  await expect(correccion.getByLabel('Número',{exact:true})).toHaveValue('02');
  await page.screenshot({path:'test-results/siguiente-incompleta.png'});
  await correccion.getByLabel('Destinatario',{exact:true}).fill('ING. OTRA PERSONA');
  await correccion.getByRole('button',{name:'Guardar corrección',exact:true}).click();
  await expect(page.getByText(/Ficha corregida: CARTA N° 02.*No quedan fichas incompletas/)).toBeVisible();
  expect(errores).toEqual([]);
});

test('un PDF repetido se elimina como duplicado y se abre el siguiente',async({page})=>{
  const errores=[];
  page.on('pageerror',e=>errores.push(e.message));
  const cert=(n,estado='pendiente',id=String(n).padStart(64,estado==='pendiente'?'c':'d'))=>({id,estado,original:`Scan-${n}.pdf`,origen:`CERTIFICADOS/Scan-${n}.pdf`,
    nombre:`CERTIFICADO DOMICILIARIO N° 0${n}-2025.pdf`,carpeta:['2025','Certificado domiciliario','Emitidos'],paginas:['CERTIFICADO DOMICILIARIO'],evidencia:{},avisos:[],
    ficha:{tipo:'Certificado domiciliario',numero:`0${n}`,anio:2025,movimiento:'Emitido',asunto:`Certificado domiciliario de PERSONA ${n}`,fecha:'2025-11-06',remitente:'Gerencia Municipal'}});
  let pendientes=[cert(51),cert(52)];
  const archivado=cert(51,'aprobado');
  let borrado=null;
  await page.route('**/api/documentos?estado=pendiente*',route=>route.fulfill({json:pendientes}));
  await page.route('**/api/documentos?numero=*',route=>{
    const numero=new URL(route.request().url()).searchParams.get('numero');
    route.fulfill({json:{items:numero==='051'?[archivado]:[],total:numero==='051'?1:0,pagina:1}});
  });
  await page.route(/\/api\/documentos\/[0-9a-z]{64}(\/sugerir.*)?(\?.*)?$/,async route=>{
    const url=new URL(route.request().url()), id=url.pathname.split('/')[3];
    if(route.request().method()==='DELETE'){borrado={id,motivo:url.searchParams.get('motivo')};pendientes=pendientes.filter(d=>d.id!==id);return route.fulfill({json:{mensaje:'ok'}});}
    return route.fulfill({json:[...pendientes,archivado].find(d=>d.id===id)||cert(52)});
  });
  await page.goto('/');
  await page.getByLabel('Correo electrónico').fill('admin@e2e.local');
  await page.locator('input[name="password"]').fill('PruebaE2E2026!');
  await page.getByRole('button',{name:'Ingresar al archivo'}).click();
  await page.getByRole('button',{name:/^Carga y revisión/}).click();
  await page.locator('.panel-pendientes').getByRole('button',{name:'Revisar',exact:true}).first().click();
  const aviso=page.locator('.aviso-duplicado');
  await expect(aviso).toContainText('Ya existe un documento con este código.');
  page.once('dialog',d=>d.accept());
  await aviso.getByRole('button',{name:'Eliminar duplicado y pasar al siguiente'}).click();
  await expect(page.getByText(/Duplicado eliminado.*queda 1 documento por revisar/)).toBeVisible();
  expect(borrado.id).toBe(cert(51).id);
  expect(borrado.motivo).toContain('Duplicado de CERTIFICADO DOMICILIARIO N° 051-2025.pdf');
  await expect(page.getByLabel('Número',{exact:true})).toHaveValue('052');
  await expect(page.locator('.aviso-duplicado')).toHaveCount(0);
  expect(errores).toEqual([]);
});

test('perfil, notificaciones, estadísticas y recuperación de contraseña con código',async({page})=>{
  const errores=[];
  page.on('pageerror',e=>errores.push(e.message));
  await page.goto('/');
  await page.getByLabel('Correo electrónico').fill('revisor@e2e.local');
  await page.locator('input[name="password"]').fill('PruebaE2E2026!');
  await page.getByRole('button',{name:'Ingresar al archivo'}).click();
  await expect(page.getByRole('heading',{name:/^Buen(os|as) (días|tardes|noches)/})).toBeVisible();
  // Campana: avisa que falta el código de recuperación y lleva al perfil.
  await page.getByRole('button',{name:/^Notificaciones/}).click();
  const panel=page.getByRole('dialog',{name:'Notificaciones'});
  await expect(panel.getByText('Genera tu código de recuperación')).toBeVisible();
  await page.screenshot({path:'test-results/notificaciones.png'});
  await panel.getByText('Genera tu código de recuperación').click();
  await expect(page.getByRole('heading',{name:/revisor/i,level:1})).toBeVisible();
  await expect(page.getByText('Mi actividad reciente')).toBeVisible();
  await page.screenshot({path:'test-results/perfil.png',fullPage:true});
  // Generar el código desde el perfil.
  await page.getByRole('button',{name:'Generar',exact:true}).click();
  await page.getByRole('button',{name:/¿Y si olvido mi contraseña\?/}).click();
  const dialogo=page.getByRole('dialog',{name:'Código de recuperación'});
  await dialogo.getByLabel('Tu contraseña actual').fill('PruebaE2E2026!');
  await dialogo.getByRole('button',{name:'Generar código'}).click();
  const codigo=(await dialogo.getByLabel('Tu código de recuperación').textContent()).trim();
  expect(codigo).toMatch(/^[A-Z2-9]{5}(-[A-Z2-9]{5}){3}$/);
  await page.screenshot({path:'test-results/codigo-recuperacion.png'});
  await dialogo.getByRole('button',{name:'Ya lo guardé'}).click();
  // Estadísticas en Avance.
  await page.getByRole('navigation',{name:'Secciones del archivo'}).getByRole('button',{name:/^Avance/}).click();
  await expect(page.getByRole('heading',{name:'Composición del archivo'})).toBeVisible();
  await expect(page.getByRole('button',{name:'Exportar a Excel'})).toBeVisible();
  await page.screenshot({path:'test-results/estadisticas.png',fullPage:true});
  // Olvidé la contraseña: se recupera con el código y luego se vuelve a la original.
  await page.getByRole('button',{name:'Cerrar sesión'}).click();
  await page.getByRole('button',{name:'¿Olvidaste tu contraseña?'}).click();
  await page.locator('#correo-recuperar').fill('revisor@e2e.local');
  await page.locator('#codigo-recuperar').fill(codigo.toLowerCase());
  await page.locator('#nueva-recuperar').fill('RecuperadaE2E2027');
  await page.locator('#repetir-recuperar').fill('RecuperadaE2E2027');
  await page.getByRole('button',{name:'Cambiar mi contraseña'}).click();
  await expect(page.getByRole('status')).toContainText('tu contraseña fue cambiada');
  await page.screenshot({path:'test-results/recuperar-clave.png'});
  await page.getByLabel('Correo electrónico').fill('revisor@e2e.local');
  await page.locator('input[name="password"]').fill('RecuperadaE2E2027');
  await page.getByRole('button',{name:'Ingresar al archivo'}).click();
  await expect(page.getByRole('heading',{name:/^Buen(os|as) (días|tardes|noches)/})).toBeVisible();
  // La base de E2E se descarta al terminar: no hace falta volver a la contraseña inicial
  // (que además contiene «Prueba», parte del nombre de la cuenta, y hoy ya no se aceptaría).
  expect(errores).toEqual([]);
});
