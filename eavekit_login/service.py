"""登录。对外只回答一件事：这个请求是不是站长，最近一次验证是什么时候。

进门有两条路：通行密钥（指纹、面容、锁屏密码），或服务器上生成的一次性链接加动态验证码。
没有密码，也就没有密码可以泄露。
"""
import secrets
import time
from dataclasses import dataclass
from threading import Lock
from urllib.parse import urlsplit

import segno
from sqlalchemy import and_, delete, func, not_, select, true, update
from sqlalchemy.orm import Session
from sunlatch import totp
from sunlatch.once import Once
from sunlatch.passkey import Passkeys, Refused, Site, Stored
from webauthn.helpers import base64url_to_bytes, bytes_to_base64url

from .store import Authenticator, LoginSession, LoginTicket, Passkey, digest, now_ms

COOKIE = "__Host-login"
MINUTES_5 = 5 * 60 * 1000
SEEN_EVERY = 10 * 60 * 1000
CODE_TRIES = 5
MOST_DAYS = 365
WAYS = ("passkey", "link", "code")


@dataclass(frozen=True)
class Here:
    """这个请求是哪次登录。"""
    id: str
    verified: int  # 最近一次验证身份，毫秒
    way: str  # 那一次用的哪种方式
    recent: bool  # 刚用认可的方式验证过


def new_key() -> str:
    return secrets.token_urlsafe(32)


class Tries:
    """连着试错几次就要歇一会。先占一次，对了再还回去，同时来很多次也绕不过。"""
    def __init__(self, limit: int, seconds: float, clock=time.monotonic):
        self.limit, self.seconds, self.clock = limit, seconds, clock
        self._wrong: list[float] = []
        self._lock = Lock()

    def begin(self) -> float | None:
        with self._lock:
            now = self.clock()
            self._wrong = [t for t in self._wrong if t > now - self.seconds]
            if len(self._wrong) >= self.limit:
                return None
            self._wrong.append(now)
            return now

    def right(self, began: float) -> None:
        with self._lock:
            if began in self._wrong:
                self._wrong.remove(began)


