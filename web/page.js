// 现成的“登录方式和设备”页，在后台安装时由插件管理加载。还没登录时的登录页由站点出，照 index.js 写
import { h, reactive } from 'vue'
import { definePlugin } from 'eavekit-web'
import { createLogin, loginPlugin } from './index.js'
import { ago, page } from './parts.js'

export const createPage = (host, { keys, away = () => location.reload() } = {}) => {
  const login = createLogin(host, { reactive, ...keys && { keys } }), { s: l } = login
  const only = text => l.account.passkeys.length + l.account.code === 1 ? '删掉后只能用服务器上的链接登录' : text
  const addKey = k => async () => {
    k.s.key ||= await login.startPasskey()
    const once = k.s.key // 编号只能用一次，没成功就重新要一个
    k.s.key = null
    await login.savePasskey(once, k.s.name.trim())
    Object.assign(k.s, { name: '', adding: '' })
    k.say('通行密钥加好了')
  }
  const saveCode = k => async () => {
    k.s.step = await login.saveCode(k.s.step, k.s.code)
    k.s.code = ''
    if (k.s.step) throw new Error('验证码不对，等下一个再试')
    Object.assign(k.s, { adding: '', setup: null })
    k.say('动态验证码启用了')
  }
  const enter = (k, go) => e => { e.preventDefault(); k.run(go) }
  const rename = (k, x) => async () => { await login.renamePasskey(x.id, k.s.name.trim()); Object.assign(k.s, { naming: '', name: '' }); k.say('改好了') }
  const nameBox = (k, more = {}) => h('input', { maxlength: 40, 'aria-label': '名字', value: k.s.name, onInput: e => { k.s.name = e.target.value }, ...more })
  const stop = k => k.button('取消', () => Object.assign(k.s, { adding: '', naming: '', setup: null, name: '', code: '' }))

  const keyForm = k => h('form', { onSubmit: enter(k, addKey(k)) }, [
    h('p', '点继续后，按设备的提示验指纹、面容或锁屏密码。指纹和面容只留在设备里，不会传过来。'),
    k.field('起个名字', { maxlength: 40, placeholder: '不填就用设备名', value: k.s.name, onInput: e => { k.s.name = e.target.value } }),
    h('div', { class: 'acts' }, [h('button', { class: 'main', disabled: k.s.busy }, '继续'), stop(k)])
  ])
  const codeForm = k => h('form', { onSubmit: enter(k, saveCode(k)) }, [
    h('p', '用手机上的验证器扫这个码，再把它显示的 6 位数填回来。'),
    h('img', { src: k.s.setup.picture, alt: '给验证器扫的二维码' }),
    h('p', [h('a', { href: k.s.setup.link }, '就在这台手机上，直接打开验证器'), '，或者手动输入 ', h('code', k.s.setup.secret.replace(/(.{4})/g, '$1 ').trim())]),
    k.field('6 位验证码', { inputmode: 'numeric', autocomplete: 'one-time-code', maxlength: 6, value: k.s.code, onInput: e => { k.s.code = e.target.value.replace(/\D/g, '') } }),
    h('div', { class: 'acts' }, [h('button', { class: 'main', disabled: k.s.busy || k.s.code.length < 6 }, '启用'), stop(k)])
  ])
  const device = (k, d) => k.row(d.id, d.device, d.here ? '就是这台' : `${ago(d.seen)}用过`, d.here
    ? k.act('退出登录', async () => { await login.logout(); away() }) : k.act('让它退出', async () => { await login.close(d.id); k.say(`${d.device} 退出了`) }))
  return page('login', '登录方式和设备', {
    state: { adding: '', naming: '', name: '', code: '', step: '', setup: null, key: null }, load: () => login.load(),
    view: k => {
      const { passkeys, code, ways, sessions } = l.account, { s } = k
      return [
        h('h3', '登录方式'),
        !passkeys.length && !code && k.none('现在只能用服务器上的链接登录。加一个通行密钥，以后验指纹或面容就能进'),
        h('ul', [
          ...passkeys.map(x => s.naming === x.id
            ? h('li', { key: x.id }, h('form', { class: 'acts', onSubmit: enter(k, rename(k, x)) }, [nameBox(k), h('button', { class: 'main', disabled: s.busy || !s.name.trim() }, '改好了'), stop(k)]))
            : k.row(x.id, x.name, `通行密钥，${ago(x.used)}用过`, [k.button('改名', () => Object.assign(s, { naming: x.id, name: x.name })), k.sure(x.id, '删除', only('这台设备以后要换别的方式登录'), '删除', async () => { await login.dropPasskey(x.id); k.say('通行密钥删掉了') })])),
          ways.includes('code') && k.row('code', '动态验证码', code ? '启用了，用链接登录时还要输它' : '手机验证器上每 30 秒换一次的 6 位数', code
            ? k.sure('code', '停用', only('以后用链接登录时不再问验证码'), '停用', async () => { await login.dropCode(); k.say('动态验证码停用了') })
            : k.act('启用', async () => { const got = await login.startCode(); Object.assign(s, { setup: got, step: got.id, adding: 'code', code: '' }) }))
        ]),
        s.adding === 'code' && s.setup && codeForm(k),
        s.adding === 'key' ? keyForm(k) : login.can('passkey', ways) && k.main('加通行密钥', async () => { s.key = await login.startPasskey(); Object.assign(s, { adding: 'key', name: '' }) }),
        h('h3', '登录的设备'),
        h('ul', sessions.map(d => device(k, d))),
        sessions.length > 2 && k.act('其他设备全部退出', async () => { const { count } = await login.closeOthers(); k.say(`其他 ${count} 台设备退出了`) })
      ]
    }
  })
}

export default host => definePlugin(loginPlugin({ menus: [{ path: '/account', title: '登录方式和设备', component: createPage(host) }] }))
