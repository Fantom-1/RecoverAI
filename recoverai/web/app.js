"use strict";
const $=id=>document.getElementById(id);
let owner="",project="",execution="",cursor=null,epoch=0;
const el=(tag,text="",className="")=>{const node=document.createElement(tag);node.textContent=text;node.className=className;return node;};
const status=value=>el("span",value,"status "+value);
const button=(text,fn,primary=false)=>{const b=el("button",text,primary?"primary":"");b.type="button";b.onclick=()=>guard(fn);return b;};
function notice(message=""){ $("notice").textContent=message; }
async function guard(fn){try{notice();await fn();}catch(e){notice(e.message);}}
async function api(path,options={}){
 const response=await fetch(path,{...options,headers:{"Authorization":"Bearer "+owner,"Content-Type":"application/json",...options.headers}});
 if(!response.ok){let detail;try{detail=(await response.json()).detail;}catch{}throw new Error(typeof detail==="string"?detail:"Request failed ("+response.status+")");}
 return response.status===204?null:response.json();
}
const enc=encodeURIComponent;
const scope=()=>"?project_id="+enc(project);
const post=(path,body)=>api(path,{method:"POST",body:body===undefined?undefined:JSON.stringify(body)});
function displaySecret(target,title,secret){
 target.replaceChildren(el("p",title),el("pre",secret),button("Hide",()=>target.replaceChildren()));
}
function displayConnection(target,p,row){
 displaySecret(target,"Ingestion token - keep private. ID "+row.id,row.token);
 if(row.expires_at)target.append(el("p","Expires: "+new Date(row.expires_at*1000).toLocaleDateString(),"muted"));
 const details=el("details"), summary=el("summary","Connection setup");details.append(summary);
 details.append(el("p","Set these environment values in your application. Use a secret manager or masked prompt for the token.","muted"),
   el("pre","RECOVERAI_URL="+location.origin+"\nRECOVERAI_PROJECT_ID="+p+"\nRECOVERAI_INGESTION_TOKEN=<your ingestion token>"),
   el("p","Check the connection (add --framework langgraph for LangGraph):","muted"),
   el("pre","recoverai doctor"));
 details.open=true;target.append(details);
}
async function manageTokens(){
 const p=project,base="/api/projects/"+enc(p)+"/tokens",rows=await api(base);
 if(p!==project)return;
 const target=$("tokenOutput");target.replaceChildren(el("h3","Ingestion tokens"));
 if(!rows.length)target.append(el("p","No ingestion tokens","muted"));
 for(const row of rows){
   const details=el("details"),label=el("summary",(row.active?"Active":"Expired")+" · "+row.id.slice(0,8));
   details.append(label,el("p","ID: "+row.id,"muted"),el("p","Expires: "+new Date(row.expires_at*1000).toLocaleDateString(),"muted"));
   details.append(button("Rotate",async()=>{
     if(!window.confirm("Replace this token? The old token stops working for new ingestion requests."))return;
     const replacement=await post(base+"/"+enc(row.id)+"/rotate");
     if(p===project)displayConnection(target,p,replacement);
   }),button("Revoke",async()=>{
     if(!window.confirm("Revoke this ingestion token? Its existing traces are preserved."))return;
     await api(base+"/"+enc(row.id),{method:"DELETE"});if(p===project)await manageTokens();
   }));target.append(details);
 }
 target.append(button("Hide",()=>target.replaceChildren()));
}
function reconciliationControls(plan,target){
 const path="/api/recoveries/"+enc(plan.id);
 if(plan.state==="dispatched"){
   target.append(el("p",plan.review_recommended?"Dispatch has been outstanding for at least five minutes. The worker may still be running; inspect before acting.":"Dispatch recorded. If the worker disappears, reconcile manually. Do not retry.","muted"));
   target.append(button("Mark unresolved",async()=>{
     if(!window.confirm("Record an uncertain dispatch? This does not stop the worker. It blocks further result reporting and never allows a retry."))return;
     await post(path+"/mark-unresolved",{reason:"worker_unreachable",acknowledge_no_retry:true});await loadRun();
   }));
 }
 if(plan.state==="unresolved"){
   target.append(el("p","Inspect the checkpoint and external action outcome in the application. Close the case only after confirming the original worker has stopped. Manual closure is not automated verification and never permits retry.","muted"));
   const form=el("form"), fields=el("div","","fields");
   const field=(parent,label,input)=>{const wrapper=el("label",label);wrapper.append(input);parent.append(wrapper);return input;};
   const choices=(items)=>{const s=el("select");for(const [value,label] of items)s.append(new Option(label,value));return s;};
   const input=()=>{const i=el("input");i.maxLength=96;i.pattern="[A-Za-z0-9_.:\\-]{1,96}";i.autocomplete="off";return i;};
   const outcome=field(fields,"Manual outcome",choices([["unknown","Unknown"],["confirmed_completed","Confirmed completed"],["confirmed_not_applied","Confirmed not applied"]]));
   const effects=field(fields,"External effects",choices([["unknown","Unknown"],["not_applicable","Not applicable (read-only)"],["not_applied","Not applied"],["applied","Applied"]]));
   const ref=field(fields,"Evidence reference (opaque ID)",input());ref.required=true;
   const thread=field(fields,"Observed thread",input()),build=field(fields,"Observed build",input()),checkpoint=field(fields,"Observed checkpoint",input());
   const terminal=field(fields,"Observed checkpoint terminal?",choices([["","Not observed"],["true","Yes"],["false","No"]]));
   form.append(fields);
   const agree=el("input");agree.type="checkbox";agree.required=true;
   const agreement=el("label");agreement.append(agree,document.createTextNode(" I confirmed the original worker is stopped."));form.append(agreement);
   const submit=el("button","Record manual resolution");form.append(submit);
   form.onsubmit=e=>{e.preventDefault();guard(async()=>{
     const observed=[thread.value,build.value,checkpoint.value,terminal.value];
     if((outcome.value!=="unknown"||observed.some(Boolean))&&!observed.every(Boolean))throw new Error("Enter all observed checkpoint fields, or select Unknown and leave them blank.");
     if(!window.confirm("Permanently close this case as an operator attestation? No retry will be enabled."))return;
     await post(path+"/reconcile",{outcome:outcome.value,worker_stopped:agree.checked,effect_status:effects.value,evidence_ref:ref.value,
       observation:observed.every(Boolean)?{thread:observed[0],build:observed[1],checkpoint:observed[2],terminal:observed[3]==="true"}:null});await loadRun();
   });};
   target.append(form);
 }
 if(plan.state==="reconciled")target.append(el("p","Manually closed — not automated verification. This recovery cannot be retried.","muted"));
 for(const entry of plan.reconciliation||[]){
   const record=entry.record;
   target.append(el("p",entry.action==="mark_unresolved"?"Operator uncertainty: "+record.reason:
     "Operator outcome: "+record.outcome+" | Checkpoint: "+record.checkpoint_comparison+" | Evidence: "+record.evidence_ref,"muted"));
 }
}
async function projects(){
 const rows=await api("/api/projects");
 $("projects").replaceChildren(new Option("Select a project",""),...rows.map(r=>new Option(r.name,r.id)));
 if(rows.some(r=>r.id===project))$("projects").value=project;
 else if(rows.length){project=rows[0].id;$("projects").value=project;}
 else project="";
 await selectProject();
}
async function selectProject(){
 const seq=++epoch;
 execution="";cursor=null;$("detail").hidden=true;$("empty").hidden=false;$("runs").replaceChildren();
 $("tokenOutput").replaceChildren();$("workerOutput").replaceChildren();$("more").hidden=true;$("issueToken").disabled=!project;$("manageTokens").disabled=!project;
 if(!project){$("empty").replaceChildren(el("h2","Create your first project"),el("p","Create a project and issue an ingestion token to connect an agent.","muted"));return;}
 $("empty").replaceChildren(el("h2","Select an execution"),el("p","Agent runs appear here after the SDK sends events.","muted"));
 const result=await api("/api/executions"+scope());
 if(seq!==epoch)return;
 showRuns(result);
 if(!result.items.length)$("empty").replaceChildren(el("h2","Connect your agent"),el("p","Create an ingestion token, configure your application and run recoverai doctor. Your first trace will appear here after refresh.","muted"));
}
function showRuns(result){
 cursor=result.next_cursor;$("more").hidden=!cursor;
 for(const id of result.items){const item=el("li");const b=button(id,()=>choose(id));b.dataset.id=id;item.append(b);$("runs").append(item);}
}
async function choose(id){
 $("workerOutput").replaceChildren();execution=id;await loadRun();
}
function aiControls(target,providers,base,suffix,seq){
 const labels={google:"Google Gemini",openai:"OpenAI",anthropic:"Anthropic Claude"};
 const panel=el("div","","aiPanel");
 panel.append(el("h3","AI-assisted diagnosis"));
 if(!providers.length){
   panel.append(el("p","Optional: configure a provider API key on your RecoverAI server.","muted"));
   target.append(panel);return;
 }
 const field=el("label","Provider"), select=el("select");
 select.id="aiProvider";field.htmlFor=select.id;
 select.append(...providers.map(p=>new Option(labels[p.provider]+" — "+p.model,p.provider)));
 panel.append(field,select);
 const output=el("div");output.setAttribute("aria-live","polite");
 const run=button("Run AI diagnosis",async()=>{
   if(!window.confirm("Send only redacted failure categories and evidence aliases to "+labels[select.value]+"? API charges may apply. Raw trace data and keys are not sent to the provider."))return;
   run.disabled=true;select.disabled=true;
   output.replaceChildren(el("p","Analyzing recorded evidence…","muted"));
   try{
     const result=await post(base+"/diagnose/assist"+suffix,{provider:select.value,consent:true});
     if(seq!==epoch)return;
     const ai=result.assisted;
     output.replaceChildren(el("p",ai.status==="assisted"?"AI-selected investigation priorities (not confirmed causes)":"Local diagnosis remains available: "+ai.reason.replaceAll("_"," "),"muted"));
     for(const item of ai.priorities)output.append(el("strong",item.hypothesis),el("p",item.investigation),el("small","Evidence: "+item.evidence.join(", "),"muted"));
     if(ai.usage)output.append(el("small","Reported tokens: "+(ai.usage.input_tokens??"unknown")+" input / "+(ai.usage.output_tokens??"unknown")+" output","muted"));
   }catch(error){if(seq===epoch)output.replaceChildren(el("p","AI diagnosis unavailable. Local diagnosis is unchanged.","muted"));throw error;}finally{run.disabled=false;select.disabled=false;}
 });
 panel.append(run,output);target.append(panel);
}
async function loadRun(){
 if(!execution)return;
 const seq=++epoch, id=execution, suffix=scope();
 const base="/api/executions/"+enc(id);
 const [data,diagnosis,plans,ai]=await Promise.all([api(base+suffix),post(base+"/diagnose"+suffix),api(base+"/recoveries"+suffix),api("/api/diagnosis/providers").catch(()=>({providers:[]}))]);
 if(seq!==epoch)return;
 $("empty").hidden=true;$("detail").hidden=false;
 $("runTitle").textContent=id;$("runStatus").replaceWith(Object.assign(status(data.graph.status),{id:"runStatus"}));
 $("count").textContent=data.graph.nodes.length;
 $("integrity").textContent=data.graph.complete?"Complete":"Incomplete";
 $("checkpoint").textContent=data.graph.checkpoints.length?"Available":"Unavailable";
 $("issues").textContent=data.graph.issues.join(" · ");
 const lineage=$("lineage");
 lineage.replaceChildren();
 if(data.lineage?.parent){
   lineage.append(button("Original failed run",()=>choose(data.lineage.parent.execution)));
 }
 $("nodes").replaceChildren();
 for(const n of data.graph.nodes){const li=el("li");const line=el("div","","nodeLine");
 line.append(el("strong",n.node_name),status(n.status));li.append(line,el("small",n.attempt_id,"muted"));
 if(n.depends_on.length)li.append(el("p","From "+n.depends_on.join(", "),"muted"));$("nodes").append(li);}
 if(!data.graph.nodes.length)$("nodes").append(el("li","No node attempts recorded","muted"));
 $("events").replaceChildren(...data.events.map(e=>el("pre",JSON.stringify(e,null,2))));
 $("diagnosis").replaceChildren(el("strong",diagnosis.failure_type),el("p",diagnosis.explanation),
 el("small","Confidence: "+diagnosis.confidence+" | Evidence: "+(diagnosis.evidence.join(", ")||"none"),"muted"));
 for(const uncertainty of diagnosis.uncertainties) $("diagnosis").append(el("p",uncertainty,"muted"));
 for(const action of diagnosis.recommendations){const item=el("div");item.append(el("strong",action.action.replaceAll("_"," ")),el("p",action.rationale),...action.preconditions.map(x=>el("small",x,"muted")),...action.potential_side_effects.map(x=>el("p",x,"muted")));$("diagnosis").append(item);}
 aiControls($("diagnosis"),ai.providers,base,suffix,seq);
 const observationOnly=data.events[0]?.framework!=="langgraph";
 $("register").hidden=!diagnosis.native_review_candidate||observationOnly||plans.length>0||!data.graph.complete||data.graph.status!=="failed"||!data.graph.checkpoints.length;
 const cp=data.graph.checkpoints.at(-1);
 if(cp){$("thread").value=cp.thread_ref;$("build").value=data.events[0].workflow_version;}
 $("recovery").replaceChildren();
 if(!plans.length)$("recovery").append(el("p",observationOnly?"Observation-only integration. Native recovery is not supported.":"No recovery proposal. Native checkpoint validation is required.","muted"));
 else{
   const plan=await api("/api/recoveries/"+enc(plans[0].id));
   if(seq!==epoch)return;
   $("recovery").append(status(plan.state));
   const dl=el("dl","","evidence");
   for(const [label,value] of Object.entries({"Thread":plan.thread,"Build":plan.build,
     "Checkpoint":plan.evidence?.checkpoint||"Awaiting worker","Pending":plan.evidence?.pending?.join(", ")||"—",
     "Effects":plan.evidence?.effects?.join(", ")||"—"})){dl.append(el("dt",label),el("dd",value));}
   $("recovery").append(dl);
   if(plan.state==="review"&&plan.expires_at*1000>Date.now()){
     const actions=el("div","","actions");
     actions.append(button("Approve recovery",async()=>{
       if(!window.confirm("Approve exactly this read-only recovery plan? The registered worker may then resume."))return;
       await post("/api/recoveries/"+enc(plan.id)+"/approve");await loadRun();
     },true),button("Reject",async()=>{await post("/api/recoveries/"+enc(plan.id)+"/reject");await loadRun();}));
     $("recovery").append(actions);
   }else if(plan.state==="approved"){
     $("recovery").append(el("p","Approved. Waiting for the registered worker to validate and claim.","muted"),
       button("Reject before dispatch",async()=>{await post("/api/recoveries/"+enc(plan.id)+"/reject");await loadRun();}));
   }
   reconciliationControls(plan,$("recovery"));
   if(plan.child_execution){
     const trace=plan.child_trace;
     $("recovery").append(el("p",trace?"Child trace: "+trace.status+(trace.complete?" · complete":" · incomplete"):"Child trace not received. Worker verification is shown separately.","muted"));
     if(trace)$("recovery").append(button("Inspect recovered execution",()=>choose(plan.child_execution)));
   }
   $("recovery").append(el("h3","Audit history"));
   for(const entry of plan.audit)$("recovery").append(el("p",new Date(entry.at_ms).toLocaleString()+" · "+entry.state,"muted"));
 }
 document.querySelectorAll("#runs button").forEach(b=>b.classList.toggle("selected",b.dataset.id===id));
}
$("loginForm").onsubmit=async e=>{e.preventDefault();owner=$("key").value.trim();$("key").value="";
 try{await projects();$("login").hidden=true;$("workspace").hidden=false;$("logout").hidden=false;$("loginError").textContent="";}
 catch(err){owner="";$("loginError").textContent=err.message;}};
