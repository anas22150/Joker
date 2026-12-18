with open('/app/app.py', 'r') as f:
    content = f.read()

old_block = '''    if session["role"]=="teacher": abort(403)
    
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

return render_template("take_exam.html",exam=exam,questions=qs)'''

new_block = '''    if session["role"]=="teacher": abort(403)
    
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

    return render_template("take_exam.html",exam=exam,questions=qs)'''

if old_block in content:
    content = content.replace(old_block, new_block)
    with open('/app/app.py', 'w') as f:
        f.write(content)
    print("Fixed!")
else:
    print("Block not found")
