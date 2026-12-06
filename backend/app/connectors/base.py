from dataclasses import dataclass
@dataclass
class JobListing:
    source:str; source_id:str; company:str; role:str; location:str; url:str; description:str; remote:bool=False
@dataclass(frozen=True)
class ConnectorCapabilities:
    discovery: bool = True
    application_preparation: bool = True
    submission: bool = False
    submission_confirmation: bool = False


class Connector:
    source="base"
    capabilities = ConnectorCapabilities()
    def fetch(self, board:str)->list[JobListing]: raise NotImplementedError
