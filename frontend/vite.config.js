import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

export default defineConfig({
  plugins: [react()],
  // Keep the REACT_APP_API_URL name that compose and older .env files use
  envPrefix: ['VITE_', 'REACT_APP_'],
  server: { host: true, port: 3000 },
  build: { outDir: 'build' },
});
