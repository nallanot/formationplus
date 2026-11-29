import os, sys, secrets, csv, io
from functools import wraps
from flask import Flask, render_template, request, session, redirect, url_for, abort, flash, Response
from werkzeug.security import generate_password_hash, check_password_hash
import psycopg
from psycopg.rows import dict_row
app=Flask(__name__)
app.config.update(SECRET_KEY=os.environ['SECRET_KEY'],SESSION_COOKIE_HTTPONLY=True,SESSION_COOKIE_SAMESITE='Lax',SESSION_COOKIE_SECURE=os.getenv('COOKIE_SECURE','1')=='1')
def db():
    return psycopg.connect(host='db',dbname='formation',user='formation',password=os.environ['DB_PASSWORD'],row_factory=dict_row)
def init():
    with db() as c:
        c.execute(open('schema.sql').read())
        c.execute("INSERT INTO users(login,password,role,unit) VALUES(%s,%s,'rh','Ressources humaines') ON CONFLICT(login) DO NOTHING",('admin',generate_password_hash(os.environ['ADMIN_PASSWORD'])))
@app.before_request
def csrf():
    if 'csrf' not in session: session['csrf']=secrets.token_hex(32)
    if request.method=='POST' and not secrets.compare_digest(session['csrf'],request.form.get('csrf','')): abort(400)
def auth(rh=False):
    def deco(f):
        @wraps(f)
        def wrapped(*a,**k):
            if not session.get('uid'): return redirect(url_for('login'))
            if rh and session.get('role')!='rh': abort(403)
            return f(*a,**k)
        return wrapped
    return deco
@app.route('/login',methods=['GET','POST'])
def login():
    if request.method=='POST':
        with db() as c: u=c.execute('SELECT * FROM users WHERE login=%s',(request.form['login'],)).fetchone()
        if u and check_password_hash(u['password'],request.form['password']):
            session.clear(); session.update(uid=u['id'],role=u['role'],unit=u['unit'],login=u['login']); return redirect('/')
        flash('Identifiants invalides')
    return render_template('login.html')
@app.post('/logout')
def logout():
    session.clear(); return redirect('/login')
@app.get('/health')
def health(): return 'ok'
@app.get('/')
@app.get('/page/<page>')
@auth()
def index(page='dashboard'):
    rh=session['role']=='rh'
    if page in ('users','campaigns','approvals') and not rh: abort(403)
    with db() as c:
        courses=c.execute('SELECT * FROM courses ORDER BY title').fetchall()
        campaigns=c.execute('SELECT * FROM campaigns ORDER BY starts DESC').fetchall()
        proposals=c.execute('SELECT p.*,u.unit FROM proposals p JOIN users u ON u.id=p.user_id WHERE %s OR p.user_id=%s ORDER BY p.created DESC',(rh,session['uid'])).fetchall()
        demands=c.execute('SELECT d.*,co.title,co.hours,ca.title AS campaign,u.unit FROM demands d JOIN courses co ON co.id=d.course_id JOIN campaigns ca ON ca.id=d.campaign_id JOIN users u ON u.id=d.user_id WHERE %s OR d.user_id=%s',(rh,session['uid'])).fetchall()
        users=c.execute('SELECT id,login,role,unit FROM users ORDER BY login').fetchall() if rh else []
    cats=['c1','c2','c3','c4','cadres','autres']
    totals=[sum(d[k] for d in demands) for k in cats]
    return render_template('index.html',page=page,rh=rh,courses=courses,campaigns=campaigns,proposals=proposals,demands=demands,users=users,cats=cats,totals=totals,total=sum(totals),pending=sum(p['status']=='En attente' for p in proposals))
@app.post('/proposal')
@auth()
def proposal():
    with db() as c: c.execute('INSERT INTO proposals(user_id,title,domain,hours,reason) VALUES(%s,%s,%s,%s,%s)',(session['uid'],request.form['title'].strip(),request.form['domain'],request.form['hours'],request.form['reason']))
    return redirect('/page/propose')
