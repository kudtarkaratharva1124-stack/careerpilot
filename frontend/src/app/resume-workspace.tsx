"use client";

import {useEffect,useState} from "react";
import {api} from "../lib/api";

const base="/api/resume-workspace";
const request=(method:string,value?:unknown):RequestInit=>({method,...(value===undefined?{}:{
  headers:{"Content-Type":"application/json"},body:JSON.stringify(value)
})});
type Section="summary"|"skills"|"experience"|"projects"|"education"|"certifications";
type Skill={label:string;source_label?:string;classification:string;verified:boolean;decision:string;confidence:number;
  evidence:{text:string;source:string;project:string;verified:boolean}[]};
type Fact={title:string;organization:string;dates:string;location:string;bullets:string[];technologies:string[];
  grade:string;coursework:string[];sources:string[];conflicts:Record<string,string[]>};
type Candidate={full_name:string;headline:string;summary:string;linkedin:string;github:string;portfolio:string;
  skills:string[];skill_groups:Record<string,string[]>;experience:Fact[];projects:Fact[];education:Fact[];certifications:Fact[]};
type Match={score:number;required_matched:string[];preferred_matched:string[];missing_skills:string[];
  evidence_backed:string[];approved_inferred:string[];selected_experience:string[];selected_projects:string[];note:string};
type Draft={profile:Candidate;order:Section[];match:Match;ai_composed:boolean};
type StoredDraft={key:string;role:string;description:string;draft:Draft};
type Project={title:string;description:string;responsibilities:string[];technologies:string[];repository:string;
  documentation:string;organization:string;dates:string;kind:"projects"|"experience";key?:string};
type Preferences={length:string;template:string;[key:string]:boolean|string};
type Workspace={profile:Candidate;skills:Skill[];preferences:Preferences;projects:Project[];
  conflicts:{key:string;label:string;options:string[]}[];sources:{id:string;name:string}[];drafts:{key:string;role:string}[]};
type Artifact={filename:string;preview_url:string;download_url:string};
const blankProject:Project={title:"",description:"",responsibilities:[],technologies:[],repository:"",
  documentation:"",organization:"",dates:"",kind:"projects"};
const labels:Record<string,string>={summary:"Professional summary",skills:"Technical skills",experience:"Experience",
  projects:"Projects",education:"Education",certifications:"Certifications",headline:"Headline"};

function ResumeEditor({draft,onChange}:{draft:Draft;onChange:(draft:Draft)=>void}) {
  const candidate=draft.profile;
  function text(field:"headline"|"summary",value:string) {onChange({...draft,profile:{...candidate,[field]:value}});}
  function move(index:number,amount:number) {
    const order=[...draft.order];
    [order[index],order[index+amount]]=[order[index+amount],order[index]];
    onChange({...draft,order});
  }
  function editFact(section:"experience"|"projects"|"education"|"certifications",index:number,patch:Partial<Fact>) {
    onChange({...draft,profile:{...candidate,[section]:candidate[section].map((row,i)=>i===index?{...row,...patch}:row)}});
  }
  return <div className="stack"><label className="field">Headline<input value={candidate.headline} onChange={e=>text("headline",e.target.value)}/></label>
    <label className="field">Professional summary<textarea rows={4} value={candidate.summary} onChange={e=>text("summary",e.target.value)}/></label>
    {draft.order.map((section,index)=><details key={section}><summary>{labels[section]}</summary>
      <div className="actions"><button className="button secondary" disabled={index===0} onClick={()=>move(index,-1)}>Move up</button>
        <button className="button secondary" disabled={index===draft.order.length-1} onClick={()=>move(index,1)}>Move down</button></div>
      {section==="skills"&&<SkillGroups candidate={candidate} onChange={profile=>onChange({...draft,profile})}/>}
      {section!=="summary"&&section!=="skills"&&candidate[section].map((fact,i)=><fieldset key={i}>
        <legend>{fact.title||labels[section]}</legend><div className="form-grid">
          {(["title","organization","dates"] as const).map(field=><label className="field" key={field}>{field}<input
            value={fact[field]} onChange={e=>editFact(section,i,{[field]:e.target.value})}/></label>)}
        </div><label className="field">Details, one bullet per line<textarea rows={3} value={fact.bullets.join("\n")}
          onChange={e=>editFact(section,i,{bullets:e.target.value.split("\n")})}/></label>
        <button className="button secondary" onClick={()=>onChange({...draft,profile:{...candidate,[section]:candidate[section].filter((_,n)=>n!==i)}})}>Remove entry from draft</button>
      </fieldset>)}
    </details>)}
  </div>;
}

