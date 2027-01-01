"""有哪些用户，和改动时的规矩。不认识 HTTP，也不提交，由调用的一方提交。

登录只管“是谁、能不能登录”。装了权限插件，谁能做什么、谁能动谁都问它；没装时只分两种：站长什么都能做，成员什么都没有。
"""
import logging
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from eavekit import KitError, Person, Refuse
from sqlalchemy import and_, delete, func, or_, select, update
from sqlalchemy.orm import Session
from webauthn.helpers import bytes_to_base64url

from .service import Doors, new_key
from .store import GONE, OFF, ON, WAITING, Link, LoginSession, LoginTicket, Passkey, Shelf, State, User, digest, now_ms

log = logging.getLogger("eavekit.login")
READ, MANAGE, RESET = "login:read", "login:manage", "login:reset"
HOUR = 3_600_000
LAST = "至少保留一名可用的站长。请先将其他用户设为站长"
HIGHER = "该用户拥有你没有的权限，无法更改"
NOBODY = "login:nobody"  # 从来没有声明过的权限，用来试站点是不是对谁都说“有”
NOT_READY = "站点尚未支持多个用户，无法添加。请先按说明更改站点的用户查询和权限判断"


@dataclass(frozen=True)
class Member:
    """登录的人。别的插件只用 id，其余原样传回 can。"""
    id: int = 1
    owner: bool = True
    grants: Any = None  # 权限插件给的，这一次请求读出来的


