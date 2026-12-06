"use client";

import { useEffect, useState } from "react";
import { api } from "../lib/api";

const base = "/api/automation";
const json = (method: string, value?: unknown): RequestInit => (
  value === undefined ? {method} : {method, headers: {"Content-Type": "application/json"}, body: JSON.stringify(value)}
);
type Application = {id:number; role:string; company:string};
type Connection = {name:string; picture:string|null; scopes:string[]; expires_at:string; expired:boolean; last_sync_at:string|null};
type Integrations = Record<"linkedin"|"google", {configured:boolean; connection:Connection|null}>;
type Task = {key:string;task:string;status:string;last_run:string;next_run:string;last_success:string|null};
type Health = {database:string;r2_configured:boolean;linkedin_configured:boolean;gmail_configured:boolean;ai_configured:boolean;global_pause:boolean;can_control:boolean;operator_pause:boolean;tasks:Task[];history:Task[]};
type Post = {key:string;text:string;state:string;due_at?:string;published_at?:string;urn?:string};
type Contact = {key:string;name:string;profile_url:string;company:string;role:string;notes:string;remind_at:string|null;recommendation?:string};
type Outreach = {key:string;contact_name:string;message:string;sent_at:string|null};
type Event = {key:string;subject:string;sender:string;date:string;source:string;gmail_url:string;suggested_status:string|null;application_id:number|null;requires_review:boolean;interview_time?:string;assessment_deadline?:string;company?:string;role?:string;application_status?:string;job_url?:string;resume_url?:string;resume_filename?:string};
type Notice = {id:number;title:string;body:string;read:boolean;application_id:number|null;created_at:string};
type Job = {key:string;url:string;source:string;role:string;company:string;location:string;description:string;incomplete:boolean};
type Match = {score:number;matched_skills:string[];missing_skills:string[];eligibility:{status:string;note:string};selected_resume_id:number|null;eligible_for_preparation:boolean;relevant_projects:string[];ai_priority?:string;ai_required_skills?:string[]};
type Resumes = {sources:{id:number;filename:string;category:string;uploaded_at:string;extracted:{skills:string[];experience:{text:string}[];education:{text:string}[];projects:{text:string}[];certifications:string[]}}[];
  versions:{id:number;filename:string;source_resume_id:number|null;created_at:string;download_url:string}[]};
type Settings = Record<string, boolean|number|string|string[]>;

function useResource<T>(path:string) {
  const [data,setData]=useState<T|null>(null);
  const [error,setError]=useState("");
  const [busy,setBusy]=useState(false);
  useEffect(()=>{
    let mounted=true;
    api<T>(path).then(value=>{if(mounted)setData(value);}).catch((e:Error)=>{if(mounted)setError(e.message);});
    return ()=>{mounted=false;};
  },[path]);
  async function action(work:()=>Promise<unknown>, refresh=true) {
    setBusy(true);setError("");
    try {await work();if(refresh)setData(await api<T>(path));}
    catch(e){setError(e instanceof Error?e.message:"The request could not be completed.");}
    finally {setBusy(false);}
  }
  return {data,setData,error,busy,action};
}

function Feedback({error}:{error:string}) {
  return error ? <p className="notice error" role="alert">{error}</p> : null;
}

