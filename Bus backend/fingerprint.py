"""قارئ البصمة R307 عبر مكتبة pyfingerprint (يعمل على الرازبري فقط).

رقم البصمة اللي يرجعه الحساس هو نفس fingerprint_id المحفوظ لكل طالب في لوحة الإدارة.
"""
import time

NO_FINGER = object()  # علامة: انتهت مهلة الانتظار ولم يوضع أي إصبع
FINGER_WAIT_SECONDS = 30  # مهلة وضع الإصبع أو رفعه أثناء التسجيل

SENSOR_TIMEOUT_NOTE = "تأكد من توصيل الحساس وأن المنفذ صحيح (مثلاً /dev/ttyUSB0)."


class FingerprintReader:
    def __init__(self, port="/dev/ttyUSB0", baud=57600, password=0x00000000):
        from pyfingerprint.pyfingerprint import PyFingerprint  # استيراد متأخر: ما يلزم إلا على الرازبري
        try:
            self.sensor = PyFingerprint(port, baud, 0xFFFFFFFF, password)
        except Exception as exc:
            raise RuntimeError(f"تعذّر فتح الحساس: {exc}. {SENSOR_TIMEOUT_NOTE}") from exc
        if not self.sensor.verifyPassword():
            raise RuntimeError("كلمة مرور الحساس غير صحيحة.")

    def wait_for_match(self, timeout=None):
        """ينتظر إصبعاً على الحساس. يرجّع رقم البصمة المسجّلة، أو None إذا الإصبع غير معروف.

        مع timeout (بالثواني): إذا لم يوضع إصبع خلالها يرجّع NO_FINGER، فيتفرّغ البرنامج لأعمال أخرى.
        """
        deadline = None if timeout is None else time.monotonic() + timeout
        while not self.sensor.readImage():
            if deadline is not None and time.monotonic() >= deadline:
                return NO_FINGER
            time.sleep(0.1)
        self.sensor.convertImage(0x01)
        position, _score = self.sensor.searchTemplate()
        return position if position >= 0 else None

    def wait_for_finger_removed(self):
        """ينتظر رفع الإصبع، حتى لا تُحسب اللمسة الواحدة مرتين."""
        while self.sensor.readImage():
            time.sleep(0.1)

    def enroll(self, position):
        """يسجّل بصمة جديدة في الموقع المحدد (يستبدل أي بصمة قديمة هناك)."""
        print("ضع الإصبع على الحساس...", flush=True)
        while not self.sensor.readImage():
            time.sleep(0.1)
        self.sensor.convertImage(0x01)
        print("ارفع الإصبع...", flush=True)
        self.wait_for_finger_removed()
        print("ضع نفس الإصبع مرة ثانية...", flush=True)
        while not self.sensor.readImage():
            time.sleep(0.1)
        self.sensor.convertImage(0x02)
        if self.sensor.compareCharacteristics() == 0:
            raise RuntimeError("البصمتان مختلفتان. أعد المحاولة.")
        self.sensor.createTemplate()
        self.sensor.storeTemplate(position)
        return position

    def _wait_finger(self, seconds):
        deadline = time.monotonic() + seconds
        while not self.sensor.readImage():
            if time.monotonic() >= deadline:
                raise TimeoutError("انتهت المهلة ولم يوضع إصبع على الحساس. أعد المحاولة.")
            time.sleep(0.1)

    def _wait_removed(self, seconds):
        deadline = time.monotonic() + seconds
        while self.sensor.readImage():
            if time.monotonic() >= deadline:
                raise TimeoutError("انتهت المهلة ولم يُرفع الإصبع عن الحساس. أعد المحاولة.")
            time.sleep(0.1)

    def enroll_guided(self, position, notify, wait_seconds=FINGER_WAIT_SECONDS):
        """تسجيل بصمة بخطوات يُبلَّغ عنها (للتسجيل من لوحة الإدارة).

        notify(message) يُستدعى قبل كل خطوة، ويرفع استثناءً لإيقاف التسجيل (مثلاً عند الإلغاء).
        يفشل بدون تخزين أي شيء إذا: الرقم أكبر من سعة الحساس، أو البصمة مسجّلة في موقع آخر،
        أو البصمتان مختلفتان، أو انتهت مهلة الإصبع.
        """
        capacity = self.sensor.getStorageCapacity()
        if position < 0 or position >= capacity:
            raise RuntimeError(f"رقم الموقع {position} خارج سعة الحساس (0 إلى {capacity - 1}).")

        notify("ضع إصبع الطالب على الحساس.")
        self._wait_finger(wait_seconds)
        self.sensor.convertImage(0x01)
        found, _score = self.sensor.searchTemplate()
        if found >= 0 and found != position:
            raise RuntimeError(f"هذه البصمة مسجّلة من قبل في الموقع {found}، وقد تكون لطالب آخر.")

        notify("ارفع الإصبع.")
        self._wait_removed(wait_seconds)
        notify("ضع نفس الإصبع مرة ثانية.")
        self._wait_finger(wait_seconds)
        self.sensor.convertImage(0x02)
        if self.sensor.compareCharacteristics() == 0:
            raise RuntimeError("البصمتان مختلفتان. أعد المحاولة بنفس الإصبع.")

        self.sensor.createTemplate()
        self.sensor.storeTemplate(position)
        try:
            # نبقي الإصبع بعيدًا قبل العودة لتسجيل الحضور، حتى لا تُحسب هذه اللمسة صعودًا
            self._wait_removed(wait_seconds)
        except TimeoutError:
            pass
        return position

    def template_count(self):
        return self.sensor.getTemplateCount()
