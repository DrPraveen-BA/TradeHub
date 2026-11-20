"""Self-contained canvas charting for the Charts tab (no internet / libraries needed)."""

CHART_HTML = """
<div class="card"><div style="display:flex;flex-wrap:wrap;gap:8px;align-items:center">
 <select id="chSym" class="f" style="width:220px"></select>
 <span class="mute">Range</span>
 <button class="rb" data-r="63">3M</button><button class="rb" data-r="126">6M</button><button class="rb on" data-r="260">1Y</button>
 <span class="mute" style="margin-left:8px">Overlays</span>
 <label><input type="checkbox" id="oEMA" checked> EMA 20/50/200</label>
 <label><input type="checkbox" id="oBB"> Bollinger</label>
 <label><input type="checkbox" id="oST" checked> Supertrend</label>
 <label><input type="checkbox" id="oSAR"> Parabolic SAR</label>
 <label><input type="checkbox" id="oPAT" checked> Candle patterns</label>
 <label><input type="checkbox" id="oLV" checked> Swing levels</label>
</div></div>
<div style="display:grid;grid-template-columns:minmax(0,3fr) minmax(280px,1fr);gap:14px">
 <div class="card" style="position:relative;padding:8px"><canvas id="chCv" style="width:100%;height:640px;display:block"></canvas>
  <div id="chTip" class="chtip" style="display:none"></div></div>
 <div id="chSide"></div>
</div>
<div class="card"><h3>Strategy votes (swing horizon)</h3><div id="chVotes"></div>
<p class="note">Each strategy votes −1 (bearish) … +1 (bullish). Trend strategies count more when ADX &gt; 25 (trending); mean-reversion counts more when ADX &lt; 18 (ranging). Act when most lenses agree.</p></div>
"""

CHART_CSS = """
.rb{background:var(--panel);border:1px solid var(--line);color:var(--ink);border-radius:6px;padding:4px 10px;cursor:pointer}
.rb.on{border-color:var(--acc);color:var(--acc)}
.chtip{position:absolute;pointer-events:none;background:var(--panel);border:1px solid var(--line);border-radius:6px;padding:6px 8px;font-size:12px;box-shadow:0 4px 14px rgba(0,0,0,.25);white-space:nowrap}
.dec{border:1px solid var(--line);border-radius:10px;padding:10px 12px;margin-bottom:10px}
.dec .act{font-size:18px;font-weight:650}
label{font-size:13px;color:var(--mute)}
"""

