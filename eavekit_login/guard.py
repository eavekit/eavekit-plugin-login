"""给站点和别的插件用的：现在是谁、有没有刚验证过身份。"""
from collections.abc import Iterable
from typing import Annotated, Any

from eavekit import Person, Refuse, i18n
from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from .people import Member, People
from .service import COOKIE, Doors, Here
from .store import ON, Shelf, User
from .text import T


class Guard:
    """能力 login。站点的 Host.user 直接转给 user；要有多个用户的，people、person、can 这几个也转过来。"""

    def __init__(self, kit, doors: Doors, users: People):
        self.host, self.doors, self.users = kit.host, doors, users

    def ours(self, request: Request) -> None:
        """改东西的请求只收后台自己的页面发来的。"""
        if request.headers.get("origin") != self.doors.origin:
            raise HTTPException(403, i18n.local(T("bad.origin")))

    def user(self, *perms: str) -> Any:
        """现在登录的人。查完就把数据库连接还掉，接口自己再开的不会和它抢。"""
        def who(request: Request) -> Member:
            if request.method not in ("GET", "HEAD"):
                self.ours(request)
            with self.host.session() as db:
                here, found, stale = self.doors.identify(db, request.cookies.get(COOKIE))
                if not here or not self.users.welcome(db, found):
                    raise HTTPException(401, i18n.local(T("first")))
                me = self.users.member(db, found)
                if stale:
                    self.doors.touch(db, here)
                    db.commit()
            if not all(self.host.can(me, p) for p in perms):
                raise HTTPException(403, i18n.local(T("no.perm")))
            request.state.login = here
            return me

        return Depends(who)

    short_user = user

    def recent_user(self, *perms: str) -> Any:
        """5 分钟内验证过身份的才行，不然 428，页面先让人验证再重来。"""
        def fresh(me: Annotated[Any, self.host.user(*perms)], request: Request) -> Any:
            self.step_up(request)
            return me

        return Depends(fresh)

    def step_up(self, request: Request) -> None:
        """站点的 Host.step_up 转到这里。没有刚验证过就 428。"""
        if not self.here(request).recent:
            raise HTTPException(428, i18n.local(T("verify")))

    def here(self, request: Request) -> Here:
        if not (found := self.session(request)):
            raise HTTPException(401, i18n.local(T("first")))
        return found

    def session(self, request: Request) -> Here | None:
        """这个请求是哪次登录。没登录，或者接口没有写 user，就是空的。"""
        return getattr(request.state, "login", None)

    def sessions(self, db: Session, user: Any) -> list[dict]:
        """这个人登录着的设备，只看 user.id。停用的没有。"""
        who = db.get(User, user.id)
        return self.doors.devices(db, Shelf(who.id, who.old)) if who and who.state == ON else []

    def close(self, db: Session, session: str) -> bool:
        """不看是谁的，能不能让它退出由调用的一方判断。不提交，由调用的一方提交。"""
        return self.doors.close_any(db, session)

    # ---------------- 站点的 Host 转过来 ----------------

    def can(self, user: Any, perm: str) -> bool:
        return self.users.can(user, perm)

    def person(self, db: Session, id: int) -> Member | None:
        return self.users.person(db, id)

    def people(self, db: Session, ids: Iterable[int]) -> dict[int, Person]:
        return self.users.people(db, ids)

    def everyone(self, db: Session, find: str = "", skip: int = 0, limit: int = 50) -> list[Person]:
        return self.users.everyone(db, find, skip, limit)

    def who_can(self, db: Session, perm: str) -> list[int]:
        return self.users.who_can(db, perm)

    # ---------------- 只给服务器上的命令 ----------------

    def new_link(self, db: Session, user: int | None = None) -> str:
        """一次性登录链接。拿到的人就能进来，只能在服务器的命令里用，不要做成接口。有多个用户时要写编号。不提交。"""
        who = self.users.pick(db, user)
        if who.state != ON:
            raise Refuse(T("off.id", id=who.id), 409)
        return f"{self.doors.origin}/#login={self.doors.new_ticket(db, who)}"

    def reset(self, db: Session, user: int | None = None) -> None:
        """手机丢了用：清掉这个人所有登录方式和登录的设备。有多个用户时要写编号，不会清掉别人的。不提交。"""
        self.users.turn(db)  # 正在添加登录方式的先做完，再一起清掉
        self.doors.clear(db, self.users.pick(db, user))