export function IntegrationsPanel() {
  const {data,error,busy,action}=useResource<Integrations>("/api/integrations");
  const health=useResource<Health>(base+"/health");
  const [publishing,setPublishing]=useState(false);
  const [outgoing,setOutgoing]=useState(false);
  const [outcome,setOutcome]=useState("");
  useEffect(()=>{
    const timer=window.setTimeout(()=>{
      const params=new URLSearchParams(window.location.search);
      const reference=params.get("reference")||"";
      if(params.get("connection")==="failed") {
        const suffix=/^[a-f0-9]{16}$/.test(reference)?` Diagnostic reference: ${reference}.`:"";
        setOutcome("The connection could not be completed. Try reconnecting."+suffix);
      }
    },0);
    return ()=>window.clearTimeout(timer);
  },[]);
  return <div className="stack"><Feedback error={error}/>{outcome&&<p role="status">{outcome}</p>}
    {data&&(["linkedin","google"] as const).map(provider=>{
      const {configured,connection}=data[provider];
      return <section className="panel form-panel" key={provider}><h2>{provider==="linkedin"?"LinkedIn":"Gmail"}</h2>
        <p>{!configured?"Provider configuration required":connection?.expired?"Access token expired. The worker can refresh it if the provider issued a refresh token.":connection?"Connected":"Ready to connect"}</p>
        {connection?.picture&&
          // eslint-disable-next-line @next/next/no-img-element
          <img src={connection.picture} alt="" width={48} height={48} referrerPolicy="no-referrer"/>}
        {connection&&<dl><dt>Account</dt><dd>{connection.name}</dd><dt>Granted permissions</dt><dd>{connection.scopes.join(", ")}</dd><dt>Token expires</dt><dd>{new Date(connection.expires_at).toLocaleString()}</dd><dt>Last synchronization</dt><dd>{connection.last_sync_at?new Date(connection.last_sync_at).toLocaleString():"Pending"}</dd></dl>}
        {provider==="linkedin"?<label><input type="checkbox" checked={publishing} onChange={e=>setPublishing(e.target.checked)}/> Include LinkedIn publishing permission</label>:
          connection?.scopes.some(scope=>scope.endsWith("gmail.readonly"))&&<label><input type="checkbox" checked={outgoing} onChange={e=>setOutgoing(e.target.checked)}/> Request permission to send my recruitment summary</label>}
        <div className="actions"><button className="button primary" disabled={!configured||busy} onClick={()=>action(async()=>{
          const result=await api<{authorization_url:string}>(`/api/integrations/${provider}/connect`,json("POST",{publishing,outgoing_email:outgoing}));
          window.location.assign(result.authorization_url);
        },false)}>{connection?"Reconnect":`Connect ${provider==="linkedin"?"LinkedIn":"Gmail"}`}</button>
          {connection&&<button className="button secondary" disabled={busy} onClick={()=>action(()=>api(`/api/integrations/${provider}`,json("DELETE")))}>Disconnect</button>}</div>
      </section>;
    })}
    <section className="panel form-panel"><h2>AI and storage</h2><Feedback error={health.error}/>
      {health.data&&<p>AI {health.data.ai_configured?"configured":"unconfigured"} · Database {health.data.database} · R2 {health.data.r2_configured?"configured":"unconfigured"}</p>}
    </section>
  </div>;
}

const fields: [string,string,("toggle"|"number"|"list"|"text")?][]=[
  ["enabled","Enable account automation","toggle"],["discovery_minutes","Discovery interval in minutes","number"],
  ["minimum_score","Minimum match score","number"],["timezone","Timezone"],["roles","Target roles","list"],
  ["locations","Preferred locations","list"],["work_modes","Work modes (remote, hybrid, on-site)","list"],
  ["employment_types","Employment types (internship, full-time, part-time)","list"],["experience","Experience preference"],
  ["salary","Salary preference"],["preferred_companies","Preferred companies","list"],["excluded_companies","Excluded companies","list"],
  ["auto_prepare","Prepare qualifying application drafts","toggle"],["daily_preparations","Daily automated preparation limit","number"],
  ["select_resume","Select best resume automatically","toggle"],["tailor_resume","Tailor generated resume","toggle"],
  ["cover_letter","Prepare a cover letter","toggle"],["prevent_duplicate_applications","Check previously tracked applications","toggle"],
  ["gmail_monitoring","Monitor authorized Gmail account","toggle"],["gmail_lookback","Initial Gmail lookback in days","number"],
  ["gmail_limit","Gmail messages per cycle","number"],["track_status","Allow reviewed email status updates","toggle"],
  ["interview_notifications","Interview, shortlisting and assessment notifications","toggle"],
  ["notifications","Enable in-app automation notifications","toggle"],["daily_notifications","Daily notification limit","number"],
  ["email_summary","Send daily Gmail summary after separate authorization","toggle"],
  ["linkedin_enabled","Enable LinkedIn scheduling","toggle"],["linkedin_frequency_days","Days between LinkedIn drafts","number"],
  ["linkedin_day","Publishing day (0 Monday to 6 Sunday)","number"],["linkedin_hour","Local publishing hour","number"],
  ["linkedin_policy_skills","Limit automated posts to technical-topic templates","toggle"],
  ["linkedin_auto_publish","Allow policy-compliant automatic publishing","toggle"],
  ["external_ai","Opt in to external AI processing","toggle"],["daily_ai_requests","Daily AI request limit","number"],
];

