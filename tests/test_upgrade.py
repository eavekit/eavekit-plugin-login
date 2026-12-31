"""从 0.2.x 升级：老设备、通行密钥、动态验证码照常用，老的四张表一个字也不动。"""
from conftest import ADMIN, OURS, Site
from eavekit import Kit
from fastapi import FastAPI
from fastapi.testclient import TestClient
from safe import Safe
from sqlalchemy import select, text
from sunlatch import totp
from test_login import Key, _cose
from webauthn.helpers import bytes_to_base64url

from eavekit_login import Login
from eavekit_login.store import Base, User, digest, now_ms

OLD = ("login_ticket", "login_session", "login_passkey", "login_authenticator")


def test_from_the_single_user_version(tmp_path):
    site, key = Site(tmp_path), Key()
    secret = totp.new_secret()
    Base.metadata.create_all(site.eng, [Base.metadata.tables[t] for t in OLD])
    with site.eng.begin() as db:
        now = now_ms()
        db.execute(text("INSERT INTO login_session (id, hash, device, created, seen, verified, way, until) VALUES ('s1', :h, 'iPhone', :n, :n, :n, 'passkey', :u)"),
                   {"h": digest("old-cookie"), "n": now, "u": now + 10**9})
        db.execute(text("INSERT INTO login_passkey (id, public_key, count, name, created, used) VALUES (:i, :k, 0, '手机', :n, :n)"),
                   {"i": bytes_to_base64url(key.id), "k": bytes_to_base64url(_cose(key)), "n": now})
        db.execute(text("INSERT INTO login_authenticator (id, sealed, step, created) VALUES (1, :s, 1, :n)"), {"s": f"login.code|{secret[::-1]}", "n": now})
    before = kept(site)
    kit = site.kit = Kit(site, [Safe(), Login()], replace=OURS)
    kit.prepare()
    kit.prepare()
    kit.check()
    kit.start()
    assert kept(site) == before
    app = FastAPI()
    app.include_router(kit.router())
    phone = TestClient(app, base_url=ADMIN, headers={"origin": ADMIN})
    phone.cookies.set("__Host-login", "old-cookie")
    me = phone.get("/admin/account").json()
    assert (me["id"], me["name"], me["code"], me["passkeys"][0]["name"], me["sessions"][0]["id"]) == (1, "站长", True, "手机", "s1")
    assert phone.post("/admin/verify", json={"code": totp.code_at(secret, now_ms() // 30_000)}).status_code == 200
    other = TestClient(app, base_url=ADMIN, headers={"origin": ADMIN})
    start = other.post("/admin/login/passkey/start").json()
    assert other.post("/admin/login/passkey", json={"id": start["id"], "credential": key.get(start["options"])}).status_code == 200
    with site.session() as db:
        assert [(u.id, u.owner, u.old, u.state) for u in db.scalars(select(User))] == [(1, True, True, "on")]
        link = kit.service("login").new_link(db)  # 站点原来的命令，不写编号照旧
        db.commit()
    assert TestClient(app, base_url=ADMIN, headers={"origin": ADMIN}).post("/admin/login", json={"key": link.split("=")[1]}).json()["step"]
    kit.stop()
    site.eng.dispose()


def kept(site):
    with site.eng.connect() as db:
        return [db.execute(text(f"SELECT * FROM {t}")).all() for t in OLD]
