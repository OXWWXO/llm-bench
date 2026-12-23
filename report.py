"""Static, portable report with no remote fonts, script, telemetry or API keys."""
from html import escape

CSS = """
:root{color-scheme:light;--ink:#152d30;--jade:#006b59;--muted:#465d5b;--stroke:#c4d2c8}*{box-sizing:border-box}
body{margin:0;color:var(--ink);font:16px/1.6 system-ui,'Microsoft Yahei',sans-serif;background:#f3f5eb}
main{max-width:1060px;margin:auto;padding:30px 26px 60px}header{display:flex;justify-content:space-between;align-items:center;border-bottom:1px solid var(--stroke);padding-bottom:12px;font:700 12px/1.6 monospace;letter-spacing:.1em}header b{background:#183b36;color:white;padding:3px 8px;border-radius:5px}
h1{font-size:clamp(35px,6vw,65px);line-height:1.1;letter-spacing:-.045em;margin:20px 0 12px}h2{font-size:25px;margin:4px 0 2px;overflow-wrap:anywhere}p{margin:6px 0 12px}.hero{padding:22px 0 20px}.eyebrow,small{display:block;font:650 12px/1.4 monospace;color:var(--muted);letter-spacing:.06em}.hero p{color:var(--muted);max-width:66ch}
article{background:#fffefa;border:1px solid var(--stroke);border-radius:18px;padding:23px;margin-bottom:18px}article>div:first-child{display:flex;justify-content:space-between;align-items:flex-start;gap:12px}.badge{border:1px solid #a4bdb3;color:#174b3c;background:#ddf6e3;border-radius:30px;padding:4px 10px;font-weight:700;font-size:12px;white-space:nowrap}.fake{background:#fff0c8;color:#674c02;border-color:#d8bf80}
.grid{display:grid;grid-template-columns:repeat(4,1fr);margin:19px 0 18px;border-block:1px solid var(--stroke);padding:15px 0;gap:15px}.grid b{display:block;font-size:clamp(21px,3vw,33px);line-height:1.4;font-variant-numeric:tabular-nums}.grid small{font-size:12px}.chart{background:#f1f5ec;border-radius:10px;padding:12px 16px}svg{width:100%;height:100px;display:block}.scale,.caption{display:flex;justify-content:space-between;color:var(--muted);font-size:12px;gap:8px}.caption{font-size:13px;display:block;margin:8px 0 0}.meta{margin:12px 0 0;font-size:14px;color:var(--muted);overflow-wrap:anywhere}.note{background:#173e36;color:#effbef;padding:17px 20px;border-radius:12px}.foot{color:var(--muted);font-size:13px}.warn{color:#812e14;font-weight:700}
.comparison{padding:18px 22px;background:#e7eee3;border:1px solid var(--stroke);border-radius:14px;margin-bottom:18px}.bargroup{margin-top:12px}.barrow{display:grid;align-items:center;grid-template-columns:minmax(70px,1fr) 3fr minmax(100px,1fr);gap:12px;font-size:13px}.barrow>span:first-child{overflow-wrap:anywhere}.barrow b{text-align:right}.barbox{height:6px;background:#d0dbd0;border-radius:9px;overflow:hidden}.barbox i{display:block;background:#22806e;height:100%}.bargroup .barrow:nth-of-type(even) i{background:#6f9452}
@media(max-width:650px){main{padding:18px 14px 40px}.grid{grid-template-columns:repeat(2,1fr)}article{padding:16px}.hero{padding:16px 0}.scale{font-size:11px}}
"""
def s(x):
    return '未提供' if x is None else escape(str(x),quote=True)
def n(x,unit='',digits=2):
    return '—' if x is None else f'{float(x):.{digits}f}'+unit

def plot(row):
    seq = row['timeline']
    if not seq: return '<div class="chart">没有收到可见正文。</div>'
    duration = max(float(row['duration_s']),1e-9)
    total = max(float(row['visible_chars']),1)
    pts=['0,90']; accum=0; y=90
    for t,count in seq:
        x=max(0,min(1000,1000*t/duration))
        pts.append(f'{x:.2f},{y:.2f}')
        accum += count
        y=max(3,90-85*accum/total)
        pts.append(f'{x:.2f},{y:.2f}')
    pts.append(f'1000,{y:.2f}')
    return f'''<div class="chart"><small>累计收到的正文字符数</small><svg viewBox="0 0 1000 100" preserveAspectRatio="none" role="img" aria-label="累计正文 {s(row['visible_chars'])} 字符，{s(row['text_batches'])} 批"><path d="M0 90H1000 M0 48H1000 M0 5H1000" stroke="#cad7cc" fill="none" stroke-dasharray="4 4"/><polyline points="{' '.join(pts)}" stroke="#008366" stroke-width="3" vector-effect="non-scaling-stroke" fill="none"/></svg><div class="scale"><span>请求发出 · 0 s</span><span>结束 · {n(duration,' s')}</span></div></div>'''