function SettingsForm({settings,onSave,busy}:{settings:Settings;onSave:(settings:Settings)=>void;busy:boolean}) {
  const [draft,setDraft]=useState(settings);
  const [lists,setLists]=useState<Record<string,string>>({});
  return <form className="panel form-panel" onSubmit={e=>{
    e.preventDefault();
    onSave({...draft,...Object.fromEntries(Object.entries(lists).map(([key,value])=>[key,value.split(",").map(item=>item.trim()).filter(Boolean)]))});
  }}><div className="form-grid">{fields.map(([key,label,kind])=><label className="field" key={key}>
    <span>{label}</span>{kind==="toggle"?<input type="checkbox" checked={Boolean(draft[key])} onChange={e=>setDraft({...draft,[key]:e.target.checked})}/>:
      kind==="list"?<input value={lists[key]??(draft[key] as string[]).join(", ")} onChange={e=>setLists({...lists,[key]:e.target.value})}/>:
        <input type={kind==="number"?"number":"text"} value={String(draft[key])} onChange={e=>setDraft({...draft,[key]:kind==="number"?Number(e.target.value):e.target.value})}/>}
  </label>)}</div><button className="button primary" disabled={busy}>Save automation settings</button></form>;
}

export function AutomationPanel() {
  const {data,error,busy,action}=useResource<Settings>(base+"/settings");
  const health=useResource<Health>(base+"/health");
  return <div className="stack"><Feedback error={error||health.error}/>{health.data?.global_pause&&<p role="status">Automation is paused for all accounts by the deployment operator.</p>}
    {health.data?.can_control&&<button className="button secondary" disabled={health.busy} onClick={()=>{
      const paused=!health.data?.operator_pause;
      if(window.confirm(paused?"Pause automation for every account?":"Resume automation for every account?"))
        health.action(()=>api(base+"/global-pause",json("PUT",{paused})));
    }}>{health.data.operator_pause?"Resume global automation":"Pause global automation"}</button>}
    {data&&<SettingsForm settings={data} busy={busy} onSave={value=>action(()=>api(base+"/settings",json("PUT",value)))}/>}
    <section className="panel form-panel"><h2>Execution history</h2>
      <button className="button secondary" onClick={()=>health.action(async()=>{})}>Refresh history</button>
      {health.data?.history.map(item=><p key={item.key}>{item.task} · {item.status} · {new Date(item.last_run).toLocaleString()} · Next check {new Date(item.next_run).toLocaleString()}</p>)}
      {health.data?.tasks.map(item=><p key={item.key}>{item.task} last successful run: {item.last_success?new Date(item.last_success).toLocaleString():"Pending"}</p>)}
    </section></div>;
}

