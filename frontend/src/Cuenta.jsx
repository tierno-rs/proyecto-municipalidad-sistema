import React, { useEffect, useRef, useState } from 'react';
import { api } from './api';
import { Icono } from './Icono';

// Acceso y cuenta: inicio de sesión, recuperación con código y cambio de contraseña.
// Ilustración del inicio de sesión: documentos que flotan y uno que se archiva en la carpeta.
// Es decorativa (aria-hidden); con «reducir movimiento» queda quieta.
function IlustracionArchivo() {
  const lineas = n => Array.from({ length: n }, (_, i) => <i key={i} />);
  return <div className="ilustracion-archivo" aria-hidden="true">
    <div className="hoja hoja-doc"><b>DOC</b>{lineas(3)}</div>
    <div className="hoja hoja-informe"><b>INFORME</b>{lineas(4)}</div>
    <div className="hoja hoja-memorando"><b>MEMORANDO</b>{lineas(3)}</div>
    <div className="hoja hoja-viajera"><b>CARTA</b>{lineas(3)}</div>
    <div className="carpeta-archivo"><span className="carpeta-pestana" /><span className="carpeta-frente">ARCHIVO DE GERENCIA</span></div>
    <div className="hoja hoja-acta"><b>ACTA</b>{lineas(3)}</div>
    <span className="destello destello-1">✦</span><span className="destello destello-2">✦</span><span className="destello destello-3">✦</span>
  </div>;
}

