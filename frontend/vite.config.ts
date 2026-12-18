import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import tailwindcss from '@tailwindcss/vite';

const proxy = { '/api': `http://127.0.0.1:${process.env.MEMORA_PROXY_PORT ?? '8000'}` };
export default defineConfig({
  plugins: [react(), tailwindcss(), {
    name: 'memora-public-preview',
    configurePreviewServer(server) {
      server.middlewares.use('/api', (_request, response) => {
        response.statusCode = 404;
        response.end();
      });
    },
  }],
  server: { proxy, strictPort: true },
  preview: { proxy: {}, port: 5173, strictPort: true },
});
