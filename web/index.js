// 登录的前端：登录、重新验证、登录方式和设备。只有逻辑，页面由站点写
import { definePlugin } from 'eavekit-web'
import * as browser from './passkey.js'

export const loginPlugin = ({ blocks = [] } = {}) => definePlugin({ name: 'login', protocol: '0.1', blocks })

/** 用 Vue 的站点把 reactive 传进来，s 变了页面就跟着变。keys 换成假的，就能在没有通行密钥的地方演示 */
export const createLogin = ({ api }, { reactive = x => x, keys = browser } = {}) => {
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
    logout: () => api.post('/admin/logout')
  }
}
