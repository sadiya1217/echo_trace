import json, uuid, threading, time
from datetime import datetime, timezone, timedelta
from fastapi import FastAPI, HTTPException, Header, Response
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from typing import Literal
from . import db, config
from .services import process, present, retry_recall, retry_retain, retry_feedback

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
                    if job['task']=='recall': result=retry_recall(job['feedback_id'])
                    elif job['task']=='retain': result=retry_retain(job['feedback_id'])
                    else: result=process(job['feedback_id'])
                    with db.connect() as c:
                        row=c.execute('SELECT analysis_status,memory_status FROM feedback WHERE id=?',(job['feedback_id'],)).fetchone()
                        if job['task']=='analysis' and row and row['analysis_status']=='succeeded': c.execute("DELETE FROM outbox WHERE feedback_id=? AND task='analysis'",(job['feedback_id'],))
                        if job['task']=='grouping':
                            match=c.execute('SELECT matching_mode FROM issue_feedback WHERE feedback_id=?',(job['feedback_id'],)).fetchone()
                            if match and match['matching_mode'] in ('groq_semantic','groq_semantic_new'): c.execute("DELETE FROM outbox WHERE feedback_id=? AND task='grouping'",(job['feedback_id'],))
                except Exception: pass
            with db.connect() as c:
                c.execute("UPDATE feedback SET status='failed_permanent',analysis_status='failed_permanent' WHERE id IN (SELECT feedback_id FROM outbox WHERE attempts>=5 AND task='analysis')")
                exhausted=c.execute("SELECT feedback_id,task FROM outbox WHERE attempts>=5 AND task IN ('recall','retain')").fetchall()
                for job in exhausted:
                    row=c.execute('SELECT analysis_json FROM feedback WHERE id=?',(job['feedback_id'],)).fetchone()
                    try: document=json.loads(row['analysis_json'] or '{}') if row else {}
                    except (TypeError,json.JSONDecodeError): document={}
                    if not isinstance(document,dict): document={}
                    state=document.setdefault('_memory_state',{})
                    if not isinstance(state,dict): state={}; document['_memory_state']=state
                    state['recall_status' if job['task']=='recall' else 'retain_status']='failed_permanent'
                    c.execute("UPDATE feedback SET analysis_json=?,memory_status='failed_permanent',status='partial' WHERE id=?",(db.dump(document),job['feedback_id']))
        except Exception: pass
        time.sleep(5)
class Submit(BaseModel): text:str=Field(min_length=2,max_length=12000); response_language:Literal['en','hi','te','ta']='en'
class Release(BaseModel): name:str; effective_at:str; description:str=''

def _parse_date(value):
    try:
        dt=datetime.fromisoformat(value.replace('Z','+00:00'))
        return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
    except (ValueError,AttributeError):
        return None

def _issue_rows():
    with db.connect() as c:
        return c.execute('SELECT i.*,COUNT(DISTINCT f.feedback_id) n FROM issues i LEFT JOIN issue_feedback f ON f.issue_id=i.id GROUP BY i.id ORDER BY n DESC,i.title').fetchall()

