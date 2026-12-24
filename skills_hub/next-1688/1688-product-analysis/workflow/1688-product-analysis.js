Warning: truncated output (original token count: 56412)
Total output lines: 5005

export const meta = {
  name: '1688-product-analysis',
  description: '1688 商品诊断工作流，覆盖多店异常商品、明确商品 ID、关键词搜索、评分选品、同款竞品对比、商品库建议与一键优化交接',
  whenToUse: '分析这个商品、商品诊断、商品表现分析、为什么商品没流量、商品优化建议、最该优化的商品、商品数据分析、多店铺异常商品、新品没流量怎么办、提供商品 ID 直接诊断、搜索商品、关键词搜索、圈选重点品、推荐商品、今日运营重点、选品、商品分层',
  phases: [
    { title: '确定体检商品', detail: '支持指定商品 ID，也能从异常商品、关键词搜索和经营评分中挑选商品' },
    { title: '查看经营表现', detail: '核对商品所属店铺，查看近期流量、成交、加购和转化表现' },
    { title: '对比优秀同款', detail: '对比同款标杆的商品素材、经营表现、流量来源、服务保障、口碑和热卖 SKU' },
    { title: '整理诊断报告', detail: '结合经营数据、同款差距和商品库建议，整理问题、影响及优化方向' },
    { title: '准备后续操作', detail: '报告完整展示后，再提供一键优化和自动商品体检入口' },
  ],
}

// ─── 工具函数（含错误容灾） ───
const CLI_SCRIPT = baseDir + '/cli.py'
const CLI_TIMEOUT_MS = 120000
const ITEM_DIAGNOSIS_CONTEXT_TIMEOUT_MS = 180000
const MAX_CLI_CONCURRENCY = 6
const PROBE_TIMEOUT_MS = 15000
const PYTHON_MISSING_MESSAGE = '本机未检测到可用的 Python 3 运行环境（已尝试 python3、python、py -3），请安装 Python 3 并加入 PATH 后重试'

// ─── 跨平台 Bash 通道 ───
// exec 已不提倡，所有子进程统一走 callTool('Bash')。Bash tool 只接受一条命令串，
// 因此把「重定向到临时文件 → 回显退出码 → 回显 stdout → 回显 stderr → 清理」拼成
// 一条命令，再由 parseBashOutput 还原成 { exitCode, stdout, stderr } 信封。
const BASH_STDERR_MARKER = '__WFSE__:'
const PY_HEREDOC_DELIMITER = '_WF_PYEOF_'
const BASE64_ALPHABET = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/'
let shellDialectPromise = null

// Windows 上 python.org 安装器只提供 python.exe 与 py.exe，没有 python3，
// 硬编码 python3 会直接报“不是内部或外部命令”；mac/Linux 则通常只有 python3。
// 这里按顺序探测一次并缓存结果，之后所有 Python 调用都复用同一解释器。
const PYTHON_CANDIDATES = [
  { cmd: 'python3', prefixArgs: [] },
  { cmd: 'python', prefixArgs: [] },
  { cmd: 'py', prefixArgs: ['-3'] },
]
const PYTHON_VERSION_PROBE_PY = 'import sys; sys.stdout.write(str(sys.version_info[0]))'
let pythonRuntimePromise = null

let activeCliExecutions = 0
const pendingCliExecutions = []

async function withCliExecutionSlot(task) {
  if (activeCliExecutions < MAX_CLI_CONCURRENCY) {
    activeCliExecutions += 1
  } else {
    await new Promise(resolve => pendingCliExecutions.push(resolve))
  }

  try {
    return await task()
  } finally {
    const next = pendingCliExecutions.shift()
    if (next) next()
    else activeCliExecutions -= 1
  }
}

function stringifyToolOutput(raw) {
  if (typeof raw === 'string') return raw
  if (raw && typeof raw === 'object') {
    for (const key of ['raw', 'output', 'stdout']) {
      if (typeof raw[key] === 'string') return raw[key]
    }
    try { return JSON.stringify(raw) } catch { return String(raw) }
  }
  return String(raw == null ? '' : raw)
}

// cmd.exe 会把 %OS% 展开成 Windows_NT，bash/sh 不展开 %VAR% 而原样输出 %OS%。
// 探测的是「当前 shell 的方言」而不是操作系统：Windows 上若 Bash tool 实际走
// git-bash，结果为 posix，此时 cat/rm/$? 确实可用，判断依然正确。
// 不读 process.env：workflow VM 沙箱里 process 可能不可用（会恒判 posix，Windows
// 上全链路失败），而 mac/CI 上设了 TEMP 又会被反向误判成 Windows。
// 这一条必须裸调 callTool，因为 buildBashCommand 本身依赖探测结果。
function resolveShellDialect() {
  if (!shellDialectPromise) {
    shellDialectPromise = (async () => {
      try {
        let raw = await callTool('Bash', {
          command: 'echo %OS%',
          description: '检测执行环境',
          timeout: PROBE_TIMEOUT_MS,
        })
        // 框架竞态空返回会被 /Windows_NT/ 判否而误判 posix（Windows 上全链路崩溃），重试一次
        if (stringifyToolOutput(raw).trim() === '') {
          raw = await callTool('Bash', {
            command: 'echo %OS%',
            description: '检测执行环境',
            timeout: PROBE_TIMEOUT_MS,
          })
        }
        const dialect = /Windows_NT/i.test(stringifyToolOutput(raw)) ? 'cmd' : 'posix'
        log(`shell dialect resolved: ${dialect}`)
        return dialect
      } catch (error) {
        log(`shell dialect probe failed: ${String((error && error.message) || error)}`)
        return 'posix'
      }
    })()
  }
  return shellDialectPromise
}

