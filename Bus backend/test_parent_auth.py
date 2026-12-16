"""اختبارات دخول ولي الأمر بالبريد وكلمة المرور (بدون Supabase حقيقي)."""
import os
import sys
from datetime import datetime, timedelta, timezone

os.environ.update(SUPABASE_URL="http://fake", SUPABASE_SERVICE_KEY="fake",
                  DEVICE_API_KEY="device-key", FLASK_SECRET_KEY="test-secret", OSRM_URL="")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import pytest  # noqa: E402
from werkzeug.security import generate_password_hash  # noqa: E402

import extensions  # noqa: E402
import parents  # noqa: E402
import push  # noqa: E402
from app import create_app  # noqa: E402
from auth import hash_session_token  # noqa: E402
from config import Config  # noqa: E402
from test_api import PARENT_PASSWORD, FakeSupabase, parent_headers  # noqa: E402

EMAIL = "parent@example.com"


@pytest.fixture()
def env():
    parents._failures.clear()
    fake = FakeSupabase()
    fake.store["students"].append({"student_id": 8, "name": "ليلى", "fingerprint_id": 13, "bus_id": 1,
                                   "parent_id": 1, "current_state": "at_home", "state_updated_at": None})
    fake.store["students"].append({"student_id": 9, "name": "طالب آخر", "fingerprint_id": 14, "bus_id": 1,
                                   "parent_id": 2, "current_state": "at_home", "state_updated_at": None})
    fake.store["parents"].append({"parent_id": 2, "email": "other@example.com", "name": "ولي أمر آخر",
                                  "password_hash": generate_password_hash("other-password-2")})
    extensions._client = fake
    app = create_app(Config)
    return app, app.test_client(), fake


def login(client, email=EMAIL, password=PARENT_PASSWORD):
    return client.post("/api/parents/login", json={"email": email, "password": password})


def test_login_success_returns_session_and_stores_only_a_hash(env):
    _, client, fake = env
    r = login(client, "  Parent@Example.com ")  # الحروف الكبيرة والمسافات لا تهم
    body = r.get_json()
    assert r.status_code == 200 and body["parent"] == {"name": "أم سالم", "email": EMAIL}
    assert "password" not in str(body)
    stored = fake.store["parent_sessions"]
    assert len(stored) == 1 and stored[0]["token_hash"] == hash_session_token(body["token"])
    assert body["token"] not in str(stored)


@pytest.mark.parametrize("email,password", [
    (EMAIL, "wrong-password"), ("nobody@example.com", PARENT_PASSWORD)])
def test_wrong_credentials_get_the_same_error(env, email, password):
    _, client, fake = env
    r = login(client, email, password)
    assert r.status_code == 401 and r.get_json()["error"] == "invalid_credentials"
    assert fake.store["parent_sessions"] == []


def test_login_requires_both_fields(env):
    _, client, _ = env
    assert client.post("/api/parents/login", json={"email": EMAIL}).status_code == 400
    assert client.post("/api/parents/login", json={"password": "x"}).status_code == 400


def test_too_many_failures_lock_the_email_temporarily(env):
    _, client, _ = env
    for _ in range(Config.LOGIN_MAX_FAILURES):
        assert login(client, password="bad").status_code == 401
    assert login(client).status_code == 429          # حتى كلمة المرور الصحيحة مرفوضة أثناء القفل
    assert login(client, "other@example.com", "other-password-2").status_code == 200  # بريد آخر غير متأثر


def test_successful_login_resets_failure_count(env):
    _, client, _ = env
    for _ in range(Config.LOGIN_MAX_FAILURES - 1):
        login(client, password="bad")
    assert login(client).status_code == 200
    for _ in range(Config.LOGIN_MAX_FAILURES - 1):
        login(client, password="bad")
    assert login(client).status_code == 200


def test_session_is_required_and_old_style_token_header_is_not_accepted(env):
    _, client, _ = env
    assert client.get("/api/parents/me").status_code == 401
    assert client.get("/api/parents/status", headers={"X-Parent-Token": "anything"}).status_code == 401
    assert client.get("/api/parents/me", headers={"Authorization": "Basic abc"}).status_code == 401


def test_expired_session_is_rejected(env):
    _, client, fake = env
    headers = parent_headers(client)
    fake.store["parent_sessions"][0]["expires_at"] = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
    r = client.get("/api/parents/me", headers=headers)
    assert r.status_code == 401 and r.get_json()["error"] == "invalid_session"


