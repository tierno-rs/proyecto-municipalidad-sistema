import { plural } from './texto';
import { Papelera, UbicacionEnBloque } from './Operaciones';
import React, { useEffect, useRef, useState } from 'react';

const json = (method, body) => ({ method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });

// Qué puede hacer cada permiso, en palabras del usuario. El orden va de menos a más acceso.
export const ROLES = {
  consulta: { nombre: 'Consulta', icono: 'search', detalle: 'Busca, ve y descarga documentos aprobados. No puede cargar ni cambiar nada.' },
  registro: { nombre: 'Registro', icono: 'upload_file', detalle: 'Además de consultar, carga PDF y completa sus fichas. Un revisor las aprueba.' },
  revisor: { nombre: 'Revisor', icono: 'fact_check', detalle: 'Carga, revisa y aprueba fichas del archivo.' },
  admin: { nombre: 'Administrador', icono: 'admin_panel_settings', detalle: 'Todo lo anterior, más cuentas de usuario, respaldos, catálogos y papelera.' },
  pendiente: { nombre: 'Sin acceso', icono: 'block', detalle: 'La cuenta existe pero no puede entrar hasta que le asignes un permiso.' },
};

function ClaveVisible({ titulo, ayuda }) {
  const [visible, setVisible] = useState(false);
  return <label>{titulo}<span className="clave-usuario-visible"><input name="clave" type={visible ? 'text' : 'password'} minLength={10} maxLength={256} autoComplete="new-password" aria-describedby="ayuda-clave-usuario" required /><button type="button" aria-label={visible ? 'Ocultar contraseña' : 'Mostrar contraseña'} aria-pressed={visible} onClick={() => setVisible(v => !v)}><span className="material-symbols-outlined" aria-hidden="true">{visible ? 'visibility_off' : 'visibility'}</span></button></span>
    <small id="ayuda-clave-usuario" className="ayuda-campo">{ayuda}</small></label>;
}

function FormularioUsuario({ editar, busy, propio, error, guardar, cancelar }) {
  const [rol, setRol] = useState(editar.rol);
  const nuevo = !editar.id;
  const opciones = Object.keys(ROLES).filter(r => !nuevo || r !== 'pendiente');
  return <form className="panel formulario-usuario" onSubmit={e => { e.preventDefault(); const d = new FormData(e.currentTarget); guardar({ nombre: String(d.get('nombre')).trim(), correo: String(d.get('correo')).trim(), rol, ...(nuevo ? { clave: d.get('clave') } : {}) }); }}>
    <div className="formulario-usuario-encabezado"><span className="material-symbols-outlined" aria-hidden="true">{nuevo ? 'person_add' : 'manage_accounts'}</span><div>
      <h3>{nuevo ? 'Crear usuario' : `Editar a ${editar.nombre}`}</h3>
      <p className="suave">{nuevo ? 'Crea una cuenta para cada persona que usará el archivo. Con su correo y la contraseña inicial podrá entrar de inmediato.' : 'Si cambias el permiso, la persona tendrá que volver a iniciar sesión.'}</p></div></div>
    <fieldset className="paso-usuario"><legend><span>1</span>Datos de la persona</legend><div className="campos">
      <label>Nombre completo<input name="nombre" defaultValue={editar.nombre} minLength={2} maxLength={120} placeholder="Ej. María Quispe Huamán" autoComplete="off" required /></label>
      <label>Correo electrónico<input name="correo" type="email" defaultValue={editar.correo} maxLength={254} placeholder="nombre@munitamburco.gob.pe" autoComplete="off" required /><small className="ayuda-campo">Lo usará para iniciar sesión. No puede repetirse.</small></label>
    </div></fieldset>
    <fieldset className="paso-usuario"><legend><span>2</span>¿Qué podrá hacer?</legend>
      <div className="opciones-rol" role="radiogroup" aria-label="Permisos de la cuenta">{opciones.map(r => <label key={r} className={'opcion-rol' + (rol === r ? ' elegida' : '')}>
        <input type="radio" name="rol" value={r} checked={rol === r} disabled={propio && r !== 'admin'} onChange={() => setRol(r)} />
        <span className="material-symbols-outlined" aria-hidden="true">{ROLES[r].icono}</span><span><strong>{ROLES[r].nombre}</strong><small>{ROLES[r].detalle}</small></span>
      </label>)}</div>
      {propio && <small className="ayuda-campo">No puedes quitarte a ti mismo el permiso de administrador.</small>}
    </fieldset>
    {nuevo && <fieldset className="paso-usuario"><legend><span>3</span>Contraseña inicial</legend>
      <ClaveVisible titulo="Contraseña inicial" ayuda="Mínimo 10 caracteres, sin el nombre ni el correo de la persona y que no sea una clave común como 1234567890. Entrégasela en privado: después podrá cambiarla desde «Cambiar contraseña»." /></fieldset>}
    {error && <p role="alert" className="error">{error}</p>}
    <div className="acciones"><button className="primario" disabled={busy}>{busy ? 'Guardando…' : nuevo ? 'Crear cuenta' : 'Guardar cambios'}</button><button type="button" disabled={busy} onClick={cancelar}>Cancelar</button></div>
  </form>;
}

