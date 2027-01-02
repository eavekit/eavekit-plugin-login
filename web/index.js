// 登录的前端：登录、重新验证、登录方式和设备、用户和邀请。只有逻辑，页面由站点写
import { definePlugin } from 'eavekit-web'
import * as browser from './passkey.js'
import { words } from './text.js'

/** 浏览器没通过时的原因，换成站点现在的语言 */
const spoken = (keys, t) => {
  const ask = what => async o => { try { return await keys[what](o) } catch (e) { if (e.code && e.status === 0) e.message = t(`key.${e.code}`); throw e } }
  return { canUse: () => keys.canUse(), get: ask('get'), create: ask('create') }
}

export const loginPlugin = ({ blocks = [] } = {}) => definePlugin({ name: 'login', protocol: '0.1', blocks })

/** 用 Vue 的站点把 reactive 传进来，s 变了页面就跟着变。keys 换成假的，就能在没有通行密钥的地方演示 */
export const createLogin = (host, { reactive = x => x, keys: given = browser } = {}) => {
  const { api } = host, keys = spoken(given, words(host))
  const s = reactive({ step: '', account: null, ways: [] }) // step 有值表示链接对了，还差验证码
  const url = what => `/admin/account/${what}`
  const load = async () => { s.account = await api.get('/admin/account') }
  const after = async job => { const got = await job; await load(); return got }
  return {
    s, load,
    async loadWays() { s.ways = (await api.get('/admin/login')).ways },
    /** 这种方式开着，这台设备也能用 */
    can: (way, ways = s.ways) => ways.includes(way) && (way !== 'passkey' || keys.canUse()),
    /** 三种登录都返回进去了没有 */
    async byLink(key) { const got = await api.post('/admin/login', { key }); s.step = got.step || ''; return got.ok },
    async byCode(code) { const got = await api.post('/admin/login/code', { step: s.step, code }); s.step = got.step || ''; return got.ok },
    async byPasskey() {
      const { id, options } = await api.post('/admin/login/passkey/start')
      await api.post('/admin/login/passkey', { id, credential: await keys.get(options) })
      return true
    },
    verifyByCode: code => api.post('/admin/verify', { code }),
    async verifyByPasskey() { const { id, options } = await api.post('/admin/verify/start'); await api.post('/admin/verify', { id, credential: await keys.get(options) }) },
    startCode: () => api.post(url('code/start')),
    /** 输错了返回新的编号，可以接着试；成了返回空 */
    async saveCode(step, code) { const got = await api.post(url('code'), { step, code }); if (got.ok) await load(); return got.ok ? '' : got.step },
    dropCode: () => after(api.post(url('code/off'))),
    startPasskey: () => api.post(url('passkeys/start')),
    savePasskey: async ({ id, options }, name) => after(api.post(url('passkeys'), { id, name, credential: await keys.create(options) })),
    renamePasskey: (id, name) => after(api.post(url('passkeys/rename'), { id, name })),
    dropPasskey: id => after(api.post(url('passkeys/remove'), { id })),
    close: id => after(api.post(url('sessions/close'), { id })),
    closeOthers: () => after(api.post(url('sessions/close-others'))),
    logout: () => api.post('/admin/logout'),
    /** 看到了“登录方式被重设过”的提示 */
    seen: () => after(api.post(url('seen')))
  }
}

/** 地址里 # 后面的链接：[哪一种, 钥匙]，没有就是空的。login 是登录链接，invite 是邀请或重设后重新登记 */
export const linkIn = (hash = location.hash) => /^#(login|invite)=([\w-]+)$/.exec(hash)?.slice(1) ?? []

/** 凭邀请链接加入。登录页见到 #invite= 就用它，先 look 给人看清楚是谁，点了再 accept */
export const createJoin = (host, key, { reactive = x => x, keys: given = browser } = {}) => {
  const { api } = host, t = words(host), keys = spoken(given, t)
  const s = reactive({ invited: null })
  let asked = null // 先要好的题。点了再要，网络慢时较早的 iPhone 会嫌离点击太久，不弹出验证
  const ask = () => {
    const now = asked = { until: Date.now() + 240_000, job: api.post('/admin/invite/start', { key }) }
    now.job.catch(() => { if (asked === now) asked = null })
    return now.job
  }
  return {
    s, canUse: () => keys.canUse(),
    /** 同一个链接，给人复制到别的浏览器打开。地址栏里的已经去掉了 */
    link: (origin = location.origin) => `${origin}/#invite=${key}`,
    /** 该换个浏览器时的提示，不用换就是空的。微信里不一定能验证，提示了也照样可以试 */
    advice(agent = navigator.userAgent) {
      return !keys.canUse() ? t('advice.none') : /MicroMessenger/i.test(agent) ? t('advice.wechat') : ''
    },
    /** { site, name, kind, until, now }，now 是这个浏览器现在登录着的人，没有就是空文字 */
    async look() { s.invited = await api.post('/admin/invite', { key }); if (keys.canUse()) ask() },
    /** 登记通行密钥，成功就登录了 */
    async accept() {
      const { id, options } = await (asked && Date.now() < asked.until ? asked.job : ask())
      const credential = await keys.create(options) // 取消了的话这道题还没用掉，再点可以接着用
      asked = null
      try { await api.post('/admin/invite/finish', { key, id, credential }) } catch (e) {
        if (e.status !== 401 && e.status !== 429) ask().catch(() => {}) // 链接已失效或次数过多，再要只会多记一次失败
        throw e
      }
    }
  }
}

/** 管理用户。要有 login:read */
export const createUsers = ({ api }, { reactive = x => x } = {}) => {
  const s = reactive({ items: [], more: false, roles: false, ready: true, text: '' })
  const get = skip => s.text.trim() ? api.post('/admin/users/find', { text: s.text.trim(), skip }) : api.get('/admin/users', { skip })
  const load = async () => { Object.assign(s, await get(0)) }
  const act = what => async (id, body) => { const got = await api.post(`/admin/users/${id}${what}`, body); await load(); return got }
  return {
    s, load,
    async next() { const got = await get(s.items.length); Object.assign(s, got, { items: [...s.items, ...got.items] }) },
    /** 返回 { id, link }，链接只有这一次看得到 */
    async add(name) { const got = await api.post('/admin/users', { name }); await load(); return got },
    rename: (id, name) => act('')(id, { name }),
    invite: act('/invite'), disable: act('/disable'), enable: act('/enable'), remove: act('/remove'), logout: act('/logout'), reset: act('/reset'),
    owner: (id, owner) => act('/owner')(id, { owner })
  }
}
