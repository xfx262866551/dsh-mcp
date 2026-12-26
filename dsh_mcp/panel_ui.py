"""MCP App views reuse the dashboard layout and never contact the HTTP server."""
from .dashboard_ui import PAGE
from .ui_shared import PANEL_LAYOUT_CSS
from . import PLUGIN_VERSION

STYLE = """
<style>
__PANEL_LAYOUT_CSS__
:root[data-theme=dark]{color-scheme:dark;--bg:#111b29;--fg:#edf4ff;--card:#1c2c40;--line:#33455d;--muted:#b8cbe1;--header:#0d1725;--soft:#162438;--hover:#244356;--warn-bg:#3a2a12;--warn-fg:#ffd08a;--warn-line:#d8a72b;--grid:#33455d}
[data-theme=dark] body,[data-theme=dark] th{background:#111b29;color:#edf4ff}
[data-theme=dark] :is(section,dialog,.hole,button,select,input){background:#1c2c40;color:#edf4ff;border-color:#38516d}
[data-theme=dark] :is(small,.sub,.legend,.bar span,.blank){color:#b8cbe1}
[data-theme=dark] :is(#link,tbody tr:hover,button:hover,.on){background:#244356}
[data-theme=dark] :is(.stats div,td,th,.graphs,.graphs>div,dialog p){border-color:#33455d}
[data-theme=dark] .bars{background:none;border-color:#40556e}
[data-theme=dark] .badge{color:white!important}
[data-theme=dark] #feedback{color:#7cddcb}
[data-theme=dark] #cfgOnboard{background:#244356;border-left-color:#4cdbca}
[data-theme=dark] :is(#updatePane,.cfgGroup,dialog,textarea,code){background:#1c2c40;color:#edf4ff;border-color:#38516d}
[data-theme=dark] :is(#cfgWarning,#warning,#updatePane .updWarn){background:#3a2a12;color:#ffd08a}
[data-theme=dark] .preChip{background:#2c3d67;color:#cfe0ff}
[data-theme=dark] .policyOff{color:#ffd08a}
[data-theme=dark] .codexSafe,[data-theme=dark] .codexOn{background:#163b38!important;color:#8ef0df!important}
[data-theme=dark] .codexMissing{background:#3a2a12!important;color:#ffd08a!important}
[data-theme=dark] .codexOff{background:#25374d!important;color:#b8cbe1!important}
[data-theme=dark] #cfgCodexStatus code{background:#162438;border-color:#38516d}
[data-theme=dark] #cfgCodexWarn{color:#ffd08a}
[data-theme=dark] #cfgCodexModelHint,[data-theme=dark] #cfgCodexModelReason{color:#b8cbe1}
[data-theme=dark] #cfgChannelBar{background:#162438;border-color:#33455d}
[data-theme=dark] .probeBadge{background:#25374d;color:#b8cbe1}
[data-theme=dark] .probeBadge.probe-ok,[data-theme=dark] .probeBadge.probe-available,[data-theme=dark] .probeBadge.probe-reachable{background:#163b38;color:#8ef0df}
@media(max-width:600px){
 .bar span{white-space:nowrap;bottom:-20px;font-size:10px}.graphs{padding-bottom:30px}
 .stats div{padding:0 8px}.stats strong{font-size:20px}
 .graphs>div{padding:0 9px}.ring{width:116px;height:116px}.hole{width:88px;height:88px;padding:10px 0}
 nav button{padding:10px}.brand{font-size:16px}
 td,th{max-width:120px;padding:10px 6px}td:nth-child(2),th:nth-child(2){display:none}
 .filters{padding:14px}.filters input{width:96%}.split{flex-wrap:wrap}
}
</style>
""".replace("__PANEL_LAYOUT_CSS__", PANEL_LAYOUT_CSS)

LINK = """
<div id="link"><span id="hint">请在对话中打开 DSH 面板，再输入查看码。</span>
<input id="code" type="password" autocomplete="off" placeholder="临时查看码" aria-label="临时查看码">
<button id="bind">连接</button><button id="reveal" hidden>显示查看码</button></div>
<section id="card" hidden></section>
"""

