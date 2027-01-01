// 现成的“登录与设备”页，在后台安装时由插件管理加载；有多个用户的站点多一个“用户”标签。还没登录时的登录页由站点出，照 index.js 写，接受邀请那一步可以直接用 createJoinPage
import { h, reactive } from 'vue'
import { createJoin, createLogin, createUsers, loginPlugin } from './index.js'
import { ago, hint, inZone, page, stamp } from './parts.js'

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
  const users = usersPart(host)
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
    state: { tab: 'mine', adding: '', naming: '', name: '', code: '', step: '', setup: null, key: null, ...users.state },
    load: async k => { await login.load(); if (k.s.tab === 'users') await users.load() },
    view: k => {
      const { passkeys, code, ways, sessions, reset } = l.account, { s } = k
      const tabs = l.account.users && k.tabs(s.tab, [['mine', '我的登录'], ['users', '用户']], tab => { k.say(''); if (tab === 'mine') s.tab = tab; else k.run(async () => { await users.load(); s.tab = tab }) })
      if (l.account.users && s.tab === 'users') return [tabs, ...users.view(k)]
      return [
        tabs,
        reset && h('div', { class: 'note' }, [h('p', `你的登录方式于 ${stamp(reset.at)} 由${reset.by}重设。如非本人要求，请联系站长。`), k.act('我已知晓', () => login.seen())]),
        h('h3', '登录方式'),
        !passkeys.length && !code && k.none('当前只能通过服务器生成的登录链接登录。添加通行密钥后，可用指纹或面容登录'),
        h('ul', [
          ...passkeys.map(x => s.naming === x.id
            ? h('li', { key: x.id }, h('form', { class: 'acts', onSubmit: enter(k, rename(k, x)) }, [nameBox(k), h('button', { class: 'main', disabled: s.busy || !s.name.trim() }, '保存'), stop(k)]))
            : k.row(x.id, x.name, `通行密钥，上次使用：${ago(x.used)}`, [k.button('重命名', () => Object.assign(s, { naming: x.id, name: x.name })), !(l.account.keep && passkeys.length === 1) && k.sure(x.id, '删除', only('删除后，这台设备需要用其他方式登录'), '删除', async () => { await login.dropPasskey(x.id); k.say('已删除通行密钥') })])),
          ways.includes('code') && k.row('code', '动态验证码', code ? '已启用，使用登录链接时需要输入' : '手机验证器上每 30 秒更新一次的 6 位数', code
            ? k.sure('code', '停用', only('以后使用登录链接时不再需要验证码'), '停用', async () => { await login.dropCode(); k.say('已停用动态验证码') })
            : k.act('启用', async () => { const got = await login.startCode(); Object.assign(s, { setup: got, step: got.id, adding: 'code', code: '' }) }))
        ]),
        passkeys.length === 1 && hint('建议再添加一个通行密钥，设备丢失时仍可登录'),
        s.adding === 'code' && s.setup && codeForm(k),
        s.adding === 'key' ? keyForm(k) : login.can('passkey', ways) && k.main('添加通行密钥', async () => { s.key = await login.startPasskey(); Object.assign(s, { adding: 'key', name: '' }) }),
        h('h3', '已登录设备'),
        h('ul', sessions.map(d => device(k, d))),
        sessions.length > 2 && k.sure('others', '退出所有其他设备', '其他设备将立即退出登录', '退出', async () => { const { count } = await login.closeOthers(); k.say(`其他 ${count} 台设备已退出登录`) })
      ]
    }
  })
}

const STATES = { waiting: '等待加入', off: '已停用' }

