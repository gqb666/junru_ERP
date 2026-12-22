const {chromium}=require('playwright')
const {pathToFileURL}=require('node:url')
const {resolve,dirname,join}=require('node:path')
const assert=require('node:assert/strict')
async function run(){
 const source=resolve(process.argv[2])
 const browser=await chromium.launch({headless:true,executablePath:process.env.CHROME_PATH||'C:/Program Files/Google/Chrome/Application/chrome.exe'})
 try{
  const ctx=await browser.newContext({viewport:{width:1440,height:910},locale:'zh-CN',reducedMotion:'reduce',offline:true})
  const errors=[]
  const p=await ctx.newPage()
  p.on("request",r=>{if(!r.url().startsWith("file:")&&!r.url().startsWith("data:"))errors.push("network")})
  p.on("pageerror",e=>errors.push(e.message))
  p.setDefaultTimeout(5000)
  await p.goto(pathToFileURL(source).href)
  try{
   await p.getByRole('heading',{name:'订单审核'}).waitFor()
   await p.locator('.review tbody tr').first().click()
   await p.getByText('审核进度').waitFor()
   await p.getByRole('button',{name:'切换深色模式'}).click()
   await p.screenshot({path:join(dirname(source),'离线预览-审核.png'),animations:'disabled'})
   await p.getByRole('button',{name:'返回',exact:true}).click()
   for(const id of ['S01','L01','F01','B01','P01','U0']){
    await Promise.all([p.waitForEvent('load'),p.selectOption('#as',id)])
    await p.locator('#main-view h1').first().waitFor()
    assert.equal(await p.locator('#as').inputValue(),id)
    const roles=await p.locator('.sidebar').innerText()
    if(id==='F01')assert(!roles.includes('客户跟进'))
    if(id==='S01')assert(!roles.includes('订单审核'))
    assert.equal(await p.locator('.brand img').evaluate(el=>el.naturalWidth>0),true)
   }
   assert.deepEqual(errors,[])
   console.log('PASS offline preview, 6 sample roles, 0 network requests')
  }catch(e){console.log(errors);throw e}
 }finally{await browser.close()}
}
run().catch(e=>{console.error(e);process.exitCode=1})