function SkillGroups({candidate,onChange}:{candidate:Candidate;onChange:(profile:Candidate)=>void}) {
  const [extra,setExtra]=useState("");
  function save(groups:Record<string,string[]>) {
    onChange({...candidate,skill_groups:groups,skills:Object.values(groups).flat()});
  }
  return <div>{Object.entries(candidate.skill_groups).map(([name,group])=><label className="field" key={name}>{name}<input
    value={group.join(",")} onChange={e=>save({...candidate.skill_groups,[name]:e.target.value.split(",")})}/></label>)}
    <label className="field">New skill category<input value={extra} onChange={e=>setExtra(e.target.value)}/></label>
    <button className="button secondary" disabled={!extra.trim()||extra in candidate.skill_groups}
      onClick={()=>{save({...candidate.skill_groups,[extra.trim()]:[]});setExtra("");}}>Add category</button></div>;
}

const preferenceLabels:Record<string,string>={
  evidence_enrichment:"Include relevant evidence-backed skills",confirm_inferred:"Require approval for inferred skills",
  include_cgpa:"Include CGPA",include_certifications:"Include certifications",
  include_soft_skills:"Include soft skills",include_portfolio:"Include portfolio link",
  prioritize_projects:"Prioritize projects by job relevance",auto_tailor:"Allow scheduled tailored resume preparation",
  share_evidence_with_ai:"Allow AI to process job text and selected candidate-attested evidence",
};

function ResumeSettings({value,save,busy}:{value:Preferences;save:(prefs:Preferences)=>void;busy:boolean}) {
  const [draft,setDraft]=useState(value);
  return <form onSubmit={event=>{event.preventDefault();save(draft);}}>
    <div className="form-grid"><label className="field">Page preference<select value={draft.length} onChange={e=>setDraft({...draft,length:e.target.value})}>
      <option value="auto">Automatic</option><option value="one">Prefer one page</option><option value="two">Allow longer layout</option>
    </select></label><label className="field">Template<select value={draft.template} onChange={e=>setDraft({...draft,template:e.target.value})}>
      <option value="professional">Professional</option><option value="professional_compact">Professional compact</option>
    </select></label></div>
    {Object.entries(preferenceLabels).map(([key,label])=><label className="check-item" key={key}><input type="checkbox"
      checked={Boolean(draft[key])} disabled={key==="confirm_inferred"} onChange={e=>setDraft({...draft,[key]:e.target.checked})}/>{label}</label>)}
    <p>AI evidence sharing also requires the external AI opt-in in Automation. Inferred skills always require approval.</p>
    <button className="button primary" disabled={busy}>Save resume preferences</button>
  </form>;
}

