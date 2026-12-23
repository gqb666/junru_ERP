import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
export default defineConfig({
 plugins: [react()],
 build: {target:'es2022',sourcemap:false,rollupOptions:{
  output:{manualChunks(moduleId){
    if(!moduleId.includes('/node_modules/'))return
    if(/\/node_modules\/(react|react-dom|react-is|scheduler|motion|motion-dom|motion-utils|framer-motion|lucide-react)\//.test(moduleId))return 'vendor'
    if(/\/node_modules\/(@ant-design|antd)\//.test(moduleId))return 'chat-components'
    if(/\/node_modules\/(react-markdown|remark-|unified|remark-gfm|micromark|mdast-|hast-|unist-)/.test(moduleId))return 'markdown'
    return undefined
  }}
 }}
})