// Optional feedback from a local test supervisor. The browser still uses the
// normal sign-in form, including password verification and its memory cost.
const fs = require('node:fs')
module.exports = async function waitForRoom(page, mb = 255) {
  const file = process.env.JUNRU_QA_CAPACITY
  if (!file) return
  const deadline = Date.now() + 57000
  while (Date.now() < deadline) {
    try {
      if (Number(fs.readFileSync(file, 'utf8')) >= mb) return
    } catch (error) {
      if (error.code !== 'ENOENT' && error.code !== 'EBUSY') throw error
    }
    await page.waitForTimeout(220)
  }
}
