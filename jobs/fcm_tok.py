import json,time,base64,subprocess,urllib.request,urllib.parse,os,sys
SCOPE="https://www.googleapis.com/auth/datastore https://www.googleapis.com/auth/firebase.messaging https://www.googleapis.com/auth/cloud-platform"
def b(x): return base64.urlsafe_b64encode(x).rstrip(b'=')
def token(scope=SCOPE):
    # CI path: Workload Identity Federation. google-github-actions/auth writes an external_account
    # credentials file and points GOOGLE_APPLICATION_CREDENTIALS at it; google-auth does the rest.
    # No key JSON, nothing stored in the repo.
    try:
        from google.auth import default as _default
        from google.auth.transport.requests import Request as _Request
        creds, _ = _default(scopes=scope.split())
        creds.refresh(_Request())
        if creds.token: return creds.token
    except Exception as e:
        print("google-auth path unavailable: %s" % e, file=sys.stderr)
    # local fallback: service-key file next to this script (never committed)
    sa=json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)),'.fcm-sa.json')))
    now=int(time.time())
    h=b(json.dumps({"alg":"RS256","typ":"JWT"}).encode())
    c=b(json.dumps({"iss":sa["client_email"],"scope":scope,"aud":"https://oauth2.googleapis.com/token","iat":now,"exp":now+3000}).encode())
    kf='/tmp/.k.pem'; open(kf,'w').write(sa["private_key"]); os.chmod(kf,0o600)
    sig=subprocess.run(['openssl','dgst','-sha256','-sign',kf],input=h+b'.'+c,capture_output=True).stdout
    os.remove(kf)
    jwt=(h+b'.'+c+b'.'+b(sig)).decode()
    r=urllib.request.urlopen(urllib.request.Request("https://oauth2.googleapis.com/token",data=urllib.parse.urlencode({"grant_type":"urn:ietf:params:oauth:grant-type:jwt-bearer","assertion":jwt}).encode()))
    return json.load(r)["access_token"]
def call(method,url,body=None,tok=None):
    tok=tok or token()
    req=urllib.request.Request(url,data=json.dumps(body).encode() if body is not None else None,method=method,headers={"Authorization":"Bearer "+tok,"Content-Type":"application/json"})
    try: r=urllib.request.urlopen(req); return json.load(r)
    except urllib.error.HTTPError as e: return {"_http":e.code,"_body":e.read().decode()[:600]}
if __name__=="__main__":
    print(json.dumps(call("GET","https://firebase.googleapis.com/v1beta1/projects/borsa-plus-f0779/androidApps"))[:800])