/** “用户”标签 */
const usersPart = host => {
  const users = createUsers(host, { reactive }), { s: u } = users
  const say = (k, text) => { Object.assign(k.s, { open: 0, link: null }); k.say(text) }
  const act = (k, x, what, text) => async () => { const got = await users[what](x.id); say(k, typeof text === 'function' ? text(got) : text) }
  const show = (k, name, got, hours, why) => { say(k, ''); Object.assign(k.s, { newName: '', adding: '', link: { name, url: got.link, hours, why, copied: false } }) }
  const copy = k => async () => {
    try { await navigator.clipboard.writeText(k.s.link.url) } catch { throw new Error('无法自动复制，请手动选择链接复制') }
    k.s.link.copied = true
  }
  const linkBox = k => h('div', { class: 'note', role: 'group', 'aria-label': `${k.s.link.name}的${k.s.link.why}` }, [
    h('b', `${k.s.link.name}的${k.s.link.why}`),
    h('p', h('code', k.s.link.url)),
    h('p', `${k.s.link.hours} 小时内有效，仅可使用一次。获得链接的人即可登录此账号，请直接发给本人。关闭后无法再次查看。`),
    h('div', { class: 'acts' }, [k.main(k.s.link.copied ? '已复制' : '复制链接', copy(k)), k.button('关闭', () => { k.s.link = null })])
  ])
  const submit = (k, go) => e => { e.preventDefault(); k.run(go) }
  const addForm = k => h('form', { onSubmit: submit(k, async () => { const name = k.s.newName.trim(); show(k, name, await users.add(name), 24, '邀请链接') }) }, [
    k.field('名称', { maxlength: 40, value: k.s.newName, onInput: e => { k.s.newName = e.target.value } }),
    h('div', { class: 'acts' }, [h('button', { class: 'main', disabled: k.s.busy || !k.s.newName.trim() }, '添加'), k.button('取消', () => Object.assign(k.s, { adding: '', newName: '' }))])
  ])
  const notes = x => [
    [x.owner && '站长', STATES[x.state], x.me && '当前用户'].filter(Boolean).join(' · '),
    x.state === 'waiting' ? (x.link ? `邀请于 ${stamp(x.link)} 失效` : '邀请已失效')
      : x.state === 'on' && (x.devices ? `${x.devices} 台设备 · 上次使用：${ago(x.seen)}` : x.link ? `等待重新登记，链接于 ${stamp(x.link)} 失效` : '没有已登录的设备')
  ]
  const buttons = (k, x) => !x.can ? []
    : x.state === 'waiting' ? [k.act('重新邀请', async () => show(k, x.name, await users.invite(x.id), 24, '邀请链接')),
        k.sure(`cancel${x.id}`, '撤销邀请', `${x.name}将无法加入`, '撤销', act(k, x, 'remove', '已撤销邀请'))]
      : x.state === 'off' ? [k.act('启用', act(k, x, 'enable', `已启用 ${x.name}`)),
          k.sure(`remove${x.id}`, '删除', `将删除${x.name}的名称、登录方式和角色，无法恢复`, '删除', act(k, x, 'remove', '已删除用户'))]
        : [k.button(k.s.open === x.id ? '收起' : '管理', () => Object.assign(k.s, { open: k.s.open === x.id ? 0 : x.id, newName: x.name }), { 'aria-expanded': k.s.open === x.id })]
  const more = (k, x) => h('li', { key: `more${x.id}`, class: 'more' }, [
    h('form', { class: 'acts', onSubmit: submit(k, async () => { await users.rename(x.id, k.s.newName.trim()); say(k, '已保存') }) }, [
      h('input', { maxlength: 40, 'aria-label': '名称', value: k.s.newName, onInput: e => { k.s.newName = e.target.value } }),
      h('button', { disabled: k.s.busy || !k.s.newName.trim() || k.s.newName.trim() === x.name }, '保存')]),
    h('div', { class: 'acts' }, [
      !u.roles && (x.owner
        ? k.sure('owner', '取消站长', `${x.name}将失去全部权限`, '取消站长', async () => { await users.owner(x.id, false); say(k, `已取消 ${x.name} 的站长`) })
        : k.sure('owner', '设为站长', '将授予全部权限，包括更改设置和管理用户', '设为站长', async () => { await users.owner(x.id, true); say(k, `已将 ${x.name} 设为站长`) })),
      x.devices > 0 && k.sure('out', '退出全部设备', `${x.name}的 ${x.devices} 台设备将立即退出登录`, '退出', act(k, x, 'logout', got => `${got.count} 台设备已退出登录`)),
      !x.owner && k.sure('reset', '重设登录方式', `将清除${x.name}的全部通行密钥、验证码和设备，无法恢复。请先通过电话或当面确认是本人提出，此操作会通知站长`, '重设登录方式',
        async () => show(k, x.name, await users.reset(x.id), 1, '重新登记链接')),
      k.sure('off', '停用', `${x.name}将立即退出全部设备，无法登录`, '停用', act(k, x, 'disable', `已停用 ${x.name}`))]),
    x.owner && hint('站长的登录方式只能在服务器上重设')
  ])
  let timer
  return {
    state: { open: 0, link: null, newName: '' }, load: users.load,
    view: k => [
      !u.ready && k.none('站点尚未支持多个用户，无法添加。请先按说明更改站点'),
      h('div', { class: 'acts tools' }, [
        h('input', { type: 'search', placeholder: '搜索名称', 'aria-label': '搜索名称', maxlength: 100, value: u.text, onInput: e => { u.text = e.target.value; clearTimeout(timer); timer = setTimeout(() => k.soon(users.load), 250) } }),
        u.ready && k.s.adding !== 'user' && k.button('添加用户', () => Object.assign(k.s, { adding: 'user', newName: '', open: 0, link: null }), { class: 'main' })]),
      k.s.adding === 'user' && addForm(k),
      k.s.link && linkBox(k),
      u.items.length ? h('ul', u.items.flatMap(x => [k.row(x.id, x.name, notes(x), buttons(k, x)), k.s.open === x.id && x.can && x.state === 'on' && more(k, x)])) : k.none('未找到匹配的用户'),
      u.more && k.act('加载更多', () => users.next()),
      hint(u.roles ? '角色和权限在“权限”中分配' : '成员没有任何权限，只能管理自己的登录方式。如需分配权限，请安装权限插件')
    ]
  }
}

