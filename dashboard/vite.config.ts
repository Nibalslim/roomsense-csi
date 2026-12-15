import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

// base './' so the same build works on Vercel (root) and GitHub Pages
// (served from a /<repo>/ sub-path) without rebuilding.
export default defineConfig({
  plugins: [react()],
  base: './',
});
