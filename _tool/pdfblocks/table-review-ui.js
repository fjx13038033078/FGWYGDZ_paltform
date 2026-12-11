/* 三个审查入口共用证据展示；不在前端改分。 */
(function(){
 const esc=x=>String(x??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
 const rowLabel=r=>r==null?'':String(r)==='0'?'表头':/^caption/.test(String(r))?'表题线索':/^text/.test(String(r))?'正文':'第'+r+'行';
 function sources(refs){return (refs||[]).map(s=>{
   const page=Number(s.page??s.page_pdf), block=s.block_id||s.table_id||'', row=s.table_row??s.row;
   return '<div class="tr-source">'+(Number.isSafeInteger(page)&&page>0?
     '<button type="button" class="link" data-p="'+page+'" data-q="'+esc(s.quote||'')+'" data-table="'+esc(block)+
     '" data-row="'+esc(row??'')+'" data-nav-only="'+(s.navigation_only||s.evidence_status==='ocr_pending'?'1':'0')+'">原页 p'+page+
     ' '+esc(rowLabel(row))+'</button>':'<span>未取得原页位置</span>')+
     (s.quote?'<span> '+esc(s.quote)+'</span>':'')+'</div>';
 }).join('')||'<span class="tr-muted">未取得可点击原文，不能据此认定缺项。</span>'}
 function aiButton(type,id,label){return '<button type="button" data-ai-type="'+esc(type)+'" data-ai-id="'+esc(id||'')+'">'+esc(label||'AI复核本条')+'</button>'}
 function businessChecks(result){const groups={};for(const c of result.business_checks||[])(groups[c.id]??=[]).push(c);return Object.entries(groups).map(([id,cs])=>'<details><summary>'+esc(id)+' · '+cs.length+'批子项记录（分批缺证不等于全文缺失）</summary>'+cs.map(c=>'<div><b>批'+esc(c.batch)+' · '+esc(({supported:'本批原文支持',needs_review:'存在待核事项',insufficient:'本批证据不足或引用未通过',not_applicable:'本批提出不适用，需核依据'})[c.status]||c.status)+'</b> '+esc(c.reason)+sources(c.evidence)+'</div>').join('')+'</details>').join('')}
 function ai(result){if(!result)return '';const status={supported:'给定原文支持',needs_review:'建议复核',insufficient:'材料不足或引用未通过'};
 return '<div class="tr-ai"><b>AI复核意见与证据</b><p>模型 '+esc(result.returned_model||result.requested_model)+'；完成 '+result.completed+'/'+result.batches+' 批；失败 '+result.failed+'；拦截无效引用 '+result.invalid_citations+'。意见不替代脚本公式和人工认定。</p>'+
 (result.assessments||[]).map(a=>'<div><strong>'+esc(status[a.status]||a.status)+'</strong>：'+esc(a.reason)+sources(a.evidence)+'</div>').join('')+
 businessChecks(result)+
 (result.findings||[]).map(f=>'<div><b>建议：</b>'+esc(f.message)+sources([f])+'</div>').join('')+
 (result.recognitions||[]).map(r=>'<div><b>AI表名建议：</b>'+esc(r.original_title||'未取得表题全名')+'；标准类 '+esc(r.standard_id)+'。'+esc(r.reason)+sources([r])+'</div>').join('')+
 (!(result.assessments||[]).length&&!(result.findings||[]).length?'<p>未返回可核验的具体意见，不能据此认定通过。</p>':'')+
 (result.skipped||[]).map(x=>'<p>'+esc(x.reason)+'</p>').join('')+(result.errors||[]).map(x=>'<p>批次'+x.batch+'失败：'+esc(x.error)+'</p>').join('')+'</div>'}
 function subject(s,doc,withButton=false){if(!s)return '';return '<div class="tr-subject"><h4>'+esc(s.display_id||s.id)+' '+esc(s.title)+'</h4>'+
 (s.business_checks||[]).map(c=>'<details><summary>'+esc(c.title)+' · '+esc(c.status)+'</summary><p>'+esc(c.reason)+'</p>'+sources(c.evidence)+ (c.ai_review?'<details><summary>AI复核记录</summary>'+c.ai_review.reasons.map(r=>'<p>'+esc(r)+'</p>').join('')+sources(c.ai_review.evidence)+'</details>':'')+'</details>').join('')+
 '<details><summary>规则与识别记录</summary><p>'+esc(s.pending||'')+'</p><p>识别表块 '+s.checks.table_blocks+' 个，复算 '+s.checks.calculations+' 条，线索 '+s.checks.findings+' 条。</p>'+ (s.rule?'<div>'+esc(s.rule.standard).replace(/\n/g,'<br>')+'</div><div>'+esc(s.rule.steps).replace(/\n/g,'<br>')+'</div>':'')+'</details>'+
 '<details><summary>本项已定位原文（'+s.evidence.length+'条）</summary>'+sources(s.evidence)+'</details>'+
 '</div>'}
 window.TableReviewUI={esc,rowLabel,sources,aiButton,ai,subject};
})();
