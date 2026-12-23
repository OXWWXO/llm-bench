"""Local SSE benchmark. Stdlib only. No credentials/network needed for demo."""
import argparse
import datetime as dt
import hashlib
import http.client
import json
import math
import os
from pathlib import Path
import re
import socket
import time
from urllib.parse import urlsplit

from report import render

SEQ_PROMPT = "请直接输出从 0 到 2000 的所有整数（含两端），按升序排列，数字之间仅用一个半角空格。只输出这一行，不要加说明或代码块。请由模型直接生成，不要运行代码。"
DEFAULT_PROMPT = "用三段中文解释数据包经过路由器时 TTL 如何变化，再举一个例子。"
MAX = 8 * 1024 * 1024

class BadStream(Exception):
    pass

def endpoint(base, api):
    u = urlsplit(base)
    if (not u.hostname or u.username is not None or u.password is not None
        or u.query or u.fragment or not (u.scheme == 'https' or
        (u.scheme == 'http' and u.hostname in ('localhost','127.0.0.1','::1')))):
        raise ValueError("仅接受 HTTPS API 根地址；本机回环地址可用 HTTP。不能含账号、查询串或片段。")
    return u, u.path.rstrip('/') + ('/responses' if api == 'responses' else '/chat/completions')

class SSE:
    def __init__(self):
        self.buf = b''
        self.lines = []
        self.count = 0

    def feed(self, data):
        self.count += len(data)
        if self.count > MAX:
            raise BadStream('response_too_large')
        self.buf += data
        while b'\n' in self.buf:
            line, self.buf = self.buf.split(b'\n', 1)
            line = line.removesuffix(b'\r')
            if not line:
                if self.lines:
                    event = b'\n'.join(self.lines).decode('utf-8')
                    self.lines = []
                    yield event
            elif line.startswith(b'data:'):
                self.lines.append(line[5:].removeprefix(b' '))

def ident(s):
    # Retain model/settings identifiers only; never store arbitrary diagnostic strings.
    return s if isinstance(s, str) and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:/-]{0,150}', s) else None

def num(x):
    return x if type(x) is int and x >= 0 else None

def usage(raw):
    if not isinstance(raw, dict):
        return {}
    details = raw.get('output_tokens_details') or raw.get('completion_tokens_details') or {}
    inp = raw.get('input_tokens_details') or raw.get('prompt_tokens_details') or {}
    return {'cached_input':num(inp.get('cached_tokens')) if isinstance(inp,dict) else None,
            'input':num(raw.get('input_tokens',raw.get('prompt_tokens'))),
            'output':num(raw.get('output_tokens',raw.get('completion_tokens'))),
            'reasoning':num(details.get('reasoning_tokens')) if isinstance(details,dict) else None}

def cost(used, prices):
    """Optional USD estimate, not a provider invoice; no assumed live prices."""
    if not prices or used.get('input') is None or used.get('output') is None: return None
    normal, cached_rate, out_rate = prices
    cached = used.get('cached_input')
    if cached is None:
        if normal != cached_rate: return None
        cached = 0
    if cached > used['input']: return None
    return ((used['input']-cached)*normal+cached*cached_rate+used['output']*out_rate)/1e6

def visible_tokens(entries, text):
    """Count provider token records only when their bytes reproduce this delta."""
    if not isinstance(entries,list) or not entries:
        return None
    try:
        rebuilt = b''.join(bytes(x['bytes']) for x in entries if isinstance(x['bytes'], list))
        if rebuilt == text.encode('utf-8') and all(isinstance(x['bytes'],list) and x['bytes'] for x in entries):
            return len(entries)
    except (KeyError,TypeError,ValueError,OverflowError):
        pass
    return None