@app.post('/decision/<int:id>')
@auth(True)
def decision(id):
    with db() as c:
        p=c.execute("SELECT * FROM proposals WHERE id=%s AND status='En attente' FOR UPDATE",(id,)).fetchone()
        if not p: abort(404)
        approved=request.form['decision']=='approve'
        if approved: c.execute('INSERT INTO courses(title,domain,hours) VALUES(%s,%s,%s) ON CONFLICT(title) DO NOTHING',(p['title'],p['domain'],p['hours']))
        c.execute('UPDATE proposals SET status=%s,comment=%s WHERE id=%s',('Approuvée' if approved else 'Refusée',request.form.get('comment',''),id))
    return redirect('/page/approvals')
@app.post('/course')
@auth(True)
def course():
    with db() as c: c.execute('INSERT INTO courses(title,domain,hours) VALUES(%s,%s,%s) ON CONFLICT(title) DO NOTHING',(request.form['title'],request.form['domain'],request.form['hours']))
    return redirect('/page/catalog')
@app.post('/campaign')
@auth(True)
def campaign():
    with db() as c: c.execute('INSERT INTO campaigns(title,starts,ends) VALUES(%s,%s,%s)',(request.form['title'],request.form['starts'],request.form['ends']))
    return redirect('/page/campaigns')
@app.post('/campaign/<int:id>')
@auth(True)
def toggle(id):
    with db() as c: c.execute('UPDATE campaigns SET active=NOT active WHERE id=%s',(id,))
    return redirect('/page/campaigns')
@app.post('/user')
@auth(True)
def user():
    if len(request.form['password'])<12: abort(400)
    with db() as c: c.execute('INSERT INTO users(login,password,role,unit) VALUES(%s,%s,%s,%s)',(request.form['login'],generate_password_hash(request.form['password']),request.form['role'],request.form['unit']))
    return redirect('/page/users')
@app.post('/demand')
@auth()
def demand():
    if session['role']!='manager': abort(403)
    campaign=int(request.form['campaign'])
    with db() as c:
        if not c.execute('SELECT id FROM campaigns WHERE id=%s AND active AND CURRENT_DATE BETWEEN starts AND ends FOR SHARE',(campaign,)).fetchone(): abort(400)
        for co in c.execute('SELECT id FROM courses WHERE active').fetchall():
            keys=[f"{co['id']}_{k}" for k in ('c1','c2','c3','c4','cadres','autres')]
            if not all(k in request.form for k in keys): continue
            values=[int(request.form[k]) for k in keys]
            if any(v<0 or v>100000 for v in values): abort(400)
            c.execute('INSERT INTO demands(user_id,course_id,campaign_id,c1,c2,c3,c4,cadres,autres) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(user_id,course_id,campaign_id) DO UPDATE SET c1=excluded.c1,c2=excluded.c2,c3=excluded.c3,c4=excluded.c4,cadres=excluded.cadres,autres=excluded.autres',(session['uid'],co['id'],campaign,*values))
    return redirect('/page/declarations')
@app.get('/export')
@auth(True)
def export():
    with db() as c: rows=c.execute('SELECT u.unit,co.title,ca.title AS campaign,d.c1,d.c2,d.c3,d.c4,d.cadres,d.autres FROM demands d JOIN users u ON u.id=d.user_id JOIN courses co ON co.id=d.course_id JOIN campaigns ca ON ca.id=d.campaign_id').fetchall()
    out=io.StringIO(); w=csv.writer(out,delimiter=';'); w.writerow(['Unité','Formation','Campagne','C1','C2','C3','C4','Cadres','Autres'])
    for r in rows: w.writerow(["'"+v if isinstance(v,str) and v.startswith(('=','+','-','@','\t','\r')) else v for v in r.values()])
    return Response(out.getvalue(),mimetype='text/csv',headers={'Content-Disposition':'attachment; filename=formation.csv'})
if __name__=='__main__' and 'init' in sys.argv: init()
