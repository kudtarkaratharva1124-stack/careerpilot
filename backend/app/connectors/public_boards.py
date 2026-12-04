import json, re, urllib.request, urllib.error
from urllib.parse import urlsplit
from .base import Connector, JobListing

class BoardConnector(Connector):
    def validate_board(self, board):
        board=board.strip()
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,120}",board): raise ValueError("Invalid public board identifier")
        return board
    def validate_job_url(self, value):
        parts=urlsplit(value or "")
        if parts.scheme!="https" or not parts.hostname or parts.username or parts.password: raise ValueError("Provider returned an unsafe job URL")
        return value
    def request(self, url):
        req=urllib.request.Request(url, headers={"User-Agent":"CareerPilot/1.0 (public job board connector)","Accept":"application/json"})
        with urllib.request.urlopen(req, timeout=15) as response:
            length=response.headers.get("Content-Length")
            if length and int(length)>10*1024*1024: raise ValueError("Provider response exceeded size limit")
            payload=response.read(10*1024*1024+1)
            if len(payload)>10*1024*1024: raise ValueError("Provider response exceeded size limit")
            return json.loads(payload)
class GreenhouseConnector(BoardConnector):
    source="greenhouse"
    def fetch(self, board):
        org=self.validate_board(board); data=self.request(f"https://boards-api.greenhouse.io/v1/boards/{org}/jobs?content=true")
        return [JobListing(self.source,str(x["id"]),org,x.get("title",""),x.get("location",{}).get("name","") if isinstance(x.get("location"),dict) else "",self.validate_job_url(x.get("absolute_url","")),x.get("content","") or "") for x in data.get("jobs",[])]
class LeverConnector(BoardConnector):
    source="lever"
    def fetch(self, board):
        board=self.validate_board(board); data=self.request(f"https://api.lever.co/v0/postings/{board}?mode=json")
        return [JobListing(self.source,str(x.get("id")),board,x.get("text",""),x.get("categories",{}).get("location",""),self.validate_job_url(x.get("hostedUrl","")),"\n".join([x.get("descriptionPlain","")]+[y.get("content","") for y in x.get("lists",[])])) for x in data]
class AshbyConnector(BoardConnector):
    source="ashby"
    def fetch(self, board):
        board=self.validate_board(board); data=self.request(f"https://api.ashbyhq.com/posting-api/job-board/{board}?includeCompensation=false")
        return [JobListing(self.source,x.get("jobUrl",x.get("id","")),board,x.get("title",""),x.get("location",""),self.validate_job_url(x.get("jobUrl","")),x.get("descriptionPlain","") or "",bool(x.get("isRemote",False))) for x in data.get("jobs",[])]
CONNECTORS={"greenhouse":GreenhouseConnector(),"lever":LeverConnector(),"ashby":AshbyConnector()}
