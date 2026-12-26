import hashlib
import time
import uuid

from sqlalchemy import BigInteger, String, Text
from sqlalchemy.dialects.mysql import VARCHAR
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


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


class LoginSession(Base):
    """登录的设备。Cookie 只存指纹"""
    __tablename__ = "login_session"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    hash: Mapped[str] = mapped_column(String(64), unique=True)
    device: Mapped[str] = mapped_column(String(60))
    created: Mapped[int] = mapped_column(default=now_ms)
    seen: Mapped[int] = mapped_column(default=now_ms)
    verified: Mapped[int] = mapped_column(default=now_ms)  # 最近一次验证身份
    way: Mapped[str] = mapped_column(String(10), server_default="link")  # 那一次用的哪种方式
    until: Mapped[int]


# 浏览器给的编号最长 1023 字节，写成 base64 不到 1400 个字。MySQL 的主键要写长度，还不能太宽，所以只按英文字母存
KEY = VARCHAR(1400, charset="ascii", collation="ascii_bin")


class Passkey(Base):
    """通行密钥的公钥"""
    __tablename__ = "login_passkey"
    id: Mapped[str] = mapped_column(Text().with_variant(KEY, "mysql", "mariadb"), primary_key=True)
    public_key: Mapped[str] = mapped_column(Text)
    count: Mapped[int]
    name: Mapped[str] = mapped_column(String(60))
    created: Mapped[int] = mapped_column(default=now_ms)
    used: Mapped[int] = mapped_column(default=now_ms)


class Authenticator(Base):
    """验证器应用，最多一个。"""
    __tablename__ = "login_authenticator"
    id: Mapped[int] = mapped_column(primary_key=True, default=1)
    sealed: Mapped[str] = mapped_column(Text)
    step: Mapped[int]  # 用过的最后一格，同一个码不能用两次
    created: Mapped[int] = mapped_column(default=now_ms)
