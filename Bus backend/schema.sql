-- ------------------------------------------------------------
-- 0) الجداول الأساسية (أُخذت أعمدتها من الكود). إن وُجدت مسبقًا لا تُغيَّر.
--    تحقق من أنها تطابق قاعدة بياناتك قبل الاعتماد عليها.
-- ------------------------------------------------------------
create table if not exists buses (
  bus_id       int4 generated always as identity primary key,
  driver_name  text not null,
  trip_status  text not null default 'idle'
               check (trip_status in ('idle', 'on_route', 'finished')),
  current_lat  float8,
  current_lng  float8,
  last_updated timestamptz
);

create table if not exists students (
  student_id     int4 generated always as identity primary key,
  name           text not null,
  fingerprint_id int4 not null,
  parent_phone   text not null,
  bus_id         int4 references buses(bus_id),
  status         text not null default 'active' check (status in ('active', 'inactive')),
  created_at     timestamptz not null default now()
);

create table if not exists attendance_logs (
  log_id       int8 generated always as identity primary key,
  student_id   int4 not null references students(student_id) on delete cascade,
  bus_id       int4 not null references buses(bus_id),
  action       text not null check (action in ('board', 'exit')),
  location_lat float8,
  location_lng float8,
  "timestamp"  timestamptz not null default now()
);

create table if not exists admins (
  admin_id      int4 generated always as identity primary key,
  email         text not null unique,
  name          text,
  password_hash text not null,
  created_at    timestamptz not null default now()
);

-- ============================================================
-- نظام الباص المدرسي الذكي: تعديلات قاعدة البيانات
-- شغّله مرة واحدة في Supabase: SQL Editor -> New query -> Run
-- (آمن للتكرار: يستخدم IF NOT EXISTS)
-- ============================================================

-- 1) جدول students: حالة الطالب الحالية + رمز ولي الأمر السري
--    نستخدم عمودًا جديدًا current_state ولا نلمس العمود status وقيوده الحالية.
alter table students
  add column if not exists current_state text not null default 'at_home'
    constraint students_current_state_check
    check (current_state in ('at_home', 'on_bus', 'at_school'));

alter table students add column if not exists state_updated_at timestamptz;

-- (قديم) رمز لكل طالب كان يستخدمه ولي الأمر؛ لم يعد مستخدمًا بعد القسم 8 ويمكن حذفه لاحقًا
alter table students
  add column if not exists parent_token text unique not null default gen_random_uuid()::text;

-- 2) جدول buses: السرعة الحالية
alter table buses add column if not exists current_speed float8 default 0;

-- 3) سجل مسار الباص (نقطة لكل إرسال من الـ GPS)
create table if not exists bus_locations (
  location_id bigint generated always as identity primary key,
  bus_id      int4 not null references buses(bus_id) on delete cascade,
  latitude    float8 not null,
  longitude   float8 not null,
  speed       float8 not null default 0,
  recorded_at timestamptz not null default now()
);
create index if not exists bus_locations_bus_time_idx on bus_locations (bus_id, recorded_at desc);

-- 4) طلبات الغياب / عدم استخدام الباص
create table if not exists absence_requests (
  request_id   bigint generated always as identity primary key,
  student_id   int4 not null references students(student_id) on delete cascade,
  request_type text not null check (request_type in ('absent', 'no_bus')),
  start_date   date not null,
  end_date     date not null,
  reason       text,
  status       text not null default 'pending'
               check (status in ('pending', 'approved', 'rejected', 'cancelled')),
  created_at   timestamptz not null default now(),
  check (end_date >= start_date)
);
create index if not exists absence_requests_student_idx on absence_requests (student_id, created_at desc);

-- 5) حماية الجداول الجديدة (السيرفر يستخدم service_role الذي يتجاوز RLS)
alter table bus_locations    enable row level security;
alter table absence_requests enable row level security;

-- ------------------------------------------------------------
-- تحقق مهم: قيود CHECK على attendance_logs (مثل قيد عمود action).
-- السيرفر يكتب action = 'board' أو 'exit'. إن كان لديك قيد بقيم أخرى
-- شغّل هذا الاستعلام وعدّل ACTIONS في config.py لتطابقها:
--
--   select conname, pg_get_constraintdef(oid)
--   from pg_constraint
--   where conrelid = 'attendance_logs'::regclass and contype = 'c';
-- ------------------------------------------------------------

