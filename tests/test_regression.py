import unittest,tempfile
from pathlib import Path
from unittest.mock import patch
from devmini import core as c
class RegressionTests(unittest.TestCase):
 def test_approve_starts(self):
  with tempfile.TemporaryDirectory() as tmp,patch.object(c,'PROJECTS',Path(tmp)),patch.object(c,'pipeline') as worker:
   n='demo';c.workspace(n).mkdir(parents=True)
   c.save_project(n,{'status':'plan ready','approved':False,'tasks':[],'test':'','goal':'demo','round':0})
   c.approve_plan(n,['create file'],'')
   self.assertTrue(c.read(c.state(n))['approved'])
   self.assertEqual(c.read(c.state(n))['status'],'running')
   c.running[n].join(2);self.assertTrue(worker.called)
   c.running.pop(n,None);c.stop_events.pop(n,None)
 def test_stream(self):
  c.emit('stream-regression','start',role='coder',endpoint='GPU',model='test')
  c.emit('stream-regression','chunk',text='abc')
  self.assertEqual(c.activity('stream-regression')['chars'],3)
  self.assertEqual(c.stream_since('stream-regression',1)[-1]['text'],'abc')
 def test_original_gui_controls(self):
  html=(Path(__file__).resolve().parent.parent/'devmini/web/index.html').read_text(encoding='utf8')
  for feature in ('Reasoning / Thinking','Load new model','Project path','Check connection','Additional instructions for','Snapshots','Live LLM output','function connectStream'):
   with self.subTest(feature=feature):self.assertIn(feature,html)
if __name__=='__main__':unittest.main()
