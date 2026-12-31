"""登录：通行密钥、一次性链接、动态验证码、重新验证、设备管理。给站点提供能力 login。声明和接线放这里。"""

from eavekit import Plugin, Setting, Task

from .api import build
from .guard import Guard
from .service import Doors
from .store import Base


class Login(Plugin):
    name = "login"
    title = "登录"
    tags = ("登录", "安全")
    protocol = "0.1"
    version = "0.2.8"
    project = "eavekit/eavekit-plugin-login"
    essential = True
    depends = ("eavekit/eavekit-plugin-safety >=0.1,<0.2",)
    needs = ("vault", "safety")
    provides = ("login",)
    metadata = Base.metadata
    sealed = (("login_authenticator", "sealed", "login.code"),)
    settings = (
        Setting("login_origin", "后台地址", "", "例如 https://admin.example.com，末尾不带斜杠。设置后请勿更改，否则所有通行密钥都会失效", careful=True),
        Setting("login_site", "站点名称", "后台", "显示在通行密钥和验证器应用中"),
        Setting("login_owner", "站长名称", "站长", "显示在通行密钥中"),
        Setting("login_days", "登录有效期", 30, "1 到 365", unit="天", least=1, most=365, careful=True),
        Setting("login_idle_days", "闲置退出时间", 0, "超过此天数未使用的设备自动退出，1 到 365，0 表示不限", unit="天", least=0, most=365, careful=True),
        Setting("login_ways", "启用的登录方式", "passkey, link, code", "必须包含 link，用于手机丢失时登录", careful=True),
        Setting("login_verify", "身份验证方式", "passkey, link, code", "更改安全设置前需要验证身份", careful=True),
    )
    tasks = (Task("清理登录", "sweep", 1440),)
    emits = ("login.check", "login.done")
    after = {"login.done": "tell"}

    def setup(self, kit):
        self.kit, self.doors = kit, Doors(kit)
        self.guard = Guard(kit, self.doors)
        kit.provide("login", self.guard)

    def start(self):
        self.doors.check()

    def routers(self):
        return [build(self.kit, self.doors, self.guard)]

    def tell(self, db, way, how, device):
        self.kit.host.notify(db, [self.guard.owner.id], "login", "新设备登录后台", f"{device}，登录方式：{how}。如非本人操作，请立即在服务器上清除所有登录方式。")
        db.commit()

    def sweep(self, db):
        self.doors.sweep(db)
        db.commit()
