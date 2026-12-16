"""تسجيل البصمات من لوحة الإدارة.

التدفق:
  1) المسؤول يضغط "تسجيل البصمة" في صفحة الطالب  -> سطر جديد حالته pending لحافلة الطالب.
  2) جهاز الرازبري في تلك الحافلة يسأل السيرفر كل بضع ثوانٍ (/api/enrollment/claim)
     فيستلم الطلب (in_progress) ويطلب من الطالب وضع إصبعه مرتين على الحساس.
  3) الجهاز يرسل تقدّمه ونتيجته (/api/enrollment/<id>/report)، واللوحة تعرضها مباشرة.

الحالات: pending (بانتظار الجهاز) -> in_progress (الجهاز يسجّل) -> done أو failed أو cancelled.
"""
from datetime import datetime, timezone

from flask import Blueprint, current_app, jsonify

from auth import require_device_key
from extensions import first_row, get_supabase
from utils import ApiError, get_int, json_body, parse_db_time

bp = Blueprint("enrollment", __name__, url_prefix="/api/enrollment")

TABLE = "fingerprint_enrollments"
ACTIVE = ("pending", "in_progress")
MESSAGE_LIMIT = 200

MSG_WAITING = "بانتظار جهاز الحافلة..."
MSG_STARTED = "بدأ جهاز الحافلة التسجيل."
MSG_PICKUP_TIMEOUT = "لم يستجب جهاز الحافلة. تأكد أنه يعمل ومتصل بالإنترنت ثم أعد المحاولة."
MSG_RUN_TIMEOUT = "انقطع الاتصال بجهاز الحافلة أثناء التسجيل. أعد المحاولة."
MSG_CANCELLED = "أُلغي التسجيل من لوحة الإدارة."


class EnrollmentBusy(Exception):
    """توجد عملية تسجيل جارية لنفس الحافلة."""


def _now():
    return datetime.now(timezone.utc)


def expire_stale(db, **filters):
    """يحوّل الطلبات العالقة إلى failed: لم يستلمها جهاز، أو توقف الجهاز في منتصفها."""
    query = db.table(TABLE).select("*").in_("status", list(ACTIVE))
    for key, value in filters.items():
        query = query.eq(key, value)
    now = _now()
    cfg = current_app.config
    for row in query.execute().data:
        if row["status"] == "pending":
            age, limit, message = now - parse_db_time(row["created_at"]), cfg["ENROLL_PICKUP_SECONDS"], MSG_PICKUP_TIMEOUT
        else:
            age, limit, message = now - parse_db_time(row["updated_at"]), cfg["ENROLL_RUN_SECONDS"], MSG_RUN_TIMEOUT
        if age.total_seconds() > limit:
            # الشرط على الحالة القديمة يمنع الكتابة فوق نتيجة وصلت للتو
            (db.table(TABLE).update({"status": "failed", "message": message, "updated_at": now.isoformat()})
             .eq("request_id", row["request_id"]).eq("status", row["status"]).execute())


def create_request(db, student):
    """يفتح طلب تسجيل لحافلة الطالب. يرفع EnrollmentBusy إذا كان لها طلب جارٍ."""
    expire_stale(db, bus_id=student["bus_id"])
    active = (db.table(TABLE).select("request_id").eq("bus_id", student["bus_id"])
              .in_("status", list(ACTIVE)).limit(1).execute().data)
    if active:
        raise EnrollmentBusy()
    try:
        return db.table(TABLE).insert({
            "student_id": student["student_id"], "bus_id": student["bus_id"],
            "fingerprint_id": student["fingerprint_id"], "status": "pending",
            "message": MSG_WAITING, "updated_at": _now().isoformat(),
        }).execute().data[0]
    except Exception:
        # طلبان في نفس اللحظة: الفهرس الفريد في القاعدة يقبل واحدًا فقط
        if db.table(TABLE).select("request_id").eq("bus_id", student["bus_id"]).in_("status", list(ACTIVE)).limit(1).execute().data:
            raise EnrollmentBusy()
        raise


