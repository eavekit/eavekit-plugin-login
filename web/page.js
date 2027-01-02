// 现成的“登录与设备”页，在后台安装时由插件管理加载；有多个用户的站点多一个“用户”标签。还没登录时的登录页由站点出，照 index.js 写，接受邀请那一步可以直接用 createJoinPage
import { h, reactive } from 'vue'
import { createJoin, createLogin, createUsers, loginPlugin } from './index.js'
import { ago, hint, inZone, page, stamp, t } from './parts.js'
import { words } from './text.js'

export const createPage = (host, { keys, away = () => location.reload() } = {}) => {
  inZone(host)
  const login = createLogin(host, { reactive, ...keys && { keys } }), { s: l } = login
  const only = text => l.account.passkeys.length + l.account.code === 1 ? t('only.link') : text
  const addKey = k => async () => {
    k.s.key ||= await login.startPasskey()
    const once = k.s.key // 编号只能用一次，没成功就重新要一个
    k.s.key = null
    await login.savePasskey(once, k.s.name.trim())
    Object.assign(k.s, { name: '', adding: '' })
    k.say(t('key.added'))
  }
  const saveCode = k => async () => {
    k.s.step = await login.saveCode(k.s.step, k.s.code)
    k.s.code = ''
    if (k.s.step) throw new Error(t('bad.code'))
    Object.assign(k.s, { adding: '', setup: null })
    k.say(t('code.on'))
  }
  const users = usersPart(host)
  const enter = (k, go) => e => { e.preventDefault(); k.run(go) }
  const rename = (k, x) => async () => { await login.renamePasskey(x.id, k.s.name.trim()); Object.assign(k.s, { naming: '', name: '' }); k.say(t('renamed')) }
  const nameBox = (k, more = {}) => h('input', { maxlength: 40, 'aria-label': t('name'), value: k.s.name, onInput: e => { k.s.name = e.target.value }, ...more })
  const stop = k => k.button(t('cancel'), () => Object.assign(k.s, { adding: '', naming: '', setup: null, name: '', code: '' }))

  const keyForm = k => h('form', { onSubmit: enter(k, addKey(k)) }, [
    h('p', t('key.how', { go: t('go') })),
    k.field(t('name'), { maxlength: 40, placeholder: t('name.fill'), value: k.s.name, onInput: e => { k.s.name = e.target.value } }),
    h('div', { class: 'acts' }, [h('button', { class: 'main', disabled: k.s.busy }, t('go')), stop(k)])
  ])
  const codeForm = k => h('form', { onSubmit: enter(k, saveCode(k)) }, [
    h('p', t('code.scan')),
    h('img', { src: k.s.setup.picture, alt: t('code.picture') }),
    h('p', [h('a', { href: k.s.setup.link }, t('code.here')), t('code.hand'), h('code', k.s.setup.secret.replace(/(.{4})/g, '$1 ').trim())]),
    k.field(t('code.six'), { inputmode: 'numeric', autocomplete: 'one-time-code', maxlength: 6, value: k.s.code, onInput: e => { k.s.code = e.target.value.replace(/\D/g, '') } }),
    h('div', { class: 'acts' }, [h('button', { class: 'main', disabled: k.s.busy || k.s.code.length < 6 }, t('enable')), stop(k)])
  ])
  const device = (k, d) => k.row(d.id, d.device, d.here ? t('here') : t('seen', { ago: ago(d.seen) }), d.here
    ? k.act(t('sign.out'), async () => { await login.logout(); away() }) : k.act(t('sign.out.it'), async () => { await login.close(d.id); k.say(t('signed.out', { name: d.device })) }))
  return page('login', () => t('page.title'), {
    state: { tab: 'mine', adding: '', naming: '', name: '', code: '', step: '', setup: null, key: null, ...users.state },
    load: async k => { await login.load(); if (k.s.tab === 'users') await users.load() },
    view: k => {
      const { passkeys, code, ways, sessions, reset } = l.account, { s } = k
      const tabs = l.account.users && k.tabs(s.tab, [['mine', t('tab.mine')], ['users', t('tab.users')]], tab => { k.say(''); if (tab === 'mine') s.tab = tab; else k.run(async () => { await users.load(); s.tab = tab }) })
      if (l.account.users && s.tab === 'users') return [tabs, ...users.view(k)]
      return [
        tabs,
        reset && h('div', { class: 'note' }, [h('p', t('was.reset', { at: stamp(reset.at), by: reset.by })), k.act(t('know'), () => login.seen())]),
        h('h3', t('ways')),
        !passkeys.length && !code && k.none(t('ways.none')),
        h('ul', [
          ...passkeys.map(x => s.naming === x.id
            ? h('li', { key: x.id }, h('form', { class: 'acts', onSubmit: enter(k, rename(k, x)) }, [nameBox(k), h('button', { class: 'main', disabled: s.busy || !s.name.trim() }, t('save')), stop(k)]))
            : k.row(x.id, x.name, t('key.seen', { ago: ago(x.used) }), [k.button(t('rename'), () => Object.assign(s, { naming: x.id, name: x.name })), !(l.account.keep && passkeys.length === 1) && k.sure(x.id, t('delete'), only(t('key.delete')), t('delete'), async () => { await login.dropPasskey(x.id); k.say(t('key.deleted')) })])),
          ways.includes('code') && k.row('code', t('code'), code ? t('code.is.on') : t('code.is.off'), code
            ? k.sure('code', t('stop'), only(t('code.stop')), t('stop'), async () => { await login.dropCode(); k.say(t('code.stopped')) })
            : k.act(t('enable'), async () => { const got = await login.startCode(); Object.assign(s, { setup: got, step: got.id, adding: 'code', code: '' }) }))
        ]),
        passkeys.length === 1 && hint(t('key.more')),
        s.adding === 'code' && s.setup && codeForm(k),
        s.adding === 'key' ? keyForm(k) : login.can('passkey', ways) && k.main(t('key.add'), async () => { s.key = await login.startPasskey(); Object.assign(s, { adding: 'key', name: '' }) }),
        h('h3', t('devices')),
        h('ul', sessions.map(d => device(k, d))),
        sessions.length > 2 && k.sure('others', t('others'), t('others.why'), t('out'), async () => { const { count } = await login.closeOthers(); k.say(t('others.done', { n: count })) })
      ]
    }
  })
}

