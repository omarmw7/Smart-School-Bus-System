"""تسجيل البصمات من لوحة الإدارة: واجهة الجهاز، شاشات الإدارة، وعميل الرازبري."""
import os
import sys
from datetime import datetime, timedelta, timezone

os.environ.update(SUPABASE_URL="http://fake", SUPABASE_SERVICE_KEY="fake",
                  DEVICE_API_KEY="device-key", FLASK_SECRET_KEY="test-secret", OSRM_URL="")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import pytest  # noqa: E402

import enrollment  # noqa: E402
import extensions  # noqa: E402
import parents  # noqa: E402
import pi_client  # noqa: E402
from app import create_app  # noqa: E402
from config import Config  # noqa: E402
from test_api import DEVICE, FakeSupabase  # noqa: E402

CSRF = "csrf-for-tests"
ENROLL = "/students/7/fingerprint/enroll"


@pytest.fixture()
def env():
    parents._failures.clear()
    fake = FakeSupabase()
    fake.store["students"][0].update(parent_phone="0500000000", status="active", created_at="2026-11-01T00:00:00+00:00")
    fake.store["buses"].append({"bus_id": 2, "driver_name": "خالد", "trip_status": "idle", "current_lat": None,
                                "current_lng": None, "current_speed": 0, "last_updated": None})
    extensions._client = fake
    client = create_app(Config).test_client()
    with client.session_transaction() as s:
        s["user_id"], s["username"], s["_csrf_token"] = 1, "admin", CSRF
    return client, fake


def post(client, url, **form):
    return client.post(url, data={"csrf_token": CSRF, **form})


def claim(client, bus_id=1):
    return client.post("/api/enrollment/claim", headers=DEVICE, json={"bus_id": bus_id}).get_json()["request"]


def report(client, request_id, state, message="", bus_id=1):
    return client.post(f"/api/enrollment/{request_id}/report", headers=DEVICE,
                       json={"bus_id": bus_id, "state": state, "message": message})


def status(client):
    return client.get("/students/7/fingerprint").get_json()


def age(fake, seconds, field="created_at"):
    fake.store["fingerprint_enrollments"][0][field] = (datetime.now(timezone.utc) - timedelta(seconds=seconds)).isoformat()


# ---------- واجهة جهاز الحافلة ----------
def test_device_endpoints_need_the_device_key(env):
    client, _ = env
    assert client.post("/api/enrollment/claim", json={"bus_id": 1}).status_code == 401
    assert client.post("/api/enrollment/1/report", json={"bus_id": 1, "state": "done"}).status_code == 401


def test_claim_returns_nothing_when_no_request(env):
    client, _ = env
    assert claim(client) is None


def test_full_successful_enrollment(env):
    client, fake = env
    r = post(client, ENROLL)
    assert r.status_code == 200 and r.get_json()["latest"]["status"] == "pending"
    assert status(client)["latest"]["status"] == "pending" and status(client)["enrolled"] is False

    job = claim(client)
    assert job["student_id"] == 7 and job["student_name"] == "سالم" and job["fingerprint_id"] == 12
    assert status(client)["latest"]["status"] == "in_progress"
    assert claim(client) is None  # لا يُستلم مرتين

    assert report(client, job["request_id"], "progress", "ضع الإصبع").get_json() == {"ok": True, "cancelled": False}
    assert status(client)["latest"]["message"] == "ضع الإصبع"
    assert report(client, job["request_id"], "done", "تم").status_code == 200
    body = status(client)
    assert body["latest"]["status"] == "done" and body["enrolled"] is True and body["slot_changed"] is False


def test_failed_enrollment_shows_the_reason(env):
    client, _ = env
    post(client, ENROLL)
    job = claim(client)
    report(client, job["request_id"], "failed", "البصمتان مختلفتان.")
    body = status(client)
    assert body["latest"]["status"] == "failed" and body["latest"]["message"] == "البصمتان مختلفتان."
    assert body["enrolled"] is False


