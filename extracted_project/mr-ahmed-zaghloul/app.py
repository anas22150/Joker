import os, sqlite3, secrets, string, json, shutil, hmac
from datetime import datetime
from zoneinfo import ZoneInfo
from functools import wraps
from flask import Flask, render_template, render_template_string, request, redirect, url_for, session, flash, abort, g
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename

APP_DIR = os.path.abspath(os.path.dirname(__file__))
# noconfig keeps .data/ across app sleeps and restarts.
DATA_DIR = os.environ.get("JOKER_DATA_DIR", os.path.join(APP_DIR, ".data"))
os.makedirs(DATA_DIR, exist_ok=True)
DB_PATH = os.environ.get("DATABASE_PATH", os.path.join(DATA_DIR, "joker.db"))
UPLOAD_DIR = os.path.join(DATA_DIR, "uploads")
ALLOWED = {"pdf","png","jpg","jpeg","mp4","webm","ppt","pptx","doc","docx","txt"}
os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
os.makedirs(UPLOAD_DIR, exist_ok=True)
# First-deploy bootstrap only: seed .data/joker.db from the bundled database
# only when no persistent database exists. Never overwrite live noconfig data.
BUNDLED_DB = os.path.join(APP_DIR, "DATABASE_BACKUP", "joker.db")
if not os.path.exists(DB_PATH) and os.path.isfile(BUNDLED_DB):
    shutil.copy2(BUNDLED_DB, DB_PATH)

app = Flask(__name__)
# Keep a stable secret across restarts without requiring a setup step.
_secret_path = os.path.join(DATA_DIR, "secret_key")
_secret = os.environ.get("SECRET_KEY")
if not _secret:
    if os.path.exists(_secret_path):
        with open(_secret_path, "r", encoding="utf-8") as _f:
            _secret = _f.read().strip()
    else:
        _secret = secrets.token_urlsafe(48)
        with open(_secret_path, "w", encoding="utf-8") as _f:
            _f.write(_secret)
app.secret_key = _secret
app.config["MAX_CONTENT_LENGTH"] = 300 * 1024 * 1024

GRADES = [
    "الصف الأول الابتدائي",
    "الصف الثاني الابتدائي",
    "الصف الثالث الابتدائي",
    "الصف الرابع الابتدائي",
    "الصف الخامس الابتدائي",
    "الصف السادس الابتدائي",
    "الصف الأول الإعدادي",
    "الصف الثاني الإعدادي",
    "الصف الثالث الإعدادي",
    "الصف الأول الثانوي",
    "الصف الثاني الثانوي",
    "الصف الثالث الثانوي"
]
KINDS = {"course":"كورس","lesson":"حصة","revision":"مراجعة","summary":"ملخص","file":"ملف تعليمي","video":"فيديو"}

def db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys=ON")
    return g.db

@app.teardown_appcontext
def close_db(error=None):
    conn = g.pop("db", None)
    if conn is not None: conn.close()

