import { plural } from './texto';
import React, {useEffect,useState,useRef} from 'react';
const json=(method,datos)=>({method,headers:{'Content-Type':'application/json'},body:JSON.stringify(datos)});

function VistaPapelera({documento,cerrar}) {
  const ref=useRef(null);
  useEffect(()=>{ref.current.showModal();},[]);
  return <dialog ref={ref} className="visor-papelera" aria-label="Vista previa de la papelera" onCancel={cerrar}><div className="fila"><h2>{documento.nombre}</h2><button onClick={cerrar}>Cerrar vista previa</button></div><p className="suave">Revisa el PDF original antes de restaurarlo.</p><iframe title="PDF de la papelera" src={'/api/operaciones/papelera/'+documento.id+'/pdf'} /><a href={'/api/operaciones/papelera/'+documento.id+'/pdf'} target="_blank" rel="noopener noreferrer">Abrir PDF en otra pestaña</a></dialog>;
}

export function Papelera({api,alRestaurar}) {
  const [datos,setDatos]=useState({items:[],total:0});
  const [vista,setVista]=useState(null);
  const [pagina,setPagina]=useState(1),[error,setError]=useState(''),[busy,setBusy]=useState(false),[aviso,setAviso]=useState('');
  async function cargar(){try{setDatos(await api('/operaciones/papelera?pagina='+pagina));}catch(e){setError(e.message);}}
  useEffect(()=>{cargar();},[pagina]);
  return <section className="panel">{vista&&<VistaPapelera documento={vista} cerrar={()=>setVista(null)} />}<h2>Papelera de documentos</h2><p className="suave">Restaura archivos retirados por error. Volverán a revisión con su PDF original.</p>{error&&<p className="error" role="alert">{error}</p>}{aviso&&<p role="status">{aviso}</p>}
    {!datos.items.length&&<p className="vacio">No hay documentos en esta página de la papelera.</p>}
    {datos.items.map(d=><article className="fila papelera-fila" key={d.id}><div><strong>{d.nombre}</strong><small>{d.eliminado?new Date(d.eliminado).toLocaleString('es-PE',{timeZone:'America/Lima'}):'Sin fecha registrada'}</small></div><div className="acciones"><button disabled={busy} onClick={()=>setVista(d)}>Ver PDF</button><button disabled={busy} onClick={async()=>{if(!window.confirm('¿Restaurar este documento y enviarlo a revisión?'))return;setBusy(true);setError('');try{const r=await api('/operaciones/papelera/'+d.id+'/restaurar',{method:'POST'});setAviso(r.mensaje);await cargar();await alRestaurar?.();}catch(e){setError(e.message);}finally{setBusy(false);}}}>Restaurar</button></div></article>)}
    <div className="fila"><small>{plural(datos.total, 'documento retirado', 'documentos retirados')}</small><div className="acciones"><button disabled={pagina===1||busy} onClick={()=>setPagina(p=>p-1)}>Anterior</button><span>{pagina}</span><button disabled={pagina*30>=datos.total||busy} onClick={()=>setPagina(p=>p+1)}>Siguiente</button></div></div>
  </section>;
}

export function UbicacionEnBloque({api,tipos=[],anios=[]}) {
  const inicial={anio:'',tipo:'',movimiento:'',numero_desde:'',numero_hasta:'',ubicacion:'',solo_vacias:true};
  const [f,setF]=useState(inicial),[vista,setVista]=useState(null),[error,setError]=useState(''),[aviso,setAviso]=useState(''),[busy,setBusy]=useState(false);
  const cuerpo=aplicar=>{const d={ubicacion:f.ubicacion,solo_vacias:f.solo_vacias,aplicar};for(const k of ['anio','numero_desde','numero_hasta'])if(f[k]!=='')d[k]=Number(f[k]);for(const k of ['tipo','movimiento'])if(f[k])d[k]=f[k];return d;};
  const cambiar=(k,v)=>{setF({...f,[k]:v});setVista(null);setAviso('');};
  async function enviar(aplicar){setBusy(true);setError('');try{const r=await api('/operaciones/ubicacion',json('POST',cuerpo(aplicar)));if(aplicar){setAviso(r.mensaje);setVista(null);}else setVista(r);}catch(e){setError(e.message);}finally{setBusy(false);}}
  return <section className="panel ubicacion-bloque"><h2>Ubicación física en bloque</h2><p className="suave">Asigna estante, caja o archivador a un grupo de documentos aprobados, por ejemplo «Cartas 001 a 120 de 2024 → Estante 2, Caja 5». Primero verás cuántos documentos cambian.</p>
    {error&&<p className="error" role="alert">{error}</p>}{aviso&&<p role="status" className="destino">{aviso}</p>}
    <form onSubmit={e=>{e.preventDefault();enviar(false);}}><div className="campos filtros-reporte">
      <label>Año<select aria-label="Año de los documentos" value={f.anio} onChange={e=>cambiar('anio',e.target.value)}><option value="">Todos los años</option>{anios.map(a=><option key={a} value={a}>{a}</option>)}</select></label>
      <label>Tipo documental<select aria-label="Tipo para ubicación" value={f.tipo} onChange={e=>cambiar('tipo',e.target.value)}><option value="">Todos</option>{tipos.map(t=><option key={t}>{t}</option>)}</select></label>
      <label>Movimiento<select aria-label="Movimiento para ubicación" value={f.movimiento} onChange={e=>cambiar('movimiento',e.target.value)}><option value="">Todos</option><option>Emitido</option><option>Recibido</option></select></label>
      <label>Desde el N°<input type="number" min="0" value={f.numero_desde} onChange={e=>cambiar('numero_desde',e.target.value)} placeholder="Primero"/></label>
      <label>Hasta el N°<input type="number" min={f.numero_desde||0} value={f.numero_hasta} onChange={e=>cambiar('numero_hasta',e.target.value)} placeholder="Último"/></label>
      <label>Ubicación física<input required minLength={2} maxLength={200} value={f.ubicacion} onChange={e=>cambiar('ubicacion',e.target.value)} placeholder="Estante 2, Caja 5"/></label>
    </div><label className="casilla"><input type="checkbox" checked={f.solo_vacias} onChange={e=>cambiar('solo_vacias',e.target.checked)}/> Solo documentos sin ubicación (no reemplazar las que ya tienen)</label>
    <div className="acciones"><button disabled={busy||(!f.anio&&!f.tipo)} title={!f.anio&&!f.tipo?'Indica el año o el tipo documental':''}>Ver cuántos cambian</button></div></form>
    {vista&&<div className="destino" role="status"><p><strong>{plural(vista.cambiaran,'documento recibirá','documentos recibirán')} la ubicación «{f.ubicacion}».</strong> Coinciden con el filtro: {vista.coinciden}.{vista.ya_tenian_esta>0&&` Ya la tenían: ${vista.ya_tenian_esta}.`}{vista.ya_tenian_otra>0&&(f.solo_vacias?` Se dejan como están ${vista.ya_tenian_otra} con otra ubicación.`:` Se reemplaza la ubicación de ${vista.ya_tenian_otra}.`)}</p>{vista.ejemplos.length>0&&<p className="suave">Por ejemplo: {vista.ejemplos.join(' · ')}</p>}
      <div className="acciones">{vista.cambiaran>0&&<button className="primario" disabled={busy} onClick={()=>enviar(true)}>Asignar a {plural(vista.cambiaran,'documento','documentos')}</button>}<button type="button" disabled={busy} onClick={()=>setVista(null)}>Cancelar</button></div></div>}
  </section>;
}