function PostRow({post,action,busy}:{post:Post;action:(work:()=>Promise<unknown>)=>void;busy:boolean}) {
  const [value,setValue]=useState(post.text);
  const [due,setDue]=useState("");
  const path=base+"/posts/"+post.key;
  const editable=["draft","approved","scheduled","rejected"].includes(post.state);
  function change(name:string,when?:string) {action(()=>api(path+"/action",json("POST",{action:name,due_at:when})));}
  return <article className="panel form-panel"><p>{post.state.replaceAll("_"," ")}{post.due_at&&` · ${new Date(post.due_at).toLocaleString()}`}</p>
    <p className="automation-copy">{post.text}</p>
    {post.urn&&<a href={`https://www.linkedin.com/feed/update/${post.urn}/`} target="_blank" rel="noreferrer">View published post</a>}
    {editable&&<><label className="field">Edit post<textarea value={value} maxLength={3000} onChange={e=>setValue(e.target.value)}/></label>
      <div className="actions"><button className="button secondary" disabled={busy} onClick={()=>action(()=>api(path,json("PUT",{text:value})))}>Save edit</button>
        <button className="button secondary" disabled={busy} onClick={()=>action(()=>api(path,json("PUT",{regenerate:true})))}>Regenerate</button>
        <button className="button secondary" disabled={busy||value!==post.text} onClick={()=>change("approve")}>Approve saved text</button>
        <button className="button secondary" disabled={busy} onClick={()=>change("reject")}>Reject</button>
        {post.state==="scheduled"&&<button className="button secondary" disabled={busy} onClick={()=>change("unschedule")}>Unschedule</button>}
      </div>
      {["approved","scheduled"].includes(post.state)&&<div className="actions"><label>Publish at <input type="datetime-local" value={due} onChange={e=>setDue(e.target.value)}/></label>
        <button className="button primary" disabled={busy||!due||value!==post.text} onClick={()=>change("schedule",new Date(due).toISOString())}>Schedule</button>
        <button className="button secondary" disabled={busy||value!==post.text} onClick={()=>change("publish_now")}>Publish now</button></div>}
    </>}
  </article>;
}

export function LinkedInPanel() {
  const posts=useResource<Post[]>(base+"/posts");
  const [text,setText]=useState("");
  const [topic,setTopic]=useState("software development");
  return <div className="stack"><Feedback error={posts.error}/>
    <section className="panel form-panel"><h2>Post drafts and publishing calendar</h2><label className="field">Technical topic<input value={topic} onChange={e=>setTopic(e.target.value)}/></label>
      <label className="field">Write a draft<textarea value={text} onChange={e=>setText(e.target.value)} maxLength={3000}/></label>
      <div className="actions"><button className="button primary" disabled={posts.busy} onClick={()=>posts.action(()=>api(base+"/posts",json("POST",{topic})))}>Generate draft</button>
        <button className="button secondary" disabled={posts.busy||!text.trim()} onClick={()=>posts.action(async()=>{await api(base+"/posts",json("POST",{text}));setText("");})}>Save draft</button></div></section>
    {posts.data?.map(post=><PostRow key={post.key+post.text} post={post} action={posts.action} busy={posts.busy}/>)}
    <NetworkingPanel/>
  </div>;
}

