import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

export default defineConfig({
  plugins: [react()],
  build: {
    rollupOptions: {
      output: {
        manualChunks: {
          vendor_react: ['react', 'react-dom'],
          vendor_markdown: [
            'react-markdown',
            'remark-gfm',
            'rehype-highlight',
            'rehype-sanitize',
            'highlight.js',
          ],
          vendor_icons: ['lucide-react'],
        },
      },
    },
  },
  server: {
    port: 5173,
    watch: {
      ignored: ['**/public/**'],
    },
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
        ws: true,
      },
    },
  },
});