def init_db():
    with app.app_context():
        d=db()
        d.executescript("""
        CREATE TABLE IF NOT EXISTS users(
          id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT UNIQUE NOT NULL,
          name TEXT NOT NULL, username TEXT UNIQUE NOT NULL,
          password TEXT NOT NULL, role TEXT NOT NULL DEFAULT 'student',
          grade TEXT, created_at TEXT NOT NULL,
          must_change_password INTEGER NOT NULL DEFAULT 0,
          active INTEGER NOT NULL DEFAULT 1);
        CREATE TABLE IF NOT EXISTS content(
          id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL,
          description TEXT, kind TEXT NOT NULL, grade TEXT NOT NULL,
          url TEXT, filename TEXT, created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS exams(
          id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL,
          description TEXT, grade TEXT NOT NULL, duration INTEGER NOT NULL DEFAULT 30,
          published INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS questions(
          id INTEGER PRIMARY KEY AUTOINCREMENT, exam_id INTEGER NOT NULL REFERENCES exams(id) ON DELETE CASCADE,
          body TEXT NOT NULL, a TEXT NOT NULL, b TEXT NOT NULL, c TEXT NOT NULL, d TEXT NOT NULL,
          correct TEXT NOT NULL, points INTEGER NOT NULL DEFAULT 1,
          sort_order INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS attempts(
          id INTEGER PRIMARY KEY AUTOINCREMENT, exam_id INTEGER NOT NULL REFERENCES exams(id),
          user_id INTEGER NOT NULL REFERENCES users(id), score REAL NOT NULL,
          total REAL NOT NULL, submitted_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS answers(
          id INTEGER PRIMARY KEY AUTOINCREMENT, attempt_id INTEGER NOT NULL REFERENCES attempts(id) ON DELETE CASCADE,
          question_id INTEGER NOT NULL REFERENCES questions(id), answer TEXT, is_correct INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS views(
          id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL REFERENCES users(id),
          content_id INTEGER NOT NULL REFERENCES content(id), watched_seconds INTEGER NOT NULL DEFAULT 0,
          last_seen TEXT NOT NULL, UNIQUE(user_id,content_id));
        CREATE TABLE IF NOT EXISTS task_assignments(
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          user_id INTEGER NOT NULL REFERENCES users(id),
          item_type TEXT NOT NULL CHECK(item_type IN ('content','exam')),
          item_id INTEGER NOT NULL,
          message TEXT NOT NULL,
          created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_task_assignments_user ON task_assignments(user_id, created_at DESC);
        CREATE TABLE IF NOT EXISTS notifications(
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          user_id INTEGER NOT NULL REFERENCES users(id),
          task_id INTEGER,
          title TEXT NOT NULL,
          body TEXT NOT NULL,
          link TEXT NOT NULL,
          created_at TEXT NOT NULL,
          read_at TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_notifications_user ON notifications(user_id, id DESC);
        """)
        task_cols = {row[1] for row in d.execute("PRAGMA table_info(task_assignments)")}
        if "due_at" not in task_cols:
            d.execute("ALTER TABLE task_assignments ADD COLUMN due_at TEXT")
        d.commit()
        # Safe, one-time admin password migration. The password is stored as a hash,
        # and the migration marker prevents future restarts from resetting it again.
        columns = {row[1] for row in d.execute("PRAGMA table_info(users)").fetchall()}
        if "auth_version" not in columns:
            d.execute("ALTER TABLE users ADD COLUMN auth_version INTEGER NOT NULL DEFAULT 1")
        d.execute("CREATE TABLE IF NOT EXISTS app_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        # Safe, idempotent column migrations (existing rows keep their values).
        ucols = {row[1] for row in d.execute("PRAGMA table_info(users)")}
        if "must_change_password" not in ucols:
            d.execute("ALTER TABLE users ADD COLUMN must_change_password INTEGER NOT NULL DEFAULT 0")
        if "active" not in ucols:
            d.execute("ALTER TABLE users ADD COLUMN active INTEGER NOT NULL DEFAULT 1")
        qcols = {row[1] for row in d.execute("PRAGMA table_info(questions)")}
        if "sort_order" not in qcols:
            d.execute("ALTER TABLE questions ADD COLUMN sort_order INTEGER NOT NULL DEFAULT 0")

        # Create the additional teacher account once, without changing any existing account.
        teacher_seed_done = d.execute(
            "SELECT value FROM app_settings WHERE key='anas_teacher_account_v1'"
        ).fetchone()
        if not teacher_seed_done:
            seed_username = "anas12345"
            existing_seed = d.execute(
                "SELECT id, role FROM users WHERE username=?", (seed_username,)
            ).fetchone()
            if not existing_seed:
                d.execute(
                    """INSERT INTO users
                       (code,name,username,password,role,grade,created_at,auth_version)
                       VALUES(?,?,?,?,?,?,?,1)""",
                    ("JOKER-ANAS-TEACHER", "Anas", seed_username,
                     "pbkdf2:sha256:600000$f927dab0a6680d40$dadbc0f93da4bdaafac337623a3b4c0262f74d33551aef9aec20cc127dd027d9", "teacher", "",
                     datetime.now().isoformat())
                )
            elif existing_seed["role"] != "teacher":
                app.logger.warning(
                    "Cannot create teacher account %s: username already belongs to a non-teacher account.",
                    seed_username
                )
            d.execute(
                "INSERT INTO app_settings(key,value) VALUES('anas_teacher_account_v1','done')"
            )

        admin_user = os.environ.get("ADMIN_USERNAME", "Joker123").strip().lower()
        initial_admin_hash = "pbkdf2:sha256:600000$0babad6d6e99f38e$2de2dfa336b636f404bd17db79af569838ac341057c6b78f95a9e3eca0eaf99e"
        migrated = d.execute("SELECT value FROM app_settings WHERE key='admin_password_reset_v1'").fetchone()
        if not migrated:
            admin = d.execute("SELECT id FROM users WHERE username=? AND role='teacher'", (admin_user,)).fetchone()
            if not admin:
                admin = d.execute("SELECT id FROM users WHERE role='teacher' ORDER BY id LIMIT 1").fetchone()
            if admin:
                d.execute("UPDATE users SET password=?, must_change_password=0, auth_version=auth_version+1 WHERE id=?", (initial_admin_hash, admin["id"]))
            else:
                d.execute(
                    "INSERT INTO users(code,name,username,password,role,grade,created_at,auth_version) VALUES(?,?,?,?,?,?,?,1)",
                    ("JOKER-ADMIN", "M.R Ahmed Zaghloul (JOKER)", admin_user, initial_admin_hash, "teacher", "", datetime.now().isoformat())
                )
            d.execute("INSERT INTO app_settings(key,value) VALUES('admin_password_reset_v1','done')")
        d.commit()

def apply_expired_exam_tasks(d):
    """Record one zero-score attempt for every expired exam assignment not submitted."""
    now = datetime.now(ZoneInfo('Africa/Cairo')).replace(tzinfo=None)
    expired = d.execute(
        """SELECT ta.user_id, ta.item_id, ta.due_at
           FROM task_assignments ta
           WHERE ta.item_type='exam' AND ta.due_at IS NOT NULL AND ta.due_at<=?
             AND NOT EXISTS (
               SELECT 1 FROM attempts a
               WHERE a.exam_id=ta.item_id AND a.user_id=ta.user_id
             )""",
        (now.isoformat(timespec="seconds"),)
    ).fetchall()
    created = 0
    for task in expired:
        total = d.execute(
            "SELECT COALESCE(SUM(points),0) FROM questions WHERE exam_id=?",
            (task["item_id"],)
        ).fetchone()[0]
        # A second check protects against duplicate task rows for the same exam/student.
        exists = d.execute(
            "SELECT 1 FROM attempts WHERE exam_id=? AND user_id=? LIMIT 1",
            (task["item_id"], task["user_id"])
        ).fetchone()
        if not exists:
            d.execute(
                "INSERT INTO attempts(exam_id,user_id,score,total,submitted_at) VALUES(?,?,0,?,?)",
                (task["item_id"], task["user_id"], total, task["due_at"])
            )
            created += 1
    if created:
        d.commit()
    return created


def valid_session():
    user_id = session.get("user_id")
    if not user_id:
        return False
    user = db().execute("SELECT role, auth_version, active, must_change_password FROM users WHERE id=?", (user_id,)).fetchone()
    if (not user or not int(user["active"] or 0)
            or int(user["auth_version"] or 1) != int(session.get("auth_version", 1))):
        session.clear()
        return False
    session["must_change_password"] = int(user["must_change_password"] or 0)
    return True

def login_required(fn):
    @wraps(fn)
    def wrapped(*args,**kwargs):
        if not valid_session(): return redirect(url_for("login"))
        if session.get("must_change_password") and request.endpoint not in ("self_change_password", "logout", "static"):
            return redirect(url_for("self_change_password"))
        return fn(*args,**kwargs)
    return wrapped

def teacher_required(fn):
    @wraps(fn)
    def wrapped(*args,**kwargs):
        if not valid_session(): return redirect(url_for("login"))
        if session.get("must_change_password") and request.endpoint not in ("self_change_password", "logout", "static"):
            return redirect(url_for("self_change_password"))
        if session.get("role")!="teacher": abort(403)
        return fn(*args,**kwargs)
    return wrapped

@app.before_request
def protect_post_requests():
    # Protect browser form submissions. The watch API is same-origin telemetry
    # and is separately constrained to the signed-in user's permitted content.
    if request.method == "POST" and request.endpoint != "watch_ping":
        expected = session.get("_csrf_token", "")
        supplied = request.form.get("_csrf_token", "") or request.headers.get("X-CSRF-Token", "")
        if not expected or not supplied or not hmac.compare_digest(str(expected), str(supplied)):
            abort(400)

@app.context_processor
def inject_globals():
    if "_csrf_token" not in session:
        session["_csrf_token"] = secrets.token_urlsafe(32)
    unread_notifications = 0
    latest_notification_id = 0
    if session.get("user_id") and session.get("role") == "student":
        unread_notifications = db().execute(
            "SELECT COUNT(*) FROM notifications WHERE user_id=? AND read_at IS NULL",
            (session["user_id"],)
        ).fetchone()[0]
        latest_notification_id = db().execute(
            "SELECT COALESCE(MAX(id),0) FROM notifications WHERE user_id=?",
            (session["user_id"],)
        ).fetchone()[0]
    return {"brand":"M.R Ahmed Zaghloul (JOKER)","kinds":KINDS,"grades":GRADES,
            "csrf_token":session["_csrf_token"],"unread_notifications":unread_notifications,
            "latest_notification_id":latest_notification_id}

@app.route("/")
def index():
    if session.get("user_id"): return redirect(url_for("dashboard"))
    return render_template("landing.html")

@app.route("/register",methods=["GET","POST"])
def register():
    if request.method=="POST":
        name=request.form.get("name","").strip()
        username=request.form.get("username","").strip().lower()
        password=request.form.get("password","")
        grade=request.form.get("grade","")
        if not name or not username or len(password)<8 or grade not in GRADES:
            flash("أكمل البيانات واختر الصف، واجعل كلمة المرور 8 أحرف على الأقل.","danger")
        else:
            d=db()
            code="J"+''.join(secrets.choice(string.digits) for _ in range(8))
            try:
                d.execute("INSERT INTO users(code,name,username,password,role,grade,created_at) VALUES(?,?,?,?,?,?,?)",
                          (code,name,username,generate_password_hash(password),"student",grade,datetime.now().isoformat()))
                d.commit()
                flash("تم إنشاء الحساب. كود الطالب الخاص بك: "+code,"success")
                return redirect(url_for("login"))
            except sqlite3.IntegrityError:
                flash("اسم المستخدم مستخدم بالفعل. اختر اسمًا آخر.","danger")
    return render_template("register.html")

@app.route("/login",methods=["GET","POST"])
def login():
    if request.method=="POST":
        username=request.form.get("username","").strip().lower()
        password=request.form.get("password","")
        user=db().execute("SELECT * FROM users WHERE username=?",(username,)).fetchone()
        if user and check_password_hash(user["password"],password):
            if not int(user["active"] or 0):
                flash("هذا الحساب موقوف. تواصل مع إدارة المنصة.", "danger")
                return render_template("login.html")
            session.clear()
            session.update(user_id=user["id"],name=user["name"],username=user["username"],code=user["code"],role=user["role"],grade=user["grade"],auth_version=int(user["auth_version"] or 1),must_change_password=int(user["must_change_password"] or 0))
            if session["must_change_password"]:
                flash("يجب تغيير كلمة المرور المؤقتة قبل استخدام المنصة.", "warning")
                return redirect(url_for("self_change_password"))
            return redirect(url_for("dashboard"))
        flash("بيانات الدخول غير صحيحة.","danger")
    return render_template("login.html")

@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("index"))