function NetworkingPanel() {
  const contacts=useResource<Contact[]>(base+"/contacts");
  const history=useResource<Outreach[]>(base+"/outreach");
  const blank={name:"",profile_url:"",role:"",company:"",notes:"",remind_at:""};
  const [form,setForm]=useState(blank);
  const [editing,setEditing]=useState("");
  const [selected,setSelected]=useState("");
  const [message,setMessage]=useState("");
  const [kind,setKind]=useState("connection");
  const [copied,setCopied]=useState(false);
  return <section className="panel form-panel"><h2>Networking contacts</h2><Feedback error={contacts.error||history.error}/>
    <form className="form-grid" onSubmit={e=>{e.preventDefault();contacts.action(async()=>{
      await api(base+"/contacts"+(editing?"/"+editing:""),json(editing?"PUT":"POST",{...form,remind_at:form.remind_at?new Date(form.remind_at).toISOString():null}));
      setForm(blank);setEditing("");
    });}}>
      {(["name","profile_url","role","company","notes","remind_at"] as const).map(field=><label className="field" key={field}>{({name:"Contact name",profile_url:"LinkedIn profile URL",role:"Role",company:"Company",notes:"Notes",remind_at:"Follow-up reminder"})[field]}
        <input required={field==="name"} type={field==="remind_at"?"datetime-local":"text"} value={form[field]} onChange={e=>setForm({...form,[field]:e.target.value})}/></label>)}
      <button className="button primary" disabled={contacts.busy}>{editing?"Save contact":"Add contact"}</button>
    </form>
    {contacts.data?.map(contact=><div className="app-row" key={contact.key}><strong>{contact.name}</strong><span>{contact.role} {contact.company}{contact.recommendation&&` · ${contact.recommendation}`}</span>
      {contact.profile_url&&<a href={contact.profile_url} target="_blank" rel="noreferrer">LinkedIn profile</a>}
      <button className="button secondary" onClick={()=>{setEditing(contact.key);setForm({...contact,remind_at:contact.remind_at?localInput(contact.remind_at):""});}}>Edit</button>
      <button className="button secondary" disabled={contacts.busy} onClick={()=>contacts.action(()=>api(base+"/contacts/"+contact.key,json("DELETE")))}>Remove</button>
    </div>)}
    <label className="field">Contact for draft<select value={selected} onChange={e=>{setSelected(e.target.value);setMessage("");}}><option value="">Choose contact</option>{contacts.data?.map(contact=><option key={contact.key} value={contact.key}>{contact.name}</option>)}</select></label>
    <label className="field">Message type<select value={kind} onChange={e=>setKind(e.target.value)}><option value="connection">Connection request</option><option value="recruiter">Recruiter outreach</option><option value="follow_up">Follow-up</option></select></label>
    <label className="field">Outreach draft<textarea value={message} onChange={e=>{setMessage(e.target.value);setCopied(false);}}/></label>
    <div className="actions"><button className="button primary" disabled={!selected||history.busy} onClick={()=>history.action(async()=>setMessage((await api<Outreach>(base+"/contacts/"+selected+"/outreach",json("POST",{kind}))).message))}>Generate draft</button>
      <button className="button secondary" disabled={!message} onClick={()=>history.action(async()=>{await navigator.clipboard.writeText(message);setCopied(true);},false)}>{copied?"Copied":"Copy draft"}</button>
      <button className="button secondary" disabled={!selected||!message||history.busy} onClick={()=>history.action(()=>api(base+"/contacts/"+selected+"/outreach",json("POST",{kind,message,mark_sent:true})))}>Record as sent manually</button></div>
    <h3>Outreach history</h3>{history.data?.map(item=><p key={item.key}>{item.contact_name} · {item.sent_at?new Date(item.sent_at).toLocaleString():"Draft"} · {item.message}</p>)}
  </section>;
}

function localInput(value:string) {
  const date=new Date(value);
  return new Date(date.getTime()-date.getTimezoneOffset()*60000).toISOString().slice(0,16);
}

export function PrivateJobsPanel({prepare}:{prepare:(job:Job, match:Match)=>void}) {
  const jobs=useResource<Job[]>(base+"/jobs");
  const empty={url:"",title:"",company:"",location:"",description:""};
  const [form,setForm]=useState(empty);
  const [selected,setSelected]=useState<{key:string;match:Match}|null>(null);
  return <section className="panel form-panel"><h2>LinkedIn alerts and manual import</h2><Feedback error={jobs.error}/>
    <form className="form-grid" onSubmit={e=>{e.preventDefault();jobs.action(async()=>{await api(base+"/jobs",json("POST",form));setForm(empty);});}}>
      {(["url","title","company","location"] as const).map(field=><label className="field" key={field}>{field==="url"?"LinkedIn job URL":field}<input value={form[field]} required={field==="url"} onChange={e=>setForm({...form,[field]:e.target.value})}/></label>)}
      <label className="field">Job description<textarea value={form.description} onChange={e=>setForm({...form,description:e.target.value})}/></label>
      <button className="button primary" disabled={jobs.busy}>Save opportunity</button>
    </form>
    {jobs.data?.map(job=><article className="app-row" key={job.key}><div className="grow"><strong>{job.role||"LinkedIn job alert"}</strong>
      <span>{job.company} {job.location} · {job.incomplete?"Job description missing":"Description available"}</span>
      {selected?.key===job.key&&<MatchDetails result={selected.match}/>}</div>
      <a href={job.url} target="_blank" rel="noreferrer">Original job</a>
      <button className="button secondary" onClick={()=>setForm({url:job.url,title:job.role,company:job.company,location:job.location,description:job.description})}>Edit details</button>
      <button className="button secondary" disabled={jobs.busy} onClick={()=>jobs.action(async()=>setSelected({key:job.key,match:await api<Match>(base+"/jobs/"+job.key+"/match",json("POST"))}),false)}>Match</button>
      {selected?.key===job.key&&selected.match.eligible_for_preparation&&<button className="button primary" onClick={()=>prepare(job,selected.match)}>Prepare application</button>}
    </article>)}
  </section>;
}

