"use strict";
const $ = id => document.getElementById(id);
const agents = [
  { key:"planner", name:"Planner", icon:"◎", short:"Scope & plan", desc:"Creates a task plan and acceptance criteria. In AI mode, the local model proposes the plan.", out:"Deliverable: structured task plan" },
  { key:"developer", name:"Developer", icon:"⌘", short:"Code assembly", desc:"Builds a deterministic starter or generates custom source with a dedicated model call. Review mode preserves originals.", out:"Deliverable: source files and README" },
  { key:"tester", name:"Tester", icon:"✓", short:"Syntax checks", desc:"Parses Python and JSON, identifies tests, and requests model feedback on logic and test coverage. Never executes generated code.", out:"Deliverable: syntax evidence" },
  { key:"security", name:"Security", icon:"◇", short:"Risk inspection", desc:"Combines static heuristics with optional contextual AI review. This is not a full security audit.", out:"Deliverable: heuristic findings" },
  { key:"reviewer", name:"Reviewer", icon:"≡", short:"Review report", desc:"Consolidates evidence and model recommendations after at most one bounded repair pass; human approval remains mandatory.", out:"Deliverable: review summary" }
];
let runs = [], selectedRun = null, selectedFile = null, currentView = "overview", polling = null, busy = false, toastTimer = null;
let user=null, authMode="login", authConfig={}, resetToken=null;
let publishRun=null, publishBusy=false, activeRunData=null;
const labels = {queued:"Queued",running:"Running",awaiting_approval:"Awaiting review",approved:"Approved",rejected:"Rejected",failed:"Failed",completed:"Complete",warning:"Warning",pending:"Pending",passed:"Passed",manual_review:"Manual review",changes_requested:"Review issues",high:"High"};
function el(tag, cls, text){
  const n=document.createElement(tag); if(cls)n.className=cls; if(text!==undefined)n.textContent=text; return n;
}
function button(text, cls, callback){const n=el("button",cls,text);n.type="button";n.addEventListener("click",callback);return n;}
function badge(status){return el("span","badge "+status,labels[status]||status);}
function replace(id,...nodes){$(id).replaceChildren(...nodes);}
function toast(message){$('toast').textContent=message;$('toast').hidden=false;clearTimeout(toastTimer);toastTimer=setTimeout(()=>$('toast').hidden=true,3500);}
async function api(path, opts={}){
  const res=await fetch(path,{...opts,headers:{"Content-Type":"application/json",...(opts.headers||{})}});
  if(!res.ok){let msg="Request failed ("+res.status+")";try{const d=await res.json();msg=typeof d.detail==="string"?d.detail:Array.isArray(d.detail)?d.detail.map(x=>x.msg).join("; "):msg;}catch{}const err=new Error(msg);err.status=res.status;throw err;}
  return res.json();
}
function show(view){
  currentView=view;
  for(const v of ["overview","history","agents","detail","settings"]) $(v+"-view").hidden=v!==view;
  $("page-name").textContent=({overview:"Overview",history:"Run history",agents:"Agent pipeline",detail:"Workspace run",settings:"Account settings"})[view];
  document.querySelectorAll(".nav[data-view]").forEach(b=>b.classList.toggle("active",b.dataset.view===(view==="detail"?"history":view)));
  if(view!=="detail"){selectedRun=null;selectedFile=null;activeRunData=null;if($("publish-dialog").open&&!publishBusy)$("publish-dialog").close();}
  window.scrollTo(0,0);renderLists();if(view==="settings"&&user){$("settings-message").textContent="";renderSettings();}
}
function miniPipeline(target, events=[]){
  const nodes=agents.map(a=>{
    const last=events.filter(e=>e.stage===a.key).at(-1);
    const status=last?.status||"pending";
    const card=el("div","mini-stage"+(last?" "+status:""));
    card.append(el("div","mini-icon",a.icon),el("strong","",a.name),el("small","",last?labels[status]||status:a.short));
    return card;
  });
  replace(target,...nodes);
}
function agentCards(){
  replace("agent-cards",...agents.map(a=>{const n=el("article","agent-card");n.append(el("div","agent-icon",a.icon),el("h2","",a.name),el("p","",a.desc),el("small","",a.out));return n;}));
}
function runTable(items){
  if(!items.length){const empty=el("div","empty");empty.append(el("strong","","No workspaces found"),el("p","","Launch your first run to see the agents in action."),button("＋ New workspace","primary",openDialog));return empty;}
  const scroll=el("div","table-scroll");const table=el("table");const head=el("thead");const row=el("tr");["Workspace","Mode","Status","Created",""].forEach(t=>row.append(el("th","",t)));head.append(row);table.append(head);
  const body=el("tbody");
  for(const r of items){
    const tr=el("tr");const title=el("td");const name=el("div","run-name",r.title);name.append(el("small","",r.provider==="ollama"?"Ollama · "+r.model:"Offline"));title.append(name);
    const status=el("td");status.append(badge(r.status));const action=el("td");action.append(button("Open →","text-button",()=>openRun(r.id)));
    tr.append(title,el("td","",r.mode==="review"?"Code review":r.template.toUpperCase()+" starter"),status,el("td","",new Date(r.created_at).toLocaleDateString(undefined,{month:"short",day:"numeric",year:"numeric"})),action);body.append(tr);
  }
  table.append(body);scroll.append(table);return scroll;
}
function renderLists(){
  $("metric-all").textContent=runs.length;$("nav-count").textContent=runs.length;
  $("metric-running").textContent=runs.filter(r=>["running","queued"].includes(r.status)).length;
  $("metric-review").textContent=runs.filter(r=>r.status==="awaiting_approval").length;
  $("metric-approved").textContent=runs.filter(r=>r.status==="approved").length;
  replace("recent-runs",runTable(runs.slice(0,5)));
  const query=$("search-runs").value.trim().toLowerCase();replace("all-runs",runTable(runs.filter(r=>r.title.toLowerCase().includes(query)||r.status.includes(query))));
}
async function refresh(){
  if(busy||!user)return;busy=true;
  try{
    runs=await api("/api/runs");$("server-dot").classList.remove("offline");$("server-label").textContent="System online";renderLists();
    if(selectedRun && currentView==="detail"){const id=selectedRun;const run=await api("/api/runs/"+id);if(selectedRun===id)renderRun(run);}
  }catch(e){if(e.status===401){showAuth();return;}$("server-label").textContent="Disconnected";$("server-dot").classList.add("offline");}
  finally{busy=false;}
}
async function openRun(id){
  show("detail");selectedRun=id;selectedFile=null;activeRunData=null;$("approval-note").value="";
  $("run-title").textContent="Loading workspace…";$("run-prompt").textContent="";$("run-meta").textContent="";$("run-status").textContent="";
  $("workflow-summary").textContent="Loading…";$("token-usage").textContent="";$("recommendation").textContent="";$("approval-panel").hidden=true;$("export-panel").hidden=true;$("publish-history").hidden=true;$("model-panel").hidden=true;
  replace("file-list");replace("activity");replace("report-content");$("file-name").textContent="Select a file";$("file-code").textContent="Loading…";$("file-count").textContent="";miniPipeline("run-pipeline");
  try{const run=await api("/api/runs/"+id);if(selectedRun===id)renderRun(run);}catch(e){toast(e.message);show("history");}
}
function renderRun(run){
  activeRunData=run;
  const report=run.report||{};
  $("run-title").textContent=run.title;$("run-prompt").textContent=run.prompt;
  $("run-meta").textContent=run.mode==="review"?"CODE REVIEW · "+(run.provider==="ollama"?"OLLAMA":"OFFLINE"):run.template.toUpperCase()+" STARTER · "+(run.provider==="ollama"?"OLLAMA":"OFFLINE TEMPLATE");
  $("run-status").className="badge "+run.status;$("run-status").textContent=labels[run.status]||run.status;
  $("workflow-summary").textContent=report.summary||"Agents are preparing results.";
  $("token-usage").textContent=report.usage?.input_tokens!=null ? "Tokens: "+report.usage.input_tokens+" in / "+(report.usage.output_tokens??"—")+" out" : "";
  miniPipeline("run-pipeline",run.events);
  const names=Object.keys(run.files||{});
  if(!names.includes(selectedFile)) selectedFile=names[0]||null;
  $("file-count").textContent=names.length+" files";
  const list=names.map(name=>button(name,name===selectedFile?"selected":"",()=>{selectedFile=name;renderFiles(run);}));
  replace("file-list",...list);renderFiles(run);
  const events=run.events.slice().reverse().map(e=>{
    const n=el("div","event "+e.status),top=el("div","event-top");const t=el("time","",new Date(e.created_at).toLocaleTimeString([], {hour:"2-digit",minute:"2-digit",second:"2-digit"}));top.append(el("strong","",e.stage+" · "+(labels[e.status]||e.status)),t);n.append(top,el("p","",e.message));return n;
  });replace("activity",...events);
  const rec=report.recommendation||"pending";$("recommendation").textContent=labels[rec]||rec;$("recommendation").className="badge "+rec;
  function block(title,arr,ordered=false){
    const n=el("div","report-block");n.append(el("h3","",title));if(arr.length){const list=el(ordered?"ol":"ul");arr.forEach(v=>list.append(el("li","",v)));n.append(list);}else n.append(el("p","","No results yet."));return n;
  }
  const findings=el("div","report-block full");findings.append(el("h3","","Security findings"));
  if(report.findings?.length){for(const f of report.findings){const n=el("div","finding");n.append(badge(f.severity),el("p","",f.file+":"+f.line+" · "+f.rule),el("p","",f.message));findings.append(n);}}
  else findings.append(el("p","",report.recommendation?"No issues flagged by the limited heuristic scanner.":"Awaiting scanner results."));
  $("model-panel").hidden=run.provider!=="ollama";
  const calls=report.model_calls||[];
  $("model-call-count").textContent=calls.length+" completed model calls";
  const modelReport=[];
  if(calls.length){
    const table=el("table");const head=el("thead");const tr=el("tr");["Role","Input tokens","Output tokens","Elapsed","Tokens/s"].forEach(v=>tr.append(el("th","",v)));head.append(tr);table.append(head);
    const tbody=el("tbody");for(const c of calls){const row=el("tr");[c.stage,c.input_tokens??"—",c.output_tokens??"—",c.seconds!=null?c.seconds+"s":"—",c.tokens_per_second??"—"].forEach(v=>row.append(el("td","",String(v))));tbody.append(row);}table.append(tbody);const scroll=el("div","table-scroll");scroll.append(table);modelReport.push(scroll);
  }else modelReport.push(el("p","model-empty","Waiting for structured model responses."));
  if(report.acceptance_criteria?.length)modelReport.push(block("Acceptance criteria",report.acceptance_criteria));
  for(const [role,out] of Object.entries(report.agent_outputs||{})){
    if(!out)continue;
    const lines=[out.summary||"",...(out.issues||[]).map(v=>"Issue: "+v),...(out.suggestions||[]).map(v=>"Suggestion: "+v),...(out.next_steps||[]).map(v=>"Next: "+v)].filter(Boolean);
    const section=block(role.charAt(0).toUpperCase()+role.slice(1)+" • advisory output",lines);
    if(out.requires_changes)section.prepend(badge("changes_requested"));
    modelReport.push(section);
  }
  if(report.repair?.attempted){
    const repair=report.repair,lines=[repair.accepted?"Repair candidate adopted":(repair.accepted===false?"Original retained":"Repair in progress")];
    if(repair.before)lines.push("Before: "+repair.before.syntax_failed+" syntax failures, "+repair.before.security_flags+" heuristic flags.");
    if(repair.after)lines.push("After: "+repair.after.syntax_failed+" syntax failures, "+repair.after.security_flags+" heuristic flags.");
    if(repair.changed_files)lines.push("Changed files: "+(repair.changed_files.join(", ")||"none"));
    if(repair.summary)lines.push(repair.summary);if(repair.reason)lines.push(repair.reason);
    modelReport.push(block("Bounded repair pass",lines));
  }
  replace("model-report",...modelReport);
  const checks=(report.checks||[]).map(c=>c.file+" — "+(labels[c.status]||c.status)+": "+c.message);
  if(report.test_files)checks.push("Unit test files found: "+(report.test_files.join(", ")||"none")+(report.runtime?.status==="passed"||report.runtime?.status==="failed"?" (see runtime evidence).":" (not executed)."));
  const limitations=block("Review limitations",report.limitations||[]);limitations.classList.add("full");
  const runtime=report.runtime||{},runtimeLines=[runtime.message||"No runtime evidence yet."];
  if(typeof runtime.tests==="number")runtimeLines.push("Tests: "+runtime.tests+" · Failures: "+runtime.failures+" · Errors: "+runtime.errors+" · Skipped: "+runtime.skipped);
  const runtimeBlock=block("Runtime test evidence",runtimeLines);
  if(runtime.log){const log=el("pre","runtime-log",runtime.log);runtimeBlock.append(log);}
  const mandatory=report.mandatory_failures||[];
  const gate=block("Mandatory validation gate",mandatory.length?mandatory:[report.recommendation?"Mandatory static checks satisfied; requested tests must pass.":"Validation in progress."]);
  gate.prepend(badge(mandatory.length?"failed":report.recommendation?"passed":"pending"));
  replace("report-content",block("Execution plan",report.plan||[],true),block("Syntax and test evidence",checks),runtimeBlock,gate,findings,limitations);
  $("approve").disabled=mandatory.length>0;
  $("approval-description").textContent=mandatory.length?"Approval blocked: "+mandatory.join("; ")+". Reject this workspace and generate a corrected version.":"Inspect source and report before deciding. Approval enables ZIP export or explicit GitHub publishing, not execution.";
  $("approval-panel").hidden=run.status!=="awaiting_approval";$("export-panel").hidden=run.status!=="approved";
  $("approved-note").textContent=run.approval_note||"Human approval recorded.";
  $("download-run").href="/api/runs/"+run.id+"/export";
  $("publish-open").disabled=run.status!=="approved"||mandatory.length>0;
  renderPublications(run.publications||[]);
}
function renderPublications(publications){
  $("publish-history").hidden=!publications.length;
  replace("publication-list",...publications.map(p=>{
    const line=el("div","publication-row"),info=el("div");
    info.append(el("strong","",p.repository),el("small","muted",p.branch+" · "+p.commit.slice(0,7)+" · "+p.file_count+" files"),el("small","muted",p.private?"Private repository":"Public repository"));
    const link=el("a","secondary","Open branch ↗");
    // Render only validated GitHub links from the backend metadata.
    if(/^https:\/\/github\.com\/[A-Za-z0-9-]+\/[A-Za-z0-9_.-]+\/tree\/agentforge-[a-f0-9-]{36}$/.test(p.url)){link.href=p.url;link.target="_blank";link.rel="noopener noreferrer";}
    line.append(info,link);return line;
  }));
}
function openPublish(){
  if(!activeRunData||activeRunData.status!=="approved"||publishBusy)return;
  publishRun=activeRunData.id;
  $("publish-form").reset();$("publish-token").value="";$("publish-error").textContent="";
  $("publish-workspace").textContent=activeRunData.title;
  const names=Object.keys(activeRunData.files||{}).sort();
  $("publish-file-summary").textContent=names.length+" source files to publish";
  replace("publish-files",...names.map(name=>el("li","",name)));
  $("publish-dialog").showModal();$("publish-repository").focus();
}
function closePublish(){if(!publishBusy)$("publish-dialog").close();}
$("publish-open").onclick=openPublish;
$("publish-close").onclick=closePublish;
$("publish-cancel").onclick=closePublish;
$("publish-dialog").addEventListener("cancel",e=>{if(publishBusy)e.preventDefault();});
$("publish-dialog").addEventListener("close",()=>{$("publish-form").reset();$("publish-token").value="";publishRun=null;});
$("publish-form").onsubmit=async e=>{
  e.preventDefault();if(!publishRun||publishBusy)return;
  const id=publishRun,repository=$("publish-repository").value.trim(),token=$("publish-token").value.trim();
  const confirmed=$("publish-confirm").checked,allow_public=$("publish-public").checked;
  $("publish-token").value="";
  if(!confirmed)return;
  publishBusy=true;$("publish-submit").disabled=true;$("publish-cancel").disabled=true;$("publish-close").disabled=true;$("publish-error").textContent="";
  $("publish-submit").textContent="Publishing…";
  try{
    const result=await api("/api/runs/"+id+"/publish",{method:"POST",headers:{"X-AgentForge-GitHub-Token":token},body:JSON.stringify({repository,confirmed,allow_public})});
    $("publish-dialog").close();
    toast("GitHub branch created. Review it before merging.");
    if(selectedRun===id){const run=await api("/api/runs/"+id);if(selectedRun===id)renderRun(run);$("publish-history").scrollIntoView({behavior:"smooth",block:"nearest"});}
  }catch(err){if($("publish-dialog").open)$("publish-error").textContent=err.message+" Re-enter the token to retry.";else toast(err.message);}
  finally{publishBusy=false;$("publish-submit").disabled=false;$("publish-cancel").disabled=false;$("publish-close").disabled=false;$("publish-submit").textContent="Create GitHub branch →";}
};
function renderFiles(run){
  $("file-name").textContent=selectedFile||"Select a file";
  const source=selectedFile?run.files[selectedFile]:"No source loaded.";if($("file-code").textContent!==source)$("file-code").textContent=source;
  $("copy-code").disabled=!selectedFile;
  Array.from($("file-list").children).forEach(b=>b.classList.toggle("selected",b.textContent===selectedFile));
}
function openDialog(){$("new-dialog").showModal();$("form-error").textContent="";$("title").focus();checkSandbox();if($("provider").value==="ollama")refreshModels();}
function closeDialog(){$("new-dialog").close();}
function updateForm(){
  const review=$("mode").value==="review";$("build-fields").hidden=review;$("review-fields").hidden=!review;
  $("model-field").hidden=$("provider").value!=="ollama";
  $("mode-hint").textContent=review?($("provider").value==="ollama"?"AI reviews source excerpts alongside local checks. The original files remain unchanged.":"Only local syntax/heuristic checks are performed. The original files remain unchanged."):$("provider").value==="offline"?"Offline mode creates a generic starter and embeds your requirements in its README. For custom generation, select Ollama.":"Five role-specific model calls generate and inspect custom source. One repair pass may add calls. Allow several minutes.";
}
$("new-form").addEventListener("submit",async e=>{
  e.preventDefault();const b=$("submit-run");b.disabled=true;$("form-error").textContent="";
  try{
    const mode=$("mode").value,files=Object.create(null);
    if(mode==="review"){
      const uploads=Array.from($("source-upload").files);
      if(uploads.length>30)throw new Error("Choose up to 30 files.");
      for(const file of uploads){if(file.size>40000)throw new Error("File too large: "+file.name);if(Object.hasOwn(files,file.name))throw new Error("Duplicate file: "+file.name);files[file.name]=await file.text();}
      if($("source-code").value.trim()){if(Object.hasOwn(files,"pasted.py"))throw new Error("An uploaded file is named pasted.py.");files["pasted.py"]=$("source-code").value;}
    }
    const data={title:$("title").value,prompt:$("prompt").value,mode,template:$("template").value,provider:$("provider").value,model:$("model").value||"qwen2.5-coder:7b",files,run_tests:$("run-tests").checked};
    const result=await api("/api/runs",{method:"POST",body:JSON.stringify(data)});
    closeDialog();$("new-form").reset();updateForm();await openRun(result.id);refresh();toast("Workspace launched");
  }catch(err){$("form-error").textContent=err.message;}finally{b.disabled=false;}
});
async function decide(decision){
  if(!selectedRun)return;
  if(!confirm(decision==="approved"?"Approve this source for export or explicit GitHub publishing? You are responsible for inspecting it before use.":"Reject this workspace? This decision is permanent."))return;
  const id=selectedRun;$("approve").disabled=$("reject").disabled=true;
  try{const result=await api("/api/runs/"+id+"/decision",{method:"POST",body:JSON.stringify({decision,note:$("approval-note").value})});if(selectedRun===id)renderRun(result);$("approval-note").value="";toast("Decision recorded");refresh();}
  catch(e){toast(e.message);}finally{$("reject").disabled=false;if(decision==="approved")$("approve").disabled=false;}
}
$("approve").onclick=()=>decide("approved");$("reject").onclick=()=>decide("rejected");
$("copy-code").onclick=async()=>{try{await navigator.clipboard.writeText($("file-code").textContent);toast("Copied source");}catch{toast("Clipboard unavailable. Select the code and copy manually.");}};
$("new-run").onclick=openDialog;$("close-dialog").onclick=closeDialog;$("cancel-dialog").onclick=closeDialog;
async function refreshModels(){
  $("model-status").textContent="Checking Ollama…";
  try{const data=await api("/api/models");replace("installed-models",...(data.models||[]).map(m=>{const n=el("option");n.value=m.name;return n;}));
    $("model-status").textContent=data.online?(data.models.length+" installed model(s). Choose a local model."):data.message;
  }catch{$("model-status").textContent="Could not check the Ollama server.";}
}
$("refresh-models").onclick=refreshModels;
$("mode").onchange=updateForm;$("provider").onchange=()=>{updateForm();if($("provider").value==="ollama")refreshModels();};$("back").onclick=()=>show("history");$("search-runs").oninput=renderLists;
document.querySelectorAll("[data-view]").forEach(n=>n.onclick=()=>show(n.dataset.view));
function setTheme(theme){document.documentElement.dataset.theme=theme;$("theme-toggle").textContent=theme==="dark"?"☀":"☾";try{localStorage.setItem("agentforge-theme",theme);}catch{}}
$("theme-toggle").onclick=()=>setTheme(document.documentElement.dataset.theme==="dark"?"light":"dark");
try{setTheme(localStorage.getItem("agentforge-theme")==="light"?"light":"dark");}catch{}
async function checkSandbox(){
  $("run-tests").checked=false;$("run-tests").disabled=true;$("sandbox-status").textContent="Checking Docker runner…";
  try{const status=await api("/api/sandbox");$("run-tests").disabled=!status.available;$("sandbox-status").textContent=status.message;}catch{$("sandbox-status").textContent="Docker runner unavailable.";}
}
function setAuthMode(mode){
  authMode=mode;$("auth-error").textContent="";$("auth-info").textContent="";
  const registration=mode==="register",forgot=mode==="forgot",reset=mode==="reset";
  $("auth-heading").textContent=registration?"Create your account":forgot?"Reset your password":reset?"Choose a new password":"Welcome back";
  $("auth-subtitle").textContent=registration?"Create a private local engineering workspace.":forgot?"Enter your account email to receive a one-time link.":reset?"Use a strong password of at least 12 characters.":"Sign in to continue to AgentForge.";
  $("oauth-options").hidden=mode!=="login";
  $("auth-name-field").hidden=!registration;$("auth-name").required=registration;
  $("auth-email-field").hidden=reset;$("auth-email").required=!reset;
  $("auth-password-field").hidden=forgot;$("auth-password").required=!forgot;$("auth-password").minLength=registration||reset?12:1;
  $("auth-password").autocomplete=registration||reset?"new-password":"current-password";
  $("forgot-password").hidden=mode!=="login";
  $("auth-submit").textContent=registration?"Create account →":forgot?"Send reset link":reset?"Change password":"Sign in →";
  $("auth-switch-label").textContent=mode==="login"?"New to AgentForge?":"Already have an account?";
  $("auth-switch").textContent=mode==="login"?"Create an account":"Sign in";
}
function showAuth(){
  user=null;runs=[];selectedRun=null;selectedFile=null;activeRunData=null;
  $("publish-token").value="";if($("publish-dialog").open)$("publish-dialog").close();replace("publication-list");
  $("auth-screen").hidden=false;$("app-shell").hidden=true;
  replace("file-list");replace("activity");replace("report-content");replace("model-report");$("file-code").textContent="";$("run-title").textContent="";$("run-prompt").textContent="";renderLists();
  if($("new-dialog").open)$("new-dialog").close();
  $("auth-password").value="";$("current-password").value="";$("new-password").value="";$("profile-name").value="";$("profile-email").value="";setAuthMode("login");
}
function showAccount(account){
  user=account;$("auth-screen").hidden=true;$("app-shell").hidden=false;
  $("user-name").textContent=account.name;$("user-name").title=account.email+(account.verified?" · verified":" · unverified");$("user-initial").textContent=account.name.slice(0,1).toUpperCase();
  $("verify-email").hidden=account.verified||!authConfig.smtp;
  $("auth-password").value="";show("overview");refresh();
}
async function loadAuthConfig(){
  try{authConfig=await api("/api/auth/config");
    $("google-signin").disabled=!authConfig.google;$("github-signin").disabled=!authConfig.github;
    $("oauth-availability").textContent=authConfig.google&&authConfig.github?"":"Google/GitHub buttons require OAuth client configuration.";
    $("forgot-password").title=authConfig.smtp?"Send a reset email":"Email delivery is not configured.";
  }catch{$("oauth-availability").textContent="Account service unavailable.";}
}
$("auth-switch").onclick=()=>setAuthMode(authMode==="login"?"register":"login");
$("forgot-password").onclick=()=>setAuthMode("forgot");
$("toggle-password").onclick=()=>{const a=$("auth-password");a.type=a.type==="password"?"text":"password";$("toggle-password").textContent=a.type==="password"?"Show":"Hide";};
$("google-signin").onclick=()=>location.assign("/api/auth/oauth/google/start");
$("github-signin").onclick=()=>location.assign("/api/auth/oauth/github/start");
$("auth-form").onsubmit=async e=>{
  e.preventDefault();$("auth-submit").disabled=true;$("auth-error").textContent="";$("auth-info").textContent="";
  try{
    const mode=authMode,data={};if(mode!=="reset")data.email=$("auth-email").value;
    if(mode!=="forgot")data.password=$("auth-password").value;
    if(mode==="register")data.name=$("auth-name").value;
    if(mode==="reset")data.token=resetToken;
    const endpoint={login:"login",register:"register",forgot:"forgot",reset:"reset"}[mode];
    const result=await api("/api/auth/"+endpoint,{method:"POST",body:JSON.stringify(data)});
    if(result.user)showAccount(result.user);
    else{if(mode==="reset"||mode==="register"){setAuthMode("login");resetToken=null;$("auth-password").value="";}$("auth-info").textContent=result.message;}
  }catch(err){$("auth-error").textContent=err.message;}finally{$("auth-submit").disabled=false;}
};
$("logout").onclick=async()=>{try{await api("/api/auth/logout",{method:"POST"});showAuth();}catch(e){toast(e.message);}};
$("verify-email").onclick=async()=>{try{const r=await api("/api/auth/verify/send",{method:"POST"});toast(r.message);}catch(e){toast(e.message);}};
function renderSettings(){
  $("profile-name").value=user.name;$("profile-email").value=user.email;
  $("profile-verified").textContent=user.verified?"Verified email":"Email not verified";
  for(const provider of ["google","github"]){
    const linked=(user.linked_providers||[]).includes(provider);
    $(provider+"-link-status").textContent=linked?"Connected to this workspace":authConfig[provider]?"Not connected":"OAuth configuration required";
    $("link-"+provider).textContent=linked?"Connected":"Connect "+(provider==="google"?"Google":"GitHub");
    $("link-"+provider).disabled=linked||!authConfig[provider];
  }
  $("password-heading").textContent=user.has_password?"Change password":"Add email and password sign-in";
  $("current-password-field").hidden=!user.has_password;$("current-password").required=!!user.has_password;
  $("password-save").disabled=!user.has_password&&!user.verified;
}
function settingsMessage(message,error=false){const n=$("settings-message");n.textContent=message;n.className=error?"error":"auth-info";}
for(const provider of ["google","github"]){
  $("link-"+provider).onclick=async()=>{
    if(!confirm("Connect this "+provider+" identity to your current AgentForge account? Select the provider account with "+user.email+"."))return;
    const b=$("link-"+provider);b.disabled=true;
    try{const result=await api("/api/auth/oauth/"+provider+"/link",{method:"POST"});location.assign(result.authorization_url);}
    catch(e){settingsMessage(e.message,true);b.disabled=false;}
  };
}
$("profile-form").onsubmit=async e=>{
  e.preventDefault();$("profile-save").disabled=true;
  try{const r=await api("/api/auth/profile",{method:"PATCH",body:JSON.stringify({name:$("profile-name").value})});user=r.user;$("user-name").textContent=user.name;$("user-initial").textContent=user.name.slice(0,1).toUpperCase();renderSettings();settingsMessage("Profile saved.");}
  catch(e){settingsMessage(e.message,true);}finally{$("profile-save").disabled=false;}
};
$("password-form").onsubmit=async e=>{
  e.preventDefault();$("password-save").disabled=true;
  try{const r=await api("/api/auth/password",{method:"POST",body:JSON.stringify({password:$("new-password").value,current_password:$("current-password").value})});user=r.user;renderSettings();settingsMessage("Password saved. Your current session was renewed.");}
  catch(e){settingsMessage(e.message,true);}finally{$("current-password").value="";$("new-password").value="";$("password-save").disabled=!user||(!user.has_password&&!user.verified);}
};
const oauthErrors={
  existing_account:"An account already exists with this email. Sign in using your original method, open Account settings, and connect the other provider.",
  email_mismatch:"The provider email does not match your AgentForge email. Select the correct verified account.",
  link_session_expired:"Your linking session expired or changed. Sign out, sign in again and retry from Account settings.",
  identity_in_use:"That provider identity already belongs to another AgentForge account.",
  provider_already_linked:"This provider is already connected.",
  cancelled:"Authorization was cancelled. You can try again.",
  oauth:"OAuth failed. Check your client configuration, callback URL and verified provider email."
};
async function boot(){
  await loadAuthConfig();
  const params=new URLSearchParams(location.hash.slice(1));
  if(params.has("reset")){resetToken=params.get("reset");history.replaceState(null,"",location.pathname);showAuth();setAuthMode("reset");return;}
  if(params.has("verify")){const token=params.get("verify");history.replaceState(null,"",location.pathname);try{const r=await api("/api/auth/verify",{method:"POST",body:JSON.stringify({token})});$("auth-info").textContent=r.message;}catch(e){$("auth-error").textContent=e.message;}}
  const query=new URLSearchParams(location.search),error=query.get("auth_error"),linked=query.get("linked");
  const message=error?(oauthErrors[error]||oauthErrors.oauth):"";
  if(error||linked||query.has("settings"))history.replaceState(null,"",location.pathname);
  try{
    const account=await api("/api/auth/me");showAccount(account.user);
    if(linked||query.has("settings")||error){show("settings");settingsMessage(error?message:"Account connected successfully.",!!error);}
  }catch(e){if(error)$("auth-error").textContent=message;else if(e.status!==401)$("auth-error").textContent=e.message;}
}
miniPipeline("mini-pipeline");agentCards();renderLists();updateForm();boot();polling=setInterval(refresh,2200);
