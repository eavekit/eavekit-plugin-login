import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { readdirSync } from 'node:fs'
import { register } from 'node:module'
import { test } from 'node:test'
import { create } from './passkey.js'

// 检查时不装 eavekit-web，给最小的替身。认不认得由框架那边拿真的再查一遍
const stub = 'data:text/javascript,' + encodeURIComponent('export const definePlugin = x => x')
// 取文字的那份用 vendor 里真的
const vendor = new URL('../vendor/', import.meta.url), file = readdirSync(vendor).filter(x => x.startsWith('eavekit-web-')).sort().at(-1)
const i18n = 'data:text/javascript,' + encodeURIComponent(execFileSync('tar', ['-xzOf', file, 'package/i18n.js'], { cwd: vendor, encoding: 'utf8' }))
const ours = JSON.stringify({ 'eavekit-web': stub, 'eavekit-web/i18n.js': i18n })
register('data:text/javascript,' + encodeURIComponent(`const fake = ${ours}; export const resolve = (name, at, next) => fake[name] ? { url: fake[name], shortCircuit: true } : next(name, at)`))
const { createJoin, createLogin, createUsers, linkIn, loginPlugin } = await import('./index.js')

const fake = answers => {
  const asked = []
  const give = kind => async (path, body) => { asked.push(body === undefined ? `${kind} ${path}` : [`${kind} ${path}`, body]); return answers[path]?.shift?.() ?? {} }
  return { asked, api: { get: give('GET'), post: give('POST') } }
}
const keys = { canUse: () => false, get: async o => `签了${o}`, create: async o => `做了${o}` }

test('报名字、版本和菜单', () => {
  assert.deepEqual(loginPlugin(), { name: 'login', protocol: '0.1', blocks: [] })
})

test('链接对了还要验证码，输错换新的编号', async () => {
  const { api, asked } = fake({ '/admin/login': [{ ok: false, step: 'a' }], '/admin/login/code': [{ ok: false, step: 'b' }, { ok: true }] })
  const login = createLogin({ api }, { keys })
  assert.equal(await login.byLink('k'), false)
  assert.equal(await login.byCode('000000'), false)
  assert.equal(await login.byCode('123456'), true)
  assert.deepEqual(asked.map(x => x[1].step), [undefined, 'a', 'b'])
  assert.equal(login.s.step, '')
})

test('通行密钥要这台设备也能用', async () => {
  const { api, asked } = fake({ '/admin/login': [{ ways: ['passkey', 'link'] }], '/admin/login/passkey/start': [{ id: 1, options: '题' }] })
  const login = createLogin({ api }, { keys })
  await login.loadWays()
  assert.deepEqual([login.can('passkey'), login.can('link'), login.can('code')], [false, true, false])
  await login.byPasskey()
  assert.deepEqual(asked.at(-1), ['POST /admin/login/passkey', { id: 1, credential: '签了题' }])
})

test('改了登录方式就重新取一遍', async () => {
  const { api, asked } = fake({ '/admin/account': [{ sessions: [0] }, { sessions: [1] }] })
  const login = createLogin({ api }, { keys })
  await login.renamePasskey('k', '新手机')
  assert.deepEqual(asked.splice(0), [['POST /admin/account/passkeys/rename', { id: 'k', name: '新手机' }], 'GET /admin/account'])
  await login.close('x')
  assert.deepEqual(asked, [['POST /admin/account/sessions/close', { id: 'x' }], 'GET /admin/account'])
  assert.deepEqual(login.s.account, { sessions: [1] })
})

test('字节和文字来回换，出错说人话', async () => {
  let got
  const use = make => Object.defineProperty(globalThis, 'navigator', { configurable: true, value: { credentials: { create: make } } })
  use(async o => { got = o.publicKey; return { id: '_-8', rawId: new Uint8Array([255, 239]), type: 'public-key', response: { clientDataJSON: new Uint8Array([1]), attestationObject: new Uint8Array([2]) } } })
  const out = await create({ challenge: '_-8', user: { id: 'AQ' }, excludeCredentials: [{ id: 'Ag' }] })
  assert.deepEqual([[...got.challenge], [...got.user.id], [...got.excludeCredentials[0].id], out.rawId], [[255, 239], [1], [2], '_-8'])
  use(async () => { throw Object.assign(new Error('x'), { name: 'NotAllowedError' }) })
  await assert.rejects(create({ challenge: '', user: { id: '' } }), { message: '验证未完成，请重试' })
})

