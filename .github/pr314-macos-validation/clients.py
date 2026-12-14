"""Run the ordinary aiv binary with a deterministic lock-descriptor barrier."""
import hashlib, json, os, pathlib, select, subprocess, sys, tempfile, time

cli=pathlib.Path(sys.argv[1]).resolve()
evidence=pathlib.Path(sys.argv[2])
mode=sys.argv[3]
base=os.environ["AIV_TEST_CASE_INSENSITIVE_DIR"] if mode=="case" else None
with tempfile.TemporaryDirectory(dir=base) as temp:
    root=pathlib.Path(temp)
    work=root/"work"
    state=work/"sample"/"state"
    state.mkdir(parents=True)
    if mode=="case":
        assert os.path.samefile(work/"sample",work/"Sample")
        work_b, ns_b=work,"Sample"
    else:
        work_b, ns_b=root/"other","sample"
        (work_b/ns_b).mkdir(parents=True)
        (work_b/ns_b/"state").symlink_to(state)
    ready,gate=root/"ready",root/"gate"
    os.mkfifo(ready,0o600)
    os.mkfifo(gate,0o600)
    read_ready=os.open(ready,os.O_RDWR)
    write_gate=os.open(gate,os.O_RDWR)
    wrapper=root/"docker"
    wrapper.write_text("""#!/usr/bin/env python3
import json,os,sys
a=sys.argv[1:]
with open(os.environ['CLIENT_CALLS'],'a') as f:f.write(json.dumps([os.environ['CLIENT_ROLE'],a])+'\\n')
if a[:2]==['image','inspect']:
    if 'frontend' in a[2] and os.environ['CLIENT_ROLE']=='A':
        with open(os.environ['CLIENT_READY'],'w') as f:f.write('paused\\n')
        with open(os.environ['CLIENT_GATE']) as f:f.readline()
    sys.exit(0)
if a[:2] in (['container','inspect'],['volume','inspect']):
    print('Error: No such '+a[0]+': '+a[2],file=sys.stderr)
    sys.exit(1)
sys.exit(91)
""")
    wrapper.chmod(0o700)
    calls=root/"calls"
    env=dict(os.environ,DOCKER_BIN=str(wrapper),CLIENT_READY=str(ready),CLIENT_GATE=str(gate),CLIENT_CALLS=str(calls))
    def args(w,ns):return [str(cli),"cast","--workdir",str(w),"--namespace",ns,"--defer-db"]
    with (evidence/("clients-"+mode+"-A.log")).open("w+") as a_log,(evidence/("clients-"+mode+"-B.log")).open("w+") as b_log:
        a=subprocess.Popen(args(work,"sample"),env=dict(env,CLIENT_ROLE="A"),stdout=a_log,stderr=subprocess.STDOUT)
        b=None
        try:
            assert select.select([read_ready],[],[],20)[0],"A did not reach image barrier"
            assert os.read(read_ready,64)==b"paused\n"
            lock=".aivision-driver-"+hashlib.sha256(str(state.resolve()).encode()).hexdigest()+".lock"
            # Darwin case keys also fold filesystem-insensitive ancestor spelling.
            def descriptors(pid):
                if sys.platform=="darwin":
                    output=subprocess.run(["lsof","-a","-p",str(pid),"-Fn"],capture_output=True,text=True,timeout=2).stdout
                    return [x[1:] for x in output.splitlines() if x.startswith("n") and ".aivision-driver-" in x]
                entries=pathlib.Path("/proc")/str(pid)/"fd"
                paths=[]
                for entry in entries.iterdir():
                    try: paths.append(os.readlink(entry))
                    except FileNotFoundError: pass
                return [x for x in paths if ".aivision-driver-" in x]
            held=descriptors(a.pid)
            assert len(held)==1,held
            b=subprocess.Popen(args(work_b,ns_b),env=dict(env,CLIENT_ROLE="B"),stdout=b_log,stderr=subprocess.STDOUT)
            deadline=time.monotonic()+4
            while True:
                assert b.poll() is None,"B exited before lock contention"
                waiting=descriptors(b.pid)
                if waiting:
                    assert len(waiting)==1 and os.path.samefile(held[0],waiting[0]),(held,waiting)
                    break
                assert time.monotonic()<deadline,"B did not open A's shared lock"
            os.write(write_gate,b"go\n")
            assert a.wait(timeout=20)==0
            def snapshot():
                return {str(p.relative_to(state)):p.read_bytes() for p in state.rglob("*") if p.is_file()}
            before=snapshot()
            assert b.wait(timeout=20)!=0
            b_log.flush()
            b_log.seek(0)
            assert "another operation prepared" in b_log.read()
            assert snapshot()==before,"B changed state, secrets or markers"
            installation=json.loads(before["deferred.json"])["installation_id"] if "installation_id" in json.loads(before["deferred.json"]) else json.loads(before["deferred.json"])["id"]
            entries=[json.loads(x) for x in calls.read_text().splitlines()]
            assert not any(x[0]=="B" for x in entries),"B reached Docker before rejecting stale state"
            retry=subprocess.run(args(work,"sample"),env=dict(env,CLIENT_ROLE="retry"),capture_output=True,text=True,timeout=20)
            assert retry.returncode==0,retry.stderr
            assert snapshot()==before
            receipt={"status":"passed","mode":mode,"A_returncode":a.returncode,"B_returncode":b.returncode,
                     "same_lock_inode":True,"state_and_secrets_unchanged":True,"installation_id":installation,
                     "A_retry_succeeded":True,"B_Docker_calls":0}
            (evidence/("clients-"+mode+".json")).write_text(json.dumps(receipt,indent=2)+"\n")
            print(json.dumps(receipt))
        finally:
            os.write(write_gate,b"go\n")
            for p in [a,b]:
                if p and p.poll() is None:p.kill();p.wait()
            os.close(read_ready);os.close(write_gate)
