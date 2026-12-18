import React, { useEffect, useState } from 'react';
import { plural } from './texto';

const Icono = ({ nombre }) => <span className="material-symbols-outlined" aria-hidden="true">{nombre}</span>;
const fechaHora = valor => valor ? new Date(valor).toLocaleString('es-PE', { dateStyle: 'medium', timeStyle: 'short', timeZone: 'America/Lima' }) : '—';
const fechaLarga = valor => valor ? new Date(valor).toLocaleDateString('es-PE', { day: 'numeric', month: 'long', year: 'numeric', timeZone: 'America/Lima' }) : '—';
const ICONOS_ACCION = {
  inicio_sesion: 'login', cierre_sesion: 'logout', cambiar_clave_propia: 'key', generar_codigo_recuperacion: 'password',
  recuperar_clave_con_codigo: 'lock_reset', editar_perfil: 'badge', cerrar_otras_sesiones: 'devices', aprobar: 'task_alt',
  corregir: 'edit_note', renombrar: 'drive_file_rename_outline', eliminar_pendiente: 'delete',
};

// «Mi perfil»: datos de la cuenta, cifras de mi trabajo, seguridad (contraseña, código, sesiones) y mi actividad.
export default function Perfil({ api, roles, alCambiarNombre, cambiarClave, abrirDocumento, iniciales }) {
  const [perfil, setPerfil] = useState(null);
  const [error, setError] = useState('');
  const [aviso, setAviso] = useState('');
  const [editando, setEditando] = useState(false);
  const [nombre, setNombre] = useState('');
  const [ocupado, setOcupado] = useState(false);
  async function cargar() {
    setError('');
    try { const p = await api('/auth/perfil'); setPerfil(p); setNombre(p.nombre); } catch (e) { setError(e.message); }
  }
  useEffect(() => {
    cargar();
    window.addEventListener('archivo-actualizado', cargar);
    return () => window.removeEventListener('archivo-actualizado', cargar);
  }, []);
  async function guardarNombre(event) {
    event.preventDefault(); setOcupado(true); setError(''); setAviso('');
    try {
      const r = await api('/auth/perfil', { method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ nombre }) });
      setAviso(r.mensaje); setEditando(false); alCambiarNombre(r.nombre); await cargar();
    } catch (e) { setError(e.message); } finally { setOcupado(false); }
  }
  async function cerrarOtras() {
    if (!window.confirm('¿Cerrar tu sesión en todos los demás equipos? Este equipo seguirá conectado.')) return;
    setOcupado(true); setError(''); setAviso('');
    try { setAviso((await api('/auth/cerrar-otras', { method: 'POST' })).mensaje); await cargar(); }
    catch (e) { setError(e.message); } finally { setOcupado(false); }
  }
  if (!perfil) return <section className="perfil"><h1>Mi perfil</h1>{error ? <p className="error" role="alert">{error} <button onClick={cargar}>Reintentar</button></p> : <p role="status">Cargando tu perfil…</p>}</section>;
  const rol = roles[perfil.rol] || {};
  return <div className="perfil">
    <header className="perfil-cabecera">
      <span className="perfil-avatar" aria-hidden="true">{iniciales(perfil.nombre)}</span>
      <div className="perfil-identidad">
        {editando ? <form className="perfil-nombre" onSubmit={guardarNombre}>
          <label className="solo-lectores" htmlFor="perfil-nombre">Tu nombre completo</label>
          <input id="perfil-nombre" value={nombre} onChange={e => setNombre(e.target.value)} minLength={2} maxLength={120} required autoFocus />
          <button className="primario" disabled={ocupado}>{ocupado ? 'Guardando…' : 'Guardar'}</button>
          <button type="button" onClick={() => { setEditando(false); setNombre(perfil.nombre); }}>Cancelar</button>
        </form> : <h1>{perfil.nombre}<button type="button" className="boton-icono" onClick={() => setEditando(true)} aria-label="Editar mi nombre" title="Editar mi nombre"><Icono nombre="edit" /></button></h1>}
        <p><Icono nombre="mail" />{perfil.correo}</p>
        <p className="perfil-etiquetas"><span className="etiqueta-rol"><Icono nombre="verified_user" />{rol.nombre || perfil.rol}</span>
          <span><Icono nombre="event" />Cuenta creada el {fechaLarga(perfil.creado)}</span></p>
      </div>
    </header>
    {error && <p className="error" role="alert">{error}</p>}
    {aviso && <p className="destino" role="status">{aviso}</p>}
    <div className="perfil-cifras">
      <article><Icono nombre="upload_file" /><strong>{perfil.cifras.cargados.toLocaleString('es-PE')}</strong><span>documentos cargados</span></article>
      <article><Icono nombre="task_alt" /><strong>{perfil.cifras.aprobados.toLocaleString('es-PE')}</strong><span>fichas aprobadas</span></article>
      <article><Icono nombre="edit_note" /><strong>{perfil.cifras.corregidos.toLocaleString('es-PE')}</strong><span>correcciones</span></article>
      <article><Icono nombre="trending_up" /><strong>{perfil.cifras.aprobados_30_dias.toLocaleString('es-PE')}</strong><span>aprobadas en 30 días</span></article>
    </div>
    <div className="perfil-columnas">
      <section className="panel perfil-seguridad">
        <h2><Icono nombre="shield_lock" />Seguridad de la cuenta</h2>
        <ul>
          <li><Icono nombre="key" /><div><strong>Contraseña</strong><small>Cámbiala si crees que alguien más la conoce.</small></div>
            <button type="button" onClick={cambiarClave}>Cambiar</button></li>
          <li className={perfil.codigo_recuperacion ? '' : 'pendiente'}><Icono nombre="password" /><div><strong>Código de recuperación</strong>
            <small>{perfil.codigo_recuperacion ? 'Generado el ' + fechaLarga(perfil.codigo_recuperacion) + '. Te permite recuperar el acceso si olvidas la contraseña.' : 'Aún no lo tienes: sin él, solo el administrador puede devolverte el acceso.'}</small></div>
            <button type="button" className={perfil.codigo_recuperacion ? '' : 'primario'} onClick={cambiarClave}>{perfil.codigo_recuperacion ? 'Renovar' : 'Generar'}</button></li>
          <li><Icono nombre="devices" /><div><strong>Sesiones abiertas</strong>
            <small>{perfil.otras_sesiones ? `Este equipo y ${plural(perfil.otras_sesiones, 'equipo más', 'equipos más')}.` : 'Solo este equipo.'}{perfil.ultimo_ingreso_anterior && ' Ingreso anterior: ' + fechaHora(perfil.ultimo_ingreso_anterior) + '.'}</small></div>
            <button type="button" onClick={cerrarOtras} disabled={ocupado || !perfil.otras_sesiones}>Cerrar las demás</button></li>
        </ul>
        <h3>Lo que puedes hacer con tu rol</h3>
        <p className="suave">{rol.detalle || 'Consultar el archivo de Gerencia.'}</p>
      </section>
      <section className="panel perfil-actividad">
        <div className="fila"><h2><Icono nombre="history" />Mi actividad reciente</h2><button type="button" onClick={cargar}>Actualizar</button></div>
        {!perfil.actividad.length ? <p className="vacio">Aún no hay actividad registrada.</p> :
          <ol className="linea-tiempo">{perfil.actividad.map((a, i) => <li key={i}>
            <span className="punto"><Icono nombre={ICONOS_ACCION[a.accion] || 'radio_button_checked'} /></span>
            <div><strong>{a.texto}</strong>
              {a.documento_id && <button type="button" className="enlace" onClick={() => abrirDocumento(a.documento_id)}>{a.documento || 'Ver documento'}</button>}
              <small>{fechaHora(a.fecha)}</small></div>
          </li>)}</ol>}
      </section>
    </div>
  </div>;
}
