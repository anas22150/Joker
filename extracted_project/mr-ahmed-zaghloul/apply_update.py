from pathlib import Path
from datetime import datetime
import re
import shutil
import py_compile
import zipfile
import sys

root = Path.cwd()
app = root / "app.py"
template = root / "templates" / "manage_exams.html"

if not app.exists() or not template.exists():
    sys.exit("خطأ: ملفات المشروع غير موجودة في المجلد الحالي.")

# نسخة احتياطية خارج المشروع
stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
backup = Path.home() / f"JOKER_BACKUP_{stamp}"
backup.mkdir(parents=True)
shutil.copy2(app, backup / "app.py")
shutil.copy2(template, backup / "manage_exams.html")

source = app.read_text(encoding="utf-8")

# تحديث الصفوف
grades = '''GRADES = [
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
]'''

source, n = re.subn(
    r'GRADES\s*=\s*\[.*?\]',
    lambda m: grades,
    source,
    count=1,
    flags=re.S
)
if n != 1:
    sys.exit("لم أستطع تحديد قائمة الصفوف. لم يكتمل التحديث.")

# إصلاح إنشاء الامتحانات والأسئلة
route = r'''@app.route("/teacher/exams",methods=["GET","POST"])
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
        "SELECT * FROM exams ORDER BY created_at DESC"
    ).fetchall()

    return render_template("manage_exams.html", exams=exams)
'''

start = source.find('@app.route("/teacher/exams"')
end = source.find('@app.route("/exam/', start)

if start < 0 or end < 0:
    sys.exit("لم أستطع تحديد مكان دالة الامتحانات. لم يكتمل التحديث.")

source = source[:start] + route + "\n\n" + source[end:]
app.write_text(source, encoding="utf-8")

# واجهة إدارة الامتحانات
html = r'''{% extends "base.html" %}
{% block content %}
<span class="eyebrow">EXAM BUILDER</span>
<h1>إنشاء امتحان إلكتروني</h1>

<form class="panel" method="post" id="examForm">
    <div class="formgrid">
        <label>اسم الامتحان
            <input name="title" required>
        </label>

        <label>الصف
            <select name="grade" required>
                {% for g in grades %}
                <option value="{{ g }}">{{ g }}</option>
                {% endfor %}
            </select>
        </label>

        <label>المدة بالدقائق
            <input type="number" name="duration" value="30" min="1" max="240" required>
        </label>

        <label>وصف الامتحان
            <input name="description">
        </label>
    </div>

    <div style="display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap;margin:20px 0">
        <h2 style="margin:0">أسئلة الامتحان</h2>
        <strong id="questionCount">عدد الأسئلة: 0 / 100</strong>
    </div>

    <div id="questions"></div>

    <div style="display:flex;gap:10px;flex-wrap:wrap;margin-top:18px">
        <button type="button" class="btn ghost" id="addQuestionBtn" onclick="addQuestion()">
            ＋ إضافة سؤال
        </button>
        <button type="submit" class="btn">حفظ ونشر الامتحان</button>
    </div>
</form>

<h2>الامتحانات الحالية</h2>
<div class="cards">
    {% for e in exams %}
    <article class="card">
        <span class="tag">{{ e.grade }}</span>
        <h3>{{ e.title }}</h3>
        <p>{{ e.duration }} دقيقة</p>
    </article>
    {% else %}
    <p>لا توجد امتحانات حتى الآن.</p>
    {% endfor %}
</div>

<script>
let count = 0;

function updateCount() {
    const total = document.querySelectorAll(".question-item").length;
    document.getElementById("questionCount").textContent =
        "عدد الأسئلة: " + total + " / 100";

    document.getElementById("addQuestionBtn").disabled = total >= 100;

    document.querySelectorAll(".question-item").forEach((item, index) => {
        item.querySelector(".question-number").textContent =
            "السؤال " + (index + 1);
    });
}

function addQuestion() {
    const container = document.getElementById("questions");

    if (container.querySelectorAll(".question-item").length >= 100) {
        alert("وصلت إلى الحد الأقصى وهو 100 سؤال.");
        return;
    }

    count++;

    const section = document.createElement("section");
    section.className = "question panel question-item";
    section.style.marginTop = "16px";

    section.innerHTML = `
        <div style="display:flex;justify-content:space-between;align-items:center;gap:10px">
            <h3 class="question-number">السؤال ${count}</h3>
            <button type="button" class="btn ghost delete-question"
                style="color:#c62828" onclick="removeQuestion(this)">
                حذف السؤال
            </button>
        </div>

        <label>نص السؤال
            <textarea name="q_body[]" required></textarea>
        </label>

        <div class="formgrid">
            <label>الاختيار A
                <input name="q_a[]" required>
            </label>
            <label>الاختيار B
                <input name="q_b[]" required>
            </label>
            <label>الاختيار C
                <input name="q_c[]" required>
            </label>
            <label>الاختيار D
                <input name="q_d[]" required>
            </label>
            <label>الإجابة الصحيحة
                <select name="q_correct[]" required>
                    <option value="a">A</option>
                    <option value="b">B</option>
                    <option value="c">C</option>
                    <option value="d">D</option>
                </select>
            </label>
            <label>درجة السؤال
                <input type="number" name="q_points[]" value="1"
                    min="1" max="100" required>
            </label>
        </div>
    `;

    container.appendChild(section);
    updateCount();
}

function removeQuestion(button) {
    const items = document.querySelectorAll(".question-item");

    if (items.length <= 1) {
        alert("يجب أن يحتوي الامتحان على سؤال واحد على الأقل.");
        return;
    }

    button.closest(".question-item").remove();
    updateCount();
}

document.getElementById("examForm").addEventListener("submit", function(event) {
    const questions = document.querySelectorAll(".question-item");

    if (questions.length < 1 || questions.length > 100) {
        event.preventDefault();
        alert("أضف سؤالًا واحدًا على الأقل، وبحد أقصى 100 سؤال.");
    }
});

addQuestion();
</script>
{% endblock %}
'''

template.write_text(html, encoding="utf-8")

# فحص syntax
try:
    py_compile.compile(str(app), doraise=True)
except Exception as e:
    shutil.copy2(backup / "app.py", app)
    shutil.copy2(backup / "manage_exams.html", template)
    sys.exit(f"فشل فحص Python وتمت استعادة الملفات الاحتياطية: {e}")

# إنشاء ZIP دون ملفات البيانات
output = Path.home() / "storage" / "downloads" / "JOKER-Premium-Exam-Update.zip"
output.parent.mkdir(parents=True, exist_ok=True)

excluded = {".data", ".git", "__pycache__", ".venv", "venv"}
with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as z:
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        relative = path.relative_to(root)
        if any(part in excluded for part in relative.parts):
            continue
        if path.name == "apply_update.py":
            continue
        z.write(path, relative.as_posix())

print("\nتم تحديث ملفات JOKER بنجاح.")
print("نسخة الملفات القديمة:", backup)
print("ملف التحديث:", output)
print("قاعدة بيانات الطلاب لم يتم تعديلها.")
