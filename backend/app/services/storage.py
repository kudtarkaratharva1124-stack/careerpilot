import os
from pathlib import Path

class Storage:
    def __init__(self):
        self.bucket = os.getenv("S3_BUCKET")
        database_url=os.getenv("DATABASE_URL","")
        require_s3=os.getenv("STORAGE_REQUIRE_S3", "true" if database_url.startswith(("postgres://","postgresql://","postgresql+")) else "false").lower()=="true"
        if self.bucket:
            import boto3
            self.client = boto3.client("s3", endpoint_url=os.getenv("S3_ENDPOINT_URL") or None, region_name=os.getenv("S3_REGION") or None)
        else:
            if require_s3: raise RuntimeError("Private S3-compatible storage is required but S3_BUCKET is not configured.")
            self.client = None
            self.root = Path(os.getenv("LOCAL_STORAGE_DIR", str(Path(__file__).resolve().parents[2] / "private-storage"))).resolve()
            self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
            self.root.chmod(0o700)
    def put(self, key: str, data: bytes):
        if self.client:
            self.client.put_object(Bucket=self.bucket, Key=key, Body=data, ServerSideEncryption="AES256")
        else:
            path=(self.root/key).resolve()
            if self.root not in path.parents: raise ValueError("Invalid storage key")
            path.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
            path.write_bytes(data);path.chmod(0o600)
    def get(self, key: str) -> bytes:
        if self.client: return self.client.get_object(Bucket=self.bucket,Key=key)["Body"].read()
        path=(self.root/key).resolve()
        if self.root not in path.parents: raise ValueError("Invalid storage key")
        return path.read_bytes()
    def delete(self, key: str):
        if self.client: self.client.delete_object(Bucket=self.bucket,Key=key);return
        path=(self.root/key).resolve()
        if self.root not in path.parents: raise ValueError("Invalid storage key")
        path.unlink(missing_ok=True)

storage=Storage()