export function MatchDetails({result}:{result:Match}) {
  return <div><p>Match {result.score}/100 · {result.eligibility.note}</p><p>Matched: {result.matched_skills.join(", ")||"None"}. Missing: {result.missing_skills.join(", ")||"None identified"}.</p>
    {result.selected_resume_id&&<p>Selected resume version {result.selected_resume_id}</p>}
    {result.relevant_projects.length>0&&<p>Relevant projects: {result.relevant_projects.join("; ")}</p>}
    {result.ai_priority&&<p>AI review focus: {result.ai_priority}{result.ai_required_skills?.length?` · ${result.ai_required_skills.join(", ")}`:""}</p>}
  </div>;
}

export function ResumeVersions() {
  const resumes=useResource<Resumes>(base+"/resumes");
  return <section className="panel form-panel"><h2>Source resumes and version history</h2><Feedback error={resumes.error}/>
    {resumes.data?.sources.map(source=><div key={source.id}><p>{source.filename} · {new Date(source.uploaded_at).toLocaleDateString()}</p>
      <form className="actions" onSubmit={e=>{e.preventDefault();const value=new FormData(e.currentTarget).get("category");resumes.action(()=>api(base+"/resumes/"+source.id,json("PUT",{category:value})));}}>
        <label>Category <input name="category" defaultValue={source.category} maxLength={120}/></label><button className="button secondary" disabled={resumes.busy}>Save category</button>
      </form><details><summary>Extracted information from this file</summary><p>{source.extracted.skills.join(", ")}</p>
        <ul>{[...source.extracted.experience,...source.extracted.education,...source.extracted.projects].map((item,index)=><li key={index}>{item.text}</li>)}</ul>
        <p>{source.extracted.certifications.join(", ")}</p></details></div>)}
    {resumes.data?.versions.map(version=><p key={version.id}><a href={version.download_url}>{version.filename}</a> · Source {version.source_resume_id||"master profile"} · {new Date(version.created_at).toLocaleString()}</p>)}
  </section>;
}

