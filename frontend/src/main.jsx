import ProteccionInterfaz from './ProteccionInterfaz';
import React, { useEffect, useMemo, useRef, useState } from 'react';
import { createRoot } from 'react-dom/client';
import '@fontsource/instrument-sans/400.css';
import '@fontsource/instrument-sans/500.css';
import '@fontsource/instrument-sans/600.css';
import '@fontsource/instrument-sans/700.css';
import 'material-symbols/outlined.css';
import './styles.css';
import { plural } from './texto';
import './ux.css';
import './diseno.css';
import './tema.css';
import './acceso.css';
import './interior.css';
import './completo.css';
import './pulido.css';
import { Gestion, Historial, CargasServidor, ROLES } from './Gestion';
import Perfil from './Perfil';
import Notificaciones from './Notificaciones';
import NombreDocumento from './NombreDocumento';
import { PanelIA, AsistenteArchivo } from './Inteligencia';

// Respaldo mientras carga la sesión; la lista oficial llega del servidor (tabla tipos_documentales).
const tiposPredeterminados = ['Carta', 'Memorando múltiple', 'Memorando', 'Informe', 'Oficio', 'Resolución', 'Acuerdo', 'Contrato', 'Otro'];
const seccionesDocumentales = [
  ['Correspondencia', [['Carta', 'Cartas'], ['Oficio', 'Oficios'], ['Memorando', 'Memorandos'], ['Memorando múltiple', 'Memorandos múltiples']]],
  ['Decisiones y resoluciones', [['Acuerdo', 'Acuerdos'], ['Resolución', 'Resoluciones']]],
  ['Informes y contratos', [['Informe', 'Informes'], ['Contrato', 'Contratos']]],
];
const etiquetasCarpeta = new Map([...seccionesDocumentales.flatMap(([, carpetas]) => carpetas), ['Otro', 'Otros documentos']]);
const movimientos = ['Recibido', 'Emitido'];
const pantallas = [
  ['inicio', 'Inicio', 'dashboard'],
  ['carga', 'Carga y revisión', 'upload_file'],
  ['asistente', 'Consultar con IA', 'auto_awesome'],
];
// Una línea bajo cada sección del menú: dice para qué sirve sin tener que entrar.
const DESCRIPCION_PANTALLA = {
  inicio: 'Resumen y búsqueda', carga: 'Sube PDF y aprueba fichas',
  asistente: 'Pregunta con tus palabras', gestion: 'Usuarios y respaldos', perfil: 'Mi cuenta y actividad',
};
const iniciales = nombre => String(nombre || '?').trim().split(/\s+/).filter(Boolean).slice(0, 2).map(p => p[0]).join('').toUpperCase() || '?';
const campos = [
  ['tipo', 'Tipo documental', 'tipos'], ['numero', 'Número'], ['anio', 'Año'],
  ['siglas', 'Siglas'], ['fecha', 'Fecha'], ['movimiento', 'Movimiento', movimientos],
  ['remitente', 'Remitente'], ['destinatario', 'Destinatario'],
  ['presentado_por', 'Presentado por'], ['ubicacion_fisica', 'Ubicación física'],
  ['asunto', 'Asunto'],
];
const requeridos = ['tipo', 'numero', 'anio', 'asunto', 'movimiento'];
const TIPOS_CON_DESTINATARIO = ['carta', 'carta multiple', 'memorando', 'memorando multiple', 'oficio', 'informe',
  'conformidad de servicio', 'conformidad de compra'];
const sinTildes = texto => String(texto || '').normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase().trim();
function saludo() {
  const hora = Number(new Date().toLocaleString('en-US', { hour: 'numeric', hour12: false, timeZone: 'America/Lima' }));
  return hora < 12 ? 'Buenos días' : hora < 19 ? 'Buenas tardes' : 'Buenas noches';
}
const MESES_CORTOS = ['ene', 'feb', 'mar', 'abr', 'may', 'jun', 'jul', 'ago', 'set', 'oct', 'nov', 'dic'];
function fechaLegible(iso) {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(iso));
  return m ? `${Number(m[3])} ${MESES_CORTOS[Number(m[2]) - 1]} ${m[1]}` : String(iso);
}
const filtrosIniciales = { q: '', numero: '', rol: '', anio: '', tipo: '', movimiento: '', mes: '', desde: '', hasta: '' };
const MESES = ['enero','febrero','marzo','abril','mayo','junio','julio','agosto','septiembre','octubre','noviembre','diciembre'];
// El mes (AAAA-MM) se envía como el rango de fechas de ese mes; el servidor filtra por la fecha del documento.
function criteriosParaServidor(criterios) {
  const { mes, ...resto } = criterios;
  if (!mes) return resto;
  const [anio, numeroMes] = mes.split('-').map(Number);
  const ultimo = new Date(anio, numeroMes, 0).getDate();
  return { ...resto, desde: `${mes}-01`, hasta: `${mes}-${String(ultimo).padStart(2, '0')}` };
}
function nombreMes(mes) { const [anio, n] = mes.split('-'); return `${MESES[Number(n) - 1]} de ${anio}`; }
const fechaCorta = valor => valor.split('-').reverse().join('/');
const nombre = doc => doc.nombre || doc.original;
const ruta = niveles => ['Archivo de Gerencia', ...niveles].join(' / ');

function permitirSalida() { return window.dispatchEvent(new Event('archivo-salir', { cancelable: true })); }

const nombresCampo = {
  tipo: 'Tipo documental', numero: 'Número', anio: 'Año', siglas: 'Siglas', fecha: 'Fecha', asunto: 'Asunto',
  movimiento: 'Movimiento', remitente: 'Remitente', destinatario: 'Destinatario', presentado_por: 'Presentado por',
  ubicacion_fisica: 'Ubicación física', correo: 'Correo', clave: 'Contraseña', nombre: 'Nombre', observacion: 'Motivo',
};
const mensajesEstado = {
  413: 'El archivo es demasiado grande.', 429: 'Demasiados intentos. Espera unos minutos.',
  502: 'No hay conexión con el servidor. Verifica que el backend esté encendido.',
  503: 'El servidor no está disponible en este momento. Inténtalo en unos segundos.',
};
function mensajeValidacion(item) {
  const campo = nombresCampo[item.loc?.at(-1)];
  let texto = String(item.msg || '').replace(/^Value error, /, '');
  if (item.type === 'string_pattern_mismatch') texto = 'tiene un formato no válido';
  else if (item.type === 'missing') texto = 'es obligatorio';
  else if (item.type?.startsWith('string_too_short')) texto = 'es demasiado corto';
  else if (item.type?.startsWith('string_too_long')) texto = 'es demasiado largo';
  else if (item.type === 'date_from_datetime_parsing' || item.type === 'date_parsing') texto = 'no es una fecha válida';
  return campo ? campo + ': ' + texto : texto;
}

async function api(path, options = {}) {
  const headers = new Headers(options.headers);
  const response = await fetch('/api' + path, { ...options, headers, credentials: 'same-origin' });
  if (!response.ok) {
    if (response.status === 401 && !path.startsWith('/auth/')) window.dispatchEvent(new Event('sesion-vencida'));
    const data = await response.json().catch(() => ({}));
    const error = new Error(typeof data.detail === 'string' ? data.detail :
      Array.isArray(data.detail) ? data.detail.map(mensajeValidacion).join(' · ') :
      mensajesEstado[response.status] || 'No se pudo completar la operación (' + response.status + ').');
    error.status = response.status;
    throw error;
  }
  const tipo = response.headers.get('content-type') || '';
  // PDF, imágenes y hojas de Excel llegan como archivo; lo demás es JSON.
  return tipo.startsWith('application/pdf') || tipo.startsWith('image/') || tipo.includes('spreadsheetml') ? response.blob() : response.json();
}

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

function Login({ alIngresar }) {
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

const sinVisorPDF = () => navigator.pdfViewerEnabled === false ||
  /Android|iPhone|iPad|iPod|Mobile/i.test(navigator.userAgent) || window.matchMedia('(max-width: 700px)').matches;

function VisorImagenes({ doc, pagina, descargar }) {
  const [actual, setActual] = useState(pagina || 1);
  const [imagen, setImagen] = useState({ url: '', total: 0, error: '' });
  useEffect(() => { if (pagina) setActual(pagina); }, [pagina]);
  useEffect(() => {
    let activa = true;
    let objeto;
    setImagen(prev => ({ ...prev, url: '', error: '' }));
    fetch('/api/documentos/' + doc.id + '/paginas/' + actual, { credentials: 'same-origin' }).then(async r => {
      if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || 'No se pudo mostrar la página.');
      const total = Number(r.headers.get('X-Total-Paginas')) || 0;
      objeto = URL.createObjectURL(await r.blob());
      if (activa) setImagen({ url: objeto, total, error: '' });
    }).catch(err => { if (activa) setImagen(prev => ({ ...prev, error: err.message })); });
    return () => { activa = false; if (objeto) URL.revokeObjectURL(objeto); };
  }, [doc.id, actual]);
  return <div className="visor visor-imagenes">
    <div className="fila visor-barra">{descargar}
      <div className="acciones" role="group" aria-label="Páginas del PDF">
        <button type="button" disabled={actual <= 1} onClick={() => setActual(n => n - 1)}>Anterior</button>
        <small aria-live="polite">Página {actual}{imagen.total ? ' de ' + imagen.total : ''}</small>
        <button type="button" disabled={Boolean(imagen.total) && actual >= imagen.total} onClick={() => setActual(n => n + 1)}>Siguiente</button>
      </div>
    </div>
    {imagen.error ? <p className="error" role="alert">{imagen.error}</p> : imagen.url ?
      <img src={imagen.url} alt={'Página ' + actual + ' de ' + nombre(doc)} /> : <p role="status">Cargando página…</p>}
  </div>;
}

function Visor({ doc, pagina }) {
  const [url, setUrl] = useState('');
  const [error, setError] = useState('');
  const [imagenes] = useState(sinVisorPDF);
  useEffect(() => {
    let activa = true;
    let objeto;
    api('/documentos/' + doc.id + '/pdf').then(blob => {
      if (activa) {
        objeto = URL.createObjectURL(blob);
        setUrl(objeto);
      }
    }).catch(err => { if (activa) setError(err.message); });
    return () => {
      activa = false;
      if (objeto) URL.revokeObjectURL(objeto);
    };
  }, [doc.id]);
  if (error) return <p className="error" role="alert">{error}</p>;
  if (!url) return <p role="status">Abriendo PDF…</p>;
  if (imagenes) return <VisorImagenes doc={doc} pagina={pagina} descargar={<a href={url} download={nombre(doc)}>Descargar PDF</a>} />;
  return <div className="visor"><a href={url} download={nombre(doc)}>Descargar {nombre(doc)}</a>
    <iframe src={pagina ? url + '#page=' + pagina : url} title={nombre(doc)} /></div>;
}

function DocumentosVinculados({ doc, abrir }) {
  const [adjuntos, setAdjuntos] = useState([]);
  const [error, setError] = useState('');
  useEffect(() => {
    if (doc.estado === 'vinculado') return;
    const controlador = new AbortController();
    api('/documentos/' + doc.id + '/vinculados', { signal: controlador.signal })
      .then(setAdjuntos)
      .catch(err => { if (!controlador.signal.aborted) setError(err.message); });
    return () => controlador.abort();
  }, [doc.id, doc.estado]);
  if (error) return <p className="aviso" role="status">No se pudieron consultar los documentos vinculados.</p>;
  if (!adjuntos.length) return null;
  return <section className="adjuntos-documento">
    <h3>Documentos vinculados</h3>
    <ul>{adjuntos.map(adjunto => <li key={adjunto.id} className="fila">
      <div><strong>{adjunto.relacion}</strong><p className="suave">{adjunto.original}</p></div>
      <button type="button" onClick={() => abrir(adjunto)}>Ver PDF</button>
    </li>)}</ul>
  </section>;
}

function DocumentoModal({ doc, cerrar, abrir, editar, renombrar, alRenombrar }) {
  const [paginaIA,setPaginaIA]=useState(doc._paginaInicial || null);
  useEffect(()=>{setPaginaIA(doc._paginaInicial || null);},[doc._paginaInicial]);
  useEffect(() => {
    const dialogo = document.getElementById('visor-documento');
    dialogo.showModal();
    return () => dialogo.close();
  }, []);
  return <dialog id="visor-documento" aria-labelledby="titulo-pdf" onCancel={cerrar}>
    <div className="fila"><h2 id="titulo-pdf">{nombre(doc)}</h2><button onClick={cerrar}>Cerrar</button></div>
    {(doc.avisos || []).map(aviso => <p className="aviso" key={aviso}>{aviso}</p>)}
    <NombreDocumento api={api} documento={doc} permitido={renombrar} alGuardar={alRenombrar} />
    <PanelIA api={api} documento={doc} puedeAplicar={Boolean(editar)} alAplicar={(ficha,nombre)=>editar?.({...doc,_ia_aplicar:ficha,_ia_nombre:nombre})} alFuente={pagina=>setPaginaIA(pagina)}/>
    {editar && doc.estado === 'aprobado' && <button onClick={() => editar(doc)}>Corregir ficha</button>}
    <Historial api={api} id={doc.id} />
    <DocumentosVinculados doc={doc} abrir={abrir} />
    <Visor doc={doc} pagina={paginaIA} />
  </dialog>;
}

