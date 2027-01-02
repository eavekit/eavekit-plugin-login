from typing import Annotated, Any

from eavekit import i18n, public
from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy.orm import Session

from .device import device_name
from .people import MANAGE, READ, RESET, People
from .service import CODE_TRIES, COOKIE, Doors, Here, Refused, Tries, reason
from .store import Shelf, User, digest
from .text import T


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Key(Strict):
    key: str = Field(max_length=100)


class Id(Strict):
    id: str = Field(max_length=1500)


class Name(Id):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]


class Code(Strict):
    step: str = Field(max_length=100)
    code: str = Field(pattern=r"^[0-9]{6}$")


class Proof(Strict):
    id: str = Field(max_length=1000)  # 题封在编号里，比较长
    credential: dict
    name: Annotated[str, StringConstraints(strip_whitespace=True, max_length=40)] = ""


class Again(Strict):
    """重新验证：给验证码，或者给通行密钥的结果。"""
    code: str = Field("", pattern=r"^([0-9]{6})?$")
    id: str = Field("", max_length=1000)
    credential: dict | None = None


class Join(Key):
    id: str = Field(max_length=1000)
    credential: dict


class Named(Strict):
    name: str = Field(min_length=1, max_length=200)


class Find(Strict):
    """名称放在请求体里，不放网址：网址会留在服务器的访问日志里。"""
    text: str = Field("", max_length=100)
    skip: int = Field(0, ge=0, le=10**9)


class Owner(Strict):
    owner: bool


Who = Annotated[int, Path(ge=1, le=2**63 - 1)]
GONE_LINK = T("gone.link")


