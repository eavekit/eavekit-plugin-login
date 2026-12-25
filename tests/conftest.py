"""一个假的站点。默认用 SQLite，EAVEKIT_TEST_DB 指到 PostgreSQL 的空库就换成它，会清空那个库的 public。"""

import os

import pytest
from eavekit import Host, Kit
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from safe import Safe
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import QueuePool

from eavekit_login import Login

PG = os.environ.get("EAVEKIT_TEST_DB")
# 能力由假的站点自己给，和真站点在 site.toml 里写 [replace] 一样
OURS = {"eavekit/eavekit-plugin-safety": "site"}


ADMIN = "https://admin.example.com"


class Site(Host):
    """谁登录了都问登录插件。denied 里的权限不给。"""

    def __init__(self, folder):
        # 只有一个连接：一个请求占了两个就会卡住，测试里马上能发现
        self.eng = create_engine(PG or f"sqlite:///{folder}/t.db", poolclass=QueuePool, pool_size=1, max_overflow=0, pool_timeout=3)
        self.stored, self.log, self.told, self.denied = {"login_origin": ADMIN, "login_owner": "站长"}, [], [], set()
        if PG:
            with self.eng.begin() as c:
                c.execute(text("DROP SCHEMA public CASCADE"))
                c.execute(text("CREATE SCHEMA public"))

    def engine(self):
        return self.eng

    def session(self):
        return Session(self.eng)

    def db(self):
        def get():
            with self.session() as db:
                yield db

        return Depends(get)

    def user(self, *perms):
        return self.kit.service("login").user(*perms)

    def can(self, user, perm):
        return perm not in self.denied

    def setting(self, key, default=None):
        return self.stored.get(key, default)

    def audit(self, db, user, action, target="", detail="", request=None):
        self.log.append((action, target, detail))

    def notify(self, db, user_ids, kind, title, body="", link=""):
        self.told.append((list(user_ids), body))


@pytest.fixture
def site(tmp_path):
    it = Site(tmp_path)
    yield it
    it.eng.dispose()


@pytest.fixture
def kit(site):
    it = site.kit = Kit(site, [Safe(), Login()], replace=OURS)
    it.prepare()
    it.start()
    yield it
    it.stop()


@pytest.fixture
def app(kit):
    it = FastAPI()
    it.include_router(kit.router())
    return it


@pytest.fixture
def visitor(app):
    """每调一次是一台新设备。"""
    return lambda: TestClient(app, base_url=ADMIN, headers={"origin": ADMIN})


@pytest.fixture
def ticket(kit, site):
    def new():
        with site.session() as db:
            link = kit.service("login").new_link(db)
            db.commit()
        assert link.startswith(f"{ADMIN}/#login=")
        return link.split("=")[1]
    return new


@pytest.fixture
def admin(visitor, ticket):
    it = visitor()
    assert it.post("/admin/login", json={"key": ticket()}).json() == {"ok": True}
    return it
