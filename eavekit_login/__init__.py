"""登录：通行密钥、一次性链接、动态验证码、重新验证、设备管理。管理用户和邀请。给站点提供能力 login。声明和接线放这里。"""

from eavekit import Command, Migration, Permission, Plugin, Refuse, Setting, Task
from sqlalchemy import select

from .api import build
from .guard import Guard
from .people import MANAGE, READ, RESET, People
from .service import Doors
from .store import ON, Base, User, first_user
from .text import T


class Login(Plugin):
    name = "login"
    title = "登录"
    tags = ("登录", "安全")
    protocol = "0.1"
    version = "0.3.1"
    project = "eavekit/eavekit-plugin-login"
    essential = True
    depends = ("eavekit/eavekit-plugin-safety >=0.1,<0.2",)
    needs = ("vault", "safety")
    uses = ("access",)
    provides = ("login",)
    metadata = Base.metadata
    migrations = (Migration("users", first_user, new_site=True),)
    sealed = (("login_authenticator", "sealed", "login.code"), ("login_user_codes", "sealed", "login.code"))
    permissions = (Permission(READ, T("perm.read"), T("plugin.title")), Permission(MANAGE, T("perm.manage"), T("plugin.title")),
                   Permission(RESET, T("perm.reset"), T("plugin.title")))
    settings = (
        Setting("login_origin", T("set.origin"), "", T("set.origin.help"), careful=True),
        Setting("login_site", T("set.site"), "后台", T("set.site.help")),  # i18n: 存下来的值，显示时换
        Setting("login_owner", T("set.owner"), "站长", T("set.owner.help")),  # i18n: 存下来的值，显示时换
        Setting("login_days", T("set.days"), 30, T("set.days.help"), unit=T("unit.days"), least=1, most=365, careful=True),
        Setting("login_idle_days", T("set.idle"), 0, T("set.idle.help"), unit=T("unit.days"), least=0, most=365, careful=True),
        Setting("login_ways", T("set.ways"), "passkey, link, code", T("set.ways.help"), careful=True),
        Setting("login_verify", T("set.verify"), "passkey, link, code", T("set.verify.help"), careful=True),
    )
    tasks = (Task("清理登录", "sweep", 1440, title=T("task.sweep")),)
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
        return {"login users": T("check.users")} if self.users.owners_only else {}

    # ---------------- 通知 ----------------

    def tell(self, db, id, how, device):
        said = T("new.owner", device=device, how=how) if id in self.users.owners(db) else T("new.user", device=device, how=how)
        self.kit.host.notify(db, [id], "login", T("new.title"), said)
        db.commit()

    def tell_joined(self, db, id, by, device):
        self.kit.host.notify(db, sorted({by, *self.users.owners(db)}), "login", T("joined.title"), T("joined", name=self.doors.named(db, id), device=device))
        db.commit()

    def tell_reset(self, db, id, by):
        body = T("reset", by=self.doors.named(db, by), name=self.doors.named(db, id))
        self.kit.host.notify(db, sorted({id, *self.users.owners(db)}), "login", T("reset.title"), body)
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
        one = lambda parser: parser.add_argument("user", type=int, help="用户编号")  # i18n: 服务器命令
        return (
            Command("link", "生成登录链接，5 分钟内有效", "link",  # i18n: 服务器命令
                    lambda parser: parser.add_argument("user", type=int, nargs="?", help="用户编号，只有一个用户时可以不写")),  # i18n: 服务器命令
            Command("reset", "清除一名用户的全部登录方式和设备", "reset", one),  # i18n: 服务器命令
            Command("owner", "将一名用户设为站长", "owner", one),  # i18n: 服务器命令
            Command("users", "列出用户", "list_users"),  # i18n: 服务器命令
            Command("restored", "从备份恢复数据库后运行：全部设备退出登录，并跳过一段用户编号", "restored"),  # i18n: 服务器命令
            Command("check-rollback", "回退到 0.2.x 之前运行", "check_rollback"))  # i18n: 服务器命令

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
        return self._run(lambda db: self.guard.new_link(db, args.user), "login.link", f"用户 {args.user}" if args.user else "")  # i18n: 服务器命令

    def reset(self, args) -> int:
        def do(db):
            self.guard.reset(db, args.user)
            return f"已清除用户 {args.user} 的登录方式。请运行 login link {args.user} 生成登录链接"  # i18n: 服务器命令

        return self._run(do, "user.reset", f"用户 {args.user}")  # i18n: 服务器命令

    def owner(self, args) -> int:
        said = lambda db: f"用户 {args.user} 已设为站长" if self.users.make_owner(db, args.user) else f"用户 {args.user} 已经是站长"  # i18n: 服务器命令
        return self._run(said, "user.owner", f"用户 {args.user}")  # i18n: 服务器命令

    def list_users(self, args) -> int:
        def do(db):
            owners, states = set(self.users.owners(db)), {"waiting": "等待加入", "on": "已启用", "off": "已停用"}  # i18n: 服务器命令
            top = lambda u: "，站长" if u.id in owners else ""  # i18n: 服务器命令
            return "\n".join(f"{u.id}\t{self.doors.name_of(u)}\t{states.get(u.state, u.state)}{top(u)}" for u in self.users.page(db, "", 0, 100_000))

        return self._run(do)

    def restored(self, args) -> int:
        def do(db):
            self.users.restored(db)
            return "全部设备已退出登录，所有链接已失效。备份之后停用的用户可能又变回已启用，请运行 login users 核对"  # i18n: 服务器命令

        return self._run(do, "login.restored")

    def check_rollback(self, args) -> int:
        def do(db):
            self.users.turn(db)
            self.users.settle(db)
            first = db.scalar(select(User).where(User.old, User.state == ON))
            who = f"用户 {first.id} {self.doors.name_of(first)} 可以照常登录" if first else "没有人可以直接登录，需要在服务器上生成登录链接"  # i18n: 服务器命令
            return f"可以回退。换回 0.2.x 后，{who}；其他用户无法登录，数据保留"  # i18n: 服务器命令

        return self._run(do)