def test_request_goes_only_to_the_students_bus(env):
    client, fake = env
    post(client, ENROLL)
    assert claim(client, bus_id=2) is None
    assert claim(client, bus_id=1) is not None
    job = fake.store["fingerprint_enrollments"][0]
    assert report(client, job["request_id"], "done", bus_id=2).status_code == 404  # حافلة أخرى لا تقرّر عنها


def test_report_validation_and_closed_requests(env):
    client, _ = env
    post(client, ENROLL)
    job = claim(client)
    assert report(client, job["request_id"], "weird").status_code == 400
    assert report(client, 999, "done").status_code == 404
    report(client, job["request_id"], "done")
    assert report(client, job["request_id"], "progress").status_code == 409  # انتهى
    assert status(client)["latest"]["status"] == "done"                       # ولم يتغيّر


def test_long_device_message_is_truncated(env):
    client, _ = env
    post(client, ENROLL)
    job = claim(client)
    report(client, job["request_id"], "failed", "ب" * 500)
    assert len(status(client)["latest"]["message"]) == 200


def test_cancel_before_pickup_means_device_never_gets_it(env):
    client, _ = env
    post(client, ENROLL)
    assert post(client, "/students/7/fingerprint/cancel").get_json()["ok"] is True
    assert status(client)["latest"]["status"] == "cancelled"
    assert claim(client) is None


def test_cancel_while_device_is_working_tells_the_device_to_stop(env):
    client, _ = env
    post(client, ENROLL)
    job = claim(client)
    post(client, "/students/7/fingerprint/cancel")
    assert report(client, job["request_id"], "progress", "x").get_json() == {"ok": True, "cancelled": True}
    assert report(client, job["request_id"], "done", "x").get_json()["cancelled"] is True
    assert status(client)["latest"]["status"] == "cancelled"  # "done" المتأخر لا يغيّر الإلغاء


def test_only_one_active_request_per_bus(env):
    client, fake = env
    assert post(client, ENROLL).status_code == 200
    second = post(client, ENROLL)
    assert second.status_code == 409 and "جارية" in second.get_json()["message"]
    assert len(fake.store["fingerprint_enrollments"]) == 1
    post(client, "/students/7/fingerprint/cancel")
    assert post(client, ENROLL).status_code == 200


def test_unanswered_request_expires_and_frees_the_bus(env):
    client, fake = env
    post(client, ENROLL)
    age(fake, Config.ENROLL_PICKUP_SECONDS + 5)
    latest = status(client)["latest"]
    assert latest["status"] == "failed" and latest["message"] == enrollment.MSG_PICKUP_TIMEOUT
    assert claim(client) is None
    assert post(client, ENROLL).status_code == 200


def test_stalled_enrollment_expires_and_late_report_is_refused(env):
    client, fake = env
    post(client, ENROLL)
    job = claim(client)
    age(fake, Config.ENROLL_RUN_SECONDS + 5, "updated_at")
    assert status(client)["latest"]["message"] == enrollment.MSG_RUN_TIMEOUT
    assert report(client, job["request_id"], "done").status_code == 409
    assert status(client)["enrolled"] is False


def test_fresh_in_progress_request_does_not_expire(env):
    client, fake = env
    post(client, ENROLL)
    claim(client)
    age(fake, Config.ENROLL_PICKUP_SECONDS + 60)  # عمر الإنشاء كبير لكن آخر تحديث حديث
    assert status(client)["latest"]["status"] == "in_progress"


def test_changing_the_slot_after_enrollment_marks_it_as_not_enrolled(env):
    client, fake = env
    post(client, ENROLL)
    report(client, claim(client)["request_id"], "done", "تم")
    assert status(client)["enrolled"] is True
    fake.store["students"][0]["fingerprint_id"] = 13
    body = status(client)
    assert body["enrolled"] is False and body["slot_changed"] is True
    # إعادة التسجيل تستخدم الرقم الجديد
    post(client, ENROLL)
    assert claim(client)["fingerprint_id"] == 13


