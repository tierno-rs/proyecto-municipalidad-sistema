import React, { useEffect, useState } from 'react';

export default function NombreDocumento({ api, documento, sugerido, borrador, permitido, deshabilitado, alEditar, alGuardar, alProcesar }) {
  const [editando, setEditando] = useState(false);
  const [valor, setValor] = useState('');
  const [usarAutomatico, setUsarAutomatico] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [aviso, setAviso] = useState('');
  const sugerencia = documento.sugerencia_nombre;
  const actual = borrador || documento.nombre_personalizado || (documento.estado === 'aprobado' && documento.nombre) || sugerencia?.nombre || sugerido || documento.nombre || documento.original;
  useEffect(() => { if (!editando) { setValor(actual); setUsarAutomatico(false); } }, [actual, editando]);
  async function guardar() {
    setBusy(true); alProcesar?.(true); setError(''); setAviso('');
    try {
      const guardado = await api(`/documentos/${documento.id}/nombre`, {
        method:'PATCH',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({nombre:usarAutomatico ? '' : valor,version:documento.version ?? 0}),
      });
      await alGuardar?.(guardado);
      alEditar?.(guardado.nombre_personalizado || '');
      setEditando(false);setAviso('Nombre guardado.');
    } catch(e) {setError(e.message);}
    finally {setBusy(false);alProcesar?.(false);}
  }
  return <section className="nombre-documento" aria-label="Nombre del documento">
    <div className="fila"><div><small>{documento.nombre_personalizado ? 'Nombre editado' : 'Nombre del documento'}</small><strong className="nombre-documento-valor">{actual}</strong></div>
      {permitido && !editando && <button type="button" disabled={deshabilitado || busy} onClick={() => {setEditando(true);setError('');setAviso('');}}>Editar nombre</button>}
    </div>
    {sugerencia && <p className="suave"><strong>Título leído en el documento:</strong> {sugerencia.titulo || sugerencia.nombre || sugerido || 'No se pudo leer un título con suficiente claridad.'}<br />{sugerencia.fuente}{sugerencia.requiere_revision && ' · Confirma la lectura en el PDF.'}</p>}
    {sugerencia?.faltantes?.length > 0 && <small className="aviso">Sin identificar: {sugerencia.faltantes.join(', ')}.</small>}
    {editando && <div className="editar-nombre"><label>Nombre del archivo PDF<input aria-label="Nombre del archivo PDF" value={valor} maxLength={240} disabled={busy || deshabilitado} onKeyDown={e => {if(e.key==='Enter'){e.preventDefault();guardar();}}} onChange={e => {setValor(e.target.value);setUsarAutomatico(false);alEditar?.(e.target.value);}} /></label>
      <small>La extensión .pdf se conserva. El contenido del escaneo no cambia.</small><div className="acciones">
        <button type="button" className="primario" disabled={busy || deshabilitado || !valor.trim()} onClick={guardar}>{busy ? 'Guardando…' : 'Guardar nombre'}</button>
        {(sugerido || sugerencia?.nombre) && <button type="button" disabled={busy || deshabilitado} onClick={() => {setValor(sugerencia?.nombre || sugerido);setUsarAutomatico(false);alEditar?.(sugerencia?.nombre || sugerido);}}>Usar título detectado</button>}
        <button type="button" disabled={busy} onClick={() => {setEditando(false);alEditar?.(documento.nombre_personalizado || '');}}>Cancelar</button>
      </div>
    </div>}
    {error && <p className="error" role="alert">{error}</p>}{aviso && <p role="status">{aviso}</p>}
  </section>;
}
