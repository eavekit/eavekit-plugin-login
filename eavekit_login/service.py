"""登录。对外只回答一件事：这个请求是谁、最近一次验证是什么时候。有哪些用户在 people.py。

进门有两条路：通行密钥（指纹、面容、锁屏密码），或服务器上生成的一次性链接加动态验证码。
没有密码，也就没有密码可以泄露。
"""
import logging
import secrets
import time
from dataclasses import dataclass, replace
from threading import Lock
from urllib.parse import urlsplit

import segno
from eavekit import i18n
from sqlalchemy import and_, delete, func, not_, select, true, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sunlatch import totp
from sunlatch.once import Once
from sunlatch.passkey import Passkeys, Refused, Site, Stored
from webauthn.helpers import base64url_to_bytes, bytes_to_base64url

from .asked import Asked
from .device import shown
from .store import FIRST, GONE, ON, Link, LoginSession, LoginTicket, Passkey, Shelf, User, UserPasskey, UserSession, digest, now_ms
from .text import T

log = logging.getLogger("eavekit.login")
COOKIE = "__Host-login"
MINUTES_5 = 5 * 60 * 1000
SEEN_EVERY = 10 * 60 * 1000
CODE_TRIES = 5
WAYS = ("passkey", "link", "code")
SITE, OWNER = "后台", "站长"  # i18n: 两个设置的默认值，没改过才换语言
SAID = {  # i18n: 窗闩说的原因，只有中文
    "验证已过期，请重试": T("key.late"),  # i18n: 窗闩的原文
    "这个通行密钥没有通过检查": T("key.failed"),  # i18n: 窗闩的原文
    "这个通行密钥没有登记过": T("key.unknown"),  # i18n: 窗闩的原文
    "通行密钥没有通过检查": T("key.wrong"),  # i18n: 窗闩的原文
}


def reason(e: Refused) -> str:
    """没通过的原因，用现在的语言。"""
    why = e.args[0] if e.args else ""
    return i18n.local(SAID.get(why, why))


@dataclass(frozen=True)
class Here:
    """这个请求是哪次登录。"""
    id: str
    verified: int  # 最近一次验证身份，毫秒
    way: str  # 那一次用的哪种方式
    recent: bool  # 刚用认可的方式验证过
    user: int = 0
    old: bool = False

    @property
    def shelf(self) -> Shelf:
        return Shelf(self.user, self.old)


def new_key() -> str:
    return secrets.token_urlsafe(32)


class Tries:
    """同一个人连着试错几次就要歇一会，别人不受影响。先占一次，对了再还回去，同时来很多次也绕不过。"""
    def __init__(self, limit: int, seconds: float, clock=time.monotonic):
        self.limit, self.seconds, self.clock = limit, seconds, clock
        self._wrong: dict[int, list[float]] = {}
        self._lock = Lock()

    def begin(self, who: int) -> float | None:
        with self._lock:
            now = self.clock()
            wrong = self._wrong[who] = [t for t in self._wrong.get(who, ()) if t > now - self.seconds]
            if len(wrong) >= self.limit:
                return None
            wrong.append(now)
            return now

    def right(self, who: int, began: float) -> None:
        with self._lock:
            if began in self._wrong.get(who, ()):
                self._wrong[who].remove(began)


