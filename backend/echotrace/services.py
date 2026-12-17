import json, uuid
from . import db, config
from .providers import Hindsight, Unavailable, analyze, canonicalize

def group_issue(c,title,text,excluded_ids=()):
    rows=c.execute('SELECT id,title FROM issues ORDER BY created_at DESC LIMIT 50').fetchall()
    rows=[row for row in rows if row['id'] not in set(excluded_ids)][:25]
    if not rows:
        iid='iss_'+uuid.uuid4().hex[:10]
        c.execute('INSERT INTO issues VALUES(?,?,?,?,?)',(iid,title,'First complaint in this group.',db.now(),db.now()))
        return iid,1.0,'First report; no prior group.','new'
    if config.value('GROQ_API_KEY'):
        from .providers import post
        groups=[{'id':r['id'],'title':r['title']} for r in rows]
        prompt='This call groups one independently extracted problem. Choose a group only when it describes the same underlying problem as this canonical issue. Ignore other problems that may appear in the supporting feedback. Similar wording is not enough if the failure mode differs. Return JSON group_id (string or null), rationale. Groups='+json.dumps(groups)+' Canonical English issue='+title+' Supporting original feedback='+text
        try:
            res=post('https://api.groq.com/openai/v1/chat/completions',{'Authorization':'Bearer '+config.value('GROQ_API_KEY'),'Content-Type':'application/json'},{'model':config.value('GROQ_MODEL','openai/gpt-oss-20b'),'messages':[{'role':'user','content':prompt}],'response_format':{'type':'json_object'},'temperature':0})
            d=json.loads(res['choices'][0]['message']['content'])
        except (KeyError,IndexError,TypeError,json.JSONDecodeError) as exc:
            raise Unavailable('Invalid Groq semantic grouping response') from exc
        if not isinstance(d,dict): raise Unavailable('Invalid Groq semantic grouping response')
        group_id=d.get('group_id')
        if isinstance(group_id,str) and group_id in {r['id'] for r in rows}:
            rationale=d.get('rationale')
            return group_id,0.8,rationale if isinstance(rationale,str) and rationale.strip() else 'Groq semantic comparison','groq_semantic'
    for r in rows:
        if r['title'].casefold()==title.casefold(): return r['id'],1.0,'Same title; offline demo heuristic only.','demo_title_heuristic'
    iid='iss_'+uuid.uuid4().hex[:10]
    c.execute('INSERT INTO issues VALUES(?,?,?,?,?)',(iid,title,'Semantic matching unavailable in offline mode.',db.now(),db.now()))
    return iid,0.0,'Groq semantic comparison found no matching group.' if config.value('GROQ_API_KEY') else 'No semantic matcher configured.','groq_semantic_new' if config.value('GROQ_API_KEY') else 'unavailable'

def _load_state(row,c):
    try:
        document=json.loads(row['analysis_json'] or '{}')
    except (TypeError,json.JSONDecodeError):
        document={}
    if not isinstance(document,dict): document={}
    tracked='_memory_state' in document
    state=document.pop('_memory_state',{})
    if not isinstance(state,dict): state={}
    refs=json.loads(row['memory_refs'] or '[]')
    pending={r['task'] for r in c.execute('SELECT task FROM outbox WHERE feedback_id=?',(row['id'],)).fetchall()}
    if not tracked:
        if row['memory_status']=='succeeded':
            state.update(recall_status='succeeded',retain_status='succeeded')
        elif row['memory_status']=='unavailable':
            state.update(recall_status='unavailable',retain_status='unavailable')
        else:
            state.setdefault('recall_status','retry_pending' if 'recall' in pending else ('succeeded' if refs or row['analysis_status']=='succeeded' else 'not_attempted'))
            state.setdefault('retain_status','retry_pending' if 'retain' in pending else ('succeeded' if row['analysis_status']=='succeeded' else 'not_attempted'))
        if row['memory_status']=='failed_permanent':
            if 'recall' in pending: state['recall_status']='failed_permanent'
            if 'retain' in pending: state['retain_status']='failed_permanent'
    else:
        state.setdefault('recall_status','succeeded' if refs or row['memory_status']=='succeeded' else ('unavailable' if row['memory_status']=='unavailable' else 'not_attempted'))
        state.setdefault('retain_status','succeeded' if row['memory_status']=='succeeded' else 'not_attempted')
    return document,state,refs

