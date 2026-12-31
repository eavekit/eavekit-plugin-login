"""登录的表。

老的四张（login_ticket、login_session、login_passkey、login_authenticator）只放升级以前就有的那个账号的。0.2.x 把里面每一行都当成站长，
所以别人的一行也不能放进去，不然换回旧版，别人就成了站长。别人的都在 login_user_ 开头的几张里，旧版看不见。
一个人的放在哪边，看 login_users.old，用 Shelf 取。
"""
import hashlib
import time
import uuid
from dataclasses import dataclass

from sqlalchemy import BigInteger, String, Text, true
from sqlalchemy.dialects.mysql import VARCHAR
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column


def now_ms() -> int:
    return int(time.time() * 1000)


def new_id() -> str:
    return uuid.uuid4().hex


def digest(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


class Base(DeclarativeBase):
    type_annotation_map = {int: BigInteger}


class LoginTicket(Base):
    """一次性链接，只存指纹"""
    __tablename__ = "login_ticket"
    hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    until: Mapped[int]


class _Session:
    """登录的设备。Cookie 只存指纹"""
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    hash: Mapped[str] = mapped_column(String(64), unique=True)
    device: Mapped[str] = mapped_column(String(60))
    created: Mapped[int] = mapped_column(default=now_ms)
    seen: Mapped[int] = mapped_column(default=now_ms)
    verified: Mapped[int] = mapped_column(default=now_ms)  # 最近一次验证身份
    way: Mapped[str] = mapped_column(String(10), server_default="link")  # 那一次用的哪种方式
    until: Mapped[int]


class LoginSession(_Session, Base):
    __tablename__ = "login_session"


class UserSession(_Session, Base):
    __tablename__ = "login_user_sessions"
    user_id: Mapped[int] = mapped_column(index=True)


# 浏览器给的编号最长 1023 字节，写成 base64 不到 1400 个字。MySQL 的主键要写长度，还不能太宽，所以只按英文字母存
KEY = VARCHAR(1400, charset="ascii", collation="ascii_bin")


class _Passkey:
    """通行密钥的公钥"""
    id: Mapped[str] = mapped_column(Text().with_variant(KEY, "mysql", "mariadb"), primary_key=True)
    public_key: Mapped[str] = mapped_column(Text)
    count: Mapped[int]
    name: Mapped[str] = mapped_column(String(60))
    created: Mapped[int] = mapped_column(default=now_ms)
    used: Mapped[int] = mapped_column(default=now_ms)


class Passkey(_Passkey, Base):
    __tablename__ = "login_passkey"


class UserPasskey(_Passkey, Base):
    __tablename__ = "login_user_passkeys"
    user_id: Mapped[int] = mapped_column(index=True)


class Authenticator(Base):
    """验证器应用，每人最多一个。"""
    __tablename__ = "login_authenticator"
    id: Mapped[int] = mapped_column(primary_key=True, default=1)
    sealed: Mapped[str] = mapped_column(Text)
    step: Mapped[int]  # 用过的最后一格，同一个码不能用两次
    created: Mapped[int] = mapped_column(default=now_ms)


class UserCode(Base):
    """别人的验证器应用"""
    __tablename__ = "login_user_codes"
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)  # 就是用户编号
    sealed: Mapped[str] = mapped_column(Text)
    step: Mapped[int]
    created: Mapped[int] = mapped_column(default=now_ms)


WAITING, ON, OFF, GONE = "waiting", "on", "off", "gone"


class User(Base):
    """用户。删除的只清空，不删这一行，编号永远不再给别人。"""
    __tablename__ = "login_users"
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    name: Mapped[str | None] = mapped_column(String(40))  # 空的用设置 login_owner，只有最早那个账号会空
    state: Mapped[str] = mapped_column(String(10))  # 等待加入、启用、停用、已删除。认不出的当作不能登录
    owner: Mapped[bool] = mapped_column(default=False)  # 没装权限插件时才看它
    old: Mapped[bool] = mapped_column(default=False)  # 登录数据还在老的四张表里
    handle: Mapped[str] = mapped_column(String(64))  # 通行密钥里的用户编号，base64url。定了就不能改
    reset_at: Mapped[int | None]  # 被别人重设过登录方式，本人还没确认看到
    reset_by: Mapped[int | None]
    created: Mapped[int] = mapped_column(default=now_ms)
    changed: Mapped[int] = mapped_column(default=now_ms)


class State(Base):
    """只有一行。改用户之前先占住它，大家排队"""
    __tablename__ = "login_state"
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    next_id: Mapped[int]


class Link(Base):
    """给某个人的链接，只存指纹。kind：invite 邀请，reset 重设后重新登记，login 服务器上生成的登录链接"""
    __tablename__ = "login_links"
    hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(index=True)
    kind: Mapped[str] = mapped_column(String(10))
    until: Mapped[int]
    made_by: Mapped[int | None]


@dataclass(frozen=True)
class Shelf:
    """一个人的登录数据放在哪几张表。查什么都要带上 mine，不然会查到别人的。"""
    id: int
    old: bool

    @property
    def sessions(self) -> type[LoginSession] | type[UserSession]:
        return LoginSession if self.old else UserSession

    @property
    def keys(self) -> type[Passkey] | type[UserPasskey]:
        return Passkey if self.old else UserPasskey

    @property
    def codes(self) -> type[Authenticator] | type[UserCode]:
        return Authenticator if self.old else UserCode

    @property
    def own(self) -> dict[str, int]:
        """新加一行时要多写的。"""
        return {} if self.old else {"user_id": self.id}

    @property
    def code_id(self) -> int:
        return 1 if self.old else self.id

    def mine(self, table):
        return true() if self.old else table.user_id == self.id


FIRST = "b3duZXI"  # b"owner"。0.2.x 登记的通行密钥都写着它


def first_user(db: Session) -> None:
    """升级以前只有一个人，编号是 1，站长。新装的也从他开始：没有任何登录方式，要在服务器上生成链接进来。"""
    if db.get(State, 1) is None:
        db.add(State(id=1, next_id=2))
    if db.get(User, 1) is None:
        db.add(User(id=1, state=ON, owner=True, old=True, handle=FIRST))
    db.flush()