class Doors:
    """进门的几种方式和登录状态。设置现读，改了马上生效。"""
    def __init__(self, kit):
        self.kit, self.host = kit, kit.host
        self.passkeys, self.halfway, self.secrets = Passkeys(keep=Asked()), Once(300), Once(600)

    def check(self) -> None:
        """启动时查一遍设置，写错了就不启动，不然谁也进不来，或者比想的松。"""
        if not self.site.rp_id or urlsplit(self.origin).path:
            raise ValueError("login_origin 要写后台的完整地址，比如 https://admin.example.com，后面不带斜杠")  # i18n: 启动时的报错
        if self._miswritten:
            raise ValueError("login_ways 只能写 passkey、link、code，而且要有 link")  # i18n: 启动时的报错
        if not self.verify_ways:
            raise ValueError("login_verify 至少写一种，而且要在 login_ways 里")  # i18n: 启动时的报错

    def _list(self, key: str) -> tuple[str, ...]:
        return tuple(x for x in self.host.setting(key).replace("，", ",").replace(" ", "").split(",") if x)

    @property
    def origin(self) -> str:
        return self.host.setting("login_origin")

    @property
    def _miswritten(self) -> bool:
        asked = self._list("login_ways")
        return "link" not in asked or bool(set(asked) - set(WAYS))

    @property
    def ways(self) -> tuple[str, ...]:
        """运行中改错了也不会变松：link 总在，不会把自己锁在外面；看不懂写的是什么时，设置过的动态码照样要。"""
        asked, always = self._list("login_ways"), ("link", "code") if self._miswritten else ("link",)
        return tuple(w for w in WAYS if w in asked or w in always)

    @property
    def days(self) -> int:
        """范围写在设置的声明里，存着的不合范围时读到的是默认值。"""
        return self.host.setting("login_days")

    def _alive(self, table):
        """还算数的登录：没到期，也没有太久不用。"""
        idle = self.host.setting("login_idle_days")
        return and_(table.until > now_ms(), table.seen > now_ms() - idle * 86_400_000 if idle else true())

    @property
    def verify_ways(self) -> tuple[str, ...]:
        """有一个写错就当成一种都不认，不能因为写错反而变松。"""
        asked = self._list("login_verify")
        return () if set(asked) - set(self.ways) else tuple(w for w in WAYS if w in asked)

    @property
    def site(self) -> Site:
        # 域名定了就不能改，改了登记过的通行密钥全都用不了
        name = self.host.setting("login_site")
        return Site(urlsplit(self.origin).hostname or "", self.origin, i18n.local(T("site") if name == SITE else name), b"", "")

    def site_for(self, who: User) -> Site:
        """登记时用。handle 也不能改；每个人的不一样，一样的话同一台设备上后登记的会顶掉先登记的。"""
        return replace(self.site, user_id=base64url_to_bytes(who.handle), user_name=i18n.local(self.name_of(who)))

    def name_of(self, who: User) -> str:
        return T("gone.name", id=who.id) if who.state == GONE else who.name or self.unnamed

    @property
    def unnamed(self) -> str:
        """没有名称的那个账号怎么叫。"""
        name = self.host.setting("login_owner")
        return T("owner") if name == OWNER else name

    # ---------- 一次性链接 ----------
    def new_ticket(self, db: Session, who: User) -> str:
        """每人同时只有一个链接有效。"""
        key = new_key()
        self.drop_links(db, who)
        db.add(LoginTicket(hash=digest(key), until=now_ms() + MINUTES_5) if who.old
               else Link(hash=digest(key), user_id=who.id, kind="login", until=now_ms() + MINUTES_5))
        return key

    def drop_links(self, db: Session, who: User) -> None:
        db.execute(delete(Link).where(Link.user_id == who.id))
        if who.old:
            db.execute(delete(LoginTicket))

    def drop_sent(self, db: Session, who: User) -> None:
        """他发给别人的邀请和重新登记的链接作废，要由别人重新发。"""
        db.execute(delete(Link).where(Link.made_by == who.id))

    def use_ticket(self, db: Session, key: str) -> User | None:
        """删得掉的那个才算拿到，同时来两个也只有一个成。返回是谁的。"""
        hash = digest(key)
        who = db.scalar(select(User).join(Link, Link.user_id == User.id).where(Link.hash == hash, Link.kind == "login", Link.until > now_ms()))
        if who:
            return who if db.execute(delete(Link).where(Link.hash == hash)).rowcount == 1 and who.state == ON else None
        got = db.execute(delete(LoginTicket).where(LoginTicket.hash == hash, LoginTicket.until > now_ms())).rowcount == 1
        return self.first(db) if got else None

    # ---------- 登录状态 ----------
    def first(self, db: Session) -> User | None:
        """老的四张表是谁的。他不再用老表以后，里面剩下的谁的也不算。"""
        return db.scalar(select(User).where(User.old, User.state == ON))

    def enter(self, db: Session, id: int) -> User | None:
        """准备让他登录：占住他这一行再看能不能登录，正在停用他的要等一等，或者让他等。"""
        return db.scalar(select(User).where(User.id == id, User.state == ON).with_for_update().execution_options(populate_existing=True))

    def open_session(self, db: Session, who: User, device: str, way: str) -> str:
        key, shelf = new_key(), Shelf(who.id, who.old)
        db.add(shelf.sessions(hash=digest(key), device=str(device), way=way, until=now_ms() + self.days * 86_400_000, **shelf.own))
        return key

    def leave(self, db: Session, key: str | None) -> None:
        """这个浏览器里原来的登录退出。"""
        for table in (UserSession, LoginSession) if key else ():
            db.execute(delete(table).where(table.hash == digest(key)))

    def identify(self, db: Session, key: str | None) -> tuple[Here | None, User | None, bool]:
        """第三个值表示该更新“最近使用”了。"""
        for table in (UserSession, LoginSession) if key else ():
            if row := db.scalar(select(table).where(table.hash == digest(key), self._alive(table))):
                who = self.first(db) if table is LoginSession else db.get(User, row.user_id)
                if not who or who.state != ON or who.old != (table is LoginSession):
                    break
                shelf = Shelf(who.id, who.old)
                return Here(row.id, row.verified, row.way, self._recent(db, shelf, row), who.id, who.old), who, row.seen < now_ms() - SEEN_EVERY
        return None, None, False

    def _recent(self, db: Session, shelf: Shelf, row) -> bool:
        """刚用认可的方式验证过。还没有可用的方式时，刚登录进来的也算，不然没法登记第一个。"""
        ways = self.verify_ways
        if not ways or row.verified <= now_ms() - MINUTES_5:
            return False
        return row.way in ways or not (("code" in ways and self.has_code(db, shelf)) or ("passkey" in ways and self.has_passkey(db, shelf)))

    def touch(self, db: Session, here: Here) -> None:
        table = here.shelf.sessions
        db.execute(update(table).where(table.id == here.id).values(seen=now_ms()))

    def confirm(self, db: Session, here: Here, way: str) -> None:
        table = here.shelf.sessions
        db.execute(update(table).where(table.id == here.id).values(verified=now_ms(), way=way))

    def close(self, db: Session, shelf: Shelf, sid: str) -> bool:
        table = shelf.sessions
        return db.execute(delete(table).where(table.id == sid, shelf.mine(table))).rowcount == 1

    def close_any(self, db: Session, sid: str) -> bool:
        return any([db.execute(delete(t).where(t.id == sid)).rowcount for t in (UserSession, LoginSession)])

    def close_all(self, db: Session, shelf: Shelf, but: str = "") -> int:
        table = shelf.sessions
        return db.execute(delete(table).where(shelf.mine(table), table.id != but)).rowcount

    def sweep(self, db: Session) -> None:
        for table in (UserSession, LoginSession):
            db.execute(delete(table).where(not_(self._alive(table))))
        for table in (Link, LoginTicket):
            db.execute(delete(table).where(table.until < now_ms()))

    def hold(self, db: Session, who: User) -> None:
        """改他的状态或搬走他的数据之前先占住钥匙和链接，次序和登录时一样，才不会和正在登录的互相等。"""
        keys = Shelf(who.id, who.old).keys
        db.execute(select(keys.id).where(Shelf(who.id, who.old).mine(keys)).with_for_update()).all()
        db.execute(select(Link.hash).where(Link.user_id == who.id).with_for_update()).all()
        if who.old:
            db.execute(select(LoginTicket.hash).with_for_update()).all()

    def clear(self, db: Session, who: User) -> None:
        """手机丢了用：这个人的登录方式、设备和链接全部作废，从链接重新开始。他发给别人的链接也作废。要先占住 login_state。"""
        # 次序和登录时一样：先钥匙和链接，再占住用户这一行，最后才是设备。正在登录的等他登完一起清，也不会互相等
        shelf = Shelf(who.id, who.old)
        db.execute(delete(shelf.keys).where(shelf.mine(shelf.keys)))
        self.drop_links(db, who)
        self.drop_sent(db, who)
        db.execute(select(User.id).where(User.id == who.id).with_for_update())
        db.execute(delete(shelf.codes).where(shelf.codes.id == shelf.code_id))
        db.execute(delete(shelf.sessions).where(shelf.mine(shelf.sessions)))

    def move(self, db: Session, who: User) -> None:
        """把他的登录数据从老表搬走，不再搬回去。换回旧版时老表是空的，他就不会又成了站长。"""
        self.hold(db, who)
        old, new = Shelf(who.id, True), Shelf(who.id, False)
        for a, b, more in ((old.sessions, new.sessions, new.own), (old.keys, new.keys, new.own), (old.codes, new.codes, {"id": who.id})):
            for row in db.scalars(select(a)).all():
                db.add(b(**{c.key: getattr(row, c.key) for c in a.__table__.columns} | more))
            db.execute(delete(a))
        db.execute(delete(LoginTicket))
        who.old = False
        db.flush()

    def account(self, db: Session, who: User, here: Here) -> dict:
        keys, shelf = here.shelf.keys, here.shelf
        return {
            "id": who.id, "name": self.name_of(who), "reset": {"at": who.reset_at, "by": self.named(db, who.reset_by)} if who.reset_at else None,
            "recent": here.recent, "code": self.has_code(db, shelf), "ways": self.ways, "verify_ways": self.verify_ways,
            "passkeys": [{"id": k.id, "name": shown(k.name), "created": k.created, "used": k.used}
                         for k in db.scalars(select(keys).where(shelf.mine(keys)).order_by(keys.created))],
            "sessions": [{**s, "here": s["id"] == here.id} for s in self.devices(db, shelf)]}

    def named(self, db: Session, id: int | None) -> str:
        who = id and db.get(User, id)
        return self.name_of(who) if who else ""

    def devices(self, db: Session, shelf: Shelf) -> list[dict]:
        table = shelf.sessions
        rows = db.scalars(select(table).where(shelf.mine(table), self._alive(table)).order_by(table.seen.desc()))
        return [{"id": s.id, "device": shown(s.device), "created": s.created, "seen": s.seen, "way": s.way} for s in rows]

    # ---------- 动态验证码 ----------
    def has_code(self, db: Session, shelf: Shelf) -> bool:
        return "code" in self.ways and db.get(shelf.codes, shelf.code_id) is not None

    def check_code(self, db: Session, shelf: Shelf, code: str) -> bool:
        row = db.get(shelf.codes, shelf.code_id, with_for_update=True)
        try:
            secret = row and self.kit.service("vault").open("login.code", row.sealed)
        except ValueError:  # 钥匙换过，或者被改过
            secret = ""
        step = secret and totp.match(secret, code, row.step)  # 空密钥的码谁都算得出来，绝不能拿去比
        if step:
            row.step = step
        return bool(step)

    def start_code(self, who: int) -> dict:
        secret = totp.new_secret()
        link = totp.link(secret, self.site.name, self.site.rp_id)
        return {"id": self.secrets.put((who, secret)), "secret": secret, "link": link, "picture": segno.make(link, error="m").svg_data_uri(scale=5, border=3, light="#fff")}

    def save_code(self, db: Session, shelf: Shelf, key: str, code: str) -> str | None:
        """确认手机上的码对得上才启用。输错了返回新的编号，可以接着试。"""
        who, secret = self.secrets.take(key) or (0, "")
        if not secret or who != shelf.id:
            raise Refused(T("late"))
        step = totp.match(secret, code)
        if not step:
            return self.secrets.put((who, secret))
        db.merge(shelf.codes(id=shelf.code_id, sealed=self.kit.service("vault").seal("login.code", secret), step=step, created=now_ms()))

    def drop_code(self, db: Session, shelf: Shelf) -> None:
        db.execute(delete(shelf.codes).where(shelf.codes.id == shelf.code_id))

    # ---------- 通行密钥 ----------
    def has_passkey(self, db: Session, shelf: Shelf) -> bool:
        return "passkey" in self.ways and db.scalar(select(shelf.keys.id).where(shelf.mine(shelf.keys)).limit(1)) is not None

    def count_passkeys(self, db: Session, shelf: Shelf) -> int:
        return db.scalar(select(func.count()).select_from(shelf.keys).where(shelf.mine(shelf.keys)))

    def start_passkey(self, db: Session, who: User, bind: str) -> dict:
        """bind 是发给谁：登录着的是会话编号，凭链接来的是链接的指纹。"""
        shelf = Shelf(who.id, who.old)
        return self.passkeys.start_add(self.site_for(who), db.scalars(select(shelf.keys.id).where(shelf.mine(shelf.keys))), bind)

    def prove_passkey(self, who: User, bind: str, key: str, credential: dict):
        """核对登记的结果，不连数据库。"""
        return self.passkeys.finish_add(self.site_for(who), key, credential, bind)

    def save_passkey(self, db: Session, who: User, got, name: str) -> None:
        """要先占住 login_state，别人同时在登记的就排队。"""
        shelf = Shelf(who.id, who.old)
        if self.count_passkeys(db, shelf) >= 20:
            raise Refused(T("many.keys"))
        if self._key(db, got.id)[0]:  # 编号由设备给，能伪造。有了的绝不能盖掉，那可能是别人的
            raise Refused(T("there.key"))
        db.add(shelf.keys(id=got.id, public_key=bytes_to_base64url(got.public_key), count=got.count, name=str(name), created=now_ms(), used=now_ms(), **shelf.own))
        try:
            db.flush()
        except IntegrityError as e:
            raise Refused(T("there.key")) from e

    def _key(self, db: Session, kid: str, lock: bool = False):
        """按编号找通行密钥，和它是谁的。"""
        for table in (UserPasskey, Passkey) if kid.isascii() else ():  # 编号只有英文字母，别的 MySQL 比不了
            if row := db.get(table, kid, with_for_update=lock):
                who = db.scalar(select(User).where(User.old)) if table is Passkey else db.get(User, row.user_id)
                return (row, who) if who and who.old == (table is Passkey) else (None, None)
        return None, None

    def ask_passkey(self, purpose: str, sid: str = "") -> dict:
        """不列出有哪些密钥，免得没登录的人看出来。"""
        return self.passkeys.start_check(self.site, purpose, sid)

    def check_passkey(self, db: Session, purpose: str, key: str, credential: dict, sid: str = "", only: int | None = None) -> tuple[int, str]:
        """通过就返回是谁的、这个密钥的名字。only 是只认这个人的，重新验证时用：拿自己的钥匙不能证明是别人。"""
        found = {}

        def find(kid: str) -> Stored | None:
            row, who = self._key(db, kid, lock=True)
            if not row or only not in (None, who.id) or not self._same_handle(who, credential):
                return None
            found.update(row=row, who=who.id)
            return Stored(base64url_to_bytes(row.public_key), row.count)

        _, count = self.passkeys.finish_check(self.site, purpose, key, credential, find, sid)
        row = found["row"]
        row.count, row.used = count, now_ms()
        return found["who"], shown(row.name)

    @staticmethod
    def _same_handle(who: User, credential: dict) -> bool:
        """设备带回来的用户编号要对得上。最早那个账号的只记日志：很早以前登记的可能不一样，不能把站长挡在外面。"""
        response = credential.get("response")
        said = response.get("userHandle") if isinstance(response, dict) else None
        if not said or said == who.handle:
            return True
        if who.handle == FIRST:
            log.warning("最早那个账号的通行密钥带回来的用户编号和现在的不一样，照样放行")
            return True
        return False

    def name_passkey(self, db: Session, shelf: Shelf, pid: str, name: str) -> bool:
        return pid.isascii() and db.execute(update(shelf.keys).where(shelf.keys.id == pid, shelf.mine(shelf.keys)).values(name=name)).rowcount == 1

    def drop_passkey(self, db: Session, shelf: Shelf, pid: str) -> bool:
        return pid.isascii() and db.execute(delete(shelf.keys).where(shelf.keys.id == pid, shelf.mine(shelf.keys))).rowcount == 1