def _emerging_snapshot(recent_days=7,baseline_days=21):
    now=datetime.now(timezone.utc); recent_start=now-timedelta(days=recent_days); baseline_start=recent_start-timedelta(days=baseline_days)
    with db.connect() as c:
        first=c.execute('SELECT MIN(created_at) FROM feedback WHERE analysis_json IS NOT NULL').fetchone()[0]
        earliest=_parse_date(first) if first else None
        enough=bool(earliest and earliest<=baseline_start)
        records=[]
        for issue in _issue_rows():
            rows=c.execute('SELECT f.created_at FROM issue_feedback xf JOIN feedback f ON f.id=xf.feedback_id WHERE xf.issue_id=? AND f.analysis_json IS NOT NULL',(issue['id'],)).fetchall()
            dates=[_parse_date(r['created_at']) for r in rows]
            dates=[d for d in dates if d]
            recent=sum(recent_start<=d<=now for d in dates)
            baseline=sum(baseline_start<=d<recent_start for d in dates)
            expected=baseline*recent_days/baseline_days
            ratio=(recent/expected) if expected else None
            kind=None
            analyses=c.execute('SELECT f.analysis_json,xf.source_issue_title FROM issue_feedback xf JOIN feedback f ON f.id=xf.feedback_id WHERE xf.issue_id=?',(issue['id'],)).fetchall()
            severity_levels=[]
            for row in analyses:
                try: doc=json.loads(row['analysis_json'] or '{}')
                except (TypeError,json.JSONDecodeError): continue
                found=[x for x in doc.get('issues',[]) if isinstance(x,dict) and x.get('title')==row['source_issue_title']]
                severity_levels.extend(x.get('severity','low') for x in found)
            severity=max(severity_levels,key=lambda x:{'low':1,'medium':2,'high':3}.get(x,0)) if severity_levels else 'unknown'
            if enough and recent>=3:
                if baseline==0: kind='newly_appearing'
                elif recent-expected>=2 and ratio is not None and ratio>=1.5: kind='increasing'
            signal_score=recent*2+{'low':1,'medium':2,'high':3}.get(severity,0)+(round(max(0,recent-expected),2) if enough else 0)
            records.append({'issue_id':issue['id'],'title':issue['title'],'severity':severity,'recent_feedback_count':recent,'recent_period_days':recent_days,'baseline_feedback_count':baseline,'baseline_period_days':baseline_days,'baseline_expected_recent_count':round(expected,2),'growth_ratio':round(ratio,2) if ratio is not None else None,'signal_score':round(signal_score,2),'classification':kind,'evidence_sufficient':enough,'explanation':(f"{recent} feedback reports in the last {recent_days} days versus {baseline} in the prior {baseline_days} days (baseline rate projects {expected:.2f} for a {recent_days}-day period); severity is {severity}." if enough else f"Insufficient history for a {baseline_days}-day baseline; earliest analyzed feedback does not cover the comparison window. Severity is {severity}.")})
    emerging=sorted((x for x in records if x['classification']),key=lambda x:(-x['signal_score'],x['title']))
    return {'status':'sufficient_history' if enough else 'insufficient_history','comparison':{'recent_days':recent_days,'baseline_days':baseline_days},'emerging_issues':emerging,'reviewed_issues':records,'note':'Counts are feedback reports, not unique customers. Emerging signals require at least three recent reports; newly appearing and increasing are observational classifications, not causes.'}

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
    return present(retry_feedback(fid))
@app.get('/api/issues')
def issues():
    trend_data=_emerging_snapshot()
    trend_by_id={r['issue_id']:r for r in trend_data['reviewed_issues']}
    with db.connect() as c:
        rows=c.execute('SELECT i.*,COUNT(DISTINCT f.feedback_id) n,AVG(f.score) score FROM issues i LEFT JOIN issue_feedback f ON f.issue_id=i.id GROUP BY i.id ORDER BY n DESC').fetchall()
        output=[]
        for r in rows:
            examples=c.execute('SELECT b.id,b.original_text,b.created_at,xf.rationale,xf.score FROM issue_feedback xf JOIN feedback b ON b.id=xf.feedback_id WHERE xf.issue_id=? ORDER BY b.created_at DESC LIMIT 5',(r['id'],)).fetchall()
            by_day=c.execute("SELECT substr(b.created_at,1,10) day,COUNT(*) count FROM issue_feedback xf JOIN feedback b ON b.id=xf.feedback_id WHERE xf.issue_id=? GROUP BY day ORDER BY day",(r['id'],)).fetchall()
            analyses=c.execute('SELECT b.analysis_json,xf.source_issue_title FROM issue_feedback xf JOIN feedback b ON b.id=xf.feedback_id WHERE xf.issue_id=?',(r['id'],)).fetchall()
            levels=[]
            for a in analyses:
                try: doc=json.loads(a['analysis_json'] or '{}')
                except (TypeError,json.JSONDecodeError): doc={}
                match=[item for item in doc.get('issues',[]) if isinstance(item,dict) and item.get('title')==a['source_issue_title']]
                levels.extend(item.get('severity','low') for item in match)
                if not match and not a['source_issue_title']:
                    levels.extend(item.get('severity','low') for item in doc.get('issues',[]) if isinstance(item,dict))
            severity=max(levels,key=lambda x:{'low':1,'medium':2,'high':3}.get(x,1)) if levels else 'unknown'
            severity_weight={'low':1,'medium':2,'high':3}.get(severity,0)
            score=round(r['n']*2+severity_weight+(1 if r['n']>=2 else 0),2)
            output.append({'id':r['id'],'title':r['title'],'explanation':r['explanation'],'frequency':r['n'],'frequency_unit':'feedback_reports','unique_customer_count':None,'recurring':r['n']>=2,'historical_patterns':[dict(x) for x in by_day],'examples':[dict(x) for x in examples],'severity':severity,'priority_score':score,'priority_factors':{'feedback_frequency':r['n']*2,'severity':severity_weight,'recurrence':1 if r['n']>=2 else 0},'priority_explanation':f"Score = 2 × {r['n']} feedback reports + {severity_weight} severity weight + {1 if r['n']>=2 else 0} recurrence point. Unique customers are not available; feedback count is not a customer count."})
    for item in output:
        trend=trend_by_id.get(item['id'],{})
        growth=max(0,trend.get('recent_feedback_count',0)-trend.get('baseline_expected_recent_count',0)) if trend.get('evidence_sufficient') else 0
        factors={'feedback_frequency':item['frequency']*2,'severity':{'low':1,'medium':2,'high':3}.get(item['severity'],0),'recurrence':1 if item['recurring'] else 0,'recent_growth':round(growth,2)}
        item.update(priority_score=round(sum(factors.values()),2),priority_factors=factors,recent_feedback_count=trend.get('recent_feedback_count',0),baseline_feedback_count=trend.get('baseline_feedback_count',0),growth_ratio=trend.get('growth_ratio'),priority_explanation=f"Score = 2 x {item['frequency']} total reports + {factors['severity']} severity weight + {factors['recurrence']} recurrence point + {growth:.2f} recent growth above baseline. Unique customers are not available; feedback count is not a customer count.")
    return output