export function Login({ alIngresar }) {
  const [error, setError] = useState('');
  const [aviso, setAviso] = useState('');
  const [busy, setBusy] = useState(false);
  const [visible, setVisible] = useState(false);
  const [recuperar, setRecuperar] = useState(false);
  const formulario = useRef(null);
  function cambiarModo(nuevaRecuperacion = false) {
    formulario.current?.reset();
    setRecuperar(nuevaRecuperacion);
    setVisible(false);
    setError('');
    setAviso('');
  }
  async function ingresar(event) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    setError('');
    setAviso('');
    setBusy(true);
    try {
      const correo = String(data.get('email')).trim();
      if (recuperar) {
        if (data.get('nueva') !== data.get('repetir')) { setError('Las dos contraseñas nuevas no coinciden.'); return; }
        const r = await api('/auth/recuperar', {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ correo, codigo: String(data.get('codigo')).trim(), nueva: data.get('nueva') }),
        });
        formulario.current?.reset();
        setRecuperar(false);
        setAviso(r.mensaje);
      } else {
        const usuario = await api('/auth/ingresar', {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ correo, clave: data.get('password'), recordar: Boolean(data.get('recordar')) }),
        });
        alIngresar(usuario);
      }
    }
    catch (err) {
      setError(err.message || 'No se pudo conectar con el servidor. Inténtalo nuevamente.');
    }
    finally { setBusy(false); }
  }
  const [mayusculas, setMayusculas] = useState(false);
  const revisarMayusculas = event => setMayusculas(Boolean(event.getModifierState?.('CapsLock')));
  return <section className="acceso">
    <div className="acceso-tarjeta">
    <aside className="acceso-panel">
      <div className="acceso-marca"><img src="/logo-tamburco.png?v=original" width="44" height="50" alt="Escudo de la Municipalidad Distrital de Tamburco" /><span>Municipalidad Distrital<br />de Tamburco</span></div>
      <span className="acceso-etiqueta">Gestión documental</span>
      <h2>Archivo digital<br />de Gerencia</h2>
      <p>Encuentra y organiza la documentación de tu área en un solo lugar.</p>
      <IlustracionArchivo />
      <div className="acceso-chip"><Icono nombre="folder_copy" /><span><strong>Archivo de Gerencia</strong><small>Documentos · Carpetas · Consultas</small></span><Icono nombre="verified" /></div>
    </aside>
    <div className="acceso-formulario">
    <form ref={formulario} className="login" onSubmit={ingresar} aria-busy={busy}>
      <h1>{recuperar ? 'Recuperar contraseña' : 'Iniciar sesión'}</h1>
      <p className="suave">{recuperar ? 'Usa el código de recuperación que generaste en «Cambiar contraseña» y elige una contraseña nueva.' : 'Ingresa tu correo y contraseña para continuar.'}</p>
      {error && <p role="alert" className="error acceso-alerta"><Icono nombre="error" />{error}</p>}
      {aviso && <p role="status" className="destino acceso-alerta"><Icono nombre="info" />{aviso}</p>}
      {!recuperar && <>
        <label htmlFor="correo-acceso">Correo electrónico</label>
        <div className="campo-acceso"><Icono nombre="mail" /><input id="correo-acceso" type="email" name="email" placeholder="nombre@munitamburco.gob.pe" autoComplete="username" maxLength={254} disabled={busy} autoFocus required /></div>
        <label htmlFor="clave-acceso">Contraseña</label>
        <div className="campo-acceso clave-acceso"><Icono nombre="lock" /><input id="clave-acceso" type={visible ? 'text' : 'password'} name="password" placeholder="Tu contraseña" autoComplete="current-password" disabled={busy} required onKeyUp={revisarMayusculas} onKeyDown={revisarMayusculas} onBlur={() => setMayusculas(false)} />
          <button type="button" disabled={busy} aria-label={visible ? 'Ocultar contraseña' : 'Mostrar contraseña'} aria-pressed={visible} title={visible ? 'Ocultar contraseña' : 'Mostrar contraseña'} onClick={() => setVisible(!visible)}><Icono nombre={visible ? 'visibility_off' : 'visibility'} /></button>
        </div>
        {mayusculas && <p className="aviso-mayusculas" role="status"><Icono nombre="keyboard_capslock" />Tienes activadas las mayúsculas (Bloq Mayús).</p>}
        <label className="recordar-acceso"><input name="recordar" type="checkbox" disabled={busy} />Mantener mi sesión en este equipo</label>
        <button className="primario boton-ingresar" disabled={busy}>{busy ? <><span className="girando" aria-hidden="true" />Ingresando…</> : <>Ingresar al archivo<Icono nombre="arrow_forward" /></>}</button>
        <button className="enlace-acceso" type="button" disabled={busy} onClick={() => cambiarModo(true)}>¿Olvidaste tu contraseña?</button>
      </>}
      {recuperar && <>
        <label htmlFor="correo-recuperar">Correo electrónico</label>
        <div className="campo-acceso"><Icono nombre="mail" /><input id="correo-recuperar" type="email" name="email" placeholder="nombre@munitamburco.gob.pe" autoComplete="username" maxLength={254} disabled={busy} autoFocus required /></div>
        <label htmlFor="codigo-recuperar">Código de recuperación</label>
        <div className="campo-acceso"><Icono nombre="password" /><input id="codigo-recuperar" name="codigo" placeholder="XXXXX-XXXXX-XXXXX-XXXXX" autoComplete="off" spellCheck={false} maxLength={64} disabled={busy} required style={{ textTransform: 'uppercase' }} /></div>
        <label htmlFor="nueva-recuperar">Nueva contraseña</label>
        <div className="campo-acceso clave-acceso"><Icono nombre="lock" /><input id="nueva-recuperar" type={visible ? 'text' : 'password'} name="nueva" placeholder="Mínimo 10 caracteres, letras y números" autoComplete="new-password" minLength={10} disabled={busy} required />
          <button type="button" disabled={busy} aria-label={visible ? 'Ocultar contraseña' : 'Mostrar contraseña'} aria-pressed={visible} title={visible ? 'Ocultar contraseña' : 'Mostrar contraseña'} onClick={() => setVisible(!visible)}><Icono nombre={visible ? 'visibility_off' : 'visibility'} /></button>
        </div>
        <label htmlFor="repetir-recuperar">Repite la nueva contraseña</label>
        <div className="campo-acceso"><Icono nombre="lock" /><input id="repetir-recuperar" type={visible ? 'text' : 'password'} name="repetir" autoComplete="new-password" minLength={10} disabled={busy} required /></div>
        <button className="primario boton-ingresar" disabled={busy}>{busy ? <><span className="girando" aria-hidden="true" />Guardando…</> : <>Cambiar mi contraseña<Icono nombre="arrow_forward" /></>}</button>
        <button className="enlace-acceso" type="button" disabled={busy} onClick={() => cambiarModo(false)}>Volver a iniciar sesión</button>
        <p className="acceso-ayuda"><Icono nombre="help" /><span>¿No tienes código? Pide al <strong>administrador del archivo</strong> que restablezca tu contraseña desde Administración → Usuarios.</span></p>
      </>}
      {!recuperar && <p className="acceso-ayuda"><Icono nombre="help" /><span>¿Aún no tienes cuenta? Pídele acceso al <strong>administrador del archivo</strong>.</span></p>}
      <small className="acceso-pie">Acceso del personal autorizado de la Gerencia Municipal.</small>
    </form>
    </div>
    </div>
  </section>;
}

