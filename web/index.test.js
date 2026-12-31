import assert from 'node:assert/strict'
import { register } from 'node:module'
import { test } from 'node:test'
import { create } from './passkey.js'

// 检查时不装 eavekit-web，给最小的替身。认不认得由框架那边拿真的再查一遍
const stub = 'data:text/javascript,' + encodeURIComponent('export const definePlugin = x => x')
register('data:text/javascript,' + encodeURIComponent(`export const resolve = (name, at, next) => name === 'eavekit-web' ? { url: ${JSON.stringify(stub)}, shortCircuit: true } : next(name, at)`))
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