def measure(reads, settings, sequence=False, elapsed=None):
    """reads yields (monotonic seconds since request start, newly received bytes)."""
    parser, batches, pieces = SSE(), [], []
    last = 0.0
    state, billed, actual, tier = 'unexpected_eof', {}, None, None
    ended = False
    finish = None
    try:
        for t, data in reads:
            last = t
            for event in parser.feed(data):
                if event == '[DONE]' and settings['api'] == 'chat':
                    state = 'ok' if finish == 'stop' else ('missing_finish' if finish is None else 'incomplete')
                    ended = True
                    break
                obj = json.loads(event)
                if not isinstance(obj,dict): raise BadStream('invalid_event')
                typ, text, tokens = obj.get('type'), None, None
                if 'error' in obj or typ in ('error','response.failed'): raise BadStream('provider_error')
                if settings['api'] == 'responses':
                    meta = obj.get('response') or {}
                    actual = ident(meta.get('model')) or actual
                    tier = ident(meta.get('service_tier')) or tier
                    if typ == 'response.output_text.delta':
                        text = obj.get('delta')
                        tokens = obj.get('logprobs')
                    elif typ in ('response.completed', 'response.incomplete'):
                        billed = usage(meta.get('usage'))
                        state = 'ok' if typ == 'response.completed' and meta.get('status','completed') == 'completed' else 'incomplete'
                        ended = True
                        break
                else:
                    actual = ident(obj.get('model')) or actual
                    tier = ident(obj.get('service_tier')) or tier
                    billed = usage(obj.get('usage')) or billed
                    for choice in (obj.get('choices') or []):
                        if choice.get('index', 0) != 0: continue
                        text = (choice.get('delta') or {}).get('content')
                        tokens = (choice.get('logprobs') or {}).get('content')
                        finish = choice.get('finish_reason') or finish
                        break
                if isinstance(text,str) and text:
                    k = visible_tokens(tokens, text)
                    pieces.append(text)
                    if not batches or batches[-1][0] != t:
                        batches.append([t,0,0])
                    b = batches[-1]
                    b[1] += len(text)
                    b[2] = b[2]+k if b[2] is not None and k is not None else None
            if ended: break
    except BadStream as e:
        state = str(e)
    except (OSError, http.client.HTTPException):
        state = 'transport_error'
    except (UnicodeError, ValueError, TypeError, AttributeError, KeyError):
        state = 'invalid_event'
    if not ended and elapsed: last = elapsed()
    answer = ''.join(pieces)
    if state == 'ok' and not answer: state = 'no_visible_text'
    verify = 'not_requested'
    if sequence:
        verify = 'exact_match' if answer == ' '.join(map(str,range(2001))) else 'mismatch'
    window = batches[-1][0] - batches[0][0] if batches else 0
    rate_ok = state == 'ok' and verify != 'mismatch' and window > 0
    later = batches[1:]
    return {'schema':1,'settings':settings,'status':state,'verification':verify,
            'estimated_usd':cost(billed,settings.get('prices')) if state == 'ok' else None,'returned_model':actual,'returned_tier':tier,'usage':billed,'duration_s':last,
            'ttft_s':batches[0][0] if batches else None,'visible_chars':len(answer),
            'first_chars':batches[0][1] if batches else 0,'text_batches':len(batches),
            'post_chars_s':sum(x[1] for x in later)/window if rate_ok else None,
            'post_tokens_s':sum(x[2] for x in later)/window if rate_ok and all(x[2] is not None for x in batches) else None,
            'timeline':[[t,n] for t,n,_ in batches]}

def payload(a, prompt):
    body = {'model':a.model,'stream':True}
    if a.api == 'responses':
        body.update(input=prompt,store=False,max_output_tokens=a.limit)
        if a.effort: body['reasoning'] = {'effort':a.effort}
        if a.logprobs: body['include'] = ['message.output_text.logprobs']
    else:
        body.update(messages=[{'role':'user','content':prompt}],max_completion_tokens=a.limit,
                    stream_options={'include_usage':True})
        if a.effort: body['reasoning_effort'] = a.effort
        if a.logprobs: body['logprobs'] = True
    if a.tier: body['service_tier'] = a.tier
    return body