def build(kit, login: Doors, guard, users: People) -> APIRouter:
    host, safety, api = kit.host, kit.service("safety"), APIRouter()
    tries, asks = safety.limiter(5, 900), safety.limiter(30, 900)  # 按来源算
    again, codes = Tries(5, 900), Tries(5, 900)  # 重新验证、登录时的动态码：按人算，只算试错的，谁也不会连累别人
    Db = Annotated[Session, host.db()]
    Me, Fresh = Annotated[Any, host.user()], Annotated[Any, guard.recent_user()]

    def visitor(request: Request) -> str:
        return kit.service("vault").tag("ip", host.client_ip(request))

    def this_login(request: Request, me: Me) -> Here:
        return guard.here(request)

    Tag, Now, ours = Annotated[str, Depends(visitor)], Annotated[Here, Depends(this_login)], Depends(guard.ours)

    # ---------- 登录 ----------
    def let_in(db: Session, request: Request, response: Response, id: int, way: str, how: str) -> dict:
        """所有登录方式都从这里进。每次都换新的 Cookie，这个浏览器原来的登录退出。"""
        who = login.enter(db, id)
        if not who:
            raise HTTPException(403, i18n.local(T("disabled")))
        if not users.welcome(db, who):
            raise HTTPException(403, i18n.local(T("owners.only")))
        device = device_name(request.headers.get("user-agent", ""))
        kit.emit("login.check", db, way, device)  # 想拦下来的抛 HTTPException
        login.leave(db, request.cookies.get(COOKIE))
        response.set_cookie(COOKIE, login.open_session(db, who, device, way), max_age=login.days * 86_400, secure=True, httponly=True, samesite="strict", path="/")
        host.audit(db, users.member(db, who), "login", device, how, request)
        kit.after(db, "login.done", way, how, device)  # 已经登录成功了，后面的出错不能把人挡在外面
        kit.after(db, "login.entered", who.id, how, device)
        db.commit()
        return {"ok": True}

    def only(on: bool) -> None:
        if not on:
            raise HTTPException(404, i18n.local(T("way.off")))

    def slow_down(db: Session, tag: str) -> None:
        if kit.service("safety").banned(db, tag) or not tries.hit(tag):
            raise HTTPException(429, i18n.local(T("slow")))

    def turn_away(db: Session, tag: str, why: str) -> None:
        kit.service("safety").strike(db, tag, T("failed"), limit=5)
        db.commit()  # 抛错会回滚，先把这一次记下来
        raise HTTPException(401, i18n.local(why))

    @api.get("/admin/login", dependencies=[public("登录页要知道有哪几种方式，只给名字")])
    def ways():
        """开着哪几种登录方式"""
        return {"ways": login.ways}

    @api.post("/admin/login", dependencies=[public("还没登录才要用它。凭服务器上生成的一次性链接"), ours])
    def by_link(body: Key, request: Request, response: Response, db: Db, tag: Tag):
        """用一次性链接登录。启用了动态码就返回下一步的编号"""
        # 链接是从服务器上拿的，对了就放行，自己被误封时也能进来
        who = login.use_ticket(db, body.key)
        if not who:
            slow_down(db, tag)
            turn_away(db, tag, T("old.link"))
        if login.has_code(db, Shelf(who.id, who.old)):
            step = login.halfway.put((CODE_TRIES, who.id))
            db.commit()
            return {"ok": False, "step": step}
        return let_in(db, request, response, who.id, "link", T("how.link"))

    @api.post("/admin/login/code", dependencies=[public("链接登录的第二步，凭上一步给的编号和验证码"), ours])
    def by_code(body: Code, request: Request, response: Response, db: Db, tag: Tag):
        """链接登录的第二步，交 6 位动态码"""
        left, id = login.halfway.take(body.step) or (0, 0)
        who = left and login.enter(db, id)
        if not who:
            raise HTTPException(401, i18n.local(T("old.step")))
        if (began := codes.begin(id)) is None:
            raise HTTPException(429, i18n.local(T("slow")))
        if login.check_code(db, Shelf(who.id, who.old), body.code):
            done = let_in(db, request, response, id, "code", T("how.code"))
            codes.right(id, began)
            return done
        kit.service("safety").strike(db, tag, T("failed"), limit=5)
        db.commit()
        return {"ok": False, "step": login.halfway.put((left - 1, id)) if left > 1 else ""}

    @api.post("/admin/login/passkey/start", dependencies=[public("还没登录才要用它。发一道只能用一次的题给通行密钥签名"), ours])
    def ask_passkey(tag: Tag):
        """要一道题给通行密钥签名"""
        only("passkey" in login.ways)
        if not asks.hit(tag):
            raise HTTPException(429, i18n.local(T("slow")))
        return login.ask_passkey("login")

    @api.post("/admin/login/passkey", dependencies=[public("还没登录才要用它。凭通行密钥的签名"), ours])
    def by_passkey(body: Proof, request: Request, response: Response, db: Db, tag: Tag):
        """交签名，登录"""
        only("passkey" in login.ways)
        slow_down(db, tag)
        try:
            id, name = login.check_passkey(db, "login", body.id, body.credential)
        except Refused as e:
            turn_away(db, tag, reason(e))
        return let_in(db, request, response, id, "passkey", T("how.key", name=name))

    # ---------- 重新验证 ----------
    @api.post("/admin/verify/start")
    def start_verify(here: Now):
        """重新验证：要一道题给通行密钥签名"""
        return login.ask_passkey("verify", here.id)

    @api.post("/admin/verify")
    def verify(body: Again, here: Now, db: Db):
        """重新验证：交动态码或签名，通过后 5 分钟内不再问"""
        way = "code" if body.code else "passkey"
        only(way in login.verify_ways)
        if (began := again.begin(here.user)) is None:
            raise HTTPException(429, i18n.local(T("slow")))
        try:
            ok = login.check_code(db, here.shelf, body.code) if body.code else body.credential and login.check_passkey(db, "verify", body.id, body.credential, here.id, here.user)
        except Refused as e:
            raise HTTPException(422, reason(e)) from e
        if not ok:
            raise HTTPException(422, i18n.local(T("bad.code")))
        login.confirm(db, here, way)
        db.commit()
        again.right(here.user, began)
        return {"ok": True}

    # ---------- 登录方式和设备 ----------
    def my_turn(db: Session, request: Request, here: Here) -> User:
        """添加登录方式之前：排到自己，再看一遍这次登录还在不在。等的时候可能已经退出或重设了。"""
        db.commit()  # 结束前面的读，下面轮到自己以后读到的才是最新的
        users.turn(db)
        who = login.enter(db, here.user)
        now = login.identify(db, request.cookies.get(COOKIE))[0]
        if not who or not now or now.id != here.id:
            raise HTTPException(401, i18n.local(T("first")))
        return who

    @api.get("/admin/account")
    def account(me: Me, here: Now, db: Db):
        """登录方式和登录的设备"""
        return i18n.local(login.account(db, db.get(User, here.user), here)) | {
            "users": users.ready() and host.can(me, READ), "keep": here.user not in users.owners(db)}  # keep：最后一个通行密钥不能删

    @api.post("/admin/account/seen")
    def seen(me: Me, here: Now, db: Db):
        """看到了“登录方式被重设过”的提示"""
        who = db.get(User, here.user)
        who.reset_at = who.reset_by = None
        db.commit()
        return {"ok": True}

    @api.post("/admin/account/code/start")
    def start_code(me: Fresh, here: Now):
        """要一个新的动态码密钥和二维码"""
        only("code" in login.ways)
        return login.start_code(here.user)

    @api.post("/admin/account/code")
    def save_code(body: Code, request: Request, me: Fresh, here: Now, db: Db):
        """输入手机上的码，确认启用动态码"""
        who = my_turn(db, request, here)
        try:
            retry = login.save_code(db, Shelf(who.id, who.old), body.step, body.code)
        except Refused as e:
            raise HTTPException(422, reason(e)) from e
        if retry:
            return {"ok": False, "step": retry}
        host.audit(db, me, "code.on")
        db.commit()
        return {"ok": True}

    @api.post("/admin/account/code/off")
    def drop_code(me: Fresh, here: Now, db: Db):
        """停用动态码"""
        login.drop_code(db, here.shelf)
        host.audit(db, me, "code.off")
        db.commit()
        return {"ok": True}

    @api.post("/admin/account/passkeys/start")
    def start_passkey(me: Fresh, here: Now, db: Db):
        """登记通行密钥：要一道题"""
        only("passkey" in login.ways)
        return login.start_passkey(db, db.get(User, here.user), here.id)

    @api.post("/admin/account/passkeys", status_code=201)
    def save_passkey(body: Proof, request: Request, me: Fresh, here: Now, db: Db):
        """登记通行密钥：交结果"""
        name = body.name or device_name(request.headers.get("user-agent", ""))
        try:
            got = login.prove_passkey(db.get(User, here.user), here.id, body.id, body.credential)
            login.save_passkey(db, my_turn(db, request, here), got, name)
        except Refused as e:
            raise HTTPException(422, reason(e)) from e
        host.audit(db, me, "passkey.add", name)
        db.commit()
        return {"ok": True}

    @api.post("/admin/account/passkeys/rename")
    def rename_passkey(body: Name, me: Fresh, here: Now, db: Db):
        """给通行密钥改个名字"""
        if not login.name_passkey(db, here.shelf, body.id, body.name):
            raise HTTPException(404, i18n.local(T("no.key")))
        host.audit(db, me, "passkey.rename", body.name)
        db.commit()
        return {"ok": True}

    @api.post("/admin/account/passkeys/remove")
    def drop_passkey(body: Id, me: Fresh, here: Now, db: Db):
        """删掉一个通行密钥"""
        db.commit()
        users.turn(db)
        if not login.drop_passkey(db, here.shelf, body.id):
            raise HTTPException(404, i18n.local(T("no.key")))
        if here.user not in users.owners(db) and not login.count_passkeys(db, here.shelf):
            raise HTTPException(409, i18n.local(T("last.key")))
        host.audit(db, me, "passkey.remove")
        db.commit()
        return {"ok": True}

    @api.post("/admin/account/sessions/close")
    def close_session(body: Id, me: Me, here: Now, db: Db):
        """让一台设备退出登录"""
        if not login.close(db, here.shelf, body.id):
            raise HTTPException(404, i18n.local(T("no.device")))
        host.audit(db, me, "logout", "" if body.id == here.id else T("other"))
        db.commit()
        return {"ok": True}

    @api.post("/admin/account/sessions/close-others")
    def close_others(me: Me, here: Now, db: Db):
        """让其他设备都退出登录"""
        count = login.close_all(db, here.shelf, but=here.id)
        host.audit(db, me, "logout.others", detail=T("count", n=count))
        db.commit()
        return {"count": count}

    @api.post("/admin/logout")
    def logout(me: Me, here: Now, response: Response, db: Db):
        """退出登录"""
        login.close(db, here.shelf, here.id)
        host.audit(db, me, "logout")
        db.commit()
        response.delete_cookie(COOKIE, secure=True, httponly=True, samesite="strict", path="/")
        return {"ok": True}

    # ---------- 凭邀请加入，重设后重新登记 ----------
    def by_invite(db: Session, tag: str, key: str):
        """无效、过期、用过、停用，说法都一样。对的不看封禁。"""
        if found := users.invited(db, key):
            return found
        slow_down(db, tag)
        turn_away(db, tag, GONE_LINK)

    @api.post("/admin/invite", dependencies=[public("还没有登录方式才要用它。凭邀请链接，只返回站点和自己的名称"), ours])
    def invited(body: Key, request: Request, db: Db, tag: Tag):
        """看看邀请给谁的，不会用掉它"""
        link, who = by_invite(db, tag, body.key)
        now = login.identify(db, request.cookies.get(COOKIE))[1]
        return i18n.local({"site": login.site.name, "name": login.name_of(who), "kind": link.kind, "until": link.until, "now": login.name_of(now) if now else ""})

    @api.post("/admin/invite/start", dependencies=[public("还没有登录方式才要用它。凭邀请链接，发一道只能用一次的题"), ours])
    def start_join(body: Key, db: Db, tag: Tag):
        """接受邀请：要一道题，登记第一个通行密钥"""
        only("passkey" in login.ways)
        _, who = by_invite(db, tag, body.key)
        return login.start_passkey(db, who, "invite " + digest(body.key))

    @api.post("/admin/invite/finish", dependencies=[public("还没有登录方式才要用它。凭邀请链接和刚登记的通行密钥"), ours])
    def join(body: Join, request: Request, response: Response, db: Db, tag: Tag):
        """接受邀请：交登记的结果，启用账号并登录"""
        only("passkey" in login.ways)
        _, who = by_invite(db, tag, body.key)
        device = device_name(request.headers.get("user-agent", ""))
        try:
            got = login.prove_passkey(who, "invite " + digest(body.key), body.id, body.credential)
            db.commit()
            done = users.join(db, body.key, got, device)
        except Refused as e:
            raise HTTPException(422, reason(e)) from e
        if not done:
            raise HTTPException(401, i18n.local(GONE_LINK))
        who, link = done
        host.audit(db, users.member(db, who), "user.join" if link.kind == "invite" else "user.rejoin", T("log.user", id=who.id), request=request)
        if link.kind == "invite" and link.made_by:
            kit.after(db, "login.joined", who.id, link.made_by, device)
        return let_in(db, request, response, who.id, "passkey", T("how.key", name=device))

    # ---------- 用户 ----------
    def change(db: Session, request: Request, me: Any, action: str, id: int, do):
        """改动都走这里：结束认人时的事务，轮到自己再核对和改，和操作日志一起提交。日志只写编号。"""
        db.commit()
        got = do(me.id)
        host.audit(db, me, action, T("log.user", id=got[0] if action == "user.add" else id), request=request)
        db.commit()
        return got

    Manage, Reset = Annotated[Any, guard.recent_user(MANAGE)], Annotated[Any, guard.recent_user(RESET)]

    @api.get("/admin/users")
    def some_users(me: Annotated[Any, host.user(READ)], db: Db, skip: Annotated[int, Query(ge=0, le=10**9)] = 0):
        """用户、状态和设备数，每次 50 名"""
        return i18n.local(users.rows(db, users.known(db, me.id), "", skip))

    @api.post("/admin/users/find")
    def find_users(body: Find, me: Annotated[Any, host.user(READ)], db: Db):
        """按名称搜索用户"""
        return i18n.local(users.rows(db, users.known(db, me.id), body.text.strip(), body.skip))

    @api.post("/admin/users", status_code=201)
    def add_user(body: Named, request: Request, me: Manage, db: Db):
        """添加用户，返回邀请链接，只给这一次"""
        id, link = change(db, request, me, "user.add", 0, lambda who: users.add(db, who, body.name))
        return {"id": id, "link": link}

    @api.post("/admin/users/{id}")
    def rename_user(id: Who, body: Named, request: Request, me: Manage, db: Db):
        """更改用户名称"""
        change(db, request, me, "user.rename", id, lambda who: users.rename(db, who, id, body.name))
        return {"ok": True}

    @api.post("/admin/users/{id}/invite")
    def invite_again(id: Who, request: Request, me: Manage, db: Db):
        """重新邀请，原来的链接作废"""
        return {"link": change(db, request, me, "user.invite", id, lambda who: users.invite(db, who, id))}

    @api.post("/admin/users/{id}/disable")
    def disable_user(id: Who, request: Request, me: Manage, db: Db):
        """停用用户，立即退出全部设备"""
        change(db, request, me, "user.disable", id, lambda who: users.disable(db, who, id))
        return {"ok": True}

    @api.post("/admin/users/{id}/enable")
    def enable_user(id: Who, request: Request, me: Manage, db: Db):
        """启用用户，原来的通行密钥可以继续使用"""
        change(db, request, me, "user.enable", id, lambda who: users.enable(db, who, id))
        return {"ok": True}

    @api.post("/admin/users/{id}/remove")
    def remove_user(id: Who, request: Request, me: Manage, db: Db):
        """删除已停用或等待加入的用户，编号不再给别人"""
        change(db, request, me, "user.remove", id, lambda who: users.remove(db, who, id))
        return {"ok": True}

    @api.post("/admin/users/{id}/logout")
    def logout_user(id: Who, request: Request, me: Manage, db: Db):
        """让一名用户的全部设备退出登录"""
        return {"count": change(db, request, me, "user.logout", id, lambda who: users.logout(db, who, id))}

    @api.post("/admin/users/{id}/reset")
    def reset_user(id: Who, request: Request, me: Reset, db: Db):
        """清除一名用户的全部登录方式，返回重新登记的链接，只给这一次"""
        def do(who: int) -> str:
            link = users.reset(db, who, id)
            kit.after(db, "login.reset", id, who)
            return link

        return {"link": change(db, request, me, "user.reset", id, do)}

    @api.post("/admin/users/{id}/owner")
    def make_owner(id: Who, body: Owner, request: Request, me: Manage, db: Db):
        """设为站长或取消。安装了权限插件时在“权限”中设置"""
        change(db, request, me, "user.owner" if body.owner else "user.unowner", id, lambda who: users.set_owner(db, who, id, body.owner))
        return {"ok": True}

    return api
