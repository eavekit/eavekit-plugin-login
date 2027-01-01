"""和真的权限、单点登录、安全防护一起跑。这几个插件不是依赖，没装就跳过；发版前要装上跑一遍。"""
import base64
import hashlib
import json
import threading
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest
from conftest import ADMIN
from eavekit import Host, Kit
from fastapi import FastAPI
from many import Many, Town
from sqlalchemy import select, text

from eavekit_login import Login
from eavekit_login.store import LoginSession, User

access = pytest.importorskip("eavekit_access")
safety = pytest.importorskip("eavekit_safety")
sso = pytest.importorskip("eavekit_sso")
APP = {"id": "notes", "name": "便签", "secret": "s" * 32, "back": "https://notes.example.com/back"}


class Full(Many):
    """操作日志交给安全防护记：站点没有自己写 audit 才会转过去。"""
    audit = Host.audit

    def __init__(self, folder, pool=1):
        super().__init__(folder, pool)
        self.stored |= {"sso_origin": ADMIN, "sso_apps": json.dumps([APP])}


class Three(Town):
    def __init__(self, folder, pool=1):
        self.site = Full(folder, pool)
        self.kit = self.site.kit = Kit(self.site, [safety.Safety(base64.b64encode(b"k" * 32).decode()), Login(), access.Access(), sso.Sso()])
        self.kit.prepare()
        assert self.command("access", "owner", user=1) == 0
        self.kit.start()
        self.app = FastAPI()
        self.app.include_router(self.kit.router())
        self.keys = 0
        self.owner = self.browser()
        assert self.owner.post("/admin/login", json={"key": self.link()}).json() == {"ok": True}

    def command(self, plugin, name, **args):
        import argparse
        p = next(p for p in self.kit.plugins if p.name == plugin)
        run = next(c.run for c in p.commands if c.name == name)
        return (getattr(p, run) if isinstance(run, str) else run)(argparse.Namespace(**args))

    def role(self, name, *perms):
        v = self.owner.get("/access/roles").json()["version"]
        got = self.owner.post("/access/roles", json={"version": v, "name": name, "perms": list(perms)})
        assert got.status_code in (200, 201), got.text
        return next(r["id"] for r in self.owner.get("/access/roles").json()["items"] if r["name"] == name)

    def give(self, user, *roles, by=None):
        by = by or self.owner
        v = by.get("/access/roles").json()["version"]
        return by.post(f"/access/users/{user}", json={"version": v, "roles": list(roles)})

    def sign_in(self, who):
        """走一遍单点登录，返回换来的身份证明里是谁，没成就返回状态码。"""
        code = self.sso_code(who)
        return code if isinstance(code, int) else self.swap(code)

    def sso_code(self, who):
        ask = {"response_type": "code", "client_id": "notes", "redirect_uri": APP["back"], "scope": "openid profile", "state": "x", "nonce": "n",
               "code_challenge": base64.urlsafe_b64encode(hashlib.sha256(b"v" * 50).digest()).decode().rstrip("="), "code_challenge_method": "S256"}
        to = who.get("/v1/sso/authorize?" + urlencode(ask), follow_redirects=False).headers["location"]
        got = who.post("/admin/sso/continue", json={"ticket": to.split("#sso=")[1]})
        return got.status_code if got.status_code != 200 else parse_qs(urlsplit(got.json()["to"]).query)["code"][0]

    def swap(self, code):
        got = self.browser().post("/v1/sso/token", data={"grant_type": "authorization_code", "code": code, "redirect_uri": APP["back"], "code_verifier": "v" * 50,
                                                         "client_id": "notes", "client_secret": APP["secret"]})
        if got.status_code != 200:
            return got.json()["error"]
        claims = got.json()["id_token"].split(".")[1]
        told = json.loads(base64.urlsafe_b64decode(claims + "=" * (-len(claims) % 4)))
        return told["sub"], told["name"]


@pytest.fixture
def town(tmp_path):
    it = Three(tmp_path)
    yield it
    it.close()


def test_roles_decide(town):
    """装了权限插件：站长标记清掉，谁能做什么、谁能动谁都听它的。"""
    with town.site.session() as db:
        assert not db.scalars(select(User).where(User.owner)).all()
    helper, one, _ = town.member("李四")
    plain, two, _ = town.member("王五")
    assert one.get("/admin/users").status_code == 403
    role = town.role("管人", "login:read", "login:manage")
    assert town.give(helper, role).status_code == 200
    assert one.get("/admin/users").status_code == 200  # 下一个请求就生效
    assert one.post(f"/admin/users/{plain}/reset").status_code == 403  # 没给重设
    assert one.post("/admin/users/1/disable").status_code == 409  # 他是最后一名站长，先拦在这里
    assert one.post("/admin/users/1/reset").status_code == one.post("/admin/users/1/logout").status_code == 403
    rows = {u["id"]: u for u in one.get("/admin/users").json()["items"]}
    assert rows[1]["owner"] and not rows[1]["can"] and rows[plain]["can"]
    assert one.post(f"/admin/users/{plain}/disable").status_code == 200 and two.get("/admin/account").status_code == 401
    assert town.owner.post(f"/admin/users/{helper}/owner", json={"owner": True}).status_code == 404
    # 比自己权限高的人动不了，停用着的也一样
    more = town.role("更高", "safety:read")
    assert town.give(plain, more).status_code == 200
    for what in ("enable", "remove"):
        assert one.post(f"/admin/users/{plain}/{what}").status_code == 403, what
    assert town.owner.post(f"/admin/users/{plain}/remove").status_code == 200
    with town.site.session() as db:
        assert plain not in {r.user_id for r in db.execute(text("SELECT user_id FROM access_members"))}
        log = str(db.execute(text("SELECT actor, action, target FROM audit_log")).all())
    assert "user.disable" in log and "李四" not in log