export function CambiarClave({ cerrar }) {
  const [datos, setDatos] = useState({ actual: '', nueva: '', repetir: '' });
  const [estado, setEstado] = useState({ ocupado: false, error: '', listo: '' });
  const [modoCodigo, setModoCodigo] = useState(false);
  const [codigo, setCodigo] = useState({ tiene: false, creado: null, nuevo: '', copiado: false });
  useEffect(() => { api('/auth/codigo-recuperacion').then(r => setCodigo(c => ({ ...c, ...r }))).catch(() => {}); }, []);
  async function generarCodigo(event) {
    event.preventDefault();
    setEstado({ ocupado: true, error: '', listo: '' });
    try {
      const r = await api('/auth/codigo-recuperacion', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ actual: datos.actual }) });
      setCodigo({ tiene: true, creado: new Date().toISOString(), nuevo: r.codigo, copiado: false });
      setEstado({ ocupado: false, error: '', listo: r.mensaje });
      setDatos({ actual: '', nueva: '', repetir: '' });
    } catch (err) { setEstado({ ocupado: false, error: err.message, listo: '' }); }
  }
  function cambiarModo(codigoActivo) {
    setModoCodigo(codigoActivo);
    setEstado({ ocupado: false, error: '', listo: '' });
    setDatos({ actual: '', nueva: '', repetir: '' });
    setCodigo(c => ({ ...c, nuevo: '', copiado: false }));
  }
  const primerCampo = useRef(null);
  useEffect(() => {
    primerCampo.current?.focus();
    const escape = e => { if (e.key === 'Escape') cerrar(); };
    window.addEventListener('keydown', escape);
    return () => window.removeEventListener('keydown', escape);
  }, []);
  async function enviar(event) {
    event.preventDefault();
    if (datos.nueva !== datos.repetir) { setEstado({ ocupado: false, error: 'Las dos contraseñas nuevas no coinciden.', listo: '' }); return; }
    setEstado({ ocupado: true, error: '', listo: '' });
    try {
      const r = await api('/auth/clave', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ actual: datos.actual, nueva: datos.nueva }) });
      setEstado({ ocupado: false, error: '', listo: r.mensaje });
      setDatos({ actual: '', nueva: '', repetir: '' });
    } catch (err) { setEstado({ ocupado: false, error: err.message, listo: '' }); }
  }
  const campo = (clave, etiqueta, extra = {}) => <label>{etiqueta}<input type="password" required value={datos[clave]}
    onChange={e => setDatos({ ...datos, [clave]: e.target.value })} {...extra} /></label>;
  if (modoCodigo) return <div className="fondo-modal" onMouseDown={e => { if (e.target === e.currentTarget) cerrar(); }}>
    <form className="panel modal-clave" role="dialog" aria-modal="true" aria-labelledby="titulo-codigo" onSubmit={generarCodigo}>
      <div className="fila"><h2 id="titulo-codigo"><Icono nombre="password" />Código de recuperación</h2><button type="button" onClick={cerrar} aria-label="Cerrar">✕</button></div>
      <p className="suave">Si algún día olvidas tu contraseña, con tu correo y este código podrás poner una nueva desde «¿Olvidaste tu contraseña?», sin depender del administrador. Sirve una sola vez.</p>
      {codigo.nuevo ? <>
        <p className="codigo-recuperacion" aria-label="Tu código de recuperación">{codigo.nuevo}</p>
        <p className="aviso">Anótalo o imprímelo y guárdalo en un lugar seguro: <strong>no se volverá a mostrar</strong>. Quien lo tenga junto con tu correo puede cambiar tu contraseña.</p>
        <div className="acciones">
          <button type="button" onClick={() => navigator.clipboard?.writeText(codigo.nuevo).then(() => setCodigo(c => ({ ...c, copiado: true })))}><Icono nombre="content_copy" />{codigo.copiado ? 'Copiado' : 'Copiar'}</button>
          <button type="button" onClick={() => window.print()}><Icono nombre="print" />Imprimir</button>
          <button type="button" className="primario" onClick={cerrar}>Ya lo guardé</button></div>
      </> : <>
        <p className={codigo.tiene ? 'destino' : 'aviso'} role="status">{codigo.tiene
          ? 'Ya tienes un código generado' + (codigo.creado ? ' el ' + new Date(codigo.creado).toLocaleDateString('es-PE') : '') + '. Si generas otro, el anterior deja de servir.'
          : 'Aún no tienes un código de recuperación. Genéralo ahora, mientras recuerdas tu contraseña.'}</p>
        {campo('actual', 'Tu contraseña actual', { autoComplete: 'current-password', autoFocus: true })}
        {estado.error && <p className="error" role="alert">{estado.error}</p>}
        <div className="acciones"><button type="button" onClick={() => cambiarModo(false)}>Volver</button>
          <button className="primario" disabled={estado.ocupado}>{estado.ocupado ? 'Generando…' : codigo.tiene ? 'Generar un código nuevo' : 'Generar código'}</button></div>
      </>}
    </form>
  </div>;
  return <div className="fondo-modal" onMouseDown={e => { if (e.target === e.currentTarget) cerrar(); }}>
    <form className="panel modal-clave" role="dialog" aria-modal="true" aria-labelledby="titulo-clave" onSubmit={enviar}>
      <div className="fila"><h2 id="titulo-clave"><Icono nombre="key" />Cambiar contraseña</h2><button type="button" onClick={cerrar} aria-label="Cerrar">✕</button></div>
      <p className="suave">Usa al menos 10 caracteres, con letras y números, y que no contenga tu nombre ni tu correo.</p>
      {campo('actual', 'Contraseña actual', { autoComplete: 'current-password', ref: primerCampo })}
      {campo('nueva', 'Nueva contraseña', { autoComplete: 'new-password', minLength: 10 })}
      {campo('repetir', 'Repite la nueva contraseña', { autoComplete: 'new-password', minLength: 10 })}
      {estado.error && <p className="error" role="alert">{estado.error}</p>}
      {estado.listo && <p className="destino" role="status">{estado.listo}</p>}
      <div className="acciones"><button type="button" onClick={cerrar}>{estado.listo ? 'Cerrar' : 'Cancelar'}</button>
        <button className="primario" disabled={estado.ocupado}>{estado.ocupado ? 'Guardando…' : 'Cambiar contraseña'}</button></div>
      <button type="button" className="enlace-codigo" onClick={() => cambiarModo(true)}><Icono nombre="password" />
        <span><strong>¿Y si olvido mi contraseña?</strong> {codigo.tiene ? 'Ya tienes un código de recuperación. Puedes generar otro.' : 'Genera tu código de recuperación.'}</span></button>
    </form>
  </div>;
}