# ---------- شاشات الإدارة ----------
def test_fingerprint_endpoints_need_admin_login_and_csrf(env):
    _, _ = env
    anonymous = create_app(Config).test_client()
    assert anonymous.get("/students/7/fingerprint").status_code == 302
    assert anonymous.post(ENROLL, data={"csrf_token": "x"}).status_code in (302, 400)
    client, fake = env
    assert client.post(ENROLL, data={"csrf_token": "wrong"}).status_code == 400
    assert client.post(ENROLL).status_code == 400
    assert fake.store.get("fingerprint_enrollments", []) == []


def test_unknown_student_is_404(env):
    client, _ = env
    assert client.get("/students/999/fingerprint").status_code == 404
    assert post(client, "/students/999/fingerprint/enroll").status_code == 404


def test_student_page_has_enrollment_panel_and_list_shows_badge(env):
    client, _ = env
    page = client.get("/students/7").get_data(as_text=True)
    assert 'id="fp-start"' in page and "تسجيل البصمة" in page and "غير مسجّلة" in page
    assert "مسجّلة</span>" not in client.get("/students").get_data(as_text=True)
    post(client, ENROLL)
    report(client, claim(client)["request_id"], "done", "تم")
    assert "مسجّلة</span>" in client.get("/students").get_data(as_text=True)
    assert "إعادة تسجيل البصمة" in client.get("/students/7").get_data(as_text=True)


def test_new_student_form_suggests_free_slot_and_redirects_to_enroll(env):
    client, fake = env
    assert 'name="fingerprint_id" min="0" value="1"' in client.get("/students/new").get_data(as_text=True)
    r = post(client, "/students/new", name="ليلى", fingerprint_id="1", parent_phone="0501111111",
             bus_id="1", status="active", parent_id="")
    assert r.status_code == 302 and r.headers["Location"] == "/students/8"
    assert "سجّل بصمته" in client.get("/students/8").get_data(as_text=True)
    assert 'name="fingerprint_id" min="0" value="2"' in client.get("/students/new").get_data(as_text=True)


def test_editing_the_slot_warns_to_enroll_again(env):
    client, _ = env
    r = post(client, "/students/7/edit", name="سالم", fingerprint_id="13", parent_phone="0500000000",
             bus_id="1", status="active", parent_id="1")
    assert r.status_code == 302
    assert "سجّل بصمة الطالب من جديد" in client.get("/students/7").get_data(as_text=True)


def test_editing_without_changing_the_slot_has_no_warning(env):
    client, _ = env
    post(client, "/students/7/edit", name="سالم", fingerprint_id="12", parent_phone="0500000000",
         bus_id="1", status="active", parent_id="1")
    assert "تغيّر رقم البصمة، فسجّل" not in client.get("/students/7").get_data(as_text=True)


# ---------- عميل الرازبري ----------
class Resp:
    def __init__(self, status_code=200, body=None):
        self.status_code, self._body, self.text = status_code, body or {}, str(body)
        self.ok = status_code < 400

    def json(self):
        return self._body

    def raise_for_status(self):
        if not self.ok:
            raise pi_client.requests.HTTPError(str(self.status_code))


class FakeReader:
    def __init__(self, behaviour):
        self.behaviour = behaviour

    def enroll_guided(self, slot, notify):
        return self.behaviour(slot, notify)


@pytest.fixture()
def pi(monkeypatch):
    sent = []
    replies = {"report": Resp(200, {"ok": True, "cancelled": False})}

    def fake_post(url, json=None, timeout=None, **kw):
        sent.append((url, json))
        if url.endswith("/report"):
            return replies["report"]
        raise AssertionError(url)

    monkeypatch.setattr(pi_client.session, "post", fake_post)
    return sent, replies, monkeypatch


JOB = {"request_id": 5, "student_id": 7, "student_name": "سالم", "fingerprint_id": 12}


