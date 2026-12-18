# JOKER — منصة تعليم اللغة الإنجليزية

حزمة جاهزة للاستيراد على noconfig (Python + Flask).

## بيانات دخول المدرس الأولية
- Username: `Joker123`
- Password: `Joker123`

يُنشأ حساب المدرس تلقائياً عند أول تشغيل إذا لم يكن موجوداً. إذا كانت قاعدة البيانات تحتوي بالفعل على حساب مدرس بنفس الاسم، فلن تُستبدل كلمة مروره تلقائياً.

## النشر على noconfig
1. افتح https://noconfig.app/ وأنشئ حساباً.
2. اختر **New project** ثم **Import from ZIP** (أو استورد المشروع من GitHub بعد رفع محتويات هذا الملف).
3. ارفع ملف ZIP كما هو، أو فك ضغطه وارفع محتويات المجلد بحيث يكون `app.py` في جذر المشروع.
4. تأكد من وجود `requirements.txt` بجوار `app.py`.
5. المنصة تتعرف على Flask وتشغل `app.py` وتوفر متغير `PORT` تلقائياً.
6. انتظر تثبيت Flask وبدء التشغيل، ثم افتح رابط الموقع الذي تنشئه المنصة.

## حفظ البيانات والملفات
قاعدة البيانات وملفات الطلاب والمحتوى تُحفظ داخل `.data/`:
- `.data/joker.db`
- `.data/uploads/`
- `.data/secret_key`

توضح وثائق noconfig أن مجلد `.data/` يبقى محفوظاً عبر إيقاف التطبيق المؤقت وإعادة تشغيله. لا تحذف هذا المجلد ولا تستبدله عند تحديث ملفات المشروع.

## حدود الخطة المجانية
الخطة المجانية ليست استضافة مدى الحياة مضمونة: التطبيق ينام بعد 5 دقائق دون زيارات ثم يستيقظ عند زيارة جديدة، وحدودها 256MB RAM و50% CPU و2GB تخزين للمشروع، وحتى 5 تطبيقات نشطة في الوقت نفسه. شروط المنصة وحدودها قد تتغير.

## ملاحظات أمان مهمة
- كلمة المرور الافتراضية سهلة التخمين؛ غيّرها بعد أول دخول قبل إرسال الرابط للطلاب.
- اجعل كود المشروع خاصاً إن أمكن، ولا تضع كلمات مرور أو مفاتيح سرية في ملفات المشروع العامة.
- احتفظ بنسخة احتياطية دورية من `.data/`، فهي تحتوي قاعدة البيانات والملفات المرفوعة.
- هذه نسخة تأسيسية تعليمية وليست مراجعة أمنية كاملة لنظام تجاري كبير.

## المتطلبات
Python 3.11+، Flask، SQLite (مضمنة مع Python).

## Required teacher assignments (December 2026)
- The teacher dashboard now links to **التكليفات والتنبيهات الإلزامية**.
- Teachers can select an exam or content item. The app sends an in-app task notification to active students in that item's grade who have not completed it yet.
- Exam tasks are completed when the student submits an attempt. Content tasks are completed when the student opens the content page.
- Students see pending tasks on their dashboard; completed tasks disappear from the pending list. Teachers can review the task history and completion status.
- The `task_assignments` table is created automatically with a safe `CREATE TABLE IF NOT EXISTS` migration. Existing users, content, exams, attempts, answers, and views are not replaced.