class People:
    def __init__(self, kit, doors: Doors):
        self.kit, self.host, self.doors = kit, kit.host, doors
        self.owners_only = False  # 已经有几个人，站点却对谁都放行：只让站长登录

    @property
    def access(self):
        return self.kit.service("access")

    # ---------------- 给站点和别的插件 ----------------

    def member(self, db: Session, who: User) -> Member:
        """认出是谁以后，顺手读出他现在的权限。读不到就抛错，让请求失败。"""
        if access := self.access:
            grants = access.grants(db, who.id)
            return Member(who.id, bool(grants.owner), grants)
        return Member(who.id, who.owner)

    def can(self, user: Any, perm: str) -> bool:
        """不连数据库。不是这里给出去的人，一律没有。"""
        if not isinstance(user, Member):
            return False
        access = self.access
        if user.grants is not None or access:  # 权限插件刚停用的那一刻也按没有算，不退回去看站长标记
            return bool(access and user.grants is not None and access.can(user.grants, perm))
        return user.owner

    def known(self, db: Session, id: int) -> Member:
        """站点可能把人包过一层，要看他能不能动别人时，从这里重新读。"""
        return self.person(db, id) or Member(id, False)

    def person(self, db: Session, id: int) -> Member | None:
        """停用的、没有的返回空。"""
        who = db.scalar(select(User).where(User.id == id, User.state == ON))
        return self.member(db, who) if who else None

    def people(self, db: Session, ids: Iterable[int]) -> dict[int, Person]:
        ids = list(ids)
        return {u.id: self._person(u) for u in db.scalars(select(User).where(User.id.in_(ids)))} if ids else {}

    def everyone(self, db: Session, find: str = "", skip: int = 0, limit: int = 50) -> list[Person]:
        return [self._person(u) for u in self.page(db, find, skip, limit)]

    def who_can(self, db: Session, perm: str) -> list[int]:
        return self.access.who_can(db, perm) if self.access else self._flagged(db)

    def _person(self, who: User) -> Person:
        return Person(who.id, self.doors.name_of(who), who.state == ON)

    # ---------------- 读 ----------------

    def page(self, db: Session, find: str, skip: int, limit: int) -> list[User]:
        some = select(User).where(User.state != GONE).order_by(User.id).offset(skip).limit(limit)
        if find:
            unnamed = [User.name.is_(None)] if find.casefold() in self.host.setting("login_owner").casefold() else []
            some = some.where(or_(User.name.icontains(find, autoescape=True), *unnamed))
        return list(db.scalars(some))

    def _flagged(self, db: Session) -> list[int]:
        return list(db.scalars(select(User.id).where(User.owner, User.state == ON).order_by(User.id)))

    def owners(self, db: Session) -> list[int]:
        """没停用的站长。装了权限插件的以它为准。"""
        if access := self.access:
            return sorted({i for r in access.roles(db) if r.owner for i in access.in_role(db, r.id)})
        return self._flagged(db)

    def manages(self, db: Session, who: int, whom: int) -> bool:
        if access := self.access:
            return access.manages(db, who, whom)
        return who in self._flagged(db)

    def rows(self, db: Session, me: Member, find: str = "", skip: int = 0) -> dict:
        """一页用户，和我能不能动他。别人的设备只给台数和上次使用的时间。"""
        got = self.page(db, find, skip, 51)
        some, owners, access = got[:50], set(self.owners(db)), self.access
        used, keys = {}, {}
        for old in (True, False):
            ids = [u.id for u in some if u.old == old]
            if ids:
                shelf = Shelf(ids[0], old)
                s, k = shelf.sessions, shelf.keys
                if old:
                    n, seen = db.execute(select(func.count(), func.max(s.seen)).where(self.doors._alive(s))).one()
                    used[ids[0]], keys[ids[0]] = (n, seen), db.scalar(select(func.count()).select_from(k))
                else:
                    seen = select(s.user_id, func.count(), func.max(s.seen)).where(s.user_id.in_(ids), self.doors._alive(s)).group_by(s.user_id)
                    used |= {r[0]: (r[1], r[2]) for r in db.execute(seen)}
                    keys |= {r[0]: r[1] for r in db.execute(select(k.user_id, func.count()).where(k.user_id.in_(ids)).group_by(k.user_id))}
        links = {k.user_id: k.until for k in db.scalars(select(Link).where(Link.user_id.in_([u.id for u in some]), Link.kind != "login", Link.until > now_ms()))} if some else {}
        items = [{
            "id": u.id, "name": self.doors.name_of(u), "state": u.state, "owner": u.id in owners, "me": u.id == me.id,
            "devices": used.get(u.id, (0, None))[0], "seen": used.get(u.id, (0, None))[1], "keys": keys.get(u.id, 0), "link": links.get(u.id),
            "can": u.id != me.id and (me.owner or bool(access and access.manages(db, me.id, u.id)))} for u in some]
        return {"items": items, "more": len(got) > 50, "roles": bool(access), "ready": self.ready()}

    # ---------------- 站点准备好了没有 ----------------

    def ready(self) -> bool:
        return "people" in self.host.capabilities

    def _lets_all(self, db: Session, who: User) -> bool:
        """站点是不是对谁都说“有”。只有一个人的站点常常这样写，再加人就人人都是站长了。试不出来的也算。"""
        try:
            return bool(self.host.can(self.member(db, who), NOBODY))
        except Exception:
            log.exception("站点的 can 回答不了没有权限的人，先当作不能有别的用户")
            return True

    def look(self, db: Session) -> None:
        """启动时和每天看一遍：几个人的站点有没有接好。没接好的只让站长登录。"""
        other = db.scalar(select(User).where(User.state == ON, User.id.not_in(self.owners(db))).limit(1))
        several = db.scalar(select(func.count()).select_from(User).where(User.state == ON)) > 1
        self.owners_only = several and bool(other) and (not self.ready() or self._lets_all(db, other))
        if self.owners_only:
            log.warning("已有多个用户，但站点对谁都放行，或没有提供 people。先只让站长登录")

    def welcome(self, db: Session, who: User) -> bool:
        return not self.owners_only or who.id in self.owners(db)

    # ---------------- 改 ----------------

    def turn(self, db: Session) -> None:
        """轮到自己改：占住那一行，别人在改就等。先写再读，读到的才是别人改完以后的。

        装了权限插件、要停用或删除人的，先调它的 leaving 再调这里，次序不能反，不然两边互相等。"""
        db.flush()
        if db.execute(update(State).where(State.id == 1).values(next_id=State.next_id)).rowcount != 1:
            raise KitError("login_state 表里没有那一行，数据库可能没有升级完整")
        db.expire_all()

    def _start(self, db: Session, me: int, perm: str, leaving: int = 0) -> None:
        """轮到以后重新看一遍操作的人：等的时候他可能被停用，也可能没了权限。"""
        if not self.ready():
            raise Refuse(NOT_READY, 409)
        if leaving and self.access:
            self.access.leaving(db, [leaving])
        self.turn(db)
        now = self.host.person(db, me)
        if not now or now.id != me or not self.host.can(now, perm):
            raise Refuse("没有权限，你的权限可能已被更改", 403)

    def _whom(self, db: Session, me: int, id: int, *states: str) -> User:
        who = db.get(User, id)
        if not who or who.state == GONE:
            raise Refuse("用户不存在", 404)
        if id == me:
            raise Refuse("不能对自己进行此操作", 409)
        if not self.manages(db, me, id):
            raise Refuse(HIGHER, 403)
        if who.state not in states:
            raise Refuse("用户状态已更改，请重新加载", 409)
        return who

    def _name(self, db: Session, name: str, but: int = 0) -> str:
        """不能重名，免得有人冒充。"""
        name = " ".join(name.split())
        if not name or len(name) > 40 or not name.isprintable():
            raise Refuse("名称为 1 到 40 个字，不能包含控制字符", 422)
        if any(self.doors.name_of(u).casefold() == name.casefold() for u in db.scalars(select(User).where(User.state != GONE, User.id != but))):
            raise Refuse("已有同名的用户", 409)
        return name

    def _link(self, db: Session, who: User, kind: str, hours: int, by: int) -> str:
        """只有这一次看得到，库里只存指纹。每人同时只有一个有效。"""
        key = new_key()
        self.doors.drop_links(db, who)
        db.add(Link(hash=digest(key), user_id=who.id, kind=kind, until=now_ms() + hours * HOUR, made_by=by))
        return f"{self.doors.origin}/#invite={key}"

    def _need_passkey(self) -> None:
        if "passkey" not in self.doors.ways:
            raise Refuse("未启用通行密钥，其他用户无法登录。请先在设置中启用", 409)

    def add(self, db: Session, me: int, name: str) -> tuple[int, str]:
        self._need_passkey()
        self._start(db, me, MANAGE)
        id = db.scalar(select(State.next_id))
        db.execute(update(State).values(next_id=State.next_id + 1))
        who = User(id=id, name=self._name(db, name), state=WAITING, handle=bytes_to_base64url(digest(new_key()).encode()[:32]))
        db.add(who)
        db.flush()
        told = self.host.people(db, [id]).get(id)
        if not told or told.name != who.name or told.active or self._lets_all(db, who):
            raise Refuse(NOT_READY, 409)
        return id, self._link(db, who, "invite", 24, me)

    def invite(self, db: Session, me: int, id: int) -> str:
        self._need_passkey()
        self._start(db, me, MANAGE)
        return self._link(db, self._whom(db, me, id, WAITING), "invite", 24, me)

    def rename(self, db: Session, me: int, id: int, name: str) -> None:
        self._start(db, me, MANAGE)
        if id == me:  # 自己的只有站长能改，成员能改就能冒充别人
            who = db.get(User, id)
            if me not in self.owners(db):
                raise Refuse("名称由管理员更改", 403)
        else:
            who = self._whom(db, me, id, WAITING, ON, OFF)
        who.name, who.changed = self._name(db, name, id), now_ms()

    def disable(self, db: Session, me: int, id: int) -> None:
        self._start(db, me, MANAGE, leaving=id)
        who = self._whom(db, me, id, ON)
        self._keep_owner(db, id)
        self.doors.hold(db, who)
        self.doors.drop_links(db, who)
        self.doors.drop_sent(db, who)  # 重新启用以后也不会又能用
        who.state, who.changed = OFF, now_ms()
        self.doors.close_all(db, Shelf(who.id, who.old))
        if who.old:
            self.doors.move(db, who)

    def enable(self, db: Session, me: int, id: int) -> None:
        self._start(db, me, MANAGE)
        who = self._whom(db, me, id, OFF)
        self.doors.close_all(db, Shelf(who.id, who.old))  # 停用那一刻正好登录进来的也不算
        who.state, who.changed = ON, now_ms()

    def remove(self, db: Session, me: int, id: int) -> None:
        """名称、登录方式和设备都清掉，编号留着。启用着的要先停用。"""
        self._start(db, me, MANAGE, leaving=id)
        who = self._whom(db, me, id, OFF, WAITING)
        if self.access:  # 核对过能动他，才能清掉他的角色。反过来的话，角色一清谁都能动他了
            self.access.leaving(db, [id], deleted=True)
        self.doors.clear(db, who)
        who.state, who.name, who.owner, who.reset_at, who.reset_by, who.changed = GONE, None, False, None, None, now_ms()
        self.kit.emit("login.purged", db, id)

    def logout(self, db: Session, me: int, id: int) -> int:
        self._start(db, me, MANAGE)
        who = self._whom(db, me, id, ON)
        return self.doors.close_all(db, Shelf(who.id, who.old))

    def reset(self, db: Session, me: int, id: int) -> str:
        """清掉他的登录方式，给一个重新登记的链接。拿到链接的人就能以他的身份登录，所以站长的只能在服务器上做。"""
        self._need_passkey()
        self._start(db, me, RESET)
        who = self._whom(db, me, id, ON)
        if id in self.owners(db):
            raise Refuse("站长的登录方式只能在服务器上重设", 403)
        self.doors.clear(db, who)
        who.reset_at, who.reset_by, who.changed = now_ms(), me, now_ms()
        return self._link(db, who, "reset", 1, me)

    def set_owner(self, db: Session, me: int, id: int, owner: bool) -> None:
        """没装权限插件时才有。"""
        if self.access:
            raise Refuse("已安装权限插件，请在“权限”中设置站长", 404)
        self._start(db, me, MANAGE)
        who = self._whom(db, me, id, ON)
        if not owner:
            self._keep_owner(db, id)
        self.doors.hold(db, who)
        who.owner, who.changed = owner, now_ms()
        self.settle(db)

    def _keep_owner(self, db: Session, id: int) -> None:
        left = self.owners(db)
        if id in left and len(left) < 2:
            raise Refuse(LAST, 409)

    def settle(self, db: Session) -> None:
        """对齐两件事。要先占住 login_state。

        权限插件里有可用的站长以后，这里的站长标记全部清掉，以后卸掉它也不会让早已降级的人又变回站长。
        还在用老表的那个账号不再是可用的站长时，把他的登录数据搬走：0.2.x 不认停用和降级，换回去他就又是站长了。"""
        db.flush()
        owners = self.owners(db)
        for who in db.scalars(select(User).where(User.old)).all():
            if who.id not in owners and (owners or who.state != ON):  # 权限插件刚装上、还没指定站长的先不动
                self.doors.move(db, who)
        if self.access and owners:  # 要等上面搬完：先钥匙再用户，次序和登录时一样
            db.execute(update(User).where(User.owner).values(owner=False))
        if not db.scalar(select(User.id).where(User.old)):  # 换回旧版时又写进老表的，谁的也不是
            for table in (LoginSession, LoginTicket, Passkey, Shelf(1, True).codes):
                db.execute(delete(table))

    # ---------------- 凭链接加入，或重设后重新登记 ----------------

    def invited(self, db: Session, key: str) -> tuple[Link, User] | None:
        """链接现在能不能用。只看，不用掉。"""
        want = or_(and_(Link.kind == "invite", User.state == WAITING), and_(Link.kind == "reset", User.state == ON))
        found = db.execute(select(Link, User).join(User, User.id == Link.user_id).where(Link.hash == digest(key), Link.until > now_ms(), want)).first()
        return found if found and self._may_send(db, *found) else None

    def _may_send(self, db: Session, link: Link, who: User) -> bool:
        """发链接的人现在还能不能发这一条。用的时候再核对一遍，和当面操作的规矩一样。"""
        by = self.ready() and link.made_by and self.host.person(db, link.made_by)
        if not by or not self.host.can(by, MANAGE if link.kind == "invite" else RESET) or not self.manages(db, link.made_by, who.id):
            return False
        return link.kind == "invite" or who.id not in self.owners(db)

    def join(self, db: Session, key: str, got: Any, name: str) -> tuple[User, Link] | None:
        """登记第一个通行密钥，链接作废，账号启用，三件事一起成。同时来两个，只有一个拿得到。"""
        self.turn(db)
        found = self.invited(db, key)
        if not found:
            return None
        link, who = found
        db.expunge(link)
        if db.execute(delete(Link).where(Link.hash == link.hash)).rowcount != 1:
            return None
        self.doors.save_passkey(db, who, got, name)
        who.state, who.changed = ON, now_ms()
        db.flush()
        return who, link

    # ---------------- 服务器上的命令用 ----------------

    def pick(self, db: Session, id: int | None) -> User:
        """不写编号时，只有一个用户才知道说的是谁。有几个就要写明，不猜。"""
        if id is None:
            some = db.scalars(select(User).where(User.state != GONE).limit(2)).all()
            if len(some) != 1:
                raise Refuse("有多个用户，请写明用户编号", 409)
            return some[0]
        who = db.get(User, id)
        if not who or who.state == GONE:
            raise Refuse(f"没有用户 {id}", 404)
        return who

    def make_owner(self, db: Session, id: int) -> bool:
        """已经是站长的返回假。"""
        if self.access:
            raise Refuse("已安装权限插件，请使用命令 access owner", 409)
        self.turn(db)
        who = self.pick(db, id)
        if who.state != ON:
            raise Refuse(f"用户 {id} 未启用", 409)
        if who.owner:
            return False
        who.owner, who.changed = True, now_ms()
        return True

    def restored(self, db: Session) -> None:
        """从备份恢复以后：备份之后停用的人又能登录了，用过的编号也可能再发一次。全部退出，编号往后跳。"""
        self.turn(db)
        for table in (LoginSession, Shelf(0, False).sessions, LoginTicket, Link):
            db.execute(delete(table))
        db.execute(update(State).values(next_id=State.next_id + 1000))