/** 接受邀请的页面，给站点的登录页用：地址里是 #invite= 时显示它。done 是登录成功以后做什么 */
export const createJoinPage = (host, key, { keys, done = () => location.replace('/') } = {}) => {
  const join = createJoin(host, key, { reactive, ...keys && { keys } })
  return page('login', '接受邀请', {
    state: { gone: '', copied: false, shown: false },
    // 链接失效时重试也没用，只留一句话
    load: async k => { try { await join.look() } catch (e) { if (!(e.status >= 400 && e.status < 500 && e.status !== 429)) throw e; k.s.gone = e.message } },
    view: k => {
      if (k.s.gone) return h('p', { class: 'wrong' }, k.s.gone)
      const { site, name, kind, now } = join.s.invited, again = kind === 'reset', advice = join.advice()
      const copy = async () => { try { await navigator.clipboard.writeText(join.link()); k.s.copied = true } catch { k.s.shown = true; throw new Error('无法自动复制，请手动选择链接复制') } }
      return [
        h('p', again ? `为“${name}”重新登记登录方式，登录“${site}”。` : `你将以“${name}”的身份加入“${site}”。`),
        now && h('p', { class: 'bad' }, `当前以“${now}”登录，继续将切换用户。`),
        advice && h('div', { class: 'note' }, [h('p', advice), k.s.shown && h('p', h('code', join.link())), k.act(k.s.copied ? '已复制' : '复制链接', copy)]),
        join.canUse() && [
          h('p', `点击“${again ? '继续' : '接受邀请'}”后，按设备提示验证指纹、面容或锁屏密码。指纹和面容数据只保存在设备上，不会上传。`),
          k.main(again ? '继续' : '接受邀请', async () => {
            try { await join.accept() } catch (e) { if (e.status !== 401) throw e; k.s.gone = e.message; return } // 打开以后链接才失效
            done()
          })]
      ]
    }
  })
}

export default host => loginPlugin({ blocks: [{ id: 'all', path: '/account', title: '登录与设备', component: createPage(host), fits: ['page'] }] })
