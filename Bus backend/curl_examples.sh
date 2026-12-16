#!/usr/bin/env bash
# أمثلة اختبار بـ curl. عدّل القيم التالية:
SERVER=http://localhost:5000
KEY=put-a-long-random-key-here        # DEVICE_API_KEY
EMAIL=parent@example.com              # بريد حساب ولي الأمر (من صفحة أولياء الأمور في لوحة الإدارة)
PASSWORD=put-the-password-here
TOKEN=session-token-from-login        # الرمز الذي يرجعه الأمر رقم 4

# 1) إرسال موقع GPS من الباص
curl -X POST $SERVER/api/gps -H "X-API-Key: $KEY" -H "Content-Type: application/json" \
  -d '{"bus_id": 1, "latitude": 25.2048, "longitude": 55.2708, "speed": 42.5}'

# 2) صعود طالب بالبصمة
curl -X POST $SERVER/api/attendance -H "X-API-Key: $KEY" -H "Content-Type: application/json" \
  -d '{"fingerprint_id": 12, "bus_id": 1, "action": "board"}'

# 3) نزول طالب عند المنزل
curl -X POST $SERVER/api/attendance -H "X-API-Key: $KEY" -H "Content-Type: application/json" \
  -d '{"fingerprint_id": 12, "bus_id": 1, "action": "exit", "destination": "home"}'

# 4) ولي الأمر: تسجيل الدخول (انسخ قيمة token من الرد إلى TOKEN أعلاه)
curl -X POST $SERVER/api/parents/login -H "Content-Type: application/json" \
  -d "{\"email\": \"$EMAIL\", \"password\": \"$PASSWORD\"}"

# 5) ولي الأمر: أبناؤه، ثم حالة الطالب وموقع الباص (أضف ?student_id=7 لاختيار ابن معيّن)
curl $SERVER/api/parents/me -H "Authorization: Bearer $TOKEN"
curl $SERVER/api/parents/status -H "Authorization: Bearer $TOKEN"

# 6) ولي الأمر: طلب غياب
curl -X POST $SERVER/api/parents/absence-requests -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"type": "absent", "start_date": "2026-11-10", "end_date": "2026-11-11", "reason": "مرض"}'

# 7) ولي الأمر: عرض الطلبات / إلغاء طلب
curl $SERVER/api/parents/absence-requests -H "Authorization: Bearer $TOKEN"
curl -X DELETE $SERVER/api/parents/absence-requests/1 -H "Authorization: Bearer $TOKEN"

# 8) ولي الأمر: تغيير كلمة المرور / تسجيل الخروج
curl -X POST $SERVER/api/parents/change-password -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"current_password": "old-password", "new_password": "new-password-123"}'
curl -X POST $SERVER/api/parents/logout -H "Authorization: Bearer $TOKEN"
