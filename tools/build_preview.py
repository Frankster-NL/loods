"""Turn the app's own page into a stand-alone preview that replays recorded days."""

import shutil
import sys
from pathlib import Path

out, static = Path(sys.argv[1]), Path(__file__).parents[1] / "loods/loods/static"
page = (static / "index.html").read_text()
player = """<style>
#sim{background:var(--field);margin:0;padding:10px 18px 12px}#sim div{max-width:884px;margin:auto;display:grid;grid-template-columns:44px 58px minmax(0,1fr);gap:0 10px;align-items:center}
#sim p{grid-column:1/-1;font-size:15px;color:var(--soft)}#sim input{padding:0;accent-color:var(--car);width:100%;border:0;background:none}#sim button{width:44px}#sim svg{display:block;margin:auto}
</style>
<div id="sim"><div><p id="simt"></p><button id="simp" aria-label="Play or pause"></button><b class="num" id="simh"></b><input id="simr" type="range" min="0" value="0" aria-label="Time of day"></div></div>
<script>
window.LOODS_DEMO=(()=>{
const $=i=>document.getElementById(i),nl=()=>document.documentElement.lang=='nl',copy=x=>JSON.parse(JSON.stringify(x));
let tracks,full={},i=54,cb,play=!matchMedia('(prefers-reduced-motion:reduce)').matches,mode='solar',plan=false,armed=true;
const key=()=>mode=='solar'&&plan?'solar+plan':mode,merge=(a,d)=>{const o={...a};for(const k in d)o[k]=d[k]&&typeof d[k]=='object'&&!Array.isArray(d[k])&&a[k]&&typeof a[k]=='object'?{...a[k],...d[k]}:d[k];return o};
const load=fetch('demo.json').then(r=>r.json()).then(t=>{tracks=t;for(const k in t){let s={};full[k]=t[k].frames.map(f=>s=merge(s,f))}$('simr').max=full.solar.length-1});
const cur=()=>{const s=copy(full[key()][i]);s.mode=mode;s.armed=armed;s.plan.enabled=plan;return s};
const ui=()=>{const s=cur();$('simr').value=i;$('simh').textContent=new Date(s.now*1000).toLocaleTimeString('nl',{hour:'2-digit',minute:'2-digit',timeZone:s.tz});
$('simt').textContent=nl()?'Voorbeeld met een gesimuleerde dag, gestuurd door de echte regelaar. Schuif door de tijd of kies een andere stand.':'Preview with a simulated day, steered by the real controller. Drag the time or pick another mode.';
$('simp').innerHTML=play?'<svg width="16" height="18"><path fill="currentColor" d="M0 0h5v18H0zM11 0h5v18h-5z"/></svg>':'<svg width="16" height="18"><path fill="currentColor" d="M0 0 16 9 0 18z"/></svg>'};
const push=()=>{ui();cb&&cb(cur())};
$('simr').oninput=e=>{i=+e.target.value;play=false;push()};$('simp').onclick=()=>{play=!play;push()};
setInterval(()=>{if(!tracks||!play)return;i=(i+1)%full.solar.length;push()},450);
return{live(f){cb=f;load.then(push)},async get(p){await load;const s=cur(),t=tracks[key()];
if(p.startsWith('history'))return t.hist.filter(r=>r[0]<=s.now);if(p=='log')return t.log.filter(r=>r.ts<=s.now);
if(p=='options')return{dynamic:[],soc:[]};if(p=='sessions')return[[-1,41.2,.91,'solar'],[-3,28.7,.64,'solar'],[-4,52.3,.38,'fast'],[-7,36.9,.88,'solar']].map(([d,k,f])=>({start:s.now-(i*300)+d*86400+9000,end:0,kwh:k,solar_kwh:k*f,cost:k*(1-f)*.23+k*f*.05,saved:k*f*.18}));return s},
async post(p,b){if(p=='mode'){mode=b.mode}else if(p=='arm')armed=b.armed;else if(p=='plan'&&'enabled'in b){plan=b.enabled;if(plan)mode='solar'}else throw Error(nl()?'Vast in dit voorbeeld':'Fixed in this preview');push()}}})();
</script>
"""
meta = '<meta name="claude:search" content="Interactive preview of Loods, a solar-first charging controller for the Zaptec Go 2 wallbox and an alternative to evcc. Replays a simulated day: a chart of sun and car power, mode buttons, departure plan, main fuse bars and a log. Dutch and English.">'
page = page.replace("<title>Loods</title>", "<title>Loods preview</title>\n" + meta)
page = page.replace('<body>\n<div class="wrap">', "<body>\n" + player + '<div class="wrap">')
assert "LOODS_DEMO=(" in page
(out / "index.html").write_text(page)
for f in ("barlow-400.woff2", "barlow-600.woff2"):
    shutil.copy(static / f, out / f)