@app.route("/change-password", methods=["GET", "POST"])
@login_required
def self_change_password():
    if request.method == "POST":
        current = request.form.get("current_password", "")
        new_password = request.form.get("new_password", "")
        confirm = request.form.get("confirm_password", "")
        user = db().execute("SELECT password FROM users WHERE id=?", (session["user_id"],)).fetchone()
        if not user or not check_password_hash(user["password"], current):
            flash("كلمة المرور الحالية غير صحيحة.", "danger")
        elif len(new_password) < 10:
            flash("كلمة المرور الجديدة يجب ألا تقل عن 10 أحرف.", "danger")
        elif new_password != confirm:
            flash("تأكيد كلمة المرور غير مطابق.", "danger")
        elif new_password == current:
            flash("اختر كلمة مرور مختلفة عن الحالية.", "danger")
        else:
            d = db()
            d.execute("UPDATE users SET password=?, must_change_password=0, auth_version=auth_version+1 WHERE id=?",
                      (generate_password_hash(new_password), session["user_id"]))
            d.commit()
            session.clear()
            flash("تم تغيير كلمة المرور. سجل الدخول مجددًا.", "success")
            return redirect(url_for("login"))
    return render_template_string("""
    {% extends "base.html" %}{% block content %}
    <section class="panel" style="max-width:620px;margin:30px auto;padding:24px">
      <h1>تغيير كلمة مرور حسابك</h1>
      <p>أدخل كلمة المرور الحالية ثم كلمة المرور الجديدة.</p>
      <form method="post" autocomplete="off"><input type="hidden" name="_csrf_token" value="{{ csrf_token }}">
        <label>كلمة المرور الحالية<input type="password" name="current_password" required autocomplete="current-password"></label>
        <label>كلمة المرور الجديدة<input type="password" name="new_password" minlength="10" required autocomplete="new-password"></label>
        <label>تأكيد كلمة المرور الجديدة<input type="password" name="confirm_password" minlength="10" required autocomplete="new-password"></label>
        <button class="btn" type="submit">حفظ التغيير</button>
      </form>
    </section>{% endblock %}
    """)

@app.route("/teacher/change-password", methods=["GET", "POST"])
@teacher_required
def change_password():
    if request.method == "POST":
        current = request.form.get("current_password", "")
        new_password = request.form.get("new_password", "")
        confirm = request.form.get("confirm_password", "")
        user = db().execute("SELECT password FROM users WHERE id=?", (session["user_id"],)).fetchone()
        if not user or not check_password_hash(user["password"], current):
            flash("كلمة المرور الحالية غير صحيحة.", "danger")
        elif len(new_password) < 10:
            flash("اجعل كلمة المرور الجديدة 10 أحرف على الأقل.", "danger")
        elif new_password != confirm:
            flash("تأكيد كلمة المرور غير مطابق.", "danger")
        elif new_password == current:
            flash("اختر كلمة مرور مختلفة عن الحالية.", "danger")
        else:
            d = db()
            d.execute("UPDATE users SET password=?, must_change_password=0, auth_version=auth_version+1 WHERE id=?",
                      (generate_password_hash(new_password), session["user_id"]))
            d.commit()
            session.clear()
            flash("تم تغيير كلمة المرور. سجل الدخول مرة أخرى.", "success")
            return redirect(url_for("login"))

    return render_template_string("""
    {% extends "base.html" %}{% block content %}
    <section class="panel" style="max-width:620px;margin:30px auto;padding:24px">
      <span class="eyebrow">ACCOUNT SECURITY</span><h1>تغيير كلمة مرور المدرس</h1>
      <p>بعد التغيير سيتم تسجيل خروج جميع الجلسات القديمة.</p>
      <form method="post" autocomplete="off"><input type="hidden" name="_csrf_token" value="{{ csrf_token }}">
        <label>كلمة المرور الحالية</label><input type="password" name="current_password" required autocomplete="current-password">
        <label>كلمة المرور الجديدة</label><input type="password" name="new_password" minlength="10" required autocomplete="new-password">
        <label>تأكيد كلمة المرور الجديدة</label><input type="password" name="confirm_password" minlength="10" required autocomplete="new-password">
        <button type="submit">حفظ كلمة المرور</button>
      </form>
    </section>{% endblock %}
    """)


@app.route("/api/notifications/poll")
@login_required
def poll_notifications():
    if session.get("role") != "student":
        return {"notifications": [], "unread": 0}
    after_id = max(0, request.args.get("after", 0, type=int))
    d = db()
    rows = d.execute(
        "SELECT id,title,body,link,created_at FROM notifications WHERE user_id=? AND id>? ORDER BY id ASC LIMIT 25",
        (session["user_id"], after_id)
    ).fetchall()
    unread = d.execute(
        "SELECT COUNT(*) FROM notifications WHERE user_id=? AND read_at IS NULL",
        (session["user_id"],)
    ).fetchone()[0]
    return {"notifications": [dict(row) for row in rows], "unread": int(unread or 0)}


@app.route("/notifications/<int:notification_id>/read", methods=["POST"])
@login_required
def mark_notification_read(notification_id):
    if session.get("role") != "student":
        abort(403)
    d = db()
    d.execute(
        "UPDATE notifications SET read_at=? WHERE id=? AND user_id=? AND read_at IS NULL",
        (datetime.now().isoformat(), notification_id, session["user_id"])
    )
    d.commit()
    return redirect(url_for("dashboard"))


