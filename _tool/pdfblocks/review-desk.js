/* 提前批评审工作台。只组织已有的审查结果，所有评分/保存/取证请求仍由原入口处理。 */
(function () {
  "use strict";
  const statusNames = {pass:"通过", fail:"不通过", partial:"部分符合", manual:"待人工核验",
    external:"待外部核验", insufficient:"证据不足", unknown:"数据不足", pending:"待核验"};
  const filters = [["all","全部状态"],["attention","不通过 / 高风险 / 扣分"],["pending","待人工 / 外部核验"],["pass","已通过（无高风险）"]];
  const panels = [["overview","评审要点"],["evidence","原文证据"],["verify","人工核验"]];
  const isVeto = item => item.category ? item.category === "否决" : /^V/.test(item.id);
  const risk = item => item.risk_tier === "high_risk" && !item.manual_resolved;
  const tone = item => risk(item) ? "risk" : ({fail:"fail",pass:"pass",partial:"partial",external:"external"}[item.status] || "pending");
  const label = item => risk(item) ? "高风险待核" :
    (isVeto(item) && item.status==="fail" ? (item.manual_resolved?"人工确认否决":"初判不通过") :
      item.status==="pass" && item.requires_manual ? "初判通过，待核验" : statusNames[item.status] || "待核验");
  const pageOf = ref => Number(ref.page ?? ref.page_pdf ?? ref.p);
  const isPage = n => Number.isSafeInteger(n) && n > 0;
  const pending = ref => ref.evidence_status === "ocr_pending";
  const section = (title, body) => '<section class="rd-section"><h3>'+title+'</h3>'+body+'</section>';
  const details = (title, body, cls="rd-disclosure") => '<details class="'+cls+'"><summary>'+title+'</summary>'+body+'</details>';

  function highlightV8Failures(root,item) {
    if(item?.id!=='V8')return;
    for(const li of root.querySelectorAll('#rdPanel .rd-disclosure li')){
      if(li.closest('table')||!li.textContent.includes('不满足'))continue;
      const walker=document.createTreeWalker(li,NodeFilter.SHOW_TEXT),nodes=[];
      while(walker.nextNode()){
        const n=walker.currentNode;
        if(n.nodeValue.trim()&&!n.parentElement.closest('button,a,mark'))nodes.push(n);
      }
      for(const n of nodes){const mark=document.createElement('mark');mark.className='rd-v8-unsatisfied';mark.textContent=n.nodeValue;n.replaceWith(mark);}
    }
  }

  function create(api) {
    const h = api.escape;
    let state;
    function reset(doc) {
      state = {doc, id:null, panel:"overview", category:"all", status:"all", indexOpen:false, drafts:new Map()};
    }
    reset(null);
    function jumpToVerification(id) {
      state.category = state.status = "all";
      state.id = id; state.panel = "verify"; state.indexOpen = false;
    }
    function clearDraft(id) { state.drafts.delete(id); }
    function match(item) {
      if (state.category !== "all" && (isVeto(item) ? "veto" : "score") !== state.category) return false;
      if (state.status === "pending") return item.requires_manual || item.score_pending || ["manual","external","insufficient","unknown","pending"].includes(item.status);
      if (state.status === "pass") return item.status === "pass" && !risk(item) && !item.requires_manual && !item.score_pending;
      if (state.status === "attention") return risk(item) || ["fail","partial"].includes(item.status) ||
        (!isVeto(item) && !api.scorePending(item) && item.score != null && Number(item.score) < Number(item.points));
      return true;
    }
    function chip(ref) {
      const p = pageOf(ref), ocr = pending(ref), nav=!!ref.navigation_only;
      if (!isPage(p)) return '<span class="rd-meta">物理页未记录</span>';
      const material = String(ref.material || "");
      const scanned=ocr||nav;
      const mark=ref.quote??ref.text??ref.q??"";
      const name = (scanned?(mark?"定位"+material+"扫描文字":"查看"+material+"原图"):"查看原文") + "，物理页 " + p;
      return '<button type="button" class="link rd-chip'+(ocr?' rd-ocr':'')+'" data-p="'+p+'" data-q="'+
        h(ref.quote ?? ref.text ?? ref.q ?? "")+'" data-block="'+h(ref.block_id||ref.table_id||'')+'"'+((ref.table_row??ref.row)!=null?' data-row="'+h(ref.table_row??ref.row)+'"':'')+(!ocr&&!nav&&(ref.block_id||ref.table_id)?' data-precise="1"':'')+(ocr||nav?' data-original="1" data-nav="'+(nav?'1':'0')+'" data-material="'+h(material)+'"':'')+
        ' aria-label="'+h(name)+'" title="'+h(name)+'">'+(scanned?(mark?'定位扫描文字':'原图'):'原文')+' p'+p+'</button>';
    }
    function evidenceRefs(item) {
      // 保留原文、表头、行及不同来源身份。页码合并只用于快捷入口，不删明细。
      const pool = [...api.references(item),...(item.current_evidence||[]),...(item.ai?.stale?[]:item.ai?.evidence||[]),
        ...(item.business_checks||[]).flatMap(c=>c.evidence||[]),...(item.sub_results||[]).flatMap(c=>c.evidence||[])];
      const seen = new Set();
      return pool.filter(r=>{
        if (!r || typeof r !== "object") return false;
        const key = JSON.stringify([pageOf(r),r.block_id||r.table_id,r.table_row??r.row,r.quote??r.text,
          r.evidence_status,r.material||r.document||r.source_file,r.header_page,r.header,r.unit,r.remarks]);
        if (seen.has(key)) return false; seen.add(key); return true;
      });
    }
    function pageGroups(refs) {
      const groups = new Map();
      for (const ref of refs) {
        const p = pageOf(ref);
        const key = JSON.stringify([isPage(p)?p:0,ref.material||ref.document||ref.source_file||""]);
        if (!groups.has(key)) groups.set(key, []);
        groups.get(key).push(ref);
      }
      return [...groups.values()].sort((a,b)=>Number(pending(b[0]))-Number(pending(a[0])) ||
        (pageOf(a[0])||Infinity)-(pageOf(b[0])||Infinity));
    }
    function proofPanel(item, groups) {
      if (!groups.length) return '<div class="rd-empty"><h3>尚未定位原文证据</h3><p>这不等于材料缺失。可核对原 PDF，并在人工核验中记录依据。</p></div>';
      return '<section class="rd-section"><h3>证据出处</h3><p class="rd-meta">页码按 PDF 物理页计。OCR 摘录只作线索，须对照原图。</p>'+
        '<div class="rd-evidence-list">'+groups.map(list=>{
          const ref = list[0];
          const lines = list.map(r=>{
            const row=r.table_row??r.row;
            const loc = [r.block_id||r.table_id, row!=null?'原表第 '+row+' 行':''].filter(Boolean).join(" · ");
            const meta = (r.header?.length?'<p class="rd-meta">'+(isPage(Number(r.header_page))?chip({page:r.header_page,quote:r.header.join(" | ")})+' ':'')+'表头：'+h(r.header.join(" | "))+'</p>':'')+
              (r.unit?'<p class="rd-meta">单位：'+h(r.unit)+'</p>':'')+(r.remarks?'<p class="rd-meta">原行备注：'+h(r.remarks)+'</p>':'');
            const quote=String(r.quote??r.text??"未记录引文");
            const chars=Array.from(quote);
            const excerpt=chars.length>110?'<details class="rd-excerpt"><summary>'+h(chars.slice(0,110).join('')+'…')+
              '</summary><blockquote class="rd-quote">'+h(quote)+'</blockquote></details>':'<blockquote class="rd-quote">'+h(quote)+'</blockquote>';
            return '<div class="rd-evidence-row">'+chip(r)+excerpt+meta+
              (loc?'<small class="rd-meta">'+h(loc)+'</small>':'')+'</div>';
          });
          return '<div class="rd-page-group"><div class="rd-refbar">'+chip(ref)+' <strong>'+h(ref.material||ref.document||ref.source_file||"原文摘录")+'</strong>'+
            (list.some(pending)?'<span class="rd-meta">含待复核的 OCR 引文</span>':'')+'</div>'+lines[0]+
            (lines.length>1?details('同页其余 '+(lines.length-1)+' 条引文',lines.slice(1).join("")):'')+'</div>';
        }).join("")+'</div></section>';
    }
    function durationPair(checks) {
      return checks.map(c=>{
      const refs=c.evidence||[], val=c.values;
      const side=(key,title)=>{
        // 工期证据已由后端按字段、单位和阶段取出，按来源身份展示，不能再按裸数字猜来源。
        const sourced=refs.filter(r=>{
          const quote=String(r.quote||r.text||"").replace(/\s/g,"");
          const source=r.side||(/批复/.test(r.material||"")?"approval":/报告|可研文本/.test(r.material||"")?"report":"");
          return source===key && r.usage!=="title" && /(?:工期|建设期限|建设周期|建设期)/.test(quote);
        });
        return '<div class="rd-compare-side"><span>'+title+'</span><strong>'+h(val[key])+'</strong><div class="rd-refbar">'+sourced.map(chip).join(" ")+'</div></div>';
      };
      return section(checks.length>1?h(c.title||'工期')+'对照':'工期对照','<div class="rd-compare">'+side("approval","批复工期")+side("report","报告工期")+'</div>'+(c.calendar_checks||[]).map(x=>'<p class="rd-meta">'+h(x)+'</p>').join(''));
      }).join("");
    }
    function facts(item,refs) {
      // 仅陈列已标注的短字段与值，不从评审理由中再次取数、折算、补单位。
      const seg=item.script_segs||item.segs||{};
      const numeric=(seg.data||[]).map(row=>({row,m:/^([^：:]{2,11})[：:]\s*(\d[\d,.，%％\s]*(?:万元?|元|人|个月|%)?)$/.exec(row.t||"")}))
        .filter(x=>x.m).slice(0,3);
      if (!numeric.length) return "";
      return '<dl class="rd-facts">'+numeric.map(({row,m})=>'<div><dt>'+h(m[1])+'</dt><dd>'+h(m[2].trim())+'</dd>'+
        (isPage(Number(row.p))?chip(api.pageRef(row,refs)):'')+'</div>').join("")+'</dl>';
    }
    function aiPanel(item,index) {
      const a=item.ai||item.previous_ai;
      const content=a?'<p class="rd-meta rd-ai-previous" data-ai-previous hidden>上一轮意见 · 新结果返回后更新</p><p class="rd-meta">'+h(a.model||a.requested_model||"未记录模型")+
        (a.coverage?' · '+h(api.coverage(a.coverage)):'')+'</p>'+(!a.stale&&a.execution_status==='failed'?api.aiReason(a):!a.stale?classifiedAi(item.output_sections||{ai_suggestions:item.report_item?.suggestions}):'')+
        (a.coverage?.sent_page_ranges?details('本次实际送入哪些物理页','<p>'+h(a.coverage.sent_page_ranges)+
          '</p><p class="rd-meta">页内可能只送了部分段落或表行。点子项出处查看本次有据的判断。</p>'):'')+
        (a.review_issue&&!item.output_sections?.ai_available?'<p>'+h(a.review_issue)+'</p>':'')+
        ((a.sub_scores||[]).length&&!item.report_item?'<ul>'+a.sub_scores.map(r=>{
          const raw=(a.reported_parts||[]).filter(p=>p.id===r.id).map(p=>p.earned??'待核');
          return '<li>'+h(r.label)+'：模型报 '+h(raw.length?raw.join(' / '):'未返回')+'；校验后 '+h(api.subScore(r,r.max))+
            (r.reason?' · '+h(r.reason):'')+' '+(r.evidence||[]).map(chip).join(' ')+'</li>';
        }).join("")+'</ul>':'')+
        ((a.evidence||[]).length?details('AI 已校验引用',a.evidence.map(r=>'<p>'+api.sourceLine(r)+'</p>').join("")):''):
        '<p>本项尚无 AI 复核意见。</p>';
      return details(h(item.display_id||item.id)+' AI 复核意见'+(a?.stale?' · 已有意见，依据已更新':a&&item.report_item?'':a?' · '+h(statusNames[a.status]||"已有意见"):' · 未运行')+
        ' <span class="rd-ai-progress-badge" data-review-progress="'+h(item.id)+'" hidden></span>',content+
        '<button type="button" class="rd-secondary" data-session-ai="'+index+'">'+(a?'重新复核本项':'运行本项 AI 复核')+'</button>','rd-ai-note');
    }
    function classifiedAi(result) {
      const suggestions=result.ai_suggestions||[];
      const sourceNotes=result.ai_source_notes||[];
      return (suggestions.length?'<div class="rd-classified-ai advice"><h4>下一步建议</h4><ul>'+
          suggestions.map(text=>'<li>'+h(text)+'</li>').join('')+'</ul></div>':'')+
        (sourceNotes.length?details('查看 AI 引文校验与覆盖说明','<ul>'+sourceNotes.map(text=>'<li>'+h(text)+'</li>').join('')+'</ul>'):'');
    }

    function decisionStrip(item) {
      const t=item.decision_trail;
      if(!t) return '';
      const m=t.model, a=t.adoption||{}, raw=m?.raw_suggestion, human=t.human;
      const desc=(status,score)=>[statusNames[status]||'',score==null?'':String(score)+' 分'].filter(Boolean).join(' · ');
      const adoption={adopted:'已采纳',withheld:'未采纳',stale:'旧版未采用',not_run:'未运行'};
      const cell=(name,value)=>'<div><dt>'+h(name)+'</dt><dd>'+h(value)+'</dd></div>';
      const history=(t.history||[]).slice().reverse();
      return '<dl class="rd-trail">'+
        cell('程序初判',desc(t.program?.status,t.program?.score)+(t.program?.pending?' · 未定分':''))+
        cell('AI 原始建议（未经校验）',raw?desc(raw.verdict,raw.score):'本轮无建议')+
        cell('系统采纳',adoption[a.state]||'未采纳')+
        cell('人工终审',human?.final?desc(human.status,human.score):human?'已记录，尚未核完':'未确认')+'</dl>'+
        '<p class="rd-meta">'+h(a.reason||'')+'</p>'+
        (history.length?details('查看历史 AI 回执（'+history.length+'，均非本轮结果）',history.map(r=>'<p>'+
          h(r.legacy?'旧版记录，无法追溯当时是否采纳。':[r.at,r.model,desc(r.raw_suggestion?.verdict,r.raw_suggestion?.score),
            adoption[r.adoption?.state],r.adoption?.reason].filter(Boolean).join(' · '))+'</p>').join('')):'');
    }
    function v3Comparisons(item) {
      if(item.id!=="V3")return "";
      const rows=(list,cross=false)=>list.map(c=>{
        const v=c.values||{};
        const values=cross?'可研批复：'+(v.feasibility||'未明确')+'；初设批复：'+(v.design||'未明确'):'批复：'+(v.approval||'未明确')+'；报告：'+(v.report||'未明确');
        const obs=new Map();
        for(const x of c.observations||[]){const e=x.evidence||{};const key=x.side+'|'+x.value; if(!obs.has(key))obs.set(key,'<p>'+h((x.side==='approval'?'批复':'报告')+'：'+x.value)+' '+chip(e)+'</p>');}
        const resultName=({same:'一致',different:'不一致',changed:'阶段变化',missing:'缺少数据，无法比较',unresolved:'口径未对应，无法比较',ambiguous:'多份批复版本，无法比较'})[c.comparison_result]||(c.status==='supported'?'一致':c.status==='fail'?'不一致':'缺少数据，无法比较');
        return details(h(c.title)+' · '+h(resultName),'<p><strong>'+h(values)+'</strong></p><p>'+h(c.reason||'')+'</p>'+(c.calendar_checks||[]).map(x=>'<p class="rd-meta">'+h(x)+'</p>').join('')+(obs.size?[...obs.values()].join(''):'<div class="rd-refbar">'+(c.evidence||[]).map(chip).join(' ')+'</div>'));
      }).join('');
      let body='';
      for(const [stage,label] of [['feasibility','可研批复 ↔ 可研报告'],['design','初设批复 ↔ 初设文件']]){
        const cs=(item.same_stage_checks||item.business_checks||[]).filter(c=>c.id?.startsWith('V3-'+stage+'-')&&c.values);
        if(cs.length)body+=section('同阶段核查 · '+label,rows(cs));
      }
      const extra=(item.business_checks||[]).filter(c=>!c.values && (c.field==='approval_content'||c.field==='approval_gaps'));
      if(extra.length)body+=section('批复内容及缺项核对',extra.map(c=>details(h(c.title),'<p>'+h(c.reason||'')+'</p><div class="rd-refbar">'+(c.evidence||[]).map(chip).join(' ')+'</div>')).join(''));
      const bindings=Object.entries(item.source_bindings||{});
      if(bindings.length)body+=section('文书归属核验（防止跨项目、跨阶段串入）',bindings.map(([stage,b])=>'<p>'+h((stage==='design'?'初设':'可研')+'：'+(b.project||'项目全称未唯一确认')+'；'+b.reason)+' '+h((b.document_numbers||[]).join('、'))+'</p>').join(''));
      const cross=item.cross_stage_checks?.length?item.cross_stage_checks:(item.business_checks||[]).filter(c=>c.comparison_scope==='cross_stage'&&c.values);
      body+=section('跨阶段核查 · 初设批复 ↔ 可研批复', '<p class="rd-meta">阶段变化须核调整依据；缺值不从报告倒填，不仅凭变化直接否决。</p>'+(cross.length?rows(cross,true):'<p>尚未同时定位可研批复和初设批复，暂无法进行跨阶段比较；请核对两份批复及识别覆盖。</p>'));
      return body;
    }
    function v6Checks(item) {
      const groups=item.funding_destinations||[],summary=item.funding_summary||{};
      const refs=list=>{const seen=new Set();return (list||[]).filter(r=>{const key=pageOf(r)+'/'+(r.block_id||'')+'/'+(r.row??'');if(seen.has(key))return false;seen.add(key);return true;}).map(chip).join(' ');};
      const hits=groups.filter(g=>g.status==='命中'),wait=groups.filter(g=>g.status==='待核');
      const rows=status=>'<ul class="rd-v10-evidence">'+groups.flatMap(g=>g.checks.filter(c=>c.status===status).map(c=>'<li data-state="'+h(c.status==='命中'?'confirmed_missing':c.status==='待核'?'needs_review':'supported')+'">'+h(g.stage+' · '+g.purpose+'：'+c.reason)+' '+refs(c.evidence)+'</li>')).join('')+'</ul>';
      const total=!groups.length?'未取得可核查内容，无法判断。':hits.length?'是，命中 '+hits.length+' 项，一票否决，不通过。':wait.length?'未发现已确认命中项；仍有待核条件，尚不能确认全部排除。':'否，已核事项均未命中，通过。';
      return '<p><strong>是否命中负面清单（主体要求及附件1全项核查）：'+h(total)+'</strong></p>'+
        (hits.length?'<h4>具体命中事项</h4>'+rows('命中'):'')+
        '<p>待核事项：'+h(wait.length)+' 项。</p>'+(wait.length?rows('待核'):'')+
        '<h4>其余逐项核查依据</h4>'+rows('未命中')+
        '<p class="rd-v10-conclusion" data-state="'+h((summary.hit_items??0)>0?'fail':(summary.pending_items??0)>0?'manual':'pass')+'"><strong>'+h(item.script_segs?.concl||item.segs?.concl||'查看本项核查结果')+'</strong></p>';
    }
    function v1Warnings(item) {
      if(item.id!=='V1'||item.business_checks?.some(check=>check.id==='V1-3'))return '';
      const seg=item.script_segs||item.segs||{}, notices=new Map();
      const pool=[...(seg.data||[]).filter(x=>x.miss||/待核|请人工核对|须核原件|未明确/.test(x.t||'')).map(x=>({text:x.t,ref:api.pageRef(x,evidenceRefs(item))})),
        ...(item.program_checks||[]).filter(x=>x.ok===null).map(x=>({text:x.name,ref:{page:x.page,quote:x.quote||'',block_id:x.block_id||''}}))];
      for(const row of pool){
        if(!row.text)continue;
        const key=/财评报告或[“"]不再评审|财评文件/.test(row.text)?'fiscal':row.text;
        const notice=notices.get(key)||{text:row.text.replace('未核实，请人工核对','请人工核对'),refs:[]};
        if(row.ref&&isPage(pageOf(row.ref))&&!notice.refs.some(r=>pageOf(r)===pageOf(row.ref)))notice.refs.push(row.ref);
        notices.set(key,notice);
      }
      if(!notices.size)return '';
      return section('待核事项','<ul class="rd-v10-evidence">'+[...notices.values()].map(n=>'<li data-state="needs_review">'+h(n.text)+' '+n.refs.map(chip).join(' ')+'</li>').join('')+'</ul>');
    }
    const v10Pending = c => c.required!==false && ['needs_review','insufficient'].includes(c.status);
    function v10Warnings(item) {
      if(item.id!=='V10')return '';
      const checks=(item.income_review?.branches||[]).flatMap(b=>b.checks||[]).filter(v10Pending);
      if(!checks.length)return '';
      return section('待核事项','<ul class="rd-v10-evidence">'+checks.map(c=>{
        const pages=new Set();
        const refs=(c.evidence||[]).filter(r=>{const p=pageOf(r);if(pages.has(p))return false;pages.add(p);return true;});
        return '<li data-state="needs_review">'+h(c.title+'：'+c.reason)+' '+refs.map(chip).join(' ')+'</li>';
      }).join('')+'</ul>');
    }
    function v10Checks(item) {
      const review=item.income_review;
      if(!review)return '';
      const refs=check=>{
        const seen=new Set();
        return (check.evidence||[]).filter(r=>{const key=[pageOf(r),pending(r),r.navigation_only].join('/');if(seen.has(key))return false;seen.add(key);return true;}).map(chip).join(' ');
      };
      return (review.branches||[]).map(b=>section(b.id==='A'?'公益岗位收入核查':'分红／产业用工收入核查',
        '<ul class="rd-v10-evidence">'+b.checks.filter(c=>c.required!==false&&!v10Pending(c)).map(c=>
          '<li data-state="'+h(c.status)+'"><span>'+h(c.title)+'：'+h(c.reason)+'</span> '+refs(c)+'</li>').join('')+'</ul>'+
        '<p class="rd-v10-conclusion" data-state="'+h(b.decision)+'"><strong>'+h(({pass:'通过',fail:'不通过',manual:'待确认',not_triggered:'未触发否决'})[b.decision]||'待确认')+'：'+h(b.reason)+'</strong></p>'+
        (b.checks.some(c=>c.required===false)?details('口径参考项（不单独触发否决）',b.checks.filter(c=>c.required===false).map(c=>'<p>'+h(c.title+'：'+c.reason)+'</p>').join('')):''))).join('');
    }
    function overview(item,index,refs,groups) {
      const seg=item.script_segs||item.segs||{};
      const manual=item.reason_source==="人工核验" && item.manual_record?.reason;
      const usedAI=item.decision_trail?.adoption?.state==="adopted" && item.ai?.reason;
      const reason=manual || usedAI || item.script_reason || item.reason || "尚未形成可核验的理由。";
      const durations=(item.business_checks||[]).filter(x=>x.field==="duration" && x.values?.approval && x.values?.report);
      const conflict=durations.find(x=>x.candidate_conflict && x.reason);
      // 只摘录完整原句，长句不截断。“当前意见”与 AI 建议、原始程序判定分开。
      const first=String(reason).match(/^.*?[。！？](?=[\s\S])/s);
      const lead=manual || usedAI || conflict?.reason || (item.id==='V9'?reason:item.id==='V6'&&seg.concl?seg.concl:seg.concl && seg.concl.length>16?seg.concl:
        first && reason.length>155 && first[0].length>20 ? first[0] : reason);
      const alerts=item.benchmark_alerts||[];
      const preview=groups.filter(g=>isPage(pageOf(g[0]))).slice(0,3).map(g=>chip(g[0])).join(" ");
      const cited=preview?section("关键出处",'<div class="rd-refbar">'+preview+
        '<button type="button" class="rd-more" data-rd-goto="evidence">全部证据（'+refs.length+'）</button></div>'+
        (groups.some(g=>pending(g[0]))?'<p class="rd-meta">标为“原图”的扫描文字为 OCR 待人工复核，不代表文件已核实。</p>':'')):'';
      const hasTable=(item.business_checks||[]).length||(!isVeto(item)&&(item.program_checks||[]).length);
      const table=hasTable?api.process(item):'';
      const compactScoring=hasTable&&/^S[4-9]$/.test(item.display_id||item.id);
      return '<section class="rd-lead" data-tone="'+tone(item)+'"><h3>'+h(manual?"人工核验意见":usedAI?"已采纳的 AI 建议":"程序初判")+'</h3><p>'+h(hasTable&&!manual&&!usedAI?label(item):lead)+'</p></section>'+
        (item.point_review_summary?.resolved?'<p class="rd-meta">分项人工核验已确认 '+item.point_review_summary.resolved+' 项，剩余 '+item.point_review_summary.pending+' 项待核'+
          (!item.manual_record&&item.point_review_summary.pending===0?' · 可填写本项总评':'')+'</p>':'')+
        resultCards(item)+'<div id="rdProgramDetails" tabindex="-1">'+(table||api.process(item)||api.compactReason(item))+'</div>'+
        (!hasTable&&item.id!=='V3'?durationPair(durations)+facts(item,refs)+cited:'')+
        (item.decision_trail?details('本项结论怎么形成',decisionStrip(item)):'')+
        (alerts.length&&item.id!=='V7'?section("造价 / 工日预警",'<ul>'+alerts.map(a=>'<li>'+h(typeof a==="string"?a:a.detail||a.message||JSON.stringify(a))+'</li>').join("")+'</ul>'):'')+
        v1Warnings(item)+v10Warnings(item)+
        (item.id==='V3'?details('阶段对照与文书归属',v3Comparisons(item)):
          item.id==='V6'&&item.funding_destinations?.length?details('资金流向及命中细则',v6Checks(item)):
          item.id==='V10'&&item.income_review?.branches?.some(b=>b.decision!=='not_triggered'||!b.checks?.some(c=>c.id==='A_TABLE'))?details('收入与劳务报酬测算细则',v10Checks(item)):
          !isVeto(item)&&!compactScoring?api.subScores(item):'')+
        '<div id="rdAiDetails">'+aiPanel(item,index)+'</div>';
    }
    function resultCards(item) {
      const result=item.output_sections;
      if(!result)return '';
      const grid=(groups,title,target)=>'<section class="rd-section"><div class="rd-summary-heading"><h3>'+title+
        '</h3><button type="button" class="rd-more" data-rd-disclosure="'+target+'" aria-controls="'+target+'">'+
        (target==='rdProgramDetails'?'查看程序明细':'查看 AI 明细')+' ↓</button></div><div class="rd-result-grid">'+[
        ['satisfied','已取得／满足'],['failed','不满足'],['pending',item.id==='V4'&&target==='rdProgramDetails'?'待外部核验':'待核']
      ].map(([key,name])=>{
        const count=groups[key]?.length||0;
        return '<div class="rd-result-card '+key+(count?'':' is-empty')+'"><h4>'+name+'</h4><strong>'+count+'</strong></div>';
      }).join('')+'</div></section>';
      return grid(result.program,item.verification_points?.some(p=>p.record)?'当前分项核查':'程序核查','rdProgramDetails');
    }
    function pointForms(item,index,saved) {
      const firstPending=(item.verification_points||[]).findIndex(p=>!['pass','fail'].includes(p.record?.status));
      return (item.verification_points||[]).map((point,n)=>{
        const record=point.record||{};
        if((['pass','fail'].includes(record.status))!==saved)return '';
        const options=[['','请选择结论'],['pass','满足'],['fail','不满足'],['manual',point.external?'待外部核验':'待核']];
        const recordNote=point.record?'<p class="rd-meta">已保存 · '+h(record.reviewer)+' · '+h(record.ts)+'</p>':
          point.previous_record?'<p class="rd-meta">依据已变更，请重新核验。原理由：'+h(point.previous_record.reason)+'</p>':'';
        const badge=record.status?options.find(e=>e[0]===record.status)?.[1]:'未填写';
        const badgeTone=record.status==='manual'&&point.external?'external':record.status||'pending';
        const pointScore=point.max_points==null?'': '（'+h(point.max_points)+' 分）';
        return '<details class="rd-point-card" data-point-row="'+n+'"'+(!saved&&n===firstPending?' open':'')+'><summary><span>'+h(point.title)+pointScore+'</span>'+
          '<span class="rd-status" data-tone="'+h(badgeTone)+'">'+h(badge)+'</span></summary><p>'+h(point.reason)+'</p>'+
          '<label>分项结论<select data-point-status required>'+options.map(([value,label])=>'<option value="'+value+'" '+(value===(record.status||'')?'selected':'')+'>'+label+'</option>').join('')+'</select></label>'+
          '<label>分项理由<textarea data-point-reason required maxlength="10000" rows="2">'+h(record.reason||'')+'</textarea></label>'+
          '<label>'+ (point.external?'外部查询来源／文号':'佐证来源（选填）')+'<input data-point-reference maxlength="2000" value="'+h(record.external_reference||'')+'"></label>'+
          recordNote+'<button type="button" class="rd-secondary" data-point-save="'+index+'" data-point-index="'+n+'">保存本分项</button></details>';
      }).join('');
    }
    function verification(item,index,missing) {
      return '<article id="verify-'+h(item.id)+'" class="rd-section review-inline-verification"><h3>本项核验记录</h3>'+
        (missing?.length?'<p class="field-error" role="alert">请补齐：'+h(missing.join("；"))+'</p>':'')+
        (item.manual_reasons?.length?'<p>'+h(item.manual_reasons.join("；"))+'</p>':'')+
        (item.previous_review?details('上次人工核验（未用于本轮结论）','<p>'+h([item.previous_review.reviewer,item.previous_review.ts,item.previous_review.reason].filter(Boolean).join(' · '))+'</p>'):'')+
        (isVeto(item)&&!item.point_review_summary?.pending?'<p class="rd-meta">本轮没有待填写的核查分项。</p>':'')+
        (!isVeto(item)&&item.verification_points?.length&&!item.point_review_summary?.pending?'<p class="rd-meta">各项已给初评分，可按原件或补充材料核对并调整。</p>':'')+
        pointForms(item,index,false)+(item.verification_points?.some(p=>['pass','fail'].includes(p.record?.status))?
          details('已确认的分项记录',pointForms(item,index,true)):'')+
        (item.requires_manual||item.manual_record?section('本项总评',api.manual(item,index)):
          details('本项总评（需要调整时填写）',api.manual(item,index)))+'</article>';
    }
    function entry(item) {
      return '<button class="rd-item" type="button" data-rd-item="'+h(item.id)+'" aria-current="'+(item.id===state.id)+'">'+
        '<span class="rd-code">'+h(item.display_id||item.id)+'</span><span class="rd-item-body"><span class="rd-item-title">'+h(item.title)+'</span>'+
        '<span class="rd-item-meta"><i class="rd-dot" data-tone="'+tone(item)+'" aria-hidden="true"></i>'+h(label(item))+
        (!isVeto(item)?' · '+h(api.scorePending(item)?'未定分':api.scoreText(item)):'')+
        (state.drafts.has(item.id)?' · 有草稿':'')+' <span class="rd-ai-progress-badge" data-review-progress="'+h(item.id)+'" hidden></span></span></span><span class="rd-chevron" aria-hidden="true">›</span></button>';
    }
    function render(root,doc,data,redraw) {
      if (state.doc!==doc) reset(doc);
      const listTop=root.querySelector(".rd-list")?.scrollTop||0;
      const rows = data.items||[], filtered=rows.map((item,index)=>({item,index})).filter(({item})=>match(item));
      const previous=state.id;
      const current=filtered.find(({item})=>item.id===state.id)||filtered[0];
      state.id=current?.item.id||null;
      if(previous!==state.id) {
        api.closePreview();
        if(state.panel==="verify")state.panel="overview";
      }
      const active=current?.item;
      const categoryBtns=[["all","全部",rows.length],["veto","否决项",rows.filter(isVeto).length]];
      const groups=[["一票否决",true],["评分审查",false]].map(([title,veto])=>{
        const set=filtered.filter(({item})=>isVeto(item)===veto);
        return set.length?'<div class="rd-group"><h3 class="rd-list-label">'+title+'</h3>'+set.map(({item})=>entry(item)).join("")+'</div>':'';
      }).join("");
      root.dataset.indexOpen=String(state.indexOpen);
      const indexPane='<nav class="rd-index" aria-label="审查项目录"><div class="rd-index-head"><h2>审查目录</h2>'+
        '<span class="rd-count" role="status">'+filtered.length+' / '+rows.length+' 项</span>'+
        '<button type="button" class="rd-mobile-pick" aria-controls="rdIndexBody" aria-expanded="'+state.indexOpen+'">'+
        (state.indexOpen?'收起目录':'切换审查项')+'</button></div><div class="rd-index-body" id="rdIndexBody">'+
        '<div class="rd-categories" role="group" aria-label="审查类别">'+categoryBtns.map(([k,t,n])=>
          '<button type="button" data-sess-cat="'+k+'" aria-pressed="'+(k===state.category)+'">'+t+' <span>'+n+'</span></button>').join("")+'</div>'+
        '<div class="rd-filters"><label for="sessStatusFilter">状态</label><select id="sessStatusFilter">'+filters.map(([k,t])=>
          '<option value="'+k+'"'+(state.status===k?' selected':'')+'>'+t+'</option>').join("")+'</select></div>'+
        '<div class="rd-list">'+(groups||'<p class="rd-meta">没有符合条件的审查项。</p>')+'</div></div></nav>';
      let sheet;
      if (!active) {
        sheet='<section class="rd-sheet rd-empty"><h2>'+(rows.length?'没有匹配的审查项':'暂无审查项')+'</h2><p>'+
          (rows.length?'可清除筛选，返回完整目录。':'待解析和初评完成后，请刷新结果。')+'</p>'+
          (rows.length?'<button class="rd-secondary" type="button" data-rd-reset>清除筛选</button>':'')+'</section>';
      } else {
        const pos=filtered.indexOf(current), refs=evidenceRefs(active), groups=pageGroups(refs);
        const miss=data.completion_requested?(data.completion_check?.missing||[]).find(m=>m.id===active.id)?.missing:null;
        const body=state.panel==="verify"?verification(active,current.index,miss):state.panel==="evidence"?proofPanel(active,groups):overview(active,current.index,refs,groups);
        sheet='<article class="rd-sheet" aria-labelledby="rdActiveTitle"><div class="rd-sheet-head"><div class="rd-head-line">'+
          '<div class="rd-kicker"><span class="rd-section-id">'+h(active.display_id||active.id)+'</span> '+(isVeto(active)?"一票否决":"评分审查")+'</div>'+
          '<div class="rd-steps"><button type="button" data-rd-step="-1" aria-label="上一审查项"'+(pos===0?' disabled':'')+'>‹</button>'+
          '<span>'+ (pos+1)+' / '+filtered.length+'</span><button type="button" data-rd-step="1" aria-label="下一审查项"'+(pos+1===filtered.length?' disabled':'')+'>›</button></div></div>'+
          '<div class="rd-head-line"><h2 id="rdActiveTitle" tabindex="-1">'+h(active.title)+'</h2>'+
          '<span class="rd-status" data-tone="'+tone(active)+'">'+h(label(active))+'</span></div>'+
          (!isVeto(active)?'<p class="rd-score">评分：'+h(api.scoreText(active))+'</p>':'')+'</div>'+
          '<div class="rd-tabs" role="group" aria-label="本项内容">'+panels.map(([k,t])=>'<button type="button" data-rd-panel="'+k+'" aria-controls="rdPanel" aria-pressed="'+(k===state.panel)+'">'+
            t+(k==="evidence"?' <span>'+refs.length+'</span>':k==='verify'&&active.point_review_summary?.total?' <span>待核 '+active.point_review_summary.pending+'</span>':'')+'</button>').join("")+'</div>'+
          '<div class="rd-panel" id="rdPanel" role="region" aria-label="'+panels.find(p=>p[0]===state.panel)[1]+'">'+body+'</div></article>';
      }
      const veto=data.veto_conclusion;
      const projectOverview=veto?'<section class="rd-project-overview" aria-label="一票否决总览"><div>'+
        '<p class="rd-project-name">'+h(data.material||'提前批评审')+'</p><h2>'+h(veto.conclusion||veto.text||'一票否决总览')+'</h2></div>'+
        '<dl><div><dt>否决项</dt><dd>'+rows.filter(isVeto).length+'</dd></div>'+
        '<div><dt>待核</dt><dd>'+(veto.pending_ids||[]).length+'</dd></div>'+
        '<div><dt>人工确认否决</dt><dd>'+(veto.confirmed_veto_ids||[]).length+'</dd></div></dl></section>':'';
      root.innerHTML=projectOverview+'<div class="rd-workspace">'+indexPane+sheet+'</div>';
      if(state.panel==='overview')highlightV8Failures(root,current?.item);
      const one=s=>root.querySelector(s), many=s=>root.querySelectorAll(s);
      const list=one(".rd-list"); list.scrollTop=listTop;
      function refocus(selector, scroll=false) {
        redraw();
        const el=one(selector);
        if (el) {el.focus({preventScroll:!scroll});}
      }
      function select(id,fromStep=false) {
        if(state.id!==id)api.closePreview();
        state.id=id; state.panel="overview"; state.indexOpen=false;
        redraw();
        const heading=one("#rdActiveTitle"), selected=one('.rd-item[aria-current="true"]');
        const mobile=getComputedStyle(one(".rd-mobile-pick")).display!=="none";
        if(mobile || fromStep) heading?.focus({preventScroll:!mobile});
        else selected?.focus({preventScroll:true});
        const sheet=one(".rd-sheet"), bar=document.querySelector(".app-topbar");
        if(!mobile && sheet && heading && heading.getBoundingClientRect().bottom<(bar?.getBoundingClientRect().bottom||0)){
          sheet.scrollIntoView({block:"start"});
        }
        const rail=one(".rd-list");
        if(!mobile && selected && rail.scrollHeight>rail.clientHeight) {
          const r=rail.getBoundingClientRect(), b=selected.getBoundingClientRect();
          if(b.bottom>r.bottom) rail.scrollTop+=b.bottom-r.bottom;
          else if(b.top<r.top) rail.scrollTop-=r.top-b.top;
        }
      }
      one(".rd-mobile-pick").onclick=()=>{state.indexOpen=!state.indexOpen;refocus(".rd-mobile-pick");};
      many("[data-sess-cat]").forEach(b=>b.onclick=()=>{state.category=b.dataset.sessCat;refocus('[data-sess-cat="'+state.category+'"]');});
      one("#sessStatusFilter").onchange=e=>{state.status=e.target.value;refocus("#sessStatusFilter");};
      many("[data-rd-item]").forEach(b=>b.onclick=()=>select(b.dataset.rdItem));
      many("[data-rd-step]").forEach(b=>b.onclick=()=>{const next=filtered[filtered.indexOf(current)+Number(b.dataset.rdStep)];if(next)select(next.item.id,true);});
      many("[data-rd-panel], [data-rd-goto]").forEach(b=>b.onclick=()=>{state.panel=b.dataset.rdPanel||b.dataset.rdGoto;refocus('[data-rd-panel="'+state.panel+'"]');});
      many('[data-rd-disclosure]').forEach(button=>button.onclick=()=>{
        const target=one('#'+button.dataset.rdDisclosure);
        const disclosure=target?.querySelector(':scope > details.rd-ai-note');
        if(disclosure)disclosure.open=true;
        (disclosure?.querySelector('summary')||target)?.focus({preventScroll:true});
        target?.scrollIntoView({block:'start'});
      });
      const resetButton=one("[data-rd-reset]");
      if (resetButton) resetButton.onclick=()=>{state.status=state.category="all";state.indexOpen=false;refocus("#rdActiveTitle",true);};
      if(active && state.panel==="verify") {
        const form=one(".conversation-verify");
        const fields=[...form.querySelectorAll("select,input,textarea")];
        const snapshot=()=>fields.map(f=>f.value);
        const defaults=snapshot(), draft=state.drafts.get(active.id);
        if (draft) fields.forEach((f,n)=>{if(draft[n]!==undefined)f.value=draft[n];});
        const note=one("[data-rd-draft]");
        function changed() {
          const values=snapshot(), dirty=values.some((v,n)=>v!==defaults[n]);
          if(dirty)state.drafts.set(active.id,values);else clearDraft(active.id);
          if(note)note.textContent=dirty?"有未保存的修改":"";
        }
        if(draft) changed();
        form.oninput=form.onchange=changed;
        many('.rd-point-card').forEach(card=>{
          const point=active.verification_points[Number(card.dataset.pointRow)];
          const key=active.id+'#'+point.id+'#'+point.basis_stamp;
          const inputs=[...card.querySelectorAll('select,textarea,input')];
          const draft=state.drafts.get(key);
          if(draft){inputs.forEach((field,i)=>field.value=draft[i]);card.open=true;
            const parent=card.parentElement.closest('details');if(parent)parent.open=true;}
          card.oninput=()=>state.drafts.set(key,inputs.map(field=>field.value));
        });
      }
    }
    return {render,reset,clearDraft,jumpToVerification};
  }
  window.ReviewDesk={create};
})();
