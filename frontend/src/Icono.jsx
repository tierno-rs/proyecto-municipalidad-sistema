import React from 'react';

// Ícono de Material Symbols; decorativo para los lectores de pantalla.
export function Icono({ nombre }) {
  return <span className="material-symbols-outlined" aria-hidden="true">{nombre}</span>;
}
