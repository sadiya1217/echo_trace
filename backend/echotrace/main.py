import json, uuid, threading, time
from datetime import datetime, timezone
from fastapi import FastAPI, HTTPException, Header, Response
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from typing import Literal
from . import db, config
from .services import process, present

app=FastAPI(title='EchoTrace API',version='0.1.0')
app.add_middleware(CORSMiddleware,allow_origins=['http://localhost:5173'],allow_methods=['*'],allow_headers=['*'])
@app.on_event('startup')
def startup():
    db.init()
    threading.Thread(target=retry_worker,daemon=True,name='echotrace-retry').start()

def retry_worker():
    while True:
        try:
            with db.connect() as c:
                jobs=c.execute("SELECT o.feedback_id,o.task,o.attempts FROM outbox o WHERE o.next_at<=? AND o.attempts<5 ORDER BY o.id LIMIT 5",(db.now(),)).fetchall()
            for job in jobs:
                try:
                    result=process(job['feedback_id'])
                    with db.connect() as c:
                        row=c.execute('SELECT analysis_status,memory_status FROM feedback WHERE id=?',(job['feedback_id'],)).fetchone()
                        if job['task']=='analysis' and row and row['analysis_status']=='succeeded': c.execute("DELETE FROM outbox WHERE feedback_id=? AND task='analysis'",(job['feedback_id'],))
                        if job['task']=='retain' and row and row['memory_status']=='succeeded': c.execute("DELETE FROM outbox WHERE feedback_id=? AND task='retain'",(job['feedback_id'],))
                        if job['task']=='recall' and result and result.get('analysis_status')=='succeeded': c.execute("DELETE FROM outbox WHERE feedback_id=? AND task='recall'",(job['feedback_id'],))
                        if job['task']=='grouping':
                            match=c.execute('SELECT matching_mode FROM issue_feedback WHERE feedback_id=?',(job['feedback_id'],)).fetchone()
                            if match and match['matching_mode'] in ('groq_semantic','groq_semantic_new'): c.execute("DELETE FROM outbox WHERE feedback_id=? AND task='grouping'",(job['feedback_id'],))
                except Exception: pass
            with db.connect() as c:
                c.execute("UPDATE feedback SET status='failed_permanent',analysis_status='failed_permanent' WHERE id IN (SELECT feedback_id FROM outbox WHERE attempts>=5 AND task='analysis')")
                c.execute("UPDATE feedback SET memory_status='failed_permanent',status='partial' WHERE id IN (SELECT feedback_id FROM outbox WHERE attempts>=5 AND task IN ('recall','retain'))")
        except Exception: pass
        time.sleep(5)
class Submit(BaseModel): text:str=Field(min_length=2,max_length=12000); response_language:Literal['en','hi','te','ta']='en'
class Release(BaseModel): name:str; effective_at:str; description:str=''

@app.get('/api/health')
def health(): return {'status':'ok','integrations':config.status()}
@app.post('/api/feedback')
def submit(body:Submit,response:Response,idempotency_key:str|None=Header(default=None,alias='Idempotency-Key')):
    fid='fb_'+uuid.uuid4().hex[:12]
    with db.connect() as c:
        if idempotency_key:
            old=c.execute('SELECT * FROM feedback WHERE idempotency_key=?',(idempotency_key,)).fetchone()
            if old:
                response.status_code=202 if old['status'] in ('accepted','processing','retry_pending') else 200
                return present(old)
        c.execute("INSERT INTO feedback(id,idempotency_key,original_text,response_language,created_at,status,analysis_status,memory_status) VALUES(?,?,?,?,?,'accepted','queued','queued')",(fid,idempotency_key,body.text,body.response_language,db.now()))
    result=present(process(fid))
    response.status_code=202 if result['status'] in ('accepted','processing','retry_pending') else 200
    return result
@app.get('/api/feedback/{fid}')
def feedback(fid:str):
    with db.connect() as c: row=c.execute('SELECT * FROM feedback WHERE id=?',(fid,)).fetchone()
    if not row:raise HTTPException(404,'Feedback not found')
    return present(row)
