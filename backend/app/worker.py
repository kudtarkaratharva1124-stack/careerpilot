"""Preference-backed public job discovery and in-app reminder scheduler."""
import os, logging, json
from datetime import datetime, timezone, timedelta
from apscheduler.schedulers.blocking import BlockingScheduler
from .db import SessionLocal
from .models import User, Preference, Job, Profile, Notification, JobApplication, Reminder
from .connectors.public_boards import CONNECTORS
from .resume import score_job
logging.basicConfig(level=logging.INFO)

def profile_dict(p):
    if not p: return {}
    return {"skills":json.loads(p.skills or "[]"),"experience":json.loads(p.experience or "[]"),"education":json.loads(p.education or "[]"),"projects":json.loads(p.projects or "[]")}

def run_scheduled_work():
    db=SessionLocal(); now=datetime.now(timezone.utc)
    try:
        for user in db.query(User).filter_by(is_active=True).all():
            pref=db.get(Preference,user.id); config=json.loads(pref.config) if pref else {}
            search=config.get("job_search",{})
            if not isinstance(search,dict): search={}
            boards=search.get("boards",[])
            if not isinstance(boards,list): boards=[]
            if search.get("enabled") is True:
                profile=profile_dict(db.query(Profile).filter_by(user_id=user.id).first())
                try: minimum_score=max(0,min(100,int(search.get("min_match_score",0))))
                except (TypeError,ValueError): minimum_score=0
                for board in boards:
                    if not isinstance(board,dict): continue
                    source=board.get("source"); name=board.get("board")
                    if source not in CONNECTORS or not name: continue
                    try: listings=CONNECTORS[source].fetch(name)
                    except Exception as exc:
                        logging.warning("Provider failure source=%s type=%s",source,type(exc).__name__); continue
                    for item in listings:
                        job=db.query(Job).filter_by(source=item.source,source_id=item.source_id).first()
                        if job is None:
                            job=Job(source=item.source,source_id=item.source_id,company=item.company,role=item.role,location=item.location,url=item.url,description=item.description,remote=item.remote,updated_at=now);db.add(job);db.flush()
                        else:
                            job.company=item.company;job.role=item.role;job.location=item.location;job.url=item.url;job.description=item.description;job.remote=item.remote;job.updated_at=now
                        key=f"new-job:{user.id}:{job.id}"
                        if not db.query(Notification).filter_by(dedupe_key=key).first():
                            score=score_job(profile,item.description).get("score",0) if profile else 0
                            if score >= minimum_score:
                                db.add(Notification(user_id=user.id,kind="job_match",title=f"New job: {item.role}",body=f"{item.company} · {item.location} · profile overlap {score}/100",job_id=job.id,dedupe_key=key))
                        db.commit()
            if config.get("reminders",True) is True:
                rows=db.query(JobApplication).filter(JobApplication.user_id==user.id,JobApplication.status.in_(["Applied","Assessment","Interview"])).all()
                for row in rows:
                    reminder=db.query(Reminder).filter_by(application_id=row.id,user_id=user.id).first()
                    baseline=(reminder.last_sent_at if reminder and reminder.last_sent_at else row.created_at)
                    if baseline.tzinfo is None: baseline=baseline.replace(tzinfo=timezone.utc)
                    if now-baseline < timedelta(days=7): continue
                    key=f"application-reminder:{user.id}:{row.id}:{now.date().isoformat()}"
                    if not db.query(Notification).filter_by(dedupe_key=key).first():
                        db.add(Notification(user_id=user.id,kind="reminder",title=f"Follow up: {row.role}",body=f"Review your application with {row.company} and update its status.",application_id=row.id,dedupe_key=key))
                    if not reminder: reminder=Reminder(user_id=user.id,application_id=row.id);db.add(reminder)
                    reminder.last_sent_at=now;db.commit()
    finally: db.close()

if __name__=="__main__":
    scheduler=BlockingScheduler(timezone=os.getenv("SCHEDULER_TIMEZONE","UTC"));scheduler.add_job(run_scheduled_work,"interval",minutes=max(30,int(os.getenv("DISCOVERY_INTERVAL_MINUTES","360"))),max_instances=1,coalesce=True);run_scheduled_work();scheduler.start()