export function NotificationsPanel({applications, refresh}:{applications:Application[];refresh:()=>Promise<void>}) {
  const notices=useResource<Notice[]>("/api/notifications");
  const events=useResource<Event[]>(base+"/events");
  const [selections,setSelections]=useState<Record<string,string>>({});
  const [prep,setPrep]=useState<{questions:string[];relevant_projects:string[];resume_url:string|null;job_url:string}|null>(null);
  return <div className="stack"><Feedback error={notices.error||events.error}/>
    <section className="panel form-panel"><h2>Notification history</h2><p>{notices.data?.filter(item=>!item.read).length??0} unread in recent history</p>
      {notices.data?.map(item=><div className="app-row" key={item.id}><div className="grow"><strong>{item.title}</strong><span>{item.body}</span></div>
        {!item.read&&<button className="button secondary" onClick={()=>notices.action(()=>api(`/api/notifications/${item.id}/read`,json("POST")))}>Mark read</button>}
        {item.application_id&&<button className="button secondary" onClick={()=>notices.action(async()=>setPrep(await api(base+`/applications/${item.application_id}/interview`)),false)}>Interview prep</button>}
      </div>)}
      {prep&&<div><h3>Interview preparation</h3><ul>{prep.questions.map(question=><li key={question}>{question}</li>)}</ul>
        <p>{prep.relevant_projects.join("; ")}</p>{prep.job_url&&<a href={prep.job_url}>Job description</a>} {prep.resume_url&&<a href={prep.resume_url}>Exact resume</a>}</div>}
    </section>
    <section className="panel form-panel"><h2>Recruitment email</h2>{events.data?.map(item=><div className="app-row" key={item.key}><div className="grow"><strong>{item.subject||item.source}</strong><span>{item.sender} · {item.date}</span>
      {item.role&&<span>{item.role} · {item.company} · {item.application_status}</span>}
      {item.interview_time&&<span>Interview time from email: {item.interview_time}</span>}
      {item.assessment_deadline&&<span>Assessment deadline from email: {item.assessment_deadline}</span>}
      {item.job_url&&<a href={item.job_url}>Job listing</a>}
      {item.resume_url&&<a href={item.resume_url}>Resume: {item.resume_filename}</a>}</div>
      <a href={item.gmail_url} target="_blank" rel="noreferrer">Original email</a>
      {item.requires_review&&item.suggested_status&&!["Documents","Follow-up"].includes(item.suggested_status)&&<><select aria-label="Application" value={selections[item.key]??item.application_id??""} onChange={e=>setSelections({...selections,[item.key]:e.target.value})}><option value="">Choose application</option>
        {applications.map(app=><option key={app.id} value={app.id}>{app.role} · {app.company}</option>)}</select>
        <button className="button secondary" disabled={events.busy||!(selections[item.key]??item.application_id)} onClick={()=>events.action(async()=>{
          await api(base+`/events/${item.key}/confirm`,json("POST",{application_id:Number(selections[item.key]??item.application_id)}));await refresh();
        })}>Confirm {item.suggested_status}</button></>}
    </div>)}</section>
  </div>;
}

export function AccountPrivacy({onDelete}:{onDelete:()=>void}) {
  const [password,setPassword]=useState("");
  const [error,setError]=useState("");
  const [busy,setBusy]=useState(false);
  async function action(remove:boolean) {
    setError("");setBusy(true);
    try {
      if(remove) {
        if(!window.confirm("Permanently delete your account and private files?"))return;
        await api(base+"/account",json("DELETE",{password}));onDelete();
      } else {
        const data=await api(base+"/export");
        const url=URL.createObjectURL(new Blob([JSON.stringify(data,null,2)],{type:"application/json"}));
        const link=document.createElement("a");link.href=url;link.download="careerpilot-export.json";link.click();
        setTimeout(()=>URL.revokeObjectURL(url),1000);
      }
    } catch(e){setError(e instanceof Error?e.message:"Account request failed.");}
    finally {setBusy(false);}
  }
  return <section className="panel form-panel"><h2>Account privacy</h2><Feedback error={error}/>
    <button className="button secondary" disabled={busy} onClick={()=>action(false)}>Export account data</button>
    <form onSubmit={e=>{e.preventDefault();action(true);}}><label className="field">Password to confirm deletion<input type="password" required value={password} onChange={e=>setPassword(e.target.value)}/></label>
      <button className="button secondary" disabled={busy||!password}>Delete account</button></form>
  </section>;
}

export function AutomationDashboard() {
  const {data,error}=useResource<{discovered:number;high_match:number;prepared:number;confirmed:number;interviews:number;offers:number;unread:number;tasks:Task[]}>(base+"/dashboard");
  return <section className="panel form-panel"><h2>Automation activity</h2><Feedback error={error}/>{data&&<>
    <p>{data.discovered} discovered · {data.high_match} high match · {data.prepared} drafts · {data.confirmed} confirmed applications · {data.interviews} interviews · {data.offers} offers · {data.unread} unread</p>
    {data.tasks.map(task=><p key={task.key}>{task.task} · {task.status} · {new Date(task.last_run).toLocaleString()}</p>)}</>}</section>;
}
