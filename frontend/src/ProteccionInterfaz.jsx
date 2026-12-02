import React from 'react';

export default class ProteccionInterfaz extends React.Component {
  state = { fallo: false };
  static getDerivedStateFromError() { return { fallo: true }; }
  componentDidCatch(error, informacion) { console.error('Error de interfaz', error, informacion.componentStack); }
  render() {
    if (!this.state.fallo) return this.props.children;
    return <section className="panel" role="alert">
      <h2>No se pudo mostrar este panel</h2>
      <p>Los archivos recibidos siguen en el servidor. Puedes consultar el historial de cargas.</p>
      <div className="acciones"><button type="button" onClick={() => this.setState({ fallo: false })}>Reintentar panel</button>
        <button type="button" onClick={() => window.location.reload()}>Actualizar página</button></div>
    </section>;
  }
}
