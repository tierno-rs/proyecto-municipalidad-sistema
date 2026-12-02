import React, { useEffect, useRef, useState } from 'react';

const etiquetas={titulo:'Título del documento',tipo:'Tipo documental',numero:'Número',anio:'Año',siglas:'Siglas',fecha:'Fecha',asunto:'Asunto',remitente:'Remitente',destinatario:'Destinatario',movimiento:'Movimiento'};
const enviar=datos=>({method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(datos)});

function Estrella(){return <svg width="22" height="22" viewBox="0 0 24 24" fill="none" aria-hidden="true"><path d="m12 3 2.4 6.6L21 12l-6.6 2.4L12 21l-2.4-6.6L3 12l6.6-2.4L12 3Z" stroke="currentColor" strokeWidth="1.7"/><path d="m20 2 .6 1.4L22 4l-1.4.6L20 6l-.6-1.4L18 4l1.4-.6L20 2Z" fill="currentColor"/></svg>;}

function Cita({item,alFuente}){return <div className="ia-cita"><span>“{item.cita}”</span><button type="button" onClick={()=>alFuente?.(item.pagina,item.documento_id)}>Ver página {item.pagina} <span aria-hidden="true">↗</span></button></div>;}

function Respuesta({datos,alFuente}){return <div className="ia-respuesta">{datos?.afirmaciones?.map((a,i)=><article key={i}><p>{a.texto}</p>{a.nombre && <small>{a.nombre}</small>}<Cita item={a} alFuente={alFuente}/></article>)}{datos?.mensaje && <p className="vacio">{datos.mensaje}</p>}</div>;}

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
    async function leer(){try{const r=await api('/ia/documentos/'+documento.id);if(!activa)return;setEstado(r);if(r.id!==estadoPrevio.current && r.estado==='completado'){estadoPrevio.current=r.id;setSeleccion(r.resultado.campos.filter(c=>c.verificacion==='literal' && (c.campo!=='titulo'||!documento.nombre_personalizado)).map(c=>c.campo));setConfirmado(false);}}catch(e){if(activa)setError(e.message);}}
    leer();api('/ia/estado').then(r=>{if(activa)setServicio(r);}).catch(e=>{if(activa)setError(e.message);});
    const timer=setInterval(leer,3500);return()=>{activa=false;clearInterval(timer);};
  },[documento.id]);
  async function analizar(){setBusy(true);setError('');setAviso('');try{await api('/ia/documentos/'+documento.id,{method:'POST'});setEstado(await api('/ia/documentos/'+documento.id));setServicio(await api('/ia/estado'));}catch(e){setError(e.message);}finally{setBusy(false);}}
  async function preguntar(e){e.preventDefault();setBusy(true);setError('');setRespuesta(null);try{setRespuesta(await api('/ia/documentos/'+documento.id+'/preguntar',enviar({pregunta})));}catch(e){setError(e.message);}finally{setBusy(false);}}
  function aplicar(){
    const campos=estado.resultado.campos.filter(c=>seleccion.includes(c.campo));const ficha={};let nombre;
    for(const c of campos){
      if(c.campo==='titulo'){nombre=c.valor.replace(/[<>:"/\\|\x00-\x1f\x7f]/g,'-').replace(/[?*]/g,'').replace(/[ .-]+$/,'').slice(0,236)+'.pdf';}
      else ficha[c.campo]=c.campo==='anio'?Number(c.valor):c.valor;
    }
    alAplicar?.(ficha,nombre);setAviso('Sugerencias aplicadas al formulario. Revisa la ficha antes de guardar.');
  }
  const enCurso=['pendiente','procesando'].includes(estado.estado);
  const datos=estado.resultado;
  const interpretaciones=datos?.campos.some(c=>seleccion.includes(c.campo)&&c.verificacion!=='literal');
  return <section className="ia-panel" aria-label="Inteligencia artificial del documento">
    <header className="ia-cabecera"><span className="ia-emblema"><Estrella/></span><div><span className="ia-eyebrow">ASISTENTE DE GERENCIA</span><h3>Una segunda lectura, con IA</h3><p>Datos y respuestas respaldados por tu documento.</p></div><span className={'ia-disponible '+(servicio?.disponible?'lista':'')}>{servicio?.disponible?'Local · disponible':'IA local'}</span></header>
    <div className="ia-contenido">
      {!servicio?.disponible && servicio && <p className="ia-nota">{servicio.mensaje} El reconocimiento OCR sigue disponible.</p>}
      <div className="ia-barra"><div className="ia-tabs" role="group" aria-label="Herramientas de IA">{[['datos','Sugerencias'],['resumen','Resumen'],['preguntar','Preguntar']].map(([k,v])=><button type="button" key={k} aria-pressed={tab===k} onClick={()=>setTab(k)}>{v}</button>)}</div><button type="button" className="ia-boton" disabled={busy||enCurso||!servicio?.disponible} onClick={analizar}><Estrella/>{enCurso?'Analizando…':datos?'Analizar de nuevo':'Analizar documento'}</button></div>
      {error && <p className="error" role="alert">{error}</p>}{estado.error && <p className="error" role="alert">{estado.error}</p>}
      {enCurso && <div className="ia-leyendo" role="status"><span className="ia-orbita"/><div><strong>{estado.estado==='pendiente'?'Tu documento está en cola':'La IA está leyendo el documento'}</strong><p>Puedes continuar trabajando. El resultado quedará guardado.</p></div></div>}
      {estado.desactualizado && datos && <p className="ia-nota">La ficha cambió después de este análisis. Compara las sugerencias o analiza de nuevo.</p>}
      {tab==='datos' && datos && <>
        <div className="ia-intro"><strong>{datos.campos.length} sugerencias con fuente</strong><span>Selecciona solo los datos que verificaste.</span></div>
        <div className="ia-campos">{(mostrarTodos?datos.campos:datos.campos.slice(0,4)).map(c=><article key={c.campo} className={seleccion.includes(c.campo)?'seleccionado':''}>
          <div className="ia-campo-titulo"><label>{puedeAplicar && <input type="checkbox" checked={seleccion.includes(c.campo)} onChange={e=>setSeleccion(s=>e.target.checked?[...s,c.campo]:s.filter(x=>x!==c.campo))}/>}<strong>{etiquetas[c.campo]}</strong></label><span className={'ia-verificacion '+c.verificacion}>{c.verificacion==='literal'?'Coincide con el texto':'Interpretación · revisar'}</span></div>
          <p className="ia-valor">{c.valor}</p>{documento.ficha?.[c.campo] && String(documento.ficha[c.campo])!==c.valor && <small className="ia-valor-actual">En la ficha: {documento.ficha[c.campo]}</small>}
          <details><summary>Ver evidencia · página {c.pagina}</summary><Cita item={c} alFuente={alFuente}/></details>
        </article>)}</div>
        {datos.campos.length>4 && <button type="button" className="ia-mostrar" onClick={()=>setMostrarTodos(!mostrarTodos)}>{mostrarTodos?'Mostrar menos':`Ver las ${datos.campos.length} sugerencias`}</button>}
        {!datos.campos.length && <p className="vacio">No hubo datos con citas verificables. Puedes revisar el OCR o volver a analizar.</p>}
        {puedeAplicar && datos.campos.length>0 && <div className="ia-aplicar">{interpretaciones && <label className="check-linea"><input type="checkbox" checked={confirmado} onChange={e=>setConfirmado(e.target.checked)}/>Revisé las interpretaciones seleccionadas contra el PDF.</label>}<button type="button" className="ia-boton" disabled={!seleccion.length||(interpretaciones&&!confirmado)} onClick={aplicar}>Aplicar {seleccion.length} sugerencias al formulario <span aria-hidden="true">→</span></button><small>La ficha se guarda únicamente cuando tú lo confirmas.</small></div>}
      </>}
      {tab==='resumen' && datos && <div className="ia-resumen"><div className="ia-intro"><strong>Lo que contiene el documento</strong><span>Resumen generado por IA · verifica las fuentes.</span></div>{datos.resumen.map((r,i)=><article key={i}><span className="ia-numero">{i+1}</span><div><p>{r.texto}</p><Cita item={r} alFuente={alFuente}/></div></article>)}{!datos.resumen.length && <p className="vacio">No se obtuvo un resumen respaldado por citas.</p>}{datos.observaciones.length>0 && <details><summary>Observaciones del análisis</summary><ul>{datos.observaciones.map((o,i)=><li key={i}>{o}</li>)}</ul></details>}</div>}
      {tab==='preguntar' && <div className="ia-preguntas"><p>Pregunta sobre las primeras páginas de este documento.</p><div className="ia-ejemplos">{['¿Cuál es el propósito del documento?','¿Qué se solicita y a quién?'].map(p=><button type="button" key={p} onClick={()=>setPregunta(p)}>{p}</button>)}</div><form onSubmit={preguntar}><label className="solo-lectores" htmlFor={'ia-pregunta-'+documento.id}>Tu pregunta</label><textarea id={'ia-pregunta-'+documento.id} value={pregunta} onChange={e=>setPregunta(e.target.value)} minLength={5} maxLength={700} placeholder="Escribe tu pregunta sobre este documento…" required rows={2}/><button className="ia-boton" disabled={busy||!servicio?.disponible}>{busy?'Consultando las fuentes…':'Preguntar a la IA'}</button></form><Respuesta datos={respuesta} alFuente={alFuente}/></div>}
      {!datos && !enCurso && tab!=='preguntar' && <div className="ia-vacio"><Estrella/><strong>Convierte el escaneo en información útil</strong><p>Obtén propuestas de título, datos de la ficha y un resumen. Siempre podrás comprobar de dónde salió cada dato.</p></div>}
      {aviso && <p className="destino" role="status">{aviso}</p>}
    </div><footer className="ia-pie"><span>Procesamiento local · tus archivos permanecen en este equipo</span>{datos && <span>Páginas consultadas: {datos.paginas_analizadas.join(', ')} de {datos.total_paginas_indexadas} indexadas</span>}</footer>
  </section>;
}

export function AsistenteArchivo({api,alAbrir}){
  const [pregunta,setPregunta]=useState('');const [enviada,setEnviada]=useState('');const [respuesta,setRespuesta]=useState(null);const [estado,setEstado]=useState(null);const [busy,setBusy]=useState(false);const [error,setError]=useState('');
  useEffect(()=>{api('/ia/estado').then(setEstado).catch(e=>setError(e.message));},[]);
  async function consultar(e){e.preventDefault();setBusy(true);setError('');setRespuesta(null);setEnviada(pregunta);try{setRespuesta(await api('/ia/preguntar',enviar({pregunta})));}catch(e){setError(e.message);}finally{setBusy(false);}}
  return <div className="ia-archivo"><div className="ia-hero"><span className="ia-emblema"><Estrella/></span><span className="ia-eyebrow">TU ARCHIVO, MÁS CERCA</span><h1>Encuentra respuestas<br/>en tus documentos.</h1><p>Consulta el archivo aprobado con tus propias palabras. Cada respuesta incluye su fuente.</p><span className="ia-disponible lista">Asistente local de Gerencia</span></div>
    <section className="ia-consulta panel"><form onSubmit={consultar}><label htmlFor="pregunta-archivo">¿Qué necesitas encontrar?</label><textarea id="pregunta-archivo" value={pregunta} onChange={e=>setPregunta(e.target.value)} placeholder="Por ejemplo: ¿qué documentos solicitan certificación presupuestal?" minLength={5} maxLength={700} required rows={3}/><div className="fila"><small>Busca en documentos aprobados. La IA no modifica el archivo.</small><button className="ia-boton" disabled={busy||!estado?.disponible}><Estrella/>{busy?'Consultando el archivo…':'Consultar archivo'}</button></div></form><div className="ia-ejemplos">{['Documentos sobre mantenimiento de equipos','Solicitudes de certificación presupuestal','¿Qué documentos tratan sobre contratación de personal?'].map(p=><button type="button" key={p} onClick={()=>setPregunta(p)}>{p}</button>)}</div></section>
    {estado && !estado.disponible && <p className="ia-nota">{estado.mensaje}</p>}{error && <p role="alert" className="error">{error}</p>}{busy && <div className="ia-leyendo" role="status"><span className="ia-orbita"/><div><strong>Relacionando tu consulta con las fuentes</strong><p>La primera consulta puede tardar mientras se carga el modelo local.</p></div></div>}
    {respuesta && <section className="panel"><div className="ia-intro"><strong>{enviada}</strong><span>{respuesta.documentos_consultados||0} documentos consultados · respuesta generada por IA</span></div><Respuesta datos={respuesta} alFuente={(pagina,id)=>alAbrir(id,pagina)}/><p className="suave">Confirma el contenido en las páginas citadas antes de tomar una decisión.</p></section>}
  </div>;
}
