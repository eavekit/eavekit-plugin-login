<img src="docs/banner.svg" width="100%" alt="登录：不用密码，认得你就行">

# 登录

[![版本](https://img.shields.io/badge/%E7%89%88%E6%9C%AC-0.3.0-blue)](https://github.com/eavekit/eavekit-plugin-login/releases/latest)
[![测试](https://github.com/eavekit/eavekit-plugin-login/actions/workflows/check.yml/badge.svg?event=pull_request)](https://github.com/eavekit/eavekit-plugin-login/actions/workflows/check.yml)
[![框架](https://img.shields.io/badge/%E6%A1%86%E6%9E%B6-%E2%89%A5%200.1.25-blue)](https://github.com/eavekit/eavekit/releases)
[![Python](https://img.shields.io/badge/Python-%E2%89%A5%203.12-blue)](https://www.python.org/downloads/)

无密码登录后台，支持通行密钥、动态验证码和多个用户。

## 做什么

- **通行密钥**：通过指纹、面容或锁屏密码验证，只在正确的网址有效，可以防止钓鱼网站。
- **一次性链接**：在服务器上生成，5 分钟内有效，只能使用一次，可以增加 6 位动态验证码。
- 修改安全设置前需要再次验证身份，其他插件也可以要求验证。
- 查看已登录的设备，可以让其退出登录，长时间未使用的设备可以自动退出。
- 新设备登录时通知本人。尝试次数过多时暂停 15 分钟。
- **多个用户**：管理员添加用户并发送邀请链接，对方接受邀请时登记自己的通行密钥。每个人只能查看和更改自己的登录方式和设备。
- **用户管理**：重命名、停用、启用、删除，让其退出全部设备，设备丢失时重设登录方式。

用户分为站长和成员。站长拥有全部权限，成员没有任何权限，只能管理自己的登录方式。需要按角色分配权限时，安装[权限插件](https://github.com/eavekit/eavekit-plugin-access)。只有一个用户的站点升级后与原来相同，不显示用户管理。

不支持：开放注册、短信、邮件找回、第三方账号。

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

有多个用户时，两个函数都要写明用户编号，例如 `login.new_link(db, 2)`。已按下一节接入多个用户的站点无需编写，直接使用插件自带的命令。

安装了插件管理的站点，在后台安装后即可使用。自行接入页面时：

```js
import login from 'eavekit-login-web/page.js'
```

将 `login(host)` 放进 `createKit` 的 `plugins`。登录页面需要由站点提供，逻辑在 `web/index.js` 中。

### 接入多个用户

不接入时只有一个用户，无法添加。接入分三步，完整的示例站点见 [examples/many.py](examples/many.py)。

1. 站点把用户查询和权限判断转给登录插件，并声明 `people`：

```python
class Site(Host):
    capabilities = frozenset({"people", "step_up"})

    @property
    def login(self):
        return self.kit.service("login")

    def user(self, *perms):
        return self.login.user(*perms)

    def can(self, user, perm):
        return self.login.can(user, perm)

    def who_can(self, db, perm):
        return self.login.who_can(db, perm)

    def person(self, db, id):
        return self.login.person(db, id)

    def people(self, db, ids):
        return self.login.people(db, ids)

    def everyone(self, db, find="", skip=0, limit=50):
        return self.login.everyone(db, find, skip, limit)

    def step_up(self, db, request, user, what):
        self.login.step_up(request)
```

`can` 不能对所有人返回 `True`，否则插件拒绝添加用户；已有多个用户时，只允许站长登录，并在告警中提示。

2. 站点的登录页面识别 `#invite=` 开头的链接，显示接受邀请的页面：

```js
import { linkIn } from 'eavekit-login-web'
import { createJoinPage } from 'eavekit-login-web/page.js'

const [kind, key] = linkIn()
if (key) history.replaceState(null, '', location.pathname) // 链接可以登录，不要留在地址栏
if (kind === 'invite') show(createJoinPage(host, key)) // show 换成站点显示组件的方法
```

3. 检查站点自己的接口：以前登录的只有站长，只要求登录的接口现在成员也能调用。需要限制的，写明权限：`host.user("某权限")`。

原有账号是编号 1，也是第一个站长。新站点运行 `login link 1` 生成登录链接，登录后添加通行密钥。安装权限插件后，运行 `access owner 1` 指定站长，此后站长和角色由权限插件管理。

### 命令

声明了 `people` 的站点才有，在服务器上运行：

| 命令 | 作用 |
|---|---|
| `login link [编号]` | 生成登录链接，5 分钟内有效。只有一个用户时可以不写编号 |
| `login reset 编号` | 清除一名用户的全部登录方式和设备。站长只能用它重设 |
| `login owner 编号` | 将一名用户设为站长。安装了权限插件时改用 `access owner` |
| `login users` | 列出用户 |
| `login restored` | 从备份恢复数据库后运行：全部设备退出登录，所有链接失效，并跳过一段用户编号 |
| `login check-rollback` | 回退到 0.2.x 之前运行，显示回退后谁可以登录 |

### 停用

不能只停用本插件，否则无法进入后台，需要先换成其他登录插件。单个登录方式在 `login_ways` 中停用，已登记的内容保留，重新启用后可以继续使用。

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

- 可选：能力 `access`，由[权限插件](https://github.com/eavekit/eavekit-plugin-access) 0.1.x 提供。安装后，谁有什么权限、谁能管理谁都由它判断。
- 与[单点登录](https://github.com/eavekit/eavekit-plugin-sso)一起使用时，单点登录需要 0.2.8 或更高版本。

- 提供给其他插件：能力 `login`。

| 名称 | 作用 |
|---|---|
| `user(*权限)` | 返回当前登录的用户。未登录时返回 401，没有权限时返回 403。`short_user` 与它相同 |
| `recent_user(*权限)` | 要求 5 分钟内验证过身份，否则返回 428，页面先进行验证再重试 |
| `session(request)` | 返回请求对应的登录：`id`、`verified` 最近验证的时间（毫秒）、`way` 登录方式、`recent`。没有时为空 |
| `sessions(db, user)` | 返回该用户已登录的设备，已停用的返回空 |
| `close(db, 会话)` | 让一台设备退出登录，不提交事务 |
| `new_link(db, 编号)`、`reset(db, 编号)` | 生成登录链接、清除登录方式，不提交事务。只有一个用户时可以不写编号 |
| `step_up(request)` | 5 分钟内没有验证过身份时返回 428，供站点的 `step_up` 使用 |
| `can`、`who_can`、`person`、`people`、`everyone` | 供站点的同名函数使用，见“接入多个用户” |

- 发送的事件：登录前发送 `login.check(db, 方式, 设备)`，需要拒绝登录时抛出 `HTTPException`；登录成功并提交后发送 `login.done(方式, 方式的说明, 设备)`。通知使用 `host.notify`。以下事件带有用户编号：

| 事件 | 何时发送 |
|---|---|
| `login.entered(编号, 方式的说明, 设备)` | 登录成功并提交后 |
| `login.joined(编号, 邀请人, 设备)` | 接受邀请并提交后 |
| `login.reset(编号, 操作人)` | 登录方式被管理员重设并提交后 |
| `login.purged(db, 编号)` | 删除用户时，在同一事务中发送。保存了该用户数据的插件应在此时清理 |

- 接收的事件：`access.changed(db, 编号列表)`，权限插件更改角色后重新核对站长。
- 不连接外部服务。

## 设置

| 键 | 名称 | 默认 | 说明 |
|---|---|---|---|
| `login_origin` | 后台地址 | 空 | 例如 `https://admin.example.com`，末尾不带斜杠。**设置后不能修改**，修改后所有通行密钥都会失效 |
| `login_site` | 站点名称 | `后台` | 显示在通行密钥和验证器应用中 |
| `login_owner` | 站长名称 | `站长` | 显示在通行密钥中。编号 1 的用户重命名后，以新名称为准 |
| `login_days` | 登录有效期（天） | `30` | 1 到 365 |
| `login_idle_days` | 闲置退出时间（天） | `0` | 超过此天数未使用的设备自动退出，1 到 365，0 表示不限。打开的页面会自动获取数据，也视为正在使用 |
| `login_ways` | 启用的登录方式 | `passkey, link, code` | 必须包含 `link`，用于手机丢失时登录 |
| `login_verify` | 身份验证方式 | `passkey, link, code` | 更改安全设置前需要验证身份 |

运行中填写错误时只会更严格：无法识别的登录方式视为停用，`link` 始终启用；身份验证方式中有任何一项错误时，全部不接受。

## 权限

| 键 | 能做什么 | 建议给谁 |
|---|---|---|
| `login:read` | 查看用户 | 管理员 |
| `login:manage` | 添加、邀请、重命名、停用、启用和删除用户，让其退出全部设备 | 管理员 |
| `login:reset` | 重设他人的登录方式，不包括站长 | 少数管理员。获得此权限的人可以代替他人登录 |

管理自己的登录方式和设备只需登录。不能更改拥有你没有的权限的用户，也不能停用、删除自己或最后一名站长。未安装权限插件时，只有站长拥有这三项权限。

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
| `POST /admin/account/seen` | 登录 | 确认已看到“登录方式被重设”的提示 |
| `POST /admin/logout` | 登录 | 退出登录 |
| `POST /admin/invite` | 公开，凭邀请链接 | 返回站点名称和被邀请人的名称，不消耗链接 |
| `POST /admin/invite/start` | 公开，凭邀请链接，返回只能使用一次的质询 | 接受邀请：获取登记通行密钥使用的质询 |
| `POST /admin/invite/finish` | 公开，凭邀请链接和登记结果 | 接受邀请：登记通行密钥，启用账号并登录 |
| `GET /admin/users` | `login:read` | 返回用户、状态和设备数量，每次 50 名 |
| `POST /admin/users/find` | `login:read` | 按名称搜索用户 |
| `POST /admin/users` | `login:manage`，需要最近验证过身份 | 添加用户，返回邀请链接，仅返回一次 |
| `POST /admin/users/{id}` | `login:manage`，需要最近验证过身份 | 重命名用户 |
| `POST /admin/users/{id}/invite` | `login:manage`，需要最近验证过身份 | 重新邀请，原链接失效 |
| `POST /admin/users/{id}/disable` | `login:manage`，需要最近验证过身份 | 停用用户，立即退出全部设备 |
| `POST /admin/users/{id}/enable` | `login:manage`，需要最近验证过身份 | 启用用户，原有通行密钥可以继续使用 |
| `POST /admin/users/{id}/remove` | `login:manage`，需要最近验证过身份 | 删除已停用或等待加入的用户，编号不再使用 |
| `POST /admin/users/{id}/logout` | `login:manage`，需要最近验证过身份 | 让一名用户的全部设备退出登录 |
| `POST /admin/users/{id}/reset` | `login:reset`，需要最近验证过身份 | 清除一名用户的全部登录方式，返回重新登记的链接，仅返回一次 |
| `POST /admin/users/{id}/owner` | `login:manage`，需要最近验证过身份 | 设为站长或取消站长。安装了权限插件时不可用 |

## 数据表

| 表 | 存什么 | 有没有个人信息 |
|---|---|---|
| `login_users` | 用户的名称、状态和是否站长 | 名称。删除用户后只保留编号 |
| `login_user_sessions` | 已登录的设备 | 设备简称，例如“iPhone，Safari” |
| `login_user_passkeys` | 通行密钥的公钥 | 用户为通行密钥设置的名称 |
| `login_user_codes` | 验证器应用，每人最多一个 | 没有，密钥已加密 |
| `login_links` | 登录链接和邀请链接 | 没有，只有指纹 |
| `login_state` | 下一个用户编号 | 没有 |
| `login_ticket`、`login_session`、`login_passkey`、`login_authenticator` | 编号 1 的链接、设备、通行密钥和验证器，与 0.2.x 相同 | 同上 |

编号 1 继续使用原有的四张表，以便回退到 0.2.x。编号 1 被停用、删除或不再是站长后，其数据移到新表，此后回退到 0.2.x 需要在服务器上重新生成登录链接。

## 停用和移除

需要更换登录插件时，新插件提供同名能力 `login` 即可。确认不再使用后，删除所有 `login_` 开头的表。

## 升级记录

### 0.3.0

各版本的更新内容、升级方法和能否回退，见 [CHANGELOG.md](CHANGELOG.md)。

## 开发

```bash
pip install vendor/*.whl
pip install --find-links vendor -e '.[dev]'
pytest && (cd web && node --test)
```

[测试方法](https://github.com/eavekit/eavekit/blob/main/docs/test-a-plugin.md) · [发版方法](https://github.com/eavekit/eavekit/blob/main/docs/release.md)

## 许可证

[Apache-2.0](LICENSE)
