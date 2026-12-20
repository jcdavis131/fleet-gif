import json,os,subprocess,sys,tempfile
R=os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
def run(*a,**k): return subprocess.run(a,cwd=R,capture_output=True,text=True,**k)
# watch --help must not build
r=run("./watch.sh","--help"); assert r.returncode==0 and "usage" in r.stdout, r
# alias + defer + doctor in tmp copy of scripts
with tempfile.TemporaryDirectory() as d:
 for f in ["checkin.sh","main.rs","micro.py","doctor.py"]:
  open(os.path.join(d,f),"wb").write(open(os.path.join(R,f),"rb").read())
 os.chmod(os.path.join(d,"checkin.sh"),0o755)
 env=dict(os.environ,FLEET_DEFER_RENDER="1")
 r=subprocess.run(["./checkin.sh","a","l","needs-human","help"],cwd=d,capture_output=True,text=True,env=env)
 assert r.returncode==0 and "deferred a/l needs_human" in r.stdout, r
 rows=[json.loads(x) for x in open(os.path.join(d,"checkins.jsonl"))]
 assert rows[0]["status"]=="needs_human"
 r=subprocess.run([sys.executable,"doctor.py","checkins.jsonl"],cwd=d,capture_output=True,text=True)
 assert r.returncode==1 and "!1" in r.stdout and len(r.stdout)<300, r
 r=subprocess.run(["./checkin.sh","a","l","bogus","x"],cwd=d,capture_output=True,text=True)
 assert r.returncode==2 and "needs_human" in r.stderr, r
# webhook no-notes
sys.path.insert(0,R)
from integrations import webhook
with tempfile.TemporaryDirectory() as d:
 p=os.path.join(d,"c.jsonl"); open(p,"w").write(json.dumps({"agent":"a","lane":"l","status":"needs_human","note":"SECRETNOTE","ts":9999999999})+"\n")
 res=webhook.run("slack",p,os.path.join(d,"s.json"),now=9999999999,notes=False)
 assert "SECRETNOTE" not in json.dumps(res), res
print("dogfood PASS")
