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
    version = "0.2.5"
    project = "eavekit/eavekit-plugin-login"
    essential = True
    depends = ("eavekit/eavekit-plugin-safety >=0.1,<0.2",)
    needs = ("vault", "safety")
    provides = ("login",)
    metadata = Base.metadata
    sealed = (("login_authenticator", "sealed", "login.code"),)
    settings = (
        Setting("login_origin", "后台的地址", "", "比如 https://admin.example.com，后面不带斜杠。定了就不能改，改了通行密钥全都用不了", careful=True),
        Setting("login_site", "站点的名字", "后台", "通行密钥和验证器应用里显示"),
        Setting("login_owner", "站长的名字", "站长", "通行密钥里显示"),
        Setting("login_days", "登录一次管几天", 30, "1 到 365", least=1, most=365, careful=True),
        Setting("login_idle_days", "多久没用就要重新登录", 0, "几天没用过的设备自动退出，1 到 365，0 是不管", least=0, most=365, careful=True),
        Setting("login_ways", "开哪几种登录方式", "passkey, link, code", "link 必须留着，手机丢了靠它进来", careful=True),
        Setting("login_verify", "重新验证认哪几种", "passkey, link, code", "改安全设置之前要先验证", careful=True),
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
        self.kit.host.notify(db, [self.guard.owner.id], "login", "有设备登录了后台", f"{device}，用的是{how}。不是你的话，马上在服务器上清掉所有登录方式。")
        db.commit()

    def sweep(self, db):
        self.doors.sweep(db)
        db.commit()