@app.route("/dashboard")
@login_required
def dashboard():
    d=db()
    apply_expired_exam_tasks(d)
    if session["role"]=="teacher":
        students=d.execute("SELECT COUNT(*) n FROM users WHERE role='student'").fetchone()["n"]
        contents=d.execute("SELECT COUNT(*) n FROM content").fetchone()["n"]
        exams=d.execute("SELECT COUNT(*) n FROM exams").fetchone()["n"]
        recent=d.execute("""SELECT attempts.*, users.name,users.code,exams.title FROM attempts
            JOIN users ON users.id=attempts.user_id JOIN exams ON exams.id=attempts.exam_id
            ORDER BY submitted_at DESC LIMIT 10""").fetchall()
        pending_tasks=d.execute("""SELECT COUNT(*) n FROM task_assignments ta
            JOIN users u ON u.id=ta.user_id
            WHERE u.role='student' AND u.active=1 AND
            ((ta.item_type='exam' AND NOT EXISTS(SELECT 1 FROM attempts a WHERE a.exam_id=ta.item_id AND a.user_id=ta.user_id))
             OR (ta.item_type='content' AND NOT EXISTS(SELECT 1 FROM views v WHERE v.content_id=ta.item_id AND v.user_id=ta.user_id)))""").fetchone()["n"]
        return render_template("teacher_dashboard.html",students=students,contents=contents,exams=exams,recent=recent,pending_tasks=pending_tasks)
    content=d.execute("SELECT * FROM content WHERE grade=? ORDER BY created_at DESC",(session["grade"],)).fetchall()
    exams=d.execute("SELECT * FROM exams WHERE grade=? AND published=1 ORDER BY created_at DESC",(session["grade"],)).fetchall()
    notifications=d.execute("SELECT * FROM notifications WHERE user_id=? ORDER BY id DESC LIMIT 30",(session["user_id"],)).fetchall()
    results=d.execute("""SELECT attempts.*,exams.title FROM attempts JOIN exams ON exams.id=attempts.exam_id
                         WHERE user_id=? ORDER BY submitted_at DESC""",(session["user_id"],)).fetchall()
    tasks=d.execute("""SELECT ta.*, CASE WHEN ta.item_type='exam' THEN e.title ELSE c.title END AS title
        FROM task_assignments ta
        LEFT JOIN exams e ON ta.item_type='exam' AND e.id=ta.item_id
        LEFT JOIN content c ON ta.item_type='content' AND c.id=ta.item_id
        WHERE ta.user_id=? AND
        ((ta.item_type='exam' AND e.id IS NOT NULL AND NOT EXISTS(SELECT 1 FROM attempts a WHERE a.exam_id=ta.item_id AND a.user_id=ta.user_id))
         OR (ta.item_type='content' AND c.id IS NOT NULL AND NOT EXISTS(SELECT 1 FROM views v WHERE v.content_id=ta.item_id AND v.user_id=ta.user_id)))
        ORDER BY ta.created_at DESC""",(session["user_id"],)).fetchall()
    return render_template("student_dashboard.html",content=content,exams=exams,results=results,tasks=tasks,notifications=notifications)

@app.route("/teacher/content",methods=["GET","POST"])
@teacher_required
def manage_content():
    d=db()
    if request.method=="POST":
        title=request.form.get("title","").strip()
        desc=request.form.get("description","").strip()
        kind=request.form.get("kind","")
        grade=request.form.get("grade","")
        url=request.form.get("url","").strip()
        f=request.files.get("file")
        filename=None
        if f and f.filename:
            safe=secure_filename(f.filename)
            ext=safe.rsplit(".",1)[-1].lower() if "." in safe else ""
            if ext not in ALLOWED:
                flash("نوع الملف غير مسموح.","danger")
                return redirect(url_for("manage_content"))
            filename=secrets.token_hex(8)+"_"+safe
            f.save(os.path.join(UPLOAD_DIR,filename))
        if title and kind in KINDS and grade in GRADES and (url or filename):
            d.execute("INSERT INTO content(title,description,kind,grade,url,filename,created_at) VALUES(?,?,?,?,?,?,?)",
                      (title,desc,kind,grade,url,filename,datetime.now().isoformat()))
            d.commit()
            flash("تم نشر المحتوى للصف المحدد.","success")
        else: flash("أدخل العنوان والنوع والصف ورابطًا أو ملفًا.","danger")
        return redirect(url_for("manage_content"))
    items=d.execute("SELECT * FROM content ORDER BY created_at DESC").fetchall()
    return render_template("manage_content.html",items=items)

@app.route("/teacher/content/<int:item_id>/delete", methods=["POST"])
@teacher_required
def delete_content(item_id):
    d = db()
    item = d.execute(
        "SELECT * FROM content WHERE id=?", (item_id,)
    ).fetchone()

    if not item:
        flash("المحتوى غير موجود.", "danger")
        return redirect(url_for("manage_content"))

    filename = item["filename"]

    try:
        d.execute("BEGIN")
        d.execute("DELETE FROM views WHERE content_id=?", (item_id,))
        d.execute("DELETE FROM content WHERE id=?", (item_id,))
        d.commit()
    except Exception:
        d.rollback()
        app.logger.exception("Content deletion failed")
        flash("تعذر حذف المحتوى. لم يتم اعتماد الحذف.", "danger")
        return redirect(url_for("manage_content"))

    if filename:
        try:
            import os
            os.remove(os.path.join(UPLOAD_DIR, filename))
        except FileNotFoundError:
            pass
        except OSError:
            app.logger.exception("Could not remove uploaded file")

    flash("تم حذف المحتوى بنجاح.", "success")
    return redirect(url_for("manage_content"))

@app.route("/teacher/content/<int:item_id>/edit", methods=["GET", "POST"])
@teacher_required
def edit_content(item_id):
    d = db()
    item = d.execute("SELECT * FROM content WHERE id=?", (item_id,)).fetchone()
    if not item:
        abort(404)
    if request.method == "POST":
        title = request.form.get("title", "").strip()
        description = request.form.get("description", "").strip()
        kind = request.form.get("kind", "")
        grade = request.form.get("grade", "")
        url = request.form.get("url", "").strip()
        upload = request.files.get("file")
        new_filename = item["filename"]
        if upload and upload.filename:
            safe = secure_filename(upload.filename)
            ext = safe.rsplit(".", 1)[-1].lower() if "." in safe else ""
            if ext not in ALLOWED:
                flash("نوع الملف غير مسموح.", "danger")
                return redirect(url_for("edit_content", item_id=item_id))
            new_filename = secrets.token_hex(8) + "_" + safe
            upload.save(os.path.join(UPLOAD_DIR, new_filename))
        if not title or kind not in KINDS or grade not in GRADES or not (url or new_filename):
            if new_filename != item["filename"] and os.path.exists(os.path.join(UPLOAD_DIR, new_filename)):
                os.remove(os.path.join(UPLOAD_DIR, new_filename))
            flash("أكمل العنوان والنوع والصف، وأدخل رابطًا أو ارفع ملفًا.", "danger")
            return redirect(url_for("edit_content", item_id=item_id))
        d.execute("""UPDATE content SET title=?,description=?,kind=?,grade=?,url=?,filename=? WHERE id=?""",
                  (title, description, kind, grade, url, new_filename, item_id))
        d.commit()
        if item["filename"] and item["filename"] != new_filename:
            try: os.remove(os.path.join(UPLOAD_DIR, item["filename"]))
            except OSError: pass
        flash("تم تحديث المحتوى بنجاح.", "success")
        return redirect(url_for("manage_content"))
    return render_template("edit_content.html", item=item)


@app.route("/uploads/<path:filename>")
@login_required
def uploaded_file(filename):
    from flask import send_from_directory
    return send_from_directory(UPLOAD_DIR,filename,as_attachment=False)