-- ============================================================
-- 5) موقع بيت الطالب (للمسار الديناميكي). آمن للتكرار.
-- ============================================================
alter table students add column if not exists home_lat float8;
alter table students add column if not exists home_lng float8;

-- ============================================================
-- 6) الإشعارات: للإدارة (audience = 'admin') وللأهل (audience = 'parent')
-- ============================================================
create table if not exists notifications (
  notification_id bigint generated always as identity primary key,
  audience        text not null check (audience in ('admin', 'parent')),
  kind            text not null,
  message         text not null,
  bus_id          int4 references buses(bus_id) on delete cascade,
  student_id      int4 references students(student_id) on delete cascade,
  created_at      timestamptz not null default now()
);
create index if not exists notifications_audience_idx on notifications (audience, notification_id desc);

-- ============================================================
-- 7) اتجاه الرحلة: to_school (صباحاً) أو to_home (عودة من المدرسة)
-- ============================================================
alter table buses add column if not exists trip_direction text
  check (trip_direction in ('to_school', 'to_home'));

-- ============================================================
-- 8) اشتراكات إشعارات المتصفح (Web Push)
-- ============================================================
create table if not exists push_subscriptions (
  subscription_id bigint generated always as identity primary key,
  audience        text not null check (audience in ('admin', 'parent')),
  student_id      int4 references students(student_id) on delete cascade,
  endpoint        text unique not null,
  p256dh          text not null,
  auth            text not null,
  created_at      timestamptz not null default now()
);

-- ============================================================
-- 9) وجهة النزول في سجل الحضور (المدرسة أو البيت) لعرضها للسائق
-- ============================================================
alter table attendance_logs add column if not exists destination text
  check (destination in ('school', 'home'));

-- ============================================================
-- 10) حسابات أولياء الأمور: الدخول بالبريد وكلمة المرور بدل parent_token
-- ============================================================
create table if not exists parents (
  parent_id     int4 generated always as identity primary key,
  email         text not null unique,
  name          text,
  password_hash text not null,
  created_at    timestamptz not null default now()
);

-- جلسات الدخول: نخزّن بصمة الرمز (SHA-256) فقط
create table if not exists parent_sessions (
  token_hash text primary key,
  parent_id  int4 not null references parents(parent_id),
  expires_at timestamptz not null,
  created_at timestamptz not null default now()
);
create index if not exists parent_sessions_parent_idx on parent_sessions (parent_id);

-- ربط الطالب بحساب ولي أمره (يمكن لحساب واحد أن يضم عدة طلاب)
alter table students add column if not exists parent_id int4 references parents(parent_id);
create index if not exists students_parent_idx on students (parent_id);

-- حماية الجداول (السيرفر يستخدم service_role الذي يتجاوز RLS). مهم: parents فيه كلمات مرور مشفّرة.
alter table parents         enable row level security;
alter table parent_sessions enable row level security;

-- ============================================================
-- 11) تسجيل البصمات من لوحة الإدارة (طلبات يستلمها جهاز الحافلة)
-- ============================================================
create table if not exists fingerprint_enrollments (
  request_id     bigint generated always as identity primary key,
  student_id     int4 not null references students(student_id) on delete cascade,
  bus_id         int4 not null references buses(bus_id),
  fingerprint_id int4 not null,
  status         text not null default 'pending'
                 check (status in ('pending', 'in_progress', 'done', 'failed', 'cancelled')),
  message        text,
  created_at     timestamptz not null default now(),
  updated_at     timestamptz not null default now()
);
-- طلب واحد جارٍ فقط لكل حافلة (يمنع طلبين في نفس اللحظة)
create unique index if not exists fingerprint_enrollments_one_active_per_bus
  on fingerprint_enrollments (bus_id) where status in ('pending', 'in_progress');
create index if not exists fingerprint_enrollments_student_idx
  on fingerprint_enrollments (student_id, request_id desc);
alter table fingerprint_enrollments enable row level security;
