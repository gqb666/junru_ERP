// Runs only in tests/ui_flow.py's temporary SQLite profile. Every business write is a UI action.
const {chromium}=require('playwright')
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict')
const {members}=JSON.parse(fs.readFileSync(0,'utf8'))
const origin='http://127.0.0.1:17366',output=process.argv[2]
assert(process.env.JUNRU_SQLITE==='sample'&&process.env.JUNRU_PORT==='17366')
const account='模拟云岚工程',order='ROLE-2709-010',payment='FLOW-2709-010'
const chrome=process.env.CHROME_PATH||'C:/Program Files/Google/Chrome/Application/chrome.exe'
const desktop={width:1440,height:910},mobile={width:390,height:844}
const results=[],errors=[]
let phase='启动',page,nav,main,id
const btn=(name,root=page)=>root.getByRole('button',{name,exact:typeof name==='string'})
const click=async(name,root=page)=>btn(name,root).click()
const panel=()=>page.getByRole('dialog')
const show=async loc=>loc.waitFor({state:'visible'})
const heading=async title=>show(main.getByRole('heading',{name:title,exact:true}))
const dialog=async title=>show(page.getByRole('dialog',{name:title,exact:true}))
const close=async()=>{await click('关闭面板',panel());await panel().waitFor({state:'hidden'})}
const hidden=async(name,root=nav)=>assert.equal(await btn(name,root).count(),0,name+' should not appear')
const field=name=>panel().getByLabel(name).first()
const state=async(month='2027-09')=>{
 const result=await page.context().request.get(origin+'/api/state?month='+month)
 assert.equal(result.status(),200)
 const data=await result.json()
 assert.equal(data.identity.id,id)
 return data
}
async function shot(title){
 if(!output)return
 if(output&&!await page.locator('dialog[open]').count()){
   const toast=page.locator('.toast:not(.bad)')
   if(await toast.isVisible()){
    await toast.getByRole('button',{name:'关闭提示'}).click({timeout:900}).catch(()=>{})
    await toast.waitFor({state:'hidden',timeout:3400})
   }
  }
  await page.mouse.move(0,0)
 await page.evaluate(()=>document.fonts.ready)
 const filename=path.join(output,title+'.jpg')
 await page.screenshot({path:filename,type:'jpeg',quality:91,animations:'disabled',caret:'hide'})
}
async function viewport(title){
 const bounds=await main.evaluate(el=>[el.scrollWidth,el.clientWidth])
 if(bounds[0]>bounds[1]+2)errors.push(title+' main scroll width '+bounds)
 const blocks=await page.locator('.panel-page:not([hidden]),.panel-body,.chat-main').evaluateAll(els=>els
  .filter(e=>e.getBoundingClientRect().width>0&&e.scrollWidth>e.clientWidth+2).map(e=>e.className))
 if(blocks.length)errors.push(title+' overflow in '+blocks.join(','))
 await shot(title)
}
async function go(name,title,group='业务工作台'){
 phase=id+'→'+title
 const trigger=btn(new RegExp('^'+group),nav)
 if(await trigger.getAttribute('aria-expanded')!=='true')await trigger.click()
 await click(name,nav)
 await heading(title)
}
async function run(){
 const browser=await chromium.launch({headless:true,executablePath:fs.existsSync(chrome)?chrome:undefined,
    args:['--disable-background-networking','--disable-component-update','--no-first-run']})
 async function login(key,landing){
   if(page)await page.context().close()
   id=key
   phase='登录 '+id
   const ctx=await browser.newContext({viewport:desktop,locale:'zh-CN',timezoneId:'Asia/Shanghai',serviceWorkers:'block'})
   await ctx.route('**/*',r=>new URL(r.request().url()).origin===origin?r.continue():r.abort())
   page=await ctx.newPage()
   page.setDefaultTimeout(5200)
   page.on('pageerror',()=>errors.push(id+' UI exception'))
   nav=page.getByRole('navigation')
   main=page.getByRole('main')
   await page.goto(origin+'/')
   await page.getByPlaceholder('输入员工账号').fill(members[key].username)
   await page.getByPlaceholder('输入登录密码').fill(members[key].password)
   await click('登录')
   await heading(landing)
   const s=await state()
   phase='对照模型工具权限 '+key
   if(!results.some(r=>r.role===s.identity.role)){
     const chat=await ctx.newPage()
     chat.setDefaultTimeout(5000)
     const fromReport=['P01','L01','F01'].includes(key)
     await chat.goto(origin+(fromReport?'/':'/#chat'))
     if(fromReport){
       await show(chat.getByRole('heading',{name:landing,exact:true}))
       const rail=chat.getByRole('navigation')
       if(await btn(/^智能体/,rail).getAttribute('aria-expanded')!=='true')await click(/^智能体/,rail)
       await click('业务聊天',rail)
     }
     const line=chat.locator('.jr-welcome-description .greeting-line')
     await show(line)
     const hint=await line.textContent()
     const month=fromReport?s.month:s.today.slice(0,7)
     const period=month.slice(0,4)+' 年 '+Number(month.slice(5))+' 月'
     const neutral=s.workspace.name+' · '+period
     assert(hint===neutral||/^[^。？！]*[0-9]+ (笔|位|条)/.test(hint),key+' '+hint)
     if(!s.assistant_rights.includes('query')||key==='A01')assert.equal(hint,neutral)
     if(key==='L01'){
       const tasks=s.review_orders.filter(o=>o.status==='待审核'&&o.signed_on.startsWith(month))
       assert(tasks.length>0)
       assert.equal(hint,(month===s.today.slice(0,7)?'本月':period)+'有 '+tasks.length+' 笔订单待审核')
     }
     if(key==='S01'){
       const mine=s.customers.filter(c=>c.owner_id===id&&c.stage==='待接收')
       assert(mine.length>0)
       assert.equal(hint,'有 '+mine.length+' 位新客户待接收')
       await chat.setViewportSize(mobile)
       await line.evaluate(n=>Promise.all(n.getAnimations({subtree:true}).map(a=>a.finished)))
       assert(await line.evaluate(n=>{
         const {left,right}=n.getBoundingClientRect()
         return left>=0&&right<=innerWidth&&n.getClientRects().length===1&&document.documentElement.scrollWidth<=innerWidth
       }),'mobile welcome must fit on one line')
       if(output)await chat.screenshot({path:path.join(output,'业务聊天-手机首页.jpg'),type:'jpeg',quality:92,animations:'disabled',caret:'hide'})
       await chat.setViewportSize(desktop)
     }
     console.log('Welcome',key,hint)
     const input=chat.getByRole('textbox',{name:'输入问题'})
     await input.fill('我能核对什么？')
     await input.press('Enter')
     await show(btn('复制 Markdown',chat))
     const text=await chat.locator('.chat-markdown').innerText()
     const reads=s.rights
     for(const [right,tool] of Object.entries({view_orders:'list_orders',view_cash:'list_payments',
                 view_inquiries:'list_inquiries',view_contracts:'list_deals',view_clients:'customer_followups',report:'sales_summary'})){
       assert.equal(text.includes(tool),reads.includes(right),key+' '+tool)
     }
     assert(!text.includes('create_order_draft'))
     results.push({role:s.identity.role,landing})
     await chat.close()
   }
   console.log('OK',key,s.identity.role,landing)
   return s
 }
 try{
   const ops=await login('P01','运营询盘')
   await hidden('财务回款');await hidden('销售台账')
   assert(!ops.orders.length&&!ops.payments.length)
   phase='运营登记询盘'
   await click('登记询盘',main)
   await dialog('登记线上询盘')
   await field('日期').fill('2027-09-16')
   await field('用户 ID').fill(account)
   await field('获取平台').selectOption('1688君如')
   await field('分组').selectOption('一组')
   await field('跟进人员').selectOption('S01')
   await field('联系电话').fill('13800009127')
   await viewport('角色-运营分配')
   await click('确认分配',panel())
   await dialog('询盘详情')
   await close()
   const opNow=await state()
   const lead=opNow.inquiries.find(i=>i.account===account)
   assert.equal(lead.status,'有效')
   assert.equal(opNow.totals.effective,ops.totals.effective+1)
   assert.equal(lead.assigned,'待接收')
   console.log('OK  ops assigned one lead')

   const sales=await login('S01','销售台账')
   assert.equal(sales.payments.length,0)
   await hidden('财务回款')
   await show(main.getByText('本月回款含往期订单 ¥28,000',{exact:true}))
   await viewport('角色-销售台账')
   await go(/^客户跟进/,'客户跟进')
   await main.getByRole('tab',{name:/待接收/}).click()
   await main.getByText(account,{exact:true}).first().click()
   await dialog('客户档案')
   phase='销售接收客户'
   await click('接收客户',panel())
   await show(btn('写跟进',panel()))
   await click('写跟进',panel())
   await dialog('新增跟进')
   await field('联系日期').fill('2027-09-17')
   await field('跟进状态').selectOption('已报价')
   await field('跟进内容').fill('模拟项目已报价，准备确认交期。')
   await field('下次跟进').fill('2027-09-18')
   await click('保存跟进',panel())
   await dialog('客户档案')
   await show(panel().getByText(/模拟项目已报价/))
   await viewport('角色-销售跟进')
   phase='销售从档案直接登记订单'
   await click('登记订单',panel())
   await dialog('登记订单')
   assert.equal(await field('客户名称').inputValue(),account)
   await field('合同编号').fill(order)
   await field('签约日').fill('2027-09-18')
   await field('第1项产品').selectOption('方形')
   await field('第1项金额').fill('12500')
   await viewport('角色-销售录单')
   await click('登记并提交审核',panel())
   await dialog('订单详情')
   await hidden('审核通过',panel())
   await close()
   const signed=await state()
   const contract=signed.orders.find(o=>o.number===order)
   assert.equal(contract.status,'待审核')
   assert.equal(signed.totals.sales,sales.totals.sales)
   assert.equal(signed.inquiries.find(i=>i.id===lead.id).assigned,'已接收')
   assert(!signed.contract_orders.some(o=>o.number===order))
   await page.setViewportSize(mobile)
   await viewport('角色-销售手机')
   console.log('OK  customer accepted, follow-up saved, pending excluded')

   const second=await login('S02','销售台账')
   assert(!second.orders.some(o=>o.number===order))
   assert(!second.inquiries.some(i=>i.account===account))
   assert(!second.customers.some(c=>c.name===account))
   await viewport('角色-其他组销售')
   const sup=await login('L01','销售台账')
   await go(/^订单审核/,'订单审核','团队管理')
   await show(main.getByLabel('跨月待审核'))
   await main.getByLabel('跨月待审核').getByRole('button',{name:/2027 年 8 月/}).click()
   await show(main.getByText('ROLE-AUG-PENDING',{exact:true}))
   await click('下个月',main)
   await show(main.getByText(order,{exact:true}).first())
   await main.getByPlaceholder('搜索订单或销售').fill(order)
   await viewport('角色-组长审核')
   await main.getByText(order,{exact:true}).first().click()
   await dialog('订单详情')
   phase='组长审核通过'
   await click('审核通过',panel())
   await panel().waitFor({state:'hidden'})
   const approved=await state()
   assert.equal(approved.totals.sales,sup.totals.sales+1250000)
   assert.equal(approved.contract_orders.filter(o=>o.number===order).length,1)
   console.log('OK  different group isolated, team approval posted once')

   const checklist=await login('P01','运营询盘')
   await go(/^成交表/,'成交表')
   await main.getByPlaceholder('客户或合同号').fill(order)
   await main.getByText(order,{exact:true}).first().click()
   await dialog('成交资料')
   assert(checklist.contract_orders.some(o=>o.number===order&&o.deal.match.selected_id===lead.id))
   await viewport('角色-运营核对')
   phase='运营确认关联'
   await click('确认核对',panel())
   await panel().waitFor({state:'hidden'})
   assert((await state()).contract_orders.some(o=>o.number===order&&o.deal.match.verified))
   console.log('OK  auto-linked inquiry verified by ops')

   const fin=await login('F01','财务回款')
   await hidden('销售台账');await hidden(/^运营询盘/)
   assert.equal(fin.orders.length,0)
   assert(fin.cash_orders.every(o=>!('channel' in o)))
   phase='财务分摊到账'
   await click('登记到账',main)
   await dialog('登记到账')
   await field('外部流水号').fill(payment)
   await field('实际到账日').fill('2027-10-03')
   await field('付款方').fill('模拟代付单位')
   await field('到账金额').fill('5000')
   await click('选择合同',panel())
   await field('搜索可分配合同').fill(account)
   assert.equal(await panel().getByRole('combobox',{name:'分配合同',exact:true}).locator('option').count(),2)
   await panel().getByRole('combobox',{name:'分配合同',exact:true}).selectOption(contract.id)
   assert.equal(Number(await field('分配金额').inputValue()),5000)
   await viewport('角色-财务回款')
   await click('确认到账',panel())
   await dialog('流水详情')
   await close()
   const oct=await state('2027-10')
   assert(oct.payments.some(p=>p.number===payment&&p.splits.length===1))
   assert.equal(oct.totals.net_received,500000)
   assert.equal(oct.totals.allocated,500000)
   await page.setViewportSize(mobile)
   await main.getByRole('textbox',{name:/付款方、客户/}).fill(account)
   await show(main.getByText(payment,{exact:false}).first())
   assert(!((await main.innerText()).includes('¥ -0')))
   assert(await main.locator('table.payments').evaluate(t=>t.scrollWidth<=t.clientWidth+2&&t.parentElement.scrollWidth<=t.parentElement.clientWidth+2))
   await viewport('角色-财务手机')
   await main.getByRole('textbox',{name:/付款方、客户/}).fill('')
   await main.getByRole('tab',{name:'跨月待分配'}).click()
   await show(main.getByLabel('跨月余额核对'))
   await main.getByRole('tab',{name:/月末 .*笔/}).click()
   await show(main.getByText(/按所选月末查看/))
   assert.equal(oct.cash_balance.opening+oct.cash_balance.movement,oct.cash_balance.closing)
   await viewport('角色-财务跨月余额')
   console.log('OK  October cash allocated to September contract')

   const mg=await login('B01','经营总览')
   await hidden('登记订单',main)
   assert.equal(mg.totals.sales,49850000)
   assert.equal(mg.totals.cash,32800000)
   await viewport('角色-管理层九月')
   await click('下个月',main)
   await show(main.getByText('2027 年 10 月',{exact:false}).first())
   const mgOct=await state('2027-10')
   assert.equal(mgOct.totals.sales,0)
   assert.equal(mgOct.totals.cash,500000)
   await viewport('角色-管理层十月')
   console.log('OK  managers see signing and cash by different dates')

   const sys=await login('A01','模型配置')
   assert(!sys.orders.length&&!sys.payments.length&&!sys.customers.length&&!sys.inquiries.length)
   await hidden('销售台账');await hidden('财务回款')
   await go('助手权限','助手权限','系统设置')
   await viewport('角色-系统管理员')
   await go('角色权限','角色权限','系统设置')
   await go('部门与成员','部门与成员','系统设置')
   console.log('OK  administrators have settings without business rows')

   const owner=await login('U0','销售台账')
   assert.equal(owner.orders.filter(o=>o.number===order).length,1)
   assert.equal(owner.contract_orders.filter(o=>o.number===order).length,1)
   assert.equal(owner.orders.find(o=>o.number===order).due_end,1250000)
   assert.equal((await state('2027-10')).orders.find(o=>o.number===order).due_end,750000)
   await go('操作记录','操作记录','系统设置')
   await viewport('角色-负责人复核')
   assert.equal(new Set(results.map(r=>r.role)).size,7)
   assert.deepEqual(errors,[])
   console.log('PASS  seven roles, one shared ledger, 12500 signed / 5000 paid / 7500 open')
 }catch(e){
   if(page&&!page.isClosed()&&await main.isVisible())await shot('临时角色错误').catch(()=>{})
   console.error('FAIL',phase,String(e.message||'').split('\n')[0],String(e.stack||'').split('\n').find(l=>l.includes('ui_roles.cjs:')&&l.includes('at '))?.split('ui_roles.cjs:').at(-1))
   process.exitCode=1
 }finally{await browser.close()}
}
run().catch(()=>{console.error('Failed to start isolated browser');process.exitCode=1})