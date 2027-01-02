<img src="docs/banner.svg" width="100%" alt="Login: no password needed, as long as it knows you">

# Login

[简体中文](README.md) | English

[![Version](https://img.shields.io/github/v/release/eavekit/eavekit-plugin-login?label=Version)](https://github.com/eavekit/eavekit-plugin-login/releases/latest)
[![Tests](https://img.shields.io/github/actions/workflow/status/eavekit/eavekit-plugin-login/check.yml?event=pull_request&label=Tests)](https://github.com/eavekit/eavekit-plugin-login/actions/workflows/check.yml)
[![Framework](https://img.shields.io/badge/dynamic/regex?url=https%3A%2F%2Fraw.githubusercontent.com%2Feavekit%2Feavekit-plugin-login%2Fmain%2Fpyproject.toml&search=eavekit%3E%3D%28%5B0-9.%5D%2B%29&replace=%E2%89%A5%20$1&label=Framework&color=blue)](https://github.com/eavekit/eavekit/releases)
[![Python](https://img.shields.io/python/required-version-toml?tomlFilePath=https%3A%2F%2Fraw.githubusercontent.com%2Feavekit%2Feavekit-plugin-login%2Fmain%2Fpyproject.toml&label=Python)](https://www.python.org/downloads/)
[![License](https://img.shields.io/github/license/eavekit/eavekit-plugin-login?label=License)](LICENSE)

Sign in to the admin panel without a password, with passkeys, authenticator codes and support for several users.

## What it does

- **Passkeys**: verify with your fingerprint, face or screen lock. They work only on the right website, which protects you from phishing sites.
- **One-time links**: created on the server, valid for 5 minutes and usable once. You can add a 6-digit authenticator code.
- Identity is verified again before security settings are changed. Other plugins can ask for this too.
- See the devices that are signed in and sign them out. Devices that haven't been used for a long time can be signed out automatically.
- People are told when a new device signs in to their account. Too many attempts pause signing in for 15 minutes.
- **Several users**: administrators add users and send invitation links, and each person registers their own passkey when accepting. Everyone can see and change only their own sign-in methods and devices.
- **User management**: rename, disable, enable and delete users, sign them out of all devices, and reset their sign-in methods if a device is lost.
- Available in Simplified Chinese and English.

Users are either owners or members. Owners have every permission. Members have none and can manage only their own sign-in methods. To give permissions by role, install the Access Control plugin. Sites with only one user work as before after upgrading and don't show user management.

It doesn't support open registration, text messages, recovery by email or third-party accounts.

## Install and turn on

Requires protocol 0.1 and framework 0.1.32. Supports SQLite, PostgreSQL, MySQL and MariaDB. Creating the plugin takes no arguments.

```bash
pip install vendor/*.whl
```

```python
kit = Kit(Site(), [Login()])
```

1. Fill in `login_origin`. It must use https. **It can't be changed once set**, because all passkeys would stop working. A mistake here causes an error at startup.
2. Your site identifies users through the plugin:

```python
class Site(Host):
    def user(self, *perms):
        return self.kit.service("login").user(*perms)
```

3. Your site writes two more commands, for use on the server:

```python
login = kit.service("login")
with site.session() as db:
    print(login.new_link(db))   # one-time sign-in link. Anyone who has it can sign in, so don't offer it as a route
    # login.reset(db)           # for a lost phone: clears all sign-in methods and devices
    db.commit()
```

With several users, give both functions the user ID, for example `login.new_link(db, 2)`. Sites that support several users as described in the next section don't need to write these, and use the plugin's own commands.

On a site with Plugin Manager, install it from the admin panel and it's ready to use. To add the page yourself:

```js
import login from 'eavekit-login-web/page.js'
```

Put `login(host)` in the `plugins` of `createKit`. Your site provides the sign-in page. The logic is in `web/index.js`.

### Support several users

Without this there's only one user and you can't add more. It takes three steps. For a complete example site, see [examples/many.py](examples/many.py).

1. Your site hands user lookups and permission checks to the Login plugin, and declares `people`:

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

`can` must not return `True` for everyone, or the plugin refuses to add users. If there are already several users, only owners can sign in and Alerts says so.

2. Your site's sign-in page recognizes links that start with `#invite=` and shows the page for accepting an invitation:

```js
import { linkIn } from 'eavekit-login-web'
import { createJoinPage } from 'eavekit-login-web/page.js'

const [kind, key] = linkIn()
if (key) history.replaceState(null, '', location.pathname) // the link can sign in, so don't leave it in the address bar
if (kind === 'invite') show(createJoinPage(host, key)) // replace show with the way your site shows a component
```

3. Check your site's own routes. Until now only the owner could sign in, so routes that only require signing in can now be called by members too. Where that should be restricted, name the permission: `host.user("some-permission")`.

The existing account has ID 1 and is the first owner. On a new site, run `login link 1` to create a sign-in link, and add a passkey after signing in. Once Access Control is installed, run `access owner 1` to name the owner. From then on, it manages owners and roles.

### Commands

Only on sites that declare `people`. Run them on the server:

| Command | What it's for |
|---|---|
| `login link [id]` | Creates a sign-in link, valid for 5 minutes. With only one user, you can leave out the ID |
| `login reset id` | Clears all of a user's sign-in methods and devices. For owners, this is the only way to reset |
| `login owner id` | Makes a user an owner. With Access Control installed, use `access owner` instead |
| `login users` | Lists users |
| `login restored` | Run after restoring the database from a backup: signs out all devices, makes all links invalid and skips a range of user IDs |
| `login check-rollback` | Run before rolling back to 0.2.x. Shows who could sign in afterwards |

### Disabling

You can't just disable this plugin, because nobody could get into the admin panel. Switch to another login plugin first. To turn off a single sign-in method, use `login_ways`. What's registered is kept and works again when you turn it back on.

For the security rules, see [docs/safety.md](docs/safety.md) (Chinese).

## Dependencies

- Install together with: [Safeguards](https://github.com/eavekit/eavekit-plugin-safety) 0.1.x. If your site provides `vault` and `safety` itself, say so in `site.toml`. Otherwise startup fails with an error that shows how to write it:

```toml
[replace]
"eavekit/eavekit-plugin-safety" = "site"
```

- Required: two capabilities, from the site or another plugin.

| Capability | Functions used |
|---|---|
| `vault` | `seal(purpose, text)` encrypts, `open(purpose, sealed)` decrypts and raises `ValueError` if it can't, and `tag(purpose, value)` calculates a fingerprint that can't be reversed. The purposes are `login.code` and `ip` |
| `safety` | `limiter(count, seconds)` returns a rate limiter whose `hit(who)` says whether it's allowed; `banned(db, who)` says whether someone is banned; `strike(db, who, reason, limit=5)` records suspicious behavior and bans after 5 times |

- Optional: the `access` capability from Access Control 0.1.x. Once installed, it decides who has which permissions and who can manage whom.
- If you use it with Single Sign-On, that plugin has to be 0.2.8 or later.

- For other plugins: the `login` capability.

| Name | What it's for |
|---|---|
| `user(*permissions)` | Returns the signed-in user. Returns 401 if not signed in and 403 without permission. `short_user` is the same |
| `recent_user(*permissions)` | Requires identity to have been verified within 5 minutes, and returns 428 otherwise. The page then verifies and tries again |
| `session(request)` | Returns the sign-in for a request: `id`, `verified` is when identity was last verified (in milliseconds), `way` is the sign-in method, and `recent`. Empty if there's none |
| `sessions(db, user)` | Returns the devices the user is signed in on. Empty for disabled users |
| `close(db, session)` | Signs out one device without committing the transaction |
| `new_link(db, id)`, `reset(db, id)` | Create a sign-in link and clear sign-in methods, without committing the transaction. With only one user, you can leave out the ID |
| `step_up(request)` | Returns 428 if identity wasn't verified within 5 minutes. For your site's `step_up` |
| `can`, `who_can`, `person`, `people`, `everyone` | For your site's functions of the same names. See “Support several users” |

- Events it sends: `login.check(db, way, device)` before signing in, where raising `HTTPException` refuses it; and `login.done(way, description, device)` after signing in and committing. Notifications use `host.notify`. The events below include the user ID:

| Event | When |
|---|---|
| `login.entered(id, description, device)` | After signing in and committing |
| `login.joined(id, inviter, device)` | After accepting an invitation and committing |
| `login.reset(id, actor)` | After an administrator reset the sign-in methods and it was committed |
| `login.purged(db, id)` | When a user is deleted, in the same transaction. Plugins that store data about this user should clean it up now |

- Events it receives: `access.changed(db, ids)`, to check the owners again after Access Control changes roles.
- It doesn't connect to outside services.

## Settings

| Key | Name | Default | Description |
|---|---|---|---|
| `login_origin` | Admin panel address | Empty | For example `https://admin.example.com`, with no slash at the end. **Can't be changed once set**, because all passkeys would stop working |
| `login_site` | Site name | `后台` (“Admin panel”) | Shown with passkeys and in authenticator apps |
| `login_owner` | Owner's name | `站长` (“Owner”) | Shown with passkeys. If the user with ID 1 is renamed, the new name is used |
| `login_days` | Stay signed in for | `30` | In days, 1 to 365 |
| `login_idle_days` | Sign out when idle for | `0` | Devices not used for this many days are signed out. 1 to 365, or 0 for no limit. An open page fetches data on its own, which counts as being used |
| `login_ways` | Sign-in methods | `passkey, link, code` | Must include `link`, for signing in when a phone is lost |
| `login_verify` | Ways to verify identity | `passkey, link, code` | Identity is verified before security settings are changed |

A mistake made while running only makes things stricter: sign-in methods it doesn't recognize count as off, and `link` is always on. If any of the ways to verify identity is wrong, none of them is accepted.

## Permissions

| Key | What it allows | Suggested for |
|---|---|---|
| `login:read` | View users | Administrators |
| `login:manage` | Add, invite, rename, disable, enable and delete users, and sign them out of all devices | Administrators |
| `login:reset` | Reset other people's sign-in methods, except owners' | A few administrators. Anyone with this permission can sign in as someone else |

Managing your own sign-in methods and devices only needs signing in. You can't change users who have permissions you don't have, and you can't disable or delete yourself or the last owner. Without Access Control, only owners have these three permissions.

## API

| Route | Who can call it | What it does |
| --- | --- | --- |
| `GET /admin/login` | Public, for the sign-in page. Returns only names | Returns the sign-in methods that are on |
| `POST /admin/login` | Public, with a one-time link created on the server | Signs in with a one-time link. If an authenticator code is on, returns an ID for the next step |
| `POST /admin/login/code` | Public, with the ID from the previous step and a code | The second step of signing in with a link: submits the 6-digit authenticator code |
| `POST /admin/login/passkey/start` | Public. Returns a challenge that can be used once | Gets a challenge for a passkey to sign |
| `POST /admin/login/passkey` | Public, with a passkey's signature | Submits the signature and signs in |
| `POST /admin/verify/start` | Anyone signed in | Verifying again: gets a challenge for a passkey to sign |
| `POST /admin/verify` | Anyone signed in | Verifying again: submits an authenticator code or signature. Isn't needed again for 5 minutes |
| `GET /admin/account` | Anyone signed in | Returns sign-in methods and signed-in devices, with the method each device used last |
| `POST /admin/account/code/start` | Anyone signed in, with a recent identity check | Gets a new authenticator secret and QR code |
| `POST /admin/account/code` | Anyone signed in, with a recent identity check | Submits the code from the phone and turns on authenticator codes |
| `POST /admin/account/code/off` | Anyone signed in, with a recent identity check | Turns off authenticator codes |
| `POST /admin/account/passkeys/start` | Anyone signed in, with a recent identity check | Adding a passkey: gets a challenge |
| `POST /admin/account/passkeys` | Anyone signed in, with a recent identity check | Adding a passkey: submits the result |
| `POST /admin/account/passkeys/rename` | Anyone signed in, with a recent identity check | Renames a passkey |
| `POST /admin/account/passkeys/remove` | Anyone signed in, with a recent identity check | Deletes a passkey |
| `POST /admin/account/sessions/close` | Anyone signed in | Signs out one device |
| `POST /admin/account/sessions/close-others` | Anyone signed in | Signs out all other devices |
| `POST /admin/account/seen` | Anyone signed in | Confirms having seen the notice that sign-in methods were reset |
| `POST /admin/logout` | Anyone signed in | Signs out |
| `POST /admin/invite` | Public, with an invitation link | Returns the site's name and the invited person's name, without using up the link |
| `POST /admin/invite/start` | Public, with an invitation link. Returns a challenge that can be used once | Accepting an invitation: gets a challenge for registering a passkey |
| `POST /admin/invite/finish` | Public, with an invitation link and the registration result | Accepting an invitation: registers the passkey, enables the account and signs in |
| `GET /admin/users` | `login:read` | Returns users, their status and number of devices, 50 at a time |
| `POST /admin/users/find` | `login:read` | Searches users by name |
| `POST /admin/users` | `login:manage`, with a recent identity check | Adds a user and returns an invitation link, only once |
| `POST /admin/users/{id}` | `login:manage`, with a recent identity check | Renames a user |
| `POST /admin/users/{id}/invite` | `login:manage`, with a recent identity check | Invites again. The earlier link stops working |
| `POST /admin/users/{id}/disable` | `login:manage`, with a recent identity check | Disables a user and signs out all their devices right away |
| `POST /admin/users/{id}/enable` | `login:manage`, with a recent identity check | Enables a user. Their passkeys work again |
| `POST /admin/users/{id}/remove` | `login:manage`, with a recent identity check | Deletes a user who is disabled or waiting to join. The ID isn't used again |
| `POST /admin/users/{id}/logout` | `login:manage`, with a recent identity check | Signs a user out of all devices |
| `POST /admin/users/{id}/reset` | `login:reset`, with a recent identity check | Clears all of a user's sign-in methods and returns a link to register again, only once |
| `POST /admin/users/{id}/owner` | `login:manage`, with a recent identity check | Makes a user an owner or removes that. Not available with Access Control installed |

## Tables

| Table | What it stores | Personal data |
|---|---|---|
| `login_users` | Each user's name, status and whether they're an owner | The name. Only the ID is kept after a user is deleted |
| `login_user_sessions` | Signed-in devices | A short device name, such as “iPhone, Safari” |
| `login_user_passkeys` | Public keys of passkeys | The names people gave their passkeys |
| `login_user_codes` | Authenticator apps, one for each person at most | No, the secret is encrypted |
| `login_links` | Sign-in and invitation links | No, only fingerprints |
| `login_state` | The next user ID | No |
| `login_ticket`, `login_session`, `login_passkey`, `login_authenticator` | Links, devices, passkeys and authenticator of ID 1, the same as in 0.2.x | As above |

ID 1 keeps using the original four tables, so that you can roll back to 0.2.x. Once ID 1 is disabled, deleted or no longer an owner, its data moves to the new tables. To roll back to 0.2.x after that, you have to create a sign-in link on the server again.

## Disable and remove

To switch to another login plugin, the new one only has to provide the same `login` capability. Once you're sure you no longer need this one, drop all tables that start with `login_`.

## Upgrade notes

For what changed in each version, how to upgrade and whether you can roll back, see [CHANGELOG.md](CHANGELOG.md) (Chinese).

## Development

```bash
pip install vendor/*.whl
pip install --find-links vendor -e '.[dev]'
pytest && (cd web && node --test)
```

[Testing](https://github.com/eavekit/eavekit/blob/main/docs/en/test-a-plugin.md) · [Releasing](https://github.com/eavekit/eavekit/blob/main/docs/release.md) (Chinese)

## License

[Apache-2.0](LICENSE)
