import React, { useEffect, useState } from 'react';
import { plural } from './texto';

const numero = n => Number(n || 0).toLocaleString('es-PE');

// Composición del archivo aprobado: tipos, años o meses, movimiento y folios. Exportable a Excel.
export default function Estadisticas({ api, user }) {
  const [anio, setAnio] = useState('');
  const [datos, setDatos] = useState(null);
  const [error, setError] = useState('');
  const [descargando, setDescargando] = useState(false);
  useEffect(() => {
    const control = new AbortController();
    setError('');
    api('/panel/estadisticas' + (anio ? '?anio=' + anio : ''), { signal: control.signal })
      .then(setDatos).catch(e => { if (!control.signal.aborted) setError(e.message); });
    return () => control.abort();
  }, [anio]);
  async function exportar() {
    setDescargando(true); setError('');
    try {
      const blob = await api('/panel/estadisticas/excel' + (anio ? '?anio=' + anio : ''));
      const url = URL.createObjectURL(blob);
      const enlace = Object.assign(document.createElement('a'), { href: url, download: `estadisticas-archivo-${anio || 'todos'}.xlsx` });
      document.body.append(enlace); enlace.click(); enlace.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (e) { setError(e.message); } finally { setDescargando(false); }
  }
  if (!datos) return <section className="panel estadisticas">{error ? <p className="error" role="alert">{error}</p> : <p role="status">Calculando estadísticas…</p>}</section>;
  const tipos = datos.por_tipo.slice(0, 10);
  const otros = datos.por_tipo.slice(10).reduce((n, t) => n + t.cantidad, 0);
  const maxTipo = Math.max(1, ...tipos.map(t => t.cantidad), otros);
  const serie = datos.por_mes.length ? datos.por_mes.map(m => ({ clave: m.mes, etiqueta: m.nombre.slice(0, 3), valor: m.cantidad }))
    : datos.por_anio.map(a => ({ clave: a.anio, etiqueta: String(a.anio), valor: a.cantidad }));
  const maxSerie = Math.max(1, ...serie.map(s => s.valor));
  const pctEmitidos = datos.total ? Math.round(datos.emitidos / datos.total * 100) : 0;
  return <section className="panel estadisticas" aria-labelledby="titulo-estadisticas">
    <div className="fila estadisticas-cabecera">
      <div><h2 id="titulo-estadisticas">Composición del archivo</h2><p className="suave">Qué documentos hay en el archivo aprobado, por tipo, periodo y movimiento.</p></div>
      <div className="acciones">
        <label className="estadisticas-anio">Periodo<select value={anio} onChange={e => setAnio(e.target.value)}>
          <option value="">Todos los años</option>{[...datos.por_anio].reverse().map(a => <option key={a.anio} value={a.anio}>{a.anio}</option>)}
        </select></label>
        {['admin', 'revisor'].includes(user.rol) && <button type="button" onClick={exportar} disabled={descargando || !datos.total}>
          <span className="material-symbols-outlined" aria-hidden="true">download</span>{descargando ? 'Preparando…' : 'Exportar a Excel'}</button>}
      </div>
    </div>
    {error && <p className="error" role="alert">{error}</p>}
    <div className="estadisticas-cifras">
      <article><span>Documentos</span><strong>{numero(datos.total)}</strong><small>{anio ? 'del año ' + anio : 'en todo el archivo'}</small></article>
      <article><span>Folios digitalizados</span><strong>{numero(datos.folios)}</strong><small>{datos.total ? 'promedio de ' + (datos.folios / datos.total).toFixed(1) + ' por documento' : 'sin documentos'}</small></article>
      <article><span>Emitidos / recibidos</span><strong>{numero(datos.emitidos)} <em>/ {numero(datos.recibidos)}</em></strong>
        <div className="barra-movimiento" role="img" aria-label={`${pctEmitidos}% emitidos y ${100 - pctEmitidos}% recibidos`}><i style={{ width: pctEmitidos + '%' }} /></div></article>
      <article className={datos.sin_fecha ? 'indicador-atencion' : ''}><span>Sin fecha en la ficha</span><strong>{numero(datos.sin_fecha)}</strong><small>{datos.sin_fecha ? 'conviene completarlas' : 'todas tienen fecha'}</small></article>
    </div>
    <div className="estadisticas-graficos">
      <figure>
        <figcaption>Por tipo de documento</figcaption>
        {!tipos.length && <p className="suave">Sin documentos en este periodo.</p>}
        <ul className="barras-horizontales">{tipos.map(t => <li key={t.tipo} title={`${t.tipo}: ${t.emitidos} emitidos y ${t.recibidos} recibidos`}>
          <span className="barra-etiqueta">{t.tipo}</span>
          <span className="barra-pista"><i className="emitido" style={{ width: t.emitidos / maxTipo * 100 + '%' }} /><i className="recibido" style={{ width: t.recibidos / maxTipo * 100 + '%' }} /></span>
          <strong>{numero(t.cantidad)}</strong></li>)}
          {otros > 0 && <li><span className="barra-etiqueta">Otros {datos.por_tipo.length - 10} tipos</span><span className="barra-pista"><i className="otro" style={{ width: otros / maxTipo * 100 + '%' }} /></span><strong>{numero(otros)}</strong></li>}
        </ul>
        <div className="grafico-leyenda"><span className="leyenda-emitido"><i />Emitidos</span><span className="leyenda-recibido"><i />Recibidos</span></div>
      </figure>
      <figure>
        <figcaption>{anio ? 'Por mes del documento (' + anio + ')' : 'Por año del documento'}</figcaption>
        <div className="columnas-serie" role="img" aria-label={serie.map(s => `${s.etiqueta}: ${s.valor}`).join(', ')}>
          {serie.map(s => <button type="button" key={s.clave} className="columna-serie" disabled={Boolean(anio)} onClick={() => setAnio(String(s.clave))}
            title={anio ? `${s.etiqueta}: ${plural(s.valor, 'documento')}` : `Ver el detalle de ${s.etiqueta}`}>
            <span className="columna-valor">{s.valor ? numero(s.valor) : ''}</span>
            <span className="columna-barra" style={{ height: Math.max(s.valor ? 4 : 0, s.valor / maxSerie * 150) + 'px' }} />
            <small>{s.etiqueta}</small></button>)}
        </div>
        {!anio && serie.length > 1 && <p className="suave nota-grafico">Pulsa un año para ver sus meses.</p>}
        {anio && datos.sin_fecha > 0 && <p className="suave nota-grafico">{plural(datos.sin_fecha, 'documento')} sin fecha no aparece{datos.sin_fecha === 1 ? '' : 'n'} en los meses.</p>}
      </figure>
    </div>
  </section>;
}