def _memory_status(state):
    values=(state.get('recall_status'),state.get('retain_status'))
    if 'failed_permanent' in values: return 'failed_permanent'
    if 'retry_pending' in values or 'pending' in values or 'not_attempted' in values: return 'retry_pending'
    if 'unavailable' in values: return 'unavailable'
    return 'succeeded' if values==('succeeded','succeeded') else 'unavailable'

def _save(c,fid,result,refs,state,analysis_status='succeeded',error=None):
    document=dict(result or {})
    document['_memory_state']=state
    memory_status=_memory_status(state)
    status='complete' if analysis_status=='succeeded' and memory_status=='succeeded' else ('retry_pending' if analysis_status=='retry_pending' else 'partial')
    detected=(result or {}).get('detected_language')
    c.execute("UPDATE feedback SET detected_language=?,analysis_json=?,memory_refs=?,status=?,analysis_status=?,memory_status=?,error=? WHERE id=?",(detected,db.dump(document),db.dump(refs),status,analysis_status,memory_status,error,fid))
    return dict(c.execute('SELECT * FROM feedback WHERE id=?',(fid,)).fetchone())

def _used_memory_ids(result):
    ids={str(x.get('memory_id','')) for x in (result or {}).get('memory_influence',[]) if isinstance(x,dict)}
    assessment=(result or {}).get('historical_assessment')
    if isinstance(assessment,dict): ids.update(str(x) for x in assessment.get('memory_ids',[]) if isinstance(x,(str,int)))
    for issue in (result or {}).get('issues',[]):
        if isinstance(issue,dict): ids.update(str(x) for x in issue.get('historical_memory_ids',[]) if isinstance(x,(str,int)))
    return ids

def _make_refs(memories,result):
    influences={str(x.get('memory_id','')):x.get('explanation','') for x in (result or {}).get('memory_influence',[]) if isinstance(x,dict)}
    classified={}
    assessment=(result or {}).get('historical_assessment')
    if isinstance(assessment,dict) and isinstance(assessment.get('explanation'),str):
        for mid in assessment.get('memory_ids',[]): classified[str(mid)]='Historical assessment: '+assessment['explanation']
    for issue in (result or {}).get('issues',[]):
        if isinstance(issue,dict) and isinstance(issue.get('historical_explanation'),str):
            for mid in issue.get('historical_memory_ids',[]): classified.setdefault(str(mid),'Issue classification: '+issue['historical_explanation'])
    refs=[]; seen=set()
    for m in memories:
        mid=str(m.get('id') or m.get('memory_id') or '')
        if not mid or mid in seen: continue
        seen.add(mid)
        memory_text=m.get('text') or m.get('content') or ''
        if not isinstance(memory_text,str): memory_text=json.dumps(memory_text,ensure_ascii=False)
        fallback=('Retrieved by Hindsight; Groq analysis did not complete, so influence was not confirmed.'
            if result is None and config.value('GROQ_API_KEY') else
            'Retrieved and supplied to Groq; no influence explanation was returned.'
            if config.value('GROQ_API_KEY') else
            'Retrieved by Hindsight; Groq was not configured, so it was not supplied for model analysis.')
        refs.append({'memory_id':mid,'text':memory_text,'type':m.get('type'),'context':m.get('context',''),'explanation':influences.get(mid,classified.get(mid,fallback))})
    valid={r['memory_id'] for r in refs}
    if result is not None:
        result['memory_influence']=[x for x in result.get('memory_influence',[]) if isinstance(x,dict) and str(x.get('memory_id','')) in valid]
        assessment=result.get('historical_assessment')
        if isinstance(assessment,dict): assessment['memory_ids']=[str(mid) for mid in assessment.get('memory_ids',[]) if str(mid) in valid]
        for issue in result.get('issues',[]):
            if isinstance(issue,dict): issue['historical_memory_ids']=[str(mid) for mid in issue.get('historical_memory_ids',[]) if str(mid) in valid]
    return refs

