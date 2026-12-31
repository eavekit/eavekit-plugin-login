"""一个有多个用户的示例站点：谁登录了、有哪些用户，都由登录插件管。照着接自己的站点。

    pip install vendor/*.whl uvicorn 安全防护的安装包 && pip install --find-links vendor -e .
    cd examples && python many.py              # 建表，打印站长的登录链接
    npm i --no-save vue@3.5 ../../eavekit/web  # 后一个是框架的 web 文件夹
    uvicorn many:app --port 8000               # 用 http://localhost:8000 打开，不能写 127.0.0.1

还可以装上权限插件，不用改代码：`EAVE_ACCESS=1 python many.py access owner 1`，启动时也带上 EAVE_ACCESS=1。
"""
import argparse
import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path

from eavekit import Host, Kit, fit
from eavekit_safety import Safety
from fastapi import Depends, FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from eavekit_login import Login

HERE = Path(__file__).parent
SETTINGS = {"login_origin": "http://localhost:8000", "login_site": "多人后台示例", "login_owner": "（模拟）张三"}  # 正式站点必须用 https


class Site(Host):
    capabilities = frozenset({"people", "step_up"})

    def __init__(self, engine):
        self._engine = engine
        self.kit: Kit | None = None

    def engine(self):
        return self._engine

    def session(self):
        return Session(self._engine)

    def one_db(self):
        with self.session() as db:
            yield db

    def db(self):
        return Depends(self.one_db)

    def setting(self, key, default=None):
        return SETTINGS.get(key, default)

    # ---- 下面都转给登录插件。装了权限插件以后，can 和 who_can 会问它，这里不用改 ----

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


def build(engine):
    site = Site(engine)
    more = []
    if os.environ.get("EAVE_ACCESS"):
        from eavekit_access import Access
        more = [Access()]
    # 示例的主密钥写在这里，正式站点要放在服务器的文件或环境变量里
    site.kit = Kit(site, [Safety(os.environ.get("EAVE_KEY", "ZXhhbXBsZS1vbmx5LWV4YW1wbGUtb25seS1leGFtcGw=")), Login(), *more])
    return site, site.kit


def make_app(site, kit):
    @asynccontextmanager
    async def life(_):
        kit.start()
        yield
        kit.stop(patience=8)

    app = FastAPI(lifespan=life)
    app.include_router(kit.router(), prefix="/api")
    if (HERE / "node_modules").is_dir():
        app.mount("/npm", StaticFiles(directory=HERE / "node_modules", follow_symlink=True))
        app.mount("/web", StaticFiles(directory=HERE.parent / "web"))
        app.get("/", response_class=FileResponse)(lambda: HERE / "index.html")
    return app


site, kit = build(fit(create_engine(os.environ.get("EAVE_DB", f"sqlite:///{HERE}/many.db"))))
app = make_app(site, kit)

if __name__ == "__main__":
    kit.prepare()
    parser = argparse.ArgumentParser(prog="many")
    kit.add_commands(parser.add_subparsers(required=True))
    args = parser.parse_args(sys.argv[1:] or ["login", "link", "1"])
    sys.exit(args.run(args))
