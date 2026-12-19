"""Local, changeable encrypted credentials; never include the vault in Git."""
import base64
import json
import os
from pathlib import Path
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

def atomic_write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix+".tmp")
    fd = os.open(tmp, os.O_WRONLY|os.O_CREAT|os.O_TRUNC, 0o600)
    with os.fdopen(fd,"w",encoding="utf-8") as f:
        json.dump(data,f,ensure_ascii=False)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp,path)

def validate_phrase(p):
    if not isinstance(p,str) or not 12<=len(p)<=1024:
        raise ValueError("Vault passphrase must have at least 12 characters.")

def key(p,salt):
    validate_phrase(p)
    return Scrypt(salt=salt,length=32,n=32768,r=8,p=1).derive(p.encode())

def valid_credentials(u,p):
    if not isinstance(u,str) or not u.strip() or len(u)>512 or not isinstance(p,str) or not p or len(p)>2048:
        raise ValueError("Enter a valid TRM username and password.")
    return {"username":u.strip(),"password":p}

class Vault:
    def __init__(self,directory):
        self.path=Path(directory)/"trm-credentials.enc.json"
    def saved(self):
        return self.path.exists()
    def unlock(self,phrase):
        if not self.saved(): raise ValueError("No credentials saved.")
        validate_phrase(phrase)
        try:
            r=json.loads(self.path.read_text(encoding="utf-8"))
            if r["version"]!=1 or len(r["ciphertext"])>20000: raise ValueError()
            salt,nonce,ct=[base64.b64decode(r[k],validate=True) for k in ("salt","nonce","ciphertext")]
            if len(salt)!=16 or len(nonce)!=12: raise ValueError()
            val=json.loads(AESGCM(key(phrase,salt)).decrypt(nonce,ct,b"TRM-PY-VAULT|1"))
            return valid_credentials(val["username"],val["password"])
        except Exception:
            raise ValueError("Could not unlock the vault. Check the passphrase.") from None
    def save(self,b):
        current=self.unlock(b.get("passphrase")) if self.saved() else {}
        phrase=b.get("newPassphrase") or b.get("passphrase")
        validate_phrase(phrase)
        if phrase!=b.get("confirmPassphrase"): raise ValueError("Passphrase confirmation does not match.")
        credentials=valid_credentials(b.get("username") or current.get("username"),b.get("password") or current.get("password"))
        salt,nonce=os.urandom(16),os.urandom(12)
        ct=AESGCM(key(phrase,salt)).encrypt(nonce,json.dumps(credentials).encode(),b"TRM-PY-VAULT|1")
        atomic_write(self.path,dict(version=1,salt=base64.b64encode(salt).decode(),nonce=base64.b64encode(nonce).decode(),ciphertext=base64.b64encode(ct).decode()))
        return {"saved":True}
    def delete(self):
        self.path.unlink(missing_ok=True)
        return {"saved":False}
