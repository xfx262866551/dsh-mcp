"""Shared static front-end fragments reused by the dashboard and MCP panel UIs."""

ROOT_VARS_CSS = r""":root{--bg:#f4f6fa;--fg:#192841;--card:#fff;--line:#dfe6ef;--muted:#63748b;--header:#12243b;--accent:#126b63;--accent2:#10574e;--warn-bg:#fff2df;--warn-fg:#943416;--warn-line:#b45309;--soft:#f8fafc;--hover:#edf4fb;--grid:#e8eef3}"""

CODEX_CSS = r""".codexOn,.codexSafe{background:#e4f3f2;color:#0b6b5f}.codexMissing{background:#fff2df;color:#943416}.codexOff{background:#eef1f5;color:#63748b}
#cfgCodexStatus code{font-family:Consolas,monospace;font-size:12px;background:var(--soft);border:1px solid var(--line);border-radius:6px;padding:2px 6px;overflow-wrap:anywhere}
#cfgCodexWarn{color:var(--warn-fg)}
#cfgCodexModelHint,#cfgCodexModelReason{color:var(--muted)}"""

HEALTH_CSS = r""".healthDot{display:inline-block;width:10px;height:10px;border-radius:50%;background:#9aa7b8;vertical-align:middle}.health-healthy{background:#16a34a}.health-cooling{background:#e0a800}.health-failing{background:#dc2626}.health-unknown{background:#9aa7b8}.resultSummary{white-space:pre-wrap;overflow-wrap:anywhere;background:var(--soft);border-radius:6px;padding:8px 10px}"""

PROBE_CSS = r""".probeBadge{display:inline-block;padding:2px 8px;border-radius:6px;font-size:12px;background:#eef1f5;color:var(--muted);margin-right:6px}
.probeBadge.probe-ok,.probeBadge.probe-available,.probeBadge.probe-reachable{background:#e4f3f2;color:#0b6b5f}
.probeBadge.probe-degraded,.probeBadge.probe-configured,.probeBadge.probe-disabled,.probeBadge.probe-unavailable{background:#fff2df;color:#943416}
.probeBadge.probe-unreachable{background:#fde8e8;color:#b42318}"""

PANEL_LAYOUT_CSS = r"""body{overflow-wrap:anywhere}main{margin:14px auto;width:94%}
#link{display:flex;align-items:center;gap:8px;flex-wrap:wrap;padding:12px 3%;background:#e4f3f2}
#link input{width:205px;max-width:100%;font-family:monospace}#link span{font-size:12px}
#card{margin:0;padding:14px;border-radius:8px}
#card strong{font-size:18px}#card .row{justify-content:space-between}
#card meter{width:100%}#card p{margin:8px 0}
textarea{width:100%;min-height:86px;background:inherit;color:inherit;border:1px solid #8594ab;border-radius:6px;padding:9px}
#action{margin-top:20px}#action button{margin:6px 0}#feedback{color:#13766c}
#updatePane a{color:inherit}"""

