import { plural } from './texto';
import React, { useEffect, useRef, useState } from 'react';

const etiquetas={titulo:'Título del documento',tipo:'Tipo documental',numero:'Número',anio:'Año',siglas:'Siglas',fecha:'Fecha',asunto:'Asunto',remitente:'Remitente',destinatario:'Destinatario',movimiento:'Movimiento'};
const enviar=datos=>({method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(datos)});

function Estrella(){return <svg width="22" height="22" viewBox="0 0 24 24" fill="none" aria-hidden="true"><path d="m12 3 2.4 6.6L21 12l-6.6 2.4L12 21l-2.4-6.6L3 12l6.6-2.4L12 3Z" stroke="currentColor" strokeWidth="1.7"/><path d="m20 2 .6 1.4L22 4l-1.4.6L20 6l-.6-1.4L18 4l1.4-.6L20 2Z" fill="currentColor"/></svg>;}

function Cita({item,alFuente}){return <div className="ia-cita"><span>“{item.cita}”</span><button type="button" onClick={()=>alFuente?.(item.pagina,item.documento_id)}>Ver página {item.pagina} <span aria-hidden="true">↗</span></button></div>;}

function Respuesta({datos,alFuente}){return <div className="ia-respuesta">{datos?.afirmaciones?.map((a,i)=><article key={i}><p>{a.texto}</p>{a.nombre && <small>{a.nombre}</small>}<Cita item={a} alFuente={alFuente}/></article>)}{datos?.mensaje && <p className="vacio">{datos.mensaje}</p>}</div>;}

// Comparación sin mayúsculas, tildes ni espacios: «Remitir Certificación…» = «REMITIR CERTIFICACIÓN…».
const comparable=v=>String(v??'').normalize('NFD').replace(/[̀-ͯ]/g,'').toLowerCase().replace(/[^a-z0-9]/g,'');
function igualAFicha(c,documento){
  if(c.campo==='titulo')return comparable(c.valor)===comparable(String(documento.nombre||'').replace(/\.pdf$/i,''));
  const actual=documento.ficha?.[c.campo];
  return actual!=null && actual!=='' && comparable(actual)===comparable(c.valor);
}
const mostrar=(campo,valor)=>campo==='fecha' && /^\d{4}-\d{2}-\d{2}$/.test(String(valor)) ? String(valor).split('-').reverse().join('/') : String(valor);
// Sugerencias que son texto del membrete o lectura dañada: no aportan y confunden.
function ilegible(c){
  const v=String(c.valor||'');
  if(/a[ñn]o del bicentenario|conmemoraci[oó]n|heroicas batallas|gesti[oó]n\s+20\d\d\s*-\s*20\d\d/i.test(v))return true;
  if(c.campo!=='asunto' && c.campo!=='titulo' && v.length>140)return true;
  const palabras=v.split(/\s+/).filter(Boolean);
  const raras=palabras.filter(p=>/^[a-zà-ÿ]{1,2}$/i.test(p) && !/^(de|la|el|y|e|o|a|en|al|lo|n°|del|su|se)$/i.test(p)).length;
  return palabras.length>=6 && raras/palabras.length>.3;
}

