"""有多个用户：各管各的登录方式，邀请、停用、删除、重设，和谁也不能冒充谁。"""
import argparse
import threading
import time
from types import SimpleNamespace

import pytest
from conftest import Site
from eavekit import Plugin, Refuse, i18n
from many import Many, Town
from sqlalchemy import event, func, select, text, update
from sunlatch import totp
from test_login import turn_on_code
from webauthn.helpers import bytes_to_base64url

from eavekit_login.people import People
from eavekit_login.service import Doors
from eavekit_login.store import Base, LoginSession, Passkey, User, UserCode, UserPasskey, UserSession, now_ms


@pytest.fixture
def town(tmp_path):
    it = Town(tmp_path)
    yield it
    it.close()


@pytest.fixture
def crowd(tmp_path):
    """连接够多，能真的同时来。别的测试只有一个连接，一个请求占两个就会卡住。"""
    it = Town(tmp_path, pool=6)
    yield it
    it.close()


def rows(town, *what):
    with town.site.session() as db:
        return db.execute(select(*what)).all()


def users(who):
    return {u["name"]: u for u in who.get("/admin/users").json()["items"]}


def run(town, name, **args):
    (command,) = [c for c in town.kit.plugins[1].commands if c.name == name]
    return getattr(town.kit.plugins[1], command.run)(argparse.Namespace(**args))


def test_join_by_invitation(town):
    id, link = town.invite(" 李四 ")
    assert id == 2 and users(town.owner)["李四"]["state"] == "waiting"
    guest = town.browser()
    seen = guest.post("/admin/invite", json={"key": link}).json()
    assert (seen["name"], seen["site"], seen["kind"], seen["now"]) == ("李四", "后台", "invite", "")
    _, key, done = town.accept(link, browser=guest)
    assert done.json() == {"ok": True}
    me = guest.get("/admin/account").json()
    assert (me["id"], me["name"], len(me["passkeys"]), len(me["sessions"]), me["users"]) == (2, "李四", 1, 1, False)
    town.kit.settle()
    assert any(to == [1] and "李四 已接受邀请" in said for to, said in town.site.told)
    assert any(to == [2] and "联系站长" in said for to, said in town.site.told)
    # 用过就作废，和从来没有过的说法一样
    used, never = (town.browser().post("/admin/invite", json={"key": k}) for k in (link, "x"))
    assert used.status_code == never.status_code == 401 and used.json() == never.json()
    # 换台设备用同一把钥匙，进来的还是他
    other, got = town.by_key(key)
    assert got.status_code == 200 and other.get("/admin/account").json()["id"] == 2


def test_members_can_do_nothing(town):
    """没装权限插件：成员没有任何权限，声明过的没声明过的都没有。"""
    id, member, _ = town.member("李四")
    with town.site.session() as db:
        me, owner = town.site.person(db, id), town.site.person(db, 1)
        assert town.site.who_can(db, "login:read") == [1]
    assert not any(town.site.can(me, p.key) for p in town.kit.permissions) and town.site.can(owner, "notes:read")
    assert not town.site.can(object(), "notes:read") and not town.site.can(None, "notes:read")
    asks = [("", {"name": "x"}), ("/find", {}), ("/1", {"name": "x"}), ("/1/owner", {"owner": True})]
    asks += [(f"/1/{x}", None) for x in ("invite", "disable", "enable", "remove", "logout", "reset")]
    for path, body in asks:
        assert member.post(f"/admin/users{path}", json=body).status_code == 403, path
    assert member.get("/admin/users").status_code == 403


def test_nobody_touches_others_things(town):
    """逐个接口用别人的编号去试，站长也不能从自己的账号页动别人的。"""
    _, one, key = town.member("李四")
    _, two, _ = town.member("王五")
    mine = one.get("/admin/account").json()
    for other in (two, town.owner):
        seen = other.get("/admin/account").json()
        assert mine["passkeys"][0]["id"] not in str(seen) and mine["sessions"][0]["id"] not in str(seen)
        assert other.post("/admin/account/sessions/close", json={"id": mine["sessions"][0]["id"]}).status_code == 404
        assert other.post("/admin/account/passkeys/rename", json={"id": mine["passkeys"][0]["id"], "name": "x"}).status_code == 404
        assert other.post("/admin/account/passkeys/remove", json={"id": mine["passkeys"][0]["id"]}).status_code == 404
        assert other.post("/admin/account/sessions/close-others").json() == {"count": 0}
    assert one.get("/admin/account").status_code == 200
    owner = town.owner.get("/admin/account").json()["sessions"][0]["id"]
    assert one.post("/admin/account/sessions/close", json={"id": owner}).status_code == 404
    assert town.owner.get("/admin/account").status_code == 200


