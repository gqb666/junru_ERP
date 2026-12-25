// No user code or user-selected executable. A job is one JSON value on stdin.
const fs = require('node:fs')
const {word} = require('./word.cjs')
const {deck} = require('./slides.cjs')

const palettes = {
  ocean: {ink:'142F46', accent:'067C76', pale:'E4F4F2', secondary:'3270B2', note:'526679'},
  forest:{ink:'183830', accent:'307757', pale:'E7F3EB', secondary:'B07930', note:'51665B'},
  clay:  {ink:'402D35', accent:'B74631', pale:'FBEDE6', secondary:'385070', note:'766166'},
}

async function main(){
  if(process.argv[2]==='--check'){
    const doc = await word({title:'文档', sections:[{paragraphs:['验证正文']}]}, palettes.ocean)
    const ppt = await deck({title:'演示', slides:[{title:'题目', body:'验证正文'}]}, palettes.ocean)
    if([doc,ppt].some(b=>b.length<1000 || b[0]!==80 || b[1]!==75))throw Error('invalid output')
    process.stdout.write('office-ready')
    return
  }
  const input = JSON.parse(fs.readFileSync(0, 'utf8'))
  const palette = palettes[input.theme || 'ocean']
  const render = {docx:word,pptx:deck}[input.kind]
  if(!render || !palette)throw Error('format')
  const data = await render(input, palette)
  if(data.length>5*1024*1024)throw Error('size')
  process.stdout.write(data)
}
main().catch(()=>{process.stderr.write('Office rendering failed.');process.exitCode=1})
