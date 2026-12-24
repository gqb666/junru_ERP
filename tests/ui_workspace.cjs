// Uses ui_flow.py's temporary SQLite profile and synthetic businesses only.
const {chromium}=require('playwright')
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict')
const waitForRoom=require('./ui_capacity.cjs')
const {members}=JSON.parse(fs.readFileSync(0,'utf8'))
const origin='http://127.0.0.1:17366',output=process.argv[2]
assert(process.env.JUNRU_SQLITE==='sample'&&process.env.JUNRU_PORT==='17366')
const chrome=process.env.CHROME_PATH||'C:/Program Files/Google/Chrome/Application/chrome.exe'
const widths=[1440,1280,390],errors=[],measurements=[],ratios=[]
const save=async (p,name)=>{if(output&&await p.locator('.panel-layer').count())await p.waitForTimeout(230);if(output)await p.screenshot({path:path.join(output,name+'.jpg'),type:'jpeg',quality:94,animations:'disabled',caret:'hide'})}
const btn=(node,name)=>node.getByRole('button',{name,exact:typeof name==='string'})
const show=async el=>el.waitFor({state:'visible'})
const main=p=>p.locator('#main-view')
async function login(browser,key='U0'){
 const ctx=await browser.newContext({viewport:{width:1440,height:920},locale:'zh-CN',timezoneId:'Asia/Shanghai',serviceWorkers:'block',reducedMotion:'reduce'})
 await ctx.route('**/*',r=>new URL(r.request().url()).origin===origin?r.continue():r.abort())
 const p=await ctx.newPage()
 p.on('pageerror',e=>{errors.push(e.message);console.log('pageerror',e.message)})
 p.setDefaultTimeout(6000)
 await p.goto(origin+'/',{waitUntil:'networkidle'})
 await p.getByPlaceholder('输入员工账号').fill(members[key].username)
 await p.getByPlaceholder('输入登录密码').fill(members[key].password)
 if(process.env.JUNRU_QA_SETTLE_MS)await p.waitForTimeout(Number(process.env.JUNRU_QA_SETTLE_MS))
 await waitForRoom(p)
 const login=await Promise.all([p.waitForResponse(r=>r.url().endsWith('/session/login')),btn(p,'登录').click()])
 assert.equal(login[0].status(),200,'login did not succeed')
 await show(main(p))
 return p
}
async function visit(p,route){
 await p.evaluate(r=>location.hash=r,route)
 await p.waitForTimeout(230)
 await show(main(p))
}
async function scan(p,prefix){
 for(const width of widths){
  await p.setViewportSize({width,height:width===390?844:920})
  for(const route of ['inquiries','clients','sales','deals','cash','ads','online','stores','approval','plans','insights','chat','agent1688','files','skills','studio','drafts','agents','connections','models','staff','permissions','assistant_access','audit']){
   await visit(p,route)
   const row=await p.evaluate(()=>{
    const panel=document.querySelector('#main-view')
    const items=[panel,...panel.querySelectorAll('*')].filter(e=>e.clientWidth>0&&e.scrollWidth>e.clientWidth+2&&
     (e===panel||['scroll','auto'].includes(getComputedStyle(e).overflowX))&&!e.matches('textarea,input,.tabs,.switcher,.agent-note-text'))
    const rgb=css=>(css.match(/[\d.]+/g)||[]).map(Number)
    function light([r,g,b]){
     const linear=[r,g,b].map(c=>c/255<=.04045?c/255/12.92:((c/255+.055)/1.055)**2.4)
     return .2126*linear[0]+.7152*linear[1]+.0722*linear[2]
    }
    const contrast=[...panel.querySelectorAll('button.btn:not(:disabled),.aa-segment button[aria-pressed=true],.perm-levels input:checked+span,.tabs button[aria-selected=true],.switcher button[aria-selected=true]')].filter(e=>e.getClientRects().length&&e.innerText.trim()).map(el=>{
      let bg=el
      while(bg.parentElement&&rgb(getComputedStyle(bg).backgroundColor)[3]===0)bg=bg.parentElement
      const a=light(rgb(getComputedStyle(el).color)),b=light(rgb(getComputedStyle(bg).backgroundColor))
      return [el.innerText.trim().slice(0,14),Number(((Math.max(a,b)+.05)/(Math.min(a,b)+.05)).toFixed(3)),el.matches('.btn.primary')]
    })
    return {title:panel.querySelector('h1')?.innerText,contrast,wide:items.map(e=>[e.className,e.scrollWidth-e.clientWidth]),tables:[...panel.querySelectorAll('table')].map(t=>[t.className,t.offsetWidth]).filter(r=>r[1])}
   })
   measurements.push({prefix,width,route,...row})
   ratios.push(...row.contrast.map(([name,ratio,primary])=>({prefix,width,route,name,ratio,primary})))
   if(row.wide.length)console.log('WIDTH',width,route,JSON.stringify(row.wide))
   if(output&&['sales','approval','inquiries','plans','ads','cash','assistant_access','online','deals'].includes(route))await save(p,prefix+'-'+width+'-'+route)
  }
 }
 if(output)fs.writeFileSync(path.join(output,'widths.json'),JSON.stringify(measurements,null,2))
}
const pageDialog=p=>p.locator('.document-page .panel-box')
const gate=p=>p.locator('dialog.write-dialog[open]')
const hidden=async el=>el.waitFor({state:'hidden'})
const loadData=p=>p.evaluate(()=>fetch('/api/state?month=2027-09',{headers:{'X-Junru':'workspace'}}).then(r=>r.json()))
async function frameCheck(p,label){
 const errors=await p.evaluate(()=>[...document.querySelectorAll('.panel-body,.panel-head,.panel-page,.panel-foot,.document-page .form-grid,.grid-scroll,.write-dialog,.jr-picker,.top,.page-title,#main-view,.table-tools')]
  .filter(e=>e.clientWidth&&e.scrollWidth>e.clientWidth+2)
  .map(e=>[e.className,e.scrollWidth,e.clientWidth]))
 assert.deepEqual(errors,[],label+' '+JSON.stringify(errors))
}
async function forms(p){
 await p.setViewportSize({width:1280,height:820})
 await visit(p,'sales')
 await btn(main(p),'登记订单').first().click()
 const edit=pageDialog(p)
 await show(edit)
 assert((await edit.boundingBox()).width>960)
 const date=edit.getByLabel(/^签约日/).first()
 await date.fill('2027-09-14')
 await date.press('ArrowDown')
 const cal=p.locator('.calendar')
 await show(cal)
 await show(btn(cal,'2027-09-14'))
 await frameCheck(p,'date')
 await save(p,'合同录入-中文日历')
 await p.keyboard.press('ArrowRight')
 await p.keyboard.press('Enter')
 assert.equal(await date.inputValue(),'2027-09-15')
 await hidden(cal)
 await date.click()
 await btn(cal,'2027-09-18').click()
 assert.equal(await date.inputValue(),'2027-09-18')
 const code=edit.getByLabel(/^合同编号/).first()
 await code.fill('模拟单据-0922')
 await edit.getByLabel('客户名称',{exact:true}).first().fill('模拟订单')
 await edit.getByLabel('第1项产品').selectOption('方形')
 await edit.getByLabel('第1项金额').fill('8200')
 await frameCheck(p,'order')
 await save(p,'销售登记订单')
 await btn(edit,'返回').click()
 await show(btn(gate(p),'继续编辑'))
 await save(p,'未保存提醒')
 await btn(gate(p),'继续编辑').click()
 assert.equal(await code.inputValue(),'模拟单据-0922')
 await p.keyboard.press('Escape')
 await show(gate(p))
 await p.keyboard.press('Escape')
 await hidden(gate(p))
 assert.equal(await code.inputValue(),'模拟单据-0922')
 await p.evaluate(()=>history.back())
 await show(gate(p))
 await btn(gate(p),'放弃修改').click()
 await hidden(edit)
 await show(main(p))
 await visit(p,'approval')
 const pending=main(p).locator('table.review tbody tr').first()
 await pending.click()
 await show(edit.getByText('审核进度'))
 assert.equal(await edit.locator('input:disabled').count(),0)
 await save(p,'订单审核详情')
 await frameCheck(p,'review')
 await btn(edit,'审核通过').click()
 await show(gate(p))
 assert.match(await gate(p).innerText(),/合同金额/)
 await save(p,'审核前核对')
 await btn(gate(p),'返回核对').click()
 await p.setViewportSize({width:390,height:844})
 await frameCheck(p,'narrow approval')
 await save(p,'手机订单详情')
 await btn(edit,'返回').click()
 await hidden(edit)
 await p.setViewportSize({width:1280,height:820})
 await visit(p,'permissions')
 const why=main(p).locator('.why-disabled').filter({hasText:'恢复默认'}).first()
 await why.hover()
 await show(why.getByRole('tooltip'))
 await why.focus()
 await show(why.getByRole('tooltip'))
 await save(p,'禁用提示')
 await p.keyboard.press('Escape')
 await hidden(why.getByRole('tooltip'))
 await visit(p,'plans')
 await btn(main(p),'设置目标').click()
 const period=p.locator('.panel-page:not([hidden]) .date-field')
 await period.locator('button.date-trigger').click()
 await btn(cal,'9 月').click()
 assert.match(await period.locator('input').inputValue(),/-09$/)
 await btn(p,'关闭面板').click()
 if(await gate(p).isVisible())await btn(gate(p),'放弃修改').click()
 await visit(p,'inquiries')
 await btn(main(p),'登记询盘').click()
 const panel=p.locator('.panel-page:not([hidden])')
 const store=panel.getByLabel(/^获取平台/).first()
 await store.click()
 await show(p.getByLabel('搜索选项'))
 await p.getByLabel('搜索选项').fill('君梦')
 await save(p,'店铺下拉搜索')
 await p.keyboard.press('Enter')
 assert.equal(await store.inputValue(),'1688君梦')
 await btn(panel,'关闭面板').click()
 await btn(gate(p),'放弃修改').click()
 await hidden(panel)
 await p.keyboard.press('Control+k')
 await p.getByPlaceholder('查客户、合同号、流水或页面').fill('订单审核')
 await p.keyboard.press('Enter')
 await show(main(p).getByRole('heading',{name:'订单审核'}))
 console.log('PASS documents · timeline · date/month · editable search · unsaved · disabled · approval')
}