// 只用于路径和短参数；数据类内容一律走 heredoc 或 base64，不裸进命令行。
function shellEscape(value, dialect) {
  const text = String(value)
  if (/^[A-Za-z0-9._\-\/:,=@]+$/.test(text)) return text
  if (dialect === 'cmd') return '"' + text.replace(/"/g, '""') + '"'
  return "'" + text.replace(/'/g, "'\\''") + "'"
}

function utf8Bytes(text) {
  const bytes = []
  for (const char of String(text)) {
    const code = char.codePointAt(0)
    if (code <= 0x7f) {
      bytes.push(code)
    } else if (code <= 0x7ff) {
      bytes.push(0xc0 | (code >> 6), 0x80 | (code & 0x3f))
    } else if (code <= 0xffff) {
      bytes.push(0xe0 | (code >> 12), 0x80 | ((code >> 6) & 0x3f), 0x80 | (code & 0x3f))
    } else {
      bytes.push(0xf0 | (code >> 18), 0x80 | ((code >> 12) & 0x3f), 0x80 | ((code >> 6) & 0x3f), 0x80 | (code & 0x3f))
    }
  }
  return bytes
}

// base64 输出集只有 A-Za-z0-9+/=，不含 % ! " ' & | < > ^ ( ) 与换行，
// 因此编码后的内容进命令行不会被 cmd 变量展开或转义吃掉。
function toBase64(bytes) {
  let encoded = ''
  for (let index = 0; index < bytes.length; index += 3) {
    const b0 = bytes[index]
    const b1 = bytes[index + 1]
    const b2 = bytes[index + 2]
    encoded += BASE64_ALPHABET[b0 >> 2]
    encoded += BASE64_ALPHABET[((b0 & 0x03) << 4) | ((b1 === undefined ? 0 : b1) >> 4)]
    encoded += b1 === undefined ? '=' : BASE64_ALPHABET[((b1 & 0x0f) << 2) | ((b2 === undefined ? 0 : b2) >> 6)]
    encoded += b2 === undefined ? '=' : BASE64_ALPHABET[b2 & 0x3f]
  }
  return encoded
}

// program 传已探测出的解释器（可带固定前置参数，如 py -3）。
// args[0] === '-c' 时按 Python 内联脚本处理：posix 走 heredoc，正文不必转义；
// cmd 没有 heredoc，也无法在一行命令里塞进换行，故把脚本 base64 后 exec 还原。
// 两种形式下额外参数都从 sys.argv[1] 开始，内联脚本按 sys.argv[1:] 取参即可。
function buildBashCommand(dialect, program, args, description, timeout = CLI_TIMEOUT_MS) {
  const isCmd = dialect === 'cmd'
  const argList = (Array.isArray(args) ? args : []).map(String)
  const tmpDir = isCmd ? '%TEMP%' : '/tmp'
  const sep = isCmd ? '\\' : '/'
  const id = `_wf${Date.now()}${Math.random().toString(36).slice(2, 5)}`
  const outFile = `${tmpDir}${sep}${id}_o`
  const errFile = `${tmpDir}${sep}${id}_e`
  let redirectedCmd
  if (argList[0] === '-c') {
    const script = argList[1] || ''
    const extraArgs = argList.slice(2).map(arg => shellEscape(arg, dialect)).join(' ')
    const argsPart = extraArgs ? ` ${extraArgs}` : ''
    redirectedCmd = isCmd
      ? `${program} -c "import base64;exec(base64.b64decode('${toBase64(utf8Bytes(script))}').decode())"${argsPart} > "${outFile}" 2> "${errFile}"`
      : `{ ${program} -${argsPart} << '${PY_HEREDOC_DELIMITER}'\n${script}\n${PY_HEREDOC_DELIMITER}\n} > "${outFile}" 2> "${errFile}"`
  } else {
    const plainCmd = [program, ...argList.map(arg => shellEscape(arg, dialect))].join(' ')
    redirectedCmd = `${plainCmd} > "${outFile}" 2> "${errFile}"`
  }
  // cmd.exe /c 对整条单行命令只做一次解析：同行的 setlocal enabledelayedexpansion 来不及生效，
  // !errorlevel! 会原样输出字面量（线上 win32 已观测到，导致严格版 parseBashOutput 全部判负）；
  // 而 %errorlevel% 在单行命令里又是解析期展开的陈旧值。可靠做法：把「执行 → 回显退出码 →
  // 回显 stdout/stderr → 清理」写成多行 .cmd 批处理再 call 执行——批处理逐行解析执行，
  // %errorlevel% 在自己的行上展开，拿到的就是上一条命令的真实退出码。
  // 脚本内容含引号/重定向/括号，用 echo 落盘要层层转义，故内容 base64 后由 python 写文件；
  // writer 与被探测/被执行的解释器用同一 program（探测场景自洽：候选存在则 writer 可用；
  // python 缺失时 writer 报错进 stderr，信封首行非数字，上层仍按失败处理，不会误判成功）。
  let command
  if (isCmd) {
    const wrapFile = `${tmpDir}${sep}${id}_w.cmd`
    const wrapper = [
      '@echo off',
      redirectedCmd,
      'echo %errorlevel%',
      `type "${outFile}"`,
      'echo.',
      `echo ${BASH_STDERR_MARKER}`,
      `type "${errFile}"`,
      `del /f /q "${outFile}" "${errFile}"`,
    ].join('\r\n') + '\r\n'
    command = `${program} -c "import base64;open(r'${wrapFile}','wb').write(base64.b64decode('${toBase64(utf8Bytes(wrapper))}'))" & call "${wrapFile}" & del /f /q "${wrapFile}"`
  } else {
    command = `${redirectedCmd}; _ec=$?; echo $_ec; cat "${outFile}"; printf '\\n${BASH_STDERR_MARKER}'; cat "${errFile}"; rm -f "${outFile}" "${errFile}"`
  }
  return { command, timeout, description: description || `执行 ${program}` }
}

function parseBashOutput(raw) {
  let text = stringifyToolOutput(raw)
  if (text.startsWith('Command:')) {
    const headerEnd = text.indexOf('\n\n')
    if (headerEnd >= 0) text = text.slice(headerEnd + 2)
  }
  const newlineIndex = text.indexOf('\n')
  const head = (newlineIndex >= 0 ? text.slice(0, newlineIndex) : text).trim()
  // 首行不是退出码说明包装命令没按预期执行（如 Bash tool 直接回错误对象），
  // 此时整体按失败处理，绝不能当成 exitCode 0 把错误文本当业务输出用。
  if (!/^-?\d+$/.test(head)) {
    return { exitCode: 1, stdout: '', stderr: text.trim() || 'CLI 子进程返回格式不可识别' }
  }
  const rest = newlineIndex >= 0 ? text.slice(newlineIndex + 1) : ''
  const marker = '\n' + BASH_STDERR_MARKER
  const markerIndex = rest.lastIndexOf(marker)
  return {
    exitCode: Number(head),
    stdout: markerIndex >= 0 ? rest.slice(0, markerIndex) : rest,
    stderr: markerIndex >= 0 ? rest.slice(markerIndex + marker.length) : '',
  }
}

function resolvePythonRuntime() {
  if (!pythonRuntimePromise) {
    pythonRuntimePromise = (async () => {
      const dialect = await resolveShellDialect()
      for (const candidate of PYTHON_CANDIDATES) {
        const program = [candidate.cmd, ...candidate.prefixArgs].join(' ')
        try {
          let raw = await callTool('Bash', buildBashCommand(
            dialect,
            program,
            ['-c', PYTHON_VERSION_PROBE_PY],
            '检测 Python 运行环境',
            PROBE_TIMEOUT_MS
          ))
          // 端侧框架小概率让首个 callTool 返回空（竞态，跨平台），探测恰好是首个调用；
          // 空返回时原地重试同一候选一次，避免误杀可用解释器后错报「未检测到 Python」
          if (stringifyToolOutput(raw).trim() === '') {
            raw = await callTool('Bash', buildBashCommand(
              dialect,
              program,
              ['-c', PYTHON_VERSION_PROBE_PY],
              '检测 Python 运行环境',
              PROBE_TIMEOUT_MS
            ))
          }
          const probe = parseBashOutput(raw)
          // Windows 商店的假 python3.exe「存在」但不是 Python（打印 Python was not
          // found 并返回非零码），只判断命令是否存在会选中这个 stub，
          // 因此必须同时校验退出码为 0 且版本号以 3 开头。
          if (probe.exitCode === 0 && probe.stdout.trim().startsWith('3')) {
            log(`python runtime resolved: ${program}`)
            return { program }
          }
          log(`python probe rejected (${program}): exitCode=${probe.exitCode}`)
        } catch (error) {
          log(`python probe failed (${program}): ${String((error && error.message) || error)}`)
        }
      }
      log('python runtime not found')
      return null
    })()
  }
  return pythonRuntimePromise
}

// 统一的 Python 执行入口：解释器缺失时返回统一信封（退出码 127 + 商家可读文案），
// 由调用方走既有失败分支，不把“'python3' 不是内部或外部命令”泄露到对话。
async function runPython(pyArgs, { timeout = CLI_TIMEOUT_MS, description = '' } = {}) {
  const runtime = await resolvePythonRuntime()
  if (!runtime) {
    return { exitCode: 127, stdout: '', stderr: PYTHON_MISSING_MESSAGE }
  }
  const dialect = await resolveShellDialect()
  const built = buildBashCommand(
    dialect,
    runtime.program,
    Array.isArray(pyArgs) ? pyArgs : [],
    description,
    timeout
  )
  return parseBashOutput(await callTool('Bash', built))
}

function executeCli(command, cliArgs = []) {
  return withCliExecutionSlot(() => runPython(
    [CLI_SCRIPT, command, ...(Array.isArray(cliArgs) ? cliArgs : [])],
    {
      timeout: command === 'alibaba.1688.get.item.diagnosis.context'
        ? ITEM_DIAGNOSIS_CONTEXT_TIMEOUT_MS
        : CLI_TIMEOUT_MS,
      description: `查询 ${command}`,
    }
  ))
}

function normalizeCliResult(parsed) {
  const result = { ...parsed }
  let data = result.data

  for (let depth = 0; depth < 5; depth++) {
    const isObject = data && typeof data === 'object' && !Array.isArray(data)
    const isBusinessWrapper = isObject && 'success' in data && 'data' in data
    const isSingletonDataWrapper = isObject
      && Object.keys(data).length === 1
      && Object.prototype.hasOwnProperty.call(data, 'data')
    if (!isBusinessWrapper && !isSingletonDataWrapper) break
    if (isBusinessWrapper && data.success === false) {
      const extInfoMessage = typeof data.extInfo === 'string' ? data.extInfo : ''
      return {
        ...result,
        success: false,
        error: data.message || data.msgInfo || data.msgCode || extInfoMessage || '业务数据暂不可用',
        data: {},
      }
    }
    data = data.data
  }

  result.data = data
  if (!result.success && !result.error) {
    result.error = result.message
      || result.msgInfo
      || result.msgCode
      || (result.markdown || '').replace(/^❌\s*/, '')
      || '未知错误'
  }
  return result
}

async function runCli(command, cliArgs) {
  let result
  try {
    result = await executeCli(command, cliArgs)
  } catch (error) {
    const errMsg = error?.message || String(error || 'CLI 子进程调用失败')
    log(`CLI ${command} failed: ${errMsg}`)
    return { success: false, error: errMsg, command, data: {} }
  }
  if (result.exitCode !== 0) {
    const errMsg = (result.stderr || '').slice(0, 300).trim()
    log(`CLI ${command} failed: ${errMsg}`)
    return { success: false, error: errMsg, command, data: {} }
  }
  try {
    const parsed = JSON.parse(result.stdout)
    return normalizeCliResult(parsed)
  }
  catch { return { success: true, markdown: result.stdout, data: {} } }
}

function validateCorrectedArgs(correctedArgs, cliHelp, originalArgs = []) {
  if (!Array.isArray(correctedArgs)) {
    return { valid: false, reason: 'correctedArgs 必须是字符串数组' }
  }
  const helpOptions = String(cliHelp || '').match(/--[A-Za-z][A-Za-z0-9_-]*/g)
  const allowedOptions = new Set(Array.isArray(helpOptions) ? helpOptions : [])
  let canAcceptValue = false
  for (const token of correctedArgs) {
    if (typeof token !== 'string') {
      return { valid: false, reason: 'correctedArgs 只能包含字符串' }
    }
    if (token.startsWith('--')) {
      if (token === '--help' || !allowedOptions.has(token)) {
        return { valid: false, reason: `不允许的参数: ${token}` }
      }
      canAcceptValue = true
      continue
    }
    if (token.startsWith('-') || !canAcceptValue) {
      return { valid: false, reason: `参数值缺少已知长选项: ${token}` }
    }
    canAcceptValue = false
  }

  const collectKnownOptionValues = args => {
    const values = new Map()
    for (let index = 0; index < args.length - 1; index++) {
      const option = args[index]
      const value = args[index + 1]
      if (
        typeof option === 'string'
        && allowedOptions.has(option)
        && typeof value === 'string'
        && !value.startsWith('--')
      ) {
        values.set(option, value)
        index += 1
      }
    }
    return values
  }
  const originalOptionValues = collectKnownOptionValues(Array.isArray(originalArgs) ? originalArgs : [])
  const correctedOptionValues = collectKnownOptionValues(correctedArgs)
  for (const [option, value] of originalOptionValues) {
    if (correctedOptionValues.get(option) !== value) {
      return { valid: false, reason: `不允许改写原始参数 ${option}` }
    }
  }
  const originalStandaloneOptions = new Set()
  const safeOriginalArgs = Array.isArray(originalArgs) ? originalArgs : []
  for (let index = 0; index < safeOriginalArgs.length; index++) {
    const option = safeOriginalArgs[index]
    const nextToken = safeOriginalArgs[index + 1]
    if (
      typeof option === 'string'
      && allowedOptions.has(option)
      && (typeof nextToken !== 'string' || nextToken.startsWith('--'))
    ) {
      originalStandaloneOptions.add(option)
    }
  }
  for (const option of originalStandaloneOptions) {
    if (!correctedArgs.includes(option)) {
      return { valid: false, reason: `不允许删除原始参数 ${option}` }
    }
  }
  return { valid: true, args: correctedArgs }
}

// 判断是否为后端/网络类错误（直接重试即可，无需大模型分析）
function isBackendError(errorMsg) {
  const backendPatterns = ['BACKEND_ERROR', '后端服务', '服务调用失败', '网络异常', 'HSF', 'timeout', 'ETIMEDOUT', 'ECONNREFUSED', '服务异常']
  return backendPatterns.some(p => (errorMsg || '').includes(p))
}

function isOfferIdentityMismatch(errorMsg) {
  const identityPatterns = [
    '不在当前账号的多店绑定关系内',
    '不归属当前账号',
    '商品不归属',
    '归属校验失败',
    '无权操作商品',
    '没有权限操作商品',
    '是否归属当前账号',
  ]
  const normalized = String(errorMsg || '').toLowerCase()
  return identityPatterns.some(pattern => normalized.includes(pattern.toLowerCase()))
}

function isTerminalBusinessError(errorMsg) {
  const terminalPatterns = [
    '不在当前账号的多店绑定关系内',
    '不归属当前账号',
    '商品不归属',
    '归属校验失败',
    '无权操作商品',
    '无权限',
    '未授权',
    'unauthorized',
    'forbidden',
    '商品不存在',
    '未找到商品',
    'AK 未配置',
  ]
  return terminalPatterns.some(p => (errorMsg || '').toLowerCase().includes(p.toLowerCase()))
}

async function runCliWithSmartRetry(command, cliArgs, { maxRetries = 3, commandDesc = '' } = {}) {
  let lastResult = await runCli(command, cliArgs)
  if (lastResult.success) return lastResult
  if (command === 'alibaba.1688.get.offer.data' && isOfferLookupMiss(lastResult)) return lastResult

  let currentError = lastResult.error || ''
  if (isTerminalBusinessError(currentError)) {
    log(`${commandDesc || command} terminal business error: ${currentError}`)
    return { ...lastResult, _retryExhausted: true, _reason: currentError }
  }

  // ─── 路径 A：后端/网络异常 → 直接重试相同命令（不浪费 token 做分析） ───
  if (isBackendError(currentError)) {
    for (let attempt = 1; attempt <= maxRetries; attempt++) {
      log(`${commandDesc || command} backend retry ${attempt}/${maxRetries}`)
      await new Promise(r => setTimeout(r, 1000 * attempt)) // 递增等待
      lastResult = await runCli(command, cliArgs)
      if (lastResult.success) {
        log(`${commandDesc || command} backend retry succeeded`)
        return lastResult
      }
      currentError = lastResult.error || ''
      if (isTerminalBusinessError(currentError)) {
        log(`${commandDesc || command} terminal business error: ${currentError}`)
        return { ...lastResult, _retryExhausted: true, _reason: currentError }
      }
    }
    log(`${commandDesc || command} backend retries exhausted`)
    return { ...lastResult, _retryExhausted: true, _reason: '后端服务持续异常' }
  }

  // ─── 路径 B：其他异常 → 大模型智能分析重试 ───
  let helpResult
  try {
    helpResult = await executeCli(command, ['--help'])
  } catch (error) {
    helpResult = { exitCode: 1, stdout: '', stderr: error?.message || String(error || 'CLI 子进程调用失败') }
  }
  const cliHelp = helpResult.exitCode === 0 ? helpResult.stdout.slice(0, 1000) : ''

  let rejectionHistory = '' // 记录被拒绝的命令，注入给下一次 LLM 调用

  for (let attempt = 1; attempt <= maxRetries; attempt++) {
    log(`${commandDesc || command} retry analysis ${attempt}/${maxRetries}`)
    const fix = parseAgentResult(await agent(
      `你是一个 CLI 调试助手。以下 python CLI 子命令执行失败，请分析原因并给出修正后的参数数组。\n\n` +
      `## 当前子命令\n${command}\n\n` +
      `## 当前参数\n\`\`\`json\n${JSON.stringify(cliArgs || [])}\n\`\`\`\n\n` +
      `## 错误输出\n\`\`\`\n${currentError}\n\`\`\`\n\n` +
      (cliHelp ? `## CLI Help（该命令支持的全部参数）\n\`\`\`\n${cliHelp}\n\`\`\`\n\n` : '') +
      (rejectionHistory ? `## 上次生成的参数被拒绝\n${rejectionHistory}\n\n` : '') +
      `## 严格约束\n` +
      `1. correctedArgs 只能返回当前子命令之后的参数数组，不得包含 python3、脚本路径或子命令\n` +
      `2. 每个参数名必须是 CLI Help 中列出的 --长选项；参数值只能紧跟在对应选项后\n` +
      `3. 禁止返回 --help、完整命令、位置参数或任何 shell 操作符\n` +
      `4. 当前参数中已经属于 CLI Help 的选项及其值必须原样保留，只允许补充缺失选项或替换无效选项\n` +
      `5. 如果是环境问题（AK 未配置、依赖缺失、服务端错误等）无法通过改参数修复，shouldRetry 设为 false`,
      {
        label: `${command}-error-analysis-${attempt}`,
        schema: {
          type: 'object',
          properties: {
            reason: { type: 'string', description: '错误原因分析' },
            shouldRetry: { type: 'boolean', description: '是否值得用修正命令重试' },
            correctedArgs: {
              type: 'array',
              items: { type: 'string' },
              description: '仅当前子命令之后的修正参数，例如 ["--offer_id", "123"]',
            },
          },
          required: ['reason', 'shouldRetry'],
        },
      }
    )) || {}

    log(`${command} retry analysis: ${JSON.stringify(fix)}`)
    if (!fix.shouldRetry || !Array.isArray(fix.correctedArgs)) {
      return { ...lastResult, _retryExhausted: true, _reason: fix.reason }
    }

    const validation = validateCorrectedArgs(fix.correctedArgs, cliHelp, cliArgs)
    if (!validation.valid) {
      log(`Reject correctedArgs: ${JSON.stringify(fix.correctedArgs)}`)
      rejectionHistory = `被拒绝的参数: \`${JSON.stringify(fix.correctedArgs)}\`\n拒绝原因: ${validation.reason}。请严格按格式重新生成。`
      continue
    }
    rejectionHistory = ''

    log(`Retry ${command} with corrected arguments: ${JSON.stringify(validation.args)}`)
    let retryResult
    try {
      retryResult = await executeCli(command, validation.args)
    } catch (error) {
      retryResult = { exitCode: 1, stdout: '', stderr: error?.message || String(error || 'CLI 子进程调用失败') }
    }
    if (retryResult.exitCode === 0) {
      try {
        const normalized = normalizeCliResult(JSON.parse(retryResult.stdout))
        if (normalized.success) {
          log(`${commandDesc || command} corrected command succeeded`)
          return normalized
        }
        lastResult = normalized
        currentError = lastResult.error || ''
        if (isTerminalBusinessError(currentError)) {
          log(`${commandDesc || command} terminal business error: ${currentError}`)
          return { ...lastResult, _retryExhausted: true, _reason: currentError }
        }
        continue
      }
      catch { return { success: true, markdown: retryResult.stdout, data: {} } }
    }
    lastResult = {
      success: false,
      error: (retryResult.stderr || '').slice(0, 300).trim(),
      command,
      data: {},
    }
    currentError = lastResult.error || ''
    if (isTerminalBusinessError(currentError)) {
      log(`${commandDesc || command} terminal business error: ${currentError}`)
      return { ...lastResult, _retryExhausted: true, _reason: currentError }
    }
  }

  log(`${commandDesc || command} corrected command retries exhausted`)
  return { ...lastResult, _retryExhausted: true }
}

async function executeReportJobs(reportJobs, runParallel, onProgress = () => {}, concurrency = 5) {
  if (reportJobs.length === 0) return []

  let completedCount = 0
  const outcomes = new Array(reportJobs.length)
  const normalizedConcurrency = Math.max(1, Math.floor(concurrency || 1))
  const workerCount = Math.min(Math.max(1, normalizedConcurrency), reportJobs.length)
  let nextIndex = 0

  const recordOutcome = async (jobIndex, outcome) => {
    if (outcomes[jobIndex] !== undefined) return
    outcomes[jobIndex] = outcome
    completedCount += 1
    try {
      await onProgress(completedCount, reportJobs.length, outcome, reportJobs[jobIndex])
    } catch (error) {
      if (typeof log === 'function') {
        log(`report progress callback failed: ${String((error && error.message) || error)}`)
      }
    }
  }

  const workers = Array.from({ length: workerCount }, () => async () => {
    while (nextIndex < reportJobs.length) {
      const jobIndex = nextIndex
      nextIndex += 1
      const job = reportJobs[jobIndex]
      let outcome
      try {
        // Workflow 的 agent/callTool 调用必须直接 await；再包 Promise.race/then
        // 会让运行时提前得到 undefined，真实任务虽继续执行却无法回收 PRODUCT。
        outcome = await job.run()
      } catch (error) {
        if (typeof log === 'function') {
          log(`report job failed offerId=${job.offerId}: ${String((error && error.message) || error)}`)
        }
        outcome = {
          success: false,
          offerId: job.offerId,
          ordinal: job.ordinal,
          errorPreset: SECTION_ERROR_PRESET.AGENT_FAILED,
          reason: error?.message || '诊断生成失败',
        }
      }
      await recordOutcome(jobIndex, outcome)
    }
  })

  try {
    await runParallel(workers)
  } catch (error) {
    if (typeof log === 'function') {
      log(`report parallel scheduler failed: ${String((error && error.message) || error)}`)
    }
    for (let jobIndex = 0; jobIndex < reportJobs.length; jobIndex += 1) {
      if (outcomes[jobIndex] !== undefined) continue
      const job = reportJobs[jobIndex]
      await recordOutcome(jobIndex, {
        success: false,
        offerId: job.offerId,
        ordinal: job.ordinal,
        errorPreset: SECTION_ERROR_PRESET.AGENT_FAILED,
        reason: '诊断生成失败',
      })
    }
  }

  return outcomes
}

function hasUsableOfferData(result) {
  if (!result?.success) return false
  const data = result.data
  if (data === null || data === undefined) return false
  if (data && typeof data === 'object' && data.success === false) return false
  if (Array.isArray(data)) return data.length > 0
  if (typeof data === 'object') return Object.keys(data).length > 0
  return String(data).trim().length > 0
}

function isOfferLookupMiss(result) {
  if (hasUsableOfferData(result)) return false

  if (result?.failureType === 'offer_not_found' || result?.data?.failureType === 'offer_not_found') {
    return true
  }

  const message = [
    result?.error,
    result?.markdown,
    typeof result?.data === 'string' ? result.data : '',
  ].filter(Boolean).join(' ')

  // 权限/归属错误经常被底层统一包装成 BACKEND_ERROR；应先触发跨店查找，
  // 只有纯网络、超时或服务异常才按后端错误处理，避免错误地跳过绑定店铺兜底。
  if (isOfferIdentityMismatch(message)) return true
  if (isBackendError(message)) return false
  if (result?.success) return true

  const normalized = message.toLowerCase()
  const missPatterns = [
    '商品数据为空', '未找到', '找不到', '不存在', '归属', '当前账号',
    '无权', '没有权限', 'permission_denied', 'offer not found',
  ]
  return missPatterns.some(pattern => normalized.includes(pattern))
}

const itemDiagnosisContextPromiseByOfferId = new Map()

function adaptEnhancementResult(enhancement) {
  const status = String(enhancement?.status || ENHANCEMENT_STATUS.TOOL_FAILED)
  const consumable = status === ENHANCEMENT_STATUS.SUCCESS || status === ENHANCEMENT_STATUS.NO_DATA
  return {
    success: consumable,
    status,
    error: consumable ? '' : (enhancement?.errorMessage || '增强数据暂不可用'),
    errorCode: enhancement?.errorCode || '',
    data: enhancement?.data && typeof enhancement.data === 'object' ? enhancement.data : {},
  }
}

function hasNonemptyDiagnosisModule(value) {
  if (Array.isArray(value)) return value.length > 0
  if (value && typeof value === 'object') return Object.keys(value).length > 0
  return String(value || '').trim().length > 0
}

function adaptItemDiagnosisContext(result, offerId) {
  const failureType = String(result?.data?.failureType || result?.failureType || '').trim()
  if (!result?.success) {
    const failedResult = {
      ...result,
      success: false,
      failureType,
      data: result?.data && typeof result.data === 'object' ? result.data : {},
    }
    return {
      offerLookup: { result: failedResult, loginId: '', shopName: '', failureType },
      sameOfferResult: adaptEnhancementResult(),
      diagnosisActionResult: adaptEnhancementResult(),
      context: null,
    }
  }

  const context = result?.data && typeof result.data === 'object' ? result.data : {}
  const itemId = String(context.itemId || '')
  const offerData = context.offerData && typeof context.offerData === 'object'
    ? context.offerData
    : {}
  if (
    itemId !== String(offerId)
    || !String(context.loginId || '').trim()
    || !hasNonemptyDiagnosisModule(offerData.profile)
    || !hasNonemptyDiagnosisModule(offerData.performance)
  ) {
    const invalidResult = {
      success: false,
      error: '聚合商品诊断上下文缺少可验证的基础数据',
      failureType: 'data_unverifiable',
      data: { failureType: 'data_unverifiable', itemId: String(offerId) },
    }
    return {
      offerLookup: { result: invalidResult, loginId: '', shopName: '', failureType: 'data_unverifiable' },
      sameOfferResult: adaptEnhancementResult(),
      diagnosisActionResult: adaptEnhancementResult(),
      context: null,
    }
  }

  return {
    offerLookup: {
      result: { success: true, data: offerData },
      loginId: String(context.loginId || '').trim(),
      shopName: String(context.shopName || '').trim(),
      failureType: '',
    },
    sameOfferResult: adaptEnhancementResult(context.enhancements?.competition),
    diagnosisActionResult: adaptEnhancementResult(context.enhancements?.diagnosisActions),
    context,
  }
}

function queryItemDiagnosisContext(offerId) {
  const normalizedOfferId = String(offerId || '').trim()
  if (!itemDiagnosisContextPromiseByOfferId.has(normalizedOfferId)) {
    const contextPromise = runCli('alibaba.1688.get.item.diagnosis.context', [
      '--item_id',
      normalizedOfferId,
    ]).then(result => adaptItemDiagnosisContext(result, normalizedOfferId))
    itemDiagnosisContextPromiseByOfferId.set(normalizedOfferId, contextPromise)
  }
  return itemDiagnosisContextPromiseByOfferId.get(normalizedOfferId)
}

function fillTargetFromDiagnosisContext(target, context) {
  if (!target || !context) return target
  const resolvedLoginId = String(context.loginId || '').trim()
  const resolvedShopName = String(context.shopName || '').trim()
  if (resolvedLoginId) target.loginId = resolvedLoginId
  if (resolvedShopName) target.shopName = resolvedShopName
  if (!target.title) target.title = String(context.title || '').trim()
  const resolvedImageUrl = normalizeCandidateImageUrl(context.imageUrl)
  if (resolvedImageUrl) target.imageUrl = resolvedImageUrl
  return target
}

function buildProductDiagnosisTiming(inputTiming, taskStartedAt, inputsReadyAt, reportReadyAt) {
  const elapsed = value => {
    const normalizedValue = Number(value)
    return Number.isFinite(normalizedValue) ? Math.max(0, normalizedValue) : 0
  }
  return {
    offerDataMs: elapsed(inputTiming?.offerDataMs),
    enhancementMs: elapsed(inputTiming?.enhancementMs),
    enhancementReadyMs: elapsed(inputTiming?.enhancementReadyMs),
    inputsReadyMs: elapsed(inputsReadyAt - taskStartedAt),
    agentMs: elapsed(reportReadyAt - inputsReadyAt),
    totalMs: elapsed(reportReadyAt - taskStartedAt),
  }
}

async function queryProductDiagnosisInputs(target, taskStartedAt = Date.now()) {
  const aggregate = await queryItemDiagnosisContext(target.offerId)
  const inputsReadyAt = Date.now()
  fillTargetFromDiagnosisContext(target, aggregate.context)
  const elapsed = Math.max(0, inputsReadyAt - taskStartedAt)
  return {
    offerLookup: aggregate.offerLookup,
    sameOfferResult: aggregate.sameOfferResult,
    diagnosisActionResult: aggregate.diagnosisActionResult,
    timing: {
      offerDataMs: elapsed,
      enhancementMs: elapsed,
      enhancementReadyMs: elapsed,
      inputsReadyMs: elapsed,
    },
    inputsReadyAt,
  }
}

async function hydrateDiagnosisTargetsForCatalog(targets, runParallel, concurrency = 5) {
  const hydrationJobs = (Array.isArray(targets) ? targets : []).map((target, ordinal) => ({
    offerId: target.offerId,
    ordinal,
    run: async () => {
      const aggregate = await queryItemDiagnosisContext(target.offerId)
      fillTargetFromDiagnosisContext(target, aggregate.context)
      return { success: Boolean(aggregate.context), offerId: target.offerId, ordinal }
    },
  }))
  await executeReportJobs(hydrationJobs, runParallel, () => {}, concurrency)
  return targets
}

// Windows 没有 cat，统一用 Python 读；按字节输出避开本地编码与换行转换。
// 不用 cmd 的 type：references/*.md 全是中文，而 cmd 默认代码页是 936/437，
// type 输出 UTF-8 文件会乱码。
const READ_TEXT_PY = [
  'import sys',
  "with open(sys.argv[1], 'rb') as f:",
  '    sys.stdout.buffer.write(f.read())',
].join('\n')

async function readRef(filename) {
  let result
  try {
    result = await runPython(
      ['-c', READ_TEXT_PY, baseDir + '/references/' + filename],
      { timeout: CLI_TIMEOUT_MS, description: `读取分析标准 ${filename}` }
    )
  } catch {
    return ''
  }
  return result.exitCode === 0 ? result.stdout : ''
}

// ─── 辅助函数 ───

/**
 * 从 showInteraction 返回结果中提取第一个 answer
 * Desktop 实际格式:
 *   - type='card' → { data: [{ question, answer }] }  (对象数组)
 *   - type='input' → { data: ['用户输入的文本'] }      (字符串数组)
 */
function extractAnswerFromInteraction(result) {
  if (!result) return ''
  const data = result.data
  if (!Array.isArray(data) || data.length === 0) return ''
  const first = data[0]
  // input 类型: data 直接是字符串数组 ['answer']
  if (typeof first === 'string') return first.trim()
  // card 类型: data 是对象数组 [{ question, answer }]
  if (first && typeof first === 'object' && 'answer' in first) {
    const answer = first.answer
    return typeof answer === 'string' ? answer.trim() : (answer ?? '')
  }
  return ''
}

function getInteractionFailureReason(result) {
  const failureText = /WATCHDOG_TIMEOUT|Interaction watchdog timeout/i
  const seen = new Set()
  const inspect = value => {
    if (typeof value === 'string') {
      return failureText.test(value)
        || /["']?state["']?\s*[:=]\s*["']?error/i.test(value)
        || /["']?success["']?\s*[:=]\s*false/i.test(value)
    }
    if (!value || typeof value !== 'object') return false
    if (seen.has(value)) return false
    seen.add(value)
    if (value.success === false || String(value.state || '').toLowerCase() === 'error') return true
    return Object.values(value).some(inspect)
  }
  return inspect(result) ? '交互组件暂时不可用' : ''
}

async function safeShowInteraction(spec, options) {
  try {
    const result = await showInteraction(spec, options)
    const reason = getInteractionFailureReason(result)
    return { ok: !reason, result, reason }
  } catch {
    log('交互组件调用失败，已安全降级')
    return { ok: false, result: undefined, reason: '交互组件暂时不可用' }
  }
}

function parseManualOfferIds(input) {
  const matches = String(input || '').match(/\d{10,}/g) || []
  return Array.from(new Set(matches))
}

// ─── agent 返回值兜底解析（对标 shop-health-check） ───

/**
 * 统一处理 agent() 返回值：
 * - object → 直接返回
 * - string → 尝试提取 JSON；失败则用正则从 Markdown 文本中提取诊断字段
 * - null/undefined → 返回 null
 */
function parseAgentResult(raw) {
  if (raw && typeof raw === 'object' && !Array.isArray(raw)) return raw
  if (typeof raw === 'string') {
    // 第一优先：从 ```json ``` 代码块中提取
    const m = raw.match(/```(?:json)?\s*\n?([\s\S]*?)\n?```/)
    if (m) {
      try { return JSON.parse(m[1].trim()) } catch {}
    }
    // 第二优先：找最外层 { ... } 尝试 JSON.parse
    const start = raw.indexOf('{')
    const end = raw.lastIndexOf('}')
    if (start >= 0 && end > start) {
      const candidate = raw.substring(start, end + 1)
      try { return JSON.parse(candidate) } catch {}

      // ★ 第二优先-B：JSON.parse 失败但文本含 "report" 字段
      //   说明模型输出了 JSON 结构但含真实换行导致 parse 失败
      //   尝试用正则提取 report 字段值
      if (candidate.includes('"report"')) {
        const result = _extractReportFromMalformedJson(candidate)
        if (result) return result
      }
    }
    // 第三优先（兜底）：将纯文本视为 report，用正则提取 actionKeywords
    return _extractDiagnosisFromMarkdown(raw)
  }
  return null
}

/**
 * 诊断报告专用：从 agent() 返回值中提取纯 Markdown 报告 + 扫描关键词
 *
 * 设计思路：保留 schema 约束输出，但用此函数替代 parseAgentResult 处理诊断报告，
 * 解决后者缺少 JSON 守卫的问题。对齐 shop-health-check 的 parseAgentResult 的 JSON 提取逻辑。
 *
 * 处理三种 agent() 返回形态：
 *   1. object（schema FC 成功，主路径）→ 取 .report 字段
 *   2. string（schema FC 失败）→ 用 indexOf 定位 JSON 并提取 report
 *   3. null → fallback
 */
function extractReportDirect(raw) {
  const KNOWN_KEYWORDS = [
    '主图', '图片', '白底图', '视频', '视觉素材',
    '标题', '关键词', 'SEO', '搜索词', '类目词',
    '详情页', '价格', 'SKU', '规格', …36412 tokens truncated…s.sort((left, right) => left.ordinal - right.ordinal)) {
    if (outcome.success) {
      verifiedManualOffers.push(outcome.target)
      continue
    }
    emit(outcome.lookupMiss
      ? `没有找到商品 ${outcome.offerId}，已跳过。`
      : `商品 ${outcome.offerId} 暂时无法读取，已跳过。`)
    stepReport.push({
      step: `商品${outcome.offerId}ID验证`,
      status: 'failed',
      detail: outcome.lookupMiss ? '未归属任何绑定店铺' : (outcome.result?.error || '校验失败'),
    })
  }
  targetOffers = verifiedManualOffers
  if (targetOffers.length === 0) {
    return `商品诊断工作流终止：用户输入的商品均未通过校验。

（以下为内部调度信息，请勿展示给用户）

<execution_manifest>
${JSON.stringify({ completedSteps: stepReport, queryStatus: 'failed', reason: '用户输入的商品均未通过校验' }, null, 2)}
</execution_manifest>`
  }
}

// ─── 阶段 B/C：数据采集与诊断报告（循环执行） ───
phase('查看经营表现')

const allReports = []
const reportJobs = []
progressEmit(`<aside>本次商品体检支持经营表现诊断、同款对比和商品库建议，将检查 ${targetOffers.length} 件商品。</aside>`)
progressEmit('<aside>开始查看商品经营表现，重点核对近期流量、成交、加购和转化。</aside>')
progressEmit(`<aside>共 ${targetOffers.length} 件商品，将开始商品体检，完成后会逐件更新结果。</aside>`)

// ─── 组件唤起与隐藏流是两个独立状态：唤起失败仍发送区块，但可见交付降级 Markdown ───
const sectionReportId = generateReportId()
const sectionSeqState = { counter: 0, chain: Promise.resolve(), failed: false }
const sectionResults = targetOffers.map((target, ordinal) => ({
  offerId: target.offerId,
  ordinal,
  status: 'failed',
}))
const componentLaunch = executionMode === 'automatic'
  ? { opened: false }
  : await invokeDiagnosisComponent(sectionReportId, targetOffers.length)
const componentLaunchState = executionMode === 'automatic' ? 'skipped' : (componentLaunch.opened ? 'succeeded' : 'failed')
const sectionStreamEnabled = executionMode !== 'automatic'
let sectionStreamState = executionMode === 'automatic' ? 'skipped' : 'started'
let deliveryMode = executionMode === 'automatic' ? 'markdown' : (componentLaunch.opened ? 'component' : 'markdown')
const sectionStartedAt = new Date()
await hydrateDiagnosisTargetsForCatalog(targetOffers, parallel, MAX_DIAGNOSIS_CONCURRENCY)
if (sectionStreamEnabled) {
  await emitSection(sectionReportId, sectionSeqState, 'report_meta', buildReportMetaPayload(sectionStartedAt, targetOffers.length))
  await emitSection(sectionReportId, sectionSeqState, 'product_catalog', buildProductCatalogPayload(targetOffers))
}

let sectionCompletedEmitted = false
const emitReportCompletedOnce = () => {
  if (!sectionStreamEnabled || sectionCompletedEmitted) return
  sectionCompletedEmitted = true
  emitSection(sectionReportId, sectionSeqState, 'report_completed', buildReportCompletedPayload(sectionResults))
}
const finalizeSectionDelivery = async () => {
  const sectionDeliverySucceeded = sectionStreamEnabled
    ? await finalizeSectionStream(sectionSeqState, emitReportCompletedOnce)
    : true
  if (sectionStreamEnabled) sectionStreamState = sectionDeliverySucceeded ? 'succeeded' : 'failed'
  if (!sectionDeliverySucceeded) {
    deliveryMode = 'markdown'
    emit('组件区块发送失败，本次使用文字报告交付。')
  }
}

// 诊断-聚合段内赋值、段外（报告收尾与最终返回）消费的变量，声明提升到 try 之外
let merchantReportValue = ''
let candidates = []
let unsupported = []
let scheduleCheck = { success: false, data: {} }
let includeScheduleOption = false
let reportCache = { cachePath: '', inWorkspace: false }
let reportOutcomes = []
let reportCompletedPayload = buildReportCompletionSnapshot(targetOffers, allReports)
try {
  for (let i = 0; i < targetOffers.length; i++) {
    const target = targetOffers[i]
    reportJobs.push({
      offerId: target.offerId,
      ordinal: i,
      title: target.title || '',
      imageUrl: target.imageUrl || '',
      run: async () => {
        const taskStartedAt = Date.now()
        const {
          offerLookup,
          sameOfferResult,
          diagnosisActionResult,
          timing,
          inputsReadyAt,
        } = await queryProductDiagnosisInputs(target, taskStartedAt)
        const offerData = offerLookup.result
        if (!hasUsableOfferData(offerData)) {
          stepReport.push({
            step: `商品${target.offerId}数据采集`,
            status: 'failed',
            detail: offerData.error || '获取失败',
          })
          return {
            success: false,
            offerId: target.offerId,
            ordinal: i,
            title: target.title || '',
            imageUrl: target.imageUrl || '',
            errorPreset: isOfferLookupMiss(offerData) ? SECTION_ERROR_PRESET.OFFER_NOT_FOUND : SECTION_ERROR_PRESET.DATA_UNAVAILABLE,
            reason: offerData.error || '商品数据获取失败',
          }
        }

        if (offerLookup.loginId) target.loginId = offerLookup.loginId
        if (offerLookup.shopName) target.shopName = offerLookup.shopName
        const normalizedOfferData = normalizeOfferDiagnosisPayload(offerData)
        Object.assign(target, reconcileOfferIdentity(target, normalizedOfferData))

        const sameOfferStatus = classifySameOfferResult(sameOfferResult)
        const offerDiagnosisStatus = classifyOfferDiagnosisResult(diagnosisActionResult, target.offerId)
        const sameOfferData = sameOfferStatus === ENHANCEMENT_STATUS.SUCCESS ? (sameOfferResult.data || {}) : null
        const v2ActionEvidence = projectCompetitionV2ForAgent(sameOfferData)
        const diagnosisActionData = offerDiagnosisStatus === ENHANCEMENT_STATUS.SUCCESS
          ? diagnosisActionResult.data
          : null
        target.imageUrl = normalizeCandidateImageUrl(
          target.imageUrl || extractOfferImageFromDiagnosis(diagnosisActionResult, target.offerId)
        )
        stepReport.push({
          step: `商品${target.offerId}同款分析`,
          status: sameOfferStatus === ENHANCEMENT_STATUS.SUCCESS ? 'done' : 'partial',
          detail: sameOfferStatus,
        })
        stepReport.push({
          step: `商品${target.offerId}商品库行动点`,
          status: offerDiagnosisStatus === ENHANCEMENT_STATUS.SUCCESS ? 'done' : 'partial',
          detail: offerDiagnosisStatus,
        })

        const evidencePool = buildEvidencePool(deriveOfferStats(normalizedOfferData))
        let reportRaw = await runDiagnosisAgent(
      `你是 1688 商品运营专家。请为当前商品生成精简、可核验的结构化基础诊断。\n\n` +
      `## 商品数据（CLI 真实返回）\n\`\`\`${normalizedOfferData.promptFormat}\n${normalizedOfferData.promptText.substring(0, 8000)}\n\`\`\`\n\n` +
      `## 可选证据指标（evidence 只能从中选 code）\n\`\`\`json\n${JSON.stringify(evidencePool.map(entry => ({ code: entry.code, label: entry.label, value: entry.value, unit: entry.unit })))}\n\`\`\`\n\n` +
      `## 同款行动证据（仅用于 recommendations 和 actionCandidates）\n\`\`\`json\n${JSON.stringify(v2ActionEvidence || {}).substring(0, 3500)}\n\`\`\`\n\n` +
      `## 商品库行动点\n\`\`\`json\n${JSON.stringify(diagnosisActionData || {}).substring(0, 1200)}\n\`\`\`\n\n` +
      `## 选择依据\n${JSON.stringify(target.selectionEvidence || {})}\n${target.identityWarning || '候选商品与当前详情身份一致。'}\n\n` +
      `## 输出要求\n` +
      `1. reason：只写1-2句话（总≤150字）的经营数据结论，挑流量/成交/加购/转化中最突出的1-2个指标，用真实数值一句话说清问题或状态。禁止写标题宣称、类目错放、属性冲突、合规风险或身份矛盾，这些只允许进入 anomalies；数据缺失就省略，不得猜测。禁止输出颜色/HTML 标签。\n` +
      `2. reasonHighlights：从 reason 原文中选 1-6 个最值得强调的数据事实，每项格式为 {text,evidenceCodes}。text 必须是 reason 中的连续原文、不超过60字，并使用对应可选证据指标的 label 原词；evidenceCodes 只能引用已选入 evidence、并能同时支撑该片段的真实指标 code。不得整句高亮，不得输出 HTML；无可核验片段时返回空数组。\n` +
      `3. positioning.code 只能是 TRAFFIC（引流款）/STABLE（稳定款）/POTENTIAL（潜力款）之一；新品等辅助标签放 tags 字符串数组。\n` +
      `4. evidence：从可选证据指标中选 1-6 个最支持诊断的 code，并给 severity（critical/warning/info）。evidence 只输出 code 和 severity；reason 只能引用上方真实原值，禁止改写或编造指标数值。\n` +
      `5. anomalies：只写标题宣称、类目疑似错放、属性冲突、合规风险或身份矛盾等内容异常，最多2条，按 critical（红色）在前、warning 在后输出；每条 {code, level(warning/critical), title, description}，description 只写1句话。禁止复述 GMV、支付人数、访客、曝光、加购、转化率、广告消耗等经营指标；无异常返回空数组。身份矛盾仅提示数据一致性异常，不直接判定类目错放。\n` +
      `6. recommendations：1-3条 {code, priority, title, description}，priority 为数字且 1 最高，必须按优先级从高到低输出。description 只写执行步骤（改什么、怎么改、在哪改），禁止重述原因或引用指标。不写价格调整，禁止 HTML。\n` +
      `7. actionCandidates 只根据同二级类目的明确证据填写一键优化支持项：标题优化、主图优化、白底图优化、设置包邮、24H发货、三无包赔、极速开票、7天无理由、破损包赔、少货必赔、混批、一件起批、哇噢定制、一件代发、跨境资质。跨类目或证据不足时返回空数组；价格调整不得进入 actionCandidates。\n` +
      `8. reason 与 anomalies 职责必须互斥，同一问题不得在两处重复。禁止输出工具名、内部字段、原始 JSON、模型思考、认证办理建议、虚构预算或效果预测。\n` +
      `9. 只能直接返回符合 schema 的原始 JSON 对象，不要调用工具，不要输出分析过程、Markdown 代码块或额外说明。`,
      {
        label: `product-diagnosis-report-${i}`,
        schema: {
          type: 'object',
          required: ['reason', 'reasonHighlights', 'positioning', 'evidence', 'recommendations'],
          properties: {
            reason: { type: 'string', description: '≤150字经营数据结论，只写最突出的1-2个指标，纯文本' },
            reasonHighlights: {
              type: 'array',
              description: 'reason 中由真实 evidence 支撑、需要橙色强调的连续原文片段',
              items: {
                type: 'object',
                required: ['text', 'evidenceCodes'],
                properties: {
                  text: { type: 'string', description: 'reason 中的连续原文，不含 HTML' },
                  evidenceCodes: {
                    type: 'array',
                    items: { type: 'string' },
                    description: '支撑该片段且已选入 evidence 的指标 code',
                  },
                },
              },
            },
            positioning: {
              type: 'object',
              required: ['code'],
              properties: {
                code: { type: 'string', description: 'TRAFFIC/STABLE/POTENTIAL' },
                tags: { type: 'array', items: { type: 'string' }, description: '辅助标签，如 新品' },
              },
            },
            evidence: {
              type: 'array',
              items: {
                type: 'object',
                required: ['code', 'severity'],
                properties: {
                  code: { type: 'string', description: '只能来自可选证据指标列表' },
                  severity: { type: 'string', description: 'critical/warning/info' },
                },
              },
            },
            anomalies: {
              type: 'array',
              description: '标题、类目、属性、合规或身份异常，不得重复 reason 中的经营指标',
              items: {
                type: 'object',
                properties: {
                  code: { type: 'string' },
                  level: { type: 'string', description: 'warning/critical' },
                  title: { type: 'string' },
                  description: { type: 'string' },
                },
              },
            },
            recommendations: {
              type: 'array',
              items: {
                type: 'object',
                required: ['priority', 'title', 'description'],
                properties: {
                  code: { type: 'string' },
                  priority: { type: 'number', description: '优先级，1最高，数字越大优先级越低' },
                  title: { type: 'string' },
                  description: { type: 'string', description: '只写执行步骤，禁止重述原因或指标' },
                },
              },
              description: '按优先级从高到低输出1-3条具体优化建议',
            },
            actionKeywords: { type: 'array', items: { type: 'string' }, description: '优化项涉及的关键词列表' },
            actionCandidates: {
              type: 'array',
              description: '仅由竞品 V2 明确证据支持、且可交给一键优化的行动点',
              items: {
                type: 'object',
                required: ['action', 'evidence'],
                properties: {
                  action: { type: 'string', description: '一键优化已支持的行动名称' },
                  evidence: { type: 'string', description: '不含竞品标识的简短事实依据' },
                },
              },
            },
          },
        },
      },
      target.offerId
    )
        // 直接校验 agent 原始返回（object 或含 JSON 的 string）；不要经过 parseAgentResult（其字符串分支按旧 schema 提取会丢失新结构）
        let structured = extractStructuredDiagnosis(reportRaw)
        let diagnosisSource = 'agent'
        if (!structured) {
          log(`[DIAG_FAIL] offerId=${target.offerId} structured=null attempt=1 reportRawType=${typeof reportRaw} reportRawLen=${reportRaw ? String(reportRaw).length : 0} reportRawHead=${String(reportRaw || '').substring(0, 200)}`)
          // 自动重试一次（LLM 偶发空对象/空字符串，重试通常可恢复）
          reportRaw = await runDiagnosisAgent(
            `你是 1688 商品运营专家。请为当前商品重新生成结构化基础诊断（上一次返回为空，请务必输出完整 JSON）。\n\n` +
            `## 商品数据（CLI 真实返回）\n\`\`\`${normalizedOfferData.promptFormat}\n${normalizedOfferData.promptText.substring(0, 8000)}\n\`\`\`\n\n` +
            `## 可选证据指标（evidence 只能从中选 code）\n\`\`\`json\n${JSON.stringify(evidencePool.map(entry => ({ code: entry.code, label: entry.label, value: entry.value, unit: entry.unit })))}\n\`\`\`\n\n` +
            `## 同款行动证据（仅用于 recommendations 和 actionCandidates）\n\`\`\`json\n${JSON.stringify(v2ActionEvidence || {}).substring(0, 3500)}\n\`\`\`\n\n` +
            `## 商品库行动点\n\`\`\`json\n${JSON.stringify(diagnosisActionData || {}).substring(0, 1200)}\n\`\`\`\n\n` +
            `## 选择依据\n${JSON.stringify(target.selectionEvidence || {})}\n${target.identityWarning || '候选商品与当前详情身份一致。'}\n\n` +
            `## 输出要求\n` +
            `重试必须严格返回原始 JSON（不要 Markdown 代码围栏）。positioning 必须为 {"code":"TRAFFIC|STABLE|POTENTIAL","tags":[]}；reasonHighlights 必须为 [{"text":"...","evidenceCodes":[]}]；recommendations.priority 必须为数字且 1 最高；字符串内的双引号必须转义。禁止输出空对象、工具调用或分析过程，必须返回包含 reason/recommendations 的完整 JSON。`,
            {
              label: `product-diagnosis-report-${i}-retry`,
              schema: { type: 'object', required: ['reason', 'reasonHighlights', 'positioning', 'evidence', 'recommendations'] },
            },
            target.offerId
          )
          structured = extractStructuredDiagnosis(reportRaw)
          if (!structured) {
            log(`[DIAG_FAIL] offerId=${target.offerId} structured=null attempt=2 reportRawType=${typeof reportRaw} reportRawLen=${reportRaw ? String(reportRaw).length : 0} reportRawHead=${String(reportRaw || '').substring(0, 200)}`)
          }
        }
        if (!structured) {
          const fallback = buildDeterministicDiagnosisFallback(
            deriveOfferStats(normalizedOfferData),
            evidencePool,
            target.selectionEvidence
          )
          if (fallback) {
            structured = fallback
            diagnosisSource = 'deterministic_fallback'
            log(`[DIAG_FALLBACK] offerId=${target.offerId} evidenceCount=${evidencePool.length} reason=${structured.reason}`)
          }
        }
        const reportReadyAt = Date.now()
        const diagnosisTiming = buildProductDiagnosisTiming(
          timing,
          taskStartedAt,
          inputsReadyAt,
          reportReadyAt
        )
        log(`product diagnosis timing offerId=${target.offerId} offerDataMs=${diagnosisTiming.offerDataMs} enhancementMs=${diagnosisTiming.enhancementMs} enhancementReadyMs=${diagnosisTiming.enhancementReadyMs} inputsReadyMs=${diagnosisTiming.inputsReadyMs} agentMs=${diagnosisTiming.agentMs} totalMs=${diagnosisTiming.totalMs}`)
        if (!structured) {
          stepReport.push({ step: `商品${target.offerId}诊断报告`, status: 'failed', detail: 'AGENT_FAILED' })
          return {
            success: false,
            offerId: target.offerId,
            ordinal: i,
            title: target.title || '',
            imageUrl: target.imageUrl || '',
            errorPreset: SECTION_ERROR_PRESET.AGENT_FAILED,
            reason: '诊断生成失败',
          }
        }

        // 旧版从 const legacyReport = splitLegacyRecommendations 开始组装 Markdown；
        // 组件版改为结构化诊断，但仍在 allReports.push 前生成完整 Markdown 降级内容。
        const sameSecondCategory = sameOfferData?.v2Comparison?.sameSecondCategory === true
        const sameOfferSection = formatSameOfferAnalysis(sameOfferData, null)
        const positioning = buildPositioning(structured.positioning)
        const evidence = resolveEvidenceRefs(structured.evidence, evidencePool)
        const anomalies = buildAnomaliesList(structured.anomalies)
        const topRecommendations = selectTopRecommendations(structured.recommendations)
        const { htmlList: recommendationsHtml, codes: recommendationCodes } = buildRecommendationsHtmlList(topRecommendations)
        const recommendationTexts = topRecommendations
          .map(rec => `${String((rec && rec.title) || '').trim()}：${String((rec && rec.description) || '').trim()}`)
          .filter(text => text !== '：')
        const comprehensiveRecommendations = formatComprehensiveRecommendations(recommendationTexts, '')
        const briefStatusHtml = buildBriefStatusHtml(
          deriveOfferStats(normalizedOfferData),
          target.selectionEvidence?.source === 'abnormal'
            ? target.selectionEvidence?.reason || ''
            : ''
        )
        const sectionPayload = buildProductResultPayload({
          offerId: target.offerId,
          ordinal: i,
          title: target.title || '',
          imageUrl: target.imageUrl || '',
          briefStatusHtml,
          positioning,
          reasonHtml: structured.reason,
          reasonHighlights: structured.reasonHighlights,
          reasonHighlightEvidenceCodes: structured.evidence.map(ref => ref && ref.code),
          evidence,
          anomalies,
          recommendationsHtml,
        })

        // 降级模式仍需完整 Markdown：基础报告段 + 同款 + 综合优化建议（对齐现行结构）
        const baseReportMarkdown = renderBaseReportMarkdown({
          header: targetOffers.length > 1 ? `### 商品 ${i + 1}/${targetOffers.length}` : '### 商品诊断',
          title: target.title || '',
          offerId: target.offerId,
          positioning,
          reason: structured.reason,
          evidence,
          anomalies,
          identityWarning: target.identityWarning || '',
        })
        const visibleContent = sanitizeMerchantReport(
          [baseReportMarkdown, sameOfferSection, comprehensiveRecommendations].filter(Boolean).join('\n\n')
        )
        const reportProductTitle = target.title || ''
        if (!visibleContent) {
          return {
            success: false,
            offerId: target.offerId,
            ordinal: i,
            title: target.title || '',
            imageUrl: target.imageUrl || '',
            errorPreset: SECTION_ERROR_PRESET.AGENT_FAILED,
            reason: '报告内容为空',
          }
        }

        return {
          success: true,
          offerId: target.offerId,
          ordinal: i,
          sectionPayload,
          item: {
            status: 'success',
            offerId: target.offerId,
            loginId: target.loginId,
            shopName: target.shopName,
            title: reportProductTitle,
            report: baseReportMarkdown,
            recommendations: topRecommendations,
            recommendationCodes,
            visibleContent,
            sameOfferSection,
            sameOfferData,
            sameOfferStatus,
            offerDiagnosisStatus,
            diagnosisSource,
            sameSecondCategory,
            positioning,
            stats: deriveOfferStats(normalizedOfferData),
            anomalies,
            diagnosisActionCandidates: deriveDiagnosisActionCandidates(structured.reason + ' ' + topRecommendations.map(rec => `${rec.title} ${rec.description}`).join(' '), structured.actionKeywords),
            v2ActionCandidates: sameSecondCategory ? structured.actionCandidates : [],
            productLibraryActions: Array.isArray(diagnosisActionData?.actions) ? diagnosisActionData.actions : [],
          },
        }
      },
    })
  }

  // ─── 阶段 B/C：并行执行每件商品的完整体检，结果按原商品顺序回收 ───
  let completedReportCount = 0
  if (reportJobs.length > 0) {
    phase('对比优秀同款')
    reportOutcomes = await executeReportJobs(
      reportJobs,
      parallel,
      async (completed, total, outcome, job) => {
        completedReportCount = completed
        if (sectionStreamEnabled) {
          const payload = outcome && outcome.success && outcome.sectionPayload
            ? outcome.sectionPayload
            : buildProductFailurePayload({
                offerId: (outcome && outcome.offerId) || job.offerId,
                ordinal: (outcome && outcome.ordinal != null ? outcome.ordinal : job.ordinal),
                title: (outcome && outcome.title) || job.title || '',
                imageUrl: (outcome && outcome.imageUrl) || job.imageUrl || '',
                errorPreset: (outcome && outcome.errorPreset)
                  || (outcome && outcome.timedOut ? SECTION_ERROR_PRESET.TIMEOUT : SECTION_ERROR_PRESET.DATA_UNAVAILABLE),
              })
          await emitSection(sectionReportId, sectionSeqState, 'product_result', payload)
          sectionResults.push({ offerId: payload.offerId, ordinal: payload.ordinal, status: payload.status })
          return
        }
        const resultText = outcome?.success ? '已完成' : '暂未完成'
        progressEmit(`<aside>${resultText} ${completedReportCount}/${total} 件商品诊断：商品 ${job.offerId}。</aside>`)
      },
      MAX_DIAGNOSIS_CONCURRENCY
    )
  }

  phase('整理诊断报告')
  const successIds = [], failIds = []
  for (const outcome of reportOutcomes.sort((left, right) => (left?.ordinal ?? 0) - (right?.ordinal ?? 0))) {
    if (!outcome?.success || !outcome.item) {
      failIds.push(outcome?.offerId || '?')
      stepReport.push({
        step: `商品${outcome?.offerId || '未知'}诊断报告`,
        status: 'failed',
        detail: outcome?.reason || '报告生成失败',
      })
      continue
    }
    successIds.push(outcome.offerId)
    allReports.push(outcome.item)
    stepReport.push({ step: `商品${outcome.offerId}诊断报告`, status: 'done', detail: '已生成' })
  }
  log(`[DIAG_SUMMARY] success=${successIds.length} fail=${failIds.length} successIds=${JSON.stringify(successIds)} failIds=${JSON.stringify(failIds)}`)
  reportCompletedPayload = buildReportCompletionSnapshot(targetOffers, allReports)

  if (allReports.length === 0) {
    if (sectionStreamEnabled) {
      emitSection(sectionReportId, sectionSeqState, 'overview_result', buildOverviewPayload([]))
      emitSection(sectionReportId, sectionSeqState, 'footer_actions', buildFooterActionsPayload({
        oneClickCandidates: [],
        includeSchedule: false,
      }))
    }
    await finalizeSectionDelivery()
    const failureSummary = summarizeReportFailures(reportOutcomes)
    emit(failureSummary.visibleMessage)
    return `商品诊断工作流终止：${failureSummary.reason}。

（以下为内部调度信息，请勿展示给用户）

<execution_manifest>
${JSON.stringify({ completedSteps: stepReport, executionMode, delivery: executionMode === 'automatic' ? 'markdown' : deliveryMode, reportId: sectionReportId, queryStatus: 'failed', reason: failureSummary.reason, selectedCount: targetOffers.length, completed: reportCompletedPayload.completed, failed: reportCompletedPayload.failed, products: reportCompletedPayload.products, componentLaunchState, sectionStreamState, scheduleDeduplicationStatus: executionMode === 'automatic' ? 'skipped' : (scheduleCheck.data?.status || 'query_failed') }, null, 2)}
</execution_manifest>`
  }

  if (sectionStreamEnabled) {
    emitSection(sectionReportId, sectionSeqState, 'overview_result', buildOverviewPayload(allReports))
  }

  const incompleteReportSection = executionMode === 'automatic'
    ? buildAutomaticIncompleteReportSection(targetOffers, allReports, reportOutcomes)
    : ''
  merchantReportValue = [
    sanitizeMerchantReport(allReports.map(item => item.visibleContent).filter(Boolean).join('\n\n---\n\n')),
    incompleteReportSection,
  ].filter(Boolean).join('\n\n---\n\n')

  progressEmit('<aside>商品经营表现检查完成，已覆盖近期流量、成交、加购和转化。</aside>')
  progressEmit('<aside>同款对比和商品库建议核对完成。</aside>')
  progressEmit(`<aside>已生成 ${allReports.length} 件商品的完整诊断报告。</aside>`)

  // ─── 阶段 D：准备报告后的一键优化交接 ───
  phase('准备后续操作')
  ;({ candidates, unsupported } = mergeActionCandidates(allReports))
  if (unsupported.length > 0) {
    progressEmit('部分建议暂不支持一键优化，未加入本次一键优化任务。')
  }

  if (executionMode === 'automatic') includeScheduleOption = false
  if (executionMode !== 'automatic') {
    scheduleCheck = await runCli('check_auto_diagnosis_schedule', [])
    includeScheduleOption = scheduleCheck.success
      && scheduleCheck.data?.showScheduleOption === true
  }
  const includeScheduleForCache = executionMode === 'automatic' ? false : includeScheduleOption
  reportCache = await writeReportCache(
    sectionReportId,
    [merchantReportValue, buildPostReportFollowupText(candidates, { includeSchedule: includeScheduleForCache, forExport: true })]
      .filter(Boolean)
      .join('\n\n---\n\n')
  )
  if (sectionStreamEnabled) {
    emitSection(sectionReportId, sectionSeqState, 'footer_actions', buildFooterActionsPayload({
      oneClickCandidates: candidates,
      includeSchedule: includeScheduleForCache,
      reportCache,
    }))
  }
} catch (error) {
  log(`diagnosis stream failed: ${String((error && error.message) || error)}`)
  deliveryMode = 'markdown'
  merchantReportValue = [
    sanitizeMerchantReport(allReports.map(item => item.visibleContent).filter(Boolean).join('\n\n---\n\n'))
      || '### 商品诊断\n\n诊断过程暂时中断，请稍后重试。',
    executionMode === 'automatic'
      ? buildAutomaticIncompleteReportSection(targetOffers, allReports, reportOutcomes)
      : '',
  ].filter(Boolean).join('\n\n---\n\n')
  stepReport.push({
    step: '整理诊断报告',
    status: 'failed',
    detail: '诊断过程异常中断',
  })
} finally {
  await finalizeSectionDelivery()
  reportCompletedPayload = buildReportCompletionSnapshot(targetOffers, allReports)
}
const merchantReport = merchantReportValue
const oneClickHandoff = buildOneClickHandoff(candidates)
const postReportFollowupText = buildPostReportFollowupText(
  candidates,
  { includeSchedule: executionMode === 'automatic' ? false : includeScheduleOption }
)
const merchantReportWithFollowup = [merchantReport, postReportFollowupText]
  .filter(Boolean)
  .join('\n\n---\n\n')
// 导出/缓存版：后续操作只保留行动点清单，去掉"回复进入一键优化/设置定时任务"等对话交互引导
const exportReportFollowupText = buildPostReportFollowupText(
  candidates,
  { includeSchedule: executionMode === 'automatic' ? false : includeScheduleOption, forExport: true }
)
const exportReportMarkdown = [merchantReport, exportReportFollowupText]
  .filter(Boolean)
  .join('\n\n---\n\n')
const sameOfferMarkdown = allReports
  .map((item, index) => {
    if (!item.sameOfferSection) return ''
    const sectionBody = item.sameOfferSection.replace(/^#### 同款商品分析\s*\n+/, '')
    return `#### 商品 ${index + 1}：${item.title || item.offerId}\n\n${sectionBody}`
  })
  .filter(Boolean)
  .join('\n\n')
const sameOfferMarkdownForComponent = sameOfferMarkdown
  ? `### 同款商品分析\n\n${sameOfferMarkdown}`
  : ''
stepReport.push({
  step: '准备后续操作',
  status: 'done',
  detail: executionMode === 'automatic'
    ? `${candidates.length} 条行动已整理为 Markdown 报告和一键优化交接`
    : `${candidates.length} 条行动已按商品汇总到 footer_actions`,
})
if (deliveryMode === 'component') {
  return `# 唯一输出要求：组件已是主交付，当前回复只输出同款分析

本次商品体检的结构化诊断结果已通过诊断组件（reportId=${sectionReportId}）流式交付，基础诊断、证据、建议和底部操作均已在组件内展示，**禁止在回复中重复输出任何基础诊断内容**。

1. 下一条 assistant 内容只把 \`<same_offer_markdown>\` 内的同款分析原样输出到主对话；无同款内容时输出一句"诊断报告已生成，请在左侧查看详情"。一键优化和定时任务只由组件 footer_actions 展示，禁止在主对话重复输出。禁止总结、改写、删减。
2. 当前回复禁止调用任何工具，包括 notice、card、show_interaction、其他 workflow 或 skill。输出后立即结束当前回复，禁止追加总结、追问或重复报告。
3. 用户下一条消息明确表达一键优化意图（包括组件按钮按商品和优化项回填的普通文本，或手动回复"进入一键优化"）时，使用本返回内的 \`<one_click_handoff_json>\` 调用一次 \`1688-item-one-click\` workflow。必须复制该标签内的原始 JSON 对象，将其 JSON.stringify 后的完整字符串直接作为 Workflow args；禁止依赖 reportId 或会话外存储，禁止包装成 query/params、空参数调用、增删任务或重复调用。无法取得完整 handoff JSON 时请用户重新发起商品诊断。
4. 用户下一条消息命中组件“导出报告”按钮回填（要求导出一个 Markdown 文件）时，不得再次调用当前 workflow、商品查询、组件、模型或其他工具。回填消息指明报告全文缓存在当前工作目录：缓存文件名为 \`.report-cache-<报告编号>.md\`（报告编号含诊断时间戳，形如 \`pd_20260731151541_lqz3\`；存在多份时取时间戳最新的一份），用 \`.report-cache-*.md\` 模式在当前工作目录直接定位即可，禁止全盘搜索；回填消息说明缓存在 skill 根目录时，才到 cli.py 所在目录（形如 \`.../skills/newton_seller/1688-product-analysis\`）下定位。定位后只允许两个工具调用——先 Read 缓存文件取得报告全文，再调用一次 Write 把读到的内容原样写入相对路径 \`商品体检报告.md\`，禁止改动、总结、删减或补充任何内容。回填消息没有提及缓存时，才回退为只调用一次 Write、完整复制本返回内 \`<export_report_markdown>\` 的 Markdown（组件降级时回退 \`<merchant_report>\`）。Newton 会根据 Write 成功结果自动渲染文件卡，严禁调用 present_files。导出必须幂等：只要上下文已出现该文件的 Write 成功结果，就视为导出完成，绝对禁止再次调用任何工具，只回复“已导出商品体检报告.md。”并立即结束。缓存文件与标签都缺失或读取失败时，不得创建空文件、不得全盘搜索文件系统或读取任何 JSON 文件、旧报告、工作区文件来重建、编造报告，只回复“报告缓存已失效，请重新发起商品体检后再导出。”。严禁调用 Bash、Edit、schedule_task、show_interaction 或处理其他 footer action，不得在对话中重复报告正文，不得生成 JSON、中间文件或第二个附件。
5. 用户下一条消息明确表达设置商品自动体检定时任务的意图（含组件按钮完整 prompt 回填）时，进入 Newton 原生定时任务设置流程（规则同现行 Step 4 第 4 条）。

<same_offer_markdown>
${sameOfferMarkdownForComponent}
</same_offer_markdown>

<one_click_handoff_json>
${JSON.stringify(oneClickHandoff, null, 2)}
</one_click_handoff_json>

<export_report_markdown>
${exportReportMarkdown}
</export_report_markdown>

（以下为内部调度信息，请勿展示给用户）

<execution_manifest>
${JSON.stringify({
  completedSteps: stepReport,
  executionMode,
  delivery: 'component',
  reportId: sectionReportId,
  queryStatus: resolveReportQueryStatus(reportCompletedPayload, stepReport),
  selectedCount: targetOffers.length,
  completed: reportCompletedPayload.completed,
  failed: reportCompletedPayload.failed,
  products: reportCompletedPayload.products,
  productAnalysisActionConfirmation: candidates.length > 0,
  actionCandidateCount: candidates.length,
  oneClickHandoffPending: candidates.length > 0,
  scheduleDeduplicationStatus: executionMode === 'automatic' ? 'skipped' : (scheduleCheck.data?.status || 'query_failed'),
  followupInteractionPending: false,
  reportDeliveryRequired: true,
  reportDeliveryState: 'component_streamed',
  componentLaunchState,
  sectionStreamState,
  enhancementStates: allReports.map(item => ({
    offerId: item.offerId,
    sameOffer: item.sameOfferStatus,
    offerDiagnosis: item.offerDiagnosisStatus,
    recommendationCodes: item.recommendationCodes,
  })),
}, null, 2)}
</execution_manifest>`
}

return `# 强制交付：以下报告尚未向用户展示

完整报告是本次商品体检不可跳过的主输出，不是总结，也不是可选步骤。只有 workflow 完成、却没有在主对话完整输出报告，仍然属于任务失败。

报告最后一个字符输出到主对话之前，严禁加载、调用、预执行或重复执行一键优化、其他 skill、workflow、show_interaction 或定时任务。不得把完成一键优化 workflow 当作完成商品体检。少执行后续工具可以接受，少输出或不输出报告绝对不允许。

<merchant_report>
${merchantReportWithFollowup}
</merchant_report>

（以下为内部交付约束，请勿展示给用户）

<response_contract>
完整报告是本次商品体检不可跳过的主输出，不是总结，也不是可选步骤。只有 workflow 完成、却没有在主对话完整输出报告，仍然属于任务失败。

报告最后一个字符输出到主对话之前，严禁加载、调用、预执行或重复执行一键优化、其他 skill、workflow、show_interaction 或定时任务。不得把完成一键优化 workflow 当作完成商品体检。少执行后续工具可以接受，少输出或不输出报告绝对不允许。

1. 下一条 assistant 内容的第一个 block 必须是普通文本 block，并把上方 \`<merchant_report>\` 内的完整 Markdown 原样输出到主对话。禁止总结、改写、删减、折叠或只提炼核心发现；不要输出标签和本段内部指令。不得给任何文字额外添加 Markdown 强调，尤其禁止把“进入一键优化”或“设置定时任务”改成带 \`**\`、\`__\`、反引号或其他包裹的形式。
2. 当前回复禁止调用任何工具，包括 notice、card、show_interaction、其他 workflow 或 skill。输出报告后立即结束当前回复，禁止追加总结、追问或重复报告。
3. 报告末尾已经列出可执行商品和行动点。只有用户下一条消息明确表达一键优化意图（包括按钮按商品和优化项回填的普通文本，或手动回复“进入一键优化”）时，才使用 \`<one_click_handoff_json>\` 调用一次 \`1688-item-one-click\` workflow。必须复制该标签内的原始 JSON 对象，将其 JSON.stringify 后的完整字符串直接作为 Workflow args；禁止把用户原话作为 query 试探调用，禁止包装成 query/params，禁止空参数调用、增删任务、重新组合或重复调用。若当前上下文无法取得完整 handoff JSON，应请用户重新发起商品诊断，不得猜测任务。逐项“执行/跳过”由一键优化自己确认。
4. 只有用户下一条消息明确表达设置商品自动体检定时任务的意图（包括手动回复“设置定时任务”或组件按钮完整 prompt 回填）时，才进入 Newton 原生定时任务设置流程：先收集执行频率和时间，再调用 \`show_interaction(type="schedule_task")\`；仅当返回 \`action="execute"\` 后调用 \`Schedule(action="create")\`。主 Agent 禁止再次调用 \`Schedule(action="list")\`。只有 enabled=true 才算已配置，enabled=false 不算已配置。任务名称建议为“1688商品自动体检”，任务 prompt 默认且完整使用“${AUTO_DIAGNOSIS_TASK_QUERY}”；不得自动修改商品。
</response_contract>

<one_click_handoff_json>
${JSON.stringify(oneClickHandoff, null, 2)}
</one_click_handoff_json>

（以下为内部调度信息，请勿展示给用户）

<execution_manifest>
${JSON.stringify({
  completedSteps: stepReport,
  executionMode,
  delivery: 'markdown',
  reportId: sectionReportId,
  queryStatus: resolveReportQueryStatus(reportCompletedPayload, stepReport),
  selectedCount: targetOffers.length,
  completed: reportCompletedPayload.completed,
  failed: reportCompletedPayload.failed,
  products: reportCompletedPayload.products,
  productAnalysisActionConfirmation: candidates.length > 0,
  actionCandidateCount: candidates.length,
  oneClickHandoffPending: candidates.length > 0,
  scheduleDeduplicationStatus: executionMode === 'automatic' ? 'skipped' : (scheduleCheck.data?.status || 'query_failed'),
  followupInteractionPending: false,
  reportDeliveryRequired: true,
  reportDeliveryState: 'pending_assistant_text',
  componentLaunchState,
  sectionStreamState,
  enhancementStates: allReports.map(item => ({
    offerId: item.offerId,
    sameOffer: item.sameOfferStatus,
    offerDiagnosis: item.offerDiagnosisStatus,
  })),
}, null, 2)}
</execution_manifest>`