def request(a,prompt):
    u, path = endpoint(a.base_url,a.api)
    key = os.getenv(a.key_env)
    # A custom host must not accidentally receive a user's default OpenAI key.
    if not key and not a.local_no_key: raise ValueError("未找到指定环境变量中的 API Key。")
    if a.local_no_key and u.hostname not in ('localhost','127.0.0.1','::1'): raise ValueError("--local-no-key 只允许回环地址")
    if (u.hostname != 'api.openai.com' or (u.port or 443) != 443) and a.key_env == 'OPENAI_API_KEY' and not a.local_no_key:
        raise ValueError("自定义服务请用 --key-env 指定独立环境变量，避免误发 OpenAI Key。")
    headers = {'Content-Type':'application/json','Accept':'text/event-stream','Accept-Encoding':'identity'}
    if key and not a.local_no_key: headers['Authorization'] = 'Bearer ' + key
    data = json.dumps(payload(a,prompt),ensure_ascii=False).encode('utf8')
    cfg = dict(speed_label=a.speed_label,prices=a.prices,source='live',api=a.api,model=a.model,host=u.hostname,effort=a.effort,
               tier=a.tier,limit=a.limit,logprobs=a.logprobs,timeout_s=a.timeout,
               prompt_id=hashlib.sha256(prompt.encode()).hexdigest()[:16],sequence=a.sequence,
               utc=dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds'))
    start = time.perf_counter()
    clock = lambda: time.perf_counter()-start
    def reads():
        klass = http.client.HTTPSConnection if u.scheme == 'https' else http.client.HTTPConnection
        conn = klass(u.hostname, u.port, timeout=a.timeout)
        try:
            conn.request('POST',path,body=data,headers=headers)
            r = conn.getresponse()
            if r.status != 200: raise BadStream('http_'+str(r.status))
            if r.getheader('Content-Type','').split(';')[0].strip().lower() != 'text/event-stream':
                raise BadStream('not_sse')
            while True:
                chunk = r.read1(16384)
                t = clock()
                if not chunk: break
                yield t,chunk
        except (socket.timeout, TimeoutError):
            raise BadStream('timeout') from None
        finally:
            conn.close()
    stream = reads()
    try: return measure(stream,cfg,a.sequence,clock)
    finally: stream.close()

def frame(x):
    return ('data: '+json.dumps(x,ensure_ascii=False)+'\n\n').encode('utf-8')

def demo(burst):
    words = ['首字不是整段，','首包也不等于一个 token。','比较首包之后，','才能分清等待与输出。']
    def chunks():
        for i, word in enumerate(words):
            yield (0.73 if burst else [.24,.36,.53,.71][i]), frame({'type':'response.output_text.delta','delta':word})
        yield .81,frame({'type':'response.completed','response':{'model':'fixture-v1','usage':{'input_tokens':18,'output_tokens':45,'output_tokens_details':{'reasoning_tokens':12}}}})
    return measure(chunks(),dict(source='synthetic',api='responses',model='fixture-v1',host='offline',
        scenario='整段同时到达' if burst else '分批到达',effort=None,tier=None,logprobs=False,limit=128,utc='离线固定样本'))

def write(reports, dest):
    out = Path(dest)
    out.mkdir(parents=True,exist_ok=True)
    (out/'results.json').write_text(json.dumps(reports,ensure_ascii=False,indent=2),encoding='utf8')
    (out/'index.html').write_text(render(reports),encoding='utf8')
    print(str(out/'index.html'))

def main(argv=None):
    p = argparse.ArgumentParser(description='LLM Bench · 流式输出测量台')
    sub = p.add_subparsers(dest='cmd',required=True)
    d = sub.add_parser('demo',help='生成离线模拟报告（不联网）')
    d.add_argument('--out',default='bench-demo')
    a = sub.add_parser('run',help='发送一次真实 API 请求（可能收费）')
    a.add_argument('--out',default='bench-run')
    a.add_argument('--api',choices=['chat','responses'],default='responses')
    a.add_argument('--model',required=True)
    a.add_argument('--base-url',default='https://api.openai.com/v1')
    a.add_argument('--key-env',default='OPENAI_API_KEY')
    a.add_argument('--local-no-key',action='store_true')
    a.add_argument('--effort'); a.add_argument('--tier')
    a.add_argument('--speed-label',help='仅记录已知的速度设置标签，不发送给服务端')
    a.add_argument('--prices',nargs=3,type=float,metavar=('INPUT','CACHED_INPUT','OUTPUT'),help='可选：每百万 token 的美元单价')
    a.add_argument('--logprobs',action='store_true',help='请求逐 token 字节；并非所有模型都支持')
    a.add_argument('--limit',type=int,default=1024)
    a.add_argument('--timeout',type=int,default=90)
    g = a.add_mutually_exclusive_group()
    g.add_argument('--prompt'); g.add_argument('--sequence',action='store_true')
    r = sub.add_parser('compare',help='将多次已有结果合并为离线对照页')
    r.add_argument('files',nargs='+'); r.add_argument('--out',default='bench-compare')
    args = p.parse_args(argv)
    try:
        if args.cmd == 'demo': rows = [demo(False),demo(True)]
        elif args.cmd == 'run':
            if args.limit < 1 or args.timeout < 1 or not ident(args.model): raise ValueError('模型名、超时或输出上限无效。')
            if any(v is not None and not ident(v) for v in (args.effort,args.tier,args.speed_label)): raise ValueError('推理档或服务档无效。')
            if args.prices and any(not math.isfinite(v) or v < 0 for v in args.prices): raise ValueError('单价必须是非负有限数。')
            rows = [request(args, SEQ_PROMPT if args.sequence else (args.prompt or DEFAULT_PROMPT))]
        else:
            rows = []
            for f in args.files:
                src = json.loads(Path(f).read_text(encoding='utf8'))
                if not isinstance(src,list) or not all(isinstance(x,dict) and x.get('schema')==1 for x in src): raise ValueError('无法识别报告格式。')
                rows.extend(src)
            if not rows: raise ValueError('至少需要一条记录。')
        write(rows,args.out)
        return int(any(x['status']!='ok' or x['verification']=='mismatch' for x in rows))
    except (OSError,ValueError,TypeError,KeyError,AttributeError) as e:
        if isinstance(e,ValueError) and str(e).isascii() is False: p.error(str(e))
        p.error('输入文件、地址或参数无效，或无法写入输出目录。')
if __name__ == '__main__':
    raise SystemExit(main())
