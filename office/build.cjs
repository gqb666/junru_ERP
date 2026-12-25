// Bundle only the locked, pre-installed libraries. No network or package lifecycle hooks.
const esbuild = require('esbuild')
const path = require('node:path')
const {mkdirSync} = require('node:fs')
const target = process.argv[2]
if (!target) throw Error('Give a build directory')
mkdirSync(target, {recursive:true})
esbuild.buildSync({
  entryPoints:[path.join(__dirname, 'render.cjs')],
  bundle:true,
  platform:'node',
  format:'cjs',
  target:'node22',
  minify:true,
  legalComments:'eof',
  outfile:path.join(target,'office.cjs'),
})