def _assign_issue(c,fid,result,text):
    assigned=[]
    seen_canonical=set()
    issues=result.get('issues') if isinstance(result.get('issues'),list) else []
    for issue in issues:
        if not isinstance(issue,dict) or not isinstance(issue.get('title'),str) or not issue['title'].strip():
            continue
        canonical=issue.get('canonical_issue')
        if not isinstance(canonical,str) or not canonical.strip():
            canonical=result.get('canonical_issue') or issue['title']
        canonical=canonical.strip()
        if canonical.casefold() in seen_canonical: continue
        seen_canonical.add(canonical.casefold())
        try:
            iid,score,reason,mode=group_issue(c,canonical,text,{group['id'] for group in assigned})
        except Unavailable as e:
            iid='iss_'+uuid.uuid4().hex[:10]
            c.execute('INSERT INTO issues VALUES(?,?,?,?,?)',(iid,canonical,'Semantic comparison deferred while Groq is unavailable.',db.now(),db.now()))
            score,reason,mode=0.0,'Semantic comparison deferred; source feedback retained.','unavailable'
            db.queue(c,fid,'grouping',str(e))
        rationale=issue.get('grouping_explanation') or reason
        c.execute('INSERT OR REPLACE INTO issue_feedback(issue_id,feedback_id,score,rationale,matching_mode,source_issue_title) VALUES(?,?,?,?,?,?)',(iid,fid,score,rationale,mode,issue['title']))
        assigned.append({'id':iid,'title':canonical,'matching_mode':mode,'explanation':rationale})
    if not assigned:
        return None,'unavailable',[]
    return assigned[0]['id'],assigned[0]['matching_mode'],assigned

def process(fid):
    """Run the normal feedback flow; successful stages clear only their own jobs."""
    with db.connect() as c:
        row=c.execute('SELECT * FROM feedback WHERE id=?',(fid,)).fetchone()
        if not row:return None
        prior,state,refs=_load_state(row,c)
        c.execute("UPDATE feedback SET status='processing',analysis_status='running' WHERE id=?",(fid,))
        h=Hindsight(); canonical=None; memories=[]; canonical_error=False
        try:
            canonical=canonicalize(row['original_text'],row['response_language'])
            state['canonical_issue']=(canonical or {}).get('canonical_issue')
            state['original_language']=(canonical or {}).get('original_language')
            state['language_confidence']=(canonical or {}).get('language_confidence','ambiguous' if not canonical else 'high')
        except Unavailable as e:
            canonical_error=True
            state['recall_status']='retry_pending' if h.ready else 'unavailable'
            if h.ready: db.queue(c,fid,'recall',str(e))
        else:
            try:
                memories=h.recall(state.get('canonical_issue') or row['original_text'])
                state['recall_status']='succeeded'
                c.execute("DELETE FROM outbox WHERE feedback_id=? AND task='recall'",(fid,))
            except Unavailable as e:
                state['recall_status']='retry_pending' if h.ready else 'unavailable'
                if h.ready: db.queue(c,fid,'recall',str(e))
        try:
            state['memory_supplied_to_groq']=bool(memories) and bool(config.value('GROQ_API_KEY'))
            result=analyze(row['original_text'],row['response_language'],memories,state.get('canonical_issue'))
        except Unavailable as e:
            refs=_make_refs(memories,None) if memories else refs
            db.queue(c,fid,'analysis',str(e))
            return _save(c,fid,prior or None,refs,state,'retry_pending',str(e))
        if canonical:
            result['detected_language']=canonical['original_language']
            result['language_confidence']=canonical['language_confidence']
        else:
            result['language_confidence']='ambiguous' if result.get('language_detection_method')=='ambiguous' else 'low'
        result['canonical_issue']=state.get('canonical_issue')
        refs=_make_refs(memories,result)
        supplied_ids={r['memory_id'] for r in refs}
        result['memory_influence']=[x for x in result.get('memory_influence',[]) if str(x.get('memory_id','')) in supplied_ids]
        result['memory_used']=bool(_used_memory_ids(result) & supplied_ids)
        result['memory_supplied_to_groq']=state['memory_supplied_to_groq']
        iid,mode,groups=_assign_issue(c,fid,result,row['original_text'])
        result['issue_groups']=groups
        if canonical_error and h.ready and state.get('retain_status') not in ('succeeded','retry_pending','unknown'):
            state['retain_status']='retry_pending'
            db.queue(c,fid,'retain','Waiting for Groq canonicalization before retaining memory context.')
        elif state.get('retain_status') not in ('succeeded','retry_pending','unknown'):
            try:
                h.retain(fid,row['original_text'],result,state.get('canonical_issue'),result.get('detected_language') or 'unknown')
                state['retain_status']='succeeded'
                c.execute("DELETE FROM outbox WHERE feedback_id=? AND task='retain'",(fid,))
            except Unavailable as e:
                state['retain_status']='retry_pending' if h.ready else 'unavailable'
                if h.ready: db.queue(c,fid,'retain',str(e))
        c.execute('UPDATE feedback SET issue_id=? WHERE id=?',(iid,fid))
        result['_issue_matching_mode']=mode
        return _save(c,fid,result,refs,state,'succeeded')

