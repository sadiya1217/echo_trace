import json, uuid
from . import db, config
from .providers import Hindsight, Unavailable, analyze

def group_issue(c,title,text):
    rows=c.execute('SELECT id,title FROM issues ORDER BY created_at DESC LIMIT 25').fetchall()
    if not rows:
        iid='iss_'+uuid.uuid4().hex[:10]
        c.execute('INSERT INTO issues VALUES(?,?,?,?,?)',(iid,title,'First complaint in this group.',db.now(),db.now()))
        return iid,1.0,'First report; no prior group.','new'
    if config.value('GROQ_API_KEY'):
        from .providers import post
        groups=[{'id':r['id'],'title':r['title']} for r in rows]
        prompt='Choose a group only for semantic equivalence. Return JSON group_id (string or null), rationale. Groups='+json.dumps(groups)+' New issue='+title+' Feedback='+text
        res=post('https://api.groq.com/openai/v1/chat/completions',{'Authorization':'Bearer '+config.value('GROQ_API_KEY'),'Content-Type':'application/json'},{'model':config.value('GROQ_MODEL','openai/gpt-oss-20b'),'messages':[{'role':'user','content':prompt}],'response_format':{'type':'json_object'},'temperature':0})
        d=json.loads(res['choices'][0]['message']['content'])
        if d.get('group_id') in {r['id'] for r in rows}: return d['group_id'],0.8,d.get('rationale','Groq semantic comparison'),'groq_semantic'
    for r in rows:
        if r['title'].casefold()==title.casefold(): return r['id'],1.0,'Same title; offline demo heuristic only.','demo_title_heuristic'
    iid='iss_'+uuid.uuid4().hex[:10]
    c.execute('INSERT INTO issues VALUES(?,?,?,?,?)',(iid,title,'Semantic matching unavailable in offline mode.',db.now(),db.now()))
    return iid,0.0,'Groq semantic comparison found no matching group.' if config.value('GROQ_API_KEY') else 'No semantic matcher configured.','groq_semantic_new' if config.value('GROQ_API_KEY') else 'unavailable'

def process(fid):
    with db.connect() as c:
        row=c.execute('SELECT * FROM feedback WHERE id=?',(fid,)).fetchone()
        if not row:return None
        c.execute("UPDATE feedback SET status='processing',analysis_status='running',memory_status='running' WHERE id=?",(fid,))
        h=Hindsight(); memories=[]; ms='unavailable'
        try: memories=h.recall(row['original_text']); ms='succeeded'
        except Unavailable as e:
            if h.ready: ms='retry_pending'; db.queue(c,fid,'recall',str(e))
        try: result=analyze(row['original_text'],row['response_language'],memories)
        except Unavailable as e:
            c.execute("UPDATE feedback SET status='retry_pending',analysis_status='retry_pending',memory_status=?,error=? WHERE id=?",(ms,str(e),fid)); db.queue(c,fid,'analysis',str(e)); return dict(c.execute('SELECT * FROM feedback WHERE id=?',(fid,)).fetchone())
        issue=result.get('issues',[{'title':'Unclassified feedback'}])[0]
        try: iid,score,reason,mode=group_issue(c,issue['title'],row['original_text'])
        except Unavailable as e:
            iid='iss_'+uuid.uuid4().hex[:10]
            c.execute('INSERT INTO issues VALUES(?,?,?,?,?)',(iid,issue['title'],'Grouping deferred while Groq is unavailable.',db.now(),db.now()))
            score,reason,mode=0.0,'Semantic comparison deferred; source feedback retained.','unavailable'
            db.queue(c,fid,'grouping',str(e))
        c.execute('INSERT OR REPLACE INTO issue_feedback(issue_id,feedback_id,score,rationale,matching_mode) VALUES(?,?,?,?,?)',(iid,fid,score,reason,mode))
        refs=[{'memory_id':str(m.get('id','')),'text':m.get('text',''),'type':m.get('type'),'context':m.get('context','')} for m in memories]
        try: h.retain(fid,row['original_text'],result); ms='succeeded'
        except Unavailable as e:
            ms='retry_pending' if h.ready else 'unavailable'
            if h.ready: db.queue(c,fid,'retain',str(e))
        state='complete' if ms=='succeeded' and mode!='unavailable' else 'partial'
        c.execute("UPDATE feedback SET detected_language=?,analysis_json=?,memory_refs=?,issue_id=?,status=?,analysis_status='succeeded',memory_status=?,error=NULL WHERE id=?",(result.get('detected_language'),db.dump(result),db.dump(refs),iid,state,ms,fid))
        return dict(c.execute('SELECT * FROM feedback WHERE id=?',(fid,)).fetchone())

def present(row):
    if row is None:return None
    d=dict(row); d['analysis']=json.loads(d.pop('analysis_json') or 'null'); d['memory_references']=json.loads(d.pop('memory_refs') or '[]')
    d['analysis_provider']='groq' if config.value('GROQ_API_KEY') else 'offline_demo'
    d['memory_provider']='hindsight' if config.status()['hindsight']=='configured' else 'unavailable'
    if d['issue_id']:
        with db.connect() as c:
            g=c.execute('SELECT * FROM issues WHERE id=?',(d['issue_id'],)).fetchone(); n=c.execute('SELECT COUNT(*) FROM issue_feedback WHERE issue_id=?',(d['issue_id'],)).fetchone()[0]; matching=c.execute('SELECT matching_mode FROM issue_feedback WHERE feedback_id=?',(d['id'],)).fetchone()
        d['issue_group']={**dict(g),'recurrence_count':n,'matching_mode':matching['matching_mode'] if matching else 'unavailable'} if g else None
    return d