def states(sent):
    return [(p["state"], p["message"]) for _, p in sent]


def test_pi_reports_progress_then_done(pi):
    sent, _, mp = pi

    def ok(slot, notify):
        assert slot == 12
        notify("ضع الإصبع")
        notify("ارفع الإصبع")

    mp.setattr(pi_client, "_get_reader", lambda: FakeReader(ok))
    pi_client.run_enrollment(JOB)
    assert states(sent) == [("progress", "ضع الإصبع"), ("progress", "ارفع الإصبع"), ("done", "تم تسجيل البصمة بنجاح.")]
    assert all(p["bus_id"] == pi_client.BUS_ID for _, p in sent)
    assert sent[0][0].endswith("/api/enrollment/5/report")


def test_pi_reports_failure_reason(pi):
    sent, _, mp = pi

    def bad(slot, notify):
        raise RuntimeError("البصمتان مختلفتان.")

    mp.setattr(pi_client, "_get_reader", lambda: FakeReader(bad))
    pi_client.run_enrollment(JOB)
    assert states(sent) == [("failed", "البصمتان مختلفتان.")]


def test_pi_stops_without_reporting_done_when_cancelled(pi):
    sent, replies, mp = pi
    replies["report"] = Resp(200, {"ok": True, "cancelled": True})
    stored = []

    def work(slot, notify):
        notify("ضع الإصبع")      # الإلغاء يظهر هنا ويوقف العمل
        stored.append(slot)

    mp.setattr(pi_client, "_get_reader", lambda: FakeReader(work))
    pi_client.run_enrollment(JOB)
    assert stored == [] and states(sent) == [("progress", "ضع الإصبع")]


def test_pi_stops_when_server_says_request_is_closed(pi):
    sent, replies, mp = pi
    replies["report"] = Resp(409, {"ok": False})
    mp.setattr(pi_client, "_get_reader", lambda: FakeReader(lambda slot, notify: notify("x")))
    pi_client.run_enrollment(JOB)
    assert states(sent) == [("progress", "x")]


def test_pi_keeps_going_through_a_network_blip(pi):
    sent, replies, mp = pi

    class Flaky:
        def __call__(self, url, json=None, timeout=None, **kw):
            raise pi_client.requests.ConnectionError("down")

    mp.setattr(pi_client.session, "post", Flaky())
    assert pi_client.report_enrollment(5, "progress", "x") is True


def test_pi_checks_server_and_runs_the_job(monkeypatch):
    ran = []
    monkeypatch.setattr(pi_client, "run_enrollment", ran.append)
    monkeypatch.setattr(pi_client.session, "post", lambda url, json=None, timeout=None, **kw:
                        Resp(200, {"ok": True, "request": JOB}) if url.endswith("/claim") else None)
    pi_client.check_enrollment_request()
    assert ran == [JOB]


def test_pi_does_nothing_when_there_is_no_request_or_server_is_down(monkeypatch):
    ran = []
    monkeypatch.setattr(pi_client, "run_enrollment", ran.append)
    monkeypatch.setattr(pi_client.session, "post", lambda *a, **k: Resp(200, {"ok": True, "request": None}))
    pi_client.check_enrollment_request()

    def down(*a, **k):
        raise pi_client.requests.ConnectionError("down")

    monkeypatch.setattr(pi_client.session, "post", down)
    pi_client.check_enrollment_request()
    assert ran == []


def test_idle_fingerprint_poll_returns_idle_instead_of_blocking(monkeypatch):
    class R:
        def wait_for_match(self, timeout=None):
            assert timeout == pi_client.ENROLL_CHECK_SECONDS
            return pi_client.NO_FINGER

    monkeypatch.setattr(pi_client, "USE_FINGERPRINT", True)
    monkeypatch.setattr(pi_client, "_get_reader", lambda: R())
    assert pi_client.read_fingerprint() is pi_client.IDLE
