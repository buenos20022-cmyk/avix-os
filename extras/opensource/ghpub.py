"""Создать открытый репозиторий на GitHub и выложить в него папку одним коммитом (через API, без git).
ghpub.py ПАПКА ИМЯ "описание" тема1,тема2"""
import base64, json, os, re, sys, time, urllib.request

src, name, desc, topics = sys.argv[1:5]
OWNER = "buenos20022-cmyk"
tok = re.search(r'(github_pat_\w+|gh[pousr]_[A-Za-z0-9]+)',
                open(os.path.expanduser("~/.ssh/github_token"), encoding="utf-8", errors="ignore").read()).group(1)
H = {"Authorization": "token " + tok, "Accept": "application/vnd.github+json", "Content-Type": "application/json"}


def api(method, path, data=None, ok404=False):
    url = path if path.startswith("http") else "https://api.github.com" + path
    r = urllib.request.Request(url, data=json.dumps(data).encode() if data is not None else None,
                               headers=H, method=method)
    for i in range(4):
        try:
            b = urllib.request.urlopen(r, timeout=120).read()
            return json.loads(b) if b else {}
        except urllib.error.HTTPError as e:
            if e.code == 404 and ok404:
                return None
            if e.code in (409, 502, 503) and i < 3:
                time.sleep(3); continue
            raise SystemExit(f"{method} {path}: {e.code} {e.read()[:300]}")


repo = api("GET", f"/repos/{OWNER}/{name}", ok404=True)
if repo is None:
    repo = api("POST", "/user/repos", {"name": name, "description": desc, "private": False,
                                       "auto_init": True, "has_wiki": False})
    print("created", repo["html_url"])
    time.sleep(3)
else:
    print("exists", repo["html_url"], "private =", repo["private"])
    assert not repo["private"]
br = repo.get("default_branch") or "main"
head = api("GET", f"/repos/{OWNER}/{name}/git/ref/heads/{br}")["object"]["sha"]

tree = []
for root, dirs, files in os.walk(src):
    dirs[:] = [d for d in dirs if d not in ("__pycache__", ".git")]
    for f in sorted(files):
        p = os.path.join(root, f)
        rel = os.path.relpath(p, src)
        data = open(p, "rb").read()
        blob = api("POST", f"/repos/{OWNER}/{name}/git/blobs",
                   {"content": base64.b64encode(data).decode(), "encoding": "base64"})
        mode = "100755" if os.access(p, os.X_OK) and not f.endswith((".png", ".py", ".md")) else "100644"
        tree.append({"path": rel.replace(os.sep, "/"), "mode": mode, "type": "blob", "sha": blob["sha"]})
t = api("POST", f"/repos/{OWNER}/{name}/git/trees", {"tree": tree})          # без base_tree: только наши файлы
who = {"name": "AVIX OS", "email": "avix-os@users.noreply.github.com"}
c = api("POST", f"/repos/{OWNER}/{name}/git/commits",
        {"message": f"{name}: first public release (GPL-3.0-or-later), from AVIX OS",
         "tree": t["sha"], "parents": [head], "author": who, "committer": who})
api("PATCH", f"/repos/{OWNER}/{name}/git/refs/heads/{br}", {"sha": c["sha"]})
api("PUT", f"/repos/{OWNER}/{name}/topics", {"names": topics.split(",")})
time.sleep(4)
info = api("GET", f"/repos/{OWNER}/{name}")
listing = api("GET", f"/repos/{OWNER}/{name}/git/trees/{c['sha']}?recursive=1")
n = sum(1 for e in listing["tree"] if e["type"] == "blob")
print(name, "commit", c["sha"][:7], "files", n, "of", len(tree),
      "| license:", (info.get("license") or {}).get("spdx_id"), "| private:", info["private"])
