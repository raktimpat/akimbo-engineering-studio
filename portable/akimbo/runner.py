"""Coordinator: one active project, separate role decisions, exact-head merge gate."""
import base64
import hashlib
import io
import os
import re
import time
import uuid
import zipfile
from urllib.parse import quote
from .clients import GitHub, Model, clean
from .state import Blocked, now
from .templates import trusted_files

ROLES = ("Project Manager","Project Lead","AI Engineer","Software Engineer","Software Engineer / QA","Production Engineer")
FILES = {"README.md","src/main.py","tests/test_main.py"}
SHA = re.compile(r"[0-9a-f]{40}")
SLUG = re.compile(r"[a-z0-9][a-z0-9-]{2,40}")
LOGIN = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}")

def require(condition,message):
    if not condition:
        raise Blocked(message)

def blob(text):
    b=text.encode("utf-8")
    return hashlib.sha1(b"blob "+str(len(b)).encode()+b"\0"+b).hexdigest()

def field(obj,key,limit=1000):
    value=clean(obj.get(key),limit).strip()
    require(bool(value),"Empty model field.")
    return value

def expected_package(source):
    out=io.BytesIO()
    with zipfile.ZipFile(out,"w",compression=zipfile.ZIP_STORED) as z:
        info=zipfile.ZipInfo("__main__.py",(1980,1,1,0,0,0))
        info.create_system=3
        info.external_attr=0o100644<<16
        z.writestr(info,source.encode("utf-8"))
    data=out.getvalue()
    digest=hashlib.sha256(data).hexdigest()
    sidecar=(digest+"  project-0.1.0.pyz\n").encode()
    return {"project-0.1.0.pyz":(len(data),"sha256:"+digest),
            "project-0.1.0.pyz.sha256":(len(sidecar),"sha256:"+hashlib.sha256(sidecar).hexdigest())}

def validate_files(value):
    require(isinstance(value,dict) and set(value)==FILES,"Generated file set is not allowed.")
    for path,content in value.items():
        clean(content, 35_000)
        require(bool(content.strip()),"Empty generated file.")
        if path.endswith(".py"):
            try:
                compile(content,path,"exec")
            except (SyntaxError,ValueError):
                raise Blocked("Generated Python syntax invalid.") from None
    require("unittest" in value["tests/test_main.py"],"Missing unittest suite.")
    return value

