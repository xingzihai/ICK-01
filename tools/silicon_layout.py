"""Generate a self-contained SVG inspector of the SG13G2 fabric placement."""
import hashlib
import json
import re
from collections import Counter
from decimal import Decimal
from itertools import combinations

from .shared_common import ROOT, OUT, digest

FABRIC = ROOT/'build/silicon/fabric'
HTML = OUT/'silicon_layout.html'


def extract(folder=FABRIC):
    path = folder/'placed.def'
    raw = path.read_bytes()
    text = raw.split(b'END COMPONENTS', 1)[0].decode()
    if 'UNITS DISTANCE MICRONS 1000 ;' not in text:
        raise ValueError('expect nanometre coordinates')
    die = re.search(r'DIEAREA\s+\( 0 0 \) \( (\d+) (\d+) \)', text)
    dx, dy = map(int, die.groups())
    lef = folder/'partition.lef'
    size = re.search(r'^\s*SIZE ([\d.]+) BY ([\d.]+) ;', lef.read_text(), re.M)
    sizes = {'ick_projection': [int(Decimal(s)*1000) for s in size.groups()]}
    cap, activity = OUT/'silicon_capacity.json', OUT/'silicon_selective.json'
    for cell in json.loads(cap.read_text())['catalog'].values():
        sizes[cell['top']] = cell['lef_nm'][2:]
    cases = json.loads(activity.read_text())['cases']
    for n, c in enumerate(cases, 1):
        if (c['tokens'], c['code_macro_reads'], c['scale_macro_reads']) != (n, 8192*n, 512*((n+1)//2)):
            raise ValueError('unexpected selective read counts')
    if len(cases) != 8:
        raise ValueError('expected 8 read counts')
    blocks = []
    for name, cell, x, y, ori in re.findall(
            r'^\s*- (\S+) (RM_IHPSG13_\S+|ick_projection) \+ FIXED \( (\d+) (\d+) \) (\w+) ;', text, re.M):
        name = name.replace('\\', '')
        x, y = int(x), int(y)
        w, h = sizes[cell]
        if ori not in ('N','FS') or x+w > dx or y+h > dy:
            raise ValueError(name)
        index = int(re.search(r'\[(\d+)\]', name)[1])
        a = name.startswith('activations.')
        kind = ('AC' if '.code' in name else 'AS') if a else (
            'PE' if cell == 'ick_projection' else 'WS' if 'scale_ram' in name else 'W')
        blocks.append(dict(name=name, cell=cell, x=x, y=y, w=w, h=h, ori=ori, kind=kind, i=index))
    if (Counter(b['kind'] for b in blocks) != dict(AC=16, AS=4, W=64, WS=16, PE=16)
            or len({b['name'] for b in blocks}) != 116
            or Counter(b['i'] for b in blocks if b['kind'][0]!='A') != {k:12 for k in range(8)}):
        raise ValueError('missing or duplicate blocks')
    for p,q in combinations(blocks, 2):
        if all(p[k]<q[k]+q[s] and q[k]<p[k]+p[s] for k,s in [('x','w'),('y','h')]):
            raise ValueError('overlap',p,q)
    return dict(dx=dx,dy=dy,blocks=blocks,cases=cases,
                sha256=hashlib.sha256(raw).hexdigest(), inputs={p.name:digest(p) for p in [lef,cap,activity]})


PAGE = r'''<!doctype html>
<html lang="zh-CN"><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>八簇推理阵列 · 物理布图</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#0a1420;color:#e6eef8;font:14px/1.55 system-ui,sans-serif}
main{margin:auto;max-width:1480px;padding:24px 3%}header,.row,.bar{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap}
h1,h2,p{margin:0}h1{font-size:clamp(24px,3vw,38px);letter-spacing:.03em}h2{font-size:16px}
small,p,footer{color:#a5b7cd}small{font-size:12px;letter-spacing:.1em}strong{color:#63e4ca}
.mono,b,output,code{font-family:ui-monospace,monospace;font-variant-numeric:tabular-nums}b{font-size:20px}
.grid{display:grid;grid-template-columns:minmax(0,1fr) 316px;gap:16px;margin:20px 0}
section,aside{border:1px solid #293d54;border-radius:14px;background:#101f30;padding:17px}
aside{display:flex;flex-direction:column;gap:12px}hr{border:0;border-top:1px solid #304358;width:100%;margin:2px 0}
select,button{color:#fff;background:#1e354a;border:1px solid #47637c;padding:6px 10px;border-radius:6px;font:inherit}
button,input,select,label,.block{cursor:pointer}input{accent-color:#63e4ca}input[type=range]{width:100%;margin:2px 0}
.bar{justify-content:start;gap:9px 15px}svg{display:block;width:100%;margin:12px 0}svg text{pointer-events:none;font-family:ui-monospace,monospace}
.block.dim{opacity:.16}.block:hover rect,.block.active rect{stroke:white;stroke-width:26}
.key{display:inline-block;width:10px;height:10px;border-radius:2px;margin-right:5px}
code,footer{overflow-wrap:anywhere;font-size:12px}.name{min-height:70px;display:flex;flex-direction:column;justify-content:center;background:#0a1624;padding:9px;border-radius:6px}
output{color:#68e3d0;font-weight:bold}.meter{border-radius:5px;height:6px;background:#2b4659;overflow:hidden}.meter div{height:100%;background:#57d8be}
@media(max-width:930px){.grid{grid-template-columns:1fr}section,aside{padding:12px}}
</style>
<main><header><div><small>ICK　/　IHP SG13G2　·　v0.8</small><h1>八簇推理阵列</h1>
<p>100 个 SRAM 宏　·　16 个投影分区　·　共享激活窗口</p></div>
<div><small>芯片边界　/　mm</small><div><b id="size"></b></div><p id="area"></p></div></header>
<div class="grid"><section><div class="row"><div class="bar">
<select id="focus" aria-label="选择簇"><option value="all">全部 8 簇</option><option value="A">仅共享激活</option></select>
<label><input type="checkbox" id="grid" checked> 1 mm 网格</label>
<label><input type="checkbox" id="marks"> 朝向标记</label></div><button id="reset">重置</button></div>
<svg id="map" role="img" aria-label="八簇分区位置图，原点位于左下"></svg>
<div id="legend" class="bar"></div>
<p style="margin-top:12px">坐标原点在左下角，单位为 mm。点击区块查看尺寸。朝向标记指向单元局部正 Y 方向。选择单簇时保留共享激活区。</p>
</section><aside><div class="row"><h2>按需读取试验</h2><output id="count"></output></div>
<input type="range" id="tokens" min="1" max="8" value="8" aria-label="词元数">
<div class="row"><span>每波激活宏读次数</span><b id="reads"></b></div>
<div class="meter"><div id="fraction"></div></div>
<div class="row"><span id="enabled"></span><output id="saved"></output></div>
<p>滑动查看 4,096 次数据读和 512 次缩放读中启用的宏。未选通的激活宏变暗。每波写入仍为 4,224 次。读次数降幅不代表功耗降幅。</p>
<hr><div class="row"><h2 id="kind">区块详情</h2><output id="orientation"></output></div>
<select id="block" aria-label="选择区块"></select>
<div class="name"><code id="instance"></code><code id="cell"></code></div>
<div class="row">左下角 / μm <output id="xy"></output></div>
<div class="row">宽 × 高 / μm <output id="wh"></output></div>
<div class="row">轮廓面积 / mm² <output id="foot"></output></div>
<p id="status"></p></aside></div>
<footer>数据来自 OpenROAD placed.def、投影分区 LEF 和 SRAM LEF 轮廓。图中未显示标准单元或布线，空隙不等于可用面积。按需读取为可选 RTL 实验，未计入当前布局。<br>placed.def　SHA-256　<code id="sha"></code></footer></main>
<script id="data" type="application/json">__DATA__</script>
<script>
const $=id=>document.getElementById(id), show=(id,v)=>$(id).textContent=v;
const d=JSON.parse($('data').textContent), blocks=d.blocks, W=d.dx/1000,H=d.dy/1000;
const kinds={PE:['投影分区','#80b8fa'],W:['权重码字','#f1bc70'],WS:['权重缩放','#ff8f73'],AC:['激活码字','#53d5b9'],AS:['激活缩放','#b8ee91']};
const ns='http://www.w3.org/2000/svg';
function svg(parent,tag,attrs,label){const el=document.createElementNS(ns,tag);for(const k in attrs)el.setAttribute(k,attrs[k]);if(label!=null)el.textContent=label;parent.append(el);return el}
const map=$('map');map.setAttribute('viewBox',[-420,-90,W+500,H+480].join(' '));
svg(map,'rect',{width:W,height:H,fill:'#09131f',stroke:'#728ba3','stroke-width':12});
const mesh=svg(map,'g',{}), axis={fill:'#a0bad5','font-size':138,'text-anchor':'middle'};
for(let x=0;x<W;x+=1000){
 svg(mesh,'path',{d:'M'+x+' 0V'+H,stroke:'#2b435d','stroke-width':9});
 svg(mesh,'text',{x,y:H+220,...axis},x/1000)}
for(let y=1000;y<H;y+=1000){
 svg(mesh,'path',{d:'M0 '+(H-y)+'H'+W,stroke:'#2b435d','stroke-width':9});
 svg(mesh,'text',{x:-180,y:H-y+42,...axis},y/1000)}
show('size',W/1000+' × '+H/1000);
const macro=blocks.reduce((s,b)=>s+(b.kind==='PE'?0:b.w*b.h/1e12),0);
show('area','总面积 '+(W*H/1e6).toFixed(3)+' mm²　·　SRAM '+macro.toFixed(3)+' mm²');
show('sha',d.sha256);
for(let i=0;i<8;i++)$('focus').add(new Option('簇 '+i+' ＋ 共享区',i));
for(const [k,[label,color]] of Object.entries(kinds)){
 const entry=document.createElement('span'), swatch=document.createElement('i');swatch.className='key';swatch.style.background=color;entry.append(swatch,label+' '+blocks.filter(b=>b.kind===k).length);$('legend').append(entry)}
function title(b){return b.kind[0]==='A'?kinds[b.kind][0]+' '+b.i:'簇 '+b.i+' · '+kinds[b.kind][0]+' '+(b.kind==='PE'?b.name.slice(-2):b.name.split('store.')[1])}
const nodes=blocks.map((b,i)=>{
 const [x,y,w,h]=[b.x/1000,H-(b.y+b.h)/1000,b.w/1000,b.h/1000];
 const g=svg(map,'g',{class:'block',transform:'translate('+x+' '+y+')'});
 svg(g,'title',{},b.name+' / '+b.ori);
 svg(g,'rect',{width:w,height:h,fill:kinds[b.kind][1],rx:12});
 const label=b.kind==='PE'?'C'+b.i+' · '+b.name.slice(-2).toUpperCase():b.kind[0]==='A'?b.kind+' '+b.i:b.kind==='WS'?'S':b.cell.includes('x64')?'64':'32';
 svg(g,'text',{x:w/2,y:h/2+(h<150?24:36),'font-size':h<150?72:111,'font-weight':650,fill:'#0c2034','text-anchor':'middle'},label);
 svg(g,'path',{d:b.ori==='N'?'M18 70L50 13L82 70Z':'M18 '+(h-70)+'l32 57l32 -57Z',class:'mark',fill:'#19283a'});
 g.addEventListener('click',()=>{if(!visible(b))$('focus').value='all';refresh(i)});
 return g});
function visible(b){return b.kind[0]==='A'||$('focus').value==='all'||$('focus').value===String(b.i)}
function enabled(b,n){return b.kind==='AC'?b.i<2*n:b.kind==='AS'?b.i<Math.ceil(n/2):true}
function refresh(i){
 const n=+$('tokens').value, c=d.cases[n-1], reads=c.code_macro_reads+c.scale_macro_reads;
 show('count',n+' 词元');show('reads',reads.toLocaleString('en-US'));
 show('enabled','码字 '+(2*n)+'/16　缩放 '+Math.ceil(n/2)+'/4');
 show('saved','减少 '+(100-100*reads/67584).toFixed(1)+'%');$('fraction').style.width=100*reads/67584+'%';
 mesh.style.display=$('grid').checked?'':'none';
 $('block').replaceChildren();blocks.forEach((b,k)=>{
 if(visible(b))$('block').add(new Option(title(b),k));
 nodes[k].classList.toggle('dim',!visible(b)||!enabled(b,n));
 nodes[k].classList.toggle('active',k===i);
 nodes[k].querySelector('.mark').style.display=$('marks').checked?'':'none'});
 $('block').value=i;const b=blocks[i];
 show('kind',kinds[b.kind][0]);show('orientation',b.ori==='N'?'N · 正向':'FS · 上下镜像');
 show('instance',b.name);show('cell',b.cell);show('xy',b.x/1000+' , '+b.y/1000);
 show('wh',b.w/1000+' × '+b.h/1000);show('foot',(b.w*b.h/1e12).toFixed(6));
 show('status',b.kind[0]==='A'?'本波该宏读取 '+(enabled(b,n)?(b.kind==='AC'?4096:512):0)+' 次。':'该区块属于簇 '+b.i+'。按需读选通只控制共享激活宏。')}
for(const id of ['grid','marks','block','tokens'])$(id).oninput=()=>refresh(+$('block').value);
$('focus').onchange=()=>refresh(blocks.findIndex(b=>$('focus').value==='A'?b.kind==='AC':b.kind==='PE'&&visible(b)));
$('reset').onclick=()=>{$('tokens').value=8;$('focus').value='all';$('marks').checked=false;$('grid').checked=true;refresh(0)};
refresh(0);
</script></html>
'''


def render(data):
    return PAGE.replace('__DATA__', json.dumps(data,separators=(',',':')).replace('<',r'\u003c'))


def pages():
    for part,name,label in [('fabric',HTML,'第一版'),('local',OUT/'silicon_local_layout.html','分区端口版')]:
        data=extract(FABRIC.parent/part)
        yield name,render(data).replace('·　v0.8</small>',f'·　v0.8　·　{label}</small>')


if __name__ == '__main__':
    for path,content in pages():
        path.write_text(content,encoding='utf-8')
        print(path.name)
