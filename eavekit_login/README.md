# 登录 login

## 做什么

回答一件事：现在操作的是不是站长，有没有刚验证过身份。给只有一个人用的站点，没有用户表，也没有密码，`user.id` 固定是 1。

进门有两条路：

- **通行密钥**：必须验指纹、面容或锁屏密码，网址绑定后台域名。
- **一次性链接**：在服务器上生成，5 分钟有效，只能用一次，同时只有一个有效。启用了动态验证码还要再输 6 位数，错 5 次作废。

所有方式从同一个地方进来（`api.py` 的 `let_in`）：先问一遍 `login.check`，有插件抛错就不让进；再记下登录状态和操作记录，一起提交；然后才发登录提醒，提醒出错不会把人挡在外面。

安全上的约定：

- 每个请求都查登录状态，退出以后马上失效。改东西的请求只收后台自己的页面发来的。
- 失败次数按来源算：15 分钟 5 次，5 次还会交给 `safety` 封禁。重新验证按账号算，15 分钟内错 5 次，对的不算。
- 链接正确时不看封禁，免得把自己锁在外面。
- 一种都还没登记时，刚登录进来的 5 分钟内可以登记第一个。
- 链接、Cookie 在数据库里只有指纹，动态码的密钥加密，解不开时一律不放行。
- Cookie 叫 `__Host-login`，带 `Secure`、`HttpOnly`、`SameSite=Strict`，所以后台必须是 https。

不做的：多个用户、注册、短信、第三方账号。

## 安装和开关

需要协议 0.1，数据库用 SQLite 或 PostgreSQL 都行，不用参数。站点把认人的事转给它：

```python
class Site(Host):
    def user(self, *perms):
        return self.kit.service("login").user(*perms)

site.kit = Kit(site, [Login(), ...])
```

`login_origin` 必须填，设置写错了启动时就报错。站点要另写两个命令，给自己在服务器上用：

```python
login = kit.service("login")
with site.session() as db:
    print(login.new_link(db))   # 一次性登录链接，拿到的人就能进来，不要做成接口
    # login.reset(db)           # 手机丢了用：清掉所有登录方式和设备
    db.commit()
```

不能只停用它，不然谁也进不了后台。单种方式在 `login_ways` 里关，登记过的留着，再打开还能用。写错了启动时会报错；运行中写错，设置过的动态码照样要。

## 依赖

要两种能力，由站点或别的插件提供：

| 能力 | 用到的 |
|---|---|
| `vault` | `seal(用途, 文字)` 封起来，`open(用途, 密文)` 打开，打不开抛 `ValueError`，`tag(用途, 值)` 算不能反查的指纹。用途是 `login.code` 和 `ip` |
| `safety` | `limiter(几次, 几秒)` 给出一个限频的，它的 `hit(谁)` 说还行不行；`banned(db, 谁)`；`strike(db, 谁, 为什么, limit=5)` 记一次，够 5 次就封 |

给出能力 `login`：

| 名字 | 作用 |
|---|---|
| `user(*权限)` | 现在登录的人。没登录 401，没权限 403。`short_user` 是一样的 |
| `recent_user(*权限)` | 5 分钟内验证过身份的才行，不然 428，页面先让人验证再重来 |
| `session(request)` | 这个请求是哪次登录：`id`、`verified` 最近验证的时间（毫秒）、`way` 方式、`recent`。没有就是空的 |
| `sessions(db, user)` | 登录的设备 |
| `close(db, 会话)` | 让一台设备退出，不提交 |
| `new_link(db)`、`reset(db)` | 上面说的两个命令，不提交 |

发出的事件：登录前 `login.check(db, 方式, 设备)`，不想让进的抛 `HTTPException`；登录成功并提交以后 `login.done(方式, 方式的说明, 设备)`。提醒用 `host.notify`。

另外用 SunLatch 核对通行密钥和动态码，用 segno 画二维码。不连外面的服务。