def retry_recall(fid):
    """Retry only canonicalization/recall and analysis; never retain here."""
    with db.connect() as c:
        row=c.execute('SELECT * FROM feedback WHERE id=?',(fid,)).fetchone()
        if not row:return None
        prior,state,old_refs=_load_state(row,c); h=Hindsight()
        try:
            canonical=canonicalize(row['original_text'],row['response_language'])
            state['canonical_issue']=(canonical or {}).get('canonical_issue')
            state['original_language']=(canonical or {}).get('original_language')
            state['language_confidence']=(canonical or {}).get('language_confidence','ambiguous' if not canonical else 'high')
            memories=h.recall(state.get('canonical_issue') or row['original_text'])
        except Unavailable as e:
            state['recall_status']='retry_pending' if h.ready else 'unavailable'
            if h.ready: db.queue(c,fid,'recall',str(e))
            return _save(c,fid,prior or None,old_refs,state,row['analysis_status'],str(e))
        state['recall_status']='succeeded'
        c.execute("DELETE FROM outbox WHERE feedback_id=? AND task='recall'",(fid,))
        try:
            state['memory_supplied_to_groq']=bool(memories) and bool(config.value('GROQ_API_KEY'))
            result=analyze(row['original_text'],row['response_language'],memories,state.get('canonical_issue'))
        except Unavailable as e:
            refs=_make_refs(memories,None)
            db.queue(c,fid,'analysis',str(e))
            return _save(c,fid,prior or None,refs,state,'retry_pending',str(e))
        if canonical:
            result['detected_language']=canonical['original_language']
            result['language_confidence']=canonical['language_confidence']
        else:
            result['language_confidence']='ambiguous' if result.get('language_detection_method')=='ambiguous' else 'low'
        result['canonical_issue']=state.get('canonical_issue')
        refs=_make_refs(memories,result)
        supplied_ids={r['memory_id'] for r in refs}
        result['memory_influence']=[x for x in result.get('memory_influence',[]) if str(x.get('memory_id','')) in supplied_ids]
        result['memory_used']=bool(_used_memory_ids(result) & supplied_ids)
        result['memory_supplied_to_groq']=state['memory_supplied_to_groq']
        iid,mode,groups=_assign_issue(c,fid,result,row['original_text'])
        result['issue_groups']=groups
        result['_issue_matching_mode']=mode
        if state.get('retain_status')=='not_attempted':
            try:
                h.retain(fid,row['original_text'],result,state.get('canonical_issue'),result.get('detected_language') or 'unknown')
                state['retain_status']='succeeded'
                c.execute("DELETE FROM outbox WHERE feedback_id=? AND task='retain'",(fid,))
            except Unavailable as e:
                state['retain_status']='retry_pending' if h.ready else 'unavailable'
                if h.ready: db.queue(c,fid,'retain',str(e))
        c.execute('UPDATE feedback SET issue_id=? WHERE id=?',(iid,fid))
        return _save(c,fid,result,refs,state,'succeeded')

