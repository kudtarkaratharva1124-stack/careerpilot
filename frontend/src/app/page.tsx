"use client";
import { useEffect, useRef, useState } from "react";
import { ResumeWorkspace } from "./resume-workspace";
import { API, api } from "../lib/api";
import { AccountPrivacy, AutomationDashboard, AutomationPanel, IntegrationsPanel, LinkedInPanel, MatchDetails, NotificationsPanel, PrivateJobsPanel, ResumeVersions } from "./automation";

type Profile = {full_name:string;email:string;phone:string;location:string;headline:string;summary:string;skills:string[];experience:{text:string}[];education:{text:string}[];projects:{text:string}[];certifications:string[]};
type AppRow = {id:number;company:string;role:string;location:string;job_url:string;job_description?:string;status:string;match_score:number;resume_filename:string;answers?:Record<string,string>;cover_letter?:string;created_at:string};
type Match = {score:number;matched_skills:string[];missing_skills:string[];note:string};
type JobMatch = Match & {eligibility:{status:string;note:string};selected_resume_id:number|null;eligible_for_preparation:boolean;relevant_projects:string[]};
type Preferences = {notifications:{in_app:boolean;email:boolean};reminders:boolean;job_search:{enabled:boolean;boards:{source:string;board:string}[]}};
type DiscoveryResult = {new_jobs:number;errors:{source:string;error:string}[]};
type ArtifactRow = {id:number;kind:string;filename:string;created_at:string;download_url:string|null};
type Notice = {id:number;kind:string;title:string;body:string;application_id:number|null;read:boolean;created_at:string};
const empty:Profile={full_name:"",email:"",phone:"",location:"",headline:"",summary:"",skills:[],experience:[],education:[],projects:[],certifications:[]};
const sections = ["Overview","Integrations","Job Discovery","Job Matcher","Tailored Resumes","Application Preparation","Pending Approvals","Applications","LinkedIn","Automation","Notifications","Preferences","Profile","Settings"];
const statuses = ["Saved","Draft","Ready to apply","Approved","Applied","Submitted","Shortlisted","Assessment","Interview","Offer","Rejected","Withdrawn"];