@app.route("/content/<int:item_id>")
@login_required
def view_content(item_id):
    item=db().execute("SELECT * FROM content WHERE id=?",(item_id,)).fetchone()
    if not item: abort(404)
    if session["role"]!="teacher" and item["grade"]!=session["grade"]: abort(403)
    # Opening any content item counts as viewed for assigned-task tracking.
    db().execute("""INSERT INTO views(user_id,content_id,watched_seconds,last_seen) VALUES(?,?,0,?)
    ON CONFLICT(user_id,content_id) DO UPDATE SET last_seen=excluded.last_seen""",
    (session["user_id"],item_id,datetime.now().isoformat())); db().commit()
    return render_template("content_detail.html",item=item)

@app.route("/api/watch/<int:item_id>",methods=["POST"])
@login_required
def watch_ping(item_id):
    data=request.get_json(silent=True) or {}
    seconds=max(0,min(int(data.get("seconds",0)),60))
    d=db()
    item=d.execute("SELECT id,grade FROM content WHERE id=?",(item_id,)).fetchone()
    if not item: return {"ok":False},404
    if session["role"]!="teacher" and item["grade"]!=session["grade"]: return {"ok":False},403
    d.execute("""INSERT INTO views(user_id,content_id,watched_seconds,last_seen) VALUES(?,?,?,?)
    ON CONFLICT(user_id,content_id) DO UPDATE SET watched_seconds=watched_seconds+excluded.watched_seconds,last_seen=excluded.last_seen""",
    (session["user_id"],item_id,seconds,datetime.now().isoformat())); d.commit()
    return {"ok":True}

@app.route("/teacher/exams",methods=["GET","POST"])
@teacher_required
def manage_exams():
    d = db()

    if request.method == "POST":
        title = request.form.get("title", "").strip()
        grade = request.form.get("grade", "")
        desc = request.form.get("description", "").strip()

        try:
            duration = int(request.form.get("duration", 30))
            duration = max(1, min(duration, 240))
        except (ValueError, TypeError):
            duration = 30

        if request.form.get("import_json") == "1":
            upload = request.files.get("questions_json")
            if not upload or not upload.filename:
                flash("اختر ملف JSON أولاً.", "danger")
                return redirect(url_for("manage_exams"))
            if not upload.filename.lower().endswith(".json"):
                flash("يُسمح باستيراد ملفات .json فقط.", "danger")
                return redirect(url_for("manage_exams"))
            try:
                raw = upload.read(2 * 1024 * 1024 + 1)
                if len(raw) > 2 * 1024 * 1024:
                    raise ValueError("حجم ملف JSON أكبر من 2 ميجابايت.")
                data = json.loads(raw.decode("utf-8-sig"))
                if not isinstance(data, dict):
                    raise ValueError("يجب أن يحتوي الملف على كائن JSON رئيسي.")
                title = str(data.get("title", "")).strip()
                grade = str(data.get("grade", "")).strip()
                desc = str(data.get("description", "")).strip()
                duration = int(data.get("duration", 30))
                if not 1 <= duration <= 240:
                    raise ValueError("مدة الامتحان يجب أن تكون من 1 إلى 240 دقيقة.")
                imported = data.get("questions")
                if not isinstance(imported, list) or not imported:
                    raise ValueError("لم يتم العثور على قائمة أسئلة داخل الملف.")
                if len(imported) > 100:
                    raise ValueError("الحد الأقصى هو 100 سؤال في الامتحان الواحد.")
                bodies = []
                fields = {key: [] for key in ("a", "b", "c", "d", "correct", "points")}
                for index, item in enumerate(imported, 1):
                    if not isinstance(item, dict):
                        raise ValueError(f"بيانات السؤال رقم {index} غير صحيحة.")
                    choices = item.get("choices", item)
                    if isinstance(choices, list) and len(choices) == 4:
                        choices = dict(zip(("a", "b", "c", "d"), choices))
                    if not isinstance(choices, dict):
                        raise ValueError(f"اختيارات السؤال رقم {index} غير مكتملة.")
                    bodies.append(str(item.get("body", item.get("text", ""))).strip())
                    for key in ("a", "b", "c", "d"):
                        fields[key].append(str(choices.get(key, choices.get(key.upper(), ""))).strip())
                    fields["correct"].append(str(item.get("correct", "")).strip().lower())
                    fields["points"].append(str(item.get("points", 1)))
            except (UnicodeDecodeError, json.JSONDecodeError, ValueError, TypeError, OverflowError) as exc:
                flash("تعذر استيراد الملف: " + str(exc), "danger")
                return redirect(url_for("manage_exams"))
        else:
            bodies = request.form.getlist("q_body[]")
            fields = {
                key: request.form.getlist(f"q_{key}[]")
                for key in ("a", "b", "c", "d", "correct", "points")
            }

        if not title:
            flash("اكتب اسم الامتحان.", "danger")
            return redirect(url_for("manage_exams"))

        if grade not in GRADES:
            flash("اختر صفًا صحيحًا.", "danger")
            return redirect(url_for("manage_exams"))

        count = len(bodies)
        if count < 1 or count > 100:
            flash("يجب أن يحتوي الامتحان على سؤال واحد على الأقل وبحد أقصى 100 سؤال.", "danger")
            return redirect(url_for("manage_exams"))

        if any(len(values) != count for values in fields.values()):
            flash("هناك سؤال ناقص البيانات. راجع جميع الأسئلة.", "danger")
            return redirect(url_for("manage_exams"))

        prepared = []

        for i in range(count):
            body = bodies[i].strip()
            choices = [fields[k][i].strip() for k in ("a", "b", "c", "d")]
            correct = fields["correct"][i].strip()

            try:
                points = int(fields["points"][i])
            except (ValueError, TypeError):
                points = 0

            if not body or any(not x for x in choices):
                flash(f"أكمل نص السؤال وجميع الاختيارات في السؤال رقم {i + 1}.", "danger")
                return redirect(url_for("manage_exams"))

            if correct not in ("a", "b", "c", "d"):
                flash(f"حدد الإجابة الصحيحة للسؤال رقم {i + 1}.", "danger")
                return redirect(url_for("manage_exams"))

            if not 1 <= points <= 100:
                flash(f"درجة السؤال رقم {i + 1} يجب أن تكون من 1 إلى 100.", "danger")
                return redirect(url_for("manage_exams"))

            prepared.append((body, *choices, correct, points))

        try:
            with d:
                cur = d.execute(
                    """INSERT INTO exams
                    (title,description,grade,duration,published,created_at)
                    VALUES(?,?,?,?,1,?)""",
                    (title, desc, grade, duration, datetime.now().isoformat())
                )
                exam_id = cur.lastrowid

                for question in prepared:
                    d.execute(
                        """INSERT INTO questions
                        (exam_id,body,a,b,c,d,correct,points)
                        VALUES(?,?,?,?,?,?,?,?)""",
                        (exam_id, *question)
                    )

            flash(f"تم نشر الامتحان بنجاح، وعدد أسئلته {count} سؤالًا.", "success")

        except Exception:
            d.rollback()
            app.logger.exception("Exam creation failed")
            flash("حدث خطأ أثناء حفظ الامتحان. لم يتم اعتماد الحفظ.", "danger")

        return redirect(url_for("manage_exams"))

    exams = d.execute(
        """SELECT exams.*,
                  (SELECT COUNT(*) FROM questions WHERE questions.exam_id=exams.id) AS questions_count,
                  (SELECT COUNT(*) FROM attempts WHERE attempts.exam_id=exams.id) AS attempts_count
           FROM exams
           ORDER BY created_at DESC"""
    ).fetchall()

    return render_template("manage_exams.html", exams=exams)