def cancel_active(db, student_id):
    """يلغي الطلب الجاري للطالب. يرجّع True إذا وُجد طلب."""
    rows = db.table(TABLE).select("*").eq("student_id", student_id).in_("status", list(ACTIVE)).execute().data
    for row in rows:
        (db.table(TABLE).update({"status": "cancelled", "message": MSG_CANCELLED, "updated_at": _now().isoformat()})
         .eq("request_id", row["request_id"]).in_("status", list(ACTIVE)).execute())
    return bool(rows)


def student_enrollment_state(db, student):
    """آخر طلب للطالب + هل بصمته مسجّلة من اللوحة على رقم الموقع الحالي."""
    expire_stale(db, student_id=student["student_id"])
    latest = first_row(db.table(TABLE).select("*").eq("student_id", student["student_id"])
                       .order("request_id", desc=True).limit(1).execute())
    done = first_row(db.table(TABLE).select("*").eq("student_id", student["student_id"]).eq("status", "done")
                     .order("request_id", desc=True).limit(1).execute())
    return {
        "latest": latest,
        "enrolled": bool(done and done["fingerprint_id"] == student["fingerprint_id"]),
        "slot_changed": bool(done and done["fingerprint_id"] != student["fingerprint_id"]),
    }


def enrolled_students(db):
    """{student_id: fingerprint_id} لآخر تسجيل ناجح لكل طالب (للقائمة)."""
    rows = db.table(TABLE).select("student_id,fingerprint_id,request_id").eq("status", "done").order("request_id").execute().data
    return {r["student_id"]: r["fingerprint_id"] for r in rows}


def public_view(row):
    if row is None:
        return None
    return {k: row.get(k) for k in ("request_id", "status", "message", "fingerprint_id", "updated_at")}


# ---------- واجهة جهاز الحافلة ----------
@bp.post("/claim")
@require_device_key
def claim():
    """الجهاز يسأل: هل عندي طلب تسجيل؟ إن وُجد يُستلم ويصبح in_progress."""
    bus_id = get_int(json_body(), "bus_id", minimum=1)
    db = get_supabase()
    expire_stale(db, bus_id=bus_id)
    row = first_row(db.table(TABLE).select("*").eq("bus_id", bus_id).eq("status", "pending")
                    .order("request_id").limit(1).execute())
    if row is None:
        return jsonify(ok=True, request=None)
    claimed = (db.table(TABLE).update({"status": "in_progress", "message": MSG_STARTED, "updated_at": _now().isoformat()})
               .eq("request_id", row["request_id"]).eq("status", "pending").execute().data)
    if not claimed:  # أُلغي أو استلمه غيرنا قبل لحظة
        return jsonify(ok=True, request=None)
    student = first_row(db.table("students").select("name").eq("student_id", row["student_id"]).limit(1).execute())
    return jsonify(ok=True, request={
        "request_id": row["request_id"], "student_id": row["student_id"],
        "student_name": student["name"] if student else "", "fingerprint_id": row["fingerprint_id"],
    })


@bp.post("/<int:request_id>/report")
@require_device_key
def report(request_id):
    """الجهاز يرسل تقدّمه: state = progress | done | failed. يرجّع cancelled=True إذا ألغاه المسؤول."""
    data = json_body()
    bus_id = get_int(data, "bus_id", minimum=1)
    state = data.get("state")
    if state not in ("progress", "done", "failed"):
        raise ApiError("الحقل 'state' يجب أن يكون progress أو done أو failed.", 400, "invalid_field")
    message = str(data.get("message") or "")[:MESSAGE_LIMIT]

    db = get_supabase()
    row = first_row(db.table(TABLE).select("*").eq("request_id", request_id).limit(1).execute())
    if row is None or row["bus_id"] != bus_id:
        raise ApiError("طلب التسجيل غير موجود.", 404, "not_found")
    if row["status"] == "cancelled":
        return jsonify(ok=True, cancelled=True)
    if row["status"] != "in_progress":
        raise ApiError("انتهى طلب التسجيل هذا.", 409, "request_closed")

    status = {"progress": "in_progress", "done": "done", "failed": "failed"}[state]
    (db.table(TABLE).update({"status": status, "message": message or MSG_STARTED, "updated_at": _now().isoformat()})
     .eq("request_id", request_id).eq("status", "in_progress").execute())
    return jsonify(ok=True, cancelled=False)