export function PanelIA({api,documento,puedeAplicar,alAplicar,alFuente}){
  const [estado,setEstado]=useState({estado:'cargando'});
  const [servicio,setServicio]=useState(null);
  const [tab,setTab]=useState('datos');
  const [seleccion,setSeleccion]=useState([]);
  const [confirmado,setConfirmado]=useState(false);
  const [pregunta,setPregunta]=useState('');
  const [respuesta,setRespuesta]=useState(null);
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState('');
  const [aviso,setAviso]=useState('');
  const [mostrarTodos,setMostrarTodos]=useState(false);
  const estadoPrevio=useRef('');
  useEffect(()=>{
    let activa=true;
    async function leer(){try{const r=await api('/ia/documentos/'+documento.id);if(!activa)return;setEstado(r);if(r.id!==estadoPrevio.current && r.estado==='completado'){estadoPrevio.current=r.id;setSeleccion(r.resultado.campos.filter(c=>c.verificacion==='literal' && !ilegible(c) && !igualAFicha(c,documento) && (c.campo!=='titulo'||!documento.nombre_personalizado)).map(c=>c.campo));setConfirmado(false);}}catch(e){if(activa)setError(e.message);}}
    leer();api('/ia/estado').then(r=>{if(activa)setServicio(r);}).catch(e=>{if(activa)setError(e.message);});
    const timer=setInterval(leer,3500);return()=>{activa=false;clearInterval(timer);};
  },[documento.id]);
  async function analizar(){setBusy(true);setError('');setAviso('');try{await api('/ia/documentos/'+documento.id,{method:'POST'});setEstado(await api('/ia/documentos/'+documento.id));setServicio(await api('/ia/estado'));}catch(e){setError(e.message);}finally{setBusy(false);}}
  async function preguntar(e){e.preventDefault();setBusy(true);setError('');setRespuesta(null);try{setRespuesta(await api('/ia/documentos/'+documento.id+'/preguntar',enviar({pregunta})));}catch(e){setError(e.message);}finally{setBusy(false);}}
  function aplicar(){
    const campos=estado.resultado.campos.filter(c=>seleccion.includes(c.campo)&&!ilegible(c)&&!igualAFicha(c,documento));const ficha={};let nombre;
    for(const c of campos){
      if(c.campo==='titulo'){nombre=c.valor.replace(/[<>:"/\\|\x00-\x1f\x7f]/g,'-').replace(/[?*]/g,'').replace(/[ .-]+$/,'').slice(0,236)+'.pdf';}
      else ficha[c.campo]=c.campo==='anio'?Number(c.valor):c.valor;
    }
    alAplicar?.(ficha,nombre);setAviso('Sugerencias aplicadas al formulario. Revisa la ficha antes de guardar.');
  }
  const enCurso=['pendiente','procesando'].includes(estado.estado);
  const datos=estado.resultado;
  const legibles=(datos?.campos||[]).filter(c=>!ilegible(c));
  const descartadas=(datos?.campos?.length||0)-legibles.length;
  const iguales=legibles.filter(c=>igualAFicha(c,documento));
  const cambios=legibles.filter(c=>!igualAFicha(c,documento));
  const interpretaciones=cambios.some(c=>seleccion.includes(c.campo)&&c.verificacion!=='literal');
  return <section className="ia-panel" aria-label="Inteligencia artificial del documento">
    <header className="ia-cabecera ia-compacta"><span className="ia-emblema"><Estrella/></span><h3>Segunda lectura con IA</h3><span className={'ia-disponible '+(servicio?.disponible?'lista':'')}>{servicio?.disponible?'Local · disponible':servicio?.habilitada===false?'IA desactivada':'IA local · no disponible'}</span></header>
    <div className="ia-contenido">
      {!servicio?.disponible && servicio && <p className="ia-nota">{servicio.mensaje} El reconocimiento OCR sigue disponible.</p>}
      <div className="ia-barra"><div className="ia-tabs" role="group" aria-label="Herramientas de IA">{[['datos','Sugerencias'],['resumen','Resumen'],['preguntar','Preguntar']].map(([k,v])=><button type="button" key={k} aria-pressed={tab===k} onClick={()=>setTab(k)}>{v}</button>)}</div><button type="button" className="ia-boton" disabled={busy||enCurso||!servicio?.disponible} onClick={analizar}><Estrella/>{enCurso?'Analizando…':datos?'Analizar de nuevo':'Analizar documento'}</button></div>
      {error && <p className="error" role="alert">{error}</p>}{estado.error && <p className="error" role="alert">{estado.error}</p>}
      {enCurso && <div className="ia-leyendo" role="status"><span className="ia-orbita"/><div><strong>{estado.estado==='pendiente'?'Tu documento está en cola':'La IA está leyendo el documento'}</strong><p>Puedes continuar trabajando. El resultado quedará guardado.</p></div></div>}
      {estado.desactualizado && datos && <p className="ia-nota">La ficha cambió después de este análisis. Compara las sugerencias o analiza de nuevo.</p>}
      {tab==='datos' && datos && <>
        {/* Solo se muestran los datos que cambiarían la ficha; los iguales se resumen en una línea. */}
        {!cambios.length && <p className="ia-todo-ok"><span aria-hidden="true">✓</span> La IA coincide con la ficha{iguales.length ? ` en ${plural(iguales.length, 'dato')}` : ''}. No hay nada que cambiar.</p>}
        {cambios.length>0 && <>
          <p className="ia-resumen-linea"><strong>{plural(cambios.length, 'dato')} distinto{cambios.length===1?'':'s'} de la ficha</strong>{iguales.length>0 && <span> · {plural(iguales.length, 'coincide', 'coinciden')} ✓</span>}</p>
          <ul className="ia-lista">{(mostrarTodos?cambios:cambios.slice(0,5)).map(c=>{const actual=documento.ficha?.[c.campo]; const marcado=seleccion.includes(c.campo); return <li key={c.campo} className={marcado?'seleccionado':''}>
            <label className="ia-fila">
              {puedeAplicar && <input type="checkbox" checked={marcado} onChange={e=>setSeleccion(s=>e.target.checked?[...s,c.campo]:s.filter(x=>x!==c.campo))}/>}
              <span className="ia-campo">{etiquetas[c.campo]}</span>
              <span className="ia-cambio">{actual ? <del title="Valor actual en la ficha">{mostrar(c.campo,actual)}</del> : <em>vacío</em>}<span aria-hidden="true" className="ia-flecha">→</span><ins>{mostrar(c.campo,c.valor)}</ins></span>
              <span className={'ia-verificacion '+c.verificacion} title={c.verificacion==='literal'?'El valor aparece tal cual en el documento':'La IA lo dedujo: compruébalo en el PDF'}>{c.verificacion==='literal'?'Literal':'Revisar'}</span>
            </label>
            <button type="button" className="ia-fuente" onClick={()=>alFuente?.(c.pagina,c.documento_id)} title={'“'+c.cita+'”'}>pág. {c.pagina}</button>
          </li>;})}</ul>
          {cambios.length>5 && <button type="button" className="ia-mostrar" onClick={()=>setMostrarTodos(!mostrarTodos)}>{mostrarTodos?'Mostrar menos':`Ver ${cambios.length-5} más`}</button>}
          {puedeAplicar && <div className="ia-aplicar">{interpretaciones && <label className="check-linea"><input type="checkbox" checked={confirmado} onChange={e=>setConfirmado(e.target.checked)}/>Revisé en el PDF los datos marcados como «Revisar».</label>}<button type="button" className="ia-boton" disabled={!seleccion.length||(interpretaciones&&!confirmado)} onClick={aplicar}>Aplicar {plural(seleccion.length, 'cambio')} <span aria-hidden="true">→</span></button><small>Se copian al formulario; nada se guarda hasta que apruebes.</small></div>}
        </>}
        {descartadas>0 && <p className="ia-descartadas">{plural(descartadas, 'sugerencia ilegible ocultada', 'sugerencias ilegibles ocultadas')} (texto del membrete u OCR dañado).</p>}
      </>}
      {tab==='resumen' && datos && <div className="ia-resumen"><div className="ia-intro"><strong>Lo que contiene el documento</strong><span>Resumen generado por IA · verifica las fuentes.</span></div>{datos.resumen.map((r,i)=><article key={i}><span className="ia-numero">{i+1}</span><div><p>{r.texto}</p><Cita item={r} alFuente={alFuente}/></div></article>)}{!datos.resumen.length && <p className="vacio">No se obtuvo un resumen respaldado por citas.</p>}{datos.observaciones.length>0 && <details><summary>Observaciones del análisis</summary><ul>{datos.observaciones.map((o,i)=><li key={i}>{o}</li>)}</ul></details>}</div>}
      {tab==='preguntar' && <div className="ia-preguntas"><p>Pregunta sobre las primeras páginas de este documento.</p><div className="ia-ejemplos">{['¿Cuál es el propósito del documento?','¿Qué se solicita y a quién?'].map(p=><button type="button" key={p} onClick={()=>setPregunta(p)}>{p}</button>)}</div><form onSubmit={preguntar}><label className="solo-lectores" htmlFor={'ia-pregunta-'+documento.id}>Tu pregunta</label><textarea id={'ia-pregunta-'+documento.id} value={pregunta} onChange={e=>setPregunta(e.target.value)} minLength={5} maxLength={700} placeholder="Escribe tu pregunta sobre este documento…" required rows={2}/><button className="ia-boton" disabled={busy||!servicio?.disponible}>{busy?'Consultando las fuentes…':'Preguntar a la IA'}</button></form><Respuesta datos={respuesta} alFuente={alFuente}/></div>}
      {!datos && !enCurso && tab!=='preguntar' && <div className="ia-vacio"><Estrella/><strong>Convierte el escaneo en información útil</strong><p>Obtén propuestas de título, datos de la ficha y un resumen. Siempre podrás comprobar de dónde salió cada dato.</p></div>}
      {aviso && <p className="destino" role="status">{aviso}</p>}
    </div><footer className="ia-pie"><span>Local: tus archivos no salen de este equipo</span>{datos && <span>Leyó {datos.paginas_analizadas.length === 1 ? 'la página ' : 'las páginas '}{datos.paginas_analizadas.join(', ')}</span>}</footer>
  </section>;
}

const PASOS_IA=[
  ['edit_note','Escribe tu pregunta','Con tus propias palabras, como se lo preguntarías a un compañero.'],
  ['manage_search','La IA busca en el archivo','Lee los documentos aprobados que mejor coinciden con tu pregunta.'],
  ['task_alt','Comprueba la fuente','Cada respuesta indica de qué documento y página salió. Ábrela para confirmarla.'],
];
const EJEMPLOS_IA=['¿Qué documentos solicitan certificación presupuestal?','¿Quién pidió el mantenimiento de equipos en 2024?','¿Qué memorandos tratan sobre contratación de personal?'];

export function AsistenteArchivo({api,alAbrir}){
  const [pregunta,setPregunta]=useState('');const [enviada,setEnviada]=useState('');const [respuesta,setRespuesta]=useState(null);const [estado,setEstado]=useState(null);const [busy,setBusy]=useState(false);const [error,setError]=useState('');
  const campo=useRef(null);
  useEffect(()=>{api('/ia/estado').then(setEstado).catch(e=>setError(e.message));},[]);
  async function consultar(e){e.preventDefault();setBusy(true);setError('');setRespuesta(null);setEnviada(pregunta);try{setRespuesta(await api('/ia/preguntar',enviar({pregunta})));}catch(e){setError(e.message);}finally{setBusy(false);}}
  const lista=estado?.disponible;
  return <div className="ia-archivo"><div className="ia-hero"><span className="ia-emblema"><Estrella/></span><span className="ia-eyebrow">ASISTENTE DEL ARCHIVO</span><h1>Pregunta y encuentra<br/>sin saber el número.</h1><p>Úsalo cuando no recuerdas el número ni el nombre exacto de un documento. Escribe lo que buscas y el asistente te responde con los documentos donde aparece, citando la página.</p><span className={'ia-disponible '+(lista?'lista':'')} role="status">{!estado ? 'Comprobando el asistente…' : lista ? 'Asistente disponible' : estado.habilitada === false ? 'Asistente apagado' : 'Asistente no disponible'}</span></div>
    {estado && !lista && <div className="ia-apagada panel" role="status"><span className="material-symbols-outlined" aria-hidden="true">power_off</span><div><strong>{estado.habilitada === false ? 'El asistente está apagado en este sistema' : 'El asistente no responde en este momento'}</strong><p>{estado.habilitada === false ? 'No es un error: el administrador decidió no activarlo.' : estado.mensaje}</p><p>Puedes seguir buscando con normalidad desde <strong>Inicio › Buscar</strong>, por número, persona, asunto, fecha o mes.</p></div></div>}
    <ol className="ia-pasos" aria-label="Cómo funciona">{PASOS_IA.map(([icono,titulo,texto],n)=><li key={titulo}><span className="material-symbols-outlined" aria-hidden="true">{icono}</span><div><strong>{n+1}. {titulo}</strong><p>{texto}</p></div></li>)}</ol>
    <section className="ia-consulta panel"><form onSubmit={consultar}><label htmlFor="pregunta-archivo">¿Qué necesitas encontrar?</label><textarea ref={campo} id="pregunta-archivo" value={pregunta} onChange={e=>setPregunta(e.target.value)} placeholder="Ej.: ¿qué documentos solicitan certificación presupuestal?" minLength={5} maxLength={700} required rows={3} disabled={estado && !lista}/><div className="fila"><small>{pregunta.length}/700 · Solo lee documentos aprobados. No modifica ni borra nada.</small><button className="ia-boton" disabled={busy||!lista||pregunta.trim().length<5}><Estrella/>{busy?'Consultando el archivo…':'Preguntar'}</button></div></form>
      <p className="ia-ejemplos-titulo">¿No sabes cómo empezar? Prueba con una de estas:</p><div className="ia-ejemplos">{EJEMPLOS_IA.map(p=><button type="button" key={p} disabled={estado && !lista} onClick={()=>{setPregunta(p);campo.current?.focus();}}>{p}</button>)}</div></section>
    {error && <p role="alert" className="error">{error}</p>}{busy && <div className="ia-leyendo" role="status"><span className="ia-orbita"/><div><strong>Buscando en los documentos aprobados</strong><p>La primera pregunta puede tardar hasta un minuto mientras se prepara el asistente.</p></div></div>}
    {respuesta && <section className="panel"><div className="ia-intro"><strong>{enviada}</strong><span>{plural(respuesta.documentos_consultados||0, 'documento consultado', 'documentos consultados')} · respuesta generada por IA</span></div><Respuesta datos={respuesta} alFuente={(pagina,id)=>alAbrir(id,pagina)}/><p className="suave">Pulsa «Ver página» para abrir el documento y confirmar el dato antes de usarlo.</p></section>}
    <details className="ia-limites panel"><summary>¿Qué puede y qué no puede hacer?</summary><div className="ia-limites-columnas"><div><strong>Sí puede</strong><ul><li>Encontrar documentos por su tema, aunque no sepas el número.</li><li>Decirte quién envió o recibió algo, citando la página.</li><li>Responder con datos de varios documentos a la vez, cada uno con su fuente.</li></ul></div><div><strong>No puede</strong><ul><li>Ver fichas pendientes de revisión: solo documentos aprobados.</li><li>Cambiar, aprobar ni borrar documentos.</li><li>Asegurar que no se equivoca: confirma siempre en la página citada.</li></ul></div></div><p className="suave">Funciona en este mismo equipo: los documentos no se envían a internet.</p></details>
  </div>;
}