test('邀请先看清楚是谁，点了才登记', async () => {
  assert.deepEqual([linkIn('#invite=a_-9'), linkIn('#login=x'), linkIn('#invite='), linkIn('#x=1'), linkIn('')], [['invite', 'a_-9'], ['login', 'x'], [], [], []])
  const { api, asked } = fake({ '/admin/invite': [{ name: '李四' }], '/admin/invite/start': [{ id: 7, options: '题' }] })
  const join = createJoin({ api }, 'k', { keys })
  await join.look()
  assert.equal(join.s.invited.name, '李四')
  assert.equal(asked.length, 1)
  await join.accept()
  assert.deepEqual(asked.at(-1), ['POST /admin/invite/finish', { key: 'k', id: 7, credential: '做了题' }])
})

test('邀请页打开时就先要好题，点了马上弹出验证', async () => {
  const start = '/admin/invite/start', { api, asked } = fake({ [start]: [{ id: 1, options: 'A' }, { id: 2, options: 'B' }, { id: 3, options: 'C' }] })
  let cancel = true
  const join = createJoin({ api }, 'k', { keys: { canUse: () => true, create: async o => { if (cancel) throw new Error('取消'); return `做了${o}` } } })
  const times = () => asked.filter(x => x[0] === `POST ${start}`).length
  await join.look()
  assert.equal(times(), 1)
  await assert.rejects(join.accept(), /取消/)
  cancel = false
  await join.accept()
  assert.equal(times(), 1) // 取消过，题还没用掉
  assert.deepEqual(asked.at(-1), ['POST /admin/invite/finish', { key: 'k', id: 1, credential: '做了A' }])
  await join.look()
  const now = Date.now
  Date.now = () => now() + 250_000 // 放太久就换一道
  try { await join.accept() } finally { Date.now = now }
  assert.equal(asked.at(-1)[1].id, 3)
})

test('先要题没要到，点的时候再要；交上去没成，也换一道', async () => {
  let n = 0, refuse = true
  const sent = []
  const api = { post: async (path, body) => {
    if (path.endsWith('/start')) { if (!n++) throw new Error('断网'); return { id: n, options: n } }
    if (path.endsWith('/finish')) { sent.push(body.id); if (refuse) { refuse = false; throw new Error('没成') } }
    return {}
  } }
  const join = createJoin({ api }, 'k', { keys: { canUse: () => true, create: async o => o } })
  await join.look() // 看得到是谁，不因为题没要到就打不开
  await new Promise(ok => setTimeout(ok))
  await assert.rejects(join.accept(), /没成/)
  await join.accept()
  assert.deepEqual(sent, [2, 3])
})

test('交上去才知道链接已失效或次数过多，不再要题', async () => {
  for (const status of [401, 429]) {
    const asked = []
    const api = { post: async path => { asked.push(path); if (path.endsWith('/finish')) throw Object.assign(new Error('没成'), { status }); return { id: 1, options: 1 } } }
    const join = createJoin({ api }, 'k', { keys: { canUse: () => true, create: async o => o } })
    await join.look()
    await assert.rejects(join.accept(), { status })
    assert.deepEqual(asked, ['/admin/invite', '/admin/invite/start', '/admin/invite/finish'])
  }
})

test('不支持的浏览器和微信里，提示换个浏览器', () => {
  const at = can => createJoin({ api: {} }, 'k', { keys: { canUse: () => can } })
  assert.match(at(false).advice('Safari'), /^当前浏览器不支持通行密钥。请复制链接，在手机自带的浏览器/)
  assert.match(at(true).advice('iPhone MicroMessenger/8.0'), /^正在微信中打开。如无法验证/)
  assert.equal(at(true).advice('iPhone Safari'), '')
  assert.equal(at(true).link('https://a.example.com'), 'https://a.example.com/#invite=k')
})

test('用户：接着加载不重来，搜索不放在网址里，改了就重新取', async () => {
  const { api, asked } = fake({ '/admin/users': [{ items: [1], more: true }, { items: [2], more: false }, { id: 3, link: 'L' }], '/admin/users/find': [{ items: [9], more: false }, { items: [], more: false }] })
  const users = createUsers({ api })
  await users.load()
  await users.next()
  assert.deepEqual([users.s.items, users.s.more], [[1, 2], false])
  assert.equal((await users.add('王五')).link, 'L')
  users.s.text = ' 李 '
  await users.load()
  assert.deepEqual([asked.at(-1), users.s.items], [['POST /admin/users/find', { text: '李', skip: 0 }], [9]])
  await users.disable(2)
  assert.deepEqual(asked.slice(-2).map(x => [x].flat()[0]), ['POST /admin/users/2/disable', 'POST /admin/users/find'])
})