async function payments(p){
 const edit=pageDialog(p),number='JR-SAFE-01'
 await visit(p,'cash')
 async function enter(id){
  await btn(main(p),'登记到账').click()
  await edit.getByLabel(/^外部流水号/).first().fill(id)
  await edit.getByLabel(/^实际到账日/).first().fill('2027-09-18')
  await edit.getByLabel(/^付款方/).first().fill('模拟财务公司')
  await edit.getByLabel(/^到账金额/).first().fill('4280.5')
  await btn(edit,'确认到账').click()
  await show(gate(p))
  assert.match(await gate(p).innerText(),/4,280\.50/)
 }
 let mode='drop-after'
 const payloads=[]
 await p.route('**/api/command',async route=>{
   const r=route.request(),payload=r.postDataJSON()
   if(payload.action!=='receipt')return route.continue()
   payloads.push([r.postData(),r.headers()['idempotency-key']])
   if(mode==='drop-after'){await route.fetch();mode='normal';return route.abort('failed')}
   if(mode==='drop-before')return route.abort('failed')
   if(mode==='malformed')return route.fulfill({contentType:'application/json',status:200,body:'{'})
   return route.continue()
 })
 await enter(number)
 await save(p,'到账前核对')
 await btn(gate(p),'确认提交').click()
 await show(btn(gate(p),'原样重试'))
 assert(await p.evaluate(()=>document.querySelector('.write-dialog').matches(':modal')))
 await p.keyboard.press('Escape')
 await show(gate(p))
 await frameCheck(p,'unknown')
 await save(p,'回执丢失')
 await btn(gate(p),'原样重试').click()
 await show(edit.getByRole('heading',{name:'流水详情'}))
 assert.equal(payloads.length,2)
 assert.deepEqual(payloads[0],payloads[1])
 assert.equal(payloads[0][1],JSON.parse(payloads[0][0]).key)
 assert.equal((await loadData(p)).payments.filter(row=>row.number===number).length,1)
 await btn(edit,'返回').click()
 await hidden(edit)
 await enter(number)
 await btn(gate(p),'确认提交').click()
 await show(edit.getByText(/流水号已登记/))
 assert.equal(await edit.getByLabel(/^付款方/).first().inputValue(),'模拟财务公司')
 mode='drop-before'
 await edit.getByLabel(/^外部流水号/).first().fill('JR-SAFE-02')
 await btn(edit,'确认到账').click()
 await btn(gate(p),'确认提交').click()
 await btn(gate(p),'核对提交状态').click()
 await show(edit.getByText(/旧请求已关闭/))
 const previous=payloads.at(-1)
 mode='normal'
 await btn(edit,'确认到账').click()
 await btn(gate(p),'确认提交').click()
 await show(edit.getByRole('heading',{name:'流水详情'}))
 assert.notEqual(payloads.at(-1)[1],previous[1])
 assert.equal((await loadData(p)).payments.filter(row=>row.number==='JR-SAFE-02').length,1)
 await btn(edit,'返回').click()
 await hidden(edit)
 mode='malformed'
 await enter('JR-SAFE-03')
 await btn(gate(p),'确认提交').click()
 await show(btn(gate(p),'原样重试'))
 const stored=await p.evaluate(()=>JSON.stringify(sessionStorage))
 assert(stored.includes(payloads.at(-1)[1]))
 assert(!stored.includes('JR-SAFE-03')&&!stored.includes('模拟财务公司'))
 p.once('dialog',async dialog=>dialog.accept())
 await p.reload()
 await show(btn(gate(p),'核对提交状态'))
 await btn(gate(p),'核对提交状态').click()
 await hidden(gate(p))
 assert.equal((await loadData(p)).payments.filter(row=>row.number==='JR-SAFE-03').length,0)
 await p.unroute('**/api/command')
 console.log('PASS lost response after commit · original key · rejected data · late request closed · interrupted reload')
}
async function rapid(p){
 const seen=[],cancelled=[]
 await p.addInitScript(()=>{
  const fetch=window.fetch
  window.readLog={starts:[],aborts:[]}
  window.fetch=(url,init={})=>{
   if(String(url).match(/\/api\/(work\/files|commerce\/state|chat\/1688\/skills|chat\/(1688\/)?history|chat\/conversations|work\/playbooks)$/)){
    window.readLog.starts.push(url)
    return new Promise((resolve,reject)=>{
     const id=setTimeout(()=>fetch(url,init).then(resolve,reject),3500)
     init.signal?.addEventListener('abort',()=>{clearTimeout(id);window.readLog.aborts.push(url);reject(new Error('aborted'))},{once:true})
    })
   }
   return fetch(url,init)
  }
 })
 await p.reload()
 await show(main(p))
 // The authorized title index belongs to the session and survives unmounting the history pane.
 // All route-bound fetches must still abort immediately when their page unmounts.
 await p.waitForFunction(()=>window.readLog.starts.some(u=>u.endsWith('chat/conversations')))
 for(const [name,test] of [['files','work/files'],['connections','commerce/state'],['agent1688','chat/1688/skills'],['chat',''],['files','work/files'],['sales','']]){
  const start=await p.evaluate(()=>window.readLog.starts.length)
  await p.evaluate(r=>location.hash=r,name)
  if(name==='chat')await show(p.getByRole('heading',{name:'业务聊天',exact:true}))
  if(test)await p.waitForFunction(([n,match])=>window.readLog.starts.slice(n).some(v=>v.includes(match)),[start,test])
 }
 await show(main(p).getByRole('heading',{name:'销售台账'}))
 const log=await p.evaluate(()=>window.readLog)
 seen.push(...log.starts);cancelled.push(...log.aborts)
 assert.equal(seen.filter(x=>x.endsWith('files')).length,2)
 assert.equal(seen.filter(x=>x.endsWith('chat/conversations')).length,1)
 const owned=seen.filter(u=>!u.endsWith('chat/conversations'))
 assert(owned.includes('/api/chat/1688/skills'))
 assert.deepEqual(cancelled.sort(),owned.sort())
 assert.equal(await p.locator('.unified-history').count(),0)
 assert.equal(await p.locator('.frame>.sidebar nav').count(),1)
 await p.evaluate(()=>location.hash='studio')
 await show(p.getByRole('heading',{name:'我的智能体',exact:true}))
 await p.waitForFunction(()=>!document.querySelector('.unified-history .chat-progress'))
 assert.equal(await p.locator('.workspace .unified-history').count(),1)
 assert.equal(await p.locator('.unified-history [role=alert]').count(),0)
 assert.equal(await p.evaluate(()=>window.readLog.starts.filter(u=>u.endsWith('chat/conversations')).length),1)
 console.log('PASS 6 rapid navigation changes, shared index requested once, aborted '+owned.length+' obsolete reads')
}

