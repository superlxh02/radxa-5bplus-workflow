import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
export default defineConfig({plugins:[vue()],build:{target:'es2022',assetsInlineLimit:2048},server:{proxy:{'/api':'http://127.0.0.1:12345'}}})