function CambiarClave({ cerrar }) {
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

// Fichas ya archivadas a las que les falta la fecha o el destinatario (el OCR no pudo leerlos).
function FichasIncompletas({ corregir, recarga }) {
  const [datos, setDatos] = useState(null);
  const [todas, setTodas] = useState(false);
  useEffect(() => { api('/documentos?incompletas=true&pagina=1&limite=100').then(setDatos).catch(() => setDatos(null)); }, [recarga]);
  // Un servidor sin este filtro (backend aún no reiniciado) devuelve documentos sin «faltantes»: no se muestra nada.
  const items = Array.isArray(datos?.items) ? datos.items.filter(doc => Array.isArray(doc.faltantes) && doc.faltantes.length) : [];
  if (!items.length || items.length !== datos.items.length) return null;
  return <div className="fichas-incompletas">
    <div className="encabezado-seccion"><h2 id="incompletas-inicio"><Icono nombre="edit_note" />Fichas incompletas <span className="menu-contador">{datos.total}</span></h2></div>
    <p className="suave">Archivadas sin fecha o sin destinatario. Ábrelas, busca el dato en el PDF y completa la ficha.</p>
    <ul className="cola-inicio">{items.slice(0, todas ? 100 : 5).map(doc => <li key={doc.id}>
      <button type="button" onClick={() => corregir(doc)}>
        <Icono nombre="edit_note" /><span>{doc.nombre || doc.original}<small>Falta {doc.faltantes.join(' y ')}</small></span><span className="accion-revisar">Completar →</span>
      </button>
    </li>)}</ul>
    {items.length > 5 && <button type="button" className="enlace" onClick={() => setTodas(!todas)}>{todas ? 'Ver menos' : `Ver las ${items.length}`}</button>}
  </div>;
}

// Marca en el texto las palabras buscadas, sin distinguir tildes ni mayúsculas.
const letraBase = c => { const b = c.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase(); return b.length === 1 ? b : c.toLowerCase(); };
function Resaltado({ texto, palabras }) {
  const valor = String(texto ?? '');
  if (!palabras?.length || !valor) return valor;
  const base = [...valor].map(letraBase).join('');
  if (base.length !== valor.length) return valor;
  const marcas = new Array(valor.length).fill(false);
  for (const palabra of palabras) {
    for (let i = base.indexOf(palabra); i >= 0; i = base.indexOf(palabra, i + 1)) marcas.fill(true, i, i + palabra.length);
  }
  const partes = [];
  for (let i = 0; i < valor.length;) {
    let j = i; while (j < valor.length && marcas[j] === marcas[i]) j++;
    partes.push(marcas[i] ? <mark key={i}>{valor.slice(i, j)}</mark> : valor.slice(i, j)); i = j;
  }
  return partes;
}
const palabrasResaltables = q => [...new Set(String(q || '').split(/[^\p{L}\p{N}]+/u).map(p => [...p].map(letraBase).join('')).filter(p => p.length >= 3))];

function Registros({ docs, abrir, carpeta, destacado, resaltar, vacio = 'No hay documentos para mostrar.' }) {
  const [vista, setVista] = useState('lista');
  if (!docs.length) return <p className="vacio">{vacio}</p>;
  return <div className={'coleccion-documentos vista-' + vista}>
    {docs.length > 1 && <div className="herramientas-documentos">
      <small>Documentos PDF</small>
      <div className="selector-vista" role="group" aria-label="Vista de documentos">
        {[['lista', 'view_list', 'Lista'], ['tarjetas', 'grid_view', 'Tarjetas']].map(([valor, icono, etiqueta]) =>
          <button key={valor} type="button" aria-pressed={vista === valor} onClick={() => setVista(valor)}>
            <Icono nombre={icono} />{etiqueta}
          </button>)}
      </div>
    </div>}
    <div className="registros">{docs.map(doc => ({ ...doc, ficha: doc.ficha || {} })).map(doc => <article className={'panel fila registro-documento' + (doc.id === destacado ? ' registro-destacado' : '')} key={doc.id}
    aria-label={doc.id === destacado ? 'Documento seleccionado: ' + nombre(doc) : undefined}
    ref={doc.id === destacado ? elemento => elemento?.scrollIntoView({ block: 'nearest' }) : undefined}>
    <div className="documento-contenido">
      <div className="documento-cabecera"><span className="documento-icono"><Icono nombre="picture_as_pdf" /></span>
        <div><span className={'estado estado-' + String(doc.ficha.movimiento || 'pendiente').toLowerCase()}>{doc.ficha.movimiento || 'Pendiente'}</span>
          <h3><button className="documento-titulo" type="button" onClick={() => abrir(doc)}><Resaltado texto={nombre(doc)} palabras={resaltar} /></button></h3>
        </div>
      </div>
      <p className="documento-asunto"><Resaltado texto={doc.ficha.asunto} palabras={resaltar} /></p>
      <ul className="documento-datos">{[
        ['event', 'Fecha', doc.ficha.fecha && fechaLegible(doc.ficha.fecha)],
        ['person', 'De', doc.ficha.remitente],
        ['send', 'Para', doc.ficha.destinatario && (doc.ficha.destinatario.includes('; ') ? doc.ficha.destinatario.split('; ')[0] + ` y ${doc.ficha.destinatario.split('; ').length - 1} más` : doc.ficha.destinatario)],
        ['badge', 'Presentado por', doc.ficha.presentado_por],
      ].filter(d => d[2]).map(([icono, etiqueta, valor]) => <li key={etiqueta} title={etiqueta + ': ' + valor}><Icono nombre={icono} /><span><span className="visualmente-oculto">{etiqueta}: </span><Resaltado texto={valor} palabras={resaltar} /></span></li>)}</ul>
      {carpeta && doc.carpeta && <p className="ruta-registro"><Icono nombre="folder_open" />{ruta(doc.carpeta)}</p>}
      {doc.ficha.ubicacion_fisica && <p className="ruta-registro"><Icono nombre="inventory_2" />Ubicación física · {doc.ficha.ubicacion_fisica}</p>}
    </div>
    <div className="acciones"><button onClick={() => abrir(doc)}>Ver PDF</button>
      {carpeta && doc.carpeta && <button onClick={() => carpeta(doc.carpeta, doc.id)}>Ver carpeta</button>}
    </div>
  </article>)}</div></div>;
}

// Filas compactas para el inicio: nombre, asunto en una línea, fecha y movimiento; toda la fila abre el PDF.
function ListaCompacta({ docs, abrir, vacio }) {
  if (!docs.length) return <div className="vacio vacio-ilustrado"><Icono nombre="draft" /><p>{vacio}</p></div>;
  return <ul className="lista-reciente">{docs.map(doc => { const ficha = doc.ficha || {}; return <li key={doc.id}>
    <button type="button" onClick={() => abrir(doc)}>
      <span className={'compacta-icono mov-' + String(ficha.movimiento || 'pendiente').toLowerCase()}><Icono nombre="description" /></span>
      <span className="compacta-texto"><strong>{nombre(doc)}</strong><small>{ficha.asunto || 'Sin asunto registrado'}</small></span>
      <span className="compacta-meta">{ficha.fecha && <small>{fechaLegible(ficha.fecha)}</small>}
        {ficha.movimiento && <span className={'estado estado-' + ficha.movimiento.toLowerCase()}>{ficha.movimiento}</span>}</span>
      <Icono nombre="chevron_right" />
    </button></li>; })}</ul>;
}

function ResultadosBusqueda({ docs, abrir, carpeta, servidor, alPagina, ocupado, resaltar }) {
  const [pagina, setPagina] = useState(0);
  const resumen = useRef(null);
  const total = servidor?.total ?? docs.length;
  const ultima = Math.max(0, Math.ceil(total / FILAS_POR_PAGINA) - 1);
  const actual = servidor ? servidor.pagina - 1 : Math.min(pagina, ultima);
  const inicio = actual * FILAS_POR_PAGINA;
  const fin = Math.min(inicio + FILAS_POR_PAGINA, total);

  function cambiarPagina(nueva) {
    if (servidor) alPagina(nueva + 1); else setPagina(nueva);
    resumen.current.focus();
  }

  return <section className="resultados-busqueda" aria-label="Resultados de búsqueda">
    <p ref={resumen} tabIndex={-1} role="status">
      {total > 1 ? `Mostrando ${inicio + 1}–${fin} de ${total} documentos` :
        plural(total, 'documento')}
    </p>
    <Registros docs={servidor ? docs : docs.slice(inicio, fin)} abrir={abrir} carpeta={carpeta} resaltar={resaltar}
      vacio="No se encontraron documentos. Cambia la consulta o limpia los filtros." />
    {ultima > 0 && <nav className="archivos-paginacion fila" aria-label="Páginas de resultados">
      <small>Página {actual + 1} de {ultima + 1}</small>
      <div className="acciones">
        <button type="button" disabled={ocupado || actual === 0} onClick={() => cambiarPagina(actual - 1)}>Anterior</button>
        <button type="button" disabled={ocupado || actual === ultima} onClick={() => cambiarPagina(actual + 1)}>Siguiente</button>
      </div>
    </nav>}
  </section>;
}

function Revision({ doc, docs, abrir, puedeAprobar, puedeEditarNombre, guardar, eliminarDuplicado, tipos = tiposPredeterminados, anioMaximo, anioMinimo }) {
  const [ficha, setFicha] = useState({ siglas: '', fecha: '', remitente: '', destinatario: '', presentado_por: '', ubicacion_fisica: '', ...doc.ficha, ...doc._ia_aplicar });
  const [campo, setCampo] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [observacion, setObservacion] = useState('');
  const [motivoManual, setMotivoManual] = useState(false);
  const [confirmar, setConfirmar] = useState(false);
  const [confirmarIncompleta, setConfirmarIncompleta] = useState(false);
  const [busquedaFaltantes, setBusquedaFaltantes] = useState({ estado: 'inactiva' });
  const [nombreManual, setNombreManual] = useState(doc._ia_nombre || doc.nombre_personalizado || '');
  const [paginaIA,setPaginaIA]=useState(null);
  const formularioFicha=useRef(null);
  const [catalogos, setCatalogos] = useState({ ubicaciones_fisicas: [] });
  const correccion = doc.estado === 'aprobado';
  const codigo = [ficha.numero, ficha.anio, ficha.siglas].filter(Boolean).join('-');
  const [lectura, setLectura] = useState({ documento: doc, estado: 'leyendo' });
  const [intento, setIntento] = useState(0);
  const editados = useRef(new Set(Object.keys(doc._ia_aplicar || {})));
  const guardada = useRef(false);
  const baseFicha = useRef(null);
  const [modificada, setModificada] = useState(Boolean(doc._ia_aplicar || doc._ia_nombre));
  const hayCambios = modificada || Boolean(baseFicha.current && (JSON.stringify(ficha) !== baseFicha.current || observacion || confirmar || nombreManual !== (doc.nombre_personalizado || '')));
  useEffect(() => {
    const salir = event => {
      if (!hayCambios || guardada.current) return;
      if (event.type === 'beforeunload') { event.preventDefault(); event.returnValue = ''; }
      else if (!window.confirm('Tienes cambios sin guardar en la ficha. ¿Salir y descartarlos?')) event.preventDefault();
    };
    window.addEventListener('beforeunload', salir);
    window.addEventListener('archivo-salir', salir);
    return () => { window.removeEventListener('beforeunload', salir); window.removeEventListener('archivo-salir', salir); };
  }, [hayCambios]);
  useEffect(() => { api('/gestion/catalogos').then(setCatalogos).catch(() => {}); }, []);
  // Fecha o destinatario vacíos (ficha aprobada, o pendiente ya leída): se buscan en el PDF con lecturas
  // más costosas (sello encima, IA visual local) y se proponen. No se guarda nada sin que la persona lo revise.
  const listaParaBuscar = correccion || lectura.estado === 'lista';
  useEffect(() => {
    if (!puedeAprobar || !listaParaBuscar) return;
    const base = correccion ? doc.ficha : ficha;
    // Lo que ya se confirmó («el documento no indica…») no se vuelve a buscar.
    const confirmados = doc.sin_dato_en_documento?.campos || [];
    const faltaDestinatario = TIPOS_CON_DESTINATARIO.includes(sinTildes(base.tipo)) && !(base.destinatario || '').trim()
      && !confirmados.includes('el destinatario');
    const faltaFecha = !base.fecha && !editados.current.has('fecha') && !confirmados.includes('la fecha');
    if (!faltaFecha && !faltaDestinatario) return;
    const controlador = new AbortController();
    setBusquedaFaltantes({ estado: 'buscando' });
    const anio = !correccion && /^\d{4}$/.test(String(base.anio || '')) ? '?anio=' + base.anio : '';
    api('/documentos/' + doc.id + '/faltantes' + anio, { method: 'POST', signal: controlador.signal }).then(r => {
      const nuevos = Object.fromEntries(Object.entries(r.valores).filter(([campo]) => !editados.current.has(campo)));
      if (Object.keys(nuevos).length) {
        Object.keys(nuevos).forEach(campo => editados.current.add(campo));
        setFicha(actual => ({ ...actual, ...nuevos }));
        setLectura(actual => ({ ...actual, documento: { ...actual.documento, evidencia: { ...actual.documento.evidencia, ...r.evidencia } } }));
        setModificada(true);
        setCampo(Object.keys(nuevos)[0]);
      }
      setBusquedaFaltantes({ estado: 'lista', encontrados: nuevos, faltan: r.siguen_faltando });
    }).catch(err => { if (!controlador.signal.aborted) setBusquedaFaltantes({ estado: 'error', error: err.message }); });
    return () => controlador.abort();
  }, [doc.id, listaParaBuscar]);
  useEffect(() => {
    if (correccion) { baseFicha.current = JSON.stringify(ficha); setLectura({ documento: doc, estado: 'lista' }); return; }
    const controlador = new AbortController();
    setLectura(prev => ({ ...prev, estado: 'leyendo' }));
    api('/documentos/' + doc.id + '/sugerir' + (intento ? '?releer=true' : ''), {
      method: 'POST', signal: controlador.signal,
    }).then(documento => {
      if (controlador.signal.aborted) return;
      setFicha(actual => {
        const completada = { ...actual };
        for (const [clave, valor] of Object.entries(documento.ficha)) {
          if (!editados.current.has(clave)) completada[clave] = valor;
        }
        baseFicha.current = JSON.stringify(completada);
        return completada;
      });
      setLectura({ documento, estado: 'lista' });
    }).catch(err => {
      if (!controlador.signal.aborted) {
        setLectura(prev => ({ ...prev, estado: 'error', error: err.message }));
      }
    });
    return () => controlador.abort();
  }, [doc, intento]);
  // Igual que el servidor (datos_faltantes): la correspondencia y las conformidades van dirigidas a alguien.
  const ausentes = [!ficha.fecha && 'la fecha',
    TIPOS_CON_DESTINATARIO.includes(sinTildes(ficha.tipo)) && !(ficha.destinatario || '').trim() && 'el destinatario'].filter(Boolean);
  // Lo ya confirmado en una revisión anterior no se vuelve a pedir.
  const confirmadosSinDato = ausentes.filter(campo => (doc.sin_dato_en_documento?.campos || []).includes(campo));
  const faltantes = ausentes.filter(campo => !confirmadosSinDato.includes(campo));
  // Motivo de la revisión escrito solo: qué campos cambiaron (antes → ahora) y qué se confirmó en el PDF.
  const motivoAutomatico = (() => {
    const mostrar = (clave, valor) => {
      const texto = String(valor ?? '').trim();
      if (!texto) return '(vacío)';
      if (clave === 'fecha' && /^\d{4}-\d{2}-\d{2}$/.test(texto)) return texto.split('-').reverse().join('/');
      return texto.length > 90 ? '«' + texto.slice(0, 87) + '…»' : '«' + texto + '»';
    };
    const cambios = campos.filter(([clave]) => String(doc.ficha[clave] ?? '').trim() !== String(ficha[clave] ?? '').trim())
      .map(([clave, etiqueta]) => `${etiqueta}: ${mostrar(clave, doc.ficha[clave])} → ${mostrar(clave, ficha[clave])}`);
    const desdePdf = Object.keys(busquedaFaltantes.encontrados || {}).filter(clave => ficha[clave] === busquedaFaltantes.encontrados[clave]);
    const partes = [];
    if (cambios.length) partes.push('Corrección verificada en el PDF. ' + cambios.join('; ') + '.');
    if (desdePdf.length) partes.push('Leído del PDF y comparado con el documento: ' + desdePdf.map(c => (campos.find(([k]) => k === c) || [c, c])[1].toLowerCase()).join(', ') + '.');
    if (nombreManual && nombreManual !== (doc.nombre_personalizado || '')) partes.push(`Nombre del archivo: «${nombreManual}».`);
    if (faltantes.length && confirmarIncompleta) partes.push(`Se revisó el PDF: el documento no indica ${faltantes.join(' ni ')}.`);
    return partes.join(' ');
  })();
  useEffect(() => { if (correccion && !motivoManual) setObservacion(motivoAutomatico); }, [motivoAutomatico, motivoManual, correccion]);
  const propuesta = ficha.tipo && ficha.numero && ficha.anio ? (ficha.tipo.toUpperCase() + ' N° ' + codigo + '.pdf').replace(/[<>:"/\\|?*]/g, '-') : '';
  const evidencia = lectura.documento.evidencia[campo];
  const [coincidencias,setCoincidencias]=useState([]);
  useEffect(()=>{
    if(!ficha.tipo || !ficha.numero || !ficha.anio){setCoincidencias([]);return;}
    const c=new AbortController();
    const timer=setTimeout(()=>{const q=new URLSearchParams({numero:ficha.numero,anio:String(ficha.anio),tipo:ficha.tipo,pagina:'1',limite:'100'});api('/documentos?'+q,{signal:c.signal}).then(r=>setCoincidencias(r.items.filter(d=>d.id!==doc.id && (d.ficha.siglas||'').toLowerCase()===(ficha.siglas||'').trim().toLowerCase()))).catch(()=>{if(!c.signal.aborted)setCoincidencias([]);});},250);
    return ()=>{clearTimeout(timer);c.abort();};
  },[ficha.tipo,ficha.numero,ficha.anio,ficha.siglas,doc.id]);
  async function aprobar(event) {
    event.preventDefault();
    setBusy(true);
    setError('');
    guardada.current = true;
    try { await guardar(doc, { ...ficha, anio: Number(ficha.anio), fecha: ficha.fecha || null,
      version: lectura.documento.version ?? 0, observacion, confirmar_discrepancia: confirmar, nombre_documento: nombreManual,
      ...(faltantes.length > 0 && confirmarIncompleta ? { confirmar_incompleta: true } : {}) }); }
    catch (err) { guardada.current = false; setError(err.message); }
    finally { setBusy(false); }
  }
  return <><details className="ayuda-ia"><summary><Icono nombre="auto_awesome" /><span>Ayuda con IA<small>Consultar sugerencias, resumir o preguntar sobre este documento</small></span></summary><PanelIA api={api} documento={lectura.documento} puedeAplicar={puedeEditarNombre} alFuente={pagina=>setPaginaIA(pagina)} alAplicar={(valores,nombre)=>{Object.keys(valores).forEach(k=>editados.current.add(k));setFicha(actual=>({...actual,...valores}));if(nombre)setNombreManual(nombre);formularioFicha.current?.scrollIntoView({behavior:'smooth',block:'start'});}}/></details><section className="revision">
    <article className="panel">
      <h3>PDF original</h3><p className="ruta">{doc.origen}</p>
      <DocumentosVinculados doc={doc} abrir={abrir} />
      <Visor doc={doc} pagina={paginaIA || evidencia?.pagina} />
      <div className="evidencia" aria-live="polite">{evidencia ? <>
        <strong>{evidencia.pagina ? 'Página ' + evidencia.pagina + ' · ' + (evidencia.origen || 'Texto detectado') : evidencia.origen}</strong><p><mark>{evidencia.linea}</mark></p>
      </> : <p>Selecciona un campo para consultar el texto de origen, cuando esté disponible.</p>}</div>
    </article>
    <form ref={formularioFicha} className="panel" onSubmit={aprobar}>
      <p className="guia-ficha">Compara los datos con el PDF. Los campos con * son obligatorios.</p>
      {hayCambios && <p className="cambios-ficha" role="status">Hay cambios sin guardar</p>}
      <div className="fila"><h3>{correccion ? 'Corregir ficha aprobada' : 'Ficha sugerida'}</h3>
        {!correccion && <button type="button" disabled={busy || lectura.estado === 'leyendo'} onClick={() => setIntento(n => n + 1)}>Volver a leer PDF</button>}
      </div>
      {lectura.estado === 'leyendo' && <p className="suave" role="status">Leyendo el PDF para completar la ficha…</p>}
      {busquedaFaltantes.estado === 'buscando' && <p className="suave" role="status">Buscando en el PDF los datos que faltan… (puede tardar unos segundos)</p>}
      {busquedaFaltantes.estado === 'lista' && Object.keys(busquedaFaltantes.encontrados).length > 0 && <p className="destino" role="status">
        Se encontró en el PDF: {Object.entries(busquedaFaltantes.encontrados).map(([campo, valor]) => campo === 'fecha' ? 'fecha ' + String(valor).split('-').reverse().join('/') : campo + ' «' + String(valor).slice(0, 80) + '»').join('; ')}. Compáralo con el PDF antes de guardar.</p>}
      {busquedaFaltantes.estado === 'lista' && busquedaFaltantes.faltan?.length > 0 && <p className="aviso">No se pudo leer {busquedaFaltantes.faltan.join(' ni ')} en el PDF (sello encima o escaneo borroso). Escríbelo mirando el documento.</p>}
      {busquedaFaltantes.estado === 'error' && <p className="aviso" role="alert">No se pudo volver a leer el PDF: {busquedaFaltantes.error}</p>}
      {lectura.estado === 'error' && <p className="aviso" role="alert">{lectura.error}</p>}
      {lectura.documento.avisos.map(aviso => <p className="aviso" key={aviso}>{aviso}</p>)}
      {lectura.documento.sugerencia_nombre?.titulo && !ficha.tipo ? <p className="destino">Se identificó el título del documento. Puedes guardarlo con «Editar nombre» sin inventar un código municipal.</p> : lectura.documento.campos_por_verificar?.length > 0 && <p className="aviso">Verifica estos campos: {lectura.documento.campos_por_verificar.join(', ')}. Completa únicamente información verificable.</p>}
      <div className="destino">
        <NombreDocumento api={api} documento={lectura.documento} sugerido={propuesta} borrador={nombreManual || undefined} permitido={puedeEditarNombre} deshabilitado={busy || lectura.estado === 'leyendo'} alEditar={setNombreManual} alProcesar={setBusy} alGuardar={guardado => setLectura({documento:guardado,estado:'lista'})} />
        <p>{ficha.anio && ficha.tipo && ficha.movimiento ? ruta([ficha.anio, ficha.tipo, ficha.movimiento === 'Emitido' ? 'Emitidos' : 'Recibidos']) : 'Completa año, tipo y movimiento para ver el destino.'}</p>
      </div>
      <div className="campos">{campos.map(([key, label, opciones]) => {
        const choices = opciones === 'tipos' ? tipos : opciones;
        const props = {
          'aria-label': label,
          value: ficha[key] ?? '', required: requeridos.includes(key),
          list: key === 'ubicacion_fisica' ? 'ubicaciones-disponibles' : undefined,
          onFocus: () => {setCampo(key);setPaginaIA(null);}, onChange: e => {
            setModificada(true);
            editados.current.add(key);
            setFicha({ ...ficha, [key]: e.target.value });
          },
        };
        return <React.Fragment key={key}>{({tipo:'Identificación del documento',remitente:'Personas y ubicación',asunto:'Contenido'})[key] && <h4 className="grupo-campos">{({tipo:'Identificación del documento',remitente:'Personas y ubicación',asunto:'Contenido'})[key]}</h4>}<label className={key === 'asunto' || (key === 'destinatario' && (ficha.destinatario || '').includes('; ')) ? 'ancho' : ''}><span className="etiqueta-campo">{label}{requeridos.includes(key) && <span className="obligatorio" aria-hidden="true">&nbsp;*</span>}</span>
          {key === 'asunto' ? <><textarea {...props} rows={3} maxLength={500} placeholder="Se completa desde el PDF cuando se identifica el asunto." /><small className="suave">Asunto extraído del documento; comprueba el texto antes de guardar.</small>
            <div className="verificacion-asunto">
              {ficha.asunto && lectura.documento.evidencia.asunto?.contextual && <p className="aviso">Se completó automáticamente con un extracto de VISTO. Es una sugerencia de contexto: comprueba si corresponde al asunto; la decisión no aparece en las páginas disponibles.</p>}
              {!ficha.asunto && <p className="aviso">No se identificó el asunto en las páginas disponibles. En acuerdos y resoluciones debe comprobarse la parte resolutiva; no se usarán los considerandos como asunto.</p>}
              {ficha.asunto && lectura.documento.evidencia.asunto && <small>Fuente: {lectura.documento.evidencia.asunto.origen || 'Etiqueta ASUNTO'} · Página {lectura.documento.evidencia.asunto.pagina || 1}</small>}
              <button type="button" onClick={()=>{setCampo('asunto');setPaginaIA(lectura.documento.evidencia.asunto?.pagina || 1);}}>Verificar asunto en el PDF</button>
              {!ficha.asunto && <button type="button" disabled={busy || lectura.estado==='leyendo'} onClick={()=>{editados.current.delete('asunto');setIntento(n=>n+1);}}>Volver a reconocer el asunto</button>}
            </div></> : key === 'destinatario' && (ficha.destinatario || '').includes('; ') ? <><textarea {...props} rows={Math.min(8, (ficha.destinatario || '').split('; ').length + 1)} maxLength={2000} /><small className="suave">{(ficha.destinatario || '').split('; ').length} destinatarios, separados por «; ».</small></> : choices ? <select {...props}><option value="">Seleccionar</option>{choices.map(value => <option key={value}>{value}</option>)}</select>
            : <input {...props} type={key === 'fecha' ? 'date' : key === 'anio' ? 'number' : 'text'} min={key === 'anio' ? anioMinimo || 2023 : undefined} max={key === 'anio' ? anioMaximo || new Date().getFullYear() + 1 : key === 'fecha' ? `${anioMaximo || new Date().getFullYear() + 1}-12-31` : undefined} step={key === 'anio' ? 1 : undefined} placeholder={key === 'anio' ? 'Año del documento' : key === 'ubicacion_fisica' ? 'Indica estante, caja o archivador' : key === 'presentado_por' ? 'Solo si consta en el documento o cargo' : 'Sin dato legible en el documento'} pattern={key === 'numero' ? '[0-9]{1,8}(-[A-Za-z]{1,4})?' : undefined} />}
          {['fecha','remitente','destinatario','presentado_por','ubicacion_fisica'].includes(key) && <small className="suave">{lectura.documento.evidencia[key] ? (lectura.documento.evidencia[key].no_identificado ? lectura.documento.evidencia[key].linea : `Fuente: ${lectura.documento.evidencia[key].origen || 'Texto del PDF'} · Página ${lectura.documento.evidencia[key].pagina || 1}`) : key === 'fecha' ? 'No se encontró una fecha legible en el PDF. Complétala desde el cargo o el expediente, o déjala vacía.' : key === 'ubicacion_fisica' ? 'No consta en el PDF. Selecciona una ubicación del archivo físico.' : key === 'presentado_por' ? 'Solo se completa si el documento identifica expresamente al presentante.' : 'No se encontró una persona o dependencia identificable en el documento.'}</small>}
          {key === 'numero' && lectura.documento.evidencia.numero?.validacion === 'consenso_ocr' && <small className="suave">Encabezado comprobado con {lectura.documento.evidencia.numero.lecturas} lecturas OCR. Puedes contrastarlo seleccionando este campo.</small>}
          {key === 'movimiento' && <small className="suave">Respecto a Gerencia Municipal. {lectura.documento.evidencia.movimiento?.origen || 'Confirma quién emite y quién recibe.'}</small>}
        </label></React.Fragment>;
      })}</div>
      <datalist id="ubicaciones-disponibles">{catalogos.ubicaciones_fisicas.map(u => <option key={u.id} value={u.observaciones || u.codigo}>{u.codigo}</option>)}</datalist>
      {(correccion || (ficha.fecha && String(ficha.fecha).slice(0,4) !== String(ficha.anio))) && <div className="aviso">
        <label>Motivo de la revisión{!correccion && <span className="suave"> (opcional)</span>}<textarea rows={correccion ? 4 : 2} value={observacion} onChange={e => { setMotivoManual(true); setObservacion(e.target.value); }} minLength={correccion ? 10 : undefined} maxLength={2000} required={correccion} placeholder={correccion ? 'Se escribe solo al cambiar un campo. También puedes redactarlo tú.' : 'Opcional: anota lo que verificaste en el PDF.'} />
          {correccion && <small className="suave">{motivoManual ? <>Motivo escrito a mano. <button type="button" className="enlace" onClick={() => setMotivoManual(false)}>Volver al motivo automático</button></> : 'Se completa solo con los cambios de la ficha; puedes editarlo.'}</small>}</label>
        {ficha.fecha && String(ficha.fecha).slice(0,4) !== String(ficha.anio) && <label className="check-linea"><input type="checkbox" checked={confirmar} onChange={e => setConfirmar(e.target.checked)} required />Verifiqué en el PDF que la fecha y el año son correctos aunque no coincidan.</label>}
      </div>}
      {confirmadosSinDato.length > 0 && <p className="destino" role="status">Ya confirmado en una revisión anterior: el documento no indica {confirmadosSinDato.join(' ni ')}. Si lo encuentras en el PDF, puedes escribirlo arriba.</p>}
      {faltantes.length > 0 && <div className="aviso aviso-faltantes" role="status">
        <strong>Falta {faltantes.join(' y ')}.</strong> Búscalo en el PDF (sellos, firma, pie de página) y complétalo arriba.
        <label className="check-linea"><input type="checkbox" checked={confirmarIncompleta} onChange={e => setConfirmarIncompleta(e.target.checked)} required />Revisé el PDF y el documento no indica {faltantes.join(' ni ')}.</label>
      </div>}
      <Historial api={api} id={doc.id} />
      {coincidencias.length > 0 && <div className="aviso aviso-duplicado" role="status">
        <strong>Ya existe un documento con este código.</strong>
        {coincidencias.map(item => <p key={item.id}>{item.nombre ? <b>{item.nombre}</b> : null} {item.ficha.asunto} <button type="button" onClick={() => abrir(item)}>Ver registro</button></p>)}
        {puedeAprobar && doc.estado === 'pendiente' && eliminarDuplicado && <>
          <p className="suave">Si es el mismo papel escaneado otra vez, retíralo: va a la papelera (se puede restaurar) y se abre el siguiente por revisar.</p>
          <button type="button" className="boton-eliminar-duplicado" disabled={busy} onClick={() => eliminarDuplicado(doc, coincidencias[0])}>
            <Icono nombre="delete" />Eliminar duplicado y pasar al siguiente</button>
        </>}
      </div>}
      {puedeAprobar ? <div className="barra-aprobar">
          <small>{ficha.anio && ficha.tipo && ficha.movimiento ? 'Se guardará en ' + ruta([ficha.anio, ficha.tipo, ficha.movimiento === 'Emitido' ? 'Emitidos' : 'Recibidos']) : 'Completa los campos obligatorios'}</small>
          <button className="primario aprobar-ficha" disabled={busy || lectura.estado === 'leyendo'}>{busy ? 'Guardando…' : correccion ? 'Guardar corrección' : 'Aprobar ficha'}</button>
        </div>
        : <p>La ficha está pendiente de aprobación por un revisor.</p>}
      {error && <p className="error" role="alert">{error}</p>}
    </form>
  </section></>;
}

const FILAS_POR_PAGINA = 8;
const estadosLote = [
  ['todos', 'Procesados'],
  ['archivado', 'Archivados'],
  ['revisar', 'Por revisar'],
  ['duplicado', 'Ya estaban'],
  ['error', 'Con errores'],
];
// Un solo estado por PDF: lo que quedó en el archivo, lo que falta revisar y lo que ya existía.
const estadoLote = item => {
  const estado = item.documento?.estado;
  if (item.error) return 'error';
  if (estado === 'aprobado' || estado === 'vinculado') return item.duplicado ? 'duplicado' : 'archivado';
  if (estado === 'pendiente') return 'revisar';
  return item.duplicado ? 'duplicado' : 'revisar';
};

function ListaArchivos({ filas, vacio, compacta = false, ocupado = false }) {
  const [pagina, setPagina] = useState(0);
  const totalPaginas = Math.max(1, Math.ceil(filas.length / FILAS_POR_PAGINA));
  const actual = Math.min(pagina, totalPaginas - 1);
  const inicio = actual * FILAS_POR_PAGINA;
  if (!filas.length) return <p className="vacio">{vacio}</p>;
  return <>
    <ul className={'archivos-lista' + (compacta ? ' lista-compacta' : '')}>{filas.slice(inicio, inicio + FILAS_POR_PAGINA).map(fila => {
      const partes = fila.origen.split(/[\\/]/);
      const archivo = partes.pop();
      return <li key={fila.id}>
        <div className="archivo-identidad"><strong>{compacta && fila.ver ? <button type="button" className="nombre-pdf" onClick={fila.ver}><Icono nombre="description" /><span>{archivo}</span></button> : archivo}</strong>
          {!compacta && partes.length > 0 && <small>{partes.join(' / ')}</small>}
          {fila.sugerencia && <small>Nombre sugerido: {fila.sugerencia}</small>}
          {fila.detalle && <small className={compacta ? 'motivo-pendiente' : undefined}>{compacta && <strong>Por qué no se archivó: </strong>}{fila.detalle}</small>}
          {fila.error && <small className="archivo-error">{fila.error}</small>}
        </div>
        {!compacta && <span className={'archivo-estado ' + fila.estado}>{fila.etiqueta}</span>}
        {(fila.ver || fila.abrir || fila.eliminar) && <div className="acciones archivo-acciones">
          {fila.ver && !compacta && <button type="button" onClick={fila.ver}>Ver PDF</button>}
          {fila.abrir && <button type="button" onClick={fila.abrir}>{fila.accion}</button>}{fila.eliminar && <button type="button" className="boton-eliminar" onClick={fila.eliminar}>Eliminar</button>}
        </div>}
      </li>;
    })}</ul>
    {totalPaginas > 1 && <div className="archivos-paginacion fila" role="group" aria-label="Páginas de archivos">
      <small aria-live="polite">{inicio + 1}–{Math.min(inicio + FILAS_POR_PAGINA, filas.length)} de {filas.length} archivos</small>
      <div className="acciones">
        <button type="button" disabled={ocupado || actual === 0} onClick={() => setPagina(actual - 1)}>Página anterior</button>
        <button type="button" disabled={actual >= totalPaginas - 1} onClick={() => setPagina(actual + 1)}>Página siguiente</button>
      </div>
    </div>}
  </>;
}

function ResultadoLote({ lote, total, procesando, abrir }) {
  const [filtro, setFiltro] = useState('todos');
  const cantidades = { todos: lote.length, archivado: 0, revisar: 0, duplicado: 0, error: 0 };
  lote.forEach(item => { cantidades[estadoLote(item)] += 1; });
  const filas = lote.map((item, index) => {
    const estado = estadoLote(item);
    const aprobado = item.documento?.estado === 'aprobado';
    const vinculado = item.documento?.estado === 'vinculado';
    return {
      id: index, origen: item.origen, estado, error: item.error,
      detalle: aprobado ? ruta(item.documento.carpeta) : item.documento?.motivo_revision,
      etiqueta: estado === 'error' ? 'Error de carga' : estado === 'duplicado' ? (aprobado || vinculado ? 'Ya estaba archivado' : 'PDF idéntico')
        : aprobado ? 'Archivado' : vinculado ? 'Vinculado' : 'Por revisar',
      accion: aprobado || vinculado ? 'Ver PDF' : 'Revisar ficha',
      abrir: item.documento && (() => abrir(item.documento)),
    };
  }).filter(fila => filtro === 'todos' || fila.estado === filtro);
  return <section className="panel panel-carga">
    <div className="fila"><h2>Resultado del lote</h2>
      <p className="suave" role="status">{procesando ? 'Procesando' : 'Lote completado'} · {lote.length} de {total} PDF · {lote.filter(item => item.documento?.estado === 'aprobado').length} en el archivo</p>
    </div>
    {procesando && <progress aria-label="Progreso de la carga" max={total} value={lote.length} />}
    <div className="filtros-lote" role="group" aria-label="Filtrar resultados del lote">
      {estadosLote.map(([id, label]) => <button key={id} type="button" aria-pressed={filtro === id} onClick={() => setFiltro(id)}>
        {label} <strong>{cantidades[id]}</strong>
      </button>)}
    </div>
    <ListaArchivos key={filtro} filas={filas} vacio={procesando && !lote.length ? 'Esperando el primer resultado…' : 'No hay archivos en esta categoría.'} />
  </section>;
}

function Pendientes({ documentos, ver, revisar, eliminar, clasificar, procesando, vacio = 'No hay PDF pendientes en esta carpeta.' }) {
  const [consulta, setConsulta] = useState('');
  const normalizarTexto = valor => String(valor || '').normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
  const filtrados = documentos.filter(doc => normalizarTexto(doc.origen + ' ' + doc.original).includes(normalizarTexto(consulta.trim())));
  return <section className="panel panel-carga panel-pendientes" tabIndex={-1} aria-label="Documentos pendientes de revisión">
    <div className="fila"><h2>Pendientes de revisión</h2><div className="acciones"><small>{documentos.length} PDF</small>
      {clasificar && documentos.length > 0 && <button type="button" disabled={procesando} onClick={clasificar}>Clasificar pendientes</button>}
    </div></div>
    {documentos.length > 0 && <div className="buscar-pendientes"><Icono nombre="search" /><input type="search" aria-label="Buscar PDF pendiente" placeholder="Buscar un PDF pendiente…" value={consulta} onChange={e => setConsulta(e.target.value)} /><small role="status">{filtrados.length} de {documentos.length}</small></div>}
    <ListaArchivos key={consulta} compacta vacio={consulta ? 'No hay documentos que coincidan con la búsqueda.' : vacio} filas={filtrados.map(doc => ({
      id: doc.id, origen: doc.origen, estado: 'nuevo', etiqueta: 'Pendiente', detalle: doc.motivo_revision, sugerencia: doc.sugerencia_nombre?.nombre,
      ver: () => ver(doc), accion: 'Revisar', abrir: () => revisar(doc), eliminar: eliminar ? () => eliminar(doc) : null,
    }))} />
  </section>;
}

function Icono({ nombre }) {
  return <span className="material-symbols-outlined" aria-hidden="true">{nombre}</span>;
}

function App() {
  const [user, setUser] = useState(undefined);
  const [sesion, setSesion] = useState(null);
  const [pantalla, setPantalla] = useState('inicio');
  const [vistaInicio, setVistaInicio] = useState('resumen');
  const [docs, setDocs] = useState([]);
  const [cambiandoClave, setCambiandoClave] = useState(false);
  const [recientes, setRecientes] = useState([]);
  useEffect(() => {
    try { setRecientes(user?.uid ? JSON.parse(localStorage.getItem('archivo-busquedas-recientes:' + user.uid) || '[]') : []); } catch { setRecientes([]); }
  }, [user?.uid]);
  const [resumenArchivo,setResumenArchivo]=useState({aprobados:0,grupos:[]});
  const totalAprobados = resumenArchivo.aprobados || resumenArchivo.grupos.reduce((n, g) => n + (g.cantidad || 0), 0);
  const [paginaCarpeta,setPaginaCarpeta]=useState(1);
  const [documentosCarpeta,setDocumentosCarpeta]=useState({items:[],total:0});
  const [cargandoCarpeta,setCargandoCarpeta]=useState(false);
  const [pendientes, setPendientes] = useState([]);
  const [aniosGuardados, setAniosGuardados] = useState([]);
  const [creandoAnio, setCreandoAnio] = useState(false);
  const [nuevoAnio, setNuevoAnio] = useState('');
  const [guardandoAnio, setGuardandoAnio] = useState(false);
  const anioActual = new Date().getFullYear();
  const anios = [...new Set([
    ...aniosGuardados,
    ...resumenArchivo.grupos.map(g=>g.anio).filter(anio => anio && anio <= anioActual + 1),
    ...Array.from({ length: Math.max(1, anioActual - 2023 + 1) }, (_, i) => 2023 + i),
    ...[...docs, ...pendientes].map(doc => Number(doc.ficha?.anio)).filter(anio => Number.isInteger(anio) && anio >= 2023 && anio <= anioActual + 1),
  ])].sort((a, b) => b - a);
  const [resultados, setResultados] = useState(null);
  const [versionBusqueda, setVersionBusqueda] = useState(0);
  const [buscando, setBuscando] = useState(false);
  const consultaActual = useRef(null);
  const [filtros, setFiltros] = useState(filtrosIniciales);
  const [niveles, setNiveles] = useState([]);
  const [destacado, setDestacado] = useState(null);
  const [revision, setRevision] = useState(null);
  // Fichas incompletas ya abiertas en esta ronda: al guardar se pasa a la siguiente que no se haya visto.
  const vistasIncompletas = useRef(new Set());
  // Fichas archivadas en esta sesión: una recarga en segundo plano que llegue tarde no las vuelve a listar.
  const archivadasSesion = useRef(new Set());
  const [visor, setVisor] = useState(null);
  const [lote, setLote] = useState([]);
  const [carga, setCarga] = useState({ id: 0, total: 0 });
  const [procesando, setProcesando] = useState(false);
  const [archivosPorEnviar, setArchivosPorEnviar] = useState([]);
  const [progresoEnvio, setProgresoEnvio] = useState({enviados:0,total:0});
  const [seleccionCarga, setSeleccionCarga] = useState(null);
  const [leyendoCarpeta, setLeyendoCarpeta] = useState(false);
  const rutasCarga = useRef(new WeakMap());
  const [movimientoLote, setMovimientoLote] = useState('');
  const [arrastrando, setArrastrando] = useState(false);
  const selectorPDF = useRef(null);
  const selectorCarpeta = useRef(null);
  const [error, setError] = useState('');
  const [aviso, setAviso] = useState('');
  const [ultimoGuardado, setUltimoGuardado] = useState(null);
  const [revisadosSesion, setRevisadosSesion] = useState(0);
  const [iaHabilitada, setIaHabilitada] = useState(true);

  // Ley de Jakob: atajo «/» para buscar, como en la mayoría de sitios.
  useEffect(() => {
    const atajo = event => {
      if (event.key !== '/' || event.ctrlKey || event.metaKey || event.altKey) return;
      if (/^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement?.tagName) || document.activeElement?.isContentEditable) return;
      const campo = document.querySelector('.busqueda-portada input[name="q"], .panel-busqueda input[type="search"]');
      if (campo) { event.preventDefault(); campo.focus(); }
    };
    window.addEventListener('keydown', atajo);
    return () => window.removeEventListener('keydown', atajo);
  }, []);

  useEffect(() => {
    const controlador = new AbortController();
    api('/auth/usuario', { signal: controlador.signal }).then(setUser).catch(err => {
      if (!controlador.signal.aborted) { setUser(null); if (err.status !== 401) setError(err.message); }
    });
    const vencida = () => { setSesion(null); setUser(null); };
    window.addEventListener('sesion-vencida', vencida);
    return () => { controlador.abort(); window.removeEventListener('sesion-vencida', vencida); };
  }, []);
  async function cerrarSesion() {
    if (!permitirSalida()) return;
    try { await api('/auth/salir', { method: 'POST' }); setSesion(null); setUser(null); setPantalla('inicio'); setVistaInicio('resumen'); }
    catch (err) { setError(err.message); }
  }
  const [eliminando, setEliminando] = useState(false);
  async function eliminarPendiente(doc) {
    if (eliminando || !window.confirm(`¿Eliminar «${doc.nombre || doc.original}» de los documentos por revisar?
El registro y el PDF se conservarán para trazabilidad, pero dejará de estar disponible en el archivo.`)) return;
    setEliminando(true); setError('');
    try {
      const r = await api('/documentos/'+doc.id,{method:'DELETE'});
      setPendientes(prev=>prev.filter(d=>d.id!==doc.id));
      setRevision(prev=>prev?.id===doc.id ? null : prev);
      setVisor(prev=>prev?.id===doc.id ? null : prev);
      setAviso(r.mensaje); await recargar();
    } catch(e) {setError(e.message);} finally {setEliminando(false);}
  }
  async function eliminarDuplicado(doc, existente) {
    const nombre = existente?.nombre || existente?.ficha?.asunto || 'el documento ya archivado';
    if (eliminando || !window.confirm(`¿Eliminar este PDF como duplicado de «${nombre}»?
Irá a la papelera (el administrador puede restaurarlo) y se abrirá el siguiente documento por revisar.`)) return;
    setEliminando(true); setError('');
    try {
      const motivo = 'Duplicado de ' + nombre + (existente?.id ? ' (' + existente.id.slice(0, 10) + ')' : '');
      await api('/documentos/' + doc.id + '?' + new URLSearchParams({ motivo: motivo.slice(0, 300) }), { method: 'DELETE' });
      archivadasSesion.current.add(doc.id);
      const restantes = pendientes.filter(item => item.id !== doc.id);
      setPendientes(restantes);
      setVisor(prev => prev?.id === doc.id ? null : prev);
      if (restantes[0]) {
        setRevision(restantes[0]);
        requestAnimationFrame(() => window.scrollTo({ top: 0, behavior: 'instant' }));
      } else { setRevision(null); navegar('carga'); }
      setAviso(`Duplicado eliminado (enviado a la papelera). ${restantes.length ? `Continúa con el siguiente: ${restantes.length === 1 ? 'queda' : 'quedan'} ${plural(restantes.length, 'documento')} por revisar.` : 'No quedan documentos por revisar.'}`);
      recargar().catch(() => {});
    } catch (e) { setError(e.message); } finally { setEliminando(false); }
  }
  async function recargar() {
    const [aprobados, porRevisar] = await Promise.all([
      api('/resumen'), api('/documentos?estado=pendiente'),
    ]);
    setDocs(aprobados.recientes); setResumenArchivo(aprobados);
    setPendientes(porRevisar.filter(item => !archivadasSesion.current.has(item.id)));
  }
  useEffect(() => {
    consultaActual.current?.abort();
    setBuscando(false);
    setSesion(null);
    setDocs([]);
    setPendientes([]);
    setResultados(null);
    setRevision(null);
    setVisor(null);
    setLote([]);
    setError('');
    setAviso('');
    if (!user) return;
    let activa = true;
    setAniosGuardados([]);
    Promise.all([api('/sesion'), api('/resumen'), api('/documentos?estado=pendiente'), api('/anios').catch(err => {
      if (err.status === 404) return [];
      throw err;
    })])
      .then(([s, aprobados, porRevisar, guardados]) => {
        api('/ia/estado').then(r => { if (activa) setIaHabilitada(r.habilitada !== false); }).catch(() => {});
        if (activa) { setSesion(s); setDocs(aprobados.recientes); setResumenArchivo(aprobados); setPendientes(porRevisar); setAniosGuardados(guardados); }
      }).catch(err => { if (activa) setError(err.message); });
    return () => { activa = false; };
  }, [user]);

  // Si el código del servidor cambió después de encenderlo, sigue funcionando la versión anterior:
  // se avisa para reiniciarlo antes de que aparezcan errores que no corresponden.
  useEffect(() => {
    if (!sesion) return;
    const revisar = () => api('/sesion').then(s => setSesion(actual => actual && { ...actual, reinicio_pendiente: s.reinicio_pendiente })).catch(() => {});
    const reloj = setInterval(revisar, 5 * 60 * 1000);
    return () => clearInterval(reloj);
  }, [Boolean(sesion)]);

  function navegar(vista) {
    if (!permitirSalida()) return false;
    if (['inicio', 'buscar', 'carpetas'].includes(vista)) {
      setPantalla('inicio');
      setVistaInicio(vista === 'inicio' ? 'resumen' : vista);
    } else setPantalla(vista);
    setError('');
    setAviso('');
    requestAnimationFrame(() => { document.getElementById('contenido-principal')?.focus({ preventScroll: true }); window.scrollTo({ top: 0, behavior: 'instant' }); });
  }
  function abrirCarpeta(path, documento = null) { setPaginaCarpeta(1); setDestacado(documento); setNiveles(path); navegar('carpetas'); }
  const limitesFecha = useMemo(() => {
    const hoy = new Date(); const local = new Date(hoy.getTime() - hoy.getTimezoneOffset() * 60000).toISOString().slice(0, 10);
    const conDatos = anios.map(Number).filter(Boolean);
    return { hoy: local, mesMax: local.slice(0, 7), anioMin: conDatos.length ? Math.min(...conDatos) : 2000 };
  }, [anios.join(',')]);
  const errorFechas = (() => {
    const { desde, hasta, mes } = filtros;
    if (mes && !/^\d{4}-\d{2}$/.test(mes)) return 'Elige un mes válido del calendario.';
    if (mes && (mes < `${limitesFecha.anioMin}-01` || mes > limitesFecha.mesMax)) return `Elige un mes entre enero de ${limitesFecha.anioMin} y el mes actual.`;
    for (const [valor, nombre] of [[desde, 'inicial'], [hasta, 'final']]) {
      if (valor && (valor.slice(0, 4) < String(limitesFecha.anioMin) || valor > limitesFecha.hoy)) return `La fecha ${nombre} debe estar entre el 01/01/${limitesFecha.anioMin} y hoy.`;
    }
    if (desde && hasta && desde > hasta) return 'La fecha «desde» no puede ser posterior a la fecha «hasta».';
    return '';
  })();
  async function buscar(event) {
    event.preventDefault();
    if (errorFechas) return;
    await consultar(filtros);
  }
  async function buscarDesdeInicio(event) {
    event.preventDefault();
    const datos = new FormData(event.currentTarget);
    const criterios = { ...filtrosIniciales, q: String(datos.get('q') || '').trim(), anio: String(datos.get('anio') || ''), tipo: String(datos.get('tipo') || '') };
    setFiltros(criterios);
    setResultados(null);
    navegar('buscar');
    await consultar(criterios);
  }
  async function consultar(criterios, pagina = 1) {
    if (criterios.q?.trim() && pagina === 1) guardarReciente(criterios.q.trim());
    consultaActual.current?.abort();
    setVersionBusqueda(version => version + 1);
    setError('');
    const controlador = new AbortController();
    consultaActual.current = controlador;
    setBuscando(true);
    setResultados([]);
    const query = new URLSearchParams(Object.entries(criteriosParaServidor(criterios)).filter(([, value]) => value));
    query.set('pagina', String(pagina)); query.set('limite', String(FILAS_POR_PAGINA));
    try {
      const docs = await api('/documentos?' + query, { signal: controlador.signal });
      if (!controlador.signal.aborted) setResultados(docs);
    } catch (err) {
      if (!controlador.signal.aborted) setError(err.message);
    } finally {
      if (!controlador.signal.aborted) setBuscando(false);
    }
  }
  function guardarReciente(texto) {
    setRecientes(actuales => {
      const lista = [texto, ...actuales.filter(r => r.toLowerCase() !== texto.toLowerCase())].slice(0, 6);
      try { localStorage.setItem('archivo-busquedas-recientes:' + (user?.uid || ''), JSON.stringify(lista)); } catch { /* sin almacenamiento */ }
      return lista;
    });
  }
  function olvidarRecientes() {
    setRecientes([]);
    try { localStorage.removeItem('archivo-busquedas-recientes:' + (user?.uid || '')); } catch { /* sin almacenamiento */ }
  }
  function limpiarBusqueda() {
    consultaActual.current?.abort();
    setVersionBusqueda(version => version + 1);
    setFiltros(filtrosIniciales);
    setResultados(null);
    setBuscando(false);
    setError('');
    consultar(filtrosIniciales);
  }
  async function procesarLote(entradas, procesar) {
    setError('');
    setAviso('');
    setProcesando(true);
    setCarga(prev => ({ id: prev.id + 1, total: entradas.length }));
    setLote([]);
    const filasProcesadas = [];
    try {
      for (const entrada of entradas) {
        const origen = entrada.origen;
        let fila;
        try {
          fila = { origen, ...await procesar(entrada) };
          const doc = fila.documento;
          if (doc.estado === 'aprobado') {
            setDocs(prev => prev.some(item => item.id === doc.id) ? prev : [doc, ...prev]);
            setPendientes(prev => prev.filter(item => item.id !== doc.id));
            setResultados(null);
          } else if (doc.estado === 'vinculado') {
            setPendientes(prev => prev.filter(item => item.id !== doc.id));
          } else {
            setPendientes(prev => [doc, ...prev.filter(item => item.id !== doc.id)]);
          }
        }
        catch (err) { fila = { origen, error: err.message }; }
        filasProcesadas.push(fila);
        setLote(prev => [...prev, fila]);
      }
      await recargar();
    } catch (err) { setError(err.message); }
    finally { setProcesando(false); }
    return filasProcesadas;
  }
  function prepararSeleccion(archivos) {
    const pdf=archivos.filter(f=>/\.pdf$/i.test(f.name));
    const validos=pdf.filter(f=>f.size<=20*1024*1024);
    setError('');setAviso('');
    if(!validos.length){setSeleccionCarga(null);setError('No hay PDF de hasta 20 MiB en esta selección.');return;}
    if(validos.length>2000){setError('Selecciona hasta 2000 PDF por carga. Divide la carpeta en varios grupos.');return;}
    const ruta=validos[0].webkitRelativePath||rutasCarga.current.get(validos[0])||'';
    setSeleccionCarga({archivos:validos,nombre:ruta.includes('/')?ruta.split('/')[0]:'Documentos seleccionados',
      bytes:validos.reduce((n,f)=>n+f.size,0),otros:archivos.length-pdf.length,grandes:pdf.length-validos.length});
  }
  function cargar(event) {
    const archivos=[...event.currentTarget.files];
    event.currentTarget.value='';
    prepararSeleccion(archivos);
  }
  async function soltarArchivos(event) {
    event.preventDefault();setArrastrando(false);
    if(procesando||leyendoCarpeta)return;
    const entradas=[...event.dataTransfer.items].map(item=>item.webkitGetAsEntry?.()).filter(Boolean);
    const sueltos=[...event.dataTransfer.files];
    if(!entradas.some(e=>e.isDirectory)){prepararSeleccion(sueltos);return;}
    setLeyendoCarpeta(true);setError('');
    const archivos=[];
    async function recorrer(entrada,ruta='') {
      if(entrada.isFile){
        const file=await new Promise((resolve,reject)=>entrada.file(resolve,reject));
        rutasCarga.current.set(file,ruta+file.name);archivos.push(file);return;
      }
      const lector=entrada.createReader();
      while(true){
        const hijos=await new Promise((resolve,reject)=>lector.readEntries(resolve,reject));
        if(!hijos.length)break;
        for(const hijo of hijos)await recorrer(hijo,ruta+entrada.name+'/');
      }
    }
    try{for(const entrada of entradas)await recorrer(entrada);prepararSeleccion(archivos);}
    catch{setError('No se pudo leer la carpeta. Intenta con Elegir carpeta.');}
    finally{setLeyendoCarpeta(false);}
  }
  async function cargarArchivos(seleccion) {
    if (procesando) return;
    const archivos = seleccion.filter(file => /\.pdf$/i.test(file.name));
    if (!archivos.length) { setError('La selección no contiene archivos PDF.'); return; }
    setProcesando(true); setError(''); setAviso(''); setLote([]);
    setProgresoEnvio({enviados:0,total:archivos.length});
    let recibidos = 0;
    let loteServidor;
    setArchivosPorEnviar(archivos);
    async function enviarConReintento(path, options) {
      for (let intento = 0; ; intento++) {
        try { return await api(path, options); }
        catch (e) {
          if (intento >= 2 || (e.status && ![502,503,504].includes(e.status))) throw e;
          await new Promise(resolve => setTimeout(resolve, 1000 * (intento + 1)));
        }
      }
    }
    try {
      loteServidor = await api('/lotes', { method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({nombre: `Carga de ${archivos.length} PDF`}) });
      setCarga(prev => ({ id:prev.id+1,total:archivos.length }));
      for (const file of archivos) {
        const data = new FormData(); data.set('archivo',file);data.set('ruta',file.webkitRelativePath || rutasCarga.current.get(file) || file.name);data.set('movimiento',movimientoLote);
        data.set('solicitud', crypto.randomUUID().replaceAll('-',''));
        await enviarConReintento(`/lotes/${loteServidor.id}/archivos`,{method:'POST',body:data});
        recibidos++; setProgresoEnvio({enviados:recibidos,total:archivos.length}); setArchivosPorEnviar(archivos.slice(recibidos)); setAviso(`Enviando PDF al servidor: ${recibidos} de ${archivos.length}.`);
      }
      await enviarConReintento(`/lotes/${loteServidor.id}/iniciar`,{method:'POST'});
      setSeleccionCarga(null);
      setAviso(`Lote #${loteServidor.id} recibido. El servidor continuará leyendo los PDF; consulta Historial de cargas.`);
    } catch(e) {
      setAviso('');
      let iniciado = false;
      if (loteServidor && recibidos) {
        try { await api(`/lotes/${loteServidor.id}/iniciar`,{method:'POST'}); iniciado = true; } catch { /* Se conserva en Historial de cargas. */ }
      }
      const mensaje = e.status ? e.message : 'Se interrumpió la conexión con el servidor.';
      setError(`${mensaje} Se confirmaron ${recibidos} de ${archivos.length} PDF. ${iniciado ? 'Los confirmados continúan procesándose.' : 'Consulta Historial de cargas para procesar los archivos recibidos.'} Puedes reintentar los restantes sin volver a elegirlos.`);
    } finally { setProcesando(false); setCarga(prev => ({...prev,id:prev.id+1})); }
  }

  function clasificarPendientes() {
    const query = new URLSearchParams({ movimiento_lote: movimientoLote });
    return procesarLote(pendientes, doc => api('/documentos/' + doc.id + '/clasificar?' + query, { method: 'POST' }));
  }
  async function guardar(doc, ficha) {
    const guardado = await api('/documentos/' + doc.id + (doc.estado === 'aprobado' ? '/ficha' : '/aprobar'), {
      method: doc.estado === 'aprobado' ? 'PUT' : 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(ficha),
    });
    setResultados(null);
    archivadasSesion.current.add(guardado.id).add(doc.id);
    const restantes = pendientes.filter(item => item.id !== guardado.id && item.id !== doc.id);
    setPendientes(restantes);
    const siguiente = doc.estado !== 'aprobado' && restantes[0];
    let siguienteIncompleta = null, quedanIncompletas = 0;
    if (doc.estado === 'aprobado' && doc.enColaIncompletas) {
      // Se corrigió desde «Fichas incompletas»: se sigue con la próxima ficha incompleta aún no abierta.
      vistasIncompletas.current.add(doc.id);
      try {
        const cola = await api('/documentos?incompletas=true&pagina=1&limite=100');
        const resto = (cola.items || []).filter(d => Array.isArray(d.faltantes) && d.faltantes.length && !vistasIncompletas.current.has(d.id));
        siguienteIncompleta = resto[0] || null;
        quedanIncompletas = resto.length;
      } catch { /* Sin la lista se vuelve a la carpeta, como antes. */ }
    }
    if (siguienteIncompleta) {
      setRevision({ ...siguienteIncompleta, enColaIncompletas: true });
      requestAnimationFrame(() => window.scrollTo({ top: 0, behavior: 'instant' }));
    }
    else if (doc.estado === 'aprobado') { setRevision(null); abrirCarpeta(guardado.carpeta); }
    else if (siguiente) {
      // Se continúa con el siguiente pendiente sin volver a la lista.
      setRevision(siguiente);
      setRevisadosSesion(n => n + 1);
      requestAnimationFrame(() => window.scrollTo({ top: 0, behavior: 'instant' }));
    }
    else { setRevision(null); navegar('carga'); setRevisadosSesion(0); }
    setUltimoGuardado(guardado);
    setAviso((doc.estado === 'aprobado' ? 'Ficha corregida: ' : 'Documento archivado como ') + guardado.nombre +
      (siguienteIncompleta ? `. Continúa con la siguiente: ${quedanIncompletas === 1 ? 'queda' : 'quedan'} ${plural(quedanIncompletas, 'ficha incompleta', 'fichas incompletas')}.` :
        doc.enColaIncompletas ? '. No quedan fichas incompletas por completar.' :
        siguiente ? `. Continúa con el siguiente: ${restantes.length === 1 ? 'queda' : 'quedan'} ${plural(restantes.length, 'documento')} por revisar.` :
        doc.estado !== 'aprobado' ? '. No quedan documentos por revisar.' : ''));
    setLote(prev => prev.map(item => item.documento?.id === guardado.id ? { ...item, documento: guardado } : item));
    // El listado se actualiza en segundo plano: el botón queda libre en cuanto se archiva la ficha.
    const listado = recargar();
    listado.catch(err => setError('El documento se aprobó. No se pudo actualizar el listado: ' + err.message));
    if (doc.estado !== 'aprobado' && !siguiente) {
      // Se repite cuando termina de cargar el listado: si llega tarde, cambia la altura de la página.
      const irABandeja = () => requestAnimationFrame(() => requestAnimationFrame(() => {
        const bandeja = document.querySelector('.espacio-carga .panel-pendientes');
        bandeja?.scrollIntoView({block:'start',behavior:'instant'});
        bandeja?.focus({preventScroll:true});
      }));
      irABandeja();
      listado.then(irABandeja, () => {});
    }
  }
  const puede = accion => sesion?.permisos.includes(accion);
  const tipos = sesion?.tipos?.length ? sesion.tipos : tiposPredeterminados;
  function abrirDesdeCarga(doc) {
    if (doc.estado !== 'pendiente') setVisor(doc);
    else setRevision(doc);
  }
  useEffect(()=>{
    if(!sesion || pantalla!=='inicio' || vistaInicio!=='carpetas' || niveles.length!==3)return;
    const c=new AbortController();setCargandoCarpeta(true);
    const q=new URLSearchParams({pagina:String(paginaCarpeta),limite:'12',anio:String(niveles[0]),tipo:niveles[1],movimiento:niveles[2]==='Emitidos'?'Emitido':'Recibido'});
    api('/documentos?'+q,{signal:c.signal}).then(setDocumentosCarpeta).catch(e=>{if(!c.signal.aborted)setError(e.message);}).finally(()=>{if(!c.signal.aborted)setCargandoCarpeta(false);});
    return ()=>c.abort();
  },[sesion,pantalla,vistaInicio,JSON.stringify(niveles),paginaCarpeta,resumenArchivo]);
  useEffect(()=>{if(sesion && pantalla==='inicio' && vistaInicio==='buscar' && resultados===null && !buscando)consultar(filtros);},[sesion,pantalla,vistaInicio]);
  const dentro = documentosCarpeta.items;
  const gruposCarpeta=resumenArchivo.grupos.map(g=>({...g,carpeta:[String(g.anio),g.tipo,g.movimiento==='Emitido'?'Emitidos':'Recibidos']})).filter(g=>niveles.every((v,i)=>g.carpeta[i]===String(v)));
  function rutaPendiente(doc) {
    // Las sugerencias contradictorias se resuelven en revision, no en carpetas.
    if (doc.clasificacion_conflictiva || /datos distintos|año.*distint|confirma el tipo/i.test(doc.motivo_revision || '')) return [];
    const { anio, tipo, movimiento } = doc.ficha;
    const subcarpeta = movimiento && (movimiento === 'Emitido' ? 'Emitidos' : 'Recibidos');
    if (!anio || !tipo) return [];
    return [String(anio), tipo, subcarpeta];
  }
  const pendientesCarpeta = pendientes.filter(doc => niveles.every((nivel, index) => String(rutaPendiente(doc)[index]) === String(nivel)));
  const subcarpetasDetectadas = [...new Set([
    ...gruposCarpeta.map(g => g.carpeta[niveles.length]),
    ...pendientesCarpeta.map(doc => rutaPendiente(doc)[niveles.length]),
  ].filter(Boolean))].sort();
  const seccionesCarpeta = [
    [['Años del archivo', anios.map(String)]],
    [
      ...seccionesDocumentales.map(([titulo, carpetas]) => [titulo, carpetas.map(([clave]) => clave)]),
      ['Otros tipos documentales', [...new Set(['Otro', ...tipos.filter(tipo => !etiquetasCarpeta.has(tipo)), ...subcarpetasDetectadas.filter(tipo => !etiquetasCarpeta.has(tipo))])]],
    ],
    [['Movimiento documental', ['Emitidos', 'Recibidos']]],
  ][niveles.length] || [];

  return <>
    <a className="saltar-contenido" href="#contenido-principal">Ir al contenido</a>
    {user !== null && <header className="cabecera"><div className="fila"><div className="identidad"><div className="logo-institucional"><img className="logo-municipal" src="/logo-tamburco.png?v=original" width="66" height="74" alt="Escudo de la Municipalidad Distrital de Tamburco" decoding="async" /></div><div className="identidad-texto"><strong>Gerencia Municipal</strong><p>Municipalidad Distrital de Tamburco</p></div></div>
      <span className="cabecera-archivo"><Icono nombre="folder_copy" />Archivo digital</span>
      {sesion && <div className="cabecera-seccion" aria-hidden="true"><small>Archivo digital de Gerencia</small>
        <strong>{{ inicio: 'Inicio', carga: 'Carga y revisión', asistente: 'Consultar con IA', gestion: 'Administración', perfil: 'Mi perfil' }[pantalla] || 'Inicio'}</strong></div>}
      {sesion && <Notificaciones api={api} usuario={user.uid} navegar={destino => navegar(destino === 'gestion' && user.rol !== 'admin' ? 'inicio' : destino)} />}
      {user && <button type="button" className="usuario-chip" title={(user.correo || '') + ' · Ver mi perfil'} onClick={() => sesion && navegar('perfil')} aria-current={pantalla === 'perfil' ? 'page' : undefined}><span className="avatar" aria-hidden="true">{iniciales(user.nombre)}</span><span className="usuario-datos"><strong>{user.nombre || 'Mi cuenta'}</strong><small>{ROLES[user.rol]?.nombre || 'Personal de Gerencia'}</small></span></button>}
      {user && <button className="boton-salir" onClick={cerrarSesion}><Icono nombre="logout" /><span>Cerrar sesión</span></button>}</div></header>}
    <div className={sesion ? 'espacio-gerencia' : undefined}>
    {sesion && <nav className="menu-gerencia" aria-label="Secciones del archivo">
      <div className="menu-titulo">Mi archivo</div>
      {pantallas.filter(([key]) => (key !== 'carga' || puede('cargar') || puede('aprobar')) && (key !== 'asistente' || iaHabilitada)).map(([key, label, icono]) =>
      <button key={key} aria-current={pantalla === key ? 'page' : undefined} onClick={() => navegar(key)} title={DESCRIPCION_PANTALLA[key]}
        aria-label={label + (key === 'carga' && pendientes.length > 0 ? `, ${plural(pendientes.length, 'pendiente')}` : '')}>
        <Icono nombre={icono} /><span className="menu-texto">{label}<small>{DESCRIPCION_PANTALLA[key]}</small></span>
        {key === 'carga' && pendientes.length > 0 && <span className="menu-contador">{pendientes.length}</span>}
      </button>)}
      {user.rol === 'admin' && <button aria-current={pantalla === 'gestion' ? 'page' : undefined} onClick={() => navegar('gestion')} aria-label="Administración" title={DESCRIPCION_PANTALLA.gestion}><Icono nombre="settings" /><span className="menu-texto">Administración<small>{DESCRIPCION_PANTALLA.gestion}</small></span></button>}
      <div className="menu-pie">
        <div className="menu-pie-usuario"><span className="avatar" aria-hidden="true">{iniciales(user.nombre)}</span>
          <span><strong>{user.nombre || 'Mi cuenta'}</strong><small>{ROLES[user.rol]?.nombre || 'Personal de Gerencia'}</small></span></div>
        <div className="menu-pie-acciones">
          <button type="button" className="cambiar-clave" onClick={() => navegar('perfil')} aria-current={pantalla === 'perfil' ? 'page' : undefined}><Icono nombre="account_circle" />Mi perfil</button>
          <button type="button" className="cambiar-clave" aria-label="Cambiar contraseña" title="Cambiar contraseña" onClick={() => setCambiandoClave(true)}><Icono nombre="key" />Contraseña</button></div></div>
    </nav>}
    <main id="contenido-principal" tabIndex={-1} data-pantalla={user ? pantalla : undefined} className={user === null ? "pantalla-acceso" : "marco" + (pantalla === "inicio" ? " inicio-compacto" : "")}>
      {user === undefined && <p role="status">Verificando sesión…</p>}
      {error && user !== null && !sesion && <button type="button" onClick={() => {setError('');api('/auth/usuario').then(setUser).catch(e=>{if(e.status===401)setUser(null);else setError(e.message);});}}>Reintentar conexión</button>}
      {user === null && <Login alIngresar={setUser} />}
      {user && error && !sesion && <button type="button" onClick={cerrarSesion}>Ingresar con otra cuenta</button>}
      {error && <p className="error" role="alert">{error}</p>}
      {aviso && <p className="aviso aviso-accion" role="status"><span>{aviso}</span>
        {ultimoGuardado?.carpeta && /archivado|corregida/i.test(aviso) && <button type="button" onClick={() => { setRevision(null); abrirCarpeta(ultimoGuardado.carpeta, ultimoGuardado.id); }}>Ver en su carpeta</button>}
        <button type="button" className="cerrar-aviso" aria-label="Cerrar mensaje" onClick={() => setAviso('')}>×</button></p>}
      {!sesion && user && !error && <p role="status">Conectando con el archivo…</p>}
      {sesion?.reinicio_pendiente && <p className="aviso-reinicio" role="alert"><strong>El sistema se actualizó, pero el servidor sigue con la versión anterior.</strong> Reinicia el backend (cierra su ventana y vuelve a abrirlo) y luego pulsa Ctrl+F5. Mientras tanto, algunas acciones pueden fallar.</p>}
      {sesion && pantalla === 'inicio' && <section className="inicio-unificado">
        <div className="inicio-titulo inicio-bienvenida bienvenida-destacada"><div>
          <p className="saludo-fecha"><Icono nombre="calendar_today" />{(f => f.charAt(0).toUpperCase() + f.slice(1))(new Date().toLocaleDateString('es-PE', { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric', timeZone: 'America/Lima' }))}</p>
          <h1>{saludo()}{user?.nombre ? ', ' + user.nombre.trim().split(/\s+/)[0] : ''}</h1>
          <p className="suave">Bienvenido al Archivo de Gerencia. ¿Qué necesitas hacer hoy?</p>
        </div>
          <dl className="cifras-bienvenida">
            <div><dt>Documentos aprobados</dt><dd>{totalAprobados.toLocaleString('es-PE')}</dd></div>
            <div><dt>Por revisar</dt><dd>{pendientes.length.toLocaleString('es-PE')}</dd></div>
            <div><dt>Del {anioActual}</dt><dd>{resumenArchivo.grupos.filter(g => Number(g.anio) === anioActual).reduce((n, g) => n + (g.cantidad || 0), 0).toLocaleString('es-PE')}</dd></div>
          </dl>
        </div>
        <div className="inicio-vistas" role="group" aria-label="Organizar el inicio">
          {[['resumen','Resumen','dashboard'],['buscar','Buscar','search'],['carpetas','Carpetas','folder_open']].map(([clave,texto,icono])=><button key={clave} type="button" aria-pressed={vistaInicio === clave} onClick={() => setVistaInicio(clave)}><Icono nombre={icono} />{texto}</button>)}
        </div>
      </section>}
      {sesion && pantalla === 'inicio' && vistaInicio === 'resumen' && <>
        <nav className="accesos-rapidos" aria-label="Accesos rápidos">
          {[
            ['upload_file', 'Cargar PDF', 'Sube escaneos y el sistema los lee', () => { setRevision(null); navegar('carga'); }, puede('cargar')],
            ['fact_check', 'Revisar fichas', pendientes.length ? plural(pendientes.length, 'ficha esperando', 'fichas esperando') : 'No hay fichas pendientes', () => navegar('carga'), puede('aprobar'), pendientes.length],
            ['auto_awesome', 'Preguntar a la IA', 'Encuentra documentos con tus palabras', () => navegar('asistente'), iaHabilitada],
          ].filter(a => a[4]).map(([icono, titulo, detalle, accion, , contador]) => <button type="button" key={titulo} className={'acceso-rapido acceso-' + icono} onClick={accion}>
            <span className="acceso-rapido-icono"><Icono nombre={icono} />{contador > 0 && <span className="acceso-rapido-contador">{contador}</span>}</span>
            <span><strong>{titulo}</strong><small>{detalle}</small></span><Icono nombre="chevron_right" />
          </button>)}
        </nav>
        {puede('aprobar') && pendientes.length > 0 && <button type="button" className="aviso-revision-movil" onClick={() => navegar('carga')}>
          <Icono nombre="pending_actions" /><span><strong>{plural(pendientes.length, 'documento')} por revisar</strong><small>Toca para abrir la bandeja de revisión</small></span><span aria-hidden="true">→</span>
        </button>}
        <section className="portada">
          <div className="fila"><div><h2><Icono nombre="manage_search" />Buscar un documento</h2><p className="suave portada-ayuda">Escribe una palabra, un nombre o un número. También puedes filtrar por año y tipo.</p></div>
            {puede('cargar') && <button type="button" onClick={() => { setRevision(null); navegar('carga'); }}><Icono nombre="upload_file" /> Cargar documentos</button>}
          </div>
          <form className="busqueda-portada busqueda-con-filtros" onSubmit={buscarDesdeInicio}>
            <label className="busqueda-texto"><span>Qué documento buscas</span><span className="campo-con-icono"><Icono nombre="search" /><input name="q" type="search" maxLength={200} placeholder="Persona, asunto o número de documento  ( / )" aria-keyshortcuts="/" /></span></label>
            <label className="busqueda-selector"><span>Año</span><select name="anio" defaultValue=""><option value="">Todos los años</option>{anios.map(anio => <option key={anio} value={anio}>{anio}</option>)}</select></label>
            <label className="busqueda-selector"><span>Tipo de documento</span><select name="tipo" defaultValue=""><option value="">Todos los tipos</option>{tipos.map(tipo => <option key={tipo} value={tipo}>{tipo}</option>)}</select></label>
            <button className="primario"><Icono nombre="search" /> Buscar</button>
          </form>
        </section>
        <section className="carpetas-inicio">
          <div className="fila encabezado-seccion"><h2><Icono nombre="calendar_month" />Años con documentos</h2><button type="button" onClick={() => abrirCarpeta([])}>Ver todos los años <span aria-hidden="true">→</span></button></div>
          <div className="carpetas-archivo">{!resumenArchivo.grupos.some(g => g.cantidad > 0) && <div className="vacio vacio-accion"><p>Tus documentos aparecerán aquí después de aprobarlos.</p>{puede('cargar') && <button type="button" className="primario" onClick={() => navegar('carga')}><Icono nombre="upload_file" /> Cargar los primeros documentos</button>}</div>}{anios.filter(anio => resumenArchivo.grupos.some(g => String(g.anio) === String(anio) && g.cantidad > 0)).map((anio, i) => <button type="button" key={anio} className={'carpeta-anio tono-' + (i % 4)} onClick={() => abrirCarpeta([String(anio)])}>
            <span className="carpeta-icono"><Icono nombre="folder" /></span>
            <span className="carpeta-nombre"><strong>{anio}</strong><small>{plural(resumenArchivo.grupos.filter(g => String(g.anio) === String(anio)).reduce((n,g)=>n+g.cantidad,0), 'documento')}</small></span>
            <span className="carpeta-flecha" aria-hidden="true">↗</span>
          </button>)}</div>
        </section>
        <div className="inicio-paneles">
          <section aria-labelledby="ultimos-registros">
            <div className="encabezado-seccion"><h2 id="ultimos-registros"><Icono nombre="history" />Últimos registros</h2></div>
            <ListaCompacta docs={[...docs].sort((a,b) => String(b.aprobado || '').localeCompare(String(a.aprobado || ''))).slice(0, 6)} abrir={setVisor} vacio="Aún no hay documentos aprobados." />
          </section>
          <section aria-labelledby="revision-inicio">
            <div className="encabezado-seccion"><h2 id="revision-inicio"><Icono nombre="pending_actions" />Por revisar{pendientes.length > 0 && <span className="menu-contador">{pendientes.length}</span>}</h2></div>
            {pendientes.length > 0 ? <ul className="cola-inicio">{pendientes.slice(0, 4).map(doc => <li key={doc.id}>
              <button type="button" onClick={() => { navegar('carga'); abrirDesdeCarga(doc); }}>
                <Icono nombre="description" /><span>{doc.original}</span><span className="accion-revisar">Revisar →</span>
              </button>
            </li>)}</ul> : <div className="vacio vacio-ilustrado"><Icono nombre="task_alt" /><p>Todo al día: no hay fichas pendientes.</p></div>}
            {puede('aprobar') && <FichasIncompletas recarga={docs} corregir={doc => { vistasIncompletas.current = new Set(); setRevision({ ...doc, enColaIncompletas: true }); navegar('carga'); }} />}
          </section>
        </div>
      </>}
      {sesion && pantalla === 'inicio' && vistaInicio === 'buscar' && <>
        <h2 className="inicio-subtitulo">Buscar documentos</h2>
        <form className="panel panel-busqueda" onSubmit={buscar}>
          <div className="buscador-directo">
            <label>Número, persona, asunto o texto<input type="search" maxLength={200} placeholder="Ej. 001-2024 o Juan Pérez" value={filtros.q} onChange={e => setFiltros({ ...filtros, q: e.target.value })} /></label>
            <button className="primario" disabled={buscando}><Icono nombre="search" /> Buscar</button>
          </div>
          {recientes.length > 0 && <div className="busquedas-recientes" aria-label="Búsquedas recientes"><small><Icono nombre="history" />Recientes:</small>
            {recientes.map(r => <button type="button" key={r} className="chip-reciente" onClick={() => { const c = { ...filtros, q: r }; setFiltros(c); consultar(c); }}>{r}</button>)}
            <button type="button" className="enlace" onClick={olvidarRecientes}>Borrar</button></div>}
          <div className="filtros-rapidos">
            {[['anio', 'Año', anios], ['tipo', 'Tipo documental', tipos], ['movimiento', 'Movimiento', movimientos]].map(([key, label, values]) =>
              <label key={key}>{label}<select value={filtros[key]} onChange={e => setFiltros({ ...filtros, [key]: e.target.value })}>
                <option value="">Todos</option>{values.map(value => <option key={value}>{value}</option>)}
              </select></label>)}
            <button type="button" onClick={limpiarBusqueda}>Limpiar búsqueda</button>
          </div>
          <details className="filtros-busqueda" open={Boolean(filtros.numero || filtros.rol || filtros.mes || filtros.desde || filtros.hasta) || undefined}>
          <summary>Más filtros{[filtros.numero, filtros.rol, filtros.mes || filtros.desde || filtros.hasta].filter(Boolean).length > 0 && <span className="contador-filtros">{[filtros.numero, filtros.rol, filtros.mes || filtros.desde || filtros.hasta].filter(Boolean).length}</span>}</summary>
          <div className="campos">
            <label>Número exacto<input type="search" maxLength={100} placeholder="Ej. 054 o 054-2024" value={filtros.numero} onChange={e => setFiltros({ ...filtros, numero: e.target.value })} /></label>
            <label>Relación con la persona<select value={filtros.rol} onChange={e => setFiltros({ ...filtros, rol: e.target.value })}>
              <option value="">Todas</option><option value="presentado_por">Presentado por</option><option value="remitente">Remitente</option>
              <option value="destinatario">Destinatario</option><option value="mencion">Aparece en el texto</option>
            </select></label>
          </div>
          <fieldset className="filtro-fechas">
            <legend><Icono nombre="calendar_month" />Fecha del documento</legend>
            <p className="suave">Elige un mes completo o un rango de días. Se busca por la fecha escrita en el documento.</p>
            <div className="campos campos-fecha">
              <label>Mes<input type="month" min={`${limitesFecha.anioMin}-01`} max={limitesFecha.mesMax} value={filtros.mes} onChange={e => setFiltros({ ...filtros, mes: e.target.value, desde: '', hasta: '' })} /></label>
              <label>Desde el día<input type="date" min={`${limitesFecha.anioMin}-01-01`} max={filtros.hasta || limitesFecha.hoy} value={filtros.desde} onChange={e => setFiltros({ ...filtros, desde: e.target.value, mes: '' })} /></label>
              <label>Hasta el día<input type="date" min={filtros.desde || `${limitesFecha.anioMin}-01-01`} max={limitesFecha.hoy} value={filtros.hasta} onChange={e => setFiltros({ ...filtros, hasta: e.target.value, mes: '' })} /></label>
            </div>
            {errorFechas ? <p className="error" role="alert">{errorFechas}</p>
              : (filtros.mes || filtros.desde || filtros.hasta) && <p className="destino filtro-fecha-activo">
                <span><Icono nombre="event" />{filtros.mes ? <>Documentos de <strong>{nombreMes(filtros.mes)}</strong></> : filtros.desde && filtros.hasta ? <>Del <strong>{fechaCorta(filtros.desde)}</strong> al <strong>{fechaCorta(filtros.hasta)}</strong></> : filtros.desde ? <>Desde el <strong>{fechaCorta(filtros.desde)}</strong></> : <>Hasta el <strong>{fechaCorta(filtros.hasta)}</strong></>}</span>
                <button type="button" onClick={() => setFiltros({ ...filtros, mes: '', desde: '', hasta: '' })}>Quitar fecha</button></p>}
          </fieldset>
          </details>
        </form>
        {buscando ? <p role="status">Buscando documentos…</p> :
          <ResultadosBusqueda key={versionBusqueda} docs={resultados?.items ?? docs} servidor={resultados?.items ? resultados : null} alPagina={pagina=>consultar(filtros,pagina)} ocupado={buscando} abrir={setVisor} carpeta={abrirCarpeta} resaltar={resultados?.items && !filtros.rol ? palabrasResaltables(filtros.q) : null} />}
      </>}
      {sesion && pantalla === 'inicio' && vistaInicio === 'carpetas' && <>
      <div className="herramientas-anios">
        <label className="selector-anio">Abrir año
          <select aria-label="Seleccionar año del archivo" value={pantalla === 'inicio' && vistaInicio === 'carpetas' ? niveles[0] || '' : ''} onChange={e => { if (e.target.value) abrirCarpeta([e.target.value]); }}>
            <option value="">Seleccionar año</option>{anios.map(anio => <option key={anio} value={anio}>{anio}</option>)}
          </select>
        </label>
        {puede('aprobar') && <button type="button" className="crear-anio" onClick={() => { setCreandoAnio(!creandoAnio); setNuevoAnio(String(Math.max(anioActual, ...anios) + 1)); }}><Icono nombre="add" />Crear año</button>}
        {creandoAnio && <form className="formulario-anio" onSubmit={async event => {
          event.preventDefault(); setGuardandoAnio(true); setError('');
          try {
            const resultado = await api('/anios', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ anio: Number(nuevoAnio) }) });
            setAniosGuardados(actuales => [...new Set([...actuales, resultado.anio])]);
            setCreandoAnio(false); abrirCarpeta([String(resultado.anio)]);
          } catch (err) { setError(err.status === 404 ? 'Reinicia el backend para activar la opción Crear año.' : err.message); } finally { setGuardandoAnio(false); }
        }}>
          <label>Nuevo año<input type="number" min={sesion.anio_minimo || 2023} max={sesion.anio_maximo || anioActual + 1} step="1" required value={nuevoAnio} onChange={e => setNuevoAnio(e.target.value)} disabled={guardandoAnio} /></label>
          <div className="acciones"><button type="submit" disabled={guardandoAnio}>{guardandoAnio ? 'Guardando…' : 'Guardar'}</button><button type="button" disabled={guardandoAnio} onClick={() => setCreandoAnio(false)}>Cancelar</button></div>
        </form>}
      </div>

        <h2 className="inicio-subtitulo">Explorar carpetas</h2>
        <nav className="ruta-carpetas" aria-label="Ubicación en el archivo">
          {['Archivo de Gerencia', ...niveles].map((nivel, i) => <div key={i}>
            {i > 0 && <span aria-hidden="true">›</span>}
            {i === niveles.length ? <strong aria-current="page">{etiquetasCarpeta.get(nivel) || nivel}</strong> :
              <button type="button" onClick={() => abrirCarpeta(niveles.slice(0, i))}>{etiquetasCarpeta.get(nivel) || nivel}</button>}
          </div>)}
        </nav>
        {niveles.length === 3 ? <>
          {cargandoCarpeta ? <p role="status">Cargando documentos…</p> : dentro.length > 0 && <><h2>Documentos aprobados</h2><p className="suave">Ordenados por número, de menor a mayor.</p><Registros docs={dentro} abrir={setVisor} destacado={destacado} /><div className="fila"><small>{plural(documentosCarpeta.total, 'documento')}</small><div className="acciones"><button disabled={paginaCarpeta===1} onClick={()=>setPaginaCarpeta(p=>p-1)}>Anterior</button><span>Página {paginaCarpeta}</span><button disabled={paginaCarpeta*12>=documentosCarpeta.total} onClick={()=>setPaginaCarpeta(p=>p+1)}>Siguiente</button></div></div></>}
        </> : seccionesCarpeta.map(([titulo, carpetas]) => <section className="seccion-carpetas" key={titulo}>
          <h2>{titulo}</h2>
          <div className="carpetas-archivo">{carpetas.map(item => {
            const archivados = gruposCarpeta.filter(g => g.carpeta[niveles.length] === item).reduce((n,g)=>n+g.cantidad,0);
            const porRevisar = pendientesCarpeta.filter(doc => rutaPendiente(doc)[niveles.length] === item).length;
            return <button type="button" key={item} onClick={() => abrirCarpeta([...niveles, item])}>
              <span className="carpeta-icono"><Icono nombre="folder_open" /></span>
              <span className="carpeta-nombre"><strong>{etiquetasCarpeta.get(item) || item}</strong>
                <small>{archivados || porRevisar ? [archivados && archivados + ' archivados', porRevisar && porRevisar + ' pendientes'].filter(Boolean).join(' · ') : 'Sin documentos'}</small>
              </span>
              <span className="carpeta-flecha" aria-hidden="true">›</span>
            </button>;
          })}</div>
        </section>)}
        {niveles.length === 3 && !cargandoCarpeta && !dentro.length && !pendientesCarpeta.length && <div className="vacio vacio-accion"><p>Todavía no hay documentos en esta carpeta.</p>{puede('cargar') && <button type="button" onClick={() => navegar('carga')}><Icono nombre="upload_file" /> Cargar documentos</button>}</div>}
        {(niveles.length === 0 || pendientesCarpeta.length > 0) && <Pendientes eliminar={puede('aprobar') ? eliminarPendiente : undefined} key={niveles.join('/')} documentos={pendientesCarpeta} ver={setVisor}
          revisar={doc => { navegar('carga'); abrirDesdeCarga(doc); }} />}
      </>}
      {sesion && pantalla === 'carga' && <>
        <div className="encabezado-carga"><p className="periodo">Archivo documental</p><h1>Carga y revisión</h1><p className="suave">Carga tus PDF: el sistema reconoce el contenido y archiva los documentos identificados.</p></div>

        {revision && <>
          <button type="button" className="volver-revision" aria-label="Volver a carga y revisión" onClick={() => { if (permitirSalida()) setRevision(null); }}><span className="volver-revision-icono" aria-hidden="true"><Icono nombre="arrow_back" /></span><span>Volver a documentos</span></button>
          {revision.estado === 'pendiente' && pendientes.length > 0 && <p className="progreso-revision" role="status">
            <strong>{revisadosSesion > 0 ? `${plural(revisadosSesion, 'revisado')} en esta sesión · ` : ''}{plural(pendientes.length, 'pendiente')}</strong>
            <progress max={revisadosSesion + pendientes.length} value={revisadosSesion} aria-label="Avance de la revisión" /></p>}
          <Revision key={revision.id} doc={revision} docs={docs} abrir={setVisor} tipos={tipos} anioMaximo={sesion.anio_maximo} anioMinimo={sesion.anio_minimo} puedeAprobar={puede('aprobar')} puedeEditarNombre={puede('cargar')} guardar={guardar} eliminarDuplicado={eliminarDuplicado} />
        </>}
        <div className="espacio-carga" hidden={Boolean(revision)}>
          {procesando && progresoEnvio.total > 0 && <section className="panel progreso-envio" aria-label="Envío de documentos"><p role="status">Enviando archivos: {progresoEnvio.enviados} de {progresoEnvio.total}. Mantén esta página abierta hasta terminar el envío.</p><progress aria-label="PDF enviados al servidor" max={progresoEnvio.total} value={progresoEnvio.enviados} /></section>}
          {archivosPorEnviar.length > 0 && !procesando && <p className="aviso"><button type="button" onClick={() => cargarArchivos(archivosPorEnviar)}>Reintentar {archivosPorEnviar.length} PDF sin confirmar</button></p>}
          {puede('cargar') && <section className="panel panel-carga">
            <div className="fila titulo-agregar"><h2>Agregar documentos</h2><span className="limite-pdf">PDF · Máx. 20 MiB por archivo</span></div>
            <input ref={selectorPDF} type="file" accept=".pdf,application/pdf" multiple hidden onChange={cargar} />
            <input ref={selectorCarpeta} type="file" webkitdirectory="" multiple hidden onChange={cargar} />
            <div className="zona-carga" data-activa={arrastrando}
              onDragOver={event => {
                if (!event.dataTransfer.types.includes('Files')) return;
                event.preventDefault();
                event.dataTransfer.dropEffect = procesando ? 'none' : 'copy';
                setArrastrando(!procesando);
              }}
              onDragLeave={event => { if (!event.currentTarget.contains(event.relatedTarget)) setArrastrando(false); }}
              onDrop={soltarArchivos}>
              <span className="zona-carga-icono"><Icono nombre="upload_file" /></span>
              <div className="zona-carga-texto"><strong>{leyendoCarpeta ? 'Leyendo la carpeta…' : procesando ? 'Enviando tus PDF…' : 'Sube una carpeta completa'}</strong><small>Incluye sus subcarpetas. Solo se enviarán archivos PDF.</small></div>
              <div className="acciones">
                <button type="button" className="primario" disabled={procesando || leyendoCarpeta} onClick={() => selectorCarpeta.current.click()}>
                  <Icono nombre="folder_open" /> Elegir carpeta
                </button>
                <button type="button" disabled={procesando || leyendoCarpeta} onClick={() => selectorPDF.current.click()}>
                  <Icono nombre="add" /> Elegir PDF
                </button>
              </div>
            </div>
            {seleccionCarga && !procesando && <section className="seleccion-carpeta" aria-label="Carpeta lista para subir">
              <div className="fila"><div><h3>{seleccionCarga.nombre}</h3><p><strong>{seleccionCarga.archivos.length} PDF</strong> · {(seleccionCarga.bytes/1024/1024).toFixed(1)} MiB · Listos para subir</p></div>
                <button className="primario" type="button" onClick={()=>cargarArchivos(seleccionCarga.archivos)}>Subir {seleccionCarga.archivos.length} PDF</button></div>
              {(seleccionCarga.otros>0||seleccionCarga.grandes>0)&&<p className="aviso">Se omitirán {seleccionCarga.otros} archivos que no son PDF y {seleccionCarga.grandes} PDF que superan 20 MiB.</p>}
              <details><summary>Ver archivos seleccionados</summary><ul>{seleccionCarga.archivos.slice(0,20).map((f,i)=><li key={i}>{f.webkitRelativePath||rutasCarga.current.get(f)||f.name}</li>)}</ul>{seleccionCarga.archivos.length>20&&<p>Y {seleccionCarga.archivos.length-20} PDF más.</p>}</details>
              <button className="cancelar-seleccion" type="button" onClick={()=>setSeleccionCarga(null)}>Cancelar selección</button>
            </section>}
            <div className="ayuda-carga"><Icono nombre="auto_awesome" /><span>El OCR y el archivo son automáticos para revisores y administradores. Solo los documentos con datos incompletos o contradictorios quedan pendientes.</span></div>
            {puede('aprobar') && <details className="filtros-busqueda opciones-carga">
              <summary>Opciones de clasificación{movimientoLote && ' · ' + movimientoLote}</summary>
              <label className="movimiento-lote">Usar cuando el sistema no pueda identificar el movimiento
              <select value={movimientoLote} disabled={procesando} onChange={e => setMovimientoLote(e.target.value)}>
                <option value="">Dejar que el sistema lo determine</option><option>Recibido</option><option>Emitido</option>
              </select>
              </label>
            </details>}
          </section>}
          {lote.length > 0 && <ResultadoLote key={carga.id} lote={lote} total={carga.total} procesando={procesando} abrir={abrirDesdeCarga} />}
          {puede('cargar') && <ProteccionInterfaz><CargasServidor api={api} actualizar={recargar} version={carga.id} /></ProteccionInterfaz>}
          <ProteccionInterfaz><Pendientes eliminar={puede('aprobar') ? eliminarPendiente : undefined} documentos={pendientes} ver={setVisor} revisar={abrirDesdeCarga}
            vacio="Estás al día. Aquí aparecerán los documentos que necesitan revisión."
            clasificar={puede('aprobar') ? clasificarPendientes : undefined} procesando={procesando} /></ProteccionInterfaz>
        </div>
      </>}
      {sesion && pantalla === 'perfil' && <Perfil api={api} roles={ROLES} iniciales={iniciales} cambiarClave={() => setCambiandoClave(true)}
        alCambiarNombre={nombre => setUser(u => ({ ...u, nombre }))} abrirDocumento={async id => { try { setVisor(await api('/documentos/' + id)); } catch (e) { setError(e.message); } }} />}
      {sesion && pantalla === 'gestion' && user.rol === 'admin' && <Gestion api={api} user={user} alRestaurar={recargar} tipos={tipos} anios={anios.filter(a => a <= anioActual)} />}
      {sesion && pantalla === 'asistente' && <AsistenteArchivo api={api} alAbrir={async(id,pagina)=>{try{const doc=await api('/documentos/'+id);setVisor({...doc,_paginaInicial:pagina});}catch(e){setError(e.message);}}}/>}
    </main>
    </div>
    {cambiandoClave && <CambiarClave cerrar={() => { setCambiandoClave(false); window.dispatchEvent(new Event('archivo-actualizado')); }} />}
    {visor && <DocumentoModal key={visor.id} doc={visor} abrir={setVisor} cerrar={() => setVisor(null)} renombrar={visor.estado === 'pendiente' ? puede('cargar') : puede('aprobar')} alRenombrar={async doc => {setVisor(doc);await recargar();}} editar={puede('aprobar') ? doc => {setVisor(null);setRevision(doc);navegar('carga');} : null} />}
  </>;
}

createRoot(document.getElementById('root')).render(<ProteccionInterfaz><App /></ProteccionInterfaz>);

