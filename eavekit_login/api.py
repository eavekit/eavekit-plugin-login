from typing import Annotated, Any

from eavekit import public
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy.orm import Session

from .device import device_name
from .service import CODE_TRIES, COOKIE, Doors, Here, Refused, Tries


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


def build(kit, login: Doors, guard) -> APIRouter:
    host, safety, api = kit.host, kit.service("safety"), APIRouter()
    tries, asks, again = safety.limiter(5, 900), safety.limiter(30, 900), Tries(5, 900)  # 前两个按来源算，后一个按账号算，只算试错的
    Db = Annotated[Session, host.db()]
    Me, Fresh = Annotated[Any, host.user()], Annotated[Any, guard.recent_user()]

    def visitor(request: Request) -> str:
        return kit.service("vault").tag("ip", host.client_ip(request))

    def this_login(request: Request, me: Me) -> Here:
        return guard.here(request)

    Tag, Now, ours = Annotated[str, Depends(visitor)], Annotated[Here, Depends(this_login)], Depends(guard.ours)

    # ---------- 登录 ----------
    def let_in(db: Session, request: Request, response: Response, way: str, how: str) -> dict:
        """所有登录方式都从这里进。"""
        device = device_name(request.headers.get("user-agent", ""))
        kit.emit("login.check", db, way, device)  # 想拦下来的抛 HTTPException
        response.set_cookie(COOKIE, login.open_session(db, device, way), max_age=login.days * 86_400, secure=True, httponly=True, samesite="strict", path="/")
        host.audit(db, guard.owner, "login", device, how, request)
        kit.after(db, "login.done", way, how, device)  # 已经登录成功了，后面的出错不能把人挡在外面
        db.commit()
        return {"ok": True}

    def only(on: bool) -> None:
        if not on:
            raise HTTPException(404, "未启用此登录方式")

    def slow_down(db: Session, tag: str) -> None:
        if kit.service("safety").banned(db, tag) or not tries.hit(tag):
            raise HTTPException(429, "尝试次数过多，请 15 分钟后重试")

    def turn_away(db: Session, tag: str, why: str) -> None:
        kit.service("safety").strike(db, tag, "登录失败", limit=5)
        db.commit()  # 抛错会回滚，先把这一次记下来
        raise HTTPException(401, why)

    @api.get("/admin/login", dependencies=[public("登录页要知道有哪几种方式，只给名字")])
    def ways():
        """开着哪几种登录方式"""
        return {"ways": login.ways}

    @api.post("/admin/login", dependencies=[public("还没登录才要用它。凭服务器上生成的一次性链接"), ours])
    def by_link(body: Key, request: Request, response: Response, db: Db, tag: Tag):
        """用一次性链接登录。启用了动态码就返回下一步的编号"""
        # 链接是从服务器上拿的，对了就放行，自己被误封时也能进来
        if not login.use_ticket(db, body.key):
            slow_down(db, tag)
            turn_away(db, tag, "链接已失效，请重新生成")
        if login.has_code(db):
            db.commit()
            return {"ok": False, "step": login.halfway.put(CODE_TRIES)}
        return let_in(db, request, response, "link", "链接")

    @api.post("/admin/login/code", dependencies=[public("链接登录的第二步，凭上一步给的编号和验证码"), ours])
    def by_code(body: Code, request: Request, response: Response, db: Db, tag: Tag):
        """链接登录的第二步，交 6 位动态码"""
        left = login.halfway.take(body.step)
        if not left:
            raise HTTPException(401, "链接已过期或错误次数过多，请重新生成")
        if login.check_code(db, body.code):
            return let_in(db, request, response, "code", "链接和验证码")
        kit.service("safety").strike(db, tag, "登录失败", limit=5)
        db.commit()
        return {"ok": False, "step": login.halfway.put(left - 1) if left > 1 else ""}

    @api.post("/admin/login/passkey/start", dependencies=[public("还没登录才要用它。发一道只能用一次的题给通行密钥签名"), ours])
    def ask_passkey(tag: Tag):
        """要一道题给通行密钥签名"""
        only("passkey" in login.ways)
        if not asks.hit(tag):
            raise HTTPException(429, "尝试次数过多，请 15 分钟后重试")
        return login.ask_passkey("login")

    @api.post("/admin/login/passkey", dependencies=[public("还没登录才要用它。凭通行密钥的签名"), ours])
    def by_passkey(body: Proof, request: Request, response: Response, db: Db, tag: Tag):
        """交签名，登录"""
        only("passkey" in login.ways)
        slow_down(db, tag)
        try:
            name = login.check_passkey(db, "login", body.id, body.credential)
        except Refused as e:
            turn_away(db, tag, str(e))
        return let_in(db, request, response, "passkey", f"通行密钥 {name}")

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
        if (began := again.begin()) is None:
            raise HTTPException(429, "尝试次数过多，请 15 分钟后重试")
        try:
            ok = login.check_code(db, body.code) if body.code else body.credential and login.check_passkey(db, "verify", body.id, body.credential, here.id)
        except Refused as e:
            raise HTTPException(422, str(e)) from e
        if not ok:
            raise HTTPException(422, "验证码错误，请等待下一个验证码后重试")
        login.confirm(db, here.id, way)
        db.commit()
        again.right(began)
        return {"ok": True}

    # ---------- 登录方式和设备 ----------
    @api.get("/admin/account")
    def account(here: Now, db: Db):
        """登录方式和登录的设备"""
        return login.account(db, here)

    @api.post("/admin/account/code/start")
    def start_code(me: Fresh):
        """要一个新的动态码密钥和二维码"""
        only("code" in login.ways)
        return login.start_code()

    @api.post("/admin/account/code")
    def save_code(body: Code, me: Fresh, db: Db):
        """输入手机上的码，确认启用动态码"""
        try:
            retry = login.save_code(db, body.step, body.code)
        except Refused as e:
            raise HTTPException(422, str(e)) from e
        if retry:
            return {"ok": False, "step": retry}
        host.audit(db, me, "code.on")
        db.commit()
        return {"ok": True}

    @api.post("/admin/account/code/off")
    def drop_code(me: Fresh, db: Db):
        """停用动态码"""
        login.drop_code(db)
        host.audit(db, me, "code.off")
        db.commit()
        return {"ok": True}

    @api.post("/admin/account/passkeys/start")
    def start_passkey(me: Fresh, here: Now, db: Db):
        """登记通行密钥：要一道题"""
        only("passkey" in login.ways)
        return login.start_passkey(db, here)

    @api.post("/admin/account/passkeys", status_code=201)
    def save_passkey(body: Proof, request: Request, me: Fresh, here: Now, db: Db):
        """登记通行密钥：交结果"""
        name = body.name or device_name(request.headers.get("user-agent", ""))
        try:
            login.save_passkey(db, here, body.id, body.credential, name)
        except Refused as e:
            raise HTTPException(422, str(e)) from e
        host.audit(db, me, "passkey.add", name)
        db.commit()
        return {"ok": True}

    @api.post("/admin/account/passkeys/rename")
    def rename_passkey(body: Name, me: Fresh, db: Db):
        """给通行密钥改个名字"""
        if not login.name_passkey(db, body.id, body.name):
            raise HTTPException(404, "通行密钥不存在")
        host.audit(db, me, "passkey.rename", body.name)
        db.commit()
        return {"ok": True}

    @api.post("/admin/account/passkeys/remove")
    def drop_passkey(body: Id, me: Fresh, db: Db):
        """删掉一个通行密钥"""
        if not login.drop_passkey(db, body.id):
            raise HTTPException(404, "通行密钥不存在")
        host.audit(db, me, "passkey.remove")
        db.commit()
        return {"ok": True}

    @api.post("/admin/account/sessions/close")
    def close_session(body: Id, me: Me, here: Now, db: Db):
        """让一台设备退出登录"""
        if not login.close(db, body.id):
            raise HTTPException(404, "此设备已退出登录")
        host.audit(db, me, "logout", "" if body.id == here.id else "另一台设备")
        db.commit()
        return {"ok": True}

    @api.post("/admin/account/sessions/close-others")
    def close_others(me: Me, here: Now, db: Db):
        """让其他设备都退出登录"""
        count = login.close_others(db, here.id)
        host.audit(db, me, "logout.others", detail=f"{count} 台")
        db.commit()
        return {"count": count}

    @api.post("/admin/logout")
    def logout(me: Me, here: Now, response: Response, db: Db):
        """退出登录"""
        login.close(db, here.id)
        host.audit(db, me, "logout")
        db.commit()
        response.delete_cookie(COOKIE, secure=True, httponly=True, samesite="strict", path="/")
        return {"ok": True}

    return api