## 设置

| 键 | 名字 | 默认 | 说明 |
|---|---|---|---|
| `login_origin` | 后台的地址 | 空 | 比如 `https://admin.example.com`，后面不带斜杠。**定了就不能改**，改了通行密钥全都用不了 |
| `login_site` | 站点的名字 | `后台` | 通行密钥和验证器应用里显示 |
| `login_owner` | 站长的名字 | `站长` | 通行密钥里显示 |
| `login_days` | 登录一次管几天 | `30` | 1 到 365 |
| `login_ways` | 开哪几种登录方式 | `passkey, link, code` | `link` 必须留着，手机丢了靠它进来 |
| `login_verify` | 重新验证认哪几种 | `passkey, link, code` | 改安全设置之前要先验证 |

运行中改错了只会更严：登录方式不认识的当成关掉，`link` 总在；重新验证有一个写错，就一种都不认。

## 权限

没有。登录了就能管自己的登录方式和设备。

## 接口

| 接口 | 谁能调 | 做什么 |
| --- | --- | --- |
| `GET /admin/login` | 公开，登录页要知道有哪几种方式，只给名字 | 开着哪几种登录方式 |
| `POST /admin/login` | 公开，还没登录才要用它。凭服务器上生成的一次性链接 | 用一次性链接登录。启用了动态码就返回下一步的编号 |
| `POST /admin/login/code` | 公开，链接登录的第二步，凭上一步给的编号和验证码 | 链接登录的第二步，交 6 位动态码 |
| `POST /admin/login/passkey/start` | 公开，还没登录才要用它。发一道只能用一次的题给通行密钥签名 | 要一道题给通行密钥签名 |
| `POST /admin/login/passkey` | 公开，还没登录才要用它。凭通行密钥的签名 | 交签名，登录 |
| `POST /admin/verify/start` | 登录 | 重新验证：要一道题给通行密钥签名 |
| `POST /admin/verify` | 登录 | 重新验证：交动态码或签名，通过后 5 分钟内不再问 |
| `GET /admin/account` | 登录 | 登录方式和登录的设备 |
| `POST /admin/account/code/start` | 登录，要刚验证过身份 | 要一个新的动态码密钥和二维码 |
| `POST /admin/account/code` | 登录，要刚验证过身份 | 输入手机上的码，确认启用动态码 |
| `POST /admin/account/code/off` | 登录，要刚验证过身份 | 停用动态码 |
| `POST /admin/account/passkeys/start` | 登录，要刚验证过身份 | 登记通行密钥：要一道题 |
| `POST /admin/account/passkeys` | 登录，要刚验证过身份 | 登记通行密钥：交结果 |
| `POST /admin/account/passkeys/remove` | 登录，要刚验证过身份 | 删掉一个通行密钥 |
| `POST /admin/account/sessions/close` | 登录 | 让一台设备退出登录 |
| `POST /admin/account/sessions/close-others` | 登录 | 让其他设备都退出登录 |
| `POST /admin/logout` | 登录 | 退出登录 |

## 数据表

| 表 | 存什么 | 有没有个人信息 |
|---|---|---|
| `login_ticket` | 一次性链接 | 没有，只有指纹 |
| `login_session` | 登录的设备 | 站长用过的设备简称，比如“iPhone，Safari” |
| `login_passkey` | 通行密钥的公钥 | 站长给钥匙起的名字 |
| `login_authenticator` | 验证器应用，最多一个 | 没有，密钥是加密的 |

## 停用和移除

要换成别的登录插件，新的那个提供同名能力 `login` 就行。确认不用以后，删四张 `login_` 开头的表。

## 升级记录

### 0.1.0

第一版，没有升级步骤。原来就有这四张表的站点直接接着用，`login_origin` 没变、`vault` 的钥匙没换，登记过的通行密钥和动态码都还能用。Cookie 换了名字，已经登录的设备要重新登录一次。