/** “用户”标签 */
const usersPart = host => {
  const users = createUsers(host, { reactive }), { s: u } = users
  const say = (k, text) => { Object.assign(k.s, { open: 0, link: null }); k.say(text) }
  const act = (k, x, what, text) => async () => { const got = await users[what](x.id); say(k, typeof text === 'function' ? text(got) : text) }
  const show = (k, name, got, hours, why) => { say(k, ''); Object.assign(k.s, { newName: '', adding: '', link: { name, url: got.link, hours, why, copied: false } }) }
  const copy = k => async () => {
    try { await navigator.clipboard.writeText(k.s.link.url) } catch { throw new Error(t('no.copy')) }
    k.s.link.copied = true
  }
  const linkBox = k => h('div', { class: 'note', role: 'group', 'aria-label': k.s.link.why }, [
    h('b', k.s.link.why),
    h('p', h('code', k.s.link.url)),
    h('p', t('link.told', { n: k.s.link.hours })),
    h('div', { class: 'acts' }, [k.main(k.s.link.copied ? t('copied') : t('copy'), copy(k)), k.button(t('close'), () => { k.s.link = null })])
  ])
  const submit = (k, go) => e => { e.preventDefault(); k.run(go) }
  const addForm = k => h('form', { onSubmit: submit(k, async () => { const name = k.s.newName.trim(); show(k, name, await users.add(name), 24, t('link.invite', { name })) }) }, [
    k.field(t('name'), { maxlength: 40, value: k.s.newName, onInput: e => { k.s.newName = e.target.value } }),
    h('div', { class: 'acts' }, [h('button', { class: 'main', disabled: k.s.busy || !k.s.newName.trim() }, t('add')), k.button(t('cancel'), () => Object.assign(k.s, { adding: '', newName: '' }))])
  ])
  const notes = x => [
    [x.owner && t('is.owner'), x.state !== 'on' && t(`state.${x.state}`), x.me && t('is.me')].filter(Boolean).join(' · '),
    x.state === 'waiting' ? (x.link ? t('invite.until', { at: stamp(x.link) }) : t('invite.old'))
      : x.state === 'on' && (x.devices ? t('used', { n: x.devices, ago: ago(x.seen) }) : x.link ? t('again.until', { at: stamp(x.link) }) : t('no.devices'))
  ]
  const buttons = (k, x) => !x.can ? []
    : x.state === 'waiting' ? [k.act(t('invite.again'), async () => show(k, x.name, await users.invite(x.id), 24, t('link.invite', { name: x.name }))),
        k.sure(`cancel${x.id}`, t('invite.undo'), t('invite.undo.why', { name: x.name }), t('undo'), act(k, x, 'remove', t('invite.undone')))]
      : x.state === 'off' ? [k.act(t('enable'), act(k, x, 'enable', t('enabled', { name: x.name }))),
          k.sure(`remove${x.id}`, t('delete'), t('user.delete', { name: x.name }), t('delete'), act(k, x, 'remove', t('user.deleted')))]
        : [k.button(k.s.open === x.id ? t('fold') : t('manage'), () => Object.assign(k.s, { open: k.s.open === x.id ? 0 : x.id, newName: x.name }), { 'aria-expanded': k.s.open === x.id })]
  const more = (k, x) => h('li', { key: `more${x.id}`, class: 'more' }, [
    h('form', { class: 'acts', onSubmit: submit(k, async () => { await users.rename(x.id, k.s.newName.trim()); say(k, t('saved')) }) }, [
      h('input', { maxlength: 40, 'aria-label': t('name'), value: k.s.newName, onInput: e => { k.s.newName = e.target.value } }),
      h('button', { disabled: k.s.busy || !k.s.newName.trim() || k.s.newName.trim() === x.name }, t('save'))]),
    h('div', { class: 'acts' }, [
      !u.roles && (x.owner
        ? k.sure('owner', t('unowner'), t('unowner.why', { name: x.name }), t('unowner'), async () => { await users.owner(x.id, false); say(k, t('unowner.done', { name: x.name })) })
        : k.sure('owner', t('owner'), t('owner.why'), t('owner'), async () => { await users.owner(x.id, true); say(k, t('owner.done', { name: x.name })) })),
      x.devices > 0 && k.sure('out', t('out.all'), t('out.all.why', { name: x.name, n: x.devices }), t('out'), act(k, x, 'logout', got => t('out.all.done', { n: got.count }))),
      !x.owner && k.sure('reset', t('reset'), t('reset.why', { name: x.name }), t('reset'),
        async () => show(k, x.name, await users.reset(x.id), 1, t('link.reset', { name: x.name }))),
      k.sure('off', t('stop'), t('off.why', { name: x.name }), t('stop'), act(k, x, 'disable', t('off.done', { name: x.name })))]),
    x.owner && hint(t('owner.server'))
  ])
  let timer
  return {
    state: { open: 0, link: null, newName: '' }, load: users.load,
    view: k => [
      !u.ready && k.none(t('not.ready')),
      h('div', { class: 'acts tools' }, [
        h('input', { type: 'search', placeholder: t('find'), 'aria-label': t('find'), maxlength: 100, value: u.text, onInput: e => { u.text = e.target.value; clearTimeout(timer); timer = setTimeout(() => k.soon(users.load), 250) } }),
        u.ready && k.s.adding !== 'user' && k.button(t('user.add'), () => Object.assign(k.s, { adding: 'user', newName: '', open: 0, link: null }), { class: 'main' })]),
      k.s.adding === 'user' && addForm(k),
      k.s.link && linkBox(k),
      u.items.length ? h('ul', u.items.flatMap(x => [k.row(x.id, x.name, notes(x), buttons(k, x)), k.s.open === x.id && x.can && x.state === 'on' && more(k, x)])) : k.none(t('none.match')),
      u.more && k.act(t('more'), () => users.next()),
      hint(u.roles ? t('roles.note') : t('members.note'))
    ]
  }
}

