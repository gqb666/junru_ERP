// Run via ui_flow.py. Browser traffic is restricted to the disposable loopback instance.
const assert = require("node:assert/strict")
const fs = require("node:fs")
const path = require("node:path")
const { chromium } = require("playwright")
const origin = "http://127.0.0.1:17366"
const output = process.argv[2]
let phase = "browser startup"

async function run() {
  const {ticket, baseUrl, apiKey, testOperator, secondId} = JSON.parse(fs.readFileSync(0, "utf8"))
  assert(ticket && process.env.JUNRU_SQLITE === "sample" && process.env.JUNRU_PORT === "17366")
  assert.equal(new URL(baseUrl).hostname, "127.0.0.1")
  const chrome = process.env.CHROME_PATH || "C:/Program Files/Google/Chrome/Application/chrome.exe"
  const browser = await chromium.launch({
    headless: true,
    executablePath: fs.existsSync(chrome) ? chrome : undefined,
    args: ["--disable-background-networking", "--disable-component-update", "--no-first-run"],
  })
  try {
    const context = await browser.newContext({
      viewport: { width: 1280, height: 720 }, locale: "zh-CN",
      timezoneId: "Asia/Shanghai", serviceWorkers: "block",
    })
    const failures = []
    await context.route("**/*", async (route) => {
      if (new URL(route.request().url()).origin === origin) return route.continue()
      failures.push("Unexpected external request")
      await route.abort()
    })
    const page = await context.newPage()
    page.setDefaultTimeout(8000)
    page.on("pageerror", () => failures.push("UI exception"))
    page.on("response", (r) => {
      if (r.status() >= 400) failures.push("HTTP " + r.status() + " " + new URL(r.url()).pathname)
    })
    const role = (r, n, scope = page) => scope.getByRole(r, { name: n, exact: typeof n === "string" })
    const click = (name, scope) => role("button", name, scope).click()
    const tab = (name) => role("tab", name).click()
    const show = (locator) => locator.waitFor({ state: "visible" })
    const heading = (name) => show(role("heading", name))
    const text = (name, scope = page) => scope.getByText(name, { exact: true })
    const nav = page.getByRole("navigation",{name:"工作区导航"})
    const main = page.getByRole("main")
    const assistant = role("complementary", "智能录单助手")
    const parseAndWait = async (title) => {
      const consent = assistant.getByRole("checkbox", {name: "同意将本次文字"})
      await show(consent)
      assert.equal(await consent.isChecked(), false)
      await consent.check()
      await click("开始解析", assistant)
      await role("heading", title, assistant).waitFor({ state: "visible", timeout: 120_000 })
    }
    const capture = async (name) => {
      if (!output) return
      await page.locator(".toast").waitFor({ state: "hidden" })
      await page.mouse.move(1, 1)
      await page.evaluate(() => document.fonts.ready)
      await page.screenshot({
        path: path.join(output, name + ".jpg"), type: "jpeg", quality: 94,
        animations: "disabled", caret: "hide",
      })
    }
    const closeDrawer = async () => {
      await click("收起助手", assistant)
      await assistant.waitFor({ state: "hidden" })
    }
    const assertBounds = async () => {
      const bounds = await main.evaluate(n => [n.clientWidth, n.scrollWidth])
      assert(bounds[1] <= bounds[0] + 1, "Workspace content exceeds viewport")
    }
    const checkBrand = async container => {
      const image = page.locator(container + " img.company-mark")
      await show(image)
      await page.waitForFunction(img => {
        const box = img.getBoundingClientRect()
        return img.complete && img.naturalWidth > 0 && img.naturalHeight > 0 &&
          box.width > 0 && box.height > 0 && box.top >= 0 && box.left >= 0 &&
          box.right <= innerWidth && box.bottom <= innerHeight &&
          Number(getComputedStyle(img).opacity) > 0
      }, await image.elementHandle())
    }

    phase = "login and September totals"
    await page.goto(origin + "/?v=2.9.3&test=1#launch=" + ticket + "&page=chat")
    await heading("业务聊天")
    assert.equal(new URL(page.url()).hash,"#chat")
    if(process.env.TEST_JUNRU_CHAT==='yes'){
      phase="model chat"
      await require('./ui_model_chat.cjs')({page,nav,main,role,click,show,heading,assertBounds,capture})
      assert.deepEqual(failures,[])
      return
    }
    if(await role("button",/^业务工作台/,nav).getAttribute("aria-expanded")!=="true")await click(/^业务工作台/,nav)
    await click("销售台账",nav)
    await heading("销售台账")
    await show(text("本地演示"))
    await show(role("button", /本月签约额.*486,000/))
    await show(role("button", /本月回款.*328,000/))
    await show(role("button", /期末未收.*186,000/))
    await show(text("6 笔订单"))
    await show(text("本月回款含往期订单 ¥28,000"))
    await assertBounds()
    await checkBrand(".sidebar")
    assert.ok(await page.locator('link[rel~="icon"][type="image/png"][href]:not([href=""])').count(), "Missing PNG favicon")
    await capture("sales")

    phase = "mobile viewport and navigation"
    await page.setViewportSize({width: 390, height: 844})
    await assertBounds()
    await show(text("JR-2709-006"))
    await capture("mobile")
    await click("切换侧边栏")
    await checkBrand(".sidebar")
    await click("销售台账", nav)
    await page.setViewportSize({width: 1280, height: 720})

    phase = "sales tabs and month changes"
    await tab("汇总明细表")
    await show(text("回款差异", main))
    await capture("summary")
    await tab("艾总看的汇总表")
    await show(text("实际销售额", main))
    await tab("按月份")
    await show(text("390,000", main))
    await capture("manager")
    await tab("每日下单登记")
    await click("上个月")
    await show(role("button", /本月签约额.*390,000/))
    await click("下个月")
    await show(role("button", /本月签约额.*486,000/))
    console.log("OK  sales · all tabs · cross-month cash · mobile navigation")

    phase = "deal worksheet"
    await click("成交表", nav)
    await heading("成交表")
    await tab("已审合同")
    await show(text("合计 · 6 笔合同",main))
    await show(role("button", /首购订单 5/, main))
    await show(role("button", /复购订单 1/, main))
    await capture("deals")
    await tab("平台汇总")
    await show(text("含复购销售额",main))
    await capture("sources")
    await tab("成交明细")
    await text("JR-2709-006",main).click()
    const deal = role("dialog","成交资料")
    await show(text("已审合同",deal))
    await deal.getByLabel("成交日").fill("2027-09-25")
    await deal.getByLabel("预估利润率").fill("18")
    await deal.getByLabel("店铺 / 细分来源").fill("1688君如")
    await deal.getByLabel("客户类别").fill("终端-公司采购")
    await click("保存成交资料",deal)
    await show(text("2027-09-25",main))
    await tab("利润与核对")
    await show(text("23,040",main))
    await capture("check-deals")
    await click("销售台账",nav)
    await show(role("button", /本月签约额.*486,000/))
    console.log("OK  one deal per approved order · sources · estimated profit · unchanged sales")

    phase = "table permissions for the simulated sales role"
    await click("系统设置", nav)
    await click("角色权限", nav)
    await heading("角色权限")
    const accessCell = (table, level) => main.locator('[data-table="' + table + '"] input[value="' + level + '"]')
    const savePermissions = async () => {
      await click("保存更改", main)
      await click("确认提交",page.locator(".write-dialog"))
      await show(text("已同步", main.locator(".perm-message")))
    }
    await page.setViewportSize({width: 1440, height: 940})
    await main.locator('button[data-role="sales"]').click()
    assert(await role("button", "恢复默认", main).isDisabled())
    assert(await accessCell("inquiries", "read").isChecked())
    assert(await accessCell("daily", "edit").isChecked())
    await accessCell("inquiries", "hidden").check()
    await accessCell("daily", "read").check()
    await main.locator('button[data-role="ops"]').click()
    assert(await accessCell("inquiries", "edit").isChecked())
    await main.locator('button[data-role="sales"]').click()
    assert(await accessCell("daily", "read").isChecked())
    await assertBounds()
    await capture("角色权限")
    await savePermissions()
    await click("部门与成员", nav)
    await heading("部门与成员")
    await click("角色权限", nav)
    await heading("角色权限")
    await page.setViewportSize({width: 390, height: 844})
    await role("combobox", "选择角色", main).selectOption("sales")
    assert(await accessCell("inquiries", "hidden").isChecked())
    assert(await accessCell("daily", "read").isChecked())
    await assertBounds()
    await capture("角色权限-手机")
    await click("恢复默认", main)
    await savePermissions()
    assert(await accessCell("inquiries", "read").isChecked())
    assert(await accessCell("daily", "edit").isChecked())
    assert(await role("button", "恢复默认", main).isDisabled())
    await page.setViewportSize({width: 1280, height: 720})
    console.log("OK  table permissions · role switching · save and reopen · mobile restore")

    phase = "read-only tabs and hidden pages in a second window"
    const ownerRole = main.locator('button[data-role="owner"]')
    const other = await context.newPage()
    other.setDefaultTimeout(7000)
    other.on("pageerror", () => failures.push("second-window UI exception"))
    await other.goto(origin + "/#sales")
    await show(role("button", "登记订单", other))
    await ownerRole.click()
    await role("combobox","批量设置",main).selectOption("hidden")
    await accessCell("daily","read").check()
    await accessCell("details","edit").check()
    await savePermissions()
    await other.evaluate(() => document.dispatchEvent(new Event("visibilitychange")))
    await role("button","登记订单",other).waitFor({state:"detached"})
    assert.equal(await role("tab","艾总看的汇总表",other).count(),0)
    assert.equal(await role("button","财务回款",other).count(),0)
    await show(role("tab","每日下单登记",other))
    await role("tab","汇总明细表",other).click()
    await click("添加备注",other)
    await other.getByLabel("月度备注",{exact:true}).fill("模拟月度备注")
    await click("保存备注",other)
    await show(text("模拟月度备注",other))
    await other.goto(origin + "/?check=permissions#cash")
    await show(role("heading","销售台账",other))
    await other.close()
    await ownerRole.click()
    await click("恢复默认",main)
    await savePermissions()
    await show(role("button","财务回款",nav))
    console.log("OK  existing window · read-only ledger · hidden navigation · summary note · role recovery")

    phase = "assistant role and individual grants"
    await require('./ui_assistant_access.cjs')({page,nav,main,role,show,click,heading,text,capture,assertBounds})
    phase = "business chat and skill lifecycle"
    assert.deepEqual(failures,[])
    await require('./ui_chat.cjs')({page,nav,main,role,show,click,heading,text,capture,assertBounds})
    // The negative import case below is the only expected non-2xx response.
    assert.deepEqual(failures.splice(0),['HTTP 422 /api/command'])
    phase = "model setup"
    await click("模型配置", nav)
    await heading("模型配置")
    await click("添加模型服务", main)
    const provider = role("dialog", "添加模型服务")
    await provider.getByLabel("服务名称").fill("模拟模型服务")
    // Even if the guard regresses, never forward the synthetic address to the backend.
    let prematureDiscovery = 0
    const blockDiscovery = async route => {
      prematureDiscovery++
      await route.abort()
    }
    await page.route("**/api/admin/models*", blockDiscovery)
    await provider.getByLabel("Base URL").fill("http://192.0.2.123:3000")
    await provider.getByLabel("API Key").fill("demo-only-never-send")
    const consentHTTP = role("checkbox", /允许此地址使用 HTTP/, provider)
    await show(consentHTTP)
    assert.equal(await consentHTTP.isChecked(), false)
    await page.waitForTimeout(1100) // Longer than the 700 ms discovery debounce.
    assert.equal(await role("button", /从服务获取模型/, provider).isDisabled(), true)
    assert.equal(prematureDiscovery, 0)
    await capture("http-approval")
    let approvedCalls = 0
    const simulatedHTTP = async route => {
      const msg = route.request().postDataJSON()
      assert.equal(msg.base_url, "http://192.0.2.123:3000/v1")
      assert.equal(msg.http_approval, msg.base_url)
      approvedCalls++
      await route.fulfill({status:200,json:{models:["fake-a","fake-b"]}})
    }
    await page.route("**/api/admin/models*", simulatedHTTP)
    await consentHTTP.check()
    await show(provider.getByLabel("从模型列表添加"))
    assert.equal(approvedCalls, 1)
    await provider.getByLabel("Base URL").fill("http://192.0.2.123:3001")
    assert.equal(await consentHTTP.isChecked(), false)
    assert.equal(await provider.getByLabel("API Key").inputValue(), "")
    await page.unroute("**/api/admin/models*", simulatedHTTP)
    await provider.getByLabel("API Key").fill("")
    await provider.getByLabel("Base URL").fill("")
    assert.equal(prematureDiscovery, 0, "Discovery started before HTTP consent")
    await page.unroute("**/api/admin/models*", blockDiscovery)
    await provider.getByLabel("Base URL").fill(baseUrl)
    await provider.getByLabel("API Key").fill(apiKey)
    const available = provider.getByLabel("从模型列表添加")
    await available.waitFor({state: "visible", timeout: 15_000})
    await capture("model-list")
    await available.selectOption({value: "demo-1"})
    await provider.getByLabel("支持图片识别").check()
    await click("保存", provider)
    await click("设置全局模型")
    const dialog = role("dialog", "分配模型")
    const mode = dialog.getByLabel("使用方式")
    await mode.selectOption({value: "remote"})
    await role("combobox", "模型服务", dialog).selectOption({label: "模拟模型服务"})
    await dialog.getByLabel("使用的模型").selectOption({value: "demo-1"})
    await click("保存分配", dialog)
    await dialog.waitFor({state: "hidden"})
    await tab("按成员")
    await show(text("林晓", main))
    await show(text("demo-1", main.getByRole("row").filter({hasText: "林晓"})))
    await capture("models")
    await text("林晓", main).click()
    await show(dialog)
    await show(text("林晓", dialog))
    assert.equal(await mode.inputValue(), "remote")
    await mode.selectOption({value: "remote"})
    await dialog.getByLabel("使用的模型").selectOption({value: "demo-1"})
    await click("保存分配", dialog)
    await show(text("个人指定", main))
    await click("系统设置", nav)
    await click("销售台账", nav)
    await heading("销售台账")
    console.log("OK  model discovery · global and personal assignment")

    phase = "model chat"
    await require('./ui_model_chat.cjs')({page,nav,main,role,click,show,heading,assertBounds,capture})

    phase = "mobile assistant with configured provider"
    await page.setViewportSize({width: 390, height: 844})
    await click("智能录入", main)
    await show(assistant)
    await capture("mobile-assistant")
    await closeDrawer()
    await page.setViewportSize({width: 1280, height: 720})

    phase = "assistant order preview"
    await click("智能录入", main)
    await click(/^用一份合同试录单/, assistant)
    await parseAndWait("核对订单")
    const line = role("textbox", "第2项金额", assistant)
    assert.equal(await line.inputValue(), "40000")
    await line.fill("41000")
    await show(text("净额 ¥101,000", assistant))
    await capture("order-preview")
    await click("存草稿", assistant)
    await assistant.waitFor({ state: "hidden" })
    await show(text("2 笔待审核", main))
    await show(role("button", /本月签约额.*486,000/))

    phase = "restore and confirm edited draft"
    await page.reload()
    await heading("销售台账")
    await click("智能体",nav)
    const agents=page.getByRole('navigation',{name:'智能体导航'})
    if(!await agents.isVisible())await click('打开智能体导航',main)
    await click(/^录入草稿/, agents)
    await heading("录入草稿")
    await text("待确认", main).click()
    await heading("核对订单")
    assert.equal(await line.inputValue(), "41000")
    await click("确认录入", assistant)
    await heading("1 条订单已登记")
    await click("查看待审列表", assistant)
    await heading("销售台账")
    await assistant.waitFor({state: "hidden"})
    await show(text("JR-2709-009", main))
    await show(role("button", /本月签约额.*486,000/))
    const submitted = main.getByRole("row").filter({hasText: "JR-2709-009"})
    await show(text("101,000", submitted))
    await submitted.click()
    await click("审核通过")
    await click("确认提交")
    await show(role("button", /本月签约额.*587,000/))
    await show(role("button", /本月回款.*328,000/))
    console.log("OK  edit · save · reload · resume · confirm order · independent approval")

    phase = "approved order synced to operator and historical inquiry selection"
    const operator = await browser.newContext({viewport:{width:1440,height:936},locale:"zh-CN",serviceWorkers:"block"})
    await operator.route("**/*", r=> new URL(r.request().url()).origin===origin ? r.continue() : r.abort())
    const ops=await operator.newPage()
    ops.setDefaultTimeout(8500)
    ops.on("pageerror",()=>failures.push("Operator page exception"))
    const firstVisit=ops.waitForResponse(r=>new URL(r.url()).pathname==="/api/state")
    await ops.goto(origin+"/#deals")
    assert.equal((await firstVisit).status(),401)
    ops.on("response",r=>{if(r.status()>=400)failures.push("Operator HTTP "+r.status()+" "+new URL(r.url()).pathname)})
    await ops.getByPlaceholder("输入员工账号").fill("zhouning")
    await ops.getByPlaceholder("输入登录密码").fill(testOperator)
    await click("登录",ops)
    await show(role("heading","成交表",ops))
    const opMain=ops.getByRole("main")
    const verifiedRow=opMain.getByRole("row").filter({hasText:"JR-2709-009"})
    const operatorDrawer=role("dialog","成交资料",ops)
    await show(text("待选择询盘",verifiedRow))
    assert.equal(await opMain.locator('[data-queue=pending]').getAttribute("aria-pressed"),"true")
    const previewOps=async name=>{
      if(!output)return
      await ops.mouse.move(1,1)
      await ops.evaluate(()=>document.fonts.ready)
      if(await operatorDrawer.isVisible()){
        await ops.waitForFunction(el=>Math.abs(el.getBoundingClientRect().right-innerWidth)<0.5,await operatorDrawer.elementHandle())
      }
      await ops.screenshot({path:path.join(output,name+".jpg"),type:"jpeg",quality:95,animations:"disabled",caret:"hide"})
    }
    await previewOps("运营成交核对")
    await opMain.locator('[data-queue=multiple]').click()
    await verifiedRow.click()
    await show(operatorDrawer)
    assert(await role("button","确认核对",operatorDrawer).isDisabled())
    assert.equal(await operatorDrawer.locator('input[name=deal-inquiry]:checked').count(),0)
    assert.equal(await operatorDrawer.locator('input[name=deal-inquiry]').count(),3)
    await previewOps("选择历史询盘")
    await operatorDrawer.locator('input[name=deal-inquiry][value="'+secondId+'"]').check()
    assert.equal(await operatorDrawer.getByLabel("店铺 / 细分来源").inputValue(),"1688君梦")
    assert.equal(await operatorDrawer.locator("time.date-value").innerText(),"2025-12-22")
    await operatorDrawer.getByLabel("客户类别").fill("模拟设备厂")
    await click("确认核对",operatorDrawer)
    await operatorDrawer.waitFor({state:"hidden"})
    await ops.reload()
    await opMain.locator('[data-queue=verified]').click()
    await show(text("已核对",verifiedRow))
    await show(text("1688君梦",verifiedRow))
    assert.equal(await verifiedRow.count(),1)
    await ops.setViewportSize({width:390,height:844})
    await verifiedRow.click()
    await show(operatorDrawer)
    assert.equal(await operatorDrawer.getByLabel("客户类别").inputValue(),"模拟设备厂")
    assert(await operatorDrawer.locator('input[name=deal-inquiry][value="'+secondId+'"]').isChecked())
    await previewOps("手机成交核对")
    await operator.close()
    await page.reload()
    await show(role("button", /本月签约额.*587,000/))
    await show(role("button", /本月回款.*328,000/))
    assert.deepEqual(failures,[],failures.join(', '))
    console.log("OK  approval → operator queue → explicit second inquiry → mobile reopen · no double posting")

    phase = "online customer intake"
    await click(/^运营询盘/, nav)
    await heading("运营询盘")
    await click("智能录入", main)
    await click(/^分配一条线上询盘/, assistant)
    await parseAndWait("核对线上询盘")
    const account = await role("textbox", "用户 ID", assistant).inputValue()
    assert.match(account, /^00\d+$/)
    await show(role("button", /有效询盘 5/, main))
    await capture("inquiry-preview")
    await click("确认录入", assistant)
    await heading("1 条线上询盘已登记")
    await click("返回台账", assistant)
    await assistant.waitFor({ state: "hidden" })
    await show(text(account, main))
    await show(role("button", /有效询盘 6/, main))
    assert.deepEqual(failures, [])
    console.log("OK  online inquiry · leading zeroes · confirmation · no external requests")

    phase = "independent sales chat report"
    const reportName = "模拟水箱厂甲有限公司"
    const reportText = [
      "1.落单日期 ： 2026.12.18",
      "2.信息获取信息： 2025-12-18",
      "3.获客渠道：1688首购",
      "4.采购产品: 水箱",
      "5.项目地址:南京",
      "6.成交金额：1250",
      "7.预估利润率:20%",
      "8.客户类别：水箱厂",
      "9.客户名称/公司名称：" + reportName,
      "10.单号:未录",
      "客户不愿意操作",
      "@演示甲 @运营 演示乙"
    ].join("\n")
    await click("打开智能录单助手")
    await show(assistant)
    await click("新建录入", assistant)
    await role("tab", "自动", assistant).click()
    const request=role("textbox", "输入待解析内容", assistant)
    const requirement='请登记为成交报单，保留原始单号'
    await request.fill(requirement)
    const reportFile={name:"报单原文.txt",mimeType:"text/plain",buffer:Buffer.from(reportText)}
    await assistant.locator('input[type=file]').setInputFiles(reportFile)
    await show(assistant.getByText('报单原文.txt',{exact:true}))
    await click('移除附件 报单原文.txt',assistant)
    assert.equal(await request.inputValue(),requirement)
    await assistant.locator('input[type=file]').setInputFiles(reportFile)
    await show(assistant.getByText('报单原文.txt',{exact:true}))
    assert.equal(await request.inputValue(),requirement)
    await capture('录单助手附件与需求')
    const entryPicker=assistant.locator('input[type=file]')
    const sheet={name:'补充材料.txt',mimeType:'text/plain',buffer:Buffer.from('第二份材料仅作核对')}
    const stamp=fs.readFileSync(path.join(process.cwd(),'web/public/junru-logo.png'))
    await entryPicker.setInputFiles([{name:'单据第一页.png',mimeType:'image/png',buffer:stamp},sheet,
      {name:'单据第二页.png',mimeType:'image/png',buffer:stamp}])
    await show(assistant.locator('.jr-photo img').nth(1))
    assert.equal(await assistant.locator('.jr-attach').count(),4)
    assert.equal(await request.inputValue(),requirement)
    await capture('录单多图与文档')
    await parseAndWait("核对成交报单")
    await assistant.locator('.source-text summary').click()
    assert.equal(await assistant.locator('.source-text img').count(),2)
    assert.match(await assistant.locator('.source-text').innerText(),/第二份材料仅作核对/)
    await assistant.locator('.source-text summary').click()
    assert.equal(await assistant.getByLabel(/客户名称\s*\/\s*公司名称/).inputValue(), reportName)
    assert.equal(await assistant.getByLabel(/^单号/).inputValue(), "")
    assert.equal(await assistant.getByLabel(/采购产品/).inputValue(), "水箱")
    assert.equal(Number(await assistant.getByLabel(/成交金额/).inputValue()), 1250)
    await capture("report-preview")
    await click("确认录入", assistant)
    await heading("1 条成交报单已登记")
    await click("查看成交表", assistant)
    await assistant.waitFor({ state: "hidden" })
    await heading("成交表")
    await show(role("button", /2026\s*年\s*12\s*月/, main))
    const reported = main.getByRole("row").filter({hasText: reportName})
    await show(reported)
    await show(text("待补单号", reported))
    await capture("report-pending")
    await click("销售台账", nav)
    await heading("销售台账")
    await show(role("button", /2026\s*年\s*12\s*月/, main))
    await show(role("button", /本月签约额\s*¥\s*0(?:\.00)?(?![\d,.])/, main))
    assert.deepEqual(failures, [])
    console.log("OK  group report · no order number · pending match · unchanged sales")

    phase = "set shop on a historical inquiry"
    await click(/^运营询盘/, nav)
    await heading("运营询盘")
    await click(/2026\s*年\s*12\s*月/, main)
    await click("样例月", main)
    await show(role("button", /2027\s*年\s*9\s*月/, main))
    const sourceRow = main.getByRole("row").filter({hasText: "云川工采"})
    await show(text("09-15", sourceRow))
    await text("云川工采", sourceRow).click()
    const sourcePanel = role("dialog", "询盘详情")
    const sourceShop = sourcePanel.getByLabel("询盘店铺", {exact: true})
    await sourceShop.selectOption({value: "1688君如"})
    await click("保存店铺", sourcePanel)
    await show(text("1688君如 · 2027-09-15", sourcePanel))
    assert.equal(await role("button", "保存店铺", sourcePanel).isDisabled(), true)
    await click("关闭面板", sourcePanel)
    await sourcePanel.waitFor({state: "hidden"})

    phase = "suggest inquiry shop in a new group report"
    await click("成交表", nav)
    await heading("成交表")
    await tab("销售群报单")
    await click("登记群报单",main)
    const slipPanel = role("dialog", "成交报单")
    const company = slipPanel.getByLabel("客户名称 / 公司名称")
    const shop = slipPanel.getByLabel("店铺 / 来源细分", {exact: true})
    await company.fill("云川环保科技")
    await slipPanel.getByLabel("获客渠道").selectOption({value: "1688"})
    await slipPanel.getByLabel("落单日期").fill("2027-09-20")
    await slipPanel.getByLabel("信息获取日期").fill("2027-09-15")
    const waitForShop = async value => {
      await page.waitForFunction(({input, expected}) => input.value === expected,
        {input: await shop.elementHandle(), expected: value})
    }
    await waitForShop("1688君如")
    await capture("report-inquiry-shop")
    await company.fill("模拟未匹配客户乙有限公司")
    await waitForShop("")

    phase = "preserve manually specified shop"
    await shop.fill("1688智洁")
    await company.fill("云川环保科技")
    await page.waitForTimeout(600) // Allow any erroneous 250 ms debounced lookup to finish.
    assert.equal(await shop.inputValue(), "1688智洁")
    await click("取消", slipPanel)
    await click("放弃修改",page.locator(".write-dialog"))
    await slipPanel.waitFor({state: "hidden"})
    assert.deepEqual(failures, [])
    console.log("OK  stored inquiry shop · historical suggestion · client change · manual override")

    phase = "multiple store candidates"
    await click(/^运营询盘/,nav)
    await click("登记询盘", main)
    const addInquiry = role("dialog","登记线上询盘")
    await addInquiry.getByLabel(/^日期/).fill("2027-09-16")
    await addInquiry.getByLabel("用户 ID").fill("云川工采")
    await addInquiry.getByLabel(/^获取平台/).selectOption({value:"1688君梦"})
    await addInquiry.getByLabel(/^分组/).selectOption({value:"一组"})
    await addInquiry.getByLabel(/^跟进人员/).selectOption({value:"S01"})
    await click("确认分配",addInquiry)
    await show(text("1688君梦 · 2027-09-16",sourcePanel))
    await click("关闭面板",sourcePanel)
    await sourcePanel.waitFor({state:"hidden"})
    await click("成交表",nav)
    await tab("销售群报单")
    await click("登记群报单",main)
    await company.fill("云川环保科技")
    await slipPanel.getByLabel("获客渠道").selectOption({value:"1688"})
    await slipPanel.getByLabel("落单日期").fill("2027-09-20")
    await slipPanel.getByLabel("信息获取日期").fill("2027-09-15")
    await show(text("有 2 家匹配店铺，请选择实际来源",slipPanel))
    assert.equal(await shop.inputValue(),"")
    await capture("store-choices")
    await click(/^1688君梦/,slipPanel)
    await waitForShop("1688君梦")
    await slipPanel.getByLabel("采购产品").fill("水箱")
    await slipPanel.getByLabel("成交金额").fill("2350")
    await click("确认登记到成交表",slipPanel)
    await click("确认提交",page.locator(".write-dialog"))
    await slipPanel.waitFor({state:"hidden"})
    await show(text("1688君梦",main))
    await text("云川环保科技",main).click()
    await show(text("1688君梦",slipPanel))
    assert.equal(await slipPanel.locator("input,select,textarea").count(),0)
    await click("编辑报单",slipPanel)
    await show(text("已选择",slipPanel))
    assert.equal(await shop.inputValue(),"1688君梦")
    await click("查看原询盘",slipPanel)
    await show(text("1688君梦 · 2027-09-16",sourcePanel))
    assert.deepEqual(failures,[])
    console.log("OK  multiple stores · operator choice · save · reopen linked inquiry")
    await click("关闭面板", sourcePanel)
    await sourcePanel.waitFor({state:"hidden"})
    phase = "fill missing historical inquiry shop and return"
    await tab("销售群报单")
    await click("登记群报单",main)
    await company.fill("星源装备")
    await slipPanel.getByLabel("获客渠道").selectOption({value:"百度"})
    await slipPanel.getByLabel("落单日期").fill("2027-09-30")
    await click("去补店铺",slipPanel)
    await sourceShop.selectOption({value:"百度搜索"})
    await click("保存店铺",sourcePanel)
    await sourcePanel.waitFor({state:"hidden"})
    await waitForShop("百度搜索")
    assert.equal(await company.inputValue(),"星源装备")
    assert.deepEqual(failures,[])
    console.log("OK  add shop on linked inquiry · return and refresh open report")

    phase = "company logo on desktop and mobile login"
    await click("取消", slipPanel)
    await click("放弃修改",page.locator(".write-dialog"))
    await slipPanel.waitFor({state:"hidden"})
    await click("个人菜单")
    await click("退出登录")
    await heading("登录工作区")
    await checkBrand(".login-brand")
    await capture("login")
    await page.setViewportSize({width: 390, height: 844})
    await checkBrand(".login-brand")
    await capture("mobile-login")
    assert.deepEqual(failures, [])
    console.log("OK  company logo · PNG favicon · desktop and mobile login")
  } finally {
    await browser.close()
  }
}

run().catch((error) => {
  // Keep the single-use launch URL, form data and browser internals out of logs.
  const reason = String(error.message || "").split("\n", 1)[0].replace(/#launch=\S+/g, "#")
  console.error("FAIL  " + phase + " · " + reason)
  process.exitCode = 1
})
