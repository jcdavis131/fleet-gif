import json,os,shutil,subprocess,sys,tempfile,time
R=os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# Adversarial panel v0.3.1 kills + cron wiring + perf cuts (lane C).
with tempfile.TemporaryDirectory() as d:
 for f in ["checkin.sh","cron-checkin.sh","main.rs","micro.py","codec.py","doctor.py"]:
  shutil.copy(os.path.join(R,f),os.path.join(d,f)); os.chmod(os.path.join(d,f),0o755)
 def run(*a,env=None):
  return subprocess.run(a,cwd=d,capture_output=True,text=True,
                        env={**os.environ,**(env or {})})
 def rows():
  out=[]
  for x in open(os.path.join(d,"checkins.jsonl")):
   try: out.append(json.loads(x))
   except Exception: pass
  return [r for r in out if isinstance(r,dict)]
 # K1: unquoted multi-word note must not silently truncate
 r=run("./checkin.sh","a","b","working","hello","world")
 assert r.returncode==2 and "quote the note" in r.stderr,r
 r=run("./checkin.sh","a","b","working"); assert r.returncode==2,r
 # K2: control-char note rejected (terminal injection), tab ok
 r=run("./checkin.sh","a","esc","needs_human","x\x1b[31mRED")
 assert r.returncode==2 and "control" in r.stderr,r
 r=run("./checkin.sh","a","esc","working","line1\nline2"); assert r.returncode==2,r
 r=run("./checkin.sh","a","tab","working","a\tb",env={"FLEET_DEFER_RENDER":"1"})
 assert r.returncode==0,r
 # compact row: no ", " separators (Rust row_json parity)
 raw=open(os.path.join(d,"checkins.jsonl")).readlines()[-1]
 assert '", "' not in raw and '": ' not in raw,raw
 # K3: doctor survives corrupt-shape rows, sanitizes notes, E counts
 with open(os.path.join(d,"checkins.jsonl"),"a") as fh:
  fh.write('123\n{"agent":"x"}\n{"agent":"y","lane":"l","status":"working"}\n')
  fh.write(json.dumps({"agent":"a","lane":"esc","status":"needs_human",
                       "note":"x\x1b[31mRED\x07","ts":int(time.time()),"seq":99})+"\n")
 r=run(sys.executable,"doctor.py","checkins.jsonl")
 assert r.returncode==1 and "E3" in r.stdout and "\x1b" not in r.stdout,r
 r=run(sys.executable,"doctor.py","checkins.jsonl","--stale-min","abc")
 assert r.returncode==2 and "Traceback" not in r.stderr,r
 # seq continues past hand row (tail fast path reads last seq=99)
 r=run("./checkin.sh","a","tab","done","ok",env={"FLEET_DEFER_RENDER":"1"})
 assert rows()[-1]["seq"]==100,rows()[-1]
 # corrupt tail falls back to full scan, seq still monotonic
 with open(os.path.join(d,"checkins.jsonl"),"a") as fh: fh.write("not json\n")
 r=run("./checkin.sh","a","tab","done","ok2",env={"FLEET_DEFER_RENDER":"1"})
 assert r.returncode==0 and rows()[-1]["seq"]==101,rows()[-1]
 # bad lock timeout: warn + proceed, never spool-forever
 r=run("./checkin.sh","a","tab","done","ok3",
       env={"FLEET_DEFER_RENDER":"1","FLEET_LOCK_TIMEOUT":"abc"})
 assert r.returncode==0 and "FLEET_LOCK_TIMEOUT" in r.stderr,r
 # bad micro: clean error, no traceback
 r=run("./checkin.sh","--micro","!!!")
 assert r.returncode!=0 and "Traceback" not in r.stderr,r
 # quiet: zero stdout on success (cron token cut), row still saved
 n=len(rows())
 r=run("./checkin.sh","a","quiet","done","shh",env={"FLEET_QUIET":"1"})
 assert r.returncode==0 and r.stdout=="" and len(rows())==n+1,r
 # cron helper: agent=cron lane=job-id, quiet, bad args exit 2,
 # missing fleet home loud-but-exit-0 (never masks the job)
 r=run("./cron-checkin.sh","nightly-refresh","done","412 rows, 0 errors")
 assert r.returncode==0 and r.stdout=="",r
 last=rows()[-1]; assert (last["agent"],last["lane"],last["status"])==\
  ("cron","nightly-refresh","done"),last
 r=run("./cron-checkin.sh","only-one"); assert r.returncode==2,r
 r=run("./cron-checkin.sh","j","done","x",env={"FLEET_HOME":"/nonexistent"})
 assert r.returncode==0 and "NOT saved" in r.stderr,r
print("cron-checkin PASS")