def test_links_follow_the_senders_rights(town):
    """用链接时再核对：对方有了更高的角色，或者发的人没了权限，链接就失效。"""
    helper, one, _ = town.member("李四")
    able, high = town.role("管人", "login:read", "login:manage", "login:reset"), town.role("更高", "safety:read")
    town.give(helper, able)
    invited, link = town.invite("王五", one)
    assert town.give(invited, high).status_code == 200 and town.accept(link)[2].status_code == 401
    assert town.give(invited).status_code == 200 and town.accept(link)[2].status_code == 200
    link = one.post(f"/admin/users/{invited}/reset").json()["link"].split("#invite=")[1]
    assert town.give(invited, high).status_code == 200 and town.accept(link)[2].status_code == 401
    assert town.give(invited).status_code == 200 and town.give(helper).status_code == 200
    assert town.accept(link)[2].status_code == 401


def test_reset_takes_the_links_they_sent(town):
    """在网页上重设一个人，他发给别人的邀请和重新登记的链接一起作废，别人发的不受影响。"""
    helper, one, _ = town.member("李四")
    town.give(helper, town.role("管人", "login:read", "login:manage", "login:reset"))
    other, _, _ = town.member("王五")
    links = [town.invite("赵六", one)[1], one.post(f"/admin/users/{other}/reset").json()["link"].split("#invite=")[1]]
    _, mine = town.invite("孙七")
    assert town.owner.post(f"/admin/users/{helper}/reset").status_code == 200
    assert [town.accept(k)[2].status_code for k in (*links, mine)] == [401, 401, 200]


def test_sign_in_code_after_reset(town):
    """重设之前拿到、还没用掉的授权码，重设后换不成。"""
    id, one, _ = town.member("李四")
    town.give(id, town.role("应用", "sso:use"))
    code = town.sso_code(one)
    assert town.owner.post(f"/admin/users/{id}/reset").status_code == 200 and town.swap(code) == "invalid_grant"


def test_first_user_steps_down(town):
    """在权限插件里不再是站长，当场就从老表搬走。"""
    id, one, _ = town.member("李四")
    owner = next(r["id"] for r in town.owner.get("/access/roles").json()["items"] if r["owner"])
    assert town.give(id, owner).status_code == 200
    with town.site.session() as db:
        assert db.scalars(select(LoginSession)).all()
    assert town.give(1, by=one).status_code == 200
    with town.site.session() as db:
        assert not db.scalars(select(LoginSession)).all()
    assert town.owner.get("/admin/account").status_code == 200 and town.owner.get("/admin/users").status_code == 403


def test_last_owner_over_two_plugins(tmp_path):
    """一个在登录里停用对方，一个在权限里移除对方，只有一个能成。"""
    town = Three(tmp_path, pool=6)
    owner = next(r["id"] for r in town.owner.get("/access/roles").json()["items"] if r["owner"])
    for n in range(3):
        id, one, _ = town.member(f"某人{n}")
        assert town.give(id, owner).status_code == 200
        version, got, gate = one.get("/access/roles").json()["version"], {}, threading.Barrier(2)

        def go(name, job, gate=gate, got=got):
            gate.wait()
            try:
                got[name] = job().status_code
            except Exception as e:
                got[name] = type(e).__name__

        some = [threading.Thread(target=go, args=("停用", lambda i=id: town.owner.post(f"/admin/users/{i}/disable"))),
                threading.Thread(target=go, args=("移除", lambda o=one, v=version: o.post("/access/users/1", json={"version": v, "roles": []})))]
        [t.start() for t in some]
        [t.join(30) for t in some]
        assert list(got.values()).count(200) == 1, got
        with town.site.session() as db:
            assert len(town.kit.plugins[1].users.owners(db)) == 1
        if got["停用"] != 200:
            break
    town.close()


def test_single_sign_on(town):
    id, one, _ = town.member("李四")
    assert town.sign_in(town.owner) == ("1", "站长") and town.sign_in(one) == 403
    town.give(id, town.role("应用", "sso:use"))
    assert (town.sign_in(one), town.sign_in(town.owner), town.sign_in(one)) == ((str(id), "李四"), ("1", "站长"), (str(id), "李四"))
    # 拿到授权码以后退出或停用，就换不成
    code = town.sso_code(one)
    one.post("/admin/logout")
    assert town.swap(code) == "invalid_grant"
    one.post("/admin/login", json={"key": town.link(id)})
    code = town.sso_code(one)
    assert town.owner.post(f"/admin/users/{id}/disable").status_code == 200 and town.swap(code) == "invalid_grant"
