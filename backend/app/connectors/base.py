from dataclasses import dataclass
@dataclass
class JobListing:
    source:str; source_id:str; company:str; role:str; location:str; url:str; description:str; remote:bool=False
class Connector:
    source="base"
    def fetch(self, board:str)->list[JobListing]: raise NotImplementedError
