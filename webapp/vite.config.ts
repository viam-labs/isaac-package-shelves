import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import { viteSingleFile } from 'vite-plugin-singlefile';

// One self-contained index.html (Viam app hosting is proven for single files; see
// docs/reviews/fable-webapp1.md), served under /machine/<host>/, hence base './'.
export default defineConfig({
  base: './',
  plugins: [react(), viteSingleFile()],
  build: { outDir: '../apps/mailroom', emptyOutDir: true },
});
