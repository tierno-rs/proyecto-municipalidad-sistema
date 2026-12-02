import { defineConfig } from 'vite';

export default defineConfig({
  server: {
    host: '127.0.0.1', port: 5173, strictPort: true,
    proxy: {
      '/api': {
        target: process.env.BACKEND_URL || 'http://127.0.0.1:8001',
        configure(proxy) {
          proxy.on('error', (_error, _request, response) => {
            if (response && typeof response.writeHead === 'function' && !response.headersSent) {
              response.writeHead(502, { 'Content-Type': 'application/json; charset=utf-8' });
              response.end(JSON.stringify({ detail: 'No se puede conectar con el backend. Inícialo en el puerto 8001 y vuelve a intentarlo.' }));
            }
          });
        },
      },
    },
  },
});