export function Historial({ api, id }) {
  const [filas, setFilas] = useState([]);
  const [error, setError] = useState('');
  useEffect(() => { const c = new AbortController(); api(`/documentos/${id}/historial`, { signal: c.signal }).then(setFilas).catch(e => { if (!c.signal.aborted) setError(e.message); }); return () => c.abort(); }, [id]);
  return <details className="historial-ficha"><summary>Historial de la ficha ({filas.length})</summary>
    {error && <p role="alert" className="error">{error}</p>}
    {!filas.length && <p className="suave">No hay revisiones registradas. Los cambios anteriores a esta actualización no tienen historial.</p>}
    {filas.map(f => <article key={f.id}><strong>{f.accion} · {f.usuario || 'Sistema'}</strong><small>{f.creado} UTC</small>
      <p>{f.observaciones}</p><dl>{Object.entries(f.datos_nuevos).filter(([k,v]) => f.datos_anteriores[k] !== v).map(([k,v]) => <div key={k}><dt>{k}</dt><dd>{String(f.datos_anteriores[k] ?? 'Sin dato')} → {String(v ?? 'Sin dato')}</dd></div>)}</dl>
    </article>)}
  </details>;
}

export function Gestion({ api, user, alRestaurar, tipos = [], anios = [] }) {
  const [tab, setTab] = useState('usuarios');
  const [usuarios, setUsuarios] = useState([]);
  const [auditoria, setAuditoria] = useState({ items: [], total: 0 });
  const [pagina, setPagina] = useState(1);
  const [catalogos, setCatalogos] = useState({});
  const [respaldos, setRespaldos] = useState({ items: [] });
  const [salud, setSalud] = useState(null);
  const [error, setError] = useState('');
  const [aviso, setAviso] = useState('');
  const [busy, setBusy] = useState(false);
  const [claveUsuario, setClaveUsuario] = useState(null);
  const [editar, setEditar] = useState(null);
  const [filtroUsuario, setFiltroUsuario] = useState('');

  async function cargar() {
    setError('');
    try {
      if (tab === 'usuarios') setUsuarios(await api('/gestion/usuarios'));
      if (tab === 'auditoria') { setAuditoria(await api(`/gestion/auditoria?pagina=${pagina}&usuario_id=${encodeURIComponent(filtroUsuario)}`)); setUsuarios(await api('/gestion/usuarios')); };
      if (tab === 'catalogos') setCatalogos(await api('/gestion/catalogos'));
      if (tab === 'respaldos') { setRespaldos(await api('/gestion/respaldos')); setSalud(await api('/salud')); }
    } catch (e) { setError(e.message); }
  }
  useEffect(() => { cargar(); }, [tab, pagina, filtroUsuario]);
  async function accion(fn) { setBusy(true); setError(''); setAviso(''); try { const r = await fn(); setAviso(r.mensaje || 'Cambios guardados.'); await cargar(); } catch(e) { setError(e.message); } finally { setBusy(false); } }
  return <><h1>Administración</h1><div className="acciones gestion-tabs" role="group" aria-label="Administración">
    {[['usuarios','Usuarios'],['auditoria','Bitácora'],['papelera','Papelera'],['ubicaciones','Ubicación física'],['catalogos','Catálogos'],['respaldos','Respaldos y estado']].map(([k,v]) => <button key={k} aria-pressed={tab === k} onClick={() => { setTab(k); setAviso(''); setClaveUsuario(null); }}>{v}</button>)}
  </div>{error && !editar && <p role="alert" className="error">{error}</p>}{aviso && <p role="status" className="destino">{aviso}</p>}
    {tab === 'papelera' && <Papelera api={api} alRestaurar={alRestaurar} />}
    {tab === 'ubicaciones' && <UbicacionEnBloque api={api} tipos={tipos} anios={anios} />}
    {tab === 'usuarios' && <section className="panel"><div className="fila encabezado-usuarios"><div><h2>Cuentas y permisos</h2><p className="suave">Aquí das acceso al archivo: cada persona entra con su correo y tiene solo los permisos que le asignes.</p></div>
      {!editar && <button className="primario" disabled={busy} onClick={() => { setClaveUsuario(null); setEditar({nombre:'',correo:'',rol:'consulta',activo:true}); }}><span className="material-symbols-outlined" aria-hidden="true">person_add</span>Crear usuario</button>}</div>
      {editar && <FormularioUsuario key={editar.id || 'nuevo'} editar={editar} busy={busy} error={error} propio={editar.id === user.uid} cancelar={() => { setEditar(null); setError(''); }} guardar={datos => { if (editar.id) datos.activo = Boolean(editar.activo); accion(async () => { const r = await api('/gestion/usuarios' + (editar.id ? '/' + editar.id : ''), json(editar.id ? 'PATCH' : 'POST', datos)); setEditar(null); return r; }); }} />}
      {claveUsuario && <form className="panel formulario-clave" onSubmit={e => { e.preventDefault(); const clave = new FormData(e.currentTarget).get('clave'); accion(async () => { const r = await api(`/gestion/usuarios/${claveUsuario.id}/clave`, json('POST', { clave })); setClaveUsuario(null); return r; }); }}>
        <h3>Contraseña nueva · {claveUsuario.nombre}</h3><p className="suave">Úsalo cuando la persona olvidó su contraseña. Se cerrarán sus sesiones abiertas.</p><ClaveVisible titulo="Nueva contraseña" ayuda="Mínimo 10 caracteres, sin el nombre ni el correo de la persona. Entrégasela en privado." /><div className="acciones"><button className="primario" disabled={busy}>Restablecer y cerrar sus sesiones</button><button type="button" onClick={() => setClaveUsuario(null)}>Cancelar</button></div>
      </form>}
      <details className="guia-roles"><summary>¿Qué permiso elijo?</summary><ul>{Object.entries(ROLES).map(([r, v]) => <li key={r}><span className="material-symbols-outlined" aria-hidden="true">{v.icono}</span><strong>{v.nombre}</strong><span>{v.detalle}</span></li>)}</ul></details>
      <div className="tabla-scroll"><table className="tabla-gestion"><thead><tr><th>Usuario</th><th>Permisos</th><th>Estado</th><th>Acciones</th></tr></thead><tbody>{usuarios.map(u => <tr key={u.id}>
        <td><strong>{u.nombre}{u.id === user.uid && ' (tú)'}</strong><small>{u.correo}</small></td><td><span className={'rol-etiqueta rol-' + u.rol} title={ROLES[u.rol]?.detalle}>{ROLES[u.rol]?.nombre || u.rol}</span></td><td><span className={'estado' + (u.activo ? '' : ' estado-inactivo')}>{u.activo ? 'Activo' : 'Desactivado'}</span></td>
        <td><div className="acciones"><button disabled={busy} onClick={() => { setClaveUsuario(null); setEditar({...u}); window.scrollTo({ top: 0, behavior: 'smooth' }); }}>Editar</button><button disabled={busy || u.id === user.uid} title={u.id === user.uid ? 'No puedes desactivar tu propia cuenta' : undefined} onClick={() => { if(window.confirm(`¿${u.activo ? 'Desactivar' : 'Activar'} a ${u.nombre}?${u.activo ? ' No podrá entrar y se cerrarán sus sesiones.' : ''}`)) accion(() => api(`/gestion/usuarios/${u.id}`,json('PATCH',{rol:u.rol,activo:!u.activo}))); }}>{u.activo ? 'Desactivar' : 'Activar'}</button><button disabled={busy} onClick={() => { setEditar(null); setClaveUsuario(u); window.scrollTo({ top: 0, behavior: 'smooth' }); }}>Restablecer contraseña</button></div></td>
      </tr>)}</tbody></table></div>
      {!usuarios.length && <p className="vacio">Todavía no hay cuentas. Pulsa «Crear usuario» para dar acceso a la primera persona.</p>}
    </section>}
    {tab === 'auditoria' && <section className="panel"><h2>Bitácora de usuarios</h2><p className="suave">Consulta quién realizó cada acción y los datos modificados. Las contraseñas no se registran.</p><label>Filtrar por usuario<select value={filtroUsuario} onChange={e => {setFiltroUsuario(e.target.value);setPagina(1);}}><option value="">Todos los usuarios</option>{usuarios.map(u=><option key={u.id} value={u.id}>{u.nombre} · {u.correo}</option>)}</select></label><button disabled={busy} onClick={cargar}>Actualizar bitácora</button>{!auditoria.items.length && <p>No hay acciones para este filtro.</p>}<div className="tabla-scroll"><table className="tabla-gestion"><thead><tr><th>Fecha y hora (Perú)</th><th>Usuario</th><th>Acción</th><th>Detalle</th></tr></thead><tbody>{auditoria.items.map(f => <tr key={f.id}><td>{new Date(f.creado + (/[Z+]/.test(f.creado) ? '' : 'Z')).toLocaleString('es-PE',{timeZone:'America/Lima'})}</td><td>{f.usuario || 'Sistema'}</td><td>{{crear_usuario:'Creó un usuario',editar_usuario:'Editó un usuario',permisos_cuenta:'Cambió permisos',inicio_sesion:'Inició sesión',cierre_sesion:'Cerró sesión',restablecer_clave:'Restableció la contraseña'}[f.accion] || f.accion.replaceAll('_',' ')}</td><td><details><summary>{f.entidad}</summary><p className="dato-largo">{f.entidad_id}</p><pre>{JSON.stringify(f.detalle,null,2)}</pre></details></td></tr>)}</tbody></table></div><div className="fila"><small>{plural(auditoria.total, 'acción', 'acciones')}</small><div className="acciones"><button disabled={pagina === 1} onClick={() => setPagina(pagina-1)}>Anterior</button><span>{pagina}</span><button disabled={pagina * 30 >= auditoria.total} onClick={() => setPagina(pagina+1)}>Siguiente</button></div></div></section>}
    {tab === 'catalogos' && <div className="gestion-catalogos">{Object.entries(catalogos).map(([tabla,filas]) => <section className="panel" key={tabla}><h2>{{areas:'Áreas',ubicaciones_fisicas:'Ubicaciones físicas',tipos_documentales:'Tipos documentales'}[tabla]}</h2><ul>{filas.map(f => <li key={f.id}>{f.nombre || f.codigo}<small>{f.siglas || f.observaciones || f.descripcion}</small></li>)}</ul>{tabla !== 'tipos_documentales' && <form onSubmit={e => { e.preventDefault(); const form=e.currentTarget; const d=new FormData(form); accion(async () => { const r=await api(`/gestion/catalogos/${tabla}`,json('POST',{nombre:d.get('nombre'),detalle:d.get('detalle')})); form.reset();return r; }); }}><label>{tabla === 'areas' ? 'Nombre del área' : 'Código de ubicación'}<input name="nombre" maxLength={80} required /></label><label>{tabla === 'areas' ? 'Siglas' : 'Descripción'}<input name="detalle" maxLength={40} /></label><button disabled={busy}>Agregar</button></form>}</section>)}</div>}
    {tab === 'respaldos' && <section className="panel"><h2>Respaldo del sistema</h2><p>Incluye MySQL, los PDF y los archivos pendientes de procesamiento. Guárdalo también en otro disco.</p>{salud && <p className="destino">{salud.base_datos} disponible · OCR {salud.ocr_disponible ? 'disponible' : 'no instalado'}</p>}<button className="primario" disabled={busy} onClick={() => accion(() => api('/gestion/respaldos', { method:'POST' }))}>{busy ? 'Creando respaldo…' : 'Crear respaldo completo'}</button>{respaldos.mismo_disco && <p className="aviso" role="alert">Los respaldos se guardan en el mismo disco que los datos: si ese disco falla se pierden ambos. Configura ARCHIVO_RESPALDOS con otro disco o una unidad de red.</p>}{respaldos.items.length > 0 && !respaldos.cifrado && <p className="aviso">Los respaldos no están cifrados e incluyen los datos de las cuentas. Configura ARCHIVO_RESPALDO_CLAVE para cifrarlos.</p>}<p className="suave">Se conservan los {respaldos.conservar || 14} respaldos más recientes; los anteriores se eliminan automáticamente.</p><ul>{respaldos.items.map(r => <li key={r.nombre}><a href={'/api/gestion/respaldos/' + encodeURIComponent(r.nombre)} download>{r.nombre}</a><small>{(r.bytes / 1024 / 1024).toFixed(1)} MiB{r.cifrado ? ' · cifrado' : ''}</small></li>)}</ul><p className="suave">La restauración se hace en una base nueva mediante la herramienta del servidor, sin sobrescribir la base activa.</p></section>}
  </>;
}