def retry_retain(fid):
    """Retry only retention, avoiding an extra recall or duplicate analysis."""
    with db.connect() as c:
        row=c.execute('SELECT * FROM feedback WHERE id=?',(fid,)).fetchone()
        if not row:return None
        result,state,refs=_load_state(row,c); h=Hindsight()
        if state.get('retain_status')=='succeeded':
            c.execute("DELETE FROM outbox WHERE feedback_id=? AND task='retain'",(fid,))
            return dict(row)
        if row['analysis_status']!='succeeded' or not result.get('issues'):
            db.queue(c,fid,'retain','Waiting for successful analysis before retaining feedback.')
            return dict(row)
        if config.value('GROQ_API_KEY') and not state.get('canonical_issue'):
            try:
                canonical=canonicalize(row['original_text'],row['response_language'])
                if not canonical: raise Unavailable('Canonicalization unavailable')
                state['canonical_issue']=canonical['canonical_issue']
                state['original_language']=canonical['original_language']
                state['language_confidence']=canonical['language_confidence']
                result['canonical_issue']=canonical['canonical_issue']
                result['detected_language']=canonical['original_language']
                result['language_confidence']=canonical['language_confidence']
            except Unavailable as e:
                state['retain_status']='retry_pending' if h.ready else 'unavailable'
                if h.ready: db.queue(c,fid,'retain',str(e))
                return _save(c,fid,result,refs,state,row['analysis_status'],str(e))
        try:
            h.retain(fid,row['original_text'],result,state.get('canonical_issue'),state.get('original_language') or result.get('detected_language') or 'unknown')
        except Unavailable as e:
            state['retain_status']='retry_pending' if h.ready else 'unavailable'
            if h.ready: db.queue(c,fid,'retain',str(e))
            return _save(c,fid,result,refs,state,row['analysis_status'],str(e))
        state['retain_status']='succeeded'
        c.execute("DELETE FROM outbox WHERE feedback_id=? AND task='retain'",(fid,))
        return _save(c,fid,result,refs,state,row['analysis_status'])

def retry_feedback(fid):
    with db.connect() as c:
        tasks=[r['task'] for r in c.execute('SELECT task FROM outbox WHERE feedback_id=? ORDER BY CASE task WHEN \'recall\' THEN 0 WHEN \'analysis\' THEN 1 WHEN \'retain\' THEN 2 ELSE 3 END',(fid,)).fetchall()]
    if not tasks: return process(fid)
    result=None
    for task in tasks:
        if task=='recall': result=retry_recall(fid)
        elif task=='retain': result=retry_retain(fid)
        elif task in ('analysis','grouping'): result=process(fid)
    if result is not None:return result
    with db.connect() as c:return c.execute('SELECT * FROM feedback WHERE id=?',(fid,)).fetchone()