@app.route("/teacher/exams/<int:exam_id>/edit", methods=["GET", "POST"])
@teacher_required
def edit_exam(exam_id):
    d = db()
    exam = d.execute("SELECT * FROM exams WHERE id=?", (exam_id,)).fetchone()
    if not exam:
        abort(404)
    questions = d.execute("SELECT * FROM questions WHERE exam_id=? ORDER BY id", (exam_id,)).fetchall()
    attempts_count = d.execute("SELECT COUNT(*) n FROM attempts WHERE exam_id=?", (exam_id,)).fetchone()["n"]
    if request.method == "POST":
        title = request.form.get("title", "").strip()
        description = request.form.get("description", "").strip()
        grade = request.form.get("grade", "")
        try: duration = int(request.form.get("duration", 30))
        except (ValueError, TypeError): duration = 0
        published = 1 if request.form.get("published") == "1" else 0
        if not title or grade not in GRADES or not 1 <= duration <= 240:
            flash("راجع اسم الامتحان والصف والمدة.", "danger")
            return redirect(url_for("edit_exam", exam_id=exam_id))
        bodies = request.form.getlist("q_body[]")
        fields = {key: request.form.getlist("q_"+key+"[]") for key in ("id","a","b","c","d","correct","points")}
        if any(len(v) != len(bodies) for v in fields.values()):
            flash("بيانات الأسئلة غير مكتملة.", "danger")
            return redirect(url_for("edit_exam", exam_id=exam_id))
        kept = []
        for i, body in enumerate(bodies):
            row_values = [fields[k][i].strip() for k in ("a","b","c","d")]
            qid = fields["id"][i].strip()
            if not body.strip() and not qid and not any(row_values):
                continue
            kept.append(i)
        bodies = [bodies[i] for i in kept]
        fields = {key: [values[i] for i in kept] for key, values in fields.items()}
        if not (1 <= len(bodies) <= 100):
            flash("يجب إدخال سؤال واحد على الأقل، مع استكمال بيانات كل سؤال.", "danger")
            return redirect(url_for("edit_exam", exam_id=exam_id))
        prepared=[]
        old_ids={str(q["id"]) for q in questions}
        submitted_ids=[x.strip() for x in fields["id"]]
        if len(set(submitted_ids)) != len(submitted_ids) or any(x and x not in old_ids for x in submitted_ids):
            flash("بيانات معرّفات الأسئلة غير صحيحة.", "danger")
            return redirect(url_for("edit_exam", exam_id=exam_id))
        if attempts_count and (set(x for x in submitted_ids if x) != old_ids or any(not x for x in submitted_ids)):
            flash("لا يمكن إضافة أو حذف أسئلة بعد وجود محاولات طلابية؛ يمكنك تعديل نصوص الأسئلة والاختيارات والدرجات مع الحفاظ على سجل النتائج.", "danger")
            return redirect(url_for("edit_exam", exam_id=exam_id))
        for i, body in enumerate(bodies):
            body=body.strip()
            choices=[fields[k][i].strip() for k in ("a","b","c","d")]
            correct=fields["correct"][i].strip().lower()
            try: points=int(fields["points"][i])
            except (ValueError,TypeError): points=0
            if not body or any(not c for c in choices) or correct not in ("a","b","c","d") or not 1 <= points <= 100:
                flash("تأكد من نص كل سؤال واختياراته وإجابته الصحيحة ودرجته.", "danger")
                return redirect(url_for("edit_exam", exam_id=exam_id))
            prepared.append((submitted_ids[i], body, *choices, correct, points))
        try:
            with d:
                d.execute("UPDATE exams SET title=?,description=?,grade=?,duration=?,published=? WHERE id=?",
                          (title,description,grade,duration,published,exam_id))
                submitted_set=set()
                for qid, body, a,b,c,choice_d,correct,points in prepared:
                    if qid:
                        submitted_set.add(qid)
                        d.execute("""UPDATE questions SET body=?,a=?,b=?,c=?,d=?,correct=?,points=? WHERE id=? AND exam_id=?""",
                                  (body,a,b,c,choice_d,correct,points,int(qid),exam_id))
                    else:
                        cur=d.execute("""INSERT INTO questions(exam_id,body,a,b,c,d,correct,points) VALUES(?,?,?,?,?,?,?,?)""",
                                      (exam_id,body,a,b,c,choice_d,correct,points))
                        submitted_set.add(str(cur.lastrowid))
                if not attempts_count:
                    for old_id in old_ids-submitted_set:
                        d.execute("DELETE FROM questions WHERE id=? AND exam_id=?", (int(old_id),exam_id))
            flash("تم حفظ تعديلات الامتحان وأسئلته.", "success")
            return redirect(url_for("manage_exams"))
        except Exception:
            d.rollback()
            app.logger.exception("Exam update failed")
            flash("تعذر حفظ التعديلات. لم يتم اعتمادها.", "danger")
            return redirect(url_for("edit_exam", exam_id=exam_id))
    return render_template("edit_exam.html", exam=exam, questions=questions, attempts_count=attempts_count)


@app.route("/teacher/exams/<int:exam_id>/preview")
@teacher_required
def preview_exam(exam_id):
    exam = db().execute("SELECT * FROM exams WHERE id=?", (exam_id,)).fetchone()
    if not exam:
        abort(404)
    questions = db().execute("SELECT * FROM questions WHERE exam_id=? ORDER BY sort_order,id", (exam_id,)).fetchall()
    return render_template_string("""{% extends 'base.html' %}{% block content %}
    <h1>معاينة الامتحان: {{ exam.title }}</h1><p>{{ exam.grade }} · {{ exam.duration }} دقيقة · {{ 'منشور' if exam.published else 'مخفي' }}</p>
    {% for q in questions %}<section class='panel'><h3>{{ loop.index }}. {{ q.body }}</h3>
    {% for key in ['a','b','c','d'] %}<p>{{ key|upper }} — {{ q[key] }}</p>{% endfor %}<small>الدرجة: {{ q.points }}</small></section>{% else %}<p>لا توجد أسئلة.</p>{% endfor %}
    <a class='btn' href='{{ url_for("edit_exam",exam_id=exam.id) }}'>تعديل الامتحان</a>{% endblock %}""", exam=exam, questions=questions)