async function tableCheck(p,mode){
 for(const width of widths){
  await p.setViewportSize({width,height:width===390?844:920})
  await visit(p,'online')
  const table=p.locator('table.online-stores')
  await btn(main(p),'费用').click()
  const first=table.locator('tbody tr').first()
  await first.locator('td.grid-toggle button').click()
  assert((await table.locator('.grid-extra dl dt').count())>7)
  await frameCheck(p,'online details')
  await first.evaluate(el=>el.scrollIntoView({block:'center'}))
  await save(p,mode+'-details-'+width)
  await first.locator('.grid-toggle button').click()
  for(const [route,tabs] of [
    ['online',['销售转化','周转化','月度趋势','同比与环比']],
    ['ads',['阶段汇总','工具对比','店铺进度','费用计划']],
    ['sales',['汇总明细表','艾总看的汇总表']],
    ['deals',['平台汇总','利润与核对','销售群报单','来源汇总']],
    ['cash',['跨月待分配']],
    ['approval',[/已审核/]]
  ]){
   if(route!=='online')await visit(p,route)
   for(const name of tabs){
    const tab=main(p).getByRole('tab',{name,exact:typeof name==='string'}).first()
    await tab.click()
    await p.waitForTimeout(70)
    await frameCheck(p,mode+' '+width+' '+route+' '+name)
   }
  }
 }
 console.log('PASS secondary tabs and metric details '+mode)
}