export function CargasServidor({ api, actualizar, version }) {
  const firmaAnterior = useRef(null);
  const [lotes, setLotes] = useState([]);
  const [seleccion, setSeleccion] = useState(null);
  const [detalle, setDetalle] = useState(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    let activa=true, consultando=false;
    async function refrescar() {
      if (consultando) return;
      consultando=true;
      try {
        const lista = await api('/lotes');
        if (!activa) return;
        setLotes(lista);
        const firma = lista.map(l => `${l.id}:${l.procesados}:${l.fallidos}`).join('|');
        if (firmaAnterior.current !== null && firmaAnterior.current !== firma) await actualizar();
        firmaAnterior.current = firma;
        if (seleccion) { const d = await api('/lotes/' + seleccion); if(activa) setDetalle(d); }
      } catch(e) { if(activa) setError(e.message); }
      finally { consultando=false; }
    }
    refrescar(); const timer=setInterval(refrescar,4000);
    return () => { activa=false;clearInterval(timer); };
  }, [seleccion,version]);
  async function ejecutar(accion) {setBusy(true);setError('');try {await api(`/lotes/${seleccion}/${accion}`,{method:'POST'});setDetalle(await api('/lotes/'+seleccion));await actualizar();}catch(e){setError(e.message);}finally{setBusy(false);}}
  if (!lotes.length && !error) return null;
  const activos=lotes.filter(l=>l.estado==='procesando');
  return <>{activos.length>0 && <section className="panel estado-carga-automatica" aria-label="Reconocimiento automático"><h2>Reconociendo y archivando tus documentos</h2><p role="status">{activos.reduce((n,l)=>n+l.procesados+l.fallidos,0)} de {activos.reduce((n,l)=>n+l.total_archivos,0)} PDF procesados. Ya puedes continuar usando el sistema.</p><progress aria-label="PDF procesados en el servidor" max={activos.reduce((n,l)=>n+l.total_archivos,0)||1} value={activos.reduce((n,l)=>n+l.procesados+l.fallidos,0)}/></section>}<details className="panel historial-cargas"><summary><span className="material-symbols-outlined" aria-hidden="true">history</span><span><strong>Historial de cargas</strong><small>Consulta el progreso o reintenta archivos con errores</small></span><span className="historial-cantidad">{plural(lotes.length, 'carga')}</span></summary><div className="historial-cuerpo"><div className="fila"><p className="suave">Las cargas continúan procesándose en el servidor.</p><button type="button" onClick={actualizar}>Actualizar</button></div>{error && <p className="error" role="alert">{error}</p>}<label>Lote<select value={seleccion || ''} onChange={e=>{setSeleccion(e.target.value);setDetalle(null);}}><option value="">Seleccionar una carga</option>{lotes.map(l=><option key={l.id} value={l.id}>#{l.id} · {l.nombre} · {l.estado} · {l.procesados}/{l.total_archivos}</option>)}</select></label>
    {detalle && <><p>{plural(detalle.procesados, 'procesado')} · {plural(detalle.duplicados, 'duplicado')} · {plural(detalle.fallidos, 'fallido')}</p><progress max={detalle.total_archivos || 1} value={detalle.procesados + detalle.fallidos} /><div className="acciones">{detalle.estado === 'pendiente' && <button disabled={busy} onClick={()=>ejecutar('iniciar')}>Procesar archivos recibidos</button>}{detalle.fallidos > 0 && <button disabled={busy} onClick={()=>ejecutar('reintentar')}>Reintentar fallidos</button>}</div><ul className="carga-servidor-lista">{detalle.archivos.map(a=><li key={a.id}><span>{a.origen}</span><small>{a.estado}{a.duplicado ? ' · PDF duplicado' : ''}</small>{a.sugerencia_nombre?.nombre && <small>Nombre sugerido: {a.sugerencia_nombre.nombre}{a.sugerencia_nombre.requiere_revision ? ' · Verificar en el PDF' : ''}</small>}{a.error && <p className="error">{a.error}</p>}</li>)}</ul></>}
  </div></details></>;
}
