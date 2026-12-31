<img src="docs/banner.svg" width="100%" alt="登录：不用密码，认得你就行">

# 登录

[![版本](https://img.shields.io/badge/%E7%89%88%E6%9C%AC-0.2.7-blue)](https://github.com/eavekit/eavekit-plugin-login/releases/latest)
[![测试](https://github.com/eavekit/eavekit-plugin-login/actions/workflows/check.yml/badge.svg?event=pull_request)](https://github.com/eavekit/eavekit-plugin-login/actions/workflows/check.yml)
[![框架](https://img.shields.io/badge/%E6%A1%86%E6%9E%B6-%E2%89%A5%200.1.25-blue)](https://github.com/eavekit/eavekit/releases)
[![Python](https://img.shields.io/badge/Python-%E2%89%A5%203.12-blue)](https://www.python.org/downloads/)

无密码登录后台，支持通行密钥和动态验证码。

## 做什么

- **通行密钥**：通过指纹、面容或锁屏密码验证，只在正确的网址有效，可以防止钓鱼网站。
- **一次性链接**：在服务器上生成，5 分钟内有效，只能使用一次，可以增加 6 位动态验证码。
- 修改安全设置前需要再次验证身份，其他插件也可以要求验证。
- 查看已登录的设备，可以让其退出登录，长时间未使用的设备可以自动退出。
- 新设备登录时发送通知。尝试次数过多时暂停 15 分钟。

不支持：多个用户、注册、短信、第三方账号。`user.id` 固定为 1。

## 安装和开关

需要协议 0.1，支持 SQLite、PostgreSQL、MySQL 和 MariaDB，创建插件时无需参数。

```bash
pip install vendor/*.whl
```

```python
kit = Kit(Site(), [Login()])
```

1. 填写 `login_origin`，必须使用 https。**设置后不能修改**，修改后所有通行密钥都会失效。填写有误时启动报错。
2. 站点通过插件识别用户：

```python
class Site(Host):
    def user(self, *perms):
        return self.kit.service("login").user(*perms)
```

3. 站点另外编写两个命令，在服务器上使用：

```python
login = kit.service("login")
with site.session() as db:
    print(login.new_link(db))   # 一次性登录链接，获得链接的人即可登录，不要提供为接口
    # login.reset(db)           # 手机丢失时使用：清除所有登录方式和设备
    db.commit()
```

安装了插件管理的站点，在后台安装后即可使用。自行接入页面时：

```js
import login from 'eavekit-login-web/page.js'
```

将 `login(host)` 放进 `createKit` 的 `plugins`。登录页面需要由站点提供，逻辑在 `web/index.js` 中。

停用：不能只停用本插件，否则无法进入后台，需要先换成其他登录插件。单个登录方式在 `login_ways` 中停用，已登记的内容保留，重新启用后可以继续使用。

安全规则见 [docs/safety.md](docs/safety.md)。

## 依赖

- 要一起装：[安全防护](https://github.com/eavekit/eavekit-plugin-safety) 0.1.x。站点自行提供 `vault`、`safety` 时，在 `site.toml` 中写明替代，否则启动时报错，报错中有写法：

```toml
[replace]
"eavekit/eavekit-plugin-safety" = "site"
```

- 必需：两个能力，由站点或其他插件提供。

| 能力 | 使用的函数 |
|---|---|
| `vault` | `seal(用途, 文字)` 加密，`open(用途, 密文)` 解密，无法解密时抛出 `ValueError`，`tag(用途, 值)` 计算无法反查的指纹。用途为 `login.code` 和 `ip` |
| `safety` | `limiter(次数, 秒数)` 返回限频器，其 `hit(谁)` 返回是否允许；`banned(db, 谁)` 查询是否已封禁；`strike(db, 谁, 原因, limit=5)` 记录一次可疑行为，达到 5 次时封禁 |

- 提供给其他插件：能力 `login`。

| 名称 | 作用 |
|---|---|
| `user(*权限)` | 返回当前登录的用户。未登录时返回 401，没有权限时返回 403。`short_user` 与它相同 |
| `recent_user(*权限)` | 要求 5 分钟内验证过身份，否则返回 428，页面先进行验证再重试 |
| `session(request)` | 返回请求对应的登录：`id`、`verified` 最近验证的时间（毫秒）、`way` 登录方式、`recent`。没有时为空 |
| `sessions(db, user)` | 返回已登录的设备 |
| `close(db, 会话)` | 让一台设备退出登录，不提交事务 |
| `new_link(db)`、`reset(db)` | 上文的两个命令，不提交事务 |

- 发送的事件：登录前发送 `login.check(db, 方式, 设备)`，需要拒绝登录时抛出 `HTTPException`；登录成功并提交后发送 `login.done(方式, 方式的说明, 设备)`。通知使用 `host.notify`。
- 不连接外部服务。

## 设置

| 键 | 名称 | 默认 | 说明 |
|---|---|---|---|
| `login_origin` | 后台的地址 | 空 | 例如 `https://admin.example.com`，末尾不带斜杠。**设置后不能修改**，修改后所有通行密钥都会失效 |
| `login_site` | 站点的名字 | `后台` | 显示在通行密钥和验证器应用中 |
| `login_owner` | 站长的名字 | `站长` | 显示在通行密钥中 |
| `login_days` | 登录有效期（天） | `30` | 1 到 365 |
| `login_idle_days` | 闲置退出时间（天） | `0` | 超过此天数未使用的设备自动退出，1 到 365，0 表示不限。打开的页面会自动获取数据，也视为正在使用 |
| `login_ways` | 启用的登录方式 | `passkey, link, code` | 必须包含 `link`，用于手机丢失时登录 |
| `login_verify` | 身份验证方式 | `passkey, link, code` | 更改安全设置前需要验证身份 |

运行中填写错误时只会更严格：无法识别的登录方式视为停用，`link` 始终启用；身份验证方式中有任何一项错误时，全部不接受。

## 权限

没有。登录后即可管理自己的登录方式和设备。

## 接口

| 接口 | 谁能调 | 做什么 |
| --- | --- | --- |
| `GET /admin/login` | 公开，供登录页面使用，只返回名称 | 返回启用的登录方式 |
| `POST /admin/login` | 公开，凭服务器上生成的一次性链接 | 使用一次性链接登录。启用了动态验证码时返回下一步的编号 |
| `POST /admin/login/code` | 公开，凭上一步返回的编号和验证码 | 链接登录的第二步，提交 6 位动态验证码 |
| `POST /admin/login/passkey/start` | 公开，返回只能使用一次的质询 | 获取通行密钥签名使用的质询 |
| `POST /admin/login/passkey` | 公开，凭通行密钥的签名 | 提交签名并登录 |
| `POST /admin/verify/start` | 登录 | 重新验证：获取通行密钥签名使用的质询 |
| `POST /admin/verify` | 登录 | 重新验证：提交动态验证码或签名，通过后 5 分钟内无需再次验证 |
| `GET /admin/account` | 登录 | 返回登录方式和已登录的设备，以及每台设备最近使用的方式 |
| `POST /admin/account/code/start` | 登录，需要最近验证过身份 | 获取新的动态验证码密钥和二维码 |
| `POST /admin/account/code` | 登录，需要最近验证过身份 | 提交手机上的验证码，启用动态验证码 |
| `POST /admin/account/code/off` | 登录，需要最近验证过身份 | 停用动态验证码 |
| `POST /admin/account/passkeys/start` | 登录，需要最近验证过身份 | 添加通行密钥：获取质询 |
| `POST /admin/account/passkeys` | 登录，需要最近验证过身份 | 添加通行密钥：提交结果 |
| `POST /admin/account/passkeys/rename` | 登录，需要最近验证过身份 | 重命名通行密钥 |
| `POST /admin/account/passkeys/remove` | 登录，需要最近验证过身份 | 删除通行密钥 |
| `POST /admin/account/sessions/close` | 登录 | 让一台设备退出登录 |
| `POST /admin/account/sessions/close-others` | 登录 | 让其他设备全部退出登录 |
| `POST /admin/logout` | 登录 | 退出登录 |

## 数据表

| 表 | 存什么 | 有没有个人信息 |
|---|---|---|
| `login_ticket` | 一次性链接 | 没有，只有指纹 |
| `login_session` | 已登录的设备 | 站长使用过的设备简称，例如“iPhone，Safari” |
| `login_passkey` | 通行密钥的公钥 | 站长为通行密钥设置的名称 |
| `login_authenticator` | 验证器应用，最多一个 | 没有，密钥已加密 |

## 停用和移除

需要更换登录插件时，新插件提供同名能力 `login` 即可。确认不再使用后，删除四张 `login_` 开头的表。

## 升级记录

### 0.2.7

各版本的更新内容、升级方法和能否回退，见 [CHANGELOG.md](CHANGELOG.md)。

## 开发

```bash
pip install vendor/*.whl
pip install --find-links vendor -e '.[dev]'
pytest && (cd web && node --test)
```

[测试方法](https://github.com/eavekit/eavekit/blob/main/docs/test-a-plugin.md) · [发版方法](https://github.com/eavekit/eavekit/blob/main/docs/release.md)

## 许可证

未公开，暂无许可证。
