// 现成的“登录与设备”页，在后台安装时由插件管理加载。还没登录时的登录页由站点出，照 index.js 写
import { h, reactive } from 'vue'
import { createLogin, loginPlugin } from './index.js'
import { ago, inZone, page } from './parts.js'

export const createPage = (host, { keys, away = () => location.reload() } = {}) => {
  inZone(host)
  const login = createLogin(host, { reactive, ...keys && { keys } }), { s: l } = login
  const only = text => l.account.passkeys.length + l.account.code === 1 ? '删除后只能通过服务器生成的登录链接登录' : text
  const addKey = k => async () => {
    k.s.key ||= await login.startPasskey()
    const once = k.s.key // 编号只能用一次，没成功就重新要一个
    k.s.key = null
    await login.savePasskey(once, k.s.name.trim())
    Object.assign(k.s, { name: '', adding: '' })
    k.say('通行密钥已添加')
  }
  const saveCode = k => async () => {
    k.s.step = await login.saveCode(k.s.step, k.s.code)
    k.s.code = ''
    if (k.s.step) throw new Error('验证码错误，请等待下一个验证码后重试')
    Object.assign(k.s, { adding: '', setup: null })
    k.say('已启用动态验证码')
  }
  const enter = (k, go) => e => { e.preventDefault(); k.run(go) }
  const rename = (k, x) => async () => { await login.renamePasskey(x.id, k.s.name.trim()); Object.assign(k.s, { naming: '', name: '' }); k.say('已重命名') }
  const nameBox = (k, more = {}) => h('input', { maxlength: 40, 'aria-label': '名称', value: k.s.name, onInput: e => { k.s.name = e.target.value }, ...more })
  const stop = k => k.button('取消', () => Object.assign(k.s, { adding: '', naming: '', setup: null, name: '', code: '' }))

  const keyForm = k => h('form', { onSubmit: enter(k, addKey(k)) }, [
    h('p', '点击“继续”后，按设备提示验证指纹、面容或锁屏密码。指纹和面容数据只保存在设备上，不会上传。'),
    k.field('名称', { maxlength: 40, placeholder: '留空则使用设备名称', value: k.s.name, onInput: e => { k.s.name = e.target.value } }),
    h('div', { class: 'acts' }, [h('button', { class: 'main', disabled: k.s.busy }, '继续'), stop(k)])
  ])
  const codeForm = k => h('form', { onSubmit: enter(k, saveCode(k)) }, [
    h('p', '用手机上的验证器扫描二维码，然后输入显示的 6 位验证码。'),
    h('img', { src: k.s.setup.picture, alt: '验证器二维码' }),
    h('p', [h('a', { href: k.s.setup.link }, '正在使用这台手机？直接打开验证器'), '，或手动输入密钥 ', h('code', k.s.setup.secret.replace(/(.{4})/g, '$1 ').trim())]),
    k.field('6 位验证码', { inputmode: 'numeric', autocomplete: 'one-time-code', maxlength: 6, value: k.s.code, onInput: e => { k.s.code = e.target.value.replace(/\D/g, '') } }),
    h('div', { class: 'acts' }, [h('button', { class: 'main', disabled: k.s.busy || k.s.code.length < 6 }, '启用'), stop(k)])
  ])
  const device = (k, d) => k.row(d.id, d.device, d.here ? '当前设备' : `上次使用：${ago(d.seen)}`, d.here
    ? k.act('退出登录', async () => { await login.logout(); away() }) : k.act('退出此设备', async () => { await login.close(d.id); k.say(`${d.device} 已退出登录`) }))
  return page('login', '登录与设备', {
    state: { adding: '', naming: '', name: '', code: '', step: '', setup: null, key: null }, load: () => login.load(),
    view: k => {
      const { passkeys, code, ways, sessions } = l.account, { s } = k
      return [
        h('h3', '登录方式'),
        !passkeys.length && !code && k.none('当前只能通过服务器生成的登录链接登录。添加通行密钥后，可用指纹或面容登录'),
        h('ul', [
          ...passkeys.map(x => s.naming === x.id
            ? h('li', { key: x.id }, h('form', { class: 'acts', onSubmit: enter(k, rename(k, x)) }, [nameBox(k), h('button', { class: 'main', disabled: s.busy || !s.name.trim() }, '保存'), stop(k)]))
            : k.row(x.id, x.name, `通行密钥，上次使用：${ago(x.used)}`, [k.button('重命名', () => Object.assign(s, { naming: x.id, name: x.name })), k.sure(x.id, '删除', only('删除后，这台设备需要用其他方式登录'), '删除', async () => { await login.dropPasskey(x.id); k.say('已删除通行密钥') })])),
          ways.includes('code') && k.row('code', '动态验证码', code ? '已启用，使用登录链接时需要输入' : '手机验证器上每 30 秒更新一次的 6 位数', code
            ? k.sure('code', '停用', only('以后使用登录链接时不再需要验证码'), '停用', async () => { await login.dropCode(); k.say('已停用动态验证码') })
            : k.act('启用', async () => { const got = await login.startCode(); Object.assign(s, { setup: got, step: got.id, adding: 'code', code: '' }) }))
        ]),
        s.adding === 'code' && s.setup && codeForm(k),
        s.adding === 'key' ? keyForm(k) : login.can('passkey', ways) && k.main('添加通行密钥', async () => { s.key = await login.startPasskey(); Object.assign(s, { adding: 'key', name: '' }) }),
        h('h3', '已登录设备'),
        h('ul', sessions.map(d => device(k, d))),
        sessions.length > 2 && k.sure('others', '退出所有其他设备', '其他设备将立即退出登录', '退出', async () => { const { count } = await login.closeOthers(); k.say(`其他 ${count} 台设备已退出登录`) })
      ]
    }
  })
}

export default host => loginPlugin({ blocks: [{ id: 'all', path: '/account', title: '登录与设备', component: createPage(host), fits: ['page'] }] })
