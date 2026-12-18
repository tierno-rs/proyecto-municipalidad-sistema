import React, { useEffect, useRef, useState } from 'react';

const Icono = ({ nombre }) => <span className="material-symbols-outlined" aria-hidden="true">{nombre}</span>;
const CLAVE_VISTAS = 'archivo-notificaciones-vistas';

// Campana de la cabecera: avisos según el rol (pendientes, plazos, respaldos, metas, seguridad).
// Lo ya visto se recuerda en este navegador por el id de cada aviso, que cambia si el aviso cambia.
export default function Notificaciones({ api, usuario, navegar }) {
  const [avisos, setAvisos] = useState([]);
  const [abierto, setAbierto] = useState(false);
  const [vistas, setVistas] = useState(() => {
    try { return new Set(JSON.parse(localStorage.getItem(CLAVE_VISTAS + ':' + usuario) || '[]')); } catch { return new Set(); }
  });
  const contenedor = useRef(null);
  async function cargar() {
    try { setAvisos((await api('/panel/notificaciones')).items); } catch { /* sin avisos si el servidor no responde */ }
  }
  useEffect(() => {
    cargar();
    const reloj = setInterval(cargar, 2 * 60 * 1000);
    window.addEventListener('archivo-actualizado', cargar);
    return () => { clearInterval(reloj); window.removeEventListener('archivo-actualizado', cargar); };
  }, []);
  useEffect(() => {
    if (!abierto) return;
    const fuera = e => { if (!contenedor.current?.contains(e.target)) setAbierto(false); };
    const escape = e => { if (e.key === 'Escape') setAbierto(false); };
    document.addEventListener('mousedown', fuera); document.addEventListener('keydown', escape);
    return () => { document.removeEventListener('mousedown', fuera); document.removeEventListener('keydown', escape); };
  }, [abierto]);
  function marcar(ids) {
    const nuevas = new Set([...vistas, ...ids]);
    setVistas(nuevas);
    // Solo se guardan los ids vigentes para que la lista no crezca sin fin.
    localStorage.setItem(CLAVE_VISTAS + ':' + usuario, JSON.stringify([...nuevas].filter(id => avisos.some(a => a.id === id))));
  }
  const nuevos = avisos.filter(a => !vistas.has(a.id));
  return <div className="notificaciones" ref={contenedor}>
    <button type="button" className="boton-campana" aria-expanded={abierto} aria-haspopup="true" onClick={() => { setAbierto(!abierto); if (!abierto) cargar(); }}
      aria-label={nuevos.length ? `Notificaciones: ${nuevos.length} nueva${nuevos.length === 1 ? '' : 's'}` : 'Notificaciones'} title="Notificaciones">
      <Icono nombre={nuevos.length ? 'notifications_active' : 'notifications'} />
      {nuevos.length > 0 && <span className="campana-contador">{nuevos.length > 9 ? '9+' : nuevos.length}</span>}
    </button>
    {abierto && <div className="panel-notificaciones" role="dialog" aria-label="Notificaciones">
      <div className="fila"><strong>Notificaciones</strong>
        {nuevos.length > 0 && <button type="button" className="enlace" onClick={() => marcar(avisos.map(a => a.id))}>Marcar todo como leído</button>}</div>
      {!avisos.length ? <p className="vacio"><Icono nombre="done_all" />Todo al día. No tienes avisos pendientes.</p> :
        <ul>{avisos.map(a => <li key={a.id} className={'aviso-' + a.nivel + (vistas.has(a.id) ? ' leido' : '')}>
          <button type="button" onClick={() => { marcar([a.id]); setAbierto(false); navegar(a.destino); }}>
            <span className="aviso-icono"><Icono nombre={a.icono} /></span>
            <span><strong>{a.titulo}</strong><small>{a.detalle}</small></span>
            {!vistas.has(a.id) && <span className="punto-nuevo" aria-label="Nuevo" />}
          </button></li>)}</ul>}
    </div>}
  </div>;
}
