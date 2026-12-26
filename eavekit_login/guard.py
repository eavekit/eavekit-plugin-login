"""给站点和别的插件用的：现在是谁、有没有刚验证过身份。"""
from dataclasses import dataclass
from typing import Annotated, Any

from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from .service import COOKIE, Doors, Here


@dataclass(frozen=True)
class Owner:
    """只有一个站长，编号固定是 1。"""
    id: int = 1


class Guard:
    """能力 login。站点的 Host.user 直接转给 user。"""
    owner = Owner()

    def __init__(self, kit, doors: Doors):
        self.host, self.doors = kit.host, doors

    def ours(self, request: Request) -> None:
        """改东西的请求只收后台自己的页面发来的。"""
        if request.headers.get("origin") != self.doors.origin:
            raise HTTPException(403, "请求来源错误")

    def user(self, *perms: str) -> Any:
        """现在登录的人。查完就把数据库连接还掉，接口自己再开的不会和它抢。"""
        def who(request: Request) -> Owner:
            if request.method not in ("GET", "HEAD"):
                self.ours(request)
            with self.host.session() as db:
                here, stale = self.doors.identify(db, request.cookies.get(COOKIE))
                if stale:
                    self.doors.touch(db, here.id)
                    db.commit()
            if not here:
                raise HTTPException(401, "请先登录")
            if not all(self.host.can(self.owner, p) for p in perms):
                raise HTTPException(403, "没有权限")
            request.state.login = here
            return self.owner

        return Depends(who)

    short_user = user

    def recent_user(self, *perms: str) -> Any:
        """5 分钟内验证过身份的才行，不然 428，页面先让人验证再重来。"""
        def fresh(me: Annotated[Any, self.host.user(*perms)], request: Request) -> Any:
            if not self.here(request).recent:
                raise HTTPException(428, "需要验证身份")
            return me

        return Depends(fresh)

    def here(self, request: Request) -> Here:
        if not (found := self.session(request)):
            raise HTTPException(401, "请先登录")
        return found

    def session(self, request: Request) -> Here | None:
        """这个请求是哪次登录。没登录，或者接口没有写 user，就是空的。"""
        return getattr(request.state, "login", None)

    def sessions(self, db: Session, user: Any) -> list[dict]:
        return self.doors.devices(db)

    def close(self, db: Session, session: str) -> bool:
        """不提交，由调用的一方提交。"""
        return self.doors.close(db, session)

    def new_link(self, db: Session) -> str:
        """一次性登录链接。拿到的人就能进来，只能在服务器的命令里用，不要做成接口。不提交。"""
        return f"{self.doors.origin}/#login={self.doors.new_ticket(db)}"

    def reset(self, db: Session) -> None:
        """手机丢了用：清掉所有登录方式和登录的设备。不提交。"""
        self.doors.reset(db)