export function ResumeWorkspace({initialRole="",initialDescription=""}:{initialRole?:string;initialDescription?:string}) {
  const [workspace,setWorkspace]=useState<Workspace|null>(null);
  const [tab,setTab]=useState("Compose");
  const [role,setRole]=useState(initialRole);
  const [description,setDescription]=useState(initialDescription);
  const [draft,setDraft]=useState<StoredDraft|null>(null);
  const [artifact,setArtifact]=useState<Artifact|null>(null);
  const [project,setProject]=useState<Project>(blankProject);
  const [skillLabel,setSkillLabel]=useState("");
  const [skillNames,setSkillNames]=useState<Record<string,string>>({});
  const [selectedSection,setSelectedSection]=useState("summary");
  const [error,setError]=useState("");
  const [notice,setNotice]=useState("");
  const [busy,setBusy]=useState(false);
  useEffect(()=>{
    let active=true;
    api<Workspace>(base).then(data=>{if(active)setWorkspace(data);}).catch(e=>{if(active)setError(e.message);});
    return ()=>{active=false;};
  },[]);
  async function run(work:()=>Promise<void>, message="", refresh=false) {
    setBusy(true);setError("");setNotice("");
    try {await work();if(refresh)setWorkspace(await api<Workspace>(base));setNotice(message);}
    catch(e){setError(e instanceof Error?e.message:"Could not complete resume action.");}
    finally {setBusy(false);}
  }
  async function persist() {
    if(draft) await api(base+"/drafts/"+draft.key,request("PUT",draft.draft));
  }
  function chooseDraft(value:StoredDraft) {setDraft(value);setArtifact(null);setRole(value.role);setDescription(value.description);}
  return <section className="panel form-panel resume-workspace"><h2>Resume workspace</h2>
    <div className="actions" aria-label="Resume workspace views">{["Compose","Knowledge base","Skills","Resume preferences"].map(name=>
      <button className={`button ${tab===name?"primary":"secondary"}`} key={name} onClick={()=>setTab(name)}>{name}</button>)}</div>
    {error&&<p className="notice error" role="alert">{error}</p>}{notice&&<p className="notice" role="status">{notice}</p>}
    {tab==="Compose"&&<div className="stack">
      <label className="field">Target role<input maxLength={500} value={role} onChange={e=>setRole(e.target.value)}/></label>
      <label className="field">Job description<textarea rows={6} value={description} onChange={e=>setDescription(e.target.value)}/></label>
      <button className="button primary" disabled={busy||!description.trim()} onClick={()=>run(async()=>{
        chooseDraft(await api<StoredDraft>(base+"/drafts",request("POST",{role,job_description:description})));
      },"Draft composed",true)}>Compose tailored resume</button>
      {!!workspace?.drafts.length&&<label className="field">Saved drafts<select value={draft?.key||""} onChange={e=>{
        if(e.target.value)run(async()=>chooseDraft(await api<StoredDraft>(base+"/drafts/"+e.target.value)));
      }}><option value="">Choose a draft</option>{workspace.drafts.map(item=><option key={item.key} value={item.key}>{item.role||"Resume"}</option>)}</select></label>}
      {draft&&<>
        <section><p>{draft.draft.ai_composed?"AI-assisted draft with evidence validation":"Deterministic draft"}</p><h3>Estimated match {draft.draft.match.score}/100</h3><p>{draft.draft.match.note}</p>
          {([["Required skills matched","required_matched"],["Preferred skills matched","preferred_matched"],["Evidence-backed skills","evidence_backed"],
            ["Approved inferred skills","approved_inferred"],["Missing requirements","missing_skills"],["Experience selected","selected_experience"],
            ["Projects selected","selected_projects"]] as const).map(([label,key])=><p key={key}><strong>{label}:</strong> {draft.draft.match[key]?.join(", ")||"None identified"}</p>)}
        </section>
        <ResumeEditor draft={draft.draft} onChange={change=>setDraft({...draft,draft:change})}/>
        <div className="actions"><button className="button secondary" disabled={busy} onClick={()=>run(persist,"Draft saved")}>Save edits</button>
          <label>Regenerate section <select value={selectedSection} onChange={e=>setSelectedSection(e.target.value)}>
            {Object.entries(labels).map(([key,label])=><option key={key} value={key}>{label}</option>)}</select></label>
          <button className="button secondary" disabled={busy} onClick={()=>run(async()=>{await persist();
            const result=await api<{draft:Draft}>(base+"/drafts/"+draft.key+"/regenerate/"+selectedSection,request("POST"));
            setDraft({...draft,draft:result.draft});setArtifact(null);
          })}>Regenerate</button>
          <button className="button primary" disabled={busy} onClick={()=>run(async()=>{await persist();
            setArtifact(await api<Artifact>(base+"/drafts/"+draft.key+"/pdf",request("POST")));
          })}>Generate PDF preview</button></div>
        {artifact&&<div className="stack"><a href={artifact.download_url}>Download {artifact.filename}</a>
          <a href={artifact.preview_url} target="_blank" rel="noreferrer">Open PDF preview</a>
          <iframe className="resume-preview" title="Private resume PDF preview" src={artifact.preview_url}/></div>}
      </>}
    </div>}
    {tab==="Knowledge base"&&workspace&&<div className="stack">
      <h3>Consolidated candidate profile</h3><p>{workspace.profile.full_name||"Name needs review"} · {workspace.sources.length} resume sources</p>
      {workspace.sources.map(source=><p key={source.id}>{source.name}</p>)}
      {workspace.conflicts.map(item=><label key={item.key} className="field">{item.label}<select value="" onChange={e=>{
        if(e.target.value)run(async()=>{await api(base+"/conflicts",request("PUT",{key:item.key,value:e.target.value}));},"Fact resolved",true);
      }}><option value="">Choose the verified value</option>{item.options.map(value=><option key={value}>{value}</option>)}</select></label>)}
      {(["experience","projects","education","certifications"] as const).map(section=><details key={section}><summary>{labels[section]}</summary>
        {workspace.profile[section].map((item,index)=><article key={index}><strong>{item.title} {item.organization}</strong><p>{item.dates}</p>
          <ul>{item.bullets.map((bullet,i)=><li key={i}>{bullet}</li>)}</ul><p>{item.sources.map(source=>workspace.sources.find(item=>item.id===source)?.name||source).join(", ")}</p>
        </article>)}</details>)}
      <form onSubmit={event=>{event.preventDefault();run(async()=>{const data=new FormData(event.currentTarget);
        await api(base+"/links",request("PUT",Object.fromEntries(data)));
      },"Links saved",true);}}><div className="form-grid">{(["linkedin","github","portfolio"] as const).map(field=>
        <label className="field" key={field}>{field}<input name={field} defaultValue={workspace.profile[field]}/></label>)}</div>
        <button className="button secondary" disabled={busy}>Save links</button></form>
      <h3>Project and work evidence</h3>
      {workspace.projects.map(item=><div className="app-row" key={item.key}><strong>{item.title}</strong>
        <button className="button secondary" onClick={()=>setProject(item)}>Edit</button>
        <button className="button secondary" disabled={busy} onClick={()=>run(async()=>{await api(base+"/projects/"+item.key,request("DELETE"));},"Evidence removed",true)}>Remove</button></div>)}
      <form className="stack" onSubmit={e=>{e.preventDefault();run(async()=>{
        await api(base+"/projects"+(project.key?"/"+project.key:""),request(project.key?"PUT":"POST",{
          ...project,technologies:project.technologies.map(value=>value.trim()).filter(Boolean),
          responsibilities:project.responsibilities.map(value=>value.trim()).filter(Boolean),
        }));setProject(blankProject);
      },"Evidence saved",true);}}>
        <label className="field">Evidence type<select value={project.kind} onChange={e=>setProject({...project,kind:e.target.value as Project["kind"]})}>
          <option value="projects">Project</option><option value="experience">Professional experience</option>
        </select></label>
        <div className="form-grid">{(["title","organization","dates","repository"] as const).map(field=><label className="field" key={field}>
          {field==="repository"?"Repository URL":field}<input required={field==="title"} value={project[field]} onChange={e=>setProject({...project,[field]:e.target.value})}/></label>)}</div>
        <label className="field">Description<textarea value={project.description} onChange={e=>setProject({...project,description:e.target.value})}/></label>
        <label className="field">Technologies, comma separated<input value={project.technologies.join(",")} onChange={e=>setProject({...project,technologies:e.target.value.split(",")})}/></label>
        <label className="field">My responsibilities, one per line<textarea value={project.responsibilities.join("\n")} onChange={e=>setProject({...project,responsibilities:e.target.value.split("\n")})}/></label>
        <label className="field">README or documentation<textarea maxLength={20000} value={project.documentation} onChange={e=>setProject({...project,documentation:e.target.value})}/></label>
        <label className="field">Load text documentation<input type="file" accept=".md,.txt,.rst,.py,.js,.ts,.json,.yaml,.yml,.java,.cpp,.c" onChange={async e=>{
          const file=e.target.files?.[0];
          if(file&&file.size<=80000){const text=await file.text();setProject(current=>({...current,documentation:text.slice(0,20000)}));}
          else if(file)setError("Choose a text file under 80 KB.");
        }}/></label><button className="button primary" disabled={busy}>Save evidence</button>
      </form>
    </div>}
    {tab==="Skills"&&workspace&&<div className="stack">
      <button className="button primary" disabled={busy} onClick={()=>run(async()=>{await api(base+"/skills/analyze",request("POST"));},"Evidence analyzed",true)}>Analyze skill evidence</button>
      <form className="actions" onSubmit={e=>{e.preventDefault();run(async()=>{
        await api(base+"/skills",request("PUT",{label:skillLabel,decision:"approved",manual:true}));setSkillLabel("");
      },"Skill confirmed",true);}}><label>Confirm an additional skill <input maxLength={65} value={skillLabel} onChange={e=>setSkillLabel(e.target.value)}/></label>
        <button className="button secondary" disabled={busy||!skillLabel.trim()}>Confirm skill</button></form>
      {workspace.skills.map(skill=><details key={skill.label}><summary>{skill.label} · {skill.classification.replaceAll("_"," ").toLowerCase()} · {skill.decision!=="pending"?skill.decision:skill.verified?"supported":"needs review"}</summary>
        {skill.evidence.map((item,index)=><p key={index}>{workspace.sources.find(source=>source.id===item.source)?.name||
          workspace.projects.find(project=>`project:${project.key}`===item.source)?.title||item.source}{item.project&&` · ${item.project}`} — {item.text}</p>)}
        <p>Evidence confidence {Math.round(skill.confidence*100)}%</p>
        <label className="field">Confirm or edit skill name<input maxLength={65} value={skillNames[skill.label]??skill.label}
          onChange={e=>setSkillNames({...skillNames,[skill.label]:e.target.value})}/></label>
        <div className="actions">{(["approved","rejected"] as const).map(decision=><button key={decision} className="button secondary"
          disabled={busy||(skill.decision===decision&&(decision==="rejected"||!skillNames[skill.label]||skillNames[skill.label]===skill.label))} onClick={()=>run(async()=>{
            await api(base+"/skills",request("PUT",{label:skill.source_label||skill.label,decision,
              rename_to:decision==="approved"?skillNames[skill.label]||"":""}));setSkillNames(current=>({...current,[skill.label]:""}));
          },"Skill reviewed",true)}>{decision==="approved"?"Approve":"Reject"}</button>)}</div>
      </details>)}
    </div>}
    {tab==="Resume preferences"&&workspace&&<ResumeSettings value={workspace.preferences} busy={busy} save={prefs=>run(async()=>{
      await api(base+"/preferences",request("PUT",prefs));
    },"Resume preferences saved",true)}/>}
  </section>;
}
