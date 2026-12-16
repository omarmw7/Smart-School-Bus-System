"""اختبارات قارئ البصمة بحساس وهمي يحاكي واجهة pyfingerprint (بدون أجهزة)."""
import os
import sys
import types

os.environ.update(SUPABASE_URL="http://fake", SUPABASE_SERVICE_KEY="fake",
                  DEVICE_API_KEY="device-key", FLASK_SECRET_KEY="test-secret")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import pytest  # noqa: E402

import fingerprint  # noqa: E402


class FakeSensor:
    """يعطي الصور بالترتيب: كل readImage ترجع True عند وجود إصبع."""

    def __init__(self, fingers=(), matches=None, compare_score=50):
        self.fingers = list(fingers)     # قائمة قيم readImage
        self.matches = matches or {}     # الصورة -> رقم البصمة
        self.compare_score = compare_score
        self.stored = {}
        self.converted = []

    def verifyPassword(self):
        return True

    def readImage(self):
        if not self.fingers:  # نص السيناريو انتهى: نفشل بدل ما ننتظر للأبد
            raise AssertionError("الحساس الوهمي ما عنده قراءات إضافية")
        return self.fingers.pop(0)

    def convertImage(self, slot):
        self.converted.append(slot)

    def searchTemplate(self):
        return (self.matches.get("current", -1), 90)

    def compareCharacteristics(self):
        return self.compare_score

    def createTemplate(self):
        pass

    def storeTemplate(self, position):
        self.stored[position] = True
        return position

    def getTemplateCount(self):
        return len(self.stored)

    def getStorageCapacity(self):
        return getattr(self, "capacity", 100)


@pytest.fixture()
def reader_factory(monkeypatch):
    holder = {}

    def make(sensor):
        module = types.ModuleType("pyfingerprint.pyfingerprint")
        module.PyFingerprint = lambda *a, **k: sensor
        pkg = types.ModuleType("pyfingerprint")
        monkeypatch.setitem(sys.modules, "pyfingerprint", pkg)
        monkeypatch.setitem(sys.modules, "pyfingerprint.pyfingerprint", module)
        monkeypatch.setattr(fingerprint.time, "sleep", lambda s: None)
        holder["sensor"] = sensor
        return fingerprint.FingerprintReader()

    return make


def test_wait_for_match_returns_registered_position(reader_factory):
    sensor = FakeSensor(fingers=[False, True], matches={"current": 12})
    reader = reader_factory(sensor)
    assert reader.wait_for_match() == 12
    assert sensor.converted == [0x01]


def test_unknown_finger_returns_none(reader_factory):
    sensor = FakeSensor(fingers=[True], matches={})
    assert reader_factory(sensor).wait_for_match() is None


def test_enroll_stores_template_when_two_scans_match(reader_factory):
    sensor = FakeSensor(fingers=[True, False, True], compare_score=80)
    reader = reader_factory(sensor)
    assert reader.enroll(7) == 7
    assert sensor.stored == {7: True}
    assert sensor.converted == [0x01, 0x02]


def test_enroll_refuses_mismatched_scans(reader_factory):
    sensor = FakeSensor(fingers=[True, False, True], compare_score=0)
    with pytest.raises(RuntimeError):
        reader_factory(sensor).enroll(7)
    assert sensor.stored == {}


# ---------- تسجيل موجَّه (من لوحة الإدارة) ----------
@pytest.fixture()
def clock(monkeypatch):
    """ساعة وهمية: كل قراءة لـ monotonic تتقدم ثانية، فتنتهي المهل بسرعة."""
    state = {"t": 0.0}

    def tick():
        state["t"] += 1.0
        return state["t"]

    monkeypatch.setattr(fingerprint.time, "monotonic", tick)


def test_wait_for_match_with_timeout_returns_no_finger(reader_factory, clock):
    sensor = FakeSensor(fingers=[False] * 50)
    assert reader_factory(sensor).wait_for_match(timeout=5) is fingerprint.NO_FINGER


def test_wait_for_match_with_timeout_still_matches(reader_factory, clock):
    sensor = FakeSensor(fingers=[False, True], matches={"current": 4})
    assert reader_factory(sensor).wait_for_match(timeout=30) == 4


def test_guided_enroll_reports_each_step_and_stores(reader_factory, clock):
    # لمسة أولى، رفع، لمسة ثانية، ثم رفع الإصبع بعد الحفظ
    sensor = FakeSensor(fingers=[True, False, True, False], compare_score=80)
    steps = []
    assert reader_factory(sensor).enroll_guided(7, steps.append) == 7
    assert sensor.stored == {7: True} and sensor.converted == [0x01, 0x02]
    assert steps == ["ضع إصبع الطالب على الحساس.", "ارفع الإصبع.", "ضع نفس الإصبع مرة ثانية."]


def test_guided_enroll_refuses_finger_registered_at_another_slot(reader_factory, clock):
    sensor = FakeSensor(fingers=[True], matches={"current": 3})
    with pytest.raises(RuntimeError, match="الموقع 3"):
        reader_factory(sensor).enroll_guided(7, lambda m: None)
    assert sensor.stored == {}


def test_guided_enroll_allows_replacing_the_same_slot(reader_factory, clock):
    sensor = FakeSensor(fingers=[True, False, True, False], matches={"current": 7}, compare_score=80)
    assert reader_factory(sensor).enroll_guided(7, lambda m: None) == 7
    assert sensor.stored == {7: True}


def test_guided_enroll_rejects_slot_beyond_sensor_capacity(reader_factory, clock):
    sensor = FakeSensor()
    sensor.capacity = 10
    with pytest.raises(RuntimeError, match="خارج سعة الحساس"):
        reader_factory(sensor).enroll_guided(10, lambda m: None)
    assert sensor.stored == {}


def test_guided_enroll_mismatched_scans_store_nothing(reader_factory, clock):
    sensor = FakeSensor(fingers=[True, False, True], compare_score=0)
    with pytest.raises(RuntimeError, match="مختلفتان"):
        reader_factory(sensor).enroll_guided(7, lambda m: None)
    assert sensor.stored == {}


def test_guided_enroll_times_out_when_no_finger(reader_factory, clock):
    sensor = FakeSensor(fingers=[False] * 100)
    with pytest.raises(TimeoutError):
        reader_factory(sensor).enroll_guided(7, lambda m: None, wait_seconds=5)
    assert sensor.stored == {}


def test_guided_enroll_stops_when_notify_raises(reader_factory, clock):
    sensor = FakeSensor(fingers=[True, False, True, False], compare_score=80)

    def cancel(message):
        raise KeyboardInterrupt("cancelled")

    with pytest.raises(KeyboardInterrupt):
        reader_factory(sensor).enroll_guided(7, cancel)
    assert sensor.stored == {}