@app.post('/api/feedback/{fid}/retry')
def retry(fid:str):
    with db.connect() as c:
        if not c.execute('SELECT 1 FROM feedback WHERE id=?',(fid,)).fetchone():raise HTTPException(404,'Feedback not found')
    return present(process(fid))
@app.get('/api/issues')
def issues():
    with db.connect() as c:
        rows=c.execute('SELECT i.*,COUNT(f.feedback_id) n,AVG(f.score) score FROM issues i LEFT JOIN issue_feedback f ON f.issue_id=i.id GROUP BY i.id ORDER BY n DESC').fetchall()
        output=[]
        for r in rows:
            examples=c.execute('SELECT b.id,b.original_text,b.created_at,xf.rationale,xf.score FROM issue_feedback xf JOIN feedback b ON b.id=xf.feedback_id WHERE xf.issue_id=? ORDER BY b.created_at DESC LIMIT 5',(r['id'],)).fetchall()
            by_day=c.execute("SELECT substr(b.created_at,1,10) day,COUNT(*) count FROM issue_feedback xf JOIN feedback b ON b.id=xf.feedback_id WHERE xf.issue_id=? GROUP BY day ORDER BY day",(r['id'],)).fetchall()
            analyses=c.execute('SELECT b.analysis_json FROM issue_feedback xf JOIN feedback b ON b.id=xf.feedback_id WHERE xf.issue_id=?',(r['id'],)).fetchall()
            levels=[]
            for a in analyses:
                for item in json.loads(a['analysis_json'] or '{}').get('issues',[]): levels.append(item.get('severity','low'))
            severity=max(levels,key=lambda x:{'low':1,'medium':2,'high':3}.get(x,1)) if levels else 'unknown'
            severity_weight={'low':1,'medium':2,'high':3}.get(severity,0)
            score=round(r['n']*2+severity_weight+(1 if r['n']>=2 else 0),2)
            output.append({'id':r['id'],'title':r['title'],'explanation':r['explanation'],'frequency':r['n'],'recurring':r['n']>=2,'emerging':r['n']>=2 and (datetime.now(timezone.utc)-datetime.fromisoformat(r['created_at'])).days<=7,'historical_patterns':[dict(x) for x in by_day],'examples':[dict(x) for x in examples],'severity':severity,'priority_score':score,'priority_explanation':f"Frequency contributes {r['n']*2}; severity {severity} contributes {severity_weight}; recurrence contributes {1 if r['n']>=2 else 0}. Frequency is only a rough impact proxy; business/customer impact is not measured."})
    return output
@app.post('/api/releases')
def release(b:Release):
    rid='rel_'+uuid.uuid4().hex[:10]
    with db.connect() as c:c.execute('INSERT INTO releases VALUES(?,?,?,?)',(rid,b.name,b.effective_at,b.description))
    return {'id':rid,'name':b.name,'effective_at':b.effective_at}
@app.get('/api/releases/{rid}/impact')
def impact(rid:str):
    with db.connect() as c:
        rel=c.execute('SELECT * FROM releases WHERE id=?',(rid,)).fetchone()
        if not rel:raise HTTPException(404,'Release not found')
        result=[]
        for side,op in [('before','<'),('after','>=')]:
            rows=c.execute(f'SELECT analysis_json FROM feedback WHERE created_at {op} ? AND analysis_json IS NOT NULL',(rel['effective_at'],)).fetchall()
            dist={s:sum(json.loads(r[0]).get('sentiment')==s for r in rows) for s in ('positive','neutral','negative','mixed')}
            result.append({'period':side,'count':len(rows),'sentiment_counts':dist})
    return {'release':dict(rel),'periods':result,'causation_claimed':False,'note':'Temporal comparison only; differences may reflect other factors and do not establish causation.'}
@app.get('/api/agents/status')
def agents():return {'provider':'BAND','status':config.status()['band'],'tom_jerry':'not inspectable in this environment','collaboration':'not run; no credentials/configuration'}
@app.get('/api/agents/verification')
def verification():return {'status':'blocked','reason':'BAND agents are not configured or inspectable; no findings are fabricated.'}
