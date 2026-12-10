import React from 'react';

export default class ProteccionInterfaz extends React.Component {
  state = { fallo: false };
  static getDerivedStateFromError() { return { fallo: true }; }
  componentDidCatch(error, informacion) { console.error('Error de interfaz', error, informacion.componentStack); }
  render() {
    if (!this.state.fallo) return this.props.children;
    return <section className="panel" role="alert">
      <h2>No se pudo mostrar este panel</h2>
      <p>{this.props.mensaje || 'Ocurrió un error al mostrar esta sección. Tus datos no se han perdido: reintenta o actualiza la página. Si se repite, avisa al administrador.'}</p>
      <div className="acciones"><button type="button" onClick={() => this.setState({ fallo: false })}>Reintentar panel</button>
        <button type="button" onClick={() => window.location.reload()}>Actualizar página</button></div>
    </section>;
  }
}
