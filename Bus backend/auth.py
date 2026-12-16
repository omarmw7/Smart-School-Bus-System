"""المصادقة: مفتاح الأجهزة (Raspberry Pi) وجلسة ولي الأمر (بريد إلكتروني وكلمة مرور)."""
import hashlib
import hmac
from datetime import datetime, timezone
from functools import wraps

from flask import current_app, g, request

from extensions import first_row, get_supabase
from utils import ApiError, parse_db_time


def require_device_key(view):
    """يسمح فقط للأجهزة التي ترسل الهيدر X-API-Key الصحيح."""

    @wraps(view)
    def wrapper(*args, **kwargs):
        provided = request.headers.get("X-API-Key", "")
        expected = current_app.config["DEVICE_API_KEY"]
        # المقارنة بزمن ثابت تمنع تخمين المفتاح من فروق الزمن
        if not hmac.compare_digest(provided.encode(), expected.encode()):
            raise ApiError("مفتاح الجهاز غير صالح.", 401, "invalid_api_key")
        return view(*args, **kwargs)

    return wrapper


def hash_session_token(token):
    """نخزّن بصمة رمز الجلسة فقط، فلا يفيد من يطّلع على جدول الجلسات."""
    return hashlib.sha256(token.encode()).hexdigest()


def _load_parent():
    """يتحقق من رمز الجلسة في الهيدر Authorization: Bearer ويضع ولي الأمر في g.parent."""
    scheme, _, token = request.headers.get("Authorization", "").partition(" ")
    token = token.strip()
    if scheme.lower() != "bearer" or not token:
        raise ApiError("تسجيل الدخول مطلوب.", 401, "login_required")

    token_hash = hash_session_token(token)
    db = get_supabase()
    session = first_row(
        db.table("parent_sessions").select("token_hash,parent_id,expires_at")
        .eq("token_hash", token_hash).limit(1).execute()
    )
    if session is None or parse_db_time(session["expires_at"]) <= datetime.now(timezone.utc):
        raise ApiError("انتهت الجلسة. سجّل الدخول مرة أخرى.", 401, "invalid_session")

    parent = first_row(
        db.table("parents").select("parent_id,email,name")
        .eq("parent_id", session["parent_id"]).limit(1).execute()
    )
    if parent is None:
        raise ApiError("انتهت الجلسة. سجّل الدخول مرة أخرى.", 401, "invalid_session")
    g.parent = parent
    g.session_hash = token_hash


def require_parent(view):
    """يتطلب ولي أمر مسجّل الدخول (بدون تحديد طالب)."""

    @wraps(view)
    def wrapper(*args, **kwargs):
        _load_parent()
        return view(*args, **kwargs)

    return wrapper


def require_parent_student(view):
    """ولي أمر مسجّل الدخول + طالب يتبعه: يؤخذ من ?student_id=، وإن لم يُرسل فأول أبنائه.

    لا يمكن لولي الأمر الوصول إلى طالب لا يخصه: رقم غريب يرجع 404.
    """

    @wraps(view)
    def wrapper(*args, **kwargs):
        _load_parent()
        children = (
            get_supabase().table("students")
            .select("student_id,name,bus_id,current_state,state_updated_at")
            .eq("parent_id", g.parent["parent_id"]).order("student_id").execute().data
        )
        if not children:
            raise ApiError("لا يوجد طالب مرتبط بحسابك. تواصل مع إدارة المدرسة.", 404, "no_students")

        wanted = request.args.get("student_id")
        if wanted is None:
            g.student = children[0]
        else:
            try:
                wanted_id = int(wanted)
            except ValueError:
                raise ApiError("رقم الطالب غير صالح.", 400, "invalid_field")
            match = next((c for c in children if c["student_id"] == wanted_id), None)
            if match is None:
                raise ApiError("الطالب غير موجود.", 404, "student_not_found")
            g.student = match
        return view(*args, **kwargs)

    return wrapper
