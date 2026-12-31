"""有多个用户的假站点：Host 的几个函数都转给登录插件，和说明里写的一样。"""
from conftest import ADMIN, OURS, Site
from eavekit import Kit
from fastapi import FastAPI
from fastapi.testclient import TestClient
from safe import Safe
from test_login import Key

from eavekit_login import Login


class Many(Site):
    capabilities = frozenset({"people", "step_up"})

    @property
    def login(self):
        return self.kit.service("login")

    def can(self, user, perm):
        return self.login.can(user, perm)

    def person(self, db, id):
        return self.login.person(db, id)

    def people(self, db, ids):
        return self.login.people(db, ids)

    def everyone(self, db, find="", skip=0, limit=50):
        return self.login.everyone(db, find, skip, limit)

    def who_can(self, db, perm):
        return self.login.who_can(db, perm)

    def step_up(self, db, request, user, what):
        self.login.step_up(request)

    def audit(self, db, user, action, target="", detail="", request=None):
        self.log.append((user and user.id, action, target))


class Town:
    """一个站点和进出它的人。"""
    def __init__(self, folder, more=(), site=Many, pool=1):
        self.site = site(folder, pool)
        self.kit = self.site.kit = Kit(self.site, [Safe(), Login(), *more], replace=OURS)
        self.kit.prepare()
        self.kit.start()
        self.app = FastAPI()
        self.app.include_router(self.kit.router())
        self.keys = 0
        self.owner = self.browser()
        assert self.owner.post("/admin/login", json={"key": self.link()}).json() == {"ok": True}

    def browser(self, ip="198.51.100.1"):
        return TestClient(self.app, base_url=ADMIN, headers={"origin": ADMIN}, client=(ip, 1))

    def link(self, user=1):
        with self.site.session() as db:
            link = self.kit.service("login").new_link(db, user)
            db.commit()
        return link.split("=")[1]

    def key(self):
        self.keys += 1
        key = Key()
        key.id = f"key-number-{self.keys:05}".encode()
        return key

    def invite(self, name, by=None):
        got = (by or self.owner).post("/admin/users", json={"name": name})
        assert got.status_code == 201, got.text
        return got.json()["id"], got.json()["link"].split("#invite=")[1]

    def accept(self, link, key=None, browser=None):
        """返回 (浏览器, 钥匙, 最后一步的回答)。"""
        browser, key = browser or self.browser(), key or self.key()
        start = browser.post("/admin/invite/start", json={"key": link})
        if start.status_code != 200:
            return browser, key, start
        start = start.json()
        return browser, key, browser.post("/admin/invite/finish", json={"key": link, "id": start["id"], "credential": key.create(start["options"])})

    def member(self, name):
        id, link = self.invite(name)
        browser, key, done = self.accept(link)
        assert done.json() == {"ok": True}, done.text
        return id, browser, key

    def by_key(self, key, browser=None):
        browser = browser or self.browser()
        start = browser.post("/admin/login/passkey/start").json()
        return browser, browser.post("/admin/login/passkey", json={"id": start["id"], "credential": key.get(start["options"])})

    def close(self):
        self.kit.stop()
        self.site.eng.dispose()
