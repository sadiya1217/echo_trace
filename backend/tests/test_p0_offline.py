import os, sys, tempfile, unittest
from unittest.mock import patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
from echotrace import db
from echotrace.providers import analyze, Unavailable
from echotrace.services import process

class OfflineFlowTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        db.PATH=os.path.join(self.temp.name,'test.sqlite3')
        for name in ('GROQ_API_KEY','HINDSIGHT_API_KEY','HINDSIGHT_BANK_ID','BAND_API_KEY'):
            os.environ.pop(name,None)
        db.init()
    def tearDown(self): self.temp.cleanup()
    def add(self,fid,text):
        with db.connect() as c:
            c.execute("INSERT INTO feedback(id,original_text,response_language,created_at,status,analysis_status,memory_status) VALUES(?,?,?,?,'accepted','queued','queued')",(fid,text,'en',db.now()))
    def test_original_preserved_and_demo_labelled(self):
        original='Charged twice, but order has no confirmation.'
        self.add('fb_one',original)
        with db.connect() as c: row=c.execute('SELECT * FROM feedback WHERE id=?',('fb_one',)).fetchone()
        result=process('fb_one')
        self.assertEqual(result['original_text'],original)
        self.assertEqual(result['analysis_status'],'succeeded')
        self.assertEqual(result['memory_status'],'unavailable')
        self.assertIn('OFFLINE DEMO',result['analysis_json'])
    def test_recurrence_counts_identical_issue_titles(self):
        for fid in ('fb_one','fb_two'):
            self.add(fid,'Charged twice, but order has no confirmation.')
            process(fid)
        with db.connect() as c:
            count=c.execute('SELECT COUNT(*) FROM issue_feedback').fetchone()[0]
            groups=c.execute('SELECT COUNT(DISTINCT issue_id) FROM issue_feedback').fetchone()[0]
        self.assertEqual(count,2)
        self.assertEqual(groups,1)
    def test_script_detection_for_initial_languages(self):
        examples={'en':'The order is delayed','hi':'ऑर्डर अभी तक नहीं आया','te':'నా ఆర్డర్ ఇంకా రాలేదు','ta':'என் ஆர்டர் இன்னும் வரவில்லை'}
        for code,text in examples.items(): self.assertEqual(analyze(text,'en',[])['detected_language'],code)
    def test_groq_failure_keeps_accepted_feedback_and_retry_job(self):
        self.add('fb_retry','Checkout fails on the final step.')
        with patch('echotrace.services.analyze',side_effect=Unavailable('timeout')):
            row=process('fb_retry')
        self.assertEqual(row['status'],'retry_pending')
        with db.connect() as c:
            saved=c.execute('SELECT original_text FROM feedback WHERE id=?',('fb_retry',)).fetchone()
            job=c.execute("SELECT task FROM outbox WHERE feedback_id=?",('fb_retry',)).fetchone()
        self.assertEqual(saved['original_text'],'Checkout fails on the final step.')
        self.assertEqual(job['task'],'analysis')
    def test_hindsight_outage_is_partial_and_queued(self):
        self.add('fb_memory','The mobile app crashes after login.')
        class BrokenMemory:
            ready=True
            def recall(self,text): raise Unavailable('memory down')
            def retain(self,*args): raise Unavailable('memory down')
        analysis={'detected_language':'en','sentiment':'negative','topics':['login'],'keywords':['crash'],'issues':[{'title':'App crash after login','severity':'medium','evidence':'The mobile app crashes after login.'}],'insight':'Login crash reported.','memory_influence':[]}
        with patch('echotrace.services.Hindsight',BrokenMemory), patch('echotrace.services.analyze',return_value=analysis):
            row=process('fb_memory')
        self.assertEqual(row['status'],'partial')
        with db.connect() as c:
            tasks={r['task'] for r in c.execute('SELECT task FROM outbox WHERE feedback_id=?',('fb_memory',)).fetchall()}
        self.assertEqual(tasks,{'recall','retain'})

if __name__=='__main__': unittest.main()
