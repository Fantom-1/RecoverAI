"use strict";
const $=id=>document.getElementById(id);
let owner="",project="",execution="",cursor=null,epoch=0,projectEpoch=0;
let projectRows=[],loadedRuns=[],loadingMore=false;
const frameworkNames={"langgraph":"LangGraph","langchain":"LangChain Core","openai-agents":"OpenAI Agents SDK","pydantic-ai":"Pydantic AI","crewai":"CrewAI","python":"Python / custom","opentelemetry":"OpenTelemetry"};
const frameworkName=value=>Object.hasOwn(frameworkNames,value)?frameworkNames[value]:value||"Unknown";
const selectedProject=()=>projectRows.find(r=>r.id===project);
const displayDate=value=>value&&Number.isFinite(Date.parse(value))?new Date(value).toLocaleString():"Not recorded";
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
 const framework=selectedProject()?.framework||"python";
 const examples={
   langgraph:['python -m pip install -c constraints-ci.txt ".[langgraph]"','with RecoverAI() as observer:\n    result = observer.instrument(graph).invoke(input)'],
   langchain:['python -m pip install -c constraints-ci.txt ".[langchain]"','with RecoverAI() as observer:\n    result = observer.run_langchain(chain, input)'],
   "openai-agents":['python -m pip install -c constraints-ci.txt ".[agents]"','with RecoverAI() as observer:\n    result = await observer.run_agents(agent, prompt)'],
   "pydantic-ai":['python -m pip install -c constraints-ci.txt ".[pydantic]"','with RecoverAI() as observer:\n    result = await observer.run_pydantic(agent, prompt)'],
   crewai:['python -m pip install ".[crewai]"','with RecoverAI() as observer:\n    result = observer.run_crewai(crew, inputs={})'],
   python:['python -m pip install .','with RecoverAI() as observer:\n    with observer.observe() as trace:\n        with trace.step("retrieve"):\n            result = retrieve()']
 };
 const example=Object.hasOwn(examples,framework)?examples[framework]:null;
 details.append(el("p","Set these environment values in your application. Use a secret manager or masked prompt for the token.","muted"),
   el("pre","RECOVERAI_URL="+location.origin+"\nRECOVERAI_PROJECT_ID="+p+"\nRECOVERAI_INGESTION_TOKEN=<your ingestion token>"),
   el("p","Check the connection:","muted"),
   el("pre","recoverai doctor"+(example?" --framework "+framework:"")));
 if(framework==="crewai")details.append(el("p","Use a separate CrewAI SDK environment; do not combine with the existing constrained server or other framework profiles. For the local demo set CREWAI_DISABLE_TELEMETRY=true, CREWAI_TRACING_ENABLED=false and OTEL_SDK_DISABLED=true before starting.","muted"));
 if(example)details.append(el("p","From the RecoverAI source checkout, install the integration in your application environment and wrap your existing application:","muted"),
   el("pre",example[0]),el("p","Try a local demo before connecting your own application:","muted"),
   el("pre","recoverai demo --framework "+framework+"\nrecoverai demo --framework "+framework+" --fail"),
   el("pre","from recoverai import RecoverAI\n\n"+example[1]));
 else if(framework==="opentelemetry")details.append(el("p","Configure your OTLP HTTP JSON exporter with the endpoint and headers below. Native recovery is not supported.","muted"),
    el("pre","POST "+location.origin+"/v1/traces\nAuthorization: Bearer <your ingestion token>\nX-RecoverAI-Project: "+p));
 details.open=true;target.append(details);
}
async function manageTokens(){
 const p=project,generation=projectEpoch,base="/api/projects/"+enc(p)+"/tokens",rows=await api(base);
 if(generation!==projectEpoch)return;
 const target=$("tokenOutput");target.replaceChildren(el("h3","Ingestion tokens"));
 if(!rows.length)target.append(el("p","No ingestion tokens","muted"));
 for(const row of rows){
   const details=el("details"),label=el("summary",(row.active?"Active":"Expired")+" · "+row.id.slice(0,8));
   details.append(label,el("p","ID: "+row.id,"muted"),el("p","Expires: "+new Date(row.expires_at*1000).toLocaleDateString(),"muted"));
   details.append(button("Rotate",async()=>{
     if(!window.confirm("Replace this token? The old token stops working for new ingestion requests."))return;
     const replacement=await post(base+"/"+enc(row.id)+"/rotate");
     if(generation===projectEpoch)displayConnection(target,p,replacement);
   }),button("Revoke",async()=>{
     if(!window.confirm("Revoke this ingestion token? Its existing traces are preserved."))return;
     await api(base+"/"+enc(row.id),{method:"DELETE"});if(generation===projectEpoch)await manageTokens();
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
 projectRows=rows;
 $("projects").replaceChildren(new Option("Select a project",""),...rows.map(r=>new Option(r.name,r.id)));
 if(rows.some(r=>r.id===project))$("projects").value=project;
 else if(rows.length){project=rows[0].id;$("projects").value=project;}
 else project="";
 await selectProject();
}
async function selectProject(){
 const seq=++epoch, generation=++projectEpoch;
 execution="";cursor=null;loadedRuns=[];loadingMore=false;
 $("detail").hidden=true;$("empty").hidden=false;$("runs").replaceChildren();
 $("tokenOutput").replaceChildren();$("workerOutput").replaceChildren();$("more").hidden=true;$("more").disabled=false;
 $("issueToken").disabled=!project;$("manageTokens").disabled=!project;
 $("runSearch").value="";$("runFilter").value="";
 $("runSearch").disabled=!project;$("runFilter").disabled=!project;
 const active=selectedProject();
 $("projectTitle").textContent=active?active.name:"Executions";
 $("frameworkInfo").textContent=active?frameworkName(active.framework)+(active.framework==="langgraph"?" | Supported native recovery":" | Observation only"):"Create a project to connect an agent.";
 renderRuns();
 if(!project){$("newProject").open=true;$("empty").replaceChildren(el("h2","Create your first project"),el("p","Create a project and issue an ingestion token to connect an agent.","muted"));return;}
 $("empty").replaceChildren(el("h2","Loading executions"),el("p","Fetching this project's recorded runs.","muted"));
 try{
   const result=await api("/api/executions"+scope()+"&summary=true");
   if(generation!==projectEpoch||seq!==epoch)return;
   showRuns(result);
   $("empty").replaceChildren(el("h2",result.items.length?"Select an execution":"Connect your agent"),
     el("p",result.items.length?"Select a run to inspect its graph, diagnosis and recovery history.":"Create an ingestion token, configure your application and run recoverai doctor. Your first trace will appear here after refresh.","muted"));
 }catch(e){if(generation===projectEpoch){$("empty").replaceChildren(el("h2","Unable to load executions"),el("p","Refresh to try again.","muted"));throw e;}}
}
function showRuns(result){
 cursor=result.next_cursor;$("more").hidden=!cursor;
 const available=new Map(loadedRuns.map(row=>[row.id,row]));
 const summaries=new Map((result.summaries||[]).map(row=>[row.id,row]));
 for(const id of result.items)available.set(id,summaries.get(id)||{id,status:"unknown",framework:null});
 loadedRuns=[...available.values()];renderRuns();
}
function renderRuns(){
 const completed=loadedRuns.filter(r=>r.status==="completed").length;
 const failed=loadedRuns.filter(r=>r.status==="failed").length;
 $("totalRuns").textContent=loadedRuns.length;$("completedRuns").textContent=completed;
 $("failedRuns").textContent=failed;$("otherRuns").textContent=loadedRuns.length-completed-failed;
 $("summaryScope").textContent=cursor?"Loaded page(s) only; more available":"Loaded runs only | reported lifecycle";
 const query=$("runSearch").value.trim().toLowerCase(),filter=$("runFilter").value;
 const rows=loadedRuns.filter(r=>(!filter||r.status===filter)&&(!query||(r.id+" "+frameworkName(r.framework)).toLowerCase().includes(query)));
 $("runs").replaceChildren();
 $("listCount").textContent=rows.length+" of "+loadedRuns.length+" shown";
 $("noMatches").hidden=!project||!loadedRuns.length||rows.length>0;
 for(const row of rows){
   const item=el("li","","run-row"),b=button(row.id,()=>choose(row.id));
   b.dataset.id=row.id;b.classList.toggle("selected",row.id===execution);
   if(row.id===execution)b.setAttribute("aria-current","true");
   const date=el("time",displayDate(row.started_at));
   if(row.started_at)date.dateTime=row.started_at;
   item.append(b,el("span",frameworkName(row.framework),"framework"),status(row.status),date);
   $("runs").append(item);
 }
}
async function choose(id){
 $("workerOutput").replaceChildren();execution=id;
 document.querySelectorAll("#runs button").forEach(b=>{
   const active=b.dataset.id===id;b.classList.toggle("selected",active);
   if(active)b.setAttribute("aria-current","true");else b.removeAttribute("aria-current");
 });
 await loadRun();
}
function evidenceList(target,fields){
 const dl=el("dl","","evidence");
 for(const [label,value] of Object.entries(fields)){dl.append(el("dt",label),el("dd",value==null?"Not recorded":String(value)));}
 target.append(dl);
}
function inspectNode(node,data){
 const target=$("nodeInspector"),ids=new Set(node.events);
 const events=data.events.filter(e=>ids.has(e.event_id));
 const started=events.find(e=>e.kind==="node.started"),terminal=events.find(e=>e.kind==="node.completed"||e.kind==="node.failed"||e.kind==="node.skipped");
 target.replaceChildren(el("h3",node.node_name),status(node.status));
 evidenceList(target,{"Attempt":node.attempt_id,"Node":node.node_id,
   "Started":started?displayDate(started.occurred_at):null,"Ended":terminal?displayDate(terminal.occurred_at):null,
   "Error code":terminal?.error_code,"Error class":terminal?.error_class});
 if(node.depends_on.length){
   target.append(el("h3","Recorded dependencies"));
   const links=el("div","","actions");
   for(const id of node.depends_on){const source=data.graph.nodes.find(n=>n.attempt_id===id);
     links.append(source?button(source.node_name+" / "+id,()=>inspectNode(source,data)):el("span",id+" (missing)","muted"));}
   target.append(links);
 }
 const record=el("details"),label=el("summary","Recorded node events ("+events.length+")");record.append(label);
 record.append(...events.map(e=>el("pre",JSON.stringify(e,null,2))));target.append(record);
 document.querySelectorAll("#nodes button").forEach(b=>{
   const active=b.dataset.attempt===node.attempt_id;b.classList.toggle("selected",active);b.setAttribute("aria-pressed",String(active));
 });
}
function renderGraph(data){
 $("nodes").replaceChildren();$("nodeInspector").replaceChildren(el("h3","Node inspector"),el("p","No attempts available.","muted"));
 for(const node of data.graph.nodes){
   const item=el("li"),b=button("",()=>inspectNode(node,data));b.classList.add(node.status);b.dataset.attempt=node.attempt_id;
   b.setAttribute("aria-pressed","false");const line=el("span","","nodeLine");line.append(el("strong",node.node_name),status(node.status));
   b.append(line,el("small",node.attempt_id,"muted"));
   if(node.depends_on.length)b.append(el("small","From "+node.depends_on.join(", "),"muted"));
   item.append(b);$("nodes").append(item);
 }
 const first=data.graph.nodes.find(n=>n.status==="failed")||data.graph.nodes[0];
 if(first)inspectNode(first,data);else $("nodes").append(el("li","No node attempts recorded","muted"));
 const checkpoint=$("checkpointDetails");checkpoint.replaceChildren();
 for(const cp of data.graph.checkpoints){const row=el("div","","checkpoint-record");
   evidenceList(row,{"Checkpoint reference":cp.checkpoint_ref,"Thread reference":cp.thread_ref,"Evidence event":cp.event_id});checkpoint.append(row);}
 if(!data.graph.checkpoints.length)checkpoint.append(el("p","No checkpoint references recorded.","muted"));
 if(data.graph.checkpoints.length)checkpoint.append(el("p","References are not proof of recoverability; the worker must validate native checkpoint compatibility.","muted"));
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
 $("detail").hidden=true;$("empty").hidden=false;
 $("empty").replaceChildren(el("h2","Loading execution"),el("p","Reading recorded evidence.","muted"));
 let data,diagnosis,plans,ai,plan;
 try{
   [data,diagnosis,plans,ai]=await Promise.all([api(base+suffix),post(base+"/diagnose"+suffix),api(base+"/recoveries"+suffix),api("/api/diagnosis/providers").catch(()=>({providers:[]}))]);
   if(seq!==epoch)return;
   plan=plans.length?await api("/api/recoveries/"+enc(plans[0].id)):null;
 }catch(e){
   if(seq!==epoch)return;
   $("empty").replaceChildren(el("h2","Unable to inspect execution"),el("p","Refresh or select a different run. Recovery controls remain hidden.","muted"));throw e;
 }
 if(seq!==epoch)return;
 $("runTitle").textContent=id;
 $("runMeta").textContent=frameworkName(data.events[0]?.framework)+" | Build "+(data.events[0]?.workflow_version||"Unknown");$("runStatus").replaceWith(Object.assign(status(data.graph.status),{id:"runStatus"}));
 $("count").textContent=data.graph.nodes.length;
 $("integrity").textContent=data.graph.complete?"Complete":"Incomplete";
 $("checkpoint").textContent=data.graph.checkpoints.length?"Recorded":"Not recorded";
 $("issues").textContent=data.graph.issues.join(" · ");
 const lineage=$("lineage");
 lineage.replaceChildren();
 if(data.lineage?.parent){
   lineage.append(button("Original failed run",()=>choose(data.lineage.parent.execution)));
 }
 renderGraph(data);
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
 $("empty").hidden=true;$("detail").hidden=false;
}
$("loginForm").onsubmit=async e=>{e.preventDefault();owner=$("key").value.trim();$("key").value="";
 try{await projects();$("login").hidden=true;$("workspace").hidden=false;$("logout").hidden=false;$("loginError").textContent="";}
 catch(err){owner="";$("loginError").textContent=err.message;}};
$("logout").onclick=()=>location.reload();
$("projects").onchange=()=>guard(async()=>{project=$("projects").value;await selectProject();});
$("createProject").onsubmit=e=>{e.preventDefault();guard(async()=>{const row=await post("/api/projects",{name:$("projectName").value,framework:$("projectFramework").value});project=row.id;$("projectName").value="";$("newProject").open=false;await projects();});};
$("issueToken").onclick=()=>guard(async()=>{const p=project,generation=projectEpoch;const row=await post("/api/projects/"+enc(p)+"/tokens");
 if(generation===projectEpoch)displayConnection($("tokenOutput"),p,row);});
$("manageTokens").onclick=()=>guard(manageTokens);
$("runSearch").oninput=renderRuns;
$("runFilter").onchange=renderRuns;
$("more").onclick=()=>guard(async()=>{
 if(!cursor||loadingMore)return;const generation=projectEpoch;loadingMore=true;$("more").disabled=true;
 try{const result=await api("/api/executions"+scope()+"&summary=true&cursor="+enc(cursor));if(generation===projectEpoch)showRuns(result);}
 finally{if(generation===projectEpoch){loadingMore=false;$("more").disabled=false;}}
});
$("refresh").onclick=()=>guard(async()=>{const id=execution,p=project,query=$("runSearch").value,filter=$("runFilter").value;await projects();if(p===project){$("runSearch").value=query;$("runFilter").value=filter;renderRuns();if(id)await choose(id);}});
$("register").onsubmit=e=>{e.preventDefault();guard(async()=>{const id=execution,p=project;
 const row=await post("/api/executions/"+enc(id)+"/recovery-proposals"+scope(),{thread:$("thread").value,build:$("build").value});
 if(id===execution&&p===project){displaySecret($("workerOutput"),"Recovery ID "+row.id+" — copy worker token now",row.worker_token);await loadRun();}
 });};