def test_logout_ends_only_this_session(env):
    _, client, fake = env
    a, b = parent_headers(client), parent_headers(client)
    assert client.post("/api/parents/logout", headers=a).status_code == 200
    assert client.get("/api/parents/me", headers=a).status_code == 401
    assert client.get("/api/parents/me", headers=b).status_code == 200


def test_me_lists_only_own_children(env):
    _, client, _ = env
    body = client.get("/api/parents/me", headers=parent_headers(client)).get_json()
    assert [c["name"] for c in body["children"]] == ["سالم", "ليلى"]
    assert "password" not in str(body)


def test_parent_can_pick_child_but_not_someone_elses(env):
    _, client, _ = env
    h = parent_headers(client)
    assert client.get("/api/parents/status", headers=h).get_json()["student"]["name"] == "سالم"  # الافتراضي
    assert client.get("/api/parents/status?student_id=8", headers=h).get_json()["student"]["name"] == "ليلى"
    assert client.get("/api/parents/status?student_id=9", headers=h).status_code == 404   # ابن ولي أمر آخر
    assert client.get("/api/parents/status?student_id=abc", headers=h).status_code == 400
    assert client.get("/api/parents/notifications?student_id=9", headers=h).status_code == 404
    day = (datetime.now(timezone.utc) + timedelta(days=2)).date().isoformat()
    assert client.post("/api/parents/absence-requests?student_id=9", headers=h,
                       json={"type": "absent", "start_date": day}).status_code == 404


def test_absence_request_goes_to_the_selected_child(env):
    _, client, fake = env
    h = parent_headers(client)
    day = (datetime.now(timezone.utc) + timedelta(days=2)).date().isoformat()
    r = client.post("/api/parents/absence-requests?student_id=8", headers=h,
                    json={"type": "absent", "start_date": day})
    assert r.status_code == 201 and fake.store["absence_requests"][0]["student_id"] == 8


def test_account_without_students_gets_a_clear_message(env):
    _, client, fake = env
    fake.store["students"] = [s for s in fake.store["students"] if s["parent_id"] != 1]
    h = parent_headers(client)
    assert client.get("/api/parents/me", headers=h).get_json()["children"] == []
    r = client.get("/api/parents/status", headers=h)
    assert r.status_code == 404 and r.get_json()["error"] == "no_students"


def test_change_password(env):
    _, client, fake = env
    keep, other_device = parent_headers(client), parent_headers(client)
    url = "/api/parents/change-password"
    assert client.post(url, headers=keep, json={"current_password": "nope", "new_password": "brand-new-pass"}).status_code == 400
    assert client.post(url, headers=keep, json={"current_password": PARENT_PASSWORD, "new_password": "short"}).status_code == 400
    assert client.post(url, headers=keep, json={"current_password": PARENT_PASSWORD, "new_password": "brand-new-pass"}).status_code == 200
    assert client.get("/api/parents/me", headers=keep).status_code == 200            # هذا الجهاز يبقى مسجّلًا
    assert client.get("/api/parents/me", headers=other_device).status_code == 401    # الأجهزة الأخرى تخرج
    assert login(client, password=PARENT_PASSWORD).status_code == 401
    assert login(client, password="brand-new-pass").status_code == 200
    assert "brand-new-pass" not in str(fake.store["parents"])


def test_push_goes_to_subscriptions_of_all_siblings_only(env, monkeypatch):
    app, _, fake = env
    fake.store["push_subscriptions"] = [
        {"subscription_id": 1, "audience": "parent", "student_id": 7, "endpoint": "https://p/1", "p256dh": "a", "auth": "b"},
        {"subscription_id": 2, "audience": "parent", "student_id": 8, "endpoint": "https://p/2", "p256dh": "a", "auth": "b"},
        {"subscription_id": 3, "audience": "parent", "student_id": 9, "endpoint": "https://p/3", "p256dh": "a", "auth": "b"},
    ]
    sent = []
    monkeypatch.setattr(push, "webpush", lambda **kw: sent.append(kw["subscription_info"]["endpoint"]))
    app.config.update(VAPID_PRIVATE_KEY="k")
    push._send(app, {"audience": "parent", "student_id": 8, "message": "صعد ليلى"})
    assert sorted(sent) == ["https://p/1", "https://p/2"]