@app.route("/teacher/exams/<int:exam_id>/delete", methods=["POST"])
@teacher_required
def delete_exam(exam_id):
    d = db()
    exam = d.execute(
        "SELECT id, title FROM exams WHERE id=?",
        (exam_id,)
    ).fetchone()

    if not exam:
        flash("الامتحان المطلوب غير موجود.", "danger")
        return redirect(url_for("manage_exams"))

    attempts_count = d.execute("SELECT COUNT(*) FROM attempts WHERE exam_id=?", (exam_id,)).fetchone()[0]
    if attempts_count:
        flash("لا يمكن حذف امتحان له محاولات مسجلة حتى لا تضيع نتائج الطلاب. يمكنك إخفاؤه من التعديل.", "danger")
        return redirect(url_for("manage_exams"))
    try:
        # Delete only exams with no attempts; historical results are never erased.
        with d:
            d.execute("DELETE FROM questions WHERE exam_id=?", (exam_id,))
            d.execute("DELETE FROM exams WHERE id=?", (exam_id,))

        flash(
            f"تم حذف امتحان «{exam['title']}» وأسئلته ومحاولاته ونتائجه المرتبطة به.",
            "success"
        )
    except Exception:
        d.rollback()
        app.logger.exception("Exam deletion failed")
        flash("تعذر حذف الامتحان. لم يتم اعتماد الحذف.", "danger")

    return redirect(url_for("manage_exams"))

@app.route("/exam/<int:exam_id>",methods=["GET","POST"])
@login_required
def take_exam(exam_id):
    d=db()
    apply_expired_exam_tasks(d)
    exam=d.execute("SELECT * FROM exams WHERE id=?",(exam_id,)).fetchone()
    if not exam or (session["role"]!="teacher" and (exam["grade"]!=session["grade"] or not exam["published"])): abort(404)
    if session["role"]=="teacher": abort(403)
    
    existing=d.execute("SELECT id FROM attempts WHERE exam_id=? AND user_id=?",(exam_id,session["user_id"])).fetchone()
    if existing:
        flash("لقد سلمت هذا الامتحان من قبل. تم حفظ نتيجتك.","info")
        return redirect(url_for("dashboard"))

    qs=d.execute("SELECT * FROM questions WHERE exam_id=? ORDER BY id",(exam_id,)).fetchall()

    if request.method=="POST":
        score=0
        total=sum(q["points"] for q in qs)
        graded=[]

        for q in qs:
            ans=request.form.get("q_"+str(q["id"]),"")
            ok=(ans==q["correct"])
            if ok:
                score+=q["points"]
            graded.append((q["id"],ans,int(ok)))

        cur=d.execute(
            "INSERT INTO attempts(exam_id,user_id,score,total,submitted_at) VALUES(?,?,?,?,?)",
            (exam_id,session["user_id"],score,total,datetime.now().isoformat())
        )
        aid=cur.lastrowid

        for qid,ans,ok in graded:
            d.execute(
                "INSERT INTO answers(attempt_id,question_id,answer,is_correct) VALUES(?,?,?,?)",
                (aid,qid,ans,ok)
            )

        d.commit()
        return render_template(
            "exam_result.html",
            exam=exam,
            score=score,
            total=total,
            code=session["code"]
        )

    return render_template("take_exam.html",exam=exam,questions=qs)


@app.route("/teacher/tasks", methods=["GET", "POST"])
@teacher_required
def teacher_tasks():
    d = db()
    if request.method == "POST":
        item_type = request.form.get("item_type", "")
        try:
            item_id = int(request.form.get("item_id", "0"))
        except (TypeError, ValueError):
            item_id = 0
        message = request.form.get("message", "").strip()
        due_at = None
        if item_type == "exam":
            raw_due = request.form.get("due_at", "").strip()
            try:
                due_at = datetime.fromisoformat(raw_due).replace(second=0, microsecond=0).isoformat(timespec="seconds")
            except (TypeError, ValueError):
                flash("حدد موعدًا نهائيًا صحيحًا للامتحان.", "danger")
                return redirect(url_for("teacher_tasks"))
            if datetime.fromisoformat(due_at) <= datetime.now(ZoneInfo('Africa/Cairo')).replace(tzinfo=None):
                flash("يجب أن يكون الموعد النهائي في المستقبل.", "danger")
                return redirect(url_for("teacher_tasks"))
        if item_type == "exam":
            item = d.execute("SELECT id,title,grade FROM exams WHERE id=?", (item_id,)).fetchone()
        elif item_type == "content":
            item = d.execute("SELECT id,title,grade FROM content WHERE id=?", (item_id,)).fetchone()
        else:
            item = None
        if not item:
            flash("اختر امتحانًا أو محتوى صحيحًا.", "danger")
        else:
            if not message:
                message = "مطلوب منك أداء هذا الامتحان." if item_type == "exam" else "مطلوب منك مشاهدة هذا المحتوى."
            students_rows = d.execute("SELECT id FROM users WHERE role='student' AND active=1 AND grade=?", (item["grade"],)).fetchall()
            added = 0
            now = datetime.now().isoformat()
            for student in students_rows:
                if item_type == "exam":
                    done = d.execute("SELECT 1 FROM attempts WHERE exam_id=? AND user_id=? LIMIT 1", (item_id, student["id"])).fetchone()
                else:
                    done = d.execute("SELECT 1 FROM views WHERE content_id=? AND user_id=? LIMIT 1", (item_id, student["id"])).fetchone()
                if not done:
                    task_cur = d.execute("INSERT INTO task_assignments(user_id,item_type,item_id,message,created_at,due_at) VALUES(?,?,?,?,?,?)",
                              (student["id"], item_type, item_id, message, now, due_at))
                    task_link = f"/exam/{item_id}" if item_type == "exam" else f"/content/{item_id}"
                    d.execute(
                        "INSERT INTO notifications(user_id,task_id,title,body,link,created_at) VALUES(?,?,?,?,?,?)",
                        (student["id"], task_cur.lastrowid, "تكليف جديد: " + item["title"], message, task_link, now)
                    )
                    added += 1
            d.commit()
            flash(f"تم إرسال التكليف إلى {added} طالب لم يُكملوا المطلوب من صف {item['grade']}.", "success" if added else "info")
        return redirect(url_for("teacher_tasks"))

    content_rows = d.execute("SELECT id,title,grade FROM content ORDER BY created_at DESC").fetchall()
    exam_rows = d.execute("SELECT id,title,grade FROM exams ORDER BY created_at DESC").fetchall()
    apply_expired_exam_tasks(d)
    rows = d.execute("""SELECT ta.*,u.name,u.code,u.grade,
        CASE WHEN ta.item_type='exam' THEN e.title ELSE c.title END AS title,
        CASE WHEN ta.item_type='exam' THEN EXISTS(SELECT 1 FROM attempts a WHERE a.exam_id=ta.item_id AND a.user_id=ta.user_id)
             ELSE EXISTS(SELECT 1 FROM views v WHERE v.content_id=ta.item_id AND v.user_id=ta.user_id) END AS completed,
        CASE WHEN ta.item_type='exam' AND ta.due_at IS NOT NULL
             AND EXISTS(SELECT 1 FROM attempts az WHERE az.exam_id=ta.item_id AND az.user_id=ta.user_id
                        AND az.score=0 AND az.submitted_at=ta.due_at)
             THEN 1 ELSE 0 END AS expired_zero
        FROM task_assignments ta JOIN users u ON u.id=ta.user_id
        LEFT JOIN exams e ON ta.item_type='exam' AND e.id=ta.item_id
        LEFT JOIN content c ON ta.item_type='content' AND c.id=ta.item_id
        ORDER BY ta.created_at DESC LIMIT 250""").fetchall()
    return render_template("teacher_tasks.html", content_rows=content_rows, exam_rows=exam_rows, rows=rows, now_iso=datetime.now(ZoneInfo("Africa/Cairo")).replace(tzinfo=None).isoformat(timespec="minutes"))


