<img src="docs/banner.svg" width="100%" alt="登录：不用密码，认得你就行">

# 登录

无密码登录后台，支持通行密钥和动态验证码。也可以用服务器上生成的一次性链接登录，适合只有一个人用的后台。

## 做什么

- **通行密钥**：验指纹、面容或锁屏密码，换了网址就用不了，钓鱼网站骗不走。
- **一次性链接**：在服务器上生成，5 分钟有效，只能用一次。可以再加 6 位动态码。
- 改安全设置前要再验证一次身份，别的插件也能要求。
- 看得到登录着哪些设备，能让它们退出。久不用的能自动退出。
- 新设备登录会通知你。试错太多会歇 15 分钟。

不做的：多个用户、注册、短信、第三方账号。`user.id` 固定是 1。

## 安装和开关

```bash
pip install vendor/*.whl
```

```python
kit = Kit(Site(), [Login()])
```

1. 填 `login_origin`，必须是 https。**定了就不能改**，改了通行密钥全都用不了。写错了启动时就报错。
2. 站点把认人的事转给它：

```python
class Site(Host):
    def user(self, *perms):
        return self.kit.service("login").user(*perms)
```

3. 站点另写两个命令，给自己在服务器上用：

```python
login = kit.service("login")
with site.session() as db:
    print(login.new_link(db))   # 一次性登录链接，拿到的人就能进来，不要做成接口
    # login.reset(db)           # 手机丢了用：清掉所有登录方式和设备
    db.commit()
```

页面用现成的：`import login from 'eavekit-login-web/page.js'`，把 `login(host)` 放进 `createKit` 的 `plugins`。装了插件管理的站点，在后台装上就有。还没登录时的登录页要站点自己出，逻辑在 `web/index.js`。

要协议 0.1，SQLite、PostgreSQL、MySQL、MariaDB 都行，不用参数。

不能只停用它，不然谁也进不了后台。单种方式在 `login_ways` 里关，登记过的留着，再打开还能用。

它守着哪些规矩，见 [docs/safety.md](docs/safety.md)。

## 依赖

