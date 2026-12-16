"""اختبارات صفحات الإدارة لحسابات أولياء الأمور وربط الطلاب بها."""
import os
import sys

os.environ.update(SUPABASE_URL="http://fake", SUPABASE_SERVICE_KEY="fake",
                  DEVICE_API_KEY="device-key", FLASK_SECRET_KEY="test-secret", OSRM_URL="")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import pytest  # noqa: E402
from werkzeug.security import check_password_hash  # noqa: E402

import extensions  # noqa: E402
import parents  # noqa: E402
from app import create_app  # noqa: E402
from config import Config  # noqa: E402
from test_api import PARENT_PASSWORD, FakeSupabase  # noqa: E402

CSRF = "csrf-for-tests"


@pytest.fixture()
def env():
    parents._failures.clear()
    fake = FakeSupabase()
    fake.store["students"][0].update(parent_phone="0500000000", status="active", created_at="2026-11-01T00:00:00+00:00")
    extensions._client = fake
    client = create_app(Config).test_client()
    with client.session_transaction() as s:
        s["user_id"], s["username"], s["_csrf_token"] = 1, "admin", CSRF
    return client, fake


def post(client, url, **form):
    return client.post(url, data={"csrf_token": CSRF, **form})


def test_admin_pages_need_login(env):
    _, fake = env
    anonymous = create_app(Config).test_client()
    assert anonymous.get("/parents").status_code == 302


def test_admin_creates_parent_and_the_parent_can_log_in(env):
    client, fake = env
    r = post(client, "/parents/new", name="أبو خالد", email=" Khaled@Example.com ", password="Passw0rd-xyz")
    assert r.status_code == 302 and r.headers["Location"] == "/parents"
    row = [p for p in fake.store["parents"] if p["email"] == "khaled@example.com"][0]
    assert check_password_hash(row["password_hash"], "Passw0rd-xyz") and "Passw0rd-xyz" not in str(row)
    login = client.post("/api/parents/login", json={"email": "khaled@example.com", "password": "Passw0rd-xyz"})
    assert login.status_code == 200


@pytest.mark.parametrize("form,fragment", [
    ({"name": "أ", "email": "not-an-email", "password": "Passw0rd-xyz"}, "البريد الإلكتروني غير صالح"),
    ({"name": "أ", "email": "new@example.com", "password": "short"}, "كلمة المرور يجب"),
    ({"name": "أ", "email": "new@example.com", "password": ""}, "كلمة المرور مطلوبة"),
    ({"name": "أ", "email": "parent@example.com", "password": "Passw0rd-xyz"}, "مستخدم لحساب آخر"),
])
def test_parent_form_validation(env, form, fragment):
    client, fake = env
    before = len(fake.store["parents"])
    r = post(client, "/parents/new", **form)
    assert r.status_code == 200 and fragment in r.get_data(as_text=True)
    assert len(fake.store["parents"]) == before


def test_editing_without_password_keeps_it_and_new_password_logs_parent_out(env):
    client, fake = env
    token = client.post("/api/parents/login", json={"email": "parent@example.com", "password": PARENT_PASSWORD}).get_json()["token"]
    old_hash = fake.store["parents"][0]["password_hash"]
    assert post(client, "/parents/1/edit", name="اسم جديد", email="parent@example.com", password="").status_code == 302
    assert fake.store["parents"][0]["name"] == "اسم جديد" and fake.store["parents"][0]["password_hash"] == old_hash
    assert len(fake.store["parent_sessions"]) == 1
    post(client, "/parents/1/edit", name="اسم جديد", email="parent@example.com", password="Another-pass-9")
    assert fake.store["parent_sessions"] == []
    assert client.get("/api/parents/me", headers={"Authorization": "Bearer " + token}).status_code == 401


def test_student_can_be_linked_to_a_parent_account(env):
    client, fake = env
    r = post(client, "/students/7/edit", name="سالم", fingerprint_id="12", parent_phone="0500000000",
             bus_id="1", status="active", parent_id="1")
    assert r.status_code == 302 and fake.store["students"][0]["parent_id"] == 1
    assert "parent@example.com" in client.get("/students/7").get_data(as_text=True)
    assert "parent@example.com" in client.get("/students").get_data(as_text=True)
    bad = post(client, "/students/7/edit", name="سالم", fingerprint_id="12", parent_phone="0500000000",
               bus_id="1", status="active", parent_id="999")
    assert bad.status_code == 200 and "غير موجود" in bad.get_data(as_text=True)
    unlink = post(client, "/students/7/edit", name="سالم", fingerprint_id="12", parent_phone="0500000000",
                  bus_id="1", status="active", parent_id="")
    assert unlink.status_code == 302 and fake.store["students"][0]["parent_id"] is None


def test_deleting_parent_unlinks_students_and_ends_sessions(env):
    client, fake = env
    client.post("/api/parents/login", json={"email": "parent@example.com", "password": PARENT_PASSWORD})
    assert post(client, "/parents/1/delete").status_code == 302
    assert fake.store["parents"] == [] and fake.store["parent_sessions"] == []
    assert fake.store["students"][0]["parent_id"] is None


def test_parent_pages_render(env):
    client, _ = env
    for url in ("/parents", "/parents/new", "/parents/1/edit", "/students/new"):
        assert client.get(url).status_code == 200, url
