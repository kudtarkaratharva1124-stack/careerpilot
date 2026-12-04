"use client";
import { useEffect, useMemo, useState } from "react";
import { API, api } from "../lib/api";

type Profile = {full_name:string;email:string;phone:string;location:string;headline:string;summary:string;skills:string[];experience:{text:string}[];education:{text:string}[];projects:{text:string}[];certifications:string[]};
type AppRow = {id:number;company:string;role:string;location:string;status:string;match_score:number;resume_filename:string;created_at:string};
type Match = {score:number;matched_skills:string[];missing_skills:string[];note:string};
const empty:Profile={full_name:"",email:"",phone:"",location:"",headline:"",summary:"",skills:[],experience:[],education:[],projects:[],certifications:[]};
const sections = ["Overview","Resume Vault","Job Matcher","Applications","Profile"];
const statuses = ["Saved","Ready to apply","Applied","Assessment","Interview","Offer","Rejected"];

export default function Home() {
  const [section,setSection]=useState("Overview");
  const [profile,setProfile]=useState<Profile>(empty);
  const [apps,setApps]=useState<AppRow[]>([]);
  const [sources,setSources]=useState<{id:number;filename:string;uploaded_at:string}[]>([]);
  const [files,setFiles]=useState<FileList|null>(null);
  const [jd,setJd]=useState("");
  const [company,setCompany]=useState("");
  const [role,setRole]=useState("");
  const [location,setLocation]=useState("");
  const [jobUrl,setJobUrl]=useState("");
  const [match,setMatch]=useState<Match|null>(null);
  const [generated,setGenerated]=useState<{filename:string;download_url:string;match:Match}|null>(null);
  const [busy,setBusy]=useState(false);
  const [message,setMessage]=useState("");
  const [error,setError]=useState("");
  const [mobileNav,setMobileNav]=useState(false);

  async function refresh(){
    try {
      const [p,a,s]=await Promise.all([api<Profile>("/api/profile"),api<AppRow[]>("/api/applications"),api<typeof sources>("/api/resumes")]);
      setProfile(p);setApps(a);setSources(s);
    } catch(e){setError(e instanceof Error?e.message:"Could not connect to API.");}
  }
  useEffect(()=>{refresh();},[]);
  const initials=(profile.full_name||"CP").split(" ").map(x=>x[0]).join("").slice(0,2).toUpperCase();
  const applied=apps.filter(a=>["Applied","Assessment","Interview","Offer"].includes(a.status)).length;
  const interviews=apps.filter(a=>a.status==="Interview").length;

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
    try{const r=await api<Match>("/api/match",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({job_description:jd,role,company})});setMatch(r);}
    catch(e){setError(e instanceof Error?e.message:"Analysis failed.");}finally{setBusy(false);}
  }
  async function generate(){
    setBusy(true);setError("");setMessage("");
    try{
      const r=await api<{filename:string;download_url:string;match:Match}>("/api/resumes/generate",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({job_description:jd,role,company})});
      setGenerated(r);setMatch(r.match);setMessage("Your tailored PDF is ready. Review it before using it.");
    }catch(e){setError(e instanceof Error?e.message:"Resume generation failed.");}finally{setBusy(false);}
  }
  async function saveApplication(){
    if(!company.trim()||!role.trim()){setError("Add a company and role before saving this application.");return;}
    setBusy(true);setError("");
    try{
      await api("/api/applications",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({company,role,location,job_url:jobUrl,job_description:jd,match_score:match?.score||0,status:"Saved",resume_filename:generated?.filename||""})});
      await refresh();setMessage("Application saved to your tracker.");
    }catch(e){setError(e instanceof Error?e.message:"Could not save application.");}finally{setBusy(false);}
  }
  async function updateStatus(id:number,status:string){
    try{await api(`/api/applications/${id}`,{method:"PATCH",headers:{"Content-Type":"application/json"},body:JSON.stringify({status})});await refresh();}
    catch(e){setError(e instanceof Error?e.message:"Could not update status.");}
  }
  function download(url:string){window.open(`${API}${url}`,"_blank","noopener,noreferrer");}

  return <main className="shell">
    <aside className={`sidebar ${mobileNav?"open":""}`}>
      <div className="brand"><div className="brand-mark">C</div><div><strong>CareerPilot</strong><span>Personal career workspace</span></div></div>
      <div className="nav-label">WORKSPACE</div>
      <nav>{sections.map((s,i)=><button key={s} className={`nav-item ${section===s?"active":""}`} onClick={()=>{setSection(s);setMobileNav(false);}}><span className="nav-index">0{i+1}</span>{s}</button>)}</nav>
      <div className="sidebar-bottom"><div className="profile-mini"><div className="avatar">{initials}</div><div><strong>{profile.full_name||"Your profile"}</strong><span>Master career profile</span></div></div><span className="version">CAREERPILOT · MVP</span></div>
    </aside>
    {mobileNav&&<button className="scrim" aria-label="Close navigation" onClick={()=>setMobileNav(false)}/>}
    <section className="main">
      <header className="topbar"><button className="mobile-menu" onClick={()=>setMobileNav(!mobileNav)} aria-label="Toggle navigation">Menu</button><div><span className="eyebrow">CAREER WORKSPACE</span><h1>{section}</h1></div><div className="top-actions"><span className="status-dot"/> Local workspace</div></header>
      <div className="content">
        {error&&<div className="notice error">{error}<button onClick={()=>setError("")}>Dismiss</button></div>}
        {message&&<div className="notice success">{message}<button onClick={()=>setMessage("")}>Dismiss</button></div>}
        {section==="Overview"&&<div className="stack">
          <div className="welcome"><div><span className="eyebrow light">YOUR NEXT OPPORTUNITY STARTS HERE</span><h2>Build your next move<br/>with clarity.</h2><p>One place for your experience, tailored resumes and every application.</p><button className="button primary" onClick={()=>setSection("Resume Vault")}>Add your resumes <span>→</span></button></div><div className="welcome-side"><div className="orbit orbit-one"/><div className="orbit orbit-two"/><div className="orbit-core">CP</div></div></div>
          <div className="stats"><Stat label="Source resumes" value={sources.length}/><Stat label="Applications tracked" value={apps.length}/><Stat label="Active applications" value={applied}/><Stat label="Interviews" value={interviews}/></div>
          <div className="grid-two"><div className="panel"><PanelHead title="Recent applications" action="View all" onClick={()=>setSection("Applications")}/>{apps.length===0?<Empty text="Your applications will appear here once you start tracking opportunities."/>:<div className="rows">{apps.slice(0,5).map(a=><div className="app-row" key={a.id}><div className="company-badge">{(a.company||"?").slice(0,1).toUpperCase()}</div><div className="grow"><strong>{a.role}</strong><span>{a.company} · {a.location||"Location not specified"}</span></div><Status status={a.status}/></div>)}</div>}</div><div className="panel"><PanelHead title="Your workspace" /><div className="check-list"><Check done={sources.length>0} title="Upload source resumes" desc="Bring your existing experience together."/><Check done={profile.skills.length>0} title="Review your master profile" desc="Confirm extracted skills and project details."/><Check done={apps.length>0} title="Track your first application" desc="Keep the job description and resume together."/></div></div></div>
        </div>}
        {section==="Resume Vault"&&<div className="stack">
          <div className="section-intro"><div><h2>Your experience, in one place.</h2><p>Upload every version you have. CareerPilot extracts the content into a single profile you can review and correct.</p></div><span className="pill">PDF · DOCX · 12 MB max/file</span></div>
          <div className="upload-card"><div className="upload-symbol">↑</div><h3>Upload your resumes</h3><p>Select multiple files at once. Original files are retained as source documents.</p><label className="button secondary file-button" htmlFor="resume-files">Choose files</label><input id="resume-files" type="file" accept=".pdf,.docx,application/pdf,application/vnd.openxmlformats-officedocument.wordprocessingml.document" multiple onChange={e=>setFiles(e.target.files)}/>{files&&<div className="selected-files">{Array.from(files).map(f=><span key={f.name}>{f.name}</span>)}</div>}<button className="button primary" disabled={busy||!files?.length} onClick={upload}>{busy?"Processing…":"Upload and extract"}</button><small>Files are processed by your CareerPilot backend. Scanned/image-only PDFs may need OCR support, which is not included yet.</small></div>
          <div className="panel"><PanelHead title="Uploaded source files" action="Edit extracted profile" onClick={()=>setSection("Profile")}/>{sources.length===0?<Empty text="No resumes uploaded yet."/>:<div className="rows">{sources.map(s=><div className="app-row" key={s.id}><div className="file-type">PDF</div><div className="grow"><strong>{s.filename}</strong><span>Uploaded {new Date(s.uploaded_at).toLocaleDateString()}</span></div><span className="pill">Stored</span></div>)}</div>}</div>
        </div>}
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
          <div className="panel form-panel"><div className="form-grid"><Field label="Company" value={company} onChange={setCompany}/><Field label="Role / job title" value={role} onChange={setRole}/><Field label="Location" value={location} onChange={setLocation}/><Field label="Job URL" value={jobUrl} onChange={setJobUrl}/></div><label className="field-label">Job description</label><textarea className="textarea jd-area" rows={11} value={jd} onChange={e=>setJd(e.target.value)} placeholder="Paste the complete job description here…"/><div className="action-row"><button className="button secondary" onClick={analyse} disabled={busy||!jd.trim()}>Analyse match</button><button className="button primary" onClick={generate} disabled={busy||!jd.trim()}>Generate tailored PDF</button></div></div>
          {match&&<div className="panel match-panel"><div className="match-top"><div><span className="eyebrow">PROFILE OVERLAP</span><h2>{match.score}<small>/100</small></h2><p>{match.note}</p></div><div className="match-ring" style={{["--score" as string]:`${match.score}%`}}><span>{match.score}</span></div></div><div className="match-columns"><div><h4>Matched skills</h4><div className="chips">{match.matched_skills.length?match.matched_skills.map(x=><span className="chip good" key={x}>{x}</span>):<span className="muted">No exact skill matches detected.</span>}</div></div><div><h4>Skills to review</h4><div className="chips">{match.missing_skills.length?match.missing_skills.map(x=><span className="chip" key={x}>{x}</span>):<span className="muted">No additional catalogue skills detected.</span>}</div></div></div></div>}
          {generated&&<div className="panel generated"><div><span className="eyebrow">RESUME GENERATED</span><h3>{generated.filename}</h3><p>Review the PDF for accuracy before submitting it.</p></div><button className="button primary" onClick={()=>download(generated.download_url)}>Download PDF ↗</button></div>}
          {match&&<div className="panel save-job"><div><h3>Save this opportunity</h3><p>Keep the job description, match score and generated resume together.</p></div><button className="button secondary" onClick={saveApplication} disabled={busy}>Add to applications</button></div>}
        </div>}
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
