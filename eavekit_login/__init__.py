"""登录：通行密钥、一次性链接、动态验证码、重新验证、设备管理。管理用户和邀请。给站点提供能力 login。声明和接线放这里。"""

from eavekit import Command, Migration, Permission, Plugin, Refuse, Setting, Task
from sqlalchemy import select

from .api import build
from .guard import Guard
from .people import MANAGE, READ, RESET, People
from .service import Doors
from .store import ON, Base, User, first_user


class Login(Plugin):
    name = "login"
    title = "登录"
    tags = ("登录", "安全")
    protocol = "0.1"
    version = "0.3.0"
    project = "eavekit/eavekit-plugin-login"
    essential = True
    depends = ("eavekit/eavekit-plugin-safety >=0.1,<0.2",)
    needs = ("vault", "safety")
    uses = ("access",)
    provides = ("login",)
    metadata = Base.metadata
    migrations = (Migration("users", first_user, new_site=True),)
    sealed = (("login_authenticator", "sealed", "login.code"), ("login_user_codes", "sealed", "login.code"))
    permissions = (Permission(READ, "查看用户", "登录"), Permission(MANAGE, "添加、停用和删除用户", "登录"), Permission(RESET, "重设他人的登录方式", "登录"))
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
    emits = ("login.check", "login.done", "login.entered", "login.joined", "login.reset", "login.purged")
    on = {"access.changed": "changed"}
    after = {"login.entered": "tell", "login.joined": "tell_joined", "login.reset": "tell_reset"}
    slots = {"monitor.checks": "checks"}

    def setup(self, kit):
        self.kit, self.doors = kit, Doors(kit)
        self.users = People(kit, self.doors)
        self.guard = Guard(kit, self.doors, self.users)
        kit.provide("login", self.guard)

    def start(self):
        self.doors.check()
        with self.kit.host.session() as db:
            self.align(db)

    def align(self, db):
        self.users.turn(db)
        self.users.settle(db)
        self.users.look(db)
        db.commit()

    def changed(self, db, ids):
        """权限插件改了谁的角色。站长可能换了人。跟着它的事务提交。"""
        self.users.turn(db)
        self.users.settle(db)

    def routers(self):
        return [build(self.kit, self.doors, self.guard, self.users)]

    def checks(self, db):
        return {"login users": "站点尚未支持多个用户，目前只有站长可以登录。请按登录插件的说明更改站点"} if self.users.owners_only else {}

    # ---------------- 通知 ----------------

    def tell(self, db, id, how, device):
        what = "请立即在服务器上清除所有登录方式" if id in self.users.owners(db) else "请立即退出该设备并联系站长"
        self.kit.host.notify(db, [id], "login", "新设备登录后台", f"{device}，登录方式：{how}。如非本人操作，{what}。")
        db.commit()

    def tell_joined(self, db, id, by, device):
        self.kit.host.notify(db, sorted({by, *self.users.owners(db)}), "login", "用户已加入", f"{self.doors.named(db, id)} 已接受邀请，设备：{device}。请确认是本人后再分配权限。")
        db.commit()

    def tell_reset(self, db, id, by):
        body = f"{self.doors.named(db, by)} 重设了 {self.doors.named(db, id)} 的登录方式。如非本人要求，请联系站长。"
        self.kit.host.notify(db, sorted({id, *self.users.owners(db)}), "login", "登录方式已重设", body)
        db.commit()

    def sweep(self, db):
        self.doors.sweep(db)
        db.commit()
        self.align(db)

    # ---------------- 服务器上的命令 ----------------

    @property
    def commands(self):
        """站点提供了 people 才有：只有一个用户的站点常常自己写了同名的命令，不能撞上。"""
        kit = getattr(self, "kit", None)
        if not kit or not self.users.ready():
            return ()
        one = lambda parser: parser.add_argument("user", type=int, help="用户编号")
        return (
            Command("link", "生成登录链接，5 分钟内有效", "link", lambda parser: parser.add_argument("user", type=int, nargs="?", help="用户编号，只有一个用户时可以不写")),
            Command("reset", "清除一名用户的全部登录方式和设备", "reset", one),
            Command("owner", "将一名用户设为站长", "owner", one),
            Command("users", "列出用户", "list_users"),
            Command("restored", "从备份恢复数据库后运行：全部设备退出登录，并跳过一段用户编号", "restored"),
            Command("check-rollback", "回退到 0.2.x 之前运行", "check_rollback"))

    def _run(self, do, action="", target="") -> int:
        with self.kit.host.session() as db:
            try:
                said = do(db)
            except Refuse as e:
                print(e.detail)
                return 1
            if action:
                self.kit.host.audit(db, None, action, target)
            db.commit()
        print(said)
        return 0

    def link(self, args) -> int:
        return self._run(lambda db: self.guard.new_link(db, args.user), "login.link", f"用户 {args.user}" if args.user else "")

    def reset(self, args) -> int:
        def do(db):
            self.users.turn(db)
            self.guard.reset(db, args.user)
            return f"已清除用户 {args.user} 的登录方式。请运行 login link {args.user} 生成登录链接"

        return self._run(do, "user.reset", f"用户 {args.user}")

    def owner(self, args) -> int:
        return self._run(lambda db: f"用户 {args.user} 已设为站长" if self.users.make_owner(db, args.user) else f"用户 {args.user} 已经是站长", "user.owner", f"用户 {args.user}")

    def list_users(self, args) -> int:
        def do(db):
            owners, states = set(self.users.owners(db)), {"waiting": "等待加入", "on": "已启用", "off": "已停用"}
            return "\n".join(f"{u.id}\t{self.doors.name_of(u)}\t{states.get(u.state, u.state)}{'，站长' if u.id in owners else ''}" for u in self.users.page(db, "", 0, 100_000))

        return self._run(do)

    def restored(self, args) -> int:
        def do(db):
            self.users.restored(db)
            return "全部设备已退出登录，所有链接已失效。备份之后停用的用户可能又变回已启用，请运行 login users 核对"

        return self._run(do, "login.restored")

    def check_rollback(self, args) -> int:
        def do(db):
            self.users.turn(db)
            self.users.settle(db)
            first = db.scalar(select(User).where(User.old, User.state == ON))
            who = f"用户 {first.id} {self.doors.name_of(first)} 可以照常登录" if first else "没有人可以直接登录，需要在服务器上生成登录链接"
            return f"可以回退。换回 0.2.x 后，{who}；其他用户无法登录，数据保留"

        return self._run(do)
