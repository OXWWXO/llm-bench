import contextlib
import http.server
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from bench import demo, endpoint, frame, main, measure, visible_tokens, cost
from report import render

def cfg(api='responses'):
    return {'source':'synthetic','api':api,'model':'xx'}

def delta(t):
    return frame({'type':'response.output_text.delta','delta':t})
DONE = frame({'type':'response.completed','response':{'status':'completed'}})
def choice(text=None,end=None,probs=None):
    return frame({'choices':[{'index':0,'delta':{'content':text},'finish_reason':end,
                              'logprobs':{'content':probs} if probs else None}]})
CHAT_DONE = b'data: [DONE]\n\n'

class BenchmarkTests(unittest.TestCase):
    def test_utf8_crlf_split(self):
        data=(b': ping\n\n'+delta('文')).replace(b'\n',b'\r\n')
        i=data.index('文'.encode())+1
        r=measure([(0.1,data[:i]),(.35,data[i:]),(.55,delta('一个')),(.9,DONE)],cfg())
        self.assertEqual(r['ttft_s'],.35)
        self.assertAlmostEqual(r['post_chars_s'],10)
        self.assertEqual(r['duration_s'],.9)
    def test_same_receive_batch(self):
        r=measure([(1,delta('a')+delta('b')+DONE)],cfg())
        self.assertEqual(r['first_chars'],2)
        self.assertIsNone(r['post_chars_s'])
    def test_reasoning_and_done_not_content(self):
        r=measure([(.1,frame({'type':'response.reasoning_text.delta','delta':'do not count'})),
                   (.3,delta('A')),(.4,frame({'type':'response.output_text.done','text':'A'})),(.8,DONE)],cfg())
        self.assertEqual((r['ttft_s'],r['visible_chars']),(.3,1))
        self.assertIsNone(r['post_tokens_s'])
    def test_chat_logprob_tps(self):
        r=measure([(.1,choice('ab',probs=[{'bytes':[97,98]}])),
                   (.6,choice('xy',probs=[{'bytes':[120]},{'bytes':[121]}])),
                   (1,choice(end='stop')+frame({'choices':[],'usage':{'completion_tokens':50}})+CHAT_DONE)],cfg('chat'))
        self.assertEqual((r['post_tokens_s'],r['post_chars_s'],r['usage']['output']),(4,4,50))
        self.assertIsNone(visible_tokens([{'bytes':[90]}],'x'))
        self.assertIsNone(visible_tokens([{'bytes':None}],'x'))
    def test_incomplete(self):
        for data,api,status in [(b'data: nope\n\n','responses','invalid_event'),
                                (delta('hi'),'responses','unexpected_eof'),
                                (frame({'type':'response.failed'}),'responses','provider_error'),
                                (choice('x',end='length')+CHAT_DONE,'chat','incomplete'),
                                (CHAT_DONE,'chat','missing_finish'),
                                (DONE,'responses','no_visible_text')]:
            with self.subTest(status=status):
                r=measure([(.2,data)],cfg(api))
                self.assertEqual(r['status'],status); self.assertIsNone(r['post_chars_s'])
    def test_strict_sequence(self):
        r=measure([(.1,delta(' '.join(map(str,range(2001))))),(.3,DONE)],cfg(),True)
        self.assertEqual(r['verification'],'exact_match')
        r=measure([(.1,delta('0 1')),(.2,delta(' 4')),(.3,DONE)],cfg(),True)
        self.assertEqual(r['verification'],'mismatch')
        self.assertIsNone(r['post_chars_s'])
    def test_source_and_escaping(self):
        r=demo(False); r['settings']['scenario']='<script>alert(1)</script>'
        self.assertIn('&lt;script&gt;',render([r]))
        self.assertIn('模拟样本 · 非实测',render([r]))
        self.assertNotIn('<script>',render([r]))
        self.assertIsNone(demo(True)['post_chars_s'])
    def test_prices(self):
        self.assertAlmostEqual(cost({'input':100,'output':50,'cached_input':80},[2,1,3]),.00027)
        self.assertIsNone(cost({'input':100,'output':50},[2,1,3]))
        self.assertIsNone(cost({},[0,0,0]))
    def test_endpoints(self):
        for url in ['https://u:p@ex.org/v1','http://not-local.test','https://hi.test/?key=x','https://hi.test/#x']:
            with self.assertRaises(ValueError): endpoint(url,'chat')
        self.assertEqual(endpoint('http://[::1]:8080/v1/','chat')[1],'/v1/chat/completions')
    def test_cli_demo_compare(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)
            for cmd in [['demo','--out',tmp],['compare',str(p/'results.json'),'--out',str(p/'out')]]:
                ret=subprocess.run([sys.executable,str(Path(__file__).with_name('bench.py'))]+cmd,capture_output=True)
                self.assertEqual(ret.returncode,0,ret.stderr)
            self.assertIn('流式输出测量台',(p/'out'/'index.html').read_text('utf8'))
    def test_real_http_transport_without_inference(self):
        # Local synthetic provider. Exercises real HTTP, request encoding, SSE and failure sanitization.
        class Server(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                body=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                self.server.seen=(self.path,self.headers.get('Authorization'),body)
                if body['model']=='failure':
                    self.send_error(401,'test-secret'); return
                self.send_response(200); self.send_header('Content-Type','text/event-stream'); self.end_headers()
                self.wfile.write(delta('local simulated text')+DONE if self.path.endswith('/responses') else choice('local simulated text',end='stop')+CHAT_DONE)
            def log_message(self,*args): pass
        srv=http.server.HTTPServer(('127.0.0.1',0),Server)
        th=threading.Thread(target=srv.serve_forever,daemon=True); th.start()
        try:
            with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ,{'TEST_PROVIDER':'test-secret'}):
                for api,model,status in [('responses','fixture','ok'),('chat','fixture','ok'),('responses','failure','http_401')]:
                    argv=['run','--api',api,'--model',model,'--base-url',f'http://127.0.0.1:{srv.server_port}/v1',
                          '--key-env','TEST_PROVIDER','--out',tmp,'--prompt','private prompt']
                    with contextlib.redirect_stdout(io.StringIO()): ret=main(argv)
                    report=(Path(tmp)/'results.json').read_text('utf8')
                    self.assertEqual(json.loads(report)[0]['status'],status)
                    self.assertEqual(ret,int(status!='ok'))
                    for secret in ['test-secret','private prompt','local simulated text']:
                        self.assertNotIn(secret,report)
                    self.assertEqual(srv.seen[1],'Bearer test-secret')
                    self.assertTrue(srv.seen[2]['stream'])
        finally:
            srv.shutdown(); srv.server_close(); th.join()

if __name__=='__main__': unittest.main()