def present(row):
    if row is None:return None
    d=dict(row)
    try: document=json.loads(d.pop('analysis_json') or '{}')
    except (TypeError,json.JSONDecodeError): document={}
    state=document.pop('_memory_state',{}) if isinstance(document,dict) else {}
    if not isinstance(state,dict): state={}
    d['analysis']=document if isinstance(document,dict) and ('issues' in document or 'sentiment' in document) else None
    try: d['memory_references']=json.loads(d.pop('memory_refs') or '[]')
    except (TypeError,json.JSONDecodeError): d['memory_references']=[]
    d['canonical_issue']=(state or {}).get('canonical_issue') or ((d['analysis'] or {}).get('canonical_issue'))
    with db.connect() as c:
        pending={r['task'] for r in c.execute('SELECT task FROM outbox WHERE feedback_id=?',(d['id'],)).fetchall()}
    d['memory_recall_status']=(state or {}).get('recall_status') or ('retry_pending' if 'recall' in pending else ('succeeded' if d['memory_status']=='succeeded' or d['memory_references'] else d['memory_status']))
    if 'recall' in pending and (state or {}).get('recall_status') not in ('succeeded','failed_permanent'): d['memory_recall_status']='retry_pending'
    d['memory_retain_status']=(state or {}).get('retain_status') or ('retry_pending' if 'retain' in pending else ('succeeded' if d['memory_status']=='succeeded' else d['memory_status']))
    if 'retain' in pending and (state or {}).get('retain_status') not in ('succeeded','failed_permanent'): d['memory_retain_status']='retry_pending'
    d['memory_supplied_to_groq']=bool((state or {}).get('memory_supplied_to_groq',(d['analysis'] or {}).get('memory_supplied_to_groq',False)))
    actual_ids={str(m.get('memory_id','')) for m in d['memory_references'] if isinstance(m,dict)}
    if d['analysis'] is not None:
        d['analysis']['memory_influence']=[x for x in d['analysis'].get('memory_influence',[]) if isinstance(x,dict) and str(x.get('memory_id','')) in actual_ids]
        assessment=d['analysis'].get('historical_assessment')
        if isinstance(assessment,dict):
            assessment['memory_ids']=[str(mid) for mid in assessment.get('memory_ids',[]) if str(mid) in actual_ids]
            if assessment.get('classification')=='recurring_issue' and len(set(assessment['memory_ids']))<2:
                assessment['classification']='related_historical_issue' if assessment['memory_ids'] else 'insufficient_history'
                assessment['explanation']='Fewer than two actual retrieved memory IDs support recurrence.'
            elif assessment.get('classification')!='insufficient_history' and not assessment['memory_ids']:
                assessment['classification']='insufficient_history'
                assessment['explanation']='No actual retrieved memory IDs support this historical classification.'
        for issue in d['analysis'].get('issues',[]):
            if isinstance(issue,dict):
                issue['historical_memory_ids']=[str(mid) for mid in issue.get('historical_memory_ids',[]) if str(mid) in actual_ids]
                if issue.get('historical_classification')=='recurring_issue' and len(set(issue['historical_memory_ids']))<2:
                    issue['historical_classification']='related_historical_issue' if issue['historical_memory_ids'] else 'insufficient_history'
                    issue['historical_explanation']='Fewer than two actual retrieved memory IDs support recurrence.'
                elif issue.get('historical_classification')!='insufficient_history' and not issue['historical_memory_ids']:
                    issue['historical_classification']='insufficient_history'
                    issue['historical_explanation']='No actual retrieved memory IDs support this historical classification.'
    actual_influences=(d['analysis'] or {}).get('memory_influence',[])
    d['memory_used']=bool(d['memory_supplied_to_groq'] and (_used_memory_ids(d['analysis']) & actual_ids))
    if d['analysis'] is not None:
        d['analysis']['memory_influence']=actual_influences
        d['analysis']['memory_used']=d['memory_used']
    d['analysis_provider']='groq' if config.value('GROQ_API_KEY') else 'offline_demo'
    d['memory_provider']='hindsight' if config.status()['hindsight']=='configured' else 'unavailable'
    with db.connect() as c:
        groups=c.execute('SELECT i.*,xf.matching_mode,xf.rationale FROM issue_feedback xf JOIN issues i ON i.id=xf.issue_id WHERE xf.feedback_id=? ORDER BY i.title',(d['id'],)).fetchall()
        d['issue_groups']=[{**dict(g),'recurrence_count':c.execute('SELECT COUNT(*) FROM issue_feedback WHERE issue_id=?',(g['id'],)).fetchone()[0]} for g in groups]
    d['issue_group']=d['issue_groups'][0] if d['issue_groups'] else None
    return d