async function run(){
 const browser=await chromium.launch({executablePath:fs.existsSync(chrome)?chrome:undefined,headless:true,
  args:['--disable-extensions','--disable-background-networking','--renderer-process-limit=2','--disable-gpu']})
 try{
  const p=await login(browser)
  try{
   await forms(p)
   await payments(p)
   await tableCheck(p,'day')
   await scan(p,'day')
   await p.setViewportSize({width:1280,height:820})
   await btn(p,'切换深色模式').click()
   await p.reload()
   await show(main(p))
   assert.equal(await p.locator('html').getAttribute('data-theme'),'dark')
   await scan(p,'night')
   await tableCheck(p,'night')
   await btn(p,'个人菜单').click()
   await btn(p,'切换浅色模式').click()
   assert.equal(await p.locator('html').getAttribute('data-theme'),'light')
   await rapid(p)
   assert.deepEqual(measurements.filter(r=>r.wide.length),[])
   for(const prefix of ['day','night']){
    const checked=ratios.filter(x=>x.prefix===prefix),primary=checked.filter(r=>r.primary)
    console.log(prefix,'contrast checks',checked.length,'minimum',Math.min(...checked.map(x=>x.ratio)),'primary',Math.min(...primary.map(x=>x.ratio)))
    assert(primary.length>0)
    assert.deepEqual(checked.filter(r=>!(r.ratio>=4.5)).slice(0,12),[])
   }
  }catch(e){await save(p,'error');throw e}
  assert.deepEqual(errors,[])
  console.log('Workspace pages:',measurements.length)
 }finally{await browser.close()}
}
run().catch(e=>{console.error(e);process.exitCode=1})