class Coordinator:
    def __init__(self,state,dev=None,lead=None,model=None,poll_seconds=120):
        self.s=state
        self.owner=os.getenv("STUDIO_OWNER","").strip()
        self.public=os.getenv("STUDIO_PUBLIC_PROJECTS")=="1"
        self.auto_lead=os.getenv("STUDIO_ENABLE_LEAD_MERGE")=="1"
        self.poll_seconds=poll_seconds
        require(bool(LOGIN.fullmatch(self.owner)),"Configure STUDIO_OWNER as GitHub account login.")
        self.dev=dev or GitHub(os.getenv("GITHUB_DEV_TOKEN"),lambda:self.s.heartbeat(self.role,self.task))
        self.lead=lead
        if self.auto_lead and not self.lead:
            self.lead=GitHub(os.getenv("GITHUB_LEAD_TOKEN"),lambda:self.s.heartbeat("Project Lead","Rechecking reviewed PR merge"))
        self.llm=model or Model(os.getenv("OPENAI_API_KEY"),os.getenv("STUDIO_MODEL"))
        self.role,self.task="Project Manager","Verify environment"

    def step(self,role,task):
        self.role,self.task=role,task
        self.s.heartbeat(role,task)

    def ask(self,role,task,data):
        self.step(role,task[:180])
        result=self.llm.ask(role,task,data)
        self.step(role,"Role response received and being validated")
        return result

    def event(self,role,kind,summary,url=None):
        self.s.event(role,kind,clean(summary,1000),url)

    def path(self,p,suffix=""):
        require(p["repo"]==self.owner+"/"+p["id"] and SLUG.fullmatch(p["id"]),"Repository scope mismatch.")
        return "/repos/"+p["repo"]+suffix

    def url(self,p,suffix=""):
        return "https://github.com/"+p["repo"]+suffix

    def phase(self,p,value,summary):
        phases=("discovery","planning","implementation","review","awaiting_merge","deployment","released")
        require(phases.index(value)==phases.index(p["phase"])+1,"Invalid phase transition.")
        p["phase"]=value
        self.s.save(p)
        self.event("Project Lead","status",summary,self.url(p))

    def run(self):
        self.step("Project Manager","Check connected GitHub identity")
        user=self.dev.get("/user")
        require(user.get("login","").lower()==self.owner.lower(),"Development token does not belong to configured owner.")
        p=self.s.active()
        if not p:
            # One brainstorm and one selection; never start a second project within this run.
            idea=self.ask("Project Lead","Select ONE original, small offline dependency-free Python CLI utility. Return JSON with slug (lowercase-hyphenated, max 30), title, problem, scope. No web service, network, secrets, live external data or paid deployment.",{})
            slug=field(idea,"slug",30)
            require(bool(SLUG.fullmatch(slug)),"Invalid project slug.")
            slug=slug+"-"+uuid.uuid4().hex[:6]
            require(self.dev.get("/repos/"+self.owner+"/"+slug,missing=True) is None,"Repository already exists; do not adopt.")
            p={"id":slug,"repo":self.owner+"/"+slug,"nonce":uuid.uuid4().hex,
               "title":field(idea,"title",120),"problem":field(idea,"problem",800),"scope":field(idea,"scope",800),
               "visibility":"public" if self.public else "private","phase":"discovery","created":now()}
            self.s.save(p)
            self.event("Project Lead","decision",p["title"]+": "+p["problem"])
        # All stages operate solely on this persisted project.
        self.provision(p)
        if p["phase"]=="discovery":
            self.plan(p)
        if p["phase"]=="planning":
            self.implementation(p)
        if p["phase"]=="implementation":
            self.submit(p)
        if p["phase"]=="review":
            self.review(p)
        if p["phase"]=="awaiting_merge":
            self.merge(p)
        if p["phase"]=="deployment":
            self.release(p)
        require(p["phase"]=="released","Project incomplete; resume same project next run.")
        return p["title"]+" released and verified."

    def provision(self,p):
        self.step("Project Manager","Verify reserved repository and visibility")
        path=self.path(p)
        marker="Akimbo Studio managed project "+p["nonce"]
        repo=self.dev.get(path,missing=True)
        if not repo:
            require(not p.get("repo_id"),"Verified repository disappeared; do not recreate.")
            repo=self.dev.write("/user/repos","POST",{"name":p["id"],"private":p["visibility"]=="private",
                     "auto_init":True,"description":marker,"has_issues":True})
        require(repo.get("full_name","").lower()==p["repo"].lower() and
                repo.get("description")==marker and bool(repo.get("private"))==(p["visibility"]=="private"),
                "Repository owner, reservation marker or visibility mismatch.")
        require(repo.get("permissions",{}).get("push") is True,"Repository write permission not confirmed.")
        require(repo.get("default_branch") in {"main","master"},"Unexpected default branch.")
        if p.get("repo_id"):
            require(repo["id"]==p["repo_id"] and repo["default_branch"]==p["base"],"Repository identity changed.")
        else:
            p.update(repo_id=repo["id"],base=repo["default_branch"],branch="studio/implementation")
            self.s.save(p)
            self.event("Project Manager","setup","Verified dedicated repository ("+p["visibility"]+").",self.url(p))

    def plan(self,p):
        spec={k:p[k] for k in ("title","problem","scope")}
        if "plan" not in p:
            manager=self.ask("Project Manager","Define acceptance criteria, ticket and bounded scope as JSON {summary,criteria}.",spec)
            ai=self.ask("AI Engineer","Evaluate whether offline deterministic solution is sufficient; specify failure modes and safety tests as JSON {summary}.",spec)
            prod=self.ask("Production Engineer","Review packaging, failure handling, reproducibility and operational constraints of offline Python CLI zipapp. Return JSON {summary}.",spec)
            p["plan"]={ "criteria":field(manager,"criteria",1500), "manager":field(manager,"summary",500),
              "ai":field(ai,"summary",600),"production":field(prod,"summary",600)}
            self.s.save(p)
            for role,key in (("Project Manager","manager"),("AI Engineer","ai"),("Production Engineer","production")):
                self.event(role,"discussion",p["plan"][key])
        self.step("Project Manager","Create or reconcile acceptance ticket")
        marker="Studio delivery "+p["nonce"]
        if not p.get("issue"):
            issues=self.dev.get(self.path(p,"/issues?state=all&per_page=100"))
            require(isinstance(issues,list) and len(issues)<100,"Issue reconciliation requires owner inspection.")
            found=[x for x in issues if marker in (x.get("body") or "") and "pull_request" not in x]
            require(len(found)<=1,"Duplicate delivery tickets need owner inspection.")
            issue=found[0] if found else self.dev.write(self.path(p,"/issues"),"POST",
                {"title":"Deliver "+p["title"],"body":p["problem"]+"\n\n"+p["plan"]["criteria"]+"\n\n"+marker})
            p["issue"]=issue["number"]
            self.s.save(p)
            self.event("Project Manager","ticket","Created acceptance ticket.",self.url(p,"/issues/"+str(p["issue"])))
        self.phase(p,"planning","Acceptance criteria and ticket ready.")

    def implementation(self,p):
        if "files" not in p:
            result=self.ask("Software Engineer","Implement the plan as EXACTLY three UTF-8 text files: README.md, src/main.py, tests/test_main.py. Return JSON {files:{...},summary}. Standard library only. CLI --help exits 0; unittest tests import by file path, cover invalid/edge cases and assert behavior. No network, subprocess, destructive operations or secret handling. No workflow files.",{"title":p["title"],"scope":p["scope"],"plan":p["plan"]})
            p["files"]=validate_files(result.get("files"))
            p["summary"]=field(result,"summary",500)
            self.s.save(p)
        self.event("Software Engineer","discussion",p["summary"])
        self.phase(p,"implementation","Generated source validated; not executed on the Linux host.")

    def source(self,p):
        return {**validate_files(p["files"]),**trusted_files(p["base"])}

    def verify_contents(self,p,head):
        require(bool(SHA.fullmatch(head)),"Invalid commit SHA.")
        for path,content in self.source(p).items():
            item=self.dev.get(self.path(p,"/contents/"+quote(path)+"?ref="+head))
            require(item.get("sha")==blob(content),"Remote source differs from proposed source.")
        return self.source(p)

    def submit(self,p):
        self.step("Software Engineer","Reconcile feature branch and build commit")
        ref=self.path(p,"/git/ref/heads/"+p["branch"])
        base=self.dev.get(self.path(p,"/git/ref/heads/"+p["base"]))["object"]["sha"]
        require(bool(SHA.fullmatch(base)),"Unexpected base SHA.")
        if not p.get("base_sha"):
            p["base_sha"]=base
            self.s.save(p)
        require(base==p["base_sha"],"Default branch changed; inspect before proceeding.")
        branch=self.dev.get(ref,missing=True)
        if branch is None:
            self.dev.write(self.path(p,"/git/refs"),"POST",{"ref":"refs/heads/"+p["branch"],"sha":base})
            branch=self.dev.get(ref)
        head=branch["object"]["sha"]
        if head==base:
            parent=self.dev.get(self.path(p,"/git/commits/"+base))
            tree=self.dev.write(self.path(p,"/git/trees"),"POST",{
                "base_tree":parent["tree"]["sha"],"tree":[{"path":k,"mode":"100644","type":"blob","content":v}
                    for k,v in self.source(p).items()]})
            commit=self.dev.write(self.path(p,"/git/commits"),"POST",{"message":"Implement reviewed studio project; refs #"+str(p["issue"]),
                       "tree":tree["sha"],"parents":[base]})
            require(self.dev.get(ref)["object"]["sha"]==base,"Feature branch changed.")
            self.dev.write(self.path(p,"/git/refs/heads/"+p["branch"]),"PATCH",{"sha":commit["sha"],"force":False})
            head=commit["sha"]
        self.verify_contents(p,head)
        commit=self.dev.get(self.path(p,"/git/commits/"+head))
        require([x["sha"] for x in commit.get("parents",[])]==[base],"Unexpected feature commit ancestry.")
        p["head"]=head
        self.s.save(p)
        self.event("Software Engineer","commit","Committed feature branch only.",self.url(p,"/commit/"+head))
        prs=self.dev.get(self.path(p,"/pulls?state=all&head="+quote(self.owner+":"+p["branch"])+"&per_page=100"))
        require(isinstance(prs,list) and len(prs)<=1,"Unexpected PRs; inspect repository.")
        pr=prs[0] if prs else self.dev.write(self.path(p,"/pulls"),"POST",{
            "title":p["title"],"head":p["branch"],"base":p["base"],"body":"Closes #"+str(p["issue"])+"\n\nIndependent QA and Lead approval required.","draft":False})
        p["pr"]=pr["number"]
        self.s.save(p)
        self.event("Software Engineer","status","Opened PR; required CI pending.",self.url(p,"/pull/"+str(p["pr"])))
        self.phase(p,"review","Feature PR created; independently review actual remote code.")

    def pr_path(self,p,suffix=""):
        require(isinstance(p.get("pr"),int) and p["pr"]>0,"Missing PR.")
        return self.path(p,"/pulls/"+str(p["pr"])+suffix)

    def pr_snapshot(self,p):
        pr=self.dev.get(self.pr_path(p))
        require(pr.get("head",{}).get("sha")==p["head"] and pr["head"].get("ref")==p["branch"]
                and pr["head"].get("repo",{}).get("id")==p["repo_id"] and pr.get("base",{}).get("repo",{}).get("id")==p["repo_id"]
                and pr["base"].get("ref")==p["base"],"PR head/base or repository mismatch.")
        if not pr.get("merged"):
            require(pr.get("state")=="open" and not pr.get("draft") and pr["base"]["sha"]==p["base_sha"],"PR not eligible or base changed.")
        return pr

    def check_files(self,p):
        files=self.dev.get(self.pr_path(p,"/files?per_page=100"))
        require(isinstance(files,list) and len(files)<100 and all(x.get("status") in {"added","modified"} for x in files),
                "Unexpected PR file changes.")
        require(set(x["filename"] for x in files)==set(self.source(p)), "PR contains unexpected or missing file paths.")
        return self.verify_contents(p,p["head"])

    def review(self,p):
        self.step("Software Engineer / QA","Review exact remote PR and edge cases")
        if p.get("feedback") or p.get("repair"):
            self.repair(p)
        pr=self.pr_snapshot(p)
        require(not pr.get("merged"),"PR merged before studio review; owner inspection required.")
        files=self.check_files(p)
        qa=self.ask("Software Engineer / QA","Independently review actual PR source, tests and workflow for defects, edge cases, security and correctness. Return JSON {approve:boolean,summary:string}. Reject unsafe generated code or insufficient tests.",files)
        summary=field(qa,"summary",700)
        self.step("Software Engineer / QA","Post independent QA findings tied to exact commit")
        qa_review=self.dev.write(self.pr_path(p,"/reviews"),"POST",{"event":"COMMENT","commit_id":p["head"],
            "body":"Studio QA role (model review, not separate GitHub identity): "+summary})
        self.event("Software Engineer / QA","review",summary,self.url(p,"/pull/"+str(p["pr"])+"#pullrequestreview-"+str(qa_review["id"])))
        if qa.get("approve") is not True:
            p["feedback"]=summary
            self.s.save(p)
            raise Blocked("QA rejected PR; next cycle will repair on the existing branch.")
        p["qa"]={"head":p["head"],"review":qa_review["id"],"summary":summary}
        self.s.save(p)
        self.phase(p,"awaiting_merge","Independent QA approved remotely verified source; awaiting exact-head CI and Lead.")

    def repair(self,p):
        self.step("Software Engineer","Repair rejected PR on the existing feature branch")
        require(p.get("repairs",0)<3,"Repair limit reached; owner inspection needed.")
        if not p.get("repair"):
            self.pr_snapshot(p)
            change=self.ask("Software Engineer","Correct reviewer findings. Return JSON {files:{README.md,src/main.py,tests/test_main.py},summary}. Keep same CLI project, standard library, no workflows/network or credentials.",{"files":p["files"],"feedback":p["feedback"]})
            p["repair"]={"files":validate_files(change.get("files")),"parent":p["head"],"summary":field(change,"summary",500)}
            require(p["repair"]["files"]!=p["files"],"Repair did not change source.")
            self.s.save(p)
        repair=p["repair"]
        ref=self.path(p,"/git/ref/heads/"+p["branch"])
        current=self.dev.get(ref)["object"]["sha"]
        require(self.dev.get(self.path(p,"/git/ref/heads/"+p["base"]))["object"]["sha"]==p["base_sha"],"Base moved; no repair.")
        if current==repair["parent"]:
            parent=self.dev.get(self.path(p,"/git/commits/"+current))
            tree=self.dev.write(self.path(p,"/git/trees"),"POST",{"base_tree":parent["tree"]["sha"],
              "tree":[{"path":k,"mode":"100644","type":"blob","content":v} for k,v in repair["files"].items()]})
            commit=self.dev.write(self.path(p,"/git/commits"),"POST",{"message":"Fix independently reviewed findings","tree":tree["sha"],"parents":[current]})
            require(self.dev.get(ref)["object"]["sha"]==current,"Feature branch changed; no repair push.")
            self.dev.write(self.path(p,"/git/refs/heads/"+p["branch"]),"PATCH",{"sha":commit["sha"],"force":False})
            current=commit["sha"]
        remote=self.dev.get(self.path(p,"/git/commits/"+current))
        require([x["sha"] for x in remote.get("parents",[])]==[repair["parent"]],"Unexpected repair ancestry.")
        candidate={**p,"files":repair["files"]}
        self.verify_contents(candidate,current)
        p.update(files=repair["files"],head=current,repairs=p.get("repairs",0)+1)
        for key in ("feedback","repair","qa","approval"):p.pop(key,None)
        self.s.save(p)
        self.event("Software Engineer","commit","Reviewed findings repaired; prior approvals invalidated.",self.url(p,"/commit/"+current))

    def ci(self,p,sha,event):
        require(bool(SHA.fullmatch(sha)),"Invalid CI SHA.")
        runs=self.dev.get(self.path(p,"/actions/workflows/studio.yml/runs?event="+event+"&head_sha="+sha+"&per_page=100"))
        matches=[x for x in runs.get("workflow_runs",[]) if x.get("head_sha")==sha and x.get("event")==event
                 and x.get("path","").split("@")[0]==".github/workflows/studio.yml"]
        require(runs.get("total_count",0)<100,"Too many workflow runs; owner inspection needed.")
        if not matches:
            return None
        run=matches[0]
        if run.get("status")!="completed":
            return None
        require(run.get("conclusion")=="success","Required GitHub workflow failed.")
        jobs=self.dev.get(self.path(p,"/actions/runs/"+str(run["id"])+"/jobs?per_page=100"))
        require(jobs.get("total_count",0)<100,"Too many jobs.")
        expected={"test":"success","release":"skipped" if event=="pull_request" else "success"}
        observed={x["name"]:x.get("conclusion") for x in jobs.get("jobs",[]) if x.get("status")=="completed"}
        require(all(observed.get(k)==v for k,v in expected.items()),"Required workflow jobs not successful.")
        if event=="pull_request":
            checks=self.dev.get(self.path(p,"/commits/"+sha+"/check-runs?per_page=100"))
            require(0<checks.get("total_count",0)<100 and all(x.get("head_sha")==sha and x.get("status")=="completed"
                    and x.get("conclusion") in {"success","skipped","neutral"} for x in checks["check_runs"]),"Commit checks missing, pending or failed.")
            require(any(x.get("name")=="test" and x.get("conclusion")=="success" for x in checks["check_runs"]),"Required test check absent.")
            statuses=self.dev.get(self.path(p,"/commits/"+sha+"/status"))
            require(all(x.get("state")=="success" for x in statuses.get("statuses",[])),"Commit status pending or failed.")
        return run

    def wait_ci(self,p,sha,event):
        deadline=time.monotonic()+self.poll_seconds
        while True:
            self.step("Production Engineer","Checking GitHub Actions "+event+" for "+sha[:12])
            run=self.ci(p,sha,event)
            if run:
                self.event("Production Engineer","ci","Exact-commit workflow checks passed.",self.url(p,"/actions/runs/"+str(run["id"])))
                return run
            if time.monotonic()>=deadline:
                raise Blocked("GitHub CI pending; continue the same project next run.")
            time.sleep(min(10,max(0,deadline-time.monotonic())))

    def merge(self,p):
        self.step("Project Lead","Check exact PR and independent QA evidence")
        pr=self.pr_snapshot(p)
        require(p.get("qa",{}).get("head")==p["head"],"QA approval is missing or stale.")
        reviews=self.dev.get(self.pr_path(p,"/reviews?per_page=100"))
        require(len(reviews)<100 and any(r["id"]==p["qa"]["review"] and r["commit_id"]==p["head"] for r in reviews)
                and not any(r.get("state")=="CHANGES_REQUESTED" for r in reviews),"Independent QA review missing or blocking review present.")
        self.wait_ci(p,p["head"],"pull_request")
        if pr.get("merged"):
            require(p.get("approval",{}).get("head")==p["head"],"PR merged without recorded Lead approval; owner inspection required.")
        else:
            files=self.check_files(p)
            if p.get("approval",{}).get("head")!=p["head"]:
                decision=self.ask("Project Lead","Decide whether to approve this exact independently reviewed PR after passed CI. Check actual code and QA report; return JSON {approve:boolean,summary:string}. Reject if any safety, correctness, or maintainability blocker.",{"files":files,"qa":p["qa"]["summary"],"head":p["head"]})
                summary=field(decision,"summary",700)
                if decision.get("approve") is not True:
                    p.update(feedback=summary,phase="review")
                    p.pop("qa",None);p.pop("approval",None)
                    self.s.save(p)
                    raise Blocked("Project Lead declined approval; next cycle will repair and re-review.")
                self.step("Project Lead","Record exact-head approval")
                review=self.dev.write(self.pr_path(p,"/reviews"),"POST",{"event":"COMMENT","commit_id":p["head"],"body":"Studio Project Lead role approval for "+p["head"]+": "+summary})
                p["approval"]={"head":p["head"],"base":p["base_sha"],"review":review["id"]}
                self.s.save(p)
                self.event("Project Lead","review",summary,self.url(p,"/pull/"+str(p["pr"])+"#pullrequestreview-"+str(review["id"])))
            require(self.auto_lead and self.lead,"Lead merge disabled. Owner may merge reviewed PR, or explicitly enable Lead merge.")
            self.step("Project Lead","Recheck exact head/base, reviews and CI before Lead-only merge")
            fresh=self.pr_snapshot(p)
            require(fresh.get("mergeable") is True and not fresh.get("merged"),"PR is not mergeable.")
            require(self.dev.get(self.path(p,"/git/ref/heads/"+p["base"]))["object"]["sha"]==p["base_sha"],"Base moved; no merge.")
            reviews=self.dev.get(self.pr_path(p,"/reviews?per_page=100"))
            require(len(reviews)<100 and any(r["id"]==p["approval"]["review"] and r["commit_id"]==p["head"] for r in reviews)
                    and not any(r.get("state")=="CHANGES_REQUESTED" for r in reviews),"Lead review missing or blocking review present.")
            require(self.ci(p,p["head"],"pull_request"),"CI no longer confirmed.")
            result=self.lead.write(self.pr_path(p,"/merge"),"PUT",{"sha":p["head"],"merge_method":"squash"})
            require(result.get("merged") is True and SHA.fullmatch(result.get("sha","")),"GitHub did not confirm merged PR.")
            pr=self.pr_snapshot(p)
        merged=pr.get("merge_commit_sha","")
        require(pr.get("merged") is True and SHA.fullmatch(merged),"Merged commit not verified.")
        # Ensure only reviewed bytes are used later, not a subsequent main commit.
        self.verify_contents(p,merged)
        p["merge_sha"]=merged
        self.s.save(p)
        self.event("Project Lead","decision","Verified approved PR merged at "+merged,self.url(p,"/pull/"+str(p["pr"])))
        self.phase(p,"deployment","Merge verified; production workflow must publish package.")

    def release(self,p):
        self.wait_ci(p,p["merge_sha"],"push")
        self.step("Production Engineer","Verify published version, tag and package asset digests")
        release=self.dev.get(self.path(p,"/releases/tags/v0.1.0"),missing=True)
        require(release and release.get("draft") is False and release.get("prerelease") is False,"Published release not found.")
        tag=self.dev.get(self.path(p,"/git/ref/tags/v0.1.0"))
        require(tag.get("object",{}).get("sha")==p["merge_sha"] and tag["object"].get("type")=="commit","Release tag is not exact merged SHA.")
        actual={x["name"]:(x["size"],x.get("digest")) for x in release.get("assets",[]) if x.get("state")=="uploaded"}
        require(actual==expected_package(p["files"]["src/main.py"]),"Published artifact digest or size mismatch.")
        p["release"]=self.url(p,"/releases/tag/v0.1.0")
        self.s.save(p)
        self.event("Production Engineer","release","Public/private versioned package verified; CI downloaded and compared published assets.",p["release"])
        self.phase(p,"released","Release complete; no new idea this cycle.")
