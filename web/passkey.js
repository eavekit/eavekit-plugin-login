// 浏览器的通行密钥接口要的是字节，后端给的是文字，这里来回换
const bytes = s => Uint8Array.from(atob(s.replace(/-/g, '+').replace(/_/g, '/')), c => c.charCodeAt(0))
const text = b => btoa(String.fromCharCode(...new Uint8Array(b))).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '')
const ids = list => (list || []).map(k => ({ ...k, id: bytes(k.id) }))
const out = (key, names) => ({ id: key.id, rawId: text(key.rawId), type: key.type, response: Object.fromEntries(names.filter(n => key.response[n]).map(n => [n, text(key.response[n])])) })

export const canUse = () => Boolean(self.PublicKeyCredential)

// 这里不知道用哪种语言，先写中文，code 是哪一种。index.js 按它换
const say = {
  NotAllowedError: '验证未完成，请重试', InvalidStateError: '此设备已添加过通行密钥', // i18n: index.js 里换
  SecurityError: '当前网址不支持通行密钥', NotSupportedError: '此设备不支持通行密钥' // i18n: index.js 里换
}
const tell = async job => { try { return await job() } catch (e) { throw Object.assign(new Error(say[e.name] || '通行密钥验证失败'), { status: 0, code: Object.hasOwn(say, e.name) ? e.name : 'other' }) } } // i18n: index.js 里换

export const create = o => tell(async () => out(await navigator.credentials.create({
  publicKey: { ...o, challenge: bytes(o.challenge), user: { ...o.user, id: bytes(o.user.id) }, excludeCredentials: ids(o.excludeCredentials) }
}), ['clientDataJSON', 'attestationObject']))

export const get = o => tell(async () => out(await navigator.credentials.get({
  publicKey: { ...o, challenge: bytes(o.challenge), allowCredentials: ids(o.allowCredentials) }
}), ['clientDataJSON', 'authenticatorData', 'signature', 'userHandle']))