class Doors:
    """进门的几种方式和登录状态。设置现读，改了马上生效。"""
    def __init__(self, kit):
        self.kit, self.host = kit, kit.host
        self.passkeys, self.halfway, self.secrets = Passkeys(), Once(300), Once(600)

    def check(self) -> None:
        """启动时查一遍设置，写错了就不启动，不然谁也进不来，或者比想的松。"""
        if not self.site.rp_id or urlsplit(self.origin).path:
            raise ValueError("login_origin 要写后台的完整地址，比如 https://admin.example.com，后面不带斜杠")
        if self._miswritten:
            raise ValueError("login_ways 只能写 passkey、link、code，而且要有 link")
        if not self.verify_ways:
            raise ValueError("login_verify 至少写一种，而且要在 login_ways 里")
        if self.days != self.host.setting("login_days"):
            raise ValueError(f"login_days 要在 1 到 {MOST_DAYS} 之间")
        if not 0 <= self.host.setting("login_idle_days") <= MOST_DAYS:
            raise ValueError(f"login_idle_days 要在 0 到 {MOST_DAYS} 之间")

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
        """运行中写成 0 或负数，登录会马上过期，谁也进不来，所以按最近的能用的算。"""
        return max(1, min(self.host.setting("login_days"), MOST_DAYS))

    @property
    def _alive(self):
        """还算数的登录：没到期，也没有太久不用。写错的按最近的能用的算。"""
        idle = max(0, min(self.host.setting("login_idle_days"), MOST_DAYS))
        return and_(LoginSession.until > now_ms(), LoginSession.seen > now_ms() - idle * 86_400_000 if idle else true())

    @property
    def verify_ways(self) -> tuple[str, ...]:
        """有一个写错就当成一种都不认，不能因为写错反而变松。"""
        asked = self._list("login_verify")
        return () if set(asked) - set(self.ways) else tuple(w for w in WAYS if w in asked)

    @property
    def site(self) -> Site:
        # 域名和 user_id 定了就不能改，改了登记过的通行密钥全都用不了
        return Site(urlsplit(self.origin).hostname or "", self.origin, self.host.setting("login_site"), b"owner", self.host.setting("login_owner"))

    # ---------- 一次性链接 ----------
    def new_ticket(self, db: Session) -> str:
        db.execute(delete(LoginTicket))  # 同时只有一个链接有效
        key = new_key()
        db.add(LoginTicket(hash=digest(key), until=now_ms() + MINUTES_5))
        return key

    def use_ticket(self, db: Session, key: str) -> bool:
        return db.execute(delete(LoginTicket).where(LoginTicket.hash == digest(key), LoginTicket.until > now_ms())).rowcount == 1

    # ---------- 登录状态 ----------
    def open_session(self, db: Session, device: str, way: str) -> str:
        key = new_key()
        db.add(LoginSession(hash=digest(key), device=device, way=way, until=now_ms() + self.days * 86_400_000))
        return key

    def identify(self, db: Session, key: str | None) -> tuple[Here | None, bool]:
        """第二个值表示该更新“最近使用”了。"""
        row = key and db.scalar(select(LoginSession).where(LoginSession.hash == digest(key), self._alive))
        return (Here(row.id, row.verified, row.way, self._recent(db, row)), row.seen < now_ms() - SEEN_EVERY) if row else (None, False)

    def _recent(self, db: Session, row: LoginSession) -> bool:
        """刚用认可的方式验证过。还没有可用的方式时，刚登录进来的也算，不然没法登记第一个。"""
        ways = self.verify_ways
        if not ways or row.verified <= now_ms() - MINUTES_5:
            return False
        return row.way in ways or not (("code" in ways and self.has_code(db)) or ("passkey" in ways and self.has_passkey(db)))

    def touch(self, db: Session, sid: str) -> None:
        db.execute(update(LoginSession).where(LoginSession.id == sid).values(seen=now_ms()))

    def confirm(self, db: Session, sid: str, way: str) -> None:
        db.execute(update(LoginSession).where(LoginSession.id == sid).values(verified=now_ms(), way=way))

    def close(self, db: Session, sid: str) -> bool:
        return db.execute(delete(LoginSession).where(LoginSession.id == sid)).rowcount == 1

    def close_others(self, db: Session, sid: str) -> int:
        return db.execute(delete(LoginSession).where(LoginSession.id != sid)).rowcount

    def sweep(self, db: Session) -> None:
        db.execute(delete(LoginSession).where(not_(self._alive)))
        db.execute(delete(LoginTicket).where(LoginTicket.until < now_ms()))

    def reset(self, db: Session) -> None:
        """手机丢了用：所有登录方式和登录状态全部作废，从一次性链接重新开始。"""
        for table in (LoginSession, LoginTicket, Passkey, Authenticator):
            db.execute(delete(table))

    def account(self, db: Session, here: Here) -> dict:
        return {
            "recent": here.recent, "code": self.has_code(db), "ways": self.ways, "verify_ways": self.verify_ways,
            "passkeys": [{"id": k.id, "name": k.name, "created": k.created, "used": k.used} for k in db.scalars(select(Passkey).order_by(Passkey.created))],
            "sessions": [{**s, "here": s["id"] == here.id} for s in self.devices(db)]}

    def devices(self, db: Session) -> list[dict]:
        rows = db.scalars(select(LoginSession).where(self._alive).order_by(LoginSession.seen.desc()))
        return [{"id": s.id, "device": s.device, "created": s.created, "seen": s.seen, "way": s.way} for s in rows]

    # ---------- 动态验证码 ----------
    def has_code(self, db: Session) -> bool:
        return "code" in self.ways and db.get(Authenticator, 1) is not None

    def check_code(self, db: Session, code: str) -> bool:
        row = db.get(Authenticator, 1, with_for_update=True)
        try:
            secret = row and self.kit.service("vault").open("login.code", row.sealed)
        except ValueError:  # 钥匙换过，或者被改过
            secret = ""
        step = secret and totp.match(secret, code, row.step)  # 空密钥的码谁都算得出来，绝不能拿去比
        if step:
            row.step = step
        return bool(step)

    def start_code(self) -> dict:
        secret = totp.new_secret()
        link = totp.link(secret, self.site.name, self.site.rp_id)
        return {"id": self.secrets.put(secret), "secret": secret, "link": link, "picture": segno.make(link, error="m").svg_data_uri(scale=5, border=3, light="#fff")}

    def save_code(self, db: Session, key: str, code: str) -> str | None:
        """确认手机上的码对得上才启用。输错了返回新的编号，可以接着试。"""
        secret = self.secrets.take(key)
        if not secret:
            raise Refused("等得太久了，重新开始吧")
        step = totp.match(secret, code)
        if not step:
            return self.secrets.put(secret)
        db.merge(Authenticator(id=1, sealed=self.kit.service("vault").seal("login.code", secret), step=step, created=now_ms()))

    def drop_code(self, db: Session) -> None:
        db.execute(delete(Authenticator))

    # ---------- 通行密钥 ----------
    def has_passkey(self, db: Session) -> bool:
        return "passkey" in self.ways and db.scalar(select(Passkey.id).limit(1)) is not None

    def start_passkey(self, db: Session, here: Here) -> dict:
        return self.passkeys.start_add(self.site, db.scalars(select(Passkey.id)), here.id)

    def save_passkey(self, db: Session, here: Here, key: str, credential: dict, name: str) -> None:
        if db.scalar(select(func.count()).select_from(Passkey)) >= 20:
            raise Refused("通行密钥太多了，先删掉几个")
        got = self.passkeys.finish_add(self.site, key, credential, here.id)
        db.merge(Passkey(id=got.id, public_key=bytes_to_base64url(got.public_key), count=got.count, name=name, created=now_ms(), used=now_ms()))

    def ask_passkey(self, purpose: str, sid: str = "") -> dict:
        """不列出有哪些密钥，免得没登录的人看出来。"""
        return self.passkeys.start_check(self.site, purpose, sid)

    def check_passkey(self, db: Session, purpose: str, key: str, credential: dict, sid: str = "") -> str:
        """通过就返回这个密钥的名字。"""
        def find(kid: str) -> Stored | None:
            row = db.get(Passkey, kid, with_for_update=True)
            return row and Stored(base64url_to_bytes(row.public_key), row.count)

        kid, count = self.passkeys.finish_check(self.site, purpose, key, credential, find, sid)
        row = db.get(Passkey, kid)
        row.count, row.used = count, now_ms()
        return row.name

    def name_passkey(self, db: Session, pid: str, name: str) -> bool:
        return db.execute(update(Passkey).where(Passkey.id == pid).values(name=name)).rowcount == 1

    def drop_passkey(self, db: Session, pid: str) -> bool:
        return db.execute(delete(Passkey).where(Passkey.id == pid)).rowcount == 1