CHART_JS = r"""
(function(){
const D = window.TH_CHARTS || {}; const syms = Object.keys(D);
const sel = document.getElementById('chSym'); if(!sel || !syms.length){ if(sel) sel.outerHTML='<span class="mute">No chart data — run daily.</span>'; return; }
syms.forEach(s=>{const o=document.createElement('option');o.value=s;const d=D[s].dec.swing;o.textContent=s+'  ·  '+d.action+' ('+d.score+')';sel.appendChild(o)});
let range=260, cur=syms[0];
const [oEMA,oBB,oST,oSAR,oPAT,oLV]=['oEMA','oBB','oST','oSAR','oPAT','oLV'].map(i=>document.getElementById(i));
const cv=document.getElementById('chCv'), tip=document.getElementById('chTip');
const css=n=>getComputedStyle(document.documentElement).getPropertyValue(n).trim()||'#888';
const fmt=v=>v==null?'—':(Math.abs(v)>=1000?v.toLocaleString('en-IN',{maximumFractionDigits:1}):(+v).toFixed(2));
function side(sym){
  const x=D[sym], h={intraday:'Intraday',swing:'Swing (2–15 days)',long:'Long-term'};
  let html='';
  for(const k of ['intraday','swing','long']){const d=x.dec[k], c=d.score>=20?'var(--up)':d.score<=-20?'var(--dn)':'var(--warn)';
    const lv=d.levels||{};
    html+=`<div class="dec"><div class="mute" style="font-size:12px">${h[k]} · ${d.regime}</div><div class="act" style="color:${c}">${d.action}</div>
    <div>Score <b>${d.score>0?'+':''}${d.score}</b> · confidence ${d.confidence}%</div>
    <div class="note">Entry ${fmt(lv.Entry)} · Stop ${fmt(lv.Stop)} · T1 ${fmt(lv.T1)}${lv.T2!=null?' · T2 '+fmt(lv.T2):''}</div>
    <div class="note">${lv.Rule||''}</div></div>`;}
  const p=x.perf||{}; html+='<div class="dec"><div class="mute" style="font-size:12px">Performance</div>'+Object.entries(p).map(([k,v])=>`<div>${k} <b class="${v>0?'up':v<0?'dn':''}">${v>0?'+':''}${v}</b></div>`).join('')+'</div>';
  const ms=(x.m||[]).slice(-6).reverse(); html+='<div class="dec"><div class="mute" style="font-size:12px">Recent candle patterns</div>'+(ms.length?ms.map(m=>`<div>${m.t} — <span class="${m.b==='bullish'?'up':'dn'}">${m.n}</span></div>`).join(''):'<div class="mute">none</div>')+'</div>';
  document.getElementById('chSide').innerHTML=html;
  document.getElementById('chVotes').innerHTML='<table><thead><tr><th>Strategy</th><th>Vote</th><th style="text-align:left">Reason</th></tr></thead><tbody>'+
    x.votes.map(v=>`<tr><td>${v.Strategy}</td><td class="${v.Vote>0?'up':v.Vote<0?'dn':''}">${v.Vote>0?'+':''}${v.Vote}</td><td class="txt">${v.Reason}</td></tr>`).join('')+'</tbody></table>';
}
let geom=null;
function draw(){
  const x=D[cur], s=x.s, n=s.t.length, a=Math.max(0,n-range), idx=[...Array(n-a).keys()].map(i=>i+a);
  const dpr=window.devicePixelRatio||1, W=cv.clientWidth, H=cv.clientHeight; cv.width=W*dpr; cv.height=H*dpr;
  const g=cv.getContext('2d'); g.setTransform(dpr,0,0,dpr,0,0); g.clearRect(0,0,W,H);
  const ink=css('--ink'), mute=css('--mute'), line=css('--line'), up=css('--up'), dn=css('--dn'), acc=css('--acc'), warn=css('--warn');
  const L=8, R=64, panes=[{h:.56},{h:.11},{h:.15},{h:.18}]; let y0=6; panes.forEach(p=>{p.y=y0;p.H=(H-24)*p.h-6;y0+=p.H+6});
  const bw=(W-L-R)/idx.length, X=i=>L+(i-a+.5)*bw;
  // price scale
  const vis=(k)=>idx.map(i=>s[k][i]).filter(v=>v!=null);
  let keys=['High','Low']; if(oEMA.checked) keys.push('EMA20','EMA50','EMA200'); if(oBB.checked) keys.push('BBU','BBL');
  let hi=Math.max(...keys.flatMap(vis)), lo=Math.min(...keys.flatMap(vis)); const pad=(hi-lo)*.05; hi+=pad; lo-=pad;
  const P=panes[0], Y=v=>P.y+(hi-v)/(hi-lo)*P.H;
  g.strokeStyle=line; g.lineWidth=1; g.font='11px system-ui'; g.fillStyle=mute;
  for(let k=0;k<=5;k++){const v=lo+(hi-lo)*k/5, y=Y(v); g.beginPath(); g.moveTo(L,y); g.lineTo(W-R,y); g.stroke(); g.fillText(fmt(v),W-R+4,y+4);}
  // candles
  idx.forEach(i=>{const o=s.Open[i],h=s.High[i],l=s.Low[i],c=s.Close[i]; if(c==null)return; const col=c>=o?up:dn; g.strokeStyle=col; g.fillStyle=col;
    g.beginPath(); g.moveTo(X(i),Y(h)); g.lineTo(X(i),Y(l)); g.stroke(); const yt=Y(Math.max(o,c)), hb=Math.max(1,Math.abs(Y(o)-Y(c)));
    g.fillRect(X(i)-Math.max(1,bw*.35),yt,Math.max(2,bw*.7),hb);});
  const lineK=(k,col,w,dash)=>{g.strokeStyle=col;g.lineWidth=w;g.setLineDash(dash||[]);g.beginPath();let st=false;idx.forEach(i=>{const v=s[k][i];if(v==null){st=false;return}const xx=X(i),yy=Y(v);st?g.lineTo(xx,yy):g.moveTo(xx,yy);st=true});g.stroke();g.setLineDash([]);};
  if(oEMA.checked){lineK('EMA20','#60a5fa',1.2);lineK('EMA50','#f59e0b',1.2);lineK('EMA200','#a78bfa',1.4);}
  if(oBB.checked){lineK('BBU',mute,1,[4,3]);lineK('BBL',mute,1,[4,3]);}
  if(oST.checked){idx.forEach((i,j)=>{if(j==0||s.ST[i]==null||!s.ST[i])return;const p=idx[j-1];if(s.STdir[i]!==s.STdir[p])return;g.strokeStyle=s.STdir[i]>0?up:dn;g.lineWidth=1.6;g.beginPath();g.moveTo(X(p),Y(s.ST[p]));g.lineTo(X(i),Y(s.ST[i]));g.stroke();});}
  if(oSAR.checked){idx.forEach(i=>{const v=s.PSAR[i];if(!v)return;g.fillStyle=v<s.Close[i]?up:dn;g.beginPath();g.arc(X(i),Y(v),1.6,0,7);g.fill();});}
  if(oPAT.checked){const pos={};s.t.forEach((t,i)=>pos[t]=i);(x.m||[]).forEach(m=>{const i=pos[m.t];if(i==null||i<a)return;const bull=m.b==='bullish';
    g.fillStyle=bull?up:dn;const yy=bull?Y(s.Low[i])+12:Y(s.High[i])-12;g.beginPath();if(bull){g.moveTo(X(i),yy-6);g.lineTo(X(i)-4,yy+2);g.lineTo(X(i)+4,yy+2);}else{g.moveTo(X(i),yy+6);g.lineTo(X(i)-4,yy-2);g.lineTo(X(i)+4,yy-2);}g.fill();});}
  if(oLV.checked){const lv=x.dec.swing.levels||{};[['Entry',acc],['Stop',dn],['T1',up],['T2',up]].forEach(([k,col])=>{const v=lv[k];if(v==null||v>hi||v<lo)return;g.strokeStyle=col;g.setLineDash([6,4]);g.beginPath();g.moveTo(L,Y(v));g.lineTo(W-R,Y(v));g.stroke();g.setLineDash([]);g.fillStyle=col;g.fillText(k+' '+fmt(v),W-R+4,Y(v)-4);});}
  // volume
  const V=panes[1], vmax=Math.max(...vis('Volume'))||1; idx.forEach(i=>{const v=s.Volume[i]||0;g.fillStyle=(s.Close[i]>=s.Open[i]?up:dn)+'99';const hh=v/vmax*V.H;g.fillRect(X(i)-bw*.35,V.y+V.H-hh,Math.max(1,bw*.7),hh);});
  g.fillStyle=mute;g.fillText('Volume',L+2,V.y+11);
  // RSI
  const Rp=panes[2], RY=v=>Rp.y+(100-v)/100*Rp.H; g.strokeStyle=line;[30,50,70].forEach(v=>{g.setLineDash(v==50?[]:[3,3]);g.beginPath();g.moveTo(L,RY(v));g.lineTo(W-R,RY(v));g.stroke();g.fillStyle=mute;g.fillText(v,W-R+4,RY(v)+4);});g.setLineDash([]);
  g.strokeStyle=warn;g.lineWidth=1.3;g.beginPath();idx.forEach((i,j)=>{const v=s.RSI[i];if(v==null)return;j?g.lineTo(X(i),RY(v)):g.moveTo(X(i),RY(v));});g.stroke();g.fillStyle=mute;g.fillText('RSI 14',L+2,Rp.y+11);
  // MACD
  const M=panes[3], mv=idx.flatMap(i=>[s.MACD[i],s.MACDsig[i],s.MACDhist[i]]).filter(v=>v!=null), mm=Math.max(...mv.map(Math.abs))||1, MY=v=>M.y+M.H/2-v/mm*M.H/2;
  idx.forEach(i=>{const v=s.MACDhist[i];if(v==null)return;g.fillStyle=(v>=0?up:dn)+'aa';g.fillRect(X(i)-bw*.35,Math.min(MY(0),MY(v)),Math.max(1,bw*.7),Math.abs(MY(v)-MY(0)));});
  [['MACD','#60a5fa'],['MACDsig','#f59e0b']].forEach(([k,col])=>{g.strokeStyle=col;g.lineWidth=1.2;g.beginPath();idx.forEach((i,j)=>{const v=s[k][i];if(v==null)return;j?g.lineTo(X(i),MY(v)):g.moveTo(X(i),MY(v));});g.stroke();});
  g.fillStyle=mute;g.fillText('MACD 12/26/9',L+2,M.y+11);
  // x labels
  g.fillStyle=mute; const step=Math.max(1,Math.floor(idx.length/8)); idx.forEach((i,j)=>{if(j%step===0) g.fillText(s.t[i].slice(5),X(i)-14,H-6);});
  g.fillStyle=ink; g.font='600 13px system-ui'; g.fillText(cur+'  '+fmt(s.Close[n-1]),L+4,P.y+16);
  geom={a,bw,L,R,W,H,idx,X};
}
cv.addEventListener('mousemove',e=>{ if(!geom) return; const r=cv.getBoundingClientRect(), mx=e.clientX-r.left; const j=Math.floor((mx-geom.L)/geom.bw); const i=geom.idx[j]; if(i==null){tip.style.display='none';return;}
  draw(); const g=cv.getContext('2d'); g.strokeStyle=css('--mute'); g.setLineDash([3,3]); g.beginPath(); g.moveTo(geom.X(i),0); g.lineTo(geom.X(i),geom.H); g.stroke(); g.setLineDash([]);
  const s=D[cur].s; tip.style.display='block'; tip.innerHTML=`<b>${s.t[i]}</b><br>O ${fmt(s.Open[i])} H ${fmt(s.High[i])}<br>L ${fmt(s.Low[i])} C ${fmt(s.Close[i])}<br>RSI ${fmt(s.RSI[i])} · MACD ${fmt(s.MACDhist[i])}<br>EMA20 ${fmt(s.EMA20[i])} · EMA50 ${fmt(s.EMA50[i])}<br>Vol ${(s.Volume[i]||0).toLocaleString('en-IN')}`;
  tip.style.left=Math.min(mx+14,r.width-180)+'px'; tip.style.top=(e.clientY-r.top+10)+'px';});
cv.addEventListener('mouseleave',()=>{tip.style.display='none';draw();});
sel.onchange=()=>{cur=sel.value;side(cur);draw();};
document.querySelectorAll('.rb').forEach(b=>b.onclick=()=>{document.querySelectorAll('.rb').forEach(x=>x.classList.remove('on'));b.classList.add('on');range=+b.dataset.r;draw();});
['oEMA','oBB','oST','oSAR','oPAT','oLV'].forEach(id=>document.getElementById(id).onchange=draw);
window.addEventListener('resize',()=>{ if(cv.offsetParent) draw(); });
document.querySelectorAll('nav button[data-t="charts"]').forEach(b=>b.addEventListener('click',()=>setTimeout(()=>{side(cur);draw();},30)));
window.thOpenChart=(sym)=>{ if(!D[sym]) return; sel.value=sym; cur=sym; const b=document.querySelector('nav button[data-t="charts"]'); if(b) b.click(); };
side(cur); if(cv.offsetParent) draw();
})();
"""
