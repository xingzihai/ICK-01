"""Generate a self-contained, scale-matched view of both routed A stores."""
import base64
from hashlib import sha256
import json
from pathlib import Path
import re
import struct

ROOT=Path(__file__).resolve().parents[1]
STD=ROOT/'build/physical07/download/NangateOpenCellLibrary.macro.mod.lef'
RAM=ROOT/'build/shared/physical/fakeram45_128x256.lef'
OUT=ROOT/'results/edge_layout.html'


def extract(variant,sizes):
    raw=(ROOT/f'build/edge/{variant}/routed.def').read_bytes()
    text=raw.decode()
    unit=int(re.search(r'UNITS DISTANCE MICRONS (\d+) ;',text)[1])
    w,h=map(int,re.search(r'DIEAREA \( 0 0 \) \( (\d+) (\d+) \)',text).groups())
    if unit!=2000: raise ValueError('unsupported DEF units')
    nets=text.split('\nNETS ')[1].split('END NETS')[0]
    wires=[]
    drivers=set()
    names=[]
    total=0
    for body in nets.split(' ;\n'):
        if '+ USE CLOCK' not in body: continue
        head,route=body.split('+ ROUTED ')
        names.append(head.strip().split()[1])
        drivers.update(re.findall(r'\( (\S+) Z \)',head))
        for item in re.split(r'\s+NEW ',route):
            if ' via' in item: continue
            m=re.fullmatch(r'metal(\d+) \( (\d+) (\d+) \) \( (\*|\d+) (\*|\d+)(?: 0)? \)',item.strip())
            if not m: raise ValueError(item)
            level,x,y=map(int,m.groups()[:3])
            a=x if m[4]=='*' else int(m[4])
            b=y if m[5]=='*' else int(m[5])
            if a!=x and b!=y: raise ValueError('nonrectilinear clock')
            wires.append([x/unit,y/unit,a/unit,b/unit,level,len(names)-1])
            total+=abs(x-a)+abs(y-b)
    parts=text.split('\nCOMPONENTS ')[1].split('END COMPONENTS')[0]
    parts=parts.replace('+ SOURCE TIMING ','')
    cells=re.findall(r'(?m)^    - (\S+) (\w+) \+ (?:FIXED|PLACED) \( (\d+) (\d+) \) (\w+) ;',parts)
    if len(cells)!=int(parts.split()[0]): raise ValueError('missing cells')
    keys=[]
    data=bytearray()
    blocks=[]
    for name,kind,x,y,orient in cells:
        x,y=int(x),int(y)
        match=re.fullmatch(r'delay_(\w+)_(\d+)_(\d+)',name)
        if match:
            port,bit,stage=match.groups()
            key=[port,kind,orient,*sizes[kind]]
            if key not in keys: keys.append(key)
            if x%380 or y%2800: raise ValueError('off site')
            data.extend(struct.pack('<HHHBB',x//380,y//2800,int(bit),int(stage),keys.index(key)))
            continue
        if kind=='fakeram45_128x256': role='ram'
        elif name in drivers and re.fullmatch(r'(?:CLK)?BUF_X\d+',kind): role='clock'
        elif re.fullmatch(r'hold\d+',name): role='hold'
        else: continue
        blocks.append([role,name.replace('\\',''),kind,orient,x/unit,y/unit,*sizes[kind]])
    if sum(b[0]=='ram' for b in blocks)!=9 or not wires or not data: raise ValueError('incomplete layout')
    return dict(id=variant,w=w/unit,h=h/unit,sha=sha256(raw).hexdigest(),wires=wires,names=names,
                length=total/unit,keys=keys,data=base64.b64encode(data).decode(),blocks=blocks)


PAGE=r'''<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>九宏激活存储 · 布局对照</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#f3f5f7;color:#142b3b;font:14px/1.55 system-ui,"Microsoft YaHei",sans-serif;font-variant-numeric:tabular-nums}
main{width:min(1110px,96%);margin:20px auto}h1{font-size:clamp(22px,3vw,29px);margin:0}header,.bar{display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap}
small,p{color:#516975}p{margin:6px 0 13px}code{color:#276784;font-size:12px}article,aside{background:white;border:1px solid #dbe3e8;border-radius:12px;padding:16px}
section{display:grid;grid-template-columns:minmax(0,2.15fr) minmax(310px,1fr);gap:16px;align-items:start}
.bar{margin-bottom:12px}label{cursor:pointer;white-space:nowrap}input{accent-color:#215870}i{display:inline-block;width:10px;height:10px;border-radius:2px;margin:0 5px 0 2px}
#clip{overflow:auto;max-height:82vh}#boards{display:grid;grid-template-columns:528fr 464fr;gap:16px;min-width:470px}canvas{display:block;width:100%;background:#0e2232;cursor:crosshair}
h2{font-size:16px;margin:0 0 8px}h3{font-size:14px;margin:0 0 5px}table{border-collapse:collapse;width:100%;font-size:13px}td,th{padding:6px 0;text-align:right;border-bottom:1px solid #edf1f4}td:first-child,th:first-child{text-align:left}
#read{background:#10293b;color:#e9ffff;min-height:124px;padding:12px;border-radius:8px;white-space:pre-wrap;overflow-wrap:anywhere;font:13px/1.65 monospace}
aside{position:sticky;top:8px}b{color:#086b63}select{padding:3px;border:1px solid #bfd1dd;border-radius:4px}
summary{cursor:pointer}details{margin-top:12px}pre{white-space:pre-wrap;overflow-wrap:anywhere;font:11px/1.6 monospace}
@media(max-width:850px){section{grid-template-columns:1fr}aside{position:static}article{padding:9px}#boards{gap:8px}#clip{max-height:none}}
</style>
<main><header><h1>九宏激活存储 · 布局对照</h1><code>ICK / 0.7　ROUTED DEF</code></header>
<p>两图等比例，原点在各自左下角。单击图中单元可锁定坐标，再次单击解锁。</p>
<section><article><div class="bar"><div id="legend"></div><label>放大 <select id="zoom"><option>1</option><option>2</option><option>4</option></select> ×</label></div>
<div id="clip"><div id="boards"></div></div></article>
<aside><h2>占地与布线</h2><div id="stats"></div><p id="diff"></p><h2>坐标探针</h2><div id="read">在左图或右图移动指针。长度单位为 μm。</div>
<p>宏与延迟单元按 LEF 外形绘制。时钟线取 DEF 中标记为 USE CLOCK 的线段，亮点标示这些网上的缓冲驱动。线宽与亮点为便于辨认而放大。</p>
<small>输入延迟按 delay_ 实例统计，保持修复按 hold 加序号统计。其余逻辑、信号走线、过孔和供电网未显示。框内空白不能视作可用面积。</small>
<details><summary>宏左下角与源文件摘要</summary><pre id="sources"></pre></details></aside></section></main>
<script>
const data=__DATA__, $=id=>document.getElementById(id), colors={ram:'#237e85',delay:'#ffa34c',hold:'#fa618e',clock:'#a4edff'},on={};
for(const [i,k] of Object.keys(colors).entries()){
 const label=document.createElement('label');label.innerHTML='<input type=checkbox checked><i style="background:'+colors[k]+'"></i>'+['存储宏','输入延迟','保持修复','时钟'][i];
 $('legend').append(label);on[k]=true;label.firstChild.onchange=e=>{on[k]=e.target.checked;draw()}
}
let locked=false;
for(const d of data){
 const bytes=Uint8Array.from(atob(d.data),x=>x.charCodeAt(0)),v=new DataView(bytes.buffer);
 d.n=bytes.length/8;
 for(let j=0;j<bytes.length;j+=8){
  const [port,type,ori,w,h]=d.keys[v.getUint8(j+7)];
  d.blocks.push(['delay','delay_'+port+'_'+v.getUint16(j+4,true)+'_'+v.getUint8(j+6),type,ori,v.getUint16(j,true)*.19,v.getUint16(j+2,true)*1.4,w,h]);
 }
 const pane=document.createElement('div');pane.innerHTML='<h3>'+d.id+'　'+d.w+' × '+d.h+' μm</h3>';
 d.c=document.createElement('canvas');pane.append(d.c);$('boards').append(pane);
 function probe(e){
  if(locked)return;
  const rect=d.c.getBoundingClientRect(),x=(e.clientX-rect.left)*d.w/rect.width,y=d.h-(e.clientY-rect.top)*d.h/rect.height;
  const hit=d.blocks.find(a=>on[a[0]]&&x>=a[4]&&y>=a[5]&&x<=a[4]+a[6]&&y<=a[5]+a[7]);
  let msg=d.id+'   x '+x.toFixed(3)+'   y '+y.toFixed(3);
  if(hit)msg+='\n'+hit[1]+'\n'+hit[2]+'  '+hit[3]+'\n左下 '+hit[4].toFixed(3)+', '+hit[5].toFixed(3)+'\n尺寸 '+hit[6]+' × '+hit[7];
  else if(on.clock){
   const line=d.wires.find(([a,b,c,f])=>Math.hypot(Math.max(Math.min(a,c)-x,x-Math.max(a,c),0),Math.max(Math.min(b,f)-y,y-Math.max(b,f),0))<2);
   if(line)msg+='\n邻近时钟 '+d.names[line[5]]+'　M'+line[4]+'\n'+line.slice(0,2).join(', ')+' → '+line.slice(2,4).join(', ');
  }
  $('read').textContent=msg;
 }
 d.c.onpointermove=probe;d.c.onclick=e=>{if(locked)locked=false;else{probe(e);locked=true}};
 $('sources').textContent+='build/edge/'+d.id+'/routed.def\nSHA-256 '+d.sha+'\n'+d.blocks.filter(a=>a[0]=='ram').map(a=>a[1]+'  '+a[4]+', '+a[5]).join('\n')+'\n\n';
}
function draw(){
 const zoom=+$('zoom').value;$('boards').style.width=zoom*100+'%';
 for(const d of data){
  const g=d.c.getContext('2d'),scale=zoom>2?3:2;
  d.c.width=d.w*scale;d.c.height=d.h*scale;g.scale(scale,scale);
  g.fillStyle='#0e2232';g.fillRect(0,0,d.w,d.h);
  g.strokeStyle='#203947';g.lineWidth=.8;g.beginPath();
  for(let x=100;x<d.w;x+=100){g.moveTo(x,0);g.lineTo(x,d.h)}
  for(let y=100;y<d.h;y+=100){g.moveTo(0,d.h-y);g.lineTo(d.w,d.h-y)}g.stroke();
  for(const k of ['ram','delay','hold','clock']){
   if(!on[k])continue;
   if(k==='clock'){
    g.beginPath();g.strokeStyle='#c0f1ff';g.lineWidth=1.25;g.globalAlpha=.84;
    for(const [x,y,a,b] of d.wires){g.moveTo(x,d.h-y);g.lineTo(a,d.h-b)}g.stroke();g.globalAlpha=1;
   }
   g.fillStyle=colors[k];
   for(const [role,name,type,ori,x,y,w,h] of d.blocks){
    if(role!==k)continue;
    g.fillRect(x,d.h-y-h,w,h);
    if(k==='clock'){g.beginPath();g.arc(x+w/2,d.h-y-h/2,3,0,7);g.fill()}
    if(k==='ram'){
     g.fillStyle='#e7ffff';g.textAlign='center';g.font='bold 18px sans-serif';
     g.fillText(name==='scale_ram'?'比例':name.match(/\d+/)[0]+' · '+(name.endsWith('hi')?'高位':'低位'),x+w/2,d.h-y-h/2);
     g.font='13px monospace';g.fillText(x+', '+y,x+w/2,d.h-y-h/2+21);g.fillStyle=colors[k];
    }
   }
  }
  g.fillStyle='#ffffff';g.fillRect(16,16,100,3);g.textAlign='left';g.font='14px sans-serif';g.fillText('100 μm',16,37);
 }
}
$('zoom').onchange=draw;draw();
const count=k=>d=>d.blocks.filter(a=>a[0]===k).length;
const metrics=[['外框 mm²',d=>(d.w*d.h/1e6).toFixed(5)],['存储宏',count('ram')],['输入延迟',d=>d.n],['保持修复',count('hold')],['时钟驱动',count('clock')],['时钟网',d=>d.names.length],['时钟线长 mm',d=>(d.length/1000).toFixed(4)]];
$('stats').innerHTML='<table><tr><th>项目</th><th>padded</th><th>trim</th></tr>'+metrics.map(([k,f])=>'<tr><td>'+k+'</td>'+data.map(d=>'<td>'+f(d).toLocaleString('en')+'</td>').join('')+'</tr>').join('')+'</table>';
const [a,b]=data;$('diff').innerHTML='trim 外框面积减少 <b>'+((1-b.w*b.h/(a.w*a.h))*100).toFixed(2)+'%</b>，输入延迟单元减少 <b>'+(a.n-b.n).toLocaleString('en')+'</b> 个。';
</script></html>'''


def main():
    sizes={k:(float(w),float(h)) for path in (STD,RAM)
           for k,w,h in re.findall(r'(?ms)^MACRO (\w+)\n.*?^  SIZE ([\d.]+) BY ([\d.]+) ;',path.read_text())}
    data=[extract(k,sizes) for k in ('padded','trim')]
    page=PAGE.replace('__DATA__',json.dumps(data,separators=(',',':')).replace('<','\\u003c'))
    if len(page.encode())>=1000000: raise ValueError('oversized page')
    OUT.write_text(page)
    print(OUT,len(page.encode()),[(d['id'],len(d['wires']),d['length']) for d in data])


if __name__=='__main__':
    main()