def card(row,idx):
    cfg=row['settings']; sim=cfg['source']=='synthetic'; state=row['status']; u=row['usage']
    title=cfg.get('scenario') or cfg['model']; price=row.get('estimated_usd')
    cards=[('首个正文批次 · TTFT',n(row['ttft_s'],' s',3)),('首批之后 · 字符/s',n(row['post_chars_s'])),('首批之后 · token/s',n(row['post_tokens_s'])),('请求至结束 · 总耗时',n(row['duration_s'],' s',3))]
    metrics=''.join(f'<div><small>{label}</small><b>{value}</b></div>' for label,value in cards)
    check={'not_requested':'未启用','exact_match':'完全一致','mismatch':'不一致'}.get(row['verification'],'未知')
    reason = ('正文一次到齐，不能测首批之后的速率。' if row['text_batches']==1 else
        '无可核验的逐 token 字节时只报告字符速率，不用字符数冒充 token。')
    return f'''<article><div><div><small>RUN {idx:02d} / {s(cfg['api']).upper()}</small><h2>{s(title)}</h2></div><span class="badge {'fake' if sim else ''}">{'模拟样本 · 非实测' if sim else 'API 请求实测'}</span></div>
<div class="grid">{metrics}</div>{plot(row)}
<p class="caption">{s(row['visible_chars'])} 字符 · {s(row['text_batches'])} 个可见批次 · 首批 {s(row['first_chars'])} 字符。{reason}</p>
<p class="meta"><strong>运行</strong>　{s(cfg.get('utc'))}　|　{s(cfg.get('host'))}　|　请求模型 {s(cfg['model'])}　|　返回模型 {s(row['returned_model'])}<br>
推理档 {s(cfg.get('effort') or '服务默认')}　|　速度标签 {s(cfg.get('speed_label') or '未注明')}　|　请求服务档 {s(cfg.get('tier') or '服务默认')}　|　返回档 {s(row.get('returned_tier'))}　|　输出上限 {s(cfg.get('limit'))} tokens　|　提示词指纹 {s(cfg.get('prompt_id'))}<br>
<strong>用量</strong>　输入 {s(u.get('input'))}　/　缓存输入 {s(u.get('cached_input'))}　/　输出 {s(u.get('output'))}　/　其中推理 {s(u.get('reasoning'))} tokens　|　估算费用 {('$'+n(price,'',6)) if price is not None else '未估算'}<br>
<strong>完整性</strong>　状态 <span class="{'' if state=='ok' else 'warn'}">{s(state)}</span>　|　0–2000 校验：{check}</p></article>'''

def comparison(rows):
    if len(rows) < 2: return ''
    groups = []
    for key, label, unit in [('ttft_s','首批等待','s'),('duration_s','总耗时','s'),
                             ('post_chars_s','后续正文','字符/s'),('post_tokens_s','已核验后续 TPS','token/s'),
                             ('estimated_usd','费用估算','USD')]:
        vals = [float(r[key]) for r in rows if r.get(key) is not None]
        if not vals: continue
        peak = max(vals) or 1
        bars = []
        for i,r in enumerate(rows):
            val = r.get(key)
            pct = 0 if val is None else max(0,min(100,float(val)*100/peak))
            title = r['settings'].get('scenario') or r['settings']['model']
            disp = ('—' if val is None else n(val, ' '+unit, 6 if unit=='USD' else 2))
            bars.append(f'<div class="barrow"><span>R{i+1:02d} · {s(title)}</span><span class="barbox"><i style="width:{pct:.3f}%"></i></span><b>{disp}</b></div>')
        groups.append(f'<div class="bargroup"><small>{label}</small>{"".join(bars)}</div>')
    return '<section class="comparison"><small>RUN COMPARISON</small><h2>同指标对照</h2><p class="caption">每项独立刻度；横条表示数值，不是综合得分。横线（—）表示不可测，不是零。</p>'+''.join(groups)+'</section>'

def render(rows):
    cards=''.join(card(r,i+1) for i,r in enumerate(rows))
    return f'''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta name="color-scheme" content="light"><title>LLM Bench · 流式输出测量台</title><style>{CSS}</style><main>
<header><span><b>LB</b>　LLM BENCH</span><span>LOCAL REPORT / 01</span></header><section class="hero"><small>STREAM OBSERVATORY　/　客户端观测</small><h1>流式输出测量台</h1><p>等第一段文字用了多久？之后又有多快？把同一次请求拆成两段看，而不是拿总 token 数除以总时间。</p></section>
{comparison(rows)}{cards}<p class="note">怎么读这条线？横轴是请求后的时间，纵轴是累积正文。台阶表示新文字抵达，平台表示暂时没有收到新正文，并不代表模型停止生成。</p>
<p class="foot">LLM Bench · 本地静态报告，不含提示词或正文。用量是服务返回的计数，推理 token 不计入可见输出速度；费用按自填单价估算，以服务商账单为准。</p></main></html>'''
