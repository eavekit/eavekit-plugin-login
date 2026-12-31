"""登录：动态验证码、通行密钥、重新验证、设备管理。通行密钥用一把软件模拟的钥匙。"""
import hashlib
import json
import struct
import time
from typing import Annotated, Any

import cbor2
import pytest
from conftest import ADMIN
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from eavekit import Plugin, Refuse
from fastapi import HTTPException, Request
from fastapi.testclient import TestClient
from sqlalchemy import select, text, update
from sunlatch import totp
from webauthn.helpers import bytes_to_base64url

from eavekit_login.asked import Asked
from eavekit_login.device import device_name
from eavekit_login.people import Member
from eavekit_login.store import Base, LoginSession, now_ms


def _cose(key):
    n = key.secret.public_key().public_numbers()
    return cbor2.dumps({1: 2, 3: -7, -1: 1, -2: n.x.to_bytes(32, "big"), -3: n.y.to_bytes(32, "big")})


class Key:
    """一把通行密钥。verified=False 表示没有验指纹或锁屏密码。"""
    def __init__(self, host="admin.example.com", origin=ADMIN):
        self.secret, self.id, self.count, self.host, self.origin = ec.generate_private_key(ec.SECP256R1()), b"key-one-key-one-", 0, host, origin

    def _client(self, kind, options):
        return json.dumps({"type": kind, "challenge": options["challenge"], "origin": self.origin, "crossOrigin": False}).encode()

    def _auth(self, flags):
        return hashlib.sha256(self.host.encode()).digest() + bytes([flags]) + struct.pack(">I", self.count)

    def _out(self, response):
        name = bytes_to_base64url(self.id)
        return {"id": name, "rawId": name, "type": "public-key", "response": {k: bytes_to_base64url(v) for k, v in response.items()}}

    def create(self, options, verified=True):
        cose = _cose(self)
        auth = self._auth(0x45 if verified else 0x41) + bytes(16) + struct.pack(">H", len(self.id)) + self.id + cose
        return self._out({"clientDataJSON": self._client("webauthn.create", options), "attestationObject": cbor2.dumps({"fmt": "none", "attStmt": {}, "authData": auth})})

    def get(self, options, verified=True):
        self.count += 1
        client, auth = self._client("webauthn.get", options), self._auth(0x05 if verified else 0x01)
        return self._out({"clientDataJSON": client, "authenticatorData": auth, "signature": self.secret.sign(auth + hashlib.sha256(client).digest(), ec.ECDSA(hashes.SHA256()))})


def turn_on_code(admin):
    got = admin.post("/admin/account/code/start").json()
    if now_ms() % 30_000 > 28_000:  # 正好要换下一格，等一下，免得时有时无
        time.sleep(2.1)
    step = now_ms() // 30_000 - 1  # 用上一格的码，这一格的留给后面登录
    assert admin.post("/admin/account/code", json={"step": got["id"], "code": totp.code_at(got["secret"], step)}).json() == {"ok": True}
    return got["secret"]


def add_key(admin, key):
    start = admin.post("/admin/account/passkeys/start").json()
    return admin.post("/admin/account/passkeys", json={"id": start["id"], "credential": key.create(start["options"]), "name": "手机"})


def age_login(site):
    with site.session() as db:
        db.execute(update(LoginSession).values(verified=now_ms() - 6 * 60_000))
        db.commit()


