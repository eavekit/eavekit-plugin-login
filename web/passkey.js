// 浏览器的通行密钥接口要的是字节，后端给的是文字，这里来回换
const bytes = s => Uint8Array.from(atob(s.replace(/-/g, '+').replace(/_/g, '/')), c => c.charCodeAt(0))
const text = b => btoa(String.fromCharCode(...new Uint8Array(b))).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '')
const ids = list => (list || []).map(k => ({ ...k, id: bytes(k.id) }))
const out = (key, names) => ({ id: key.id, rawId: text(key.rawId), type: key.type, response: Object.fromEntries(names.filter(n => key.response[n]).map(n => [n, text(key.response[n])])) })

export const canUse = () => Boolean(self.PublicKeyCredential)

const say = {
  NotAllowedError: '没有完成验证，可以再试一次', InvalidStateError: '这台设备已经加过了', SecurityError: '这个网址用不了通行密钥', NotSupportedError: '这台设备不支持通行密钥'
}
const tell = async job => { try { return await job() } catch (e) { throw Object.assign(new Error(say[e.name] || '通行密钥没有用成'), { status: 0 }) } }

export const create = o => tell(async () => out(await navigator.credentials.create({
  publicKey: { ...o, challenge: bytes(o.challenge), user: { ...o.user, id: bytes(o.user.id) }, excludeCredentials: ids(o.excludeCredentials) }
}), ['clientDataJSON', 'attestationObject']))

export const get = o => tell(async () => out(await navigator.credentials.get({
  publicKey: { ...o, challenge: bytes(o.challenge), allowCredentials: ids(o.allowCredentials) }
}), ['clientDataJSON', 'authenticatorData', 'signature', 'userHandle']))