SHARED_JS_HELPERS = r"""const STATE_LABELS={completed:'已完成',running:'运行中',queued:'排队中',failed:'失败',cancelled:'已取消',interrupted:'已中断',cancelling:'取消中',draining:'收尾中',active:'可继续',archived:'已归档',trashed:'回收站',purging:'待完成清除'};
const labels=new Map(Object.entries(STATE_LABELS));
const colors=['#10867c','#416bd1','#cc4a44','#98a7bb'], groups=['已完成','进行中','异常','其他'];
function group(s){return ['completed','active'].includes(s)?0:['running','queued','draining','cancelling'].includes(s)?1:['failed','interrupted'].includes(s)?2:3}
const budgetValue=(id,legacy)=>{const v=parseInt($(id)?.value,10);return Number.isNaN(v)?legacy:(v===0?0:Math.max(1000,Math.min(10000000,v)))};
function healthDotHtml(status,title){return '<span class="healthDot health-'+esc(status)+'" title="'+esc(title)+'" aria-label="'+esc(status)+'"></span>'}
function healthSummaryText(h){
 const s=h&&h.summary;
 if(!s||(!(Number(s.total_ok)||0)&&!(Number(s.total_fail)||0)))return '7 天通道汇总：暂无通道样本';
 const ok=Number(s.total_ok)||0,fail=Number(s.total_fail)||0,rate=Number(s.success_rate),avg=Number(s.avg_elapsed_sec)||0;
 return '7 天通道汇总：成功率 '+(Number.isFinite(rate)?rate.toFixed(1)+'%':'—')+'（成功 '+ok+' / 失败 '+fail+'） · 平均耗时 '+avg.toFixed(1)+' 秒 · 最稳通道 '+(s.top_provider||'—');
}
function probeBadgeHtml(label,status){return '<span class="probeBadge probe-'+esc(status||'unknown')+'">'+esc(label)+'</span>'}
function formatElapsed(elapsed,silent){return elapsed+' 秒'+(silent!=null?'（静默 '+silent+' 秒）':'')}
const CODEX_EFFORTS=['low','medium','high','xhigh','max'];
function codexReasoningOptions(levels,current){
 const supported=levels?CODEX_EFFORTS.filter(e=>levels.includes(e)):CODEX_EFFORTS.slice();
 const opts=[new Option('默认（跟随 Codex CLI）','')];
 for(const e of CODEX_EFFORTS){
  const ok=supported.includes(e);
  const opt=new Option(e+(ok?'':'（当前模型未列出）'),e);
  if(!ok&&e!==current)opt.disabled=true;
  opts.push(opt);
 }
 if(current&&!CODEX_EFFORTS.includes(current))opts.push(new Option(current+'（当前模型未列出）',current));
 return {options:opts,supported};
}
function codexModelValue(){
 const sel=$('#cfgCodexModel');if(!sel)return '';
 if(sel.value==='__custom__'){const v=($('#cfgCodexModelCustom')?.value||'').trim();return v==='__custom__'?'':v}
 return sel.value==='__custom__'?'':sel.value;
}
function collectQueue(){
 const queue=[];
 document.querySelectorAll('#cfgQueue tr').forEach(tr=>{
  const cb=tr.querySelector('.qe');
  queue.push({provider:tr.dataset.provider,model:tr.dataset.model,enabled:cb.disabled?false:cb.checked,weight:Math.max(1,Math.min(1000,parseInt(tr.querySelector('.qw').value,10)||100)),reasoningEffort:tr.querySelector('.qr').value.trim()});
 });
 return queue;
}
function crossReviewTarget(executor){return executor==='codex'?'dsh':'codex'}
function crossReviewLabel(executor){return crossReviewTarget(executor)==='codex'?'让 Codex 复审':'让 DSH 复审'}
function crossReviewPrompt(job){
 const target=crossReviewTarget(job&&job.executor),label=target==='codex'?'Codex':'DSH';
 const requestId='review-'+Date.now().toString(36)+'-'+Math.random().toString(36).slice(2,8);
 const title=String(job&&job.task||'未命名任务');
 const summary=String(job&&job.result_summary||'').slice(0,2000);
 return ['请让 '+label+' 独立只读复审下面这个已完成任务的结果，不要修改文件，不要复用原会话，也不要续跑原作业。',
  '新的 request_id：'+requestId,
  '任务标题：'+title,
  '脱敏结果摘要：'+summary,
  '只基于以上信息给出复审意见；需要更多材料时请列出待提供的文件路径。'].join('\n');
}
function crossReviewFallback(text){
 const host=document.querySelector('dialog[open]')||document.body;
 const box=document.createElement('dialog');
 box.setAttribute('data-cross-review','1');
 box.setAttribute('aria-label','手动复制复审指令');
 box.style.cssText='margin:auto;width:min(640px,94vw);height:auto;max-height:90vh;padding:0;border-radius:10px';
 const wrap=document.createElement('div');
 wrap.style.cssText='background:var(--card,#fff);color:inherit;border:1px solid var(--line,#ccc);border-radius:10px;padding:14px;max-width:640px;width:96%;display:flex;flex-direction:column;gap:8px';
 const hint=document.createElement('small');hint.textContent='当前宿主不支持自动复制，请手动复制以下独立只读复审指令：';
 const area=document.createElement('textarea');area.value=text;area.rows=8;area.readOnly=true;area.style.width='100%';area.style.fontFamily='monospace';
 const close=document.createElement('button');close.type='button';close.textContent='关闭';close.onclick=()=>box.close();
 box.onclose=()=>box.remove();
 wrap.append(hint,area,close);box.append(wrap);host.append(box);
 box.showModal();area.focus();area.select();
}
function crossReviewCopy(job,btn){
 const text=crossReviewPrompt(job);
 const done=ok=>{if(!btn)return;const old=btn.textContent;btn.textContent=ok?'已复制复审指令':'请手动复制';setTimeout(()=>{btn.textContent=old},1800)};
 const fallback=()=>{
   if(btn&&(!btn.isConnected||btn.closest('dialog:not([open])')))return;
   done(false);crossReviewFallback(text)
 };
 try{if(navigator.clipboard&&navigator.clipboard.writeText){navigator.clipboard.writeText(text).then(()=>done(true),fallback);return}}catch(e){}
 fallback();
}"""