- 要一起装：[安全防护](https://github.com/eavekit/eavekit-plugin-safety) 0.1.x。站点自己给 `vault`、`safety` 的，在 `site.toml` 里写明替代，不然启动时报错，报错里有写法：

```toml
[replace]
"eavekit/eavekit-plugin-safety" = "site"
```

- 必须有的：两个能力，由站点或别的插件提供。

| 能力 | 用到的 |
|---|---|
| `vault` | `seal(用途, 文字)` 封起来，`open(用途, 密文)` 打开，打不开抛 `ValueError`，`tag(用途, 值)` 算不能反查的指纹。用途是 `login.code` 和 `ip` |
| `safety` | `limiter(几次, 几秒)` 给出一个限频的，它的 `hit(谁)` 说还行不行；`banned(db, 谁)`；`strike(db, 谁, 为什么, limit=5)` 记一次，够 5 次就封 |

- 给别人用的：能力 `login`。

| 名字 | 作用 |
|---|---|
| `user(*权限)` | 现在登录的人。没登录 401，没权限 403。`short_user` 是一样的 |
| `recent_user(*权限)` | 5 分钟内验证过身份的才行，不然 428，页面先让人验证再重来 |
| `session(request)` | 这个请求是哪次登录：`id`、`verified` 最近验证的时间（毫秒）、`way` 方式、`recent`。没有就是空的 |
| `sessions(db, user)` | 登录的设备 |
| `close(db, 会话)` | 让一台设备退出，不提交 |
| `new_link(db)`、`reset(db)` | 上面说的两个命令，不提交 |

- 发出的事件：登录前 `login.check(db, 方式, 设备)`，不想让进的抛 `HTTPException`；登录成功并提交以后 `login.done(方式, 方式的说明, 设备)`。提醒用 `host.notify`。
- 不连外面的服务。

## 设置

| 键 | 名字 | 默认 | 说明 |
|---|---|---|---|
| `login_origin` | 后台的地址 | 空 | 比如 `https://admin.example.com`，后面不带斜杠。**定了就不能改**，改了通行密钥全都用不了 |
| `login_site` | 站点的名字 | `后台` | 显示在通行密钥和验证器应用中 |
| `login_owner` | 站长的名字 | `站长` | 显示在通行密钥中 |
| `login_days` | 登录有效期（天） | `30` | 1 到 365 |
| `login_idle_days` | 闲置退出时间（天） | `0` | 超过此天数未使用的设备自动退出，1 到 365，0 表示不限。开着的页面会自己来取数据，也算在用 |
| `login_ways` | 启用的登录方式 | `passkey, link, code` | 必须包含 `link`，用于手机丢失时登录 |
| `login_verify` | 身份验证方式 | `passkey, link, code` | 更改安全设置前需要验证身份 |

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
| `GET /admin/account` | 登录 | 登录方式和登录的设备，每台最近用的是哪种方式 |
| `POST /admin/account/code/start` | 登录，要刚验证过身份 | 要一个新的动态码密钥和二维码 |
| `POST /admin/account/code` | 登录，要刚验证过身份 | 输入手机上的码，确认启用动态码 |
| `POST /admin/account/code/off` | 登录，要刚验证过身份 | 停用动态码 |
| `POST /admin/account/passkeys/start` | 登录，要刚验证过身份 | 登记通行密钥：要一道题 |
| `POST /admin/account/passkeys` | 登录，要刚验证过身份 | 登记通行密钥：交结果 |
| `POST /admin/account/passkeys/rename` | 登录，要刚验证过身份 | 给通行密钥改个名字 |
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

### 0.2.7

通行密钥的题不再占服务器的内存，同时来要的人再多，也不会让你手上那道提前过期。带的窗闩换到 1.2.2。登录过的设备、登记过的通行密钥都不受影响，升级时正登录到一半的重新点一次。

后台的按钮、提示、报错和设置名换成软件里通行的说法，例如“加通行密钥”改成“添加通行密钥”。设置的键、存着的值和接口都没有变，不用重新填。

要框架 0.1.25、窗闩 1.1。没有升级步骤，能直接退回 0.2.6。

### 0.2.6

MySQL、MariaDB 也能用了，以前建不了通行密钥的表。别的没有变。

要框架 0.1.25。没有升级步骤，能直接退回 0.2.5。

### 0.2.5

前端的写法换成 `blocks`，`loginPlugin({ menus })` 改成 `loginPlugin({ blocks })`，页面和地址不变。写明了库里哪几列是加密的，换主密钥前站点能自己核对，不用另外记。带上两张截图，插件管理 0.5.0 起在市场里看得到。页面上的时间按站点设的时区写（`host.zone`），站点没说就按设备的。

要框架 0.1.23，它不再认老写法。没有升级步骤。要退回 0.2.4，框架一起退到 0.1.22。

### 0.2.4

写上了标签，简介换成好懂的一句，插件管理 0.3.2 起看得到。功能没变，没有升级步骤，能直接退回 0.2.3。

### 0.2.3

后台有现成的“登录方式和设备”页，装了插件管理的站点，装上就有。要框架 0.1.10。自己给 `vault`、`safety` 的站点，升级时在 `site.toml` 加上“依赖”里写的替代。没有升级步骤，能直接退回 0.2.2。

### 0.2.2

登录一次管几天只收 1 到 365，多久没用要重新登录只收 0 到 365。设置页存不下别的；已经存着的不合范围，按默认的 30 天和不管来算，记进日志，不再挡住启动。没有升级步骤，能直接退回 0.2.1。退回 0.2.1 前，先把天数改到范围内。

### 0.2.1

后台能按名字找到它来安装。改登录方式、期限和后台的地址，要重新验证身份。要框架 0.1.5。没有升级步骤，能直接退回 0.2.0。

### 0.2.0

通行密钥能改名，设备列表写明用的哪种方式，能让太久没用的设备自动退出，默认不开。没有升级步骤，能直接退回 0.1.0。

### 0.1.0

第一版，没有升级步骤。原来就有这四张表的站点直接接着用，`login_origin` 没变、`vault` 的钥匙没换，登记过的通行密钥和动态码都还能用。Cookie 换了名字，已经登录的设备要重新登录一次。

## 动手改

```bash
pip install vendor/*.whl
pip install --find-links vendor -e '.[dev]'
pytest && (cd web && node --test)
```

[怎么测](https://github.com/eavekit/eavekit/blob/main/docs/test-a-plugin.md) · [怎么发版](https://github.com/eavekit/eavekit/blob/main/docs/release.md)