def test_link_then_code(admin, visitor, ticket):
    secret, other = turn_on_code(admin), visitor()
    step = other.post("/admin/login", json={"key": ticket()}).json()["step"]
    assert other.get("/admin/account").status_code == 401
    got = other.post("/admin/login/code", json={"step": step, "code": "000000"}).json()
    assert got["ok"] is False and got["step"] != step
    assert other.post("/admin/login/code", json={"step": step, "code": "000000"}).status_code == 401  # 编号只能用一次
    code = totp.code_at(secret, now_ms() // 30_000)
    assert other.post("/admin/login/code", json={"step": got["step"], "code": code}).json() == {"ok": True}
    assert other.get("/admin/account").status_code == 200
    # 同一个码不能再用
    third = visitor()
    step = third.post("/admin/login", json={"key": ticket()}).json()["step"]
    assert third.post("/admin/login/code", json={"step": step, "code": code}).json()["ok"] is False


def test_five_wrong_codes_end_it(admin, visitor, ticket):
    turn_on_code(admin)
    other = visitor()
    step = other.post("/admin/login", json={"key": ticket()}).json()["step"]
    for left in range(4, -1, -1):
        step = other.post("/admin/login/code", json={"step": step, "code": "000000"}).json()["step"]
        assert bool(step) == bool(left)


def test_passkey(admin, visitor):
    key, other = Key(), visitor()
    assert add_key(admin, key).status_code == 201
    start = other.post("/admin/login/passkey/start").json()
    assert "allowCredentials" not in start["options"] or not start["options"]["allowCredentials"]
    answer = key.get(start["options"])
    assert other.post("/admin/login/passkey", json={"id": start["id"], "credential": answer}).json() == {"ok": True}
    assert other.get("/admin/account").json()["passkeys"][0]["name"] == "手机"
    assert visitor().post("/admin/login/passkey", json={"id": start["id"], "credential": answer}).status_code == 401  # 重放


def test_others_asking_does_not_push_mine_out(admin, app):
    """没登录的人也能要题。要多少道，都不能让站长手上的那道作废，登录和重新验证都是。"""
    key = Key()
    add_key(admin, key)
    mine, again = admin.post("/admin/login/passkey/start").json(), admin.post("/admin/verify/start").json()
    for n in range(1200):
        other = TestClient(app, base_url=ADMIN, headers={"origin": ADMIN}, client=(f"198.51.{n // 250}.{n % 250}", 1))
        assert other.post("/admin/login/passkey/start").status_code == 200
    assert admin.post("/admin/verify", json={"id": again["id"], "credential": key.get(again["options"])}).status_code == 200
    assert admin.post("/admin/login/passkey", json={"id": mine["id"], "credential": key.get(mine["options"])}).status_code == 200


def test_each_ask_is_taken_once():
    now = [1_000_000.0]
    asked = Asked(300, clock=lambda: now[0])
    value = ("check login", "", b"\x00\xff" * 32)
    first, second = asked.put(value), asked.put(("add", "设备", b"b" * 64))
    padded = first.rstrip("=") + "=" * (-len(first.rstrip("=")) % 4) + "\n"  # 换个写法还是同一道
    assert asked.take(first) == value and asked.take(first) is None and asked.take(padded) is None
    assert Asked().take(second) is None  # 重启以后
    for bad in ("", "x", "题", second[:-6] + "AAAA==", "\ud800"):
        assert asked.take(bad) is None
    now[0] += 299
    assert asked.take(second) == ("add", "设备", b"b" * 64)
    third = asked.put(value[:2] + (b"c" * 64,))
    now[0] += 301
    assert asked.take(third) is None
    now[0] += 600
    fourth = asked.put(value[:2] + (b"d" * 64,))
    assert asked.take(fourth) and len(asked._used) == 1  # 早就过期的不再记着


@pytest.mark.parametrize("why", ["origin", "host", "unverified", "stranger", "counter", "purpose"])
def test_bad_passkeys(admin, visitor, why):
    key, other = Key(), visitor()
    add_key(admin, key)
    if why == "counter":  # 计数倒退说明钥匙可能被复制过
        key.count = 9
        start = other.post("/admin/login/passkey/start").json()
        assert other.post("/admin/login/passkey", json={"id": start["id"], "credential": key.get(start["options"])}).status_code == 200
        key.count = 3
    if why == "origin":
        key.origin = "https://evil.example"
    if why == "host":
        key.host = "evil.example"
    if why == "stranger":
        key.secret = ec.generate_private_key(ec.SECP256R1())
    start = admin.post("/admin/verify/start").json() if why == "purpose" else other.post("/admin/login/passkey/start").json()
    got = visitor().post("/admin/login/passkey", json={"id": start["id"], "credential": key.get(start["options"], verified=why != "unverified")})
    assert got.status_code == 401


def test_unverified_key_is_not_saved(admin):
    start = admin.post("/admin/account/passkeys/start").json()
    assert admin.post("/admin/account/passkeys", json={"id": start["id"], "credential": Key().create(start["options"], verified=False)}).status_code == 422
    assert admin.post("/admin/account/passkeys", json={"id": "x", "credential": {"id": 1}}).status_code == 422


def test_only_wrong_answers_count_when_verifying(admin):
    turn_on_code(admin)
    key = Key()
    add_key(admin, key)

    def right():
        start = admin.post("/admin/verify/start").json()
        return admin.post("/admin/verify", json={"id": start["id"], "credential": key.get(start["options"])}).status_code

    def wrong():
        return admin.post("/admin/verify", json={"code": "000000"}).status_code

    assert [right() for _ in range(8)] == [200] * 8
    assert [wrong() for _ in range(4)] == [422] * 4 and right() == 200
    assert (wrong(), wrong(), right()) == (422, 429, 429)  # 错满 5 次，对的也要等


def test_dangerous_things_need_a_fresh_check(admin, site):
    secret, key = turn_on_code(admin), Key()
    add_key(admin, key)
    age_login(site)
    asks = [("/admin/account/code/off", None), ("/admin/account/passkeys/start", None), ("/admin/account/passkeys/remove", {"id": "x"}),
            ("/admin/account/passkeys/rename", {"id": "x", "name": "y"})]
    for path, body in asks:
        assert admin.post(path, json=body).status_code == 428, path
    assert admin.post("/admin/verify", json={"code": "000000"}).status_code == 422
    assert admin.post("/admin/verify", json={"code": totp.code_at(secret, now_ms() // 30_000)}).status_code == 200
    assert admin.post("/admin/account/passkeys/start").status_code == 200
    age_login(site)
    start = admin.post("/admin/verify/start").json()
    assert admin.post("/admin/verify", json={"id": start["id"], "credential": key.get(start["options"])}).status_code == 200
    assert admin.post("/admin/account/code/off").status_code == 200


def test_devices(admin, site, visitor, ticket):
    other = visitor()
    other.post("/admin/login", json={"key": ticket()}, headers={"user-agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 20_0) Version/20.0 Safari/604.1"})
    rows = admin.get("/admin/account").json()["sessions"]
    phone = next(s for s in rows if not s["here"])
    assert len(rows) == 2 and phone["device"] == "iPhone，Safari"
    assert admin.post("/admin/account/sessions/close", json={"id": phone["id"]}).status_code == 200
    assert other.get("/admin/account").status_code == 401 and admin.get("/admin/account").status_code == 200
    for _ in range(2):
        visitor().post("/admin/login", json={"key": ticket()})
    assert admin.post("/admin/account/sessions/close-others").json() == {"count": 2}
    with site.session() as db:
        assert len(db.scalars(select(LoginSession)).all()) == 1


def test_reset_clears_every_way_in(admin, kit, site, visitor, ticket):
    turn_on_code(admin)
    add_key(admin, Key())
    with site.session() as db:
        kit.service("login").reset(db)
        db.commit()
    assert admin.get("/admin/account").status_code == 401
    assert visitor().post("/admin/login", json={"key": ticket()}).json() == {"ok": True}


def test_secrets_are_sealed(admin, site):
    secret = turn_on_code(admin)
    with site.session() as db:
        rows = str([db.execute(select(table)).all() for table in Base.metadata.sorted_tables])
    assert secret not in rows and secret[::-1] in rows
    assert admin.cookies["__Host-login"] not in rows


def test_unreadable_secret_lets_nobody_in(admin, site, visitor, ticket):
    """钥匙换过，存的动态码打不开：不能当成没有启用，也不能拿空密钥去比。"""
    turn_on_code(admin)
    with site.session() as db:
        db.execute(text("UPDATE login_authenticator SET sealed = 'x'"))
        db.commit()
    other = visitor()
    step = other.post("/admin/login", json={"key": ticket()}).json()["step"]
    assert step and other.post("/admin/login/code", json={"step": step, "code": "328482"}).json()["ok"] is False


def test_device_names():
    assert device_name("Mozilla/5.0 (Windows NT 10.0) Chrome/150 Safari/537 Edg/150") == "Windows 电脑，Edge"
    assert device_name("") == "未知设备"


def test_ways_can_be_closed(admin, site):
    """关掉的方式页面不显示，接口也不认。改了马上生效。"""
    site.stored |= {"login_ways": "link", "login_verify": "link"}
    assert admin.get("/admin/login").json() == {"ways": ["link"]}
    for path in ("/admin/login/passkey/start", "/admin/account/passkeys/start", "/admin/account/code/start"):
        assert admin.post(path).status_code == 404


@pytest.mark.parametrize("bad", [{"login_origin": ""}, {"login_origin": ADMIN + "/"}, {"login_ways": "passkey"}, {"login_ways": "link, sms"},
                                 {"login_ways": "link", "login_verify": "code"}, {"login_verify": ""}, {"login_verify": "link，sms"}])
def test_wrong_settings_stop_the_start(kit, site, bad):
    site.stored |= bad
    with pytest.raises(ValueError, match="login_"):
        kit.start()


def test_wrong_settings_never_loosen(admin, site):
    """运行中改错了：链接总能进，重新验证一种都不认。"""
    site.stored |= {"login_ways": "sms", "login_verify": "sms"}
    assert admin.get("/admin/login").json() == {"ways": ["link", "code"]}
    assert admin.post("/admin/account/code/off").status_code == 428


@pytest.mark.parametrize("wrong", ["passkey, link, cod", "passkey;link;code", "passkey", ""])
def test_wrong_ways_still_ask_for_the_code(admin, site, visitor, ticket, wrong):
    """设置过动态码的，看不懂写的是什么时照样要，不能只凭链接进来。"""
    turn_on_code(admin)
    site.stored["login_ways"] = wrong
    assert visitor().post("/admin/login", json={"key": ticket()}).json()["step"]
    site.stored["login_ways"] = "passkey, link"  # 写对了，是真的关掉
    assert visitor().post("/admin/login", json={"key": ticket()}).json() == {"ok": True}


@pytest.mark.parametrize("days,used", [(0, 30), (-5, 30), (9999, 30), (365, 365)])
def test_wrong_days_lock_nobody_out(kit, site, visitor, ticket, days, used):
    """设置页存不下；早就存着的当没填，后台照样启动，登录照样能用。"""
    site.stored |= {"login_days": days, "login_idle_days": 9999 if days != used else 365}
    kit.start()
    other = visitor()
    done = other.post("/admin/login", json={"key": ticket()})
    assert f"Max-Age={used * 86_400};" in done.headers["set-cookie"] and other.get("/admin/account").status_code == 200


@pytest.mark.parametrize("key,value", [("login_days", 0), ("login_days", 366), ("login_idle_days", -1), ("login_idle_days", 9999)])
def test_wrong_days_are_not_saved(kit, key, value):
    with pytest.raises(Refuse):
        kit.clean_setting(key, value)


def test_verify_only_by_passkey(admin, site):
    """只认通行密钥时，用链接进来的能登记第一个，登记以后就得用它验证。"""
    site.stored["login_verify"], key = "passkey", Key()
    assert add_key(admin, key).status_code == 201
    assert admin.post("/admin/account/code/start").status_code == 428
    assert admin.post("/admin/verify", json={"code": "123456"}).status_code == 404
    start = admin.post("/admin/verify/start").json()
    assert admin.post("/admin/verify", json={"id": start["id"], "credential": key.get(start["options"])}).status_code == 200
    assert admin.post("/admin/account/code/start").status_code == 200


def test_owner_is_told_and_it_is_noted(kit, site, visitor, ticket):
    visitor().post("/admin/login", json={"key": ticket()}, headers={"user-agent": "iPhone Safari"})
    kit.settle()
    assert site.log == [("login", "iPhone，Safari", "链接")]
    assert site.told[0][0] == [1] and site.told[0][1].startswith("iPhone，Safari，登录方式：链接")


def test_others_can_refuse_a_login(kit, site, visitor, ticket):
    """拦下来的不算登录，链接还能再用；登录之后的事出错，不影响登录。"""
    def refuse(db, way, device):
        raise HTTPException(403, "现在不让进")

    class Watcher(Plugin):
        name, on = "watcher", {"login.check": refuse}

    kit.plugins.append(Watcher)
    link, other = ticket(), visitor()
    assert other.post("/admin/login", json={"key": link}).status_code == 403
    assert other.get("/admin/account").status_code == 401
    kit.settle()
    assert site.told == site.log == []
    Watcher.on, site.notify = {}, lambda *_: 1 / 0
    assert other.post("/admin/login", json={"key": link}).status_code == 200
    kit.settle()
    assert other.get("/admin/account").status_code == 200


def test_too_many_wrong_links(kit, visitor, ticket):
    """五次就封，但拿着对的链接还能进来。"""
    other, link = visitor(), ticket()
    assert [other.post("/admin/login", json={"key": "x"}).status_code for _ in range(6)] == [401] * 5 + [429]
    assert kit.plugins[0].bans
    assert other.post("/admin/login", json={"key": link}).status_code == 200


def test_only_our_own_page_can_change_things(admin, visitor, ticket):
    for origin in ("https://evil.example", "https://admin.example.com:8443", ""):
        assert admin.post("/admin/logout", headers={"origin": origin}).status_code == 403
        assert visitor().post("/admin/login", json={"key": ticket()}, headers={"origin": origin}).status_code == 403
    assert admin.post("/admin/logout").status_code == 200 and admin.get("/admin/account").status_code == 401


def test_old_logins_expire_and_are_swept(admin, kit, site):
    with site.session() as db:
        db.execute(update(LoginSession).values(until=now_ms() - 1))
        db.commit()
    assert admin.get("/admin/account").status_code == 401
    with site.background() as db:
        kit.plugins[1].sweep(db)
        assert not db.scalars(select(LoginSession)).all()


def test_unused_devices_go_when_asked(admin, kit, site):
    """默认不管；打开后太久没用的马上失效，单点登录看到的设备里也没有它。用着的不受影响。"""
    def unused(days):
        with site.session() as db:
            db.execute(update(LoginSession).values(seen=now_ms() - days * 86_400_000 + 60_000))
            db.commit()
    unused(20)
    assert admin.get("/admin/account").json()["sessions"][0]["way"] == "link"
    site.stored["login_idle_days"] = 7
    assert admin.get("/admin/account").status_code == 200  # 刚才那次算用过了
    unused(7)
    assert admin.get("/admin/account").status_code == 200
    unused(8)
    assert admin.get("/admin/account").status_code == 401
    with site.background() as db:
        assert kit.service("login").sessions(db, Member()) == []
        kit.plugins[1].sweep(db)
        assert not db.scalars(select(LoginSession)).all()


def test_rename_passkey(admin):
    add_key(admin, Key())
    (key,) = admin.get("/admin/account").json()["passkeys"]
    rename = lambda name, id=key["id"]: admin.post("/admin/account/passkeys/rename", json={"id": id, "name": name}).status_code
    assert rename(" 新手机 ") == 200 and rename("") == rename("长" * 41) == 422 and rename("x", "没有") == 404
    assert [k["name"] for k in admin.get("/admin/account").json()["passkeys"]] == ["新手机"]


def test_ability_for_other_plugins(admin, app, kit, site):
    """别的插件认的是同一个人；没有权限的 403；close 不替调用的人提交。"""
    login = kit.service("login")

    @app.get("/who")
    def who(me: Annotated[Any, site.short_user("notes:read")], request: Request):
        here = login.session(request)
        return {"id": me.id, "session": here.id, "way": here.way}

    @app.get("/risky")
    def risky(me: Annotated[Any, login.recent_user("notes:read")]):
        return me.id

    @app.get("/open")
    def anyone(request: Request):
        return login.session(request)

    me = admin.get("/who").json()
    assert (me["id"], me["way"]) == (1, "link") and admin.get("/risky").json() == 1 and admin.get("/open").json() is None
    age_login(site)
    assert admin.get("/risky").status_code == 428
    site.denied = {"notes:read"}
    assert admin.get("/who").status_code == admin.get("/risky").status_code == 403
    site.denied = set()
    with site.session() as db:
        assert [s["id"] for s in login.sessions(db, Member())] == [me["session"]]
        assert login.close(db, me["session"])
    assert admin.get("/who").status_code == 200
    with site.session() as db:
        login.close(db, me["session"])
        db.commit()
    assert admin.get("/who").status_code == 401