export default function Home() {
  const [section,setSection]=useState("Overview");
  const [authenticated,setAuthenticated]=useState<boolean|null>(null);
  const [authEmail,setAuthEmail]=useState(""); const [authPassword,setAuthPassword]=useState(""); const [authMode,setAuthMode]=useState("login");
  const [answerText,setAnswerText]=useState(""); const [coverLetter,setCoverLetter]=useState(""); const [preparedApplicationId,setPreparedApplicationId]=useState<number|null>(null); const [preparedResume,setPreparedResume]=useState<{download_url:string;filename:string}|null>(null); const [approvedIds,setApprovedIds]=useState<number[]>([]); const [notices,setNotices]=useState<Notice[]>([]);
  const [jobs,setJobs]=useState<{id:number;company:string;role:string;location:string;url:string;description:string;source:string}[]>([]);
  const [jobQuery,setJobQuery]=useState("");
  const [jobSource,setJobSource]=useState("");
  const [selectedJob,setSelectedJob]=useState<{id:number;company:string;role:string;location:string;url:string;description:string;source:string;match?:JobMatch}|null>(null);
  const [selectedResumeId,setSelectedResumeId]=useState<number|undefined>(undefined);
  const [board,setBoard]=useState(""); const [boardType,setBoardType]=useState("greenhouse"); const [prefs,setPrefs]=useState<Preferences>({notifications:{in_app:true,email:false},reminders:true,job_search:{enabled:false,boards:[]}});
  const [profile,setProfile]=useState<Profile>(empty);
  const [apps,setApps]=useState<AppRow[]>([]);
  const [sources,setSources]=useState<{id:number;filename:string;uploaded_at:string}[]>([]);
  const [artifacts,setArtifacts]=useState<ArtifactRow[]>([]);
  const [files,setFiles]=useState<FileList|null>(null);
  const [jd,setJd]=useState("");
  const [company,setCompany]=useState("");
  const [role,setRole]=useState("");
  const [location,setLocation]=useState("");
  const [jobUrl,setJobUrl]=useState("");
  const [match,setMatch]=useState<Match|null>(null);
  const [generated,setGenerated]=useState<{filename:string;download_url:string;match:Match}|null>(null);
  const preferenceFlight=useRef(false);
  const [preferenceBusy,setPreferenceBusy]=useState(false);
  const [preferenceEdits,setPreferenceEdits]=useState<Partial<Record<"in_app"|"enabled"|"reminders",boolean>>>({});
  const [busy,setBusy]=useState(false);
  const [message,setMessage]=useState("");
  const [error,setError]=useState("");
  const [mobileNav,setMobileNav]=useState(false);

  async function refresh(){
    try {
      await api("/api/auth/me"); setAuthenticated(true);
      const [p,a,s,j,pr,approvals,files]=await Promise.all([api<Profile>("/api/profile"),api<AppRow[]>("/api/applications"),api<typeof sources>("/api/resumes"),api<typeof jobs>("/api/jobs"),api<Preferences>("/api/preferences"),api<{application_id:number;state:string}[]>("/api/approvals"),api<ArtifactRow[]>("/api/artifacts?kind=resume")]);
      setProfile(p);setApps(a);setSources(s);setJobs(j);setPrefs(pr);setArtifacts(files);setApprovedIds(approvals.filter(x=>x.state==="approved").map(x=>x.application_id));
    } catch(e){if(e instanceof Error && e.message.includes("401")) {setPreferenceEdits({});setAuthenticated(false);} else setError(e instanceof Error?e.message:"Could not connect to API.");}
  }
  // Initial session and workspace load.
  // eslint-disable-next-line react-hooks/set-state-in-effect, react-hooks/exhaustive-deps
  useEffect(()=>{if(new URLSearchParams(window.location.search).get("section")==="Integrations")setSection("Integrations");refresh();},[]);
  async function authenticate(){try{const route=authMode==="register"?"/api/auth/register":"/api/auth/login";await api(route,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({email:authEmail,password:authPassword})});setAuthenticated(true);await refresh();}catch(e){setError(e instanceof Error?e.message:"Authentication failed.");}}
  async function signOut(){await api("/api/auth/logout",{method:"POST"});setPreferenceEdits({});setAuthenticated(false);}
  async function loadJobs(){const j=await api<typeof jobs>("/api/jobs");setJobs(j);}
  async function preferenceAction(work:()=>Promise<void>){
    if(preferenceFlight.current) return;
    preferenceFlight.current=true;setPreferenceBusy(true);setError("");
    try { await work(); }
    catch(e){setError(e instanceof Error?e.message:"Could not update preferences.");}
    finally {preferenceFlight.current=false;setPreferenceBusy(false);}
  }
  async function discover(){
    await preferenceAction(async()=>{
      const prior=prefs.job_search?.boards||[];
      const newBoard=board.trim();
      const changed=!!newBoard&&!prior.some(item=>item.source===boardType&&item.board===newBoard);
      const boards=changed?[...prior,{source:boardType,board:newBoard}]:prior;
      const result=await api<DiscoveryResult>("/api/jobs/discover",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({boards})});
      if(changed){
        await api("/api/preferences",{method:"PUT",headers:{"Content-Type":"application/json"},body:JSON.stringify({job_search:{boards}})});
        setPrefs(current=>({...current,job_search:{...current.job_search,boards}}));
      }
      setMessage(`Found ${result.new_jobs} new jobs. ${result.errors?.length?"Some boards could not be reached.":""}`);
      await loadJobs();
    });
  }
  async function savePrefs(){
    await preferenceAction(async()=>{
      const patch={
        ...(preferenceEdits.in_app===undefined?{}:{notifications:{in_app:preferenceEdits.in_app}}),
        ...(preferenceEdits.enabled===undefined?{}:{job_search:{enabled:preferenceEdits.enabled}}),
        ...(preferenceEdits.reminders===undefined?{}:{reminders:preferenceEdits.reminders}),
      };
      if(!Object.keys(patch).length)return;
      await api("/api/preferences",{method:"PUT",headers:{"Content-Type":"application/json"},body:JSON.stringify(patch)});
      setPreferenceEdits({});
      setMessage("Preferences saved.");
    });
  }
  const initials=(profile.full_name||"CP").split(" ").map(x=>x[0]).join("").slice(0,2).toUpperCase();
  const applied=apps.filter(a=>["Applied","Assessment","Interview","Offer"].includes(a.status)).length;
  const interviews=apps.filter(a=>a.status==="Interview").length;
  const visibleJobs=jobs.filter(job=>(!jobSource||job.source===jobSource)&&
    [job.company,job.role,job.location].some(value=>value.toLowerCase().includes(jobQuery.toLowerCase())));

  async function upload(){
    if(!files?.length){setError("Choose one or more PDF or DOCX files first.");return;}
    setBusy(true);setError("");setMessage("");
    try{
      const form=new FormData();Array.from(files).forEach(f=>form.append("files",f));
      const r=await api<{uploaded:string[];message:string}>("/api/resumes/upload",{method:"POST",body:form});
      setMessage(`${r.uploaded.length} resume file(s) processed. Review the extracted profile before generating a resume.`);
      setFiles(null);const input=document.getElementById("resume-files") as HTMLInputElement|null;if(input)input.value="";
      await refresh();setSection("Profile");
    }catch(e){setError(e instanceof Error?e.message:"Upload failed.");}finally{setBusy(false);}
  }
  async function saveProfile(){
    setBusy(true);setError("");setMessage("");
    try{await api("/api/profile",{method:"PUT",headers:{"Content-Type":"application/json"},body:JSON.stringify(profile)});setMessage("Master profile saved.");}
    catch(e){setError(e instanceof Error?e.message:"Could not save profile.");}finally{setBusy(false);}
  }
  async function analyse(){
    setBusy(true);setError("");setMessage("");setGenerated(null);
    try{const r=await api<Match>("/api/match",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({job_description:jd,role,company,resume_id:selectedResumeId})});setMatch(r);}
    catch(e){setError(e instanceof Error?e.message:"Analysis failed.");}finally{setBusy(false);}
  }
  async function generate(){
    setBusy(true);setError("");setMessage("");
    try{
      const r=await api<{filename:string;download_url:string;match:Match}>("/api/resumes/generate",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({job_description:jd,role,company,resume_id:selectedResumeId})});
      setGenerated(r);setMatch(r.match);setMessage("Your tailored PDF is ready. Review it before using it.");await refresh();
    }catch(e){setError(e instanceof Error?e.message:"Resume generation failed.");}finally{setBusy(false);}
  }
  async function saveApplication(){
    if(!company.trim()||!role.trim()||!jd.trim()){setError("Add a company, role and job description before preparing an application.");return;}
    setBusy(true);setError("");
    try{
      const r=await api<{application:AppRow;cover_letter:string;resume:{download_url:string;filename:string}}>("/api/applications/prepare",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({company,role,location,job_url:jobUrl,job_description:jd,resume_id:selectedResumeId,job_id:selectedJob?.id,answers:answerText.trim()?{additional_information:answerText.trim()}: {}})});
      setCoverLetter(r.cover_letter);setPreparedApplicationId(r.application.id);setPreparedResume(r.resume);await refresh();setMessage("Application draft prepared. Review the resume, cover letter and answers before approval.");setSection("Application Preparation");
    }catch(e){setError(e instanceof Error?e.message:"Could not prepare application.");}finally{setBusy(false);}
  }
  async function reviewDraft(id:number){try{const d=await api<AppRow&{job_description:string;resume:{download_url:string;id:number}|null}>(`/api/applications/${id}`);setPreparedApplicationId(id);setCompany(d.company);setRole(d.role);setLocation(d.location);setJobUrl(d.job_url);setJd(d.job_description);setAnswerText(Object.values(d.answers||{}).join("\n"));setCoverLetter(d.cover_letter||"");setPreparedResume(d.resume?{download_url:d.resume.download_url,filename:d.resume_filename}:null);setSection("Application Preparation");}catch(e){setError(e instanceof Error?e.message:"Could not load draft.");}}
  async function loadNotifications(){setNotices(await api<Notice[]>("/api/notifications"));}
  async function updateStatus(id:number,status:string){
    try{await api(`/api/applications/${id}`,{method:"PATCH",headers:{"Content-Type":"application/json"},body:JSON.stringify({status})});await refresh();}
    catch(e){setError(e instanceof Error?e.message:"Could not update status.");}
  }
  function download(url:string){window.open(`${API}${url}`,"_blank","noopener,noreferrer");}

  if(authenticated===null) return <main className="auth-shell"><div className="auth-card"><b>CareerPilot</b><p>Checking your secure session…</p></div></main>;
  if(authenticated===false) return <main className="auth-shell"><form className="auth-card" onSubmit={e=>{e.preventDefault();authenticate();}}><b>CareerPilot</b><h1>{authMode==="register"?"Create your account":"Welcome back"}</h1><p>Your career profile and documents stay private to your account.</p>{error&&<div className="notice error">{error}</div>}<label>Email<input type="email" required value={authEmail} onChange={e=>setAuthEmail(e.target.value)}/></label><label>Password<input type="password" minLength={authMode==="register"?12:1} required value={authPassword} onChange={e=>setAuthPassword(e.target.value)}/></label><button className="button primary" type="submit">{authMode==="register"?"Create account":"Sign in"}</button><button className="auth-switch" type="button" onClick={()=>setAuthMode(authMode==="register"?"login":"register")}>{authMode==="register"?"Already have an account? Sign in":"New to CareerPilot? Create an account"}</button></form></main>;
  return <main className="shell">
    <aside className={`sidebar ${mobileNav?"open":""}`}>
      <div className="brand"><div className="brand-mark">C</div><div><strong>CareerPilot</strong><span>Personal career workspace</span></div></div>
      <div className="nav-label">WORKSPACE</div>
      <nav>{sections.map((s,i)=><button key={s} className={`nav-item ${section===s?"active":""}`} onClick={()=>{setSection(s);setMobileNav(false);}}><span className="nav-index">0{i+1}</span>{s}</button>)}</nav>
      <div className="sidebar-bottom"><div className="profile-mini"><div className="avatar">{initials}</div><div><strong>{profile.full_name||"Your profile"}</strong><span>Master career profile</span></div></div><span className="version">CAREERPILOT · MVP</span></div>
    </aside>
    {mobileNav&&<button className="scrim" aria-label="Close navigation" onClick={()=>setMobileNav(false)}/>}
    <section className="main">
      <header className="topbar"><button className="mobile-menu" onClick={()=>setMobileNav(!mobileNav)} aria-label="Toggle navigation">Menu</button><div><span className="eyebrow">CAREER WORKSPACE</span><h1>{section}</h1></div><div className="top-actions"><span className="status-dot"/> Private workspace <button className="auth-switch" onClick={signOut}>Sign out</button></div></header>
      <div className="content">
        {error&&<div className="notice error">{error}<button onClick={()=>setError("")}>Dismiss</button></div>}
        {message&&<div className="notice success">{message}<button onClick={()=>setMessage("")}>Dismiss</button></div>}
        {section==="Overview"&&<div className="stack"><AutomationDashboard/>
          <div className="welcome"><div><span className="eyebrow light">YOUR NEXT OPPORTUNITY STARTS HERE</span><h2>Build your next move<br/>with clarity.</h2><p>One place for your experience, tailored resumes and every application.</p><button className="button primary" onClick={()=>setSection("Resume Vault")}>Add your resumes <span>→</span></button></div><div className="welcome-side"><div className="orbit orbit-one"/><div className="orbit orbit-two"/><div className="orbit-core">CP</div></div></div>
          <div className="stats"><Stat label="Source resumes" value={sources.length}/><Stat label="Applications tracked" value={apps.length}/><Stat label="Active applications" value={applied}/><Stat label="Interviews" value={interviews}/></div>
          <div className="grid-two"><div className="panel"><PanelHead title="Recent applications" action="View all" onClick={()=>setSection("Applications")}/>{apps.length===0?<Empty text="Your applications will appear here once you start tracking opportunities."/>:<div className="rows">{apps.slice(0,5).map(a=><div className="app-row" key={a.id}><div className="company-badge">{(a.company||"?").slice(0,1).toUpperCase()}</div><div className="grow"><strong>{a.role}</strong><span>{a.company} · {a.location||"Location not specified"}</span></div><Status status={a.status}/></div>)}</div>}</div><div className="panel"><PanelHead title="Your workspace" /><div className="check-list"><Check done={sources.length>0} title="Upload source resumes" desc="Bring your existing experience together."/><Check done={profile.skills.length>0} title="Review your master profile" desc="Confirm extracted skills and project details."/><Check done={apps.length>0} title="Track your first application" desc="Keep the job description and resume together."/></div></div></div>
        </div>}
        {section==="Resume Vault"&&<div className="stack">
          <div className="section-intro"><div><h2>Your experience, in one place.</h2><p>Upload every version you have. CareerPilot extracts the content into a single profile you can review and correct.</p></div><span className="pill">PDF · DOCX · 12 MB max/file</span></div>
          <div className="upload-card"><div className="upload-symbol">↑</div><h3>Upload your resumes</h3><p>Select multiple files at once. Original files are retained as source documents.</p><label className="button secondary file-button" htmlFor="resume-files">Choose files</label><input id="resume-files" type="file" accept=".pdf,.docx,application/pdf,application/vnd.openxmlformats-officedocument.wordprocessingml.document" multiple onChange={e=>setFiles(e.target.files)}/>{files&&<div className="selected-files">{Array.from(files).map(f=><span key={f.name}>{f.name}</span>)}</div>}<button className="button primary" disabled={busy||!files?.length} onClick={upload}>{busy?"Processing…":"Upload and extract"}</button><small>Files are processed by your CareerPilot backend. Scanned/image-only PDFs may need OCR support, which is not included yet.</small></div>
          <div className="panel"><PanelHead title="Uploaded source files" action="Edit extracted profile" onClick={()=>setSection("Profile")}/>{sources.length===0?<Empty text="No resumes uploaded yet."/>:<div className="rows">{sources.map(s=><div className="app-row" key={s.id}><div className="file-type">PDF</div><div className="grow"><strong>{s.filename}</strong><span>Uploaded {new Date(s.uploaded_at).toLocaleDateString()}</span></div><span className="pill">Stored</span></div>)}</div>}</div>
        </div>}
        {section==="Integrations"&&<div className="stack"><IntegrationsPanel/><div className="section-intro"><div><h2>Approved job sources</h2><p>Connect public Greenhouse, Lever or Ashby job boards. Manage your LinkedIn and Gmail access above.</p></div></div><div className="panel form-panel"><div className="form-grid"><label className="field"><span>Provider</span><select value={boardType} onChange={e=>setBoardType(e.target.value)}><option value="greenhouse">Greenhouse public board</option><option value="lever">Lever public board</option><option value="ashby">Ashby public board</option></select></label><Field label="Board identifier" value={board} onChange={setBoard}/></div><p className="muted">Enter a public board slug such as the company board name. No credentials are needed for public board feeds. Rate limits and network errors are reported without creating fake results.</p><button className="button primary" onClick={discover} disabled={preferenceBusy}>Discover jobs</button></div></div>}
        {section==="Job Discovery"&&<div className="stack"><PrivateJobsPanel prepare={(job,result)=>{setSelectedJob(null);setRole(job.role);setCompany(job.company);setLocation(job.location);setJobUrl(job.url);setJd(job.description);setSelectedResumeId(result.selected_resume_id||undefined);setSection("Application Preparation");}}/><div className="section-intro"><div><h2>Discover opportunities</h2><p>Jobs from public ATS feeds, normalized and deduplicated by source identifier.</p></div><button className="button secondary" onClick={()=>{loadJobs().catch(e=>setError(e.message));}}>Refresh</button></div><div className="panel form-panel"><div className="form-grid"><Field label="Search roles, companies or locations" value={jobQuery} onChange={setJobQuery}/><label className="field">Source<select value={jobSource} onChange={e=>setJobSource(e.target.value)}><option value="">All sources</option>{[...new Set(jobs.map(job=>job.source))].map(source=><option key={source}>{source}</option>)}</select></label></div>
          {selectedJob?.match&&<div><strong>{selectedJob.role} · {selectedJob.company}</strong><MatchDetails result={selectedJob.match}/></div>}</div>
          <div className="panel">{visibleJobs.length===0?<Empty text="No jobs cached. Configure a public board in Integrations and discover."/>:<div className="rows">{visibleJobs.map(j=><div className="app-row" key={j.id}><div className="grow"><strong>{j.role}</strong><span>{j.company} · {j.location} · {j.source}</span></div><button className="button small secondary" onClick={async()=>{try{const details=await api<NonNullable<typeof selectedJob>>(`/api/jobs/${j.id}`);
              const result=await api<JobMatch>(`/api/automation/jobs/${j.id}/match`,{method:"POST"});
              setSelectedJob({...details,match:result});}catch(e){setError(e instanceof Error?e.message:"Could not load job.");}}}>Details & match</button><button className="button small secondary" onClick={()=>{setSelectedResumeId(selectedJob?.id===j.id?selectedJob.match?.selected_resume_id||undefined:undefined);setSelectedJob(j);setCompany(j.company);setRole(j.role);setLocation(j.location);setJobUrl(j.url);setJd(j.description);setSection("Job Matcher");}}>Prepare</button><a href={j.url} target="_blank" rel="noreferrer">Open job ↗</a></div>)}</div>}</div></div>}
        {section==="Tailored Resumes"&&<div className="stack"><ResumeWorkspace initialRole={role} initialDescription={jd}/><ResumeVersions/><div className="section-intro"><div><h2>Tailored resume workspace</h2><p>Generate a role-specific PDF using only your reviewed master profile, then review the result.</p></div><button className="button primary" onClick={()=>setSection("Job Matcher")}>Choose a job</button></div>{generated&&<div className="panel generated"><div><h3>{generated.filename}</h3><p>Check each detail before use.</p></div><button className="button primary" onClick={()=>download(generated.download_url)}>Download PDF</button></div>}<div className="panel"><PanelHead title="Saved tailored resumes"/>{artifacts.length===0?<Empty text="Generated PDFs will be kept here."/>:<div className="rows">{artifacts.map(a=><div className="app-row" key={a.id}><div className="grow"><strong>{a.filename}</strong><span>Generated {new Date(a.created_at).toLocaleDateString()}</span></div>{a.download_url&&<button className="button small secondary" onClick={()=>download(a.download_url!)}>Download</button>}</div>)}</div>}</div></div>}
        {section==="Application Preparation"&&<div className="stack"><div className="section-intro"><div><h2>Prepare an application</h2><p>Start in Job Matcher to create the exact resume and answer set. Approval is required before application handoff.</p></div><button className="button primary" onClick={()=>setSection("Job Matcher")}>Open Job Matcher</button>{!preparedApplicationId&&jd.trim()&&<button className="button secondary" disabled={busy} onClick={saveApplication}>Create application draft</button>}</div><div className="panel"><p>Cover letters and saved answers use profile facts and user-provided answers. Review and edit them before approval.</p>{preparedApplicationId&&<><details><summary>Application handoff checklist</summary><ul><li>Verify eligibility on the employer site.</li><li>Review the exact resume, cover letter and answers below.</li><li>Review work authorization, salary and legal declarations yourself.</li><li>Confirm submission on the employer site before marking the application as applied.</li></ul></details><h3>{role} · {company}</h3><p>{location} · <a href={jobUrl} target="_blank" rel="noreferrer">Official job listing ↗</a></p><details><summary>Review exact job description</summary><pre className="job-description">{jd}</pre></details></>}{preparedResume&&<div className="generated"><div><strong>{preparedResume.filename}</strong><p>Exact PDF attached to this draft.</p></div><button className="button secondary" onClick={()=>download(preparedResume.download_url)}>Review resume PDF</button></div>}{coverLetter&&<><h3>Cover letter draft</h3><textarea className="textarea" rows={10} value={coverLetter} onChange={e=>setCoverLetter(e.target.value)}/><button className="button secondary" onClick={async()=>{if(!preparedApplicationId){setError("Prepare an application draft first.");return;}try{await api(`/api/applications/${preparedApplicationId}/cover-letter`,{method:"PUT",headers:{"Content-Type":"application/json"},body:JSON.stringify({cover_letter:coverLetter})});setApprovedIds(approvedIds.filter(id=>id!==preparedApplicationId));setMessage("Cover letter saved. Any prior approval was invalidated.");}catch(e){setError(e instanceof Error?e.message:"Could not save cover letter.");}}}>Save cover letter</button></>}{apps.filter(a=>a.status==="Draft"||a.status==="Ready to apply").map(a=><div className="app-row" key={a.id}><div className="grow"><strong>{a.role} · {a.company}</strong><span>{a.status}</span></div><button className="button small secondary" onClick={()=>reviewDraft(a.id)}>Review draft</button>{approvedIds.includes(a.id)&&<button className="button secondary" onClick={async()=>{try{const handoff=await api<{application_url:string;message:string}>(`/api/applications/${a.id}/submit`,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({idempotency_key:crypto.randomUUID(),mechanism:"manual"})});if(handoff.application_url)window.open(handoff.application_url,"_blank","noopener,noreferrer");setMessage("Manual handoff recorded. Verify the job, PDF, cover letter and your answers on the employer website. Update tracking after submitting.");await refresh();}catch(e){setError(e instanceof Error?e.message:"Could not create manual handoff.");}}}>Open approved application</button>}{a.status==="Ready to apply"&&<button className="button secondary" onClick={()=>{if(window.confirm("Confirm you submitted this application on the employer site."))updateStatus(a.id,"Applied");}}>Mark as applied</button>}</div>)}</div></div>}
        {section==="Pending Approvals"&&<div className="stack"><div className="section-intro"><div><h2>Pending approvals</h2><p>Review the job, resume and answers before granting approval for manual handoff.</p></div></div><div className="panel">{apps.filter(a=>a.status==="Draft"||a.status==="Ready to apply").map(a=><div className="app-row" key={a.id}><div className="grow"><strong>{a.role} · {a.company}</strong><span>Approval binds to the current application content.</span></div><button className="button secondary" onClick={()=>reviewDraft(a.id)}>Review exact materials</button><button className="button primary" onClick={async()=>{try{if(!window.confirm("Approve the exact resume, cover letter and answers after reviewing them?"))return;await api(`/api/applications/${a.id}/approve`,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({confirm:true})});setApprovedIds([...approvedIds,a.id]);setMessage("Application approved. Review it once more, then use the separate manual handoff action.");}catch(e){setError(e instanceof Error?e.message:"Could not approve.");}}}>Approve application</button></div>)}</div></div>}
        {section==="Preferences"&&<div className="stack"><div className="section-intro"><div><h2>Preferences and notifications</h2><p>Control reminders and scheduled public job discovery.</p></div><button className="button primary" onClick={savePrefs} disabled={preferenceBusy||!Object.keys(preferenceEdits).length}>Save preferences</button></div><div className="panel form-panel"><button className="button secondary" onClick={()=>loadNotifications().catch(e=>setError(e.message))}>Refresh notifications</button><div className="rows">{notices.map(n=><div className="app-row" key={n.id}><div className="grow"><strong>{n.title}</strong><span>{n.body} · {new Date(n.created_at).toLocaleDateString()}</span></div>{!n.read&&<button className="button small secondary" onClick={async()=>{await api(`/api/notifications/${n.id}/read`,{method:"POST"});await loadNotifications();}}>Mark read</button>}</div>)}</div><label className="check-item"><input type="checkbox" checked={!!prefs.notifications?.in_app} disabled={preferenceBusy} onChange={e=>{const checked=e.target.checked;setPrefs(current=>({...current,notifications:{...current.notifications,in_app:checked}}));setPreferenceEdits(current=>({...current,in_app:checked}));}}/> In-app notifications</label><label className="check-item"><input type="checkbox" checked={!!prefs.reminders} disabled={preferenceBusy} onChange={e=>{const checked=e.target.checked;setPrefs(current=>({...current,reminders:checked}));setPreferenceEdits(current=>({...current,reminders:checked}));}}/> Application reminders</label><label className="check-item"><input type="checkbox" checked={!!prefs.job_search?.enabled} disabled={preferenceBusy} onChange={e=>{const checked=e.target.checked;setPrefs(current=>({...current,job_search:{...current.job_search,enabled:checked}}));setPreferenceEdits(current=>({...current,enabled:checked}));}}/> Enable scheduled discovery for configured boards</label><p className="muted">Email notifications require a configured mail provider. No email is sent until one is configured.</p></div></div>}
        {section==="Profile"&&<div className="stack">
          <div className="section-intro"><div><h2>Master career profile</h2><p>This is the source of truth for every tailored resume. Check every extracted detail and remove anything inaccurate.</p></div><button className="button primary" onClick={saveProfile} disabled={busy}>{busy?"Saving…":"Save profile"}</button></div>
          <div className="panel form-panel"><h3>Personal details</h3><div className="form-grid"><Field label="Full name" value={profile.full_name} onChange={v=>setProfile({...profile,full_name:v})}/><Field label="Email" value={profile.email} onChange={v=>setProfile({...profile,email:v})}/><Field label="Phone" value={profile.phone} onChange={v=>setProfile({...profile,phone:v})}/><Field label="Location" value={profile.location} onChange={v=>setProfile({...profile,location:v})}/><Field label="Professional headline" value={profile.headline} onChange={v=>setProfile({...profile,headline:v})} wide/></div><label className="field-label">Professional summary</label><textarea className="textarea" rows={4} value={profile.summary} onChange={e=>setProfile({...profile,summary:e.target.value})} placeholder="A concise, factual summary of your experience and strengths."/>
          <h3>Skills</h3><TagEditor values={profile.skills} onChange={v=>setProfile({...profile,skills:v})} placeholder="Add a skill and press Enter"/>
          <ProfileList title="Experience" values={profile.experience} onChange={v=>setProfile({...profile,experience:v})}/>
          <ProfileList title="Projects" values={profile.projects} onChange={v=>setProfile({...profile,projects:v})}/>
          <ProfileList title="Education" values={profile.education} onChange={v=>setProfile({...profile,education:v})}/>
          <TagEditor title="Certifications" values={profile.certifications} onChange={v=>setProfile({...profile,certifications:v})} placeholder="Add a certification and press Enter"/>
          <div className="form-footer"><span className="muted">Changes are not saved until you select Save profile.</span><button className="button primary" onClick={saveProfile} disabled={busy}>Save master profile</button></div></div>
        </div>}
        {section==="Job Matcher"&&<div className="stack">
          <div className="section-intro"><div><h2>Understand the opportunity.</h2><p>Paste a job description to see how it overlaps with your verified career profile.</p></div></div>
          <div className="panel form-panel"><div className="form-grid"><Field label="Company" value={company} onChange={setCompany}/><Field label="Role / job title" value={role} onChange={setRole}/><Field label="Location" value={location} onChange={setLocation}/><Field label="Job URL" value={jobUrl} onChange={setJobUrl}/><label className="field"><span>Reference resume for this match (optional)</span><select value={selectedResumeId||""} onChange={e=>setSelectedResumeId(e.target.value?Number(e.target.value):undefined)}><option value="">Use verified master profile</option>{sources.map(r=><option key={r.id} value={r.id}>{r.filename}</option>)}</select></label></div><label className="field-label">Job description</label><textarea className="textarea jd-area" rows={11} value={jd} onChange={e=>setJd(e.target.value)} placeholder="Paste the complete job description here…"/><label className="field-label">Application answers or additional information</label><textarea className="textarea" rows={4} value={answerText} onChange={e=>setAnswerText(e.target.value)} placeholder="Draft answers you want associated with this application. These remain user-provided and must be reviewed."/><div className="action-row"><button className="button secondary" onClick={analyse} disabled={busy||!jd.trim()}>Analyse match</button><button className="button primary" onClick={generate} disabled={busy||!jd.trim()}>Generate tailored PDF</button></div></div>
          {match&&<div className="panel match-panel"><div className="match-top"><div><span className="eyebrow">PROFILE OVERLAP</span><h2>{match.score}<small>/100</small></h2><p>{match.note}</p></div><div className="match-ring" style={{["--score" as string]:`${match.score}%`}}><span>{match.score}</span></div></div><div className="match-columns"><div><h4>Matched skills</h4><div className="chips">{match.matched_skills.length?match.matched_skills.map(x=><span className="chip good" key={x}>{x}</span>):<span className="muted">No exact skill matches detected.</span>}</div></div><div><h4>Skills to review</h4><div className="chips">{match.missing_skills.length?match.missing_skills.map(x=><span className="chip" key={x}>{x}</span>):<span className="muted">No additional catalogue skills detected.</span>}</div></div></div></div>}
          {generated&&<div className="panel generated"><div><span className="eyebrow">RESUME GENERATED</span><h3>{generated.filename}</h3><p>Review the PDF for accuracy before submitting it.</p></div><button className="button primary" onClick={()=>download(generated.download_url)}>Download PDF ↗</button></div>}
          {match&&<div className="panel save-job"><div><h3>Save this opportunity</h3><p>Keep the job description, match score and generated resume together.</p></div><button className="button secondary" onClick={saveApplication} disabled={busy}>Add to applications</button></div>}
        </div>}
        {section==="LinkedIn"&&<LinkedInPanel/>}
        {section==="Automation"&&<AutomationPanel/>}
        {section==="Notifications"&&<NotificationsPanel applications={apps} refresh={refresh}/>}
        {section==="Settings"&&<AccountPrivacy onDelete={()=>setAuthenticated(false)}/>}
        {section==="Applications"&&<div className="stack"><div className="section-intro"><div><h2>Your application pipeline.</h2><p>Track every opportunity and retain the resume version associated with it.</p></div><button className="button secondary" onClick={()=>setSection("Job Matcher")}>Add opportunity</button></div><div className="panel">{apps.length===0?<Empty text="No applications yet. Analyse a job description and save it here."/>:<div className="table-wrap"><table><thead><tr><th>ROLE / COMPANY</th><th>MATCH</th><th>STATUS</th><th>RESUME VERSION</th></tr></thead><tbody>{apps.map(a=><tr key={a.id}><td><strong>{a.role}</strong><span className="table-sub">{a.company} · {a.location||"—"}</span></td><td>{a.match_score?`${a.match_score}/100`:"—"}</td><td><select value={a.status} onChange={e=>updateStatus(a.id,e.target.value)}>{statuses.map(s=><option key={s}>{s}</option>)}</select></td><td>{a.resume_filename||"Not generated"}</td></tr>)}</tbody></table></div>}</div></div>}
        <footer className="footer">CareerPilot <span>Personal career workspace · Built for clarity</span></footer>
      </div>
    </section>
  </main>;
}
function Stat({label,value}:{label:string;value:number}){return <div className="stat"><span>{label}</span><strong>{value}</strong></div>}
function PanelHead({title,action,onClick}:{title:string;action?:string;onClick?:()=>void}){return <div className="panel-head"><h3>{title}</h3>{action&&<button onClick={onClick}>{action} →</button>}</div>}
function Empty({text}:{text:string}){return <div className="empty"><span>{text}</span></div>}
function Status({status}:{status:string}){return <span className={`status status-${status.toLowerCase().replaceAll(" ","-")}`}>{status}</span>}
function Check({done,title,desc}:{done:boolean;title:string;desc:string}){return <div className="check-item"><span className={done?"check done":"check"}>{done?"✓":""}</span><div><strong>{title}</strong><span>{desc}</span></div></div>}
function Field({label,value,onChange,wide=false}:{label:string;value:string;onChange:(v:string)=>void;wide?:boolean}){return <label className={`field ${wide?"wide":""}`}><span>{label}</span><input value={value} onChange={e=>onChange(e.target.value)}/></label>}
function TagEditor({title="Skills",values,onChange,placeholder}:{title?:string;values:string[];onChange:(v:string[])=>void;placeholder:string}){const [v,setV]=useState("");return <div className="editor"><label className="field-label">{title}</label><div className="chips">{values.map((x,i)=><button className="chip removable" key={`${x}-${i}`} onClick={()=>onChange(values.filter((_,j)=>j!==i))}>{x}<b>×</b></button>)}</div><input className="inline-add" value={v} placeholder={placeholder} onChange={e=>setV(e.target.value)} onKeyDown={e=>{if(e.key==="Enter"&&v.trim()){e.preventDefault();onChange([...values,v.trim()]);setV("");}}}/></div>}
function ProfileList({title,values,onChange}:{title:string;values:{text:string}[];onChange:(v:{text:string}[])=>void}){const [v,setV]=useState("");return <div className="editor"><label className="field-label">{title}</label>{values.map((x,i)=><div className="list-edit" key={i}><textarea value={x.text} onChange={e=>onChange(values.map((z,j)=>j===i?{text:e.target.value}:z))}/><button onClick={()=>onChange(values.filter((_,j)=>j!==i))}>Remove</button></div>)}<div className="add-row"><input className="inline-add" value={v} placeholder={`Add ${title.toLowerCase()} detail`} onChange={e=>setV(e.target.value)} onKeyDown={e=>{if(e.key==="Enter"&&v.trim()){e.preventDefault();onChange([...values,{text:v.trim()}]);setV("");}}}/><button className="button small secondary" onClick={()=>{if(v.trim()){onChange([...values,{text:v.trim()}]);setV("");}}}>Add</button></div></div>}
