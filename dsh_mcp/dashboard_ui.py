"""Self-contained dashboard without remote assets or third-party scripts."""
PAGE = r"""<!doctype html>
<html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>DSH MCP · 本地控制台</title>
<style>
:root{--bg:#f4f6fa;--fg:#192841;--card:#fff;--line:#dfe6ef;--muted:#63748b;--header:#12243b;--accent:#126b63;--accent2:#10574e;--warn-bg:#fff2df;--warn-fg:#943416;--warn-line:#b45309;--soft:#f8fafc;--hover:#edf4fb;--grid:#e8eef3}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:14px "Segoe UI","Microsoft YaHei",sans-serif;font-variant-numeric:tabular-nums}
header,.row,nav,.brand,.legend,.tools,.verbar{display:flex;align-items:center;gap:14px;flex-wrap:wrap}
header{color:white;background:var(--header);padding:0 5%;min-height:66px}
.brand{font-size:19px;font-weight:700;gap:10px}.brand svg{width:32px}nav{margin-left:4%;gap:4px}
button,input,select{font:inherit;color:inherit;border-radius:7px;border:1px solid #dae1eb;padding:8px 13px;background:var(--card);min-width:0}
button,select{cursor:pointer}button:hover{background:var(--hover)}nav button{background:none;color:#b4c4d8;border:0;padding:21px;border-radius:0;border-bottom:3px solid transparent}
nav button:hover,nav .on{color:white;background:#203651;border-color:#4cdbca}
.push{margin-left:auto}.signal{font-size:13px;color:#b8d2e0}.signal:before,i{content:"";display:inline-block;width:8px;height:8px;background:#4bdbba;border-radius:50%;margin-right:8px}
.verbar{font-size:12px;color:#cfe3f2;gap:8px;padding:4px 8px;border-radius:8px;border:1px solid transparent}
.verbar.mismatch{background:#5a4313;border-color:#d8a72b;color:#ffe08a}.verbar .warnChip{font-weight:700;color:#ffe08a}
.verbar button{background:rgba(255,255,255,.12);color:white;border:1px solid #46617f;padding:5px 10px;font-size:12px}.verbar button:hover{background:#294866}
main{width:90%;max-width:1400px;margin:26px auto}h1{font-size:26px;margin:0}h2{font-size:16px;margin:0}h3{font-size:15px;margin:0 0 10px}small,.sub,th{font-size:13px;color:var(--muted);font-weight:400}
.sub{margin:6px 0}.tools{gap:10px}.primary{background:var(--accent);color:white;border:0;padding:9px 17px}.primary:hover{background:var(--accent2)}
section{background:var(--card);border:1px solid var(--line);border-radius:13px;margin:18px 0;overflow:hidden}
.stats,.graphs{display:grid;grid-template-columns:repeat(4,1fr);padding:20px 0}.stats div{padding:0 24px;border-left:1px solid var(--line)}
strong{display:block;font-size:28px;letter-spacing:-.8px;margin:5px 0 2px;font-weight:600}
.graphs{grid-template-columns:1.8fr 1fr;border-top:1px solid var(--line);padding:18px 0}.graphs>div{padding:0 24px}.graphs>div+div{border-left:1px solid var(--line)}
.bars{display:flex;gap:2%;margin-top:20px;height:132px;background:repeating-linear-gradient(var(--grid) 0 1px,transparent 1px 33.33%);border-bottom:1px solid var(--line)}
.bar{flex:1;display:flex;flex-direction:column;justify-content:end;align-items:center;position:relative;min-width:0}
.bar b{width:70%;max-width:35px;background:#138a83;border-radius:4px 4px 0 0}.bar b:first-of-type{background:#9dded8}
.bar:hover{background:var(--hover)}.bar span{position:absolute;bottom:-23px;font-size:12px;color:var(--muted)}.legend{gap:10px;font-size:12px;color:var(--muted)}
.ring{border-radius:50%;display:grid;place-items:center;width:132px;height:132px}.hole{border-radius:50%;background:var(--card);width:96px;height:96px;text-align:center;padding:15px 0}
.split{display:flex;align-items:center;justify-content:space-evenly;gap:16px;margin:22px 0 8px}
.list{min-width:116px}.list div{margin:12px 0}.list b{float:right}
.filters{padding:17px 24px}.table{overflow:auto;max-height:570px}
table{width:100%;text-align:left;border-collapse:collapse;white-space:nowrap}td,th{border-top:1px solid var(--line);padding:13px 24px;max-width:280px;text-overflow:ellipsis;overflow:hidden}
th{background:var(--soft);position:sticky;top:0}tbody tr{cursor:pointer}tbody tr:hover{background:var(--hover)}td:first-child{font-weight:600}
.badge{padding:4px 10px;border-radius:6px;font-size:12px;font-weight:500}.blank{text-align:center;color:var(--muted);padding:44px 14px}
dialog{width:min(430px,98vw);margin:0 0 0 auto;max-height:100vh;height:100%;border:0;padding:30px;color:inherit;background:var(--card)}
dialog::backdrop{background:#11233a55}dialog h2{font-size:20px;overflow-wrap:anywhere}dialog p{display:flex;justify-content:space-between;gap:18px;border-bottom:1px solid var(--line);padding:10px 0}dialog b{overflow-wrap:anywhere;text-align:right}
[hidden]{display:none!important}#warning{color:var(--warn-fg);background:var(--warn-bg);padding:14px;border-radius:8px}
#cfgWarning{color:var(--warn-fg);background:var(--warn-bg);border-left:4px solid var(--warn-line);padding:12px 16px;margin:12px 0;border-radius:8px;font-size:13px;line-height:1.7}
#cfgOnboard{background:#eef7f6;border-left:4px solid var(--accent);padding:12px 16px;margin:14px 22px 0;border-radius:8px;font-size:13px;line-height:1.7}
#updatePane{background:var(--card);border:1px solid var(--line);border-left:4px solid #416bd1;border-radius:10px;padding:14px 18px;margin:12px 0;font-size:13px;line-height:1.7}
#updatePane .updHead{justify-content:space-between;gap:10px}#updatePane .updLine{margin:8px 0;font-size:14px}
#updatePane .changelog{white-space:pre-wrap;overflow-wrap:anywhere;background:var(--soft);border-radius:8px;padding:10px 12px;margin:8px 0;max-height:190px;overflow:auto}
#updatePane .updLinks{margin:8px 0}#updatePane .rel{color:var(--accent)}#updatePane code{font-family:Consolas,monospace;background:var(--soft);border:1px solid var(--line);border-radius:6px;padding:4px 7px;overflow-wrap:anywhere;display:inline-block;max-width:100%}
#updatePane .updCmd{display:flex;gap:8px;align-items:center;flex-wrap:wrap}#updatePane .updWarn{color:var(--warn-fg);background:var(--warn-bg);border-radius:6px;padding:8px 10px;margin:8px 0 0}
.preChip{display:inline-block;background:#e7edff;color:#3151b7;border-radius:5px;padding:1px 6px;font-size:12px;margin-left:6px}
.cfgGroup{border:1px solid var(--line);border-radius:10px;padding:14px 16px;margin:14px 0;background:var(--soft)}
.cfgGroup>summary{cursor:pointer;font-weight:600;font-size:15px;padding:2px 0;outline-offset:4px}.cfgGroup h3{margin-bottom:10px}.cfgRow{gap:18px;margin:8px 0}
details.cfgGroup[open]>summary{margin-bottom:10px}.policyOff{color:var(--warn-line);font-weight:600}tr.policyBlocked{opacity:.72}
@media(max-width:980px){.graphs{grid-template-columns:1fr}.graphs>div+div{margin-top:52px;border-top:1px solid var(--line);padding-top:20px}.stats{grid-template-columns:1fr 1fr;row-gap:20px}.stats div{padding:0 15px}.tools{margin:0}header{padding-top:12px}nav{order:3;width:100%;margin:0}nav button{padding:12px 16px}.filters input{margin:0;width:100%}strong{font-size:23px}td,th{padding:12px}.graphs>div{padding:0 14px}.bar:nth-child(even) span{display:none}.split{gap:6px}.legend{font-size:11px}}
</style>
<header><div class="brand"><svg viewBox="0 0 32 32" fill="none" stroke="#61e4cf" stroke-width="3" stroke-linejoin="round"><path d="M3 6h14l11 10-11 10H3l10-10z"/><path stroke="white" d="M3 16h4"/></svg>DSH MCP 控制台</div>
<nav><button class="on">任务总览</button><button>会话管理</button><button>实时配置</button></nav>
<div class="verbar push" id="versionBar"><span>正在读取版本…</span><button id="updateBtn" type="button">检查更新</button></div>
<span class="signal" id="mode">本机只读</span></header>
<main><div class="row"><div><h1>任务总览</h1><div class="sub" id="stamp">正在连接本机数据…</div></div>
<div class="push tools"><select id="interval" aria-label="刷新间隔"><option value="5">每 5 秒刷新</option><option value="30">每 30 秒刷新</option><option value="0">暂停自动刷新</option></select><button class="primary" id="refresh">↻　刷新</button></div></div>
<p id="warning" hidden>数据读取失败。请检查本机进程、访问链接和任务权限。</p>
<p id="cfgWarning" hidden></p>
<div id="updatePane" hidden></div>
<section id="overview"><div class="stats" id="metrics"></div>
<div class="graphs"><div><div class="row"><h2>Token 用量</h2><div class="legend push"><span><i style="background:#138a83"></i>非缓存</span><span><i style="background:#9dded8"></i>缓存读取</span></div>
<select id="range" aria-label="统计区间"><option value="12">近 12 小时</option><option value="24">近 24 小时</option></select></div><div class="bars" id="bars"></div></div>
<div><h2>任务分布</h2><div class="split" id="donut"></div></div></div></section>
<section id="records"><div class="row filters"><h2 id="title">任务列表</h2><small id="count"></small><input type="search" id="query" class="push" placeholder="搜索任务或项目" aria-label="搜索任务或项目"><select id="state" aria-label="状态"></select></div>
<div class="table"><table><thead></thead><tbody></tbody></table><div class="blank" hidden></div></div>
<div class="row filters" id="pager" hidden><button id="prev">上一页</button><span id="pageNo"></span><button id="next">下一页</button></div></section>
<section id="configPane" hidden><div id="cfgOnboard" hidden><b>首次使用 3 步</b>　① 选择权限模式与 DSH 模式预设（需要多代理协作可勾选 Superagent）→ ② 勾选「自动放行当前打开的项目目录」→ ③ 检查模型权重队列后点「保存并立即生效」。保存成功后本提示自动隐藏。</div>
<div class="filters"><h2>实时运行配置（保存后热重载，反重力下一次派发即生效）</h2><small id="cfgStatus" class="sub">尚未读取配置…</small>
<div class="cfgGroup"><h3>基础权限与模式</h3><div class="row cfgRow">
<label>权限模式 <select id="cfgPerm"><option value="read-only">只读 (read-only)</option><option value="workspace-write">工作区可写 (workspace-write)</option><option value="danger-full-access">全权限无审批 (danger-full-access)</option></select></label>
<label><input type="checkbox" id="cfgSuper"> 开启 Superagent（自动委派子代理 / 多代理协作 + 全权限无审批）</label>
<label>DSH 模式预设 <select id="cfgPreset"><option value="">跟随 DSH 默认</option></select></label>
<label>会话模式 <select id="cfgSession"><option value="compat">兼容 (compat)</option><option value="strict">严格隔离 (strict)</option></select></label>
<label>上下文压缩 <select id="cfgCompact"><option value="off">关闭 (off)</option><option value="hint">仅提示 (hint)</option><option value="require">达阈值需摘要 (require)</option><option value="auto">自动摘要 (auto)</option></select></label>
</div></div>
<details class="cfgGroup" open><summary>预算与默认路由</summary><div class="row cfgRow">
<label>默认只读预算 (token) <input type="number" id="cfgReadBudget" min="0" max="10000000" step="1000" style="width:130px" title="0 = 不设桥接固定上限，仍记录实耗" oninput="budgetHint()"></label>
<label>默认写入预算 (token) <input type="number" id="cfgWriteBudget" min="0" max="10000000" step="1000" style="width:130px" title="0 = 不设桥接固定上限，仍记录实耗" oninput="budgetHint()"></label>
</div><small id="cfgBudgetHint">0 = 不设桥接固定上限，仍记录实耗；清空输入框将按保守默认值 100000/300000 处理（非新装默认 0/0）；1000–10000000 为显式软上限（按回传用量检查，非账单硬上限）。</small></details>
<details class="cfgGroup"><summary>目录白名单</summary><div class="row cfgRow">
<label style="display:block"><input type="checkbox" id="cfgFollowCwd"> 自动放行当前打开的项目目录（反重力开哪个项目就放行哪个，免手填 roots）</label></div>
<label id="cfgRootsWrap" style="display:block;margin:6px 0">高级白名单目录（roots，每行一个本地绝对路径，仅在关闭上方自动放行时生效）<textarea id="cfgRoots" rows="3" style="display:block;width:100%;margin-top:6px;font-family:monospace;padding:8px 10px;border-radius:7px;border:1px solid #dae1eb;background:var(--card);color:inherit" placeholder="E:\Projects\MyApp"></textarea></label>
<small>清空目录后保存会明确报错并保留原目录，不会静默假装已清空。</small></details>
<details class="cfgGroup" open><summary>模型权重队列</summary><p class="sub">数字越大越优先，同权重按列表顺序，失败自动顺延；不在策略白名单中的模型会被禁用并标注。</p>
<div class="table"><table><thead><tr><th>启用</th><th>服务商</th><th>模型</th><th>策略允许</th><th>权重 (1–1000，越大越优先)</th><th>推理强度</th></tr></thead><tbody id="cfgQueue"></tbody></table></div></details>
<div class="row" style="margin-top:16px"><button class="primary" id="cfgSave">保存并立即生效</button><button id="cfgReload">↻ 重新读取 DSH 配置</button><small id="cfgMsg"></small></div>
</div></section>
<small>每页最多 500 条，进行中的作业优先。KPI 与图表按所选时间窗口统计本页任务，表格搜索与筛选针对本页；* 表示部分用量，— 表示未上报。</small>
</main><dialog><form method="dialog"><button style="float:right">关闭</button></form><article></article></dialog>
<script>
const $=s=>document.querySelector(s), fmt=x=>x==null?'—':x.toLocaleString('zh-CN'),
clock=t=>new Date(t*1000).toLocaleTimeString('zh-CN',{hour12:false}),
date=t=>new Date(t*1000).toLocaleDateString('zh-CN')+' '+clock(t),
esc=x=>String(x??'').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;').replaceAll("'",'&#39;'),
budgetValue=(id,legacy)=>{const v=parseInt($(id)?.value,10);return Number.isNaN(v)?legacy:(v===0?0:Math.max(1000,Math.min(10000000,v)))},
labels=new Map(Object.entries({completed:'已完成',running:'运行中',queued:'排队中',failed:'失败',cancelled:'已取消',interrupted:'已中断',cancelling:'取消中',draining:'收尾中',active:'可继续',archived:'已归档'})),
colors=['#10867c','#416bd1','#cc4a44','#98a7bb'], groups=['已完成','进行中','异常','其他'],
group=s=>['completed','active'].includes(s)?0:['running','queued','draining','cancelling'].includes(s)?1:['failed','interrupted'].includes(s)?2:3;
function budgetHint(){
 const h=$('#cfgBudgetHint');if(!h)return;
 const empty=[$('#cfgReadBudget'),$('#cfgWriteBudget')].some(el=>el&&el.value.trim()==='');
 h.textContent=empty?'输入框已清空：保存时将按保守默认值 100000/300000 处理（非新装默认 0/0）。':'0 = 不设桥接固定上限，仍记录实耗；清空输入框将按保守默认值 100000/300000 处理（非新装默认 0/0）；1000–10000000 为显式软上限（按回传用量检查，非账单硬上限）。';
}
function renderVersionBar(v, rt){
 const bar=$('#versionBar'); if(!bar)return;
 if(!v){bar.classList.remove('mismatch');bar.querySelector('span')?.replaceChildren(document.createTextNode('版本信息不可用'));return}
 const budget=rt&&rt.budget_mode==='autonomous'?'自主预算':rt&&rt.budget_mode==='limited'?'受限预算':'预算未知';
 const mismatch=!!v.plugin_version_mismatch;
 const chip=mismatch?' <span class="warnChip" title="'+esc(v.plugin_version_mismatch_reason||'插件与桥接版本不一致')+'">插件版本不一致</span>':'';
 bar.classList.toggle('mismatch',mismatch);
 const html='<span>桥接 v'+esc(v.bridge_version||'?')+' · 插件 v'+esc(v.plugin_version||'?')+' · DSH '+(v.cli_version?'v'+esc(v.cli_version):'未知')+' · Schema v'+esc(v.db_schema_version??'?')+' · '+budget+chip+'</span><button id="updateBtn" type="button">检查更新</button>';
 bar.innerHTML=html; const btn=$('#updateBtn'); if(btn)btn.onclick=()=>{if(typeof checkUpdate==='function')checkUpdate()};
}
function renderConfigWarning(status,error,warning){
 const cw=$('#cfgWarning'); if(!cw)return; const bad=status==='invalid'; cw.hidden=!bad;
 if(bad)cw.textContent='实时配置校验失败，已回退保守预算 100000/300000（非新装默认 0/0）。原因：'+(error||'配置内容无效')+'。处理建议：'+(warning||'修正配置文件后重新保存。');
}
function timeText(ts){if(!ts)return '未知';if(typeof ts==='number')return date(ts);return String(ts)}
function renderUpdate(out){
 const pane=$('#updatePane'); if(!pane)return; if(!out){pane.hidden=true;return}
 pane.hidden=false; const st=out.status||'error', cur=out.current_version||'?', latest=out.latest_version||'';
 const friendly={offline:'当前离线或无法连接 GitHub，检查更新暂不可用；其他本地功能不受影响。',rate_limited:'GitHub 请求被限流，请稍后再试；其他本地功能不受影响。',error:'检查更新失败，请稍后重试；其他本地功能不受影响。'};
 let html='<div class="row updHead"><strong>检查更新</strong><small>'+esc(out.cached?'缓存结果':'本次检查')+' · '+esc(timeText(out.checked_at))+'</small><button id="updateClose" type="button">收起</button></div>';
 if(st==='update_available'){
  html+='<p class="updLine">当前 v'+esc(cur)+' → 最新 v'+esc(latest)+(out.is_prerelease?' <span class="preChip">预发布</span>':'')+'</p>';
 }else if(st==='up_to_date'){
  html+='<p class="updLine">当前 v'+esc(cur)+' 已是最新'+(latest?'（最新 v'+esc(latest)+'）':'')+(out.is_prerelease?' <span class="preChip">预发布</span>':'')+'</p>';
 }else{
  html+='<p class="updLine">'+esc(friendly[st]||'检查更新未完成。')+'</p>';
  if(latest)html+='<p class="sub">上次缓存版本：v'+esc(latest)+(out.is_prerelease?' · 预发布':'')+'</p>';
 }
 if(out.changelog_summary)html+='<p class="changelog"><b>更新摘要：</b>'+esc(out.changelog_summary)+'</p>';
 if(out.message&&st!=='up_to_date'&&st!=='update_available')html+='<p class="sub">'+esc(out.message)+'</p>';
 if(latest||st==='update_available'||st==='up_to_date'){
  const url=/^https:\/\/github\.com\//.test(out.release_url||'')?out.release_url:'https://github.com/xfx262866551/dsh-mcp/releases';
  html+='<p class="updLinks"><a class="rel" href="'+esc(url)+'" target="_blank" rel="noopener noreferrer">Release 链接</a>'+(out.published_at?' · 发布 '+esc(out.published_at):'')+'</p>';
 }
 html+='<p class="updCmd"><code>'+esc(out.upgrade_command||'')+'</code> <button id="copyUpgrade" type="button">复制升级命令</button><small>安装模式：'+esc(out.install_mode||'source')+'</small></p>';
 html+='<p class="updWarn">'+esc(out.warning||'升级前请先结束在途任务；Windows 文件锁可能阻止替换；升级后请重启。')+'</p>';
 pane.innerHTML=html;
 const close=$('#updateClose'); if(close)close.onclick=()=>{pane.hidden=true};
 const copy=$('#copyUpgrade'); if(copy)copy.onclick=()=>copyText(out.upgrade_command||'',copy);
 return out;
}
async function copyText(text,btn){
 let ok=false;
 try{if(navigator.clipboard&&navigator.clipboard.writeText){await navigator.clipboard.writeText(text);ok=true}}catch{}
 if(!ok){try{const ta=document.createElement('textarea');ta.value=text;ta.style.position='fixed';ta.style.opacity='0';document.body.appendChild(ta);ta.select();ok=!!(document.execCommand&&document.execCommand('copy'));ta.remove()}catch{}}
 if(btn){const old=btn.textContent;btn.textContent=ok?'已复制':'复制失败，请手动选择';setTimeout(()=>{btn.textContent=old},1600)}
}
let page=0,tab=0,data=null,timer,busy=false;
let secret=location.hash.slice(1);
if(secret){sessionStorage.setItem('access',secret);history.replaceState(null,'','/')}else secret=sessionStorage.getItem('access');
function summary(){
 const hours=+($('#range')?.value||12), win=hours*3600, step=win/12, end=(Math.floor(data.now/step)+1)*step, start=end-win;
 const jobs=(data.jobs||[]).filter(r=>r.at>=start&&r.at<end);
 const n=[0,0,0,0], bins=Array.from({length:12},()=>[0,0]); let total=0,known=0;
 for(const r of jobs){
  n[group(r.status)]++;
  if(r.total==null)continue;
  total+=r.total;known++;
  const bin=bins[Math.floor((r.at-end)/step)+12];
  if(bin){bin[0]+=(r.net||0);bin[1]+=(r.total-(r.net||0))}
 }
 const scopeLabel='本页 · 近 '+hours+' 小时';
 $('#metrics').innerHTML=[
  ['任务总数（'+scopeLabel+'）',jobs.length,'窗口外不计入'],
  ['进行中（'+scopeLabel+'）',n[1],jobs.filter(r=>r.status==='queued').length+' 个排队中'],
  ['已报 Token（'+scopeLabel+'）',known?total:null,known+' 个任务有用量'],
  ['可继续会话（本页）',data.tasks.filter(t=>t.status==='active').length,'共 '+data.tasks.length+' 个会话']
 ].map(([k,v,d])=>'<div><small>'+k+'</small><strong>'+fmt(v)+'</strong><small>'+d+'</small></div>').join('');
 let max=Math.max(1,...bins.map(([a,b])=>a+b));
 $('#bars').innerHTML=bins.map(([a,b],i)=>{
  let h=clock(end-(12-i)*step).slice(0,5);
  return '<div class="bar" title="'+h+' · '+fmt(a+b)+' Token"><b style="height:'+100*b/max+'%"></b><b style="height:'+100*a/max+'%"></b><span>'+h+'</span></div>'
 }).join('');
 let sum=0,stops=n.map((v,i)=>{let start=sum;sum+=100*v/(jobs.length||1);return colors[i]+' '+start+'% '+sum+'%'}).join(',');
 $('#donut').innerHTML='<div class="ring" style="background:'+(jobs.length?'conic-gradient('+stops+')':'#edf1f5')+'"><div class="hole"><strong>'+jobs.length+'</strong><small>窗口内任务</small></div></div><div class="list">'+n.map((v,i)=>'<div><i style="background:'+colors[i]+'"></i>'+groups[i]+'<b>'+v+'</b></div>').join('')+'</div>';
}
function listing(){
 const sessions=tab===1, q=$('#query').value.trim().toLowerCase(), state=$('#state').value;
 let rows=(sessions?data.tasks:(data.jobs||[])).filter(r=>(!state||r.status===state)&&[r.task,r.project,r.id].join(' ').toLowerCase().includes(q));
 $('#count').textContent=rows.length+' 条';
 const more=!!data.more?.[sessions?'tasks':'jobs'];
 $('#pager').hidden=!page&&!more;
 $('#prev').disabled=page===0;$('#next').disabled=!more;
 $('#pageNo').textContent='第 '+(page+1)+' 页';
 $('thead').innerHTML='<tr>'+(sessions?['任务','项目','状态','轮次','上下文 Token','峰值','更新时间']:['任务','项目','状态','Token','工具调用','耗时','开始时间']).map(k=>'<th>'+k+'</th>').join('')+'</tr>';
 const body=$('tbody');body.replaceChildren();
 for(const r of rows){
  const tr=body.insertRow(), over=r.status==='completed'&&r.budget_exceeded, c=over?'#b45309':colors[group(r.status)], duration=Math.max(0,(r.end||data.now)-r.at)+' 秒';
  const values=[r.task,r.project,over?'已完成（超预算）':(labels.get(r.status)||'未知'),...(sessions?[fmt(r.turns),fmt(r.context),fmt(r.peak)]:[fmt(r.total)+(r.partial?'*':''),fmt(r.tools),duration]),date(r.at)];
  tr.tabIndex=0;
  values.forEach((v,i)=>{const td=tr.insertCell();if(i===2)td.innerHTML='<span class="badge" style="color:'+c+';background:'+c+'14">'+v+'</span>';else td.textContent=v});
  tr.onclick=()=>{
   let pairs=values.map((v,i)=>[$('th:nth-child('+(i+1)+')').textContent,v]).slice(1);
   pairs.push(['项目标识',r.group]);
   if(!sessions)pairs.push(['作业 ID',r.id],['步骤',fmt(r.steps)],['非缓存 Token',fmt(r.net)],['Token 预算',r.budget===0?'不限':fmt(r.budget)],['上下文 Token',fmt(r.context)]);
   $('article').innerHTML='<h2>'+esc(r.task)+'</h2>'+pairs.map(([k,v])=>'<p>'+k+'<b>'+esc(v)+'</b></p>').join('');
   if(typeof attachControls==='function')attachControls(r);
   $('dialog').showModal()
  };
  tr.onkeydown=e=>{if(e.key==='Enter')tr.click()};
 }
 $('.blank').hidden=!!rows.length;
 $('.blank').textContent=q||state?'没有匹配的记录，请调整筛选条件。':'暂无记录。请在同一 DSH 环境和项目下使用开发版 MCP 执行任务。';
}
function selectTab(i){
 const reset=tab!==i&&page!==0; tab=i;
 document.querySelectorAll('nav button').forEach((b,j)=>b.classList.toggle('on',j===i));
 $('h1').textContent=['任务总览','会话管理','实时配置'][i]||'任务总览';
 $('#overview').hidden=i!==0;$('#records').hidden=i===2;$('#configPane').hidden=i!==2;
 if(i===2){if(typeof loadConfig==='function')loadConfig();return}
 $('#title').textContent=i===1?'会话列表':'任务列表';$('#query').value='';
 $('#state').innerHTML='<option value="">全部状态</option>'+[...labels].filter(([k])=>['active','archived'].includes(k)===(i===1)).map(([k,v])=>'<option value="'+k+'">'+v+'</option>').join('');
 if(reset){page=0;if(!busy)load()}else if(data)listing()
}
async function load(){
 if(busy)return;busy=true;const rbtn=$('#refresh');if(rbtn)rbtn.disabled=true;
 try{
  const res=await fetch('/data?page='+page,{headers:{Authorization:'Bearer '+secret}});
  if(!res.ok){
   const msg=res.status===403?'访问被拒绝（403）：请检查访问链接和同源限制。':res.status===503?'服务暂不可用（503）：本机数据读取失败，请检查数据库和权限。':'数据读取失败（HTTP '+res.status+'）。';
   const err=new Error(msg);err.friendly=true;throw err;
  }
  const next=await res.json();if(next.page!==page){setTimeout(load,0);return}
  data=next;$('#warning').hidden=true;
  $('#mode').textContent=data.strict?'严格隔离 · 本机只读':'本机只读';
  $('#stamp').textContent='上次更新 '+clock(data.now);
  renderVersionBar(data.version_info,data.runtime_status);
  if(data.runtime_status)renderConfigWarning(data.runtime_status.status,data.runtime_status.error,data.runtime_status.warning);
  summary();listing()
 }catch(e){
  const msg=e&&e.friendly?e.message:(e&&e.name==='TypeError'?'无法连接本机服务（网络中断或桥接已停止）。':'数据读取失败，请检查本机进程、访问链接和任务权限。');
  const w=$('#warning');if(w){w.textContent=msg;w.hidden=false}
  $('#stamp').textContent='未连接';
  if(!data){for(const k of ['#metrics','#bars','#donut','tbody','article','#count']){const el=$(k);if(el)el.replaceChildren()}}
 }finally{busy=false;if(rbtn)rbtn.disabled=false}
}
function schedule(){clearInterval(timer);let s=+$('#interval').value;if(s)timer=setInterval(()=>{if(!document.hidden&&!$('dialog').open)load()},s*1000)}
document.querySelectorAll('nav button').forEach((b,i)=>b.onclick=()=>selectTab(i));
$('#state').onchange=$('#query').oninput=()=>data&&listing();$('#range').onchange=()=>data&&summary();
function flip(step){
 if(busy||!data)return;
 page+=step;$('.table').scrollTop=0;load()
}
$('#prev').onclick=()=>flip(-1);$('#next').onclick=()=>flip(1);
if($('#cfgSave'))$('#cfgSave').onclick=()=>{if(typeof saveConfig==='function')saveConfig()};
if($('#cfgReload'))$('#cfgReload').onclick=()=>{if(typeof loadConfig==='function')loadConfig()};
if($('#updateBtn'))$('#updateBtn').onclick=()=>{if(typeof checkUpdate==='function')checkUpdate()};
$('#interval').onchange=schedule;$('#refresh').onclick=()=>{if(tab===2&&typeof loadConfig==='function')loadConfig();else load()};selectTab(0);
load();schedule();
let cfgData=null, updateBusy=false;
async function loadConfig(keepMessage){
 if(!keepMessage)$('#cfgMsg').textContent='';
 try{
  const res=await fetch('/config',{headers:{Authorization:'Bearer '+secret}});
  if(!res.ok)throw Error('配置读取失败（HTTP '+res.status+'）');
  const text=await res.text();let parsed=null;try{parsed=text?JSON.parse(text):null}catch{parsed=null}
  if(!parsed||typeof parsed!=='object')throw Error('配置响应不是有效的 JSON');
  cfgData=parsed;
  const ob=$('#cfgOnboard');if(ob)ob.hidden=cfgData.status!=='default';
  $('#cfgPerm').value=cfgData.config.permission_mode;
  $('#cfgSuper').checked=!!cfgData.superagent;
  $('#cfgSession').value=cfgData.session_mode;
  $('#cfgCompact').value=cfgData.context_compact_mode;
  const rb=$('#cfgReadBudget');if(rb)rb.value=cfgData.read_token_budget??cfgData.config.read_token_budget??0;
  const wb=$('#cfgWriteBudget');if(wb)wb.value=cfgData.write_token_budget??cfgData.config.write_token_budget??0;
  budgetHint();
  const ps=$('#cfgPreset');if(ps){ps.replaceChildren();ps.append(new Option('跟随 DSH 默认'+(cfgData.dsh_agent_preset?' ('+cfgData.dsh_agent_preset+')':''),''));for(const p of cfgData.agent_presets||[]){ps.append(new Option(p.label+' ('+p.id+')',p.id))}ps.value=cfgData.config.agent_preset||''}
  const fc=$('#cfgFollowCwd');if(fc){fc.checked=!!cfgData.follow_host_cwd;const rw=$('#cfgRootsWrap');if(rw)rw.hidden=fc.checked;fc.onchange=()=>{if(rw)rw.hidden=fc.checked}}
  const rt=$('#cfgRoots');if(rt&&Array.isArray(cfgData.policy_roots))rt.value=cfgData.policy_roots.join('\n');
  const top=cfgData.active_primary&&cfgData.active_primary.provider?cfgData.active_primary.provider+'/'+cfgData.active_primary.model:'无可用模型';
  const allowTip=cfgData.policy_providers&&cfgData.policy_providers.length?'策略白名单：'+cfgData.policy_providers.join(', '):'仅默认服务商';
  $('#cfgStatus').textContent='状态：'+cfgData.status+' · DSH 桌面权限：'+(cfgData.dsh_permission||'未知')+' · 生效权限：'+cfgData.effective_permission+(cfgData.superagent?' (Superagent)':'')+' · 当前主选：'+top+' · '+allowTip;
  const bad=cfgData.status==='invalid';const cw=$('#cfgWarning');if(cw){cw.hidden=!bad;if(bad)cw.textContent='实时配置校验失败，已回退保守预算 100000/300000（非新装默认 0/0）。原因：'+(cfgData.error||'配置内容无效')+'。处理建议：'+(cfgData.warning||'修正配置文件后重新保存。')}
  renderVersionBar(cfgData.version_info||cfgData.version,cfgData.runtime_status||{status:cfgData.status,budget_mode:cfgData.budget_mode});
  const qmap=new Map((cfgData.config.queue||[]).map(x=>[x.provider+'::'+x.model,x]));
  const tb=$('#cfgQueue');tb.replaceChildren();
  for(const m of cfgData.discovered||[]){
   const allowed=m.policyAllowed!==false;
   const q=qmap.get(m.provider+'::'+m.model)||{weight:100,enabled:allowed,reasoningEffort:(m.reasoningEfforts||[])[0]||''};
   const efforts=m.reasoningEfforts||[];
   const opts=['<option value="">默认</option>'].concat(efforts.map(e=>'<option value="'+esc(e)+'"'+(q.reasoningEffort===e?' selected':'')+'>'+esc(e)+'</option>'));
   if(q.reasoningEffort&&!efforts.includes(q.reasoningEffort))opts.push('<option value="'+esc(q.reasoningEffort)+'" selected>'+esc(q.reasoningEffort)+'</option>');
   const tr=tb.insertRow();
   tr.className=allowed?'':'policyBlocked';
   tr.innerHTML='<td><input type="checkbox" class="qe" '+((q.enabled&&allowed)?'checked ':'')+(allowed?'':'disabled title="策略白名单已禁用" ')+'></td><td>'+esc(m.provider)+'</td><td>'+esc(m.model)+'</td><td>'+(allowed?'允许':'<span class="policyOff">策略禁用（不在白名单）</span>')+'</td><td><input type="number" class="qw" min="1" max="1000" style="width:90px" value="'+(q.weight||100)+'"></td><td><select class="qr" style="width:120px">'+opts.join('')+'</select></td>';
   tr.dataset.provider=m.provider;tr.dataset.model=m.model;tr.dataset.allowed=allowed?'1':'0';
  }
 }catch(e){$('#cfgStatus').textContent='配置读取失败：'+(e&&e.message?e.message:'请检查服务状态');}
}
async function saveConfig(){
 const queue=[];
 document.querySelectorAll('#cfgQueue tr').forEach(tr=>{
  const cb=tr.querySelector('.qe');
  queue.push({provider:tr.dataset.provider,model:tr.dataset.model,enabled:cb.disabled?false:cb.checked,weight:Math.max(1,Math.min(1000,parseInt(tr.querySelector('.qw').value,10)||100)),reasoningEffort:tr.querySelector('.qr').value.trim()});
 });
 const followHost=$('#cfgFollowCwd')?$('#cfgFollowCwd').checked:false;
 const roots=(!followHost&&$('#cfgRoots'))?$('#cfgRoots').value.split(/\r?\n/).map(s=>s.trim()).filter(Boolean):undefined;
 const readBudget=budgetValue('#cfgReadBudget',100000);
 const writeBudget=budgetValue('#cfgWriteBudget',300000);
 const body={permission_mode:$('#cfgPerm').value,superagent:$('#cfgSuper').checked,follow_host_cwd:followHost,agent_preset:$('#cfgPreset')?$('#cfgPreset').value:'',session_mode:$('#cfgSession').value,context_compact_mode:$('#cfgCompact').value,read_token_budget:readBudget,write_token_budget:writeBudget,queue};
 if(roots!==undefined)body.roots=roots;
 try{
  const res=await fetch('/config',{method:'POST',headers:{Authorization:'Bearer '+secret,'Content-Type':'application/json'},body:JSON.stringify(body)});
  const text=await res.text();let out=null;try{out=text?JSON.parse(text):null}catch{out=null}
  if(!res.ok||!out||typeof out!=='object'||out.ok===false){
   const msg=(out&&(out.message||out.error))||('保存失败（HTTP '+res.status+'，服务器响应不是 JSON）');
   throw Error(msg);
  }
  await loadConfig(true);
  $('#cfgMsg').textContent='已保存并热生效（反重力下次派发即生效）';
 }catch(e){$('#cfgMsg').textContent='保存失败：'+(e&&e.message?e.message:'请稍后重试');}
}
async function loadUpdate(){
 try{
  const res=await fetch('/update',{headers:{Authorization:'Bearer '+secret}});
  if(!res.ok)return;
  const text=await res.text();let out=null;try{out=JSON.parse(text)}catch{return}
  if(out&&out.checked_at)renderUpdate(out);
 }catch{}
}
async function checkUpdate(){
 if(updateBusy)return;updateBusy=true;const btn=$('#updateBtn');if(btn)btn.disabled=true;
 const pane=$('#updatePane');if(pane){pane.hidden=false;pane.textContent='正在检查更新…'}
 try{
  const res=await fetch('/update/check',{method:'POST',headers:{Authorization:'Bearer '+secret}});
  const text=await res.text();let out=null;try{out=JSON.parse(text)}catch{out=null}
  if(!res.ok||!out||typeof out!=='object'||(out.ok===false&&!out.status)){
   const msg=(out&&(out.message||out.error))||('检查更新失败（HTTP '+res.status+'）');
   renderUpdate({status:'error',current_version:(data&&data.version_info&&data.version_info.bridge_version)||'',message:msg,warning:'升级前请先结束在途任务；Windows 文件锁可能阻止替换文件；升级后请重启。',checked_at:0,cached:false,install_mode:'',upgrade_command:'',release_url:'https://github.com/xfx262866551/dsh-mcp/releases'});
  }else renderUpdate(out);
 }catch(e){
  renderUpdate({status:'offline',current_version:(data&&data.version_info&&data.version_info.bridge_version)||'',message:'无法连接本机服务（网络中断或桥接已停止）。',warning:'升级前请先结束在途任务；Windows 文件锁可能阻止替换文件；升级后请重启。',checked_at:0,cached:false,install_mode:'',upgrade_command:'',release_url:'https://github.com/xfx262866551/dsh-mcp/releases'});
 }finally{updateBusy=false;if(btn)btn.disabled=false}
}
loadUpdate();
</script></html>"""