/** 接受邀请的页面，给站点的登录页用：地址里是 #invite= 时显示它。done 是登录成功以后做什么 */
export const createJoinPage = (host, key, { keys, done = () => location.replace('/') } = {}) => {
  const join = createJoin(host, key, { reactive, ...keys && { keys } })
  inZone(host)
  return page('login', () => t('join.title'), {
    state: { gone: '', copied: false, shown: false },
    // 链接失效时重试也没用，只留一句话
    load: async k => { try { await join.look() } catch (e) { if (!(e.status >= 400 && e.status < 500 && e.status !== 429)) throw e; k.s.gone = e.message } },
    view: k => {
      if (k.s.gone) return h('p', { class: 'wrong' }, k.s.gone)
      const { site, name, kind, now } = join.s.invited, again = kind === 'reset', advice = join.advice()
      const copy = async () => { try { await navigator.clipboard.writeText(join.link()); k.s.copied = true } catch { k.s.shown = true; throw new Error(t('no.copy')) } }
      return [
        h('p', again ? t('join.again', { name, site }) : t('join.as', { name, site })),
        now && h('p', { class: 'bad' }, t('join.now', { name: now })),
        advice && h('div', { class: 'note' }, [h('p', advice), k.s.shown && h('p', h('code', join.link())), k.act(k.s.copied ? t('copied') : t('copy'), copy)]),
        join.canUse() && [
          h('p', t('key.how', { go: again ? t('go') : t('join.title') })),
          k.main(again ? t('go') : t('join.title'), async () => {
            try { await join.accept() } catch (e) { if (e.status !== 401) throw e; k.s.gone = e.message; return } // 打开以后链接才失效
            done()
          })]
      ]
    }
  })
}

export default host => loginPlugin({
  blocks: [{ id: 'all', path: '/account', title: '登录与设备', label: () => words(host)('page.title'), component: createPage(host), fits: ['page'] }] // i18n: 旧版框架只认 title
})