$("logout").onclick=()=>location.reload();
$("projects").onchange=()=>guard(async()=>{project=$("projects").value;await selectProject();});
$("createProject").onsubmit=e=>{e.preventDefault();guard(async()=>{const row=await post("/api/projects",{name:$("projectName").value,framework:$("projectFramework").value});project=row.id;$("projectName").value="";await projects();});};
$("issueToken").onclick=()=>guard(async()=>{const p=project;const row=await post("/api/projects/"+enc(p)+"/tokens");
 if(p===project)displayConnection($("tokenOutput"),p,row);});
$("manageTokens").onclick=()=>guard(manageTokens);
$("more").onclick=()=>guard(async()=>{if(!cursor)return;const p=project,result=await api("/api/executions"+scope()+"&cursor="+enc(cursor));if(p===project)showRuns(result);});
$("refresh").onclick=()=>guard(async()=>{const id=execution;await projects();if(id&&project)await choose(id);});
$("register").onsubmit=e=>{e.preventDefault();guard(async()=>{const id=execution,p=project;
 const row=await post("/api/executions/"+enc(id)+"/recovery-proposals"+scope(),{thread:$("thread").value,build:$("build").value});
 if(id===execution&&p===project){displaySecret($("workerOutput"),"Recovery ID "+row.id+" — copy worker token now",row.worker_token);await loadRun();}
 });};