@app.route("/teacher/results")
@teacher_required
def results():
    d = db()
    apply_expired_exam_tasks(d)
    rows=d.execute("""
        SELECT attempts.*,users.name,users.code,users.grade,exams.title
        FROM attempts
        JOIN users ON users.id=attempts.user_id
        JOIN exams ON exams.id=attempts.exam_id
        ORDER BY submitted_at DESC
    """).fetchall()
    return render_template("results.html",rows=rows)


@app.route("/teacher/students")
@teacher_required
def students():
    rows=db().execute("""
        SELECT users.*,
        (SELECT COUNT(*) FROM attempts WHERE attempts.user_id=users.id) attempts_count,
        (SELECT COUNT(*) FROM views WHERE views.user_id=users.id) viewed_count
        FROM users
        WHERE role='student'
        ORDER BY created_at DESC
    """).fetchall()
    return render_template("students.html",rows=rows)


@app.route("/teacher/accounts", methods=["GET", "POST"])
@teacher_required
def accounts():
    d = db()
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        username = request.form.get("username", "").strip().lower()
        password = request.form.get("password", "")
        role = request.form.get("role", "student")
        grade = request.form.get("grade", "")
        if not name or not username or len(password) < 10 or role not in ("student", "teacher") or (role == "student" and grade not in GRADES):
            flash("أكمل البيانات، واجعل كلمة المرور 10 أحرف على الأقل.", "danger")
        else:
            code = "J" + "".join(secrets.choice(string.digits) for _ in range(8))
            try:
                d.execute("INSERT INTO users(code,name,username,password,role,grade,created_at,must_change_password,active) VALUES(?,?,?,?,?,?,?,?,1)",
                          (code,name,username,generate_password_hash(password),role,grade if role == "student" else "",datetime.now().isoformat(),1))
                d.commit()
                flash("تم إنشاء الحساب. كلمة المرور المدخلة مؤقتة ويجب تغييرها عند أول دخول. الكود: " + code, "success")
            except sqlite3.IntegrityError:
                d.rollback(); flash("اسم المستخدم موجود بالفعل.", "danger")
        return redirect(url_for("accounts"))
    q = request.args.get("q", "").strip()
    sql = "SELECT id,name,username,code,role,grade,created_at,active FROM users"
    params = []
    if q:
        like = "%" + q + "%"
        sql += " WHERE name LIKE ? OR username LIKE ? OR code LIKE ? OR grade LIKE ?"
        params = [like, like, like, like]
    sql += " ORDER BY role,created_at DESC"
    rows = d.execute(sql, params).fetchall()
    return render_template("accounts.html", rows=rows, q=q)

@app.route("/teacher/accounts/<int:user_id>/edit", methods=["GET", "POST"])
@teacher_required
def edit_account(user_id):
    d = db()
    target = d.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
    if not target:
        abort(404)
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        username = request.form.get("username", "").strip().lower()
        role = request.form.get("role", "student")
        grade = request.form.get("grade", "")
        if not name or not username or role not in ("student", "teacher") or (role == "student" and grade not in GRADES):
            flash("راجع الاسم واسم المستخدم والصف.", "danger")
        elif target["id"] == session["user_id"] and role != "teacher":
            flash("لا يمكن تغيير نوع حسابك الحالي إلى طالب.", "danger")
        else:
            try:
                d.execute("UPDATE users SET name=?,username=?,role=?,grade=?,auth_version=auth_version+1 WHERE id=?",
                          (name,username,role,grade if role == "student" else "",user_id))
                d.commit()
                flash("تم تحديث بيانات الحساب.", "success")
                return redirect(url_for("accounts"))
            except sqlite3.IntegrityError:
                d.rollback(); flash("اسم المستخدم مستخدم بالفعل.", "danger")
    return render_template("edit_account.html", account=target)

@app.route("/teacher/accounts/<int:user_id>/toggle", methods=["POST"])
@teacher_required
def toggle_account(user_id):
    d = db()
    target = d.execute("SELECT id,name,role,active FROM users WHERE id=?", (user_id,)).fetchone()
    if not target:
        abort(404)
    if target["id"] == session["user_id"]:
        flash("لا يمكنك إيقاف حسابك الحالي.", "danger")
    else:
        new_active = 0 if target["active"] else 1
        d.execute("UPDATE users SET active=?, auth_version=auth_version+1 WHERE id=?", (new_active,user_id))
        d.commit()
        flash(("تم إيقاف" if not new_active else "تم تفعيل") + " الحساب: " + target["name"], "success")
    return redirect(url_for("accounts"))


@app.route("/teacher/accounts/<int:user_id>/password", methods=["POST"])
@teacher_required
def teacher_reset_account_password(user_id):
    new_password = request.form.get("new_password", "")
    confirm = request.form.get("confirm_password", "")
    if len(new_password) < 10:
        flash("كلمة المرور يجب ألا تقل عن 10 أحرف.", "danger")
    elif new_password != confirm:
        flash("تأكيد كلمة المرور غير مطابق.", "danger")
    else:
        d = db()
        target = d.execute("SELECT id,name FROM users WHERE id=?", (user_id,)).fetchone()
        if not target:
            flash("الحساب غير موجود.", "danger")
        else:
            d.execute("UPDATE users SET password=?, must_change_password=1, auth_version=auth_version+1 WHERE id=?",
                      (generate_password_hash(new_password), user_id))
            d.commit()
            flash("تم تعيين كلمة مرور مؤقتة للحساب وإجباره على تغييرها عند الدخول التالي: " + target["name"], "success")
    return redirect(url_for("accounts"))


@app.route("/teacher/views")
@teacher_required
def views():
    rows=db().execute("""
        SELECT views.*,users.name,users.code,content.title
        FROM views
        JOIN users ON users.id=views.user_id
        JOIN content ON content.id=views.content_id
        ORDER BY last_seen DESC
    """).fetchall()
    return render_template("views.html",rows=rows)


@app.route("/teacher/download-database")
@teacher_required
def download_database():
    import tempfile
    from flask import send_file

    if not os.path.isfile(DB_PATH):
        abort(404)

    backup_path=None

    try:
        fd,backup_path=tempfile.mkstemp(suffix=".db")
        os.close(fd)

        source=sqlite3.connect(DB_PATH)
        target=sqlite3.connect(backup_path)

        try:
            source.backup(target)
        finally:
            target.close()
            source.close()

        response=send_file(
            backup_path,
            as_attachment=True,
            download_name="JOKER-Database-Backup.db",
            mimetype="application/vnd.sqlite3"
        )

        response.call_on_close(
            lambda: os.path.exists(backup_path) and os.remove(backup_path)
        )

        return response

    except Exception:
        if backup_path and os.path.exists(backup_path):
            os.remove(backup_path)
        app.logger.exception("Database backup failed")
        abort(500)


@app.errorhandler(403)
def forbidden(e):
    return render_template(
        "error.html",
        message="ليس لديك صلاحية للوصول إلى هذه الصفحة."
    ),403


@app.errorhandler(404)
def missing(e):
    return render_template(
        "error.html",
        message="الصفحة غير موجودة."
    ),404


init_db()

if __name__=="__main__":
    app.run(
        host="0.0.0.0",
        port=int(os.environ.get("PORT",5000)),
        debug=False
    )