@app.get('/api/issues/emerging')
def emerging_issues(): return _emerging_snapshot()
@app.post('/api/releases')
def release(b:Release):
    effective=_parse_date(b.effective_at)
    if effective is None: raise HTTPException(422,'effective_at must be an ISO-8601 timestamp')
    rid='rel_'+uuid.uuid4().hex[:10]
    with db.connect() as c:c.execute('INSERT INTO releases VALUES(?,?,?,?)',(rid,b.name,effective.isoformat(),b.description))
    return {'id':rid,'name':b.name,'effective_at':effective.isoformat()}
@app.get('/api/releases')
def releases():
    with db.connect() as c: rows=c.execute('SELECT * FROM releases ORDER BY effective_at DESC').fetchall()
    return [dict(r) for r in rows]
@app.get('/api/releases/{rid}/impact')
def impact(rid:str):
    with db.connect() as c:
        rel=c.execute('SELECT * FROM releases WHERE id=?',(rid,)).fetchone()
        if not rel:raise HTTPException(404,'Release not found')
        result=[]
        for side,op in [('before','<'),('after','>=')]:
            rows=c.execute(f'SELECT analysis_json FROM feedback WHERE created_at {op} ? AND analysis_json IS NOT NULL',(rel['effective_at'],)).fetchall()
            sentiments=[]
            for row in rows:
                try: sentiments.append(json.loads(row[0]).get('sentiment'))
                except (TypeError,json.JSONDecodeError): sentiments.append(None)
            dist={s:sum(value==s for value in sentiments) for s in ('positive','neutral','negative','mixed')}
            result.append({'period':side,'count':len(rows),'sentiment_counts':dist})
    return {'release':dict(rel),'periods':result,'causation_claimed':False,'note':'Observational before/after comparison only. Differences may reflect other factors and do not establish that the release caused a change.'}
@app.get('/api/agents/status')
def agents():return {'provider':'BAND','status':config.status()['band'],'tom_jerry':'not configured in this workspace','collaboration':'not run; two registered agent identities, their runtime processes, and room coordination are not configured'}
@app.get('/api/agents/verification')
def verification():return {'status':'blocked','reason':'BAND API key and Tom/Jerry agent identities and runtimes are not configured; no findings are fabricated. Configure two real BAND agents with distinct analysis and verification responsibilities, then connect them through BAND onboarding.'}