BRIDGE = r"""
const pending=new Map();
let counter=0,code='',epoch=0,ready=false;
function send(message){parent.postMessage({jsonrpc:'2.0',...message},'*')}
function request(method,params){
  return new Promise((resolve,reject)=>{
    const id=++counter;
    let timeout=setTimeout(()=>{pending.delete(id);reject(Error('timeout'))},15000);
    pending.set(id,{resolve,reject,timeout});send({id,method,params})
  })
}
function theme(context){
  if(context?.theme)document.documentElement.dataset.theme=context.theme
}
function resize(){
  if(inline&&ready)send({method:'ui/notifications/size-changed',params:{height:$('dialog').open?760:Math.max(145,Math.ceil(document.body.getBoundingClientRect().height)+4)}})
}
function clearView(){
  document.querySelectorAll('dialog[data-cross-review]').forEach(box=>box.close());
  chosen.clear();$('#historyMsg').textContent='';epoch++;page=0;code='';data=null;busy=false;$('dialog').close();$('main').hidden=inline;
  $('#card').hidden=true;$('#link').hidden=!inline;$('#code').value='';$('#code').type='password';
  $('#bind').hidden=false;$('#reveal').hidden=true;$('#reveal').textContent='显示查看码';
  for(const k of ['#card','tbody','article','#metrics','#donut','#bars','#updatePane']){const el=$(k);if(el)el.replaceChildren()}
  const up=$('#updatePane');if(up)up.hidden=true;
  resize()
}
function bind(value){
  clearView();code=value;$('#code').value=value;$('#hint').textContent='正在连接…';
  load()
}
window.addEventListener('message',e=>{
  const m=e.data;
  if(e.source!==parent||!m||m.jsonrpc!=='2.0')return;
  if(m.method==='ui/notifications/tool-result'){
    const key=m.params?._meta?.viewCode;
    if(key)bind(key);
    else{clearView();$('#hint').textContent=m.params?._meta?.denied?'请核对项目、作用域和任务。':'在对话中打开 DSH 面板，复制临时查看码到这里。'}
  }else if(m.method==='ui/notifications/tool-input'){
    clearView();$('#hint').textContent='等待当前任务…'
  }else if(m.method==='ui/notifications/host-context-changed')theme(m.params);
  else if(m.method==='ui/resource-teardown'){
    clearView();clearInterval(timer);send({id:m.id,result:{}})
  }else if(!m.method&&pending.has(m.id)){
    const p=pending.get(m.id);pending.delete(m.id);clearTimeout(p.timeout);
    if(m.error)p.reject(Error('host'));else p.resolve(m.result)
  }
});
async function tool(name,args){
  const res=await request('tools/call',{name,arguments:args});
  if(res.isError)throw Error('tool');
  const raw=res.content&&res.content[0]?res.content[0].text:'';
  try{return JSON.parse(raw)}catch{return {ok:false,error:'invalid_response',message:'宿主返回了非 JSON 响应'}}
}
function showCard(r){
  const card=$('#card');card.hidden=false;
  if(!r){card.textContent='此任务暂无可见作业。';resize();return}
  const over=r.status==='completed'&&r.budget_exceeded;
  const elapsed=typeof r.elapsed_sec==='number'?r.elapsed_sec:Math.max(0,(r.end||data.now)-r.at);
  const silent=r.status==='running'&&typeof r.silent_sec==='number'?r.silent_sec:null;
  card.innerHTML='<div class="row"><strong>'+(r.executor==='codex'?'Codex':'DSH')+' · '+esc(r.task)+'</strong><b'+(over?' style="color:#b45309"':'')+'>'+esc(over?'已完成（超预算）':(labels.get(r.status)||'未知'))+'</b></div>'+
    '<p>'+fmt(r.steps)+' 步　'+fmt(r.tools)+' 次工具调用　'+fmt(r.total)+(r.partial?'*':'')+' Token</p>'+
    (r.budget&&r.net!=null?'<meter min="0" max="'+r.budget+'" value="'+r.net+'"></meter>':'')+
    '<small>更新于 '+clock(data.now)+'　耗时 '+elapsed+' 秒'+(silent!=null?'　静默 '+silent+' 秒':'')+'</small>　<button data-detail>详情</button>'+
    (r.status==='completed'&&r.result_summary?' <button type="button" id="crossReviewBtn">'+crossReviewLabel(r.executor)+'</button>':'')+
    (r.result_summary?'<p class="resultSummary">结果摘要：'+esc(r.result_summary)+'</p>':'');
  $('section#card button[data-detail]').onclick=()=>$('tbody tr')?.click();
  const crossBtn=$('#crossReviewBtn');if(crossBtn)crossBtn.onclick=()=>crossReviewCopy(r,crossBtn);resize()
}
async function sendHistory(payload){
 return tool('dsh_control',{code,job_id:'',action:'history',instructions:JSON.stringify(payload),confirmed:true})
}
async function load(){
  if(!ready||busy||(inline&&!code))return;
  const stamp=epoch;busy=true;
  try{
    const next=await tool('dsh_view',{code,page});
    if(stamp!==epoch)return;
    if(!next.jobs)throw Error('scope');
    if((next.page??0)!==page){setTimeout(load,0);return}
    data=next;$('#bind').hidden=true;$('#reveal').hidden=!code;$('#link').hidden=true;
    $('#hint').textContent=code?'本机会话 · 请勿分享查看码':'本机开发版实时记录';
    $('#mode').textContent=data.strict?'严格隔离':'本机实时';
    $('#stamp').textContent='上次更新 '+clock(data.now);$('main').hidden=inline;
    renderVersionBar(data.version_info,data.runtime_status);
    if(data.runtime_status)renderConfigWarning(data.runtime_status.status,data.runtime_status.error,data.runtime_status.warning);
    renderHealth7d(data.health_7d);listing();if(inline)showCard(data.jobs[0]);else summary()
  }catch(e){
    if(stamp===epoch){clearView();$('#hint').textContent='无法连接：'+(e&&e.message&&e.message!=='scope'?e.message:'请在原对话中重新打开面板或检查配置。')}
  }finally{if(stamp===epoch)busy=false}
}
function attachControls(r){
  if(!r.actions?.length)return;
  const action=r.actions[0], title=({cancel:'取消作业',retry:'重试未完成部分',continue:'继续会话'})[action];
  if(!title)return;
  const box=document.createElement('div');box.id='action';$('article').append(box);
  box.innerHTML='<h2>'+title+'</h2>'+(action==='cancel'?'<p>会中止当前作业，已经写入的文件将保留。</p>':
      '<p>使用当前默认模型，只读执行，可能产生费用。请核对已有结果，避免重复操作。</p><textarea maxlength="4000" placeholder="填写新的执行指令"></textarea>')+
      '<label><input type="checkbox"> 我确认'+title+'</label><br><button class="primary" disabled>'+title+'</button><div id="feedback"></div>';
  const button=box.querySelector('button'),check=box.querySelector('input'),input=box.querySelector('textarea');
  const validate=()=>button.disabled=!check.checked||!!(input&&!input.value.trim());
  check.onchange=validate;if(input)input.oninput=validate;
  button.onclick=async()=>{
    if(button.disabled)return;
    const current=epoch,feedback=box.querySelector('#feedback');
    button.disabled=check.disabled=true;if(input)input.disabled=true;
    feedback.textContent='正在提交…';
    try{
      const result=await tool('dsh_control',{code,job_id:r.id,action,instructions:input?.value.trim()||'',confirmed:true});
      if(current!==epoch)return;
      feedback.textContent=result.ok?(action==='cancel'?'已请求取消，请刷新确认。':'已提交新作业 '+result.job_id):'未执行。请核对权限和作业状态。'
    }catch{feedback.textContent='提交状态未知，请先检查任务记录，避免重复执行。'}
  }
}
$('#bind').onclick=()=>bind($('#code').value.trim());
$('#reveal').onclick=()=>{
 const input=$('#code');input.type=input.type==='text'?'password':'text';
 $('#reveal').textContent=input.type==='text'?'隐藏查看码':'显示查看码'
};
$('dialog').onclose=()=>{resize();if(ready&&code)load()};
new MutationObserver(resize).observe($('dialog'),{attributes:true,attributeFilter:['open']});
function renderConfigRows(cfgData){
  const ob=$('#cfgOnboard');if(ob)ob.hidden=cfgData.status!=='default';
  $('#cfgPerm').value=cfgData.config.permission_mode;
  $('#cfgSuper').checked=!!cfgData.superagent;
  $('#cfgSession').value=cfgData.session_mode;
  $('#cfgCompact').value=cfgData.context_compact_mode;
  const rb=$('#cfgReadBudget');if(rb)rb.value=cfgData.read_token_budget??cfgData.config.read_token_budget??0;
  const wb=$('#cfgWriteBudget');if(wb)wb.value=cfgData.write_token_budget??cfgData.config.write_token_budget??0;
  const cs=cfgData.codex_status||{};
  const cst=$('#cfgCodexState');
  if(cst){cst.textContent=cs.enabled===false?'已停用':cs.available?'可用':'未检测到';cst.className='badge '+(cs.enabled===false?'codexOff':cs.available?'codexOn':'codexMissing')}
  const cpath=$('#cfgCodexPath');if(cpath)cpath.textContent=cs.path||'未检测到 codex.exe';
  const csrc=$('#cfgCodexSource');if(csrc)csrc.textContent='来源：'+(cs.source||'missing');
  const cwarn=$('#cfgCodexWarn');if(cwarn){
    cwarn.hidden=!cs.warning;
    cwarn.textContent=cs.source==='env'&&cs.enabled===false&&!cs.path?'环境已强制停用 Codex。修改 DSH_MCP_CODEX_EXE 后重启桥接才会生效。':cs.warning||''
  }
  const ccfg=cfgData.config||{};
  const css=$('#cfgSaveSummary');if(css)css.checked=ccfg.save_result_summary!==false;
  const cen=$('#cfgCodexEnabled');if(cen)cen.checked=ccfg.codex_enabled!==false;
  const cperm=$('#cfgCodexPerm');if(cperm)cperm.value=ccfg.codex_permission_mode||'read-only';
  const cnet=$('#cfgCodexNetEnv');if(cnet)cnet.checked=ccfg.codex_allow_network_env===true;
  const cmode=$('#cfgCodexModeBadge');if(cmode)cmode.textContent=cs.effective_permission&&cs.effective_permission!=='read-only'?'当前模式：'+cs.effective_permission:'临时只读 · 不读用户配置 · 不转发密钥';
  renderCodexModelOptions(Array.isArray(cfgData.codex_models)?cfgData.codex_models:[],ccfg.codex_model||'');
  syncCodexEffortUi(ccfg.codex_reasoning_effort||'');
  const ct=$('#cfgCodexTimeout');if(ct)ct.value=ccfg.codex_timeout_sec??0;
  const cx=$('#cfgCodexExe');if(cx)cx.value=ccfg.codex_exe||'';
  const ps=$('#cfgPreset');
  if(ps){
    const preset=cfgData.config.agent_preset||'';
    ps.replaceChildren(new Option('默认（PTC）',''),new Option('PTC','ptc'),new Option('原生工具','native'));
    if(preset&&!['ptc','native'].includes(preset))ps.append(new Option('此桌面模式不可用，请重新选择',preset));
    ps.value=preset
  }
  const fc=$('#cfgFollowCwd');if(fc){fc.checked=!!cfgData.follow_host_cwd;const rw=$('#cfgRootsWrap');if(rw)rw.hidden=fc.checked;fc.onchange=()=>{if(rw)rw.hidden=fc.checked}}
  const rt=$('#cfgRoots');if(rt&&Array.isArray(cfgData.policy_roots))rt.value=cfgData.policy_roots.join('\n');
  const top=cfgData.active_primary&&cfgData.active_primary.provider?cfgData.active_primary.provider+'/'+cfgData.active_primary.model:'无可用模型';
  const allowTip=cfgData.policy_providers&&cfgData.policy_providers.length?'策略白名单：'+cfgData.policy_providers.join(', '):'仅默认服务商';
  $('#cfgStatus').textContent='状态：'+cfgData.status+' · DSH 桌面权限：'+(cfgData.dsh_permission||'未知')+' · 生效权限：'+cfgData.effective_permission+(cfgData.superagent_active?' (Superagent)':cfgData.superagent?' (Superagent 未生效)':'')+' · 当前主选：'+top+' · '+allowTip+
    (cfgData.follow_host_cwd?(cfgData.host_binding?' · 当前项目由反重力会话确认':' · 启动目录：'+(cfgData.host_project||'不可用，请改用白名单')):'')+
    (cfgData.context_compact_tokens?' · 压缩阈值：'+cfgData.context_compact_tokens:'');
  const cw=$('#cfgWarning');if(cw){const bad=cfgData.status==='invalid';cw.hidden=!bad;if(bad)cw.textContent='实时配置校验失败，已回退保守预算 100000/300000（非新装默认 0/0）。原因：'+(cfgData.error||'配置内容无效')+'。处理建议：'+(cfgData.warning||'修正配置文件后重新保存。')}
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
    tr.innerHTML='<td><input type="checkbox" class="qe" '+((q.enabled&&allowed)?'checked ':'')+(allowed?'':'disabled title="策略白名单已禁用" ')+'></td><td>'+healthDot(m.provider,m.model,cfgData)+'</td><td>'+esc(m.provider)+'</td><td>'+esc(m.model)+'</td><td>'+(allowed?'允许':'<span class="policyOff">策略禁用（不在白名单）</span>')+'</td><td><input type="number" class="qw" min="1" max="1000" style="width:90px" value="'+(q.weight||100)+'"></td><td><select class="qr" style="width:120px">'+opts.join('')+'</select></td>';
    tr.dataset.provider=m.provider;tr.dataset.model=m.model;tr.dataset.allowed=allowed?'1':'0';
  }
  renderHealth7d(cfgData.health_7d||(data&&data.health_7d));
}
async function loadConfig(keepMessage){
  if(!ready)return;
  if(!keepMessage)$('#cfgMsg').textContent='';
  $('#main')?.removeAttribute?.('hidden');
  $('main').hidden=false;
  try{
    const res=await tool('dsh_runtime_config',{action:'get'});
    if(!res||!res.ok)throw Error(res?.message||res?.error||'读取失败');
    renderConfigRows(res);resize()
  }catch(e){$('#cfgStatus').textContent='配置读取失败：'+(e.message||e)}
}
async function saveConfig(){
  if(!ready)return;
  const queue=collectQueue();
  const followHost=$('#cfgFollowCwd')?$('#cfgFollowCwd').checked:false;
  const roots=(!followHost&&$('#cfgRoots'))?$('#cfgRoots').value.split(/\r?\n/).map(s=>s.trim()).filter(Boolean):undefined;
  const readBudget=budgetValue('#cfgReadBudget',100000);
  const writeBudget=budgetValue('#cfgWriteBudget',300000);
  const codexTimeout=parseInt($('#cfgCodexTimeout')?.value,10);
  const config={permission_mode:$('#cfgPerm').value,superagent:$('#cfgSuper').checked,follow_host_cwd:followHost,agent_preset:$('#cfgPreset')?$('#cfgPreset').value:'',session_mode:$('#cfgSession').value,context_compact_mode:$('#cfgCompact').value,read_token_budget:readBudget,write_token_budget:writeBudget,codex_enabled:$('#cfgCodexEnabled')?$('#cfgCodexEnabled').checked:true,codex_permission_mode:$('#cfgCodexPerm')?$('#cfgCodexPerm').value:'read-only',codex_allow_network_env:$('#cfgCodexNetEnv')?$('#cfgCodexNetEnv').checked:false,codex_model:codexModelValue(),codex_reasoning_effort:$('#cfgCodexEffort')?$('#cfgCodexEffort').value:'',codex_timeout_sec:Number.isNaN(codexTimeout)?0:codexTimeout,codex_exe:($('#cfgCodexExe')?.value||'').trim(),save_result_summary:$('#cfgSaveSummary')?$('#cfgSaveSummary').checked:true,queue};
  if(roots!==undefined)config.roots=roots;
  try{
    const res=await tool('dsh_runtime_config',{action:'save',config});
    if(!res||!res.ok)throw Error(res?.message||res?.error||'保存失败');
    renderConfigRows(res);$('#cfgMsg').textContent='已保存并热生效（反重力下次派发即生效）'
  }catch(e){$('#cfgMsg').textContent='保存失败：'+(e.message||e)}
}
let updateBusy=false;
async function checkUpdate(){
  if(!ready||updateBusy)return;updateBusy=true;const btn=$('#updateBtn');if(btn)btn.disabled=true;
  const pane=$('#updatePane');if(pane){pane.hidden=false;pane.textContent='正在检查更新…'}
  try{
    const res=await tool('dsh_runtime_config',{action:'check_update'});
    if(!res||res.ok===false)throw Error(res?.message||res?.error||'检查更新失败');
    renderUpdate(res);
  }catch(e){
    renderUpdate({status:'error',current_version:(data&&data.version_info&&data.version_info.bridge_version)||'',message:'检查更新失败：'+(e&&e.message?e.message:'服务不可用'),warning:'升级前请先结束在途任务；Windows 文件锁可能阻止替换文件；升级后请重启。',checked_at:0,cached:false,install_mode:'',upgrade_command:'',release_url:'https://github.com/xfx262866551/dsh-mcp/releases'});
  }finally{updateBusy=false;if(btn)btn.disabled=false}
}
async function probeChannels(){
  if(!ready)return;
  const btn=$('#cfgProbeBtn');if(btn)btn.disabled=true;
  const box=$('#cfgProbeResult');if(box)box.textContent='正在检测连通性…';
  try{
    const res=await tool('dsh_runtime_config',{action:'probe'});
    if(!res||res.ok===false)throw Error(res?.message||res?.error||'测连通失败');
    renderProbeResult(res);
  }catch(e){if(box)box.textContent='测连通失败：'+(e&&e.message?e.message:'请稍后重试')}
  finally{if(btn)btn.disabled=false}
}
async function init(){
 clearView();$('header').hidden=inline;
 theme({theme:matchMedia('(prefers-color-scheme:dark)').matches?'dark':'light'});
 try{
  const response=await request('ui/initialize',{protocolVersion:'2026-01-26',appInfo:{name:'DSH MCP',version:'__PLUGIN_VERSION__'},appCapabilities:{}});
  theme(response.hostContext);ready=true;send({method:'ui/notifications/initialized',params:{}});
  resize();if(code||!inline)load();schedule()
 }catch{$('#hint').textContent='宿主未连接，请使用独立 DSH 面板。'}
}
"""

BRIDGE = BRIDGE.replace("__PLUGIN_VERSION__", PLUGIN_VERSION)

def render(card):
    # Share table, metrics and tab behavior. Exclude all standalone HTTP and storage code.
    top, rest = PAGE.split("let secret=", 1)
    body = rest[rest.index("function summary()"):rest.index("async function sendHistory(")]
    footer = rest[rest.index("function schedule()"):rest.index("load();schedule();")]
    top = top.replace("</style>", "</style>"+STYLE, 1).replace("<main>", LINK+"<main hidden>", 1)
    if card:
        top = top.replace("<button>实时配置</button>", "", 1)
    return top + "const inline=" + ("true" if card else "false") + ";\n" + body + BRIDGE + footer + "init();</script></html>"