def test_codes_are_each_ones_own(town):
    _, one, _ = town.member("李四")
    secret = turn_on_code(town.owner)
    assert one.get("/admin/account").json()["code"] is False
    theirs = turn_on_code(one)
    assert one.post("/admin/verify", json={"code": totp.code_at(secret, now_ms() // 30_000)}).status_code == 422
    assert one.post("/admin/verify", json={"code": totp.code_at(theirs, now_ms() // 30_000)}).status_code == 200
    assert one.post("/admin/account/code/off").status_code == 200
    assert town.owner.get("/admin/account").json()["code"] is True
    # 别人开始设置的，拿到编号也不能算到自己头上
    start = town.owner.post("/admin/account/code/start").json()
    code = totp.code_at(start["secret"], now_ms() // 30_000)
    assert one.post("/admin/account/code", json={"step": start["id"], "code": code}).status_code == 422


def test_wrong_codes_do_not_lock_others(town):
    _, one, _ = town.member("李四")
    turn_on_code(town.owner)
    turn_on_code(one)
    assert [one.post("/admin/verify", json={"code": "000000"}).status_code for _ in range(6)] == [422] * 5 + [429]
    assert town.owner.post("/admin/verify", json={"code": "000000"}).status_code == 422
    # 登录时的动态码也按人算，换来源、换链接都绕不过
    seen = []
    for n in range(6):
        other = town.browser(f"203.0.113.{n}")
        step = other.post("/admin/login", json={"key": town.link(2)}).json()["step"]
        seen.append(other.post("/admin/login/code", json={"step": step, "code": "000000"}).status_code)
    assert seen == [200] * 5 + [429]


def test_my_key_does_not_verify_you(town):
    """拿到别人的会话，不能用自己的钥匙当作他验证过身份。"""
    _, one, key = town.member("李四")
    _, two, _ = town.member("王五")
    start = two.post("/admin/verify/start").json()
    assert two.post("/admin/verify", json={"id": start["id"], "credential": key.get(start["options"])}).status_code == 422
    start = one.post("/admin/verify/start").json()
    assert one.post("/admin/verify", json={"id": start["id"], "credential": key.get(start["options"])}).status_code == 200


def test_same_key_id_never_replaces(town):
    """编号由设备给，能伪造：和别人的一样也不能盖掉，新表老表都查。"""
    _, one, key = town.member("李四")
    _, two, _ = town.member("王五")
    for thief in (two, town.owner):
        fake = town.key()
        fake.id = key.id
        start = thief.post("/admin/account/passkeys/start").json()
        got = thief.post("/admin/account/passkeys", json={"id": start["id"], "credential": fake.create(start["options"])})
        assert got.status_code == 422 and "已添加过" in got.text
    who, got = town.by_key(key)
    assert got.status_code == 200 and who.get("/admin/account").json()["id"] == 2
    # 反过来，站长的也不能被新来的盖掉
    mine = town.key()
    start = town.owner.post("/admin/account/passkeys/start").json()
    assert town.owner.post("/admin/account/passkeys", json={"id": start["id"], "credential": mine.create(start["options"])}).status_code == 201
    fake = town.key()
    fake.id = mine.id
    assert town.accept(town.invite("赵六")[1], fake)[2].status_code == 422
    assert users(town.owner)["赵六"]["state"] == "waiting"


def test_wrong_handle_is_refused(town):
    _, _, key = town.member("李四")
    browser = town.browser()
    for handle, status in ((bytes_to_base64url(b"owner"), 401), (None, 200)):
        start = browser.post("/admin/login/passkey/start").json()
        answer = key.get(start["options"])
        if handle:
            answer["response"]["userHandle"] = handle
        assert browser.post("/admin/login/passkey", json={"id": start["id"], "credential": answer}).status_code == status


def test_everyone_has_another_handle(town):
    links = [town.invite(n)[1] for n in ("李四", "王五")]
    got = [town.browser().post("/admin/invite/start", json={"key": k}).json()["options"]["user"] for k in links]
    owner = town.owner.post("/admin/account/passkeys/start").json()["options"]["user"]
    assert owner["id"] == bytes_to_base64url(b"owner") and owner["name"] == "站长"
    assert len({owner["id"], *(g["id"] for g in got)}) == 3 and [g["name"] for g in got] == ["李四", "王五"]


def test_disable_takes_effect_at_once(town):
    id, one, key = town.member("李四")
    link = town.link(id)
    with town.site.session() as db:
        me = town.site.person(db, id)
        assert town.site.login.sessions(db, me)
    assert town.owner.post(f"/admin/users/{id}/disable").status_code == 200
    assert one.get("/admin/account").status_code == 401
    assert town.by_key(key)[1].status_code == 403
    assert town.browser().post("/admin/login", json={"key": link}).status_code == 401
    with town.site.session() as db:
        assert town.site.person(db, id) is None and town.site.login.sessions(db, me) == []
        assert town.site.people(db, [id])[id].active is False
        with pytest.raises(Refuse):
            town.site.login.new_link(db, id)
    assert town.owner.post(f"/admin/users/{id}/enable").status_code == 200
    assert one.get("/admin/account").status_code == 401  # 旧的登录不会活过来
    assert town.by_key(key)[1].status_code == 200


def test_session_of_an_unknown_state_is_refused(town):
    _, one, _ = town.member("李四")
    for state in ("off", "waiting", "gone", "什么"):
        with town.site.session() as db:
            db.execute(update(User).where(User.id == 2).values(state=state))
            db.commit()
        assert one.get("/admin/account").status_code == 401, state


def test_removed_for_good(town):
    gone = []

    class Watcher(Plugin):
        name, on = "watcher", {"login.purged": lambda db, id: gone.append(id)}

    town.kit.plugins.append(Watcher)
    id, one, key = town.member("李四")
    assert town.owner.post(f"/admin/users/{id}/remove").status_code == 409  # 要先停用
    town.owner.post(f"/admin/users/{id}/disable")
    assert town.owner.post(f"/admin/users/{id}/remove").status_code == 200 and gone == [id]
    assert "李四" not in users(town.owner) and town.by_key(key)[1].status_code == 401
    assert not rows(town, UserPasskey) and not rows(town, UserSession)
    with town.site.session() as db:
        told = town.site.people(db, [id])[id]
        assert told.name == "已删除的用户 2" and not told.active and "李四" not in str(db.execute(select(User.name)).all())
    assert town.invite("李四")[0] == 3  # 编号不再给别人
    for what in ("enable", "disable", "reset", "remove"):
        assert town.owner.post(f"/admin/users/{id}/{what}").status_code == 404


def test_reset_someone(town):
    id, one, key = town.member("李四")
    link = town.owner.post(f"/admin/users/{id}/reset").json()["link"].split("#invite=")[1]
    assert one.get("/admin/account").status_code == 401 and town.by_key(key)[1].status_code == 401
    assert town.browser().post("/admin/invite", json={"key": link}).json()["kind"] == "reset"
    again, _, done = town.accept(link)
    me = again.get("/admin/account").json()
    assert done.status_code == 200 and me["id"] == id and me["reset"]["by"] == "站长"
    town.kit.settle()
    assert any(to == [1, 2] and "重设了 李四" in said for to, said in town.site.told)
    assert again.post("/admin/account/seen").status_code == 200 and again.get("/admin/account").json()["reset"] is None


def test_owners_are_not_reset_from_the_web(town):
    id, one, key = town.member("李四")
    assert town.owner.post(f"/admin/users/{id}/owner", json={"owner": True}).status_code == 200
    assert town.owner.post(f"/admin/users/{id}/reset").status_code == 403 and one.post("/admin/users/1/reset").status_code == 403
    assert town.owner.post("/admin/users/1/reset").status_code == 409
    assert one.get("/admin/account").json()["users"] is True


def test_expired_and_replaced_links(town):
    id, old = town.invite("李四")
    new = town.owner.post(f"/admin/users/{id}/invite").json()["link"].split("#invite=")[1]
    assert town.accept(old)[2].status_code == 401
    with town.site.session() as db:
        db.execute(text("UPDATE login_links SET until = 1"))
        db.commit()
    assert town.accept(new)[2].status_code == 401
    # 邀请链接不能当登录链接用，反过来也不行
    new = town.owner.post(f"/admin/users/{id}/invite").json()["link"].split("#invite=")[1]
    assert town.browser().post("/admin/login", json={"key": new}).status_code == 401
    assert town.browser().post("/admin/invite", json={"key": town.link()}).status_code == 401
    # 撤销邀请
    assert town.owner.post(f"/admin/users/{id}/remove").status_code == 200 and town.accept(new)[2].status_code == 401


def test_good_links_pass_a_banned_address(town):
    _, link = town.invite("李四")
    guest = town.browser("203.0.113.9")
    assert [guest.post("/admin/invite", json={"key": "x"}).status_code for _ in range(6)] == [401] * 5 + [429]
    assert town.accept(link, browser=guest)[2].status_code == 200


def test_nothing_secret_is_kept(town):
    _, link = town.invite("李四")
    login = town.link()
    with town.site.session() as db:
        kept = str([db.execute(select(t)).all() for t in Base.metadata.sorted_tables]) + str(town.site.log)
    assert link not in kept and login not in kept and "李四" not in str(town.site.log)


def test_new_cookie_every_time(town):
    """登录前塞的 Cookie 不会留用；在同一个浏览器里换人，原来那次就退出。"""
    _, link = town.invite("李四")
    guest = town.browser()
    guest.cookies.set("__Host-login", "planted")
    town.accept(link, browser=guest)
    planted = town.browser()
    planted.cookies.set("__Host-login", "planted")
    assert planted.get("/admin/account").status_code == 401
    before = len(rows(town, LoginSession.id))
    old = town.owner.cookies["__Host-login"]
    _, link = town.invite("王五")
    assert town.owner.post("/admin/invite", json={"key": link}).json()["now"] == "站长"
    town.accept(link, browser=town.owner)
    assert town.owner.get("/admin/account").json()["id"] == 3 and len(rows(town, LoginSession.id)) == before - 1
    stale = town.browser()
    stale.cookies.set("__Host-login", old)
    assert stale.get("/admin/account").status_code == 401


def test_names(town):
    id, link = town.invite("李四")
    for bad, status in (("李四", 409), ("站长", 409), ("  ", 422), ("长" * 41, 422), ("a\u202eb", 422)):
        assert town.owner.post("/admin/users", json={"name": bad}).status_code == status, bad
    town.accept(link)
    assert town.owner.post(f"/admin/users/{id}", json={"name": "李思"}).status_code == 200
    assert town.owner.post(f"/admin/users/{id}", json={"name": "站长"}).status_code == 409
    assert town.owner.post("/admin/users/1", json={"name": "张三"}).status_code == 200 and "张三" in users(town.owner)
    assert [u["name"] for u in town.owner.post("/admin/users/find", json={"text": "李"}).json()["items"]] == ["李思"]
    assert town.owner.post("/admin/users/find", json={"text": "%"}).json()["items"] == []


def test_member_keeps_one_passkey(town):
    _, one, _ = town.member("李四")
    (key,) = one.get("/admin/account").json()["passkeys"]
    assert one.post("/admin/account/passkeys/remove", json={"id": key["id"]}).status_code == 409
    assert len(one.get("/admin/account").json()["passkeys"]) == 1


def test_last_owner_stays(town):
    id, one, _ = town.member("李四")
    assert town.owner.post("/admin/users/1/disable").status_code == 409
    town.owner.post(f"/admin/users/{id}/owner", json={"owner": True})
    assert one.post("/admin/users/1/owner", json={"owner": False}).status_code == 200
    assert town.owner.post(f"/admin/users/{id}/disable").status_code == 403  # 已经不是站长了
    assert town.owner.get("/admin/account").status_code == 200  # 还能登录，只是没有权限
    with town.site.session() as db, pytest.raises(Refuse, match="至少保留一名"):
        town.kit.plugins[1].users._keep_owner(db, id)


def together(*jobs):
    """同时开始，返回各自的结果。"""
    gate, out = threading.Barrier(len(jobs)), [None] * len(jobs)

    def go(n, job):
        gate.wait()
        out[n] = job()

    some = [threading.Thread(target=go, args=x) for x in enumerate(jobs)]
    [t.start() for t in some]
    [t.join(30) for t in some]
    return out


def status(job):
    def go():
        try:
            return job().status_code
        except Exception as e:  # SQLite 忙，或者数据库发现互相等：没有成，也不算放行
            return type(e).__name__
    return go


def test_one_invitation_one_person(crowd):
    town = crowd
    for n in range(4):
        id, link = town.invite(f"某人{n}")
        some = []
        for _ in range(3):
            browser, key = town.browser(), town.key()
            start = browser.post("/admin/invite/start", json={"key": link}).json()
            body = {"key": link, "id": start["id"], "credential": key.create(start["options"])}
            some.append(status(lambda b=browser, body=body: b.post("/admin/invite/finish", json=body)))
        got = together(*some)
        assert got.count(200) == 1, got
        assert len([r for r in rows(town, UserPasskey.user_id) if r[0] == id]) == 1


def test_two_owners_disable_each_other(crowd, monkeypatch):
    """看过以后、改之前故意慢一点：没有排队的话，两边都以为还剩一名。"""
    town = crowd
    look = People._whom

    def slowly(*args):
        got = look(*args)
        time.sleep(0.05)
        return got

    monkeypatch.setattr(People, "_whom", slowly)
    for n in range(4):
        id, one, _ = town.member(f"某人{n}")
        assert town.owner.post(f"/admin/users/{id}/owner", json={"owner": True}).status_code == 200
        got = together(status(lambda i=id: town.owner.post(f"/admin/users/{i}/disable")), status(lambda o=one: o.post("/admin/users/1/disable")))
        assert got.count(200) == 1, got
        with town.site.session() as db:
            assert len(town.site.who_can(db, "x")) == 1
        if got[0] != 200:  # 站长被停用了，从服务器恢复
            break


def test_links_need_an_able_sender(town):
    """发链接的人停用了，他发的邀请和重设链接都作废，重新启用也不会活过来。"""
    boss, one, key = town.member("李四")
    assert town.owner.post(f"/admin/users/{boss}/owner", json={"owner": True}).status_code == 200
    id, _, _ = town.member("王五")
    again = one.post(f"/admin/users/{id}/reset").json()["link"].split("#invite=")[1]
    other, link = town.invite("赵六", one)
    assert town.owner.post(f"/admin/users/{boss}/disable").status_code == 200
    for n in range(2):  # 每次换个来源，免得先被限次数
        assert [town.accept(k, browser=town.browser(f"203.0.113.{n}"))[2].status_code for k in (again, link)] == [401, 401]
        town.owner.post(f"/admin/users/{boss}/enable")
    # 没停用，只是不再是站长
    one = town.by_key(key)[0]
    link = one.post(f"/admin/users/{other}/invite").json()["link"].split("#invite=")[1]
    assert town.owner.post(f"/admin/users/{boss}/owner", json={"owner": False}).status_code == 200
    assert town.accept(link)[2].status_code == 401 and users(town.owner)["赵六"]["state"] == "waiting"
    # 站长重新发的能用，通知也给站长
    link = town.owner.post(f"/admin/users/{other}/invite").json()["link"].split("#invite=")[1]
    assert town.accept(link)[2].status_code == 200


def test_owners_hear_of_everyone_who_joins(town):
    boss, one, _ = town.member("李四")
    town.owner.post(f"/admin/users/{boss}/owner", json={"owner": True})
    town.accept(town.invite("王五", one)[1])
    town.kit.settle()
    assert any(to == [1, boss] and "王五 已接受邀请" in said for to, said in town.site.told)


@pytest.mark.parametrize("how", ["reset", "close"])
def test_nothing_added_after_signing_out(crowd, monkeypatch, how):
    """等着添加登录方式的时候被重设或退出了，就不能再添加。"""
    town = crowd
    id, one, _ = town.member("李四")
    other = town.browser()
    assert other.post("/admin/login", json={"key": town.link(id)}).status_code == 200
    key, turn, waiting = town.key(), People.turn, []
    start = one.post("/admin/account/passkeys/start").json()
    code = one.post("/admin/account/code/start").json()
    bodies = {"passkeys": {"id": start["id"], "credential": key.create(start["options"])},
              "code": {"step": code["id"], "code": totp.code_at(code["secret"], now_ms() // 30_000)}}

    def slowly(self, db):
        if waiting:
            do = waiting.pop()
            assert do().status_code == 200
        return turn(self, db)

    monkeypatch.setattr(People, "turn", slowly)
    out = (lambda: town.owner.post(f"/admin/users/{id}/reset")) if how == "reset" else (lambda: other.post("/admin/account/sessions/close-others"))
    for what, body in bodies.items():
        waiting[:] = [out] if what == "passkeys" else []
        assert one.post(f"/admin/account/{what}", json=body).status_code == 401, what
    assert town.by_key(key)[1].status_code == 401 and not rows(town, UserCode.id)


def test_no_code_added_after_signing_out(crowd, monkeypatch):
    town = crowd
    id, one, _ = town.member("李四")
    code, turn, waiting = one.post("/admin/account/code/start").json(), People.turn, [1]

    def slowly(self, db):
        if waiting:
            waiting.clear()
            assert town.owner.post(f"/admin/users/{id}/reset").status_code == 200
        return turn(self, db)

    monkeypatch.setattr(People, "turn", slowly)
    body = {"step": code["id"], "code": totp.code_at(code["secret"], now_ms() // 30_000)}
    assert one.post("/admin/account/code", json=body).status_code == 401 and not rows(town, UserCode.id)


@pytest.mark.parametrize("way", ["passkey", "link"])
def test_reset_takes_those_just_signing_in(crowd, monkeypatch, way):
    """正在登录的时候被重设：不论谁先谁后，最后都没有登录着的设备，也不会互相等。"""
    town, enter = crowd, Doors.enter

    def slowly(*args):
        got = enter(*args)
        time.sleep(0.15)
        return got

    monkeypatch.setattr(Doors, "enter", slowly)
    for n in range(4):
        id, _, key = town.member(f"某人{n}")
        browser, link = town.browser(), town.link(id)
        start = browser.post("/admin/login/passkey/start").json()
        body = {"id": start["id"], "credential": key.get(start["options"])}
        path, body = ("/admin/login/passkey", body) if way == "passkey" else ("/admin/login", {"key": link})

        def reset(i=id):
            time.sleep(0.05)
            return town.owner.post(f"/admin/users/{i}/reset")

        got = together(status(lambda b=browser, p=path, x=body: b.post(p, json=x)), status(reset))
        assert got[1] == 200 and got[0] in (200, 401, 403), got
        assert browser.get("/admin/account").status_code == 401
        assert not [r for r in rows(town, UserSession.user_id) if r[0] == id]


def test_reset_on_the_server_takes_the_links_they_sent(town):
    boss, one, _ = town.member("李四")
    town.owner.post(f"/admin/users/{boss}/owner", json={"owner": True})
    links = [town.invite("王五", one)[1], town.invite("赵六")[1]]
    assert run(town, "reset", user=boss) == 0
    assert [town.accept(k)[2].status_code for k in links] == [401, 200]


def test_reset_called_by_the_site_takes_a_passkey_being_added(crowd, monkeypatch):
    """站点自己写的命令直接调 reset：正好在添加的通行密钥也要清掉。"""
    town, save, saved = crowd, Doors.save_passkey, threading.Event()

    def slowly(*args):
        save(*args)
        saved.set()
        time.sleep(0.3)

    key, start = town.key(), town.owner.post("/admin/account/passkeys/start").json()
    body = {"id": start["id"], "credential": key.create(start["options"])}
    monkeypatch.setattr(Doors, "save_passkey", slowly)

    def reset():
        assert saved.wait(10)
        with town.site.session() as db:
            town.kit.service("login").reset(db, 1)
            db.commit()
        return 200

    assert together(status(lambda: town.owner.post("/admin/account/passkeys", json=body)), reset) == [201, 200]
    assert not rows(town, Passkey.id) and town.owner.get("/admin/account").status_code == 401


@pytest.mark.parametrize("way", ["passkey", "link"])
@pytest.mark.parametrize("how", ["disable", "owner"])
def test_first_user_changed_while_signing_in(crowd, monkeypatch, way, how):
    """最早的账号正在登录时被停用或取消站长：两边都做得完，不互相等。"""
    town, enter, move = crowd, Doors.enter, Doors.move
    if town.site.eng.dialect.name == "sqlite":
        pytest.skip("SQLite 一次只有一个能写，没有互相等")
    boss, one, _ = town.member("李四")
    town.owner.post(f"/admin/users/{boss}/owner", json={"owner": True})
    key, start = town.key(), town.owner.post("/admin/account/passkeys/start").json()
    assert town.owner.post("/admin/account/passkeys", json={"id": start["id"], "credential": key.create(start["options"])}).status_code == 201
    browser, link = town.browser(), town.link()

    def enter_slowly(*args):
        time.sleep(0.3)
        return enter(*args)

    def move_slowly(self, db, who):
        db.flush()
        time.sleep(0.4)
        return move(self, db, who)

    monkeypatch.setattr(Doors, "enter", enter_slowly)
    monkeypatch.setattr(Doors, "move", move_slowly)
    sign_in = (lambda: town.by_key(key, browser)[1]) if way == "passkey" else (lambda: browser.post("/admin/login", json={"key": link}))
    got = together(status(sign_in), status(lambda: one.post(f"/admin/users/1/{how}", json={"owner": False} if how == "owner" else None)))
    assert got[1] == 200 and got[0] in (200, 401, 403), got
    assert not rows(town, LoginSession.id) and not rows(town, Passkey.id)
    if how == "disable":
        assert browser.get("/admin/account").status_code == 401


@pytest.mark.parametrize("way", ["passkey", "link"])
def test_first_user_signing_in_while_access_names_another_owner(crowd, monkeypatch, way):
    """权限插件第一次指定站长，指定的是别人，最早的账号正好在登录：两边都做得完，不互相等。"""
    town, enter, move = crowd, Doors.enter, Doors.move
    if town.site.eng.dialect.name == "sqlite":
        pytest.skip("SQLite 一次只有一个能写，没有互相等")
    boss, _, _ = town.member("李四")
    key, start = town.key(), town.owner.post("/admin/account/passkeys/start").json()
    assert town.owner.post("/admin/account/passkeys", json={"id": start["id"], "credential": key.create(start["options"])}).status_code == 201
    browser, link = town.browser(), town.link()

    class Access:
        def roles(self, db):
            return [SimpleNamespace(id=1, owner=True)]

        def in_role(self, db, role):
            return [boss]

        def grants(self, db, id):
            return SimpleNamespace(owner=id == boss)

        def can(self, grants, perm):
            return grants.owner

    def enter_slowly(*args):
        time.sleep(0.3)
        return enter(*args)

    def move_slowly(*args):
        time.sleep(0.4)
        return move(*args)

    monkeypatch.setattr(People, "access", Access())
    monkeypatch.setattr(Doors, "enter", enter_slowly)
    monkeypatch.setattr(Doors, "move", move_slowly)

    def named():
        with town.site.session() as db:
            town.kit.plugins[1].changed(db, [boss])
            db.commit()
        return SimpleNamespace(status_code=200)

    sign_in = (lambda: town.by_key(key, browser)[1]) if way == "passkey" else (lambda: browser.post("/admin/login", json={"key": link}))
    got = together(status(sign_in), status(named))
    assert got[1] == 200 and got[0] in (200, 401), got
    assert not rows(town, LoginSession.id) and not rows(town, Passkey.id)
    assert not [r for r in rows(town, User.owner, User.old) if r[0] or r[1]]


def test_site_that_lets_everyone_do_everything(tmp_path):
    """单人站点的 can 常常固定返回“有”。加人时要拦下来，已经有了几个人的只让站长登录。"""
    class Loose(Many):
        def can(self, user, perm):
            return True

    town = Town(tmp_path, site=Loose)
    got = town.owner.post("/admin/users", json={"name": "李四"})
    assert got.status_code == 409 and "尚未支持多个用户" in got.text and len(users(town.owner)) == 1
    town.site.__class__ = Many
    id, one, key = town.member("李四")
    town.site.__class__ = Loose
    town.kit.stop()
    town.kit.start()
    assert one.get("/admin/account").status_code == 401 and town.by_key(key)[1].status_code == 403
    assert town.owner.get("/admin/account").status_code == 200
    with town.site.session() as db:
        assert town.kit.plugins[1].checks(db)
    town.close()


def test_site_without_people_stays_single(admin, kit):
    """只有一个人的站点：页面上没有用户管理，加不了人，也不多出命令。"""
    assert admin.get("/admin/account").json()["users"] is False
    assert admin.post("/admin/users", json={"name": "李四"}).status_code == 409
    assert kit.plugins[1].commands == ()


def test_any_table_failing_refuses(town):
    """读不到就让请求失败，不会换成别人，也不会变成有权限。"""
    _, one, _ = town.member("李四")
    for table in ("login_user_sessions", "login_users"):
        def fail(conn, cursor, statement, *_, table=table):
            if table in statement and statement.startswith("SELECT"):
                raise RuntimeError("断了")

        event.listen(town.site.eng, "before_cursor_execute", fail)
        with pytest.raises(RuntimeError):
            one.get("/admin/account")
        event.remove(town.site.eng, "before_cursor_execute", fail)
    assert one.get("/admin/account").status_code == 200


def test_commands(town, capsys):
    id, one, key = town.member("李四")
    with town.site.session() as db:
        for bad in (town.site.login.new_link, town.site.login.reset):  # 有几个人时不写编号，不猜也不全清
            with pytest.raises(Refuse, match="写明用户编号"):
                bad(db)
    assert run(town, "link", user=None) == 1 and run(town, "link", user=99) == 1
    assert run(town, "link", user=id) == 0
    link = capsys.readouterr().out.strip().splitlines()[-1].split("#login=")[1]
    other = town.browser()
    assert other.post("/admin/login", json={"key": link}).json() == {"ok": True} and other.get("/admin/account").json()["id"] == id
    assert run(town, "reset", user=id) == 0 and one.get("/admin/account").status_code == 401
    assert town.owner.get("/admin/account").status_code == 200
    assert run(town, "owner", user=id) == 0 and run(town, "users") == 0
    assert "李四\t已启用，站长" in capsys.readouterr().out
    assert run(town, "restored") == 0 and town.owner.get("/admin/account").status_code == 401
    town.owner.post("/admin/login", json={"key": town.link()})
    assert town.invite("王五")[0] == 1003


def test_commands_in_the_log(town, monkeypatch):
    """服务器命令记的用户，中文和以前一样，英文跟着存。"""
    said = []
    monkeypatch.setattr(type(town.site), "audit", lambda self, db, user, action, target="", detail="", request=None: said.append((action, str(target), i18n.local(target, "en"))))
    id, _, _ = town.member("李四")
    said.clear()
    for name in ("link", "reset", "owner"):
        assert run(town, name, user=id) == 0
    assert said == [(x, f"用户 {id}", f"User {id}") for x in ("login.link", "user.reset", "user.owner")]


def test_first_user_leaves_the_old_tables(town):
    """最早那个账号不再是站长，登录数据就搬走：旧版不认降级，换回去他会又成了站长。"""
    key = town.key()
    start = town.owner.post("/admin/account/passkeys/start").json()
    town.owner.post("/admin/account/passkeys", json={"id": start["id"], "credential": key.create(start["options"])})
    secret = turn_on_code(town.owner)
    id, one, _ = town.member("李四")
    town.owner.post(f"/admin/users/{id}/owner", json={"owner": True})
    assert rows(town, Passkey.id) and rows(town, LoginSession.id)
    assert one.post("/admin/users/1/owner", json={"owner": False}).status_code == 200
    for table in ("login_passkey", "login_session", "login_authenticator", "login_ticket"):
        with town.site.session() as db:
            assert db.scalar(text(f"SELECT count(*) FROM {table}")) == 0, table
    # 他自己照常登录
    assert town.owner.get("/admin/account").json()["code"] is True and town.by_key(key)[1].status_code == 200
    assert town.owner.post("/admin/verify", json={"code": totp.code_at(secret, now_ms() // 30_000)}).status_code == 200
    # 换回旧版时写进老表的，再升级后不算数，启动时清掉
    with town.site.session() as db:
        db.add(LoginSession(hash="0" * 64, device="x", until=now_ms() + 10**9))
        db.commit()
    town.kit.stop()
    town.kit.start()
    assert not rows(town, LoginSession.id)


def test_pages_of_users(town):
    with town.site.session() as db:
        db.add_all(User(id=n, name=f"用户{n}", state="on", handle=f"h{n}") for n in range(2, 60))
        db.commit()
        assert [p.id for p in town.site.everyone(db, "用户", 10, 3)] == [12, 13, 14]
        assert db.scalar(select(func.count()).select_from(User)) == 59
    first = town.owner.get("/admin/users").json()
    rest = town.owner.get("/admin/users?skip=50").json()
    assert (len(first["items"]), first["more"], len(rest["items"]), rest["more"]) == (50, True, 9, False)


def test_plain_site_is_the_old_one():
    assert Site.capabilities == frozenset()


def test_in_english(town):
    """报错、设备名称和没改过的默认名称都能换成英文，库里存的还是中文。"""
    town.site.languages = ("zh-CN", "en")
    town.site.stored.pop("login_owner", None)
    town.site.languages_of = lambda db, ids: dict.fromkeys(ids, "en")
    en, agent = {"accept-language": "en"}, {"user-agent": "Mozilla/5.0 (Linux; Android 16) MicroMessenger/8"}
    assert town.browser().post("/admin/login", json={"key": "x"}, headers=en).json()["detail"] == "This link no longer works. Generate a new one"
    bad = town.browser().post("/admin/login/passkey", json={"id": "x", "credential": {}}, headers=en)
    assert bad.status_code == 401 and not any("\u4e00" <= c <= "\u9fff" for c in bad.json()["detail"])
    mine = town.browser()
    mine.headers.update(agent)
    mine.post("/admin/login", json={"key": town.link()})
    seen = {lang: mine.get("/admin/account", headers={"accept-language": lang}).json() for lang in ("zh-CN", "en")}
    assert [(s["name"], s["sessions"][0]["device"]) for s in seen.values()] == [("站长", "Android 设备，微信"), ("Owner", "Android device, WeChat")]
    for name in ("站长", "owner"):
        assert mine.post("/admin/users", json={"name": name}, headers=en).json()["detail"] == "There is already a user with this name"
    assert len(mine.post("/admin/users/find", json={"text": "own"}).json()["items"]) == 1
    assert town.site.told[-1][1].startswith("Android device, WeChat, signed in with: link. If this wasn't you")
