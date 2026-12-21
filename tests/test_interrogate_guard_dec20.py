import json, os, subprocess, sys
ROOT=os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
def run(tmp,*a):
    env=dict(os.environ,PYTHONPATH=os.path.join(ROOT,"src"))
    return subprocess.run([sys.executable,"-m","showproof",*a],cwd=tmp,env=env,capture_output=True,text=True)
def claim(tmp,needle="hello world distinctive"):
    (tmp/"out.txt").write_text("hello world distinctive\n")
    c={"task":"t","claim":"out exists","checks":[{"type":"file","path":"out.txt","contains":[needle]}]}
    (tmp/"claim.json").write_text(json.dumps(c))
def test_check_passes_without_interrogate_state(tmp_path):
    claim(tmp_path); r=run(tmp_path,"check","claim.json"); assert r.returncode==0,r.stdout+r.stderr
def test_unresolved_interrogate_blocks_check(tmp_path):
    claim(tmp_path,needle="OK")  # weak bound -> interrogate warn/fail
    r=run(tmp_path,"interrogate","claim.json"); assert r.returncode==1,r.stdout
    r=run(tmp_path,"check","claim.json"); assert r.returncode==1 and "interrogate" in r.stdout.lower(),r.stdout
def test_editing_claim_clears_guard(tmp_path):
    claim(tmp_path,needle="OK"); run(tmp_path,"interrogate","claim.json")
    claim(tmp_path)  # strengthened, hash changes
    r=run(tmp_path,"check","claim.json"); assert r.returncode==0,r.stdout+r.stderr
def test_error_path_with_needle_interrogates_clean(tmp_path):
    (tmp_path/"cli.py").write_text("import sys; print('error: invalid unit',file=sys.stderr); sys.exit(1)\n")
    c={"task":"t","claim":"invalid unit rejected","checks":[
      {"type":"command","command":["python3","cli.py"],"expect_exit":1,"stderr_contains":["error: invalid unit"]},
      {"type":"file","path":"cli.py","contains":["invalid unit"]}]}
    (tmp_path/"claim.json").write_text(json.dumps(c))
    r=run(tmp_path,"lint","claim.json"); assert "expect_exit" not in r.stdout,r.stdout
