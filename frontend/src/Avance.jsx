import { plural } from './texto';
import React, { useEffect, useState } from 'react';
import Estadisticas from './Estadisticas';

const mesTexto = mes => new Date(mes + '-15T12:00:00Z').toLocaleDateString('es-PE', {month:'short',year:'numeric',timeZone:'America/Lima'});

export default function Avance({api,user}) {
  const [datos,setDatos] = useState(null);
  const [error,setError] = useState('');
  const [ocupado,setOcupado] = useState(false);
  const [editar,setEditar] = useState(false);
  const [aviso,setAviso] = useState('');
  async function cargar() { setError(''); try {setDatos(await api('/avance'));} catch(e) {setError(e.message);} }
  useEffect(()=>{cargar();},[]);
  if(!datos) return <section><h1>Seguimiento del trabajo</h1>{error ? <p className="error" role="alert">{error}<button onClick={cargar}>Reintentar</button></p> : <p role="status">Preparando los indicadores…</p>}</section>;
  const actual=datos.meses.at(-1), anterior=datos.meses.at(-2);
  const diferencia=actual.aprobados-anterior.aprobados;
  const maximo=Math.max(1,...datos.meses.flatMap(m=>[m.cargados,m.aprobados]));
  const totalEspera=datos.espera.reduce((a,b)=>a+b,0)+datos.sin_fecha;
  return <div className="seguimiento">
    <header className="seguimiento-cabecera"><div><p className="periodo">Ritmo · tiempos · objetivos</p><h1>Seguimiento del trabajo</h1><p className="suave">{datos.alcance==='personal' ? 'Indicadores de los documentos que tú has cargado.' : 'Conoce cómo evoluciona la digitalización de Gerencia.'}</p></div><button onClick={cargar}>Actualizar</button></header>
    {error && <p className="error" role="alert">{error}</p>}{aviso && <p className="destino" role="status">{aviso}</p>}
    <div className="seguimiento-indicadores">
      <article><span>Revisados este mes</span><strong>{actual.aprobados}</strong><small>{diferencia===0 ? 'Mismo volumen que el mes anterior' : `${diferencia>0?'+':''}${diferencia} frente al mes anterior`} · mes en curso</small></article>
      <article><span>Tiempo medio de revisión</span><strong>{datos.promedio_dias===null ? 'Sin datos' : datos.promedio_dias===0 ? '< 0,1' : datos.promedio_dias}<em>{datos.promedio_dias!==null && ' días'}</em></strong><small>{plural(datos.muestra, 'documento')} con fechas válidas · últimos 6 meses</small></article>
      <article className={datos.espera[2] ? 'indicador-atencion' : ''}><span>Pendientes de más de 30 días</span><strong>{datos.espera[2]}</strong><small>{datos.espera[2] ? 'Conviene priorizar su revisión' : 'Sin documentos en espera prolongada'}</small></article>
    </div>
    <section className="panel evolucion-panel"><div className="fila"><div><h2>Evolución del trabajo</h2><p className="suave">Actividad de los últimos seis meses, según la fecha de cada operación.</p></div><div className="grafico-leyenda"><span><i />Cargados</span><span><i />Aprobados</span></div></div>
      <div className="evolucion-grafico" role="img" aria-label={datos.meses.map(m=>`${mesTexto(m.mes)}: ${m.cargados} cargados y ${m.aprobados} aprobados`).join('. ')}>
        {datos.meses.map(m=><div className={'grafico-mes'+(m.mes===datos.mes_actual?' mes-actual':'')} key={m.mes}><div className="grafico-barras">{[['cargados',m.cargados],['aprobados',m.aprobados]].map(([tipo,valor])=><div className="barra-columna" key={tipo}><span>{valor}</span><div className={'barra '+tipo} style={{height:`${Math.max(valor?3:0,valor/maximo*160)}px`}} /></div>)}</div><small>{mesTexto(m.mes)}</small>{m.mes===datos.mes_actual && <em>En curso</em>}</div>)}
      </div>
      {!datos.meses.some(m=>m.cargados||m.aprobados) && <p className="suave">Todavía no hay actividad registrada en este periodo. El gráfico se actualizará al cargar o aprobar documentos.</p>}
    </section>
    <div className="seguimiento-detalle">
      <section className="panel"><h2>Tiempo en espera</h2><p className="suave">Antigüedad de los documentos que aún necesitan revisión.</p>
        {['Menos de 7 días','De 7 a 30 días','Más de 30 días'].map((texto,i)=><div className={'espera-fila espera-'+i} key={texto}><div><span>{texto}</span><strong>{datos.espera[i]}</strong></div><progress aria-label={texto} value={datos.espera[i]} max={Math.max(1,totalEspera)} /></div>)}
        <p className="seguimiento-nota">{datos.sin_fecha ? (datos.sin_fecha === 1 ? '1 documento no tiene una fecha de carga válida y no se incluye' : `${datos.sin_fecha} documentos no tienen una fecha de carga válida y no se incluyen`) + ' en los intervalos.' : 'Calculado desde la fecha de carga, no desde la fecha impresa del documento.'}</p>
      </section>
      <section className="panel"><div className="fila"><h2>Metas mensuales</h2>{user.rol==='admin' && <button onClick={()=>setEditar(!editar)}>{editar?'Cerrar':'Definir meta'}</button>}</div><p className="suave">Objetivos de documentos revisados y aprobados por mes.</p>
        {editar && <form className="meta-formulario" onSubmit={async e=>{e.preventDefault(); const f=new FormData(e.currentTarget);setOcupado(true);setError('');try{await api('/avance/meta',{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify({mes:f.get('mes'),objetivo:Number(f.get('objetivo'))})});setEditar(false);setAviso('Meta mensual guardada.');await cargar();}catch(err){setError(err.message);}finally{setOcupado(false);}}}><label>Mes<input type="month" name="mes" defaultValue={datos.mes_actual} required /></label><label>Objetivo<input name="objetivo" type="number" min="1" max="1000000" placeholder="Ej. 100" required /></label><button className="primario" disabled={ocupado}>{ocupado?'Guardando…':'Guardar meta'}</button></form>}
        {!datos.metas.length && <div className="metas-vacio"><span aria-hidden="true">◎</span><strong>{datos.alcance==='personal'?'Seguimiento personal':'Un objetivo claro para cada mes'}</strong><p>{datos.alcance==='personal'?'Las metas generales las administra Gerencia. Aquí puedes consultar tu ritmo de trabajo.':'El administrador puede definir una meta. El avance se calculará con las aprobaciones reales, sin estimar el volumen del archivo físico.'}</p></div>}
        <div className="metas-lista">{datos.metas.map(m=><article key={m.mes}><div><strong>{mesTexto(m.mes)}</strong><span>{Math.round(m.completados/m.objetivo*100)}%</span></div><progress aria-label={'Meta de '+mesTexto(m.mes)} value={Math.min(m.completados,m.objetivo)} max={m.objetivo}/><small>{m.completados} de {m.objetivo} aprobados · {Math.max(0,m.objetivo-m.completados)} por completar</small></article>)}</div>
      </section>
    </div>
    <Estadisticas api={api} user={user} />
  </div>;
}
