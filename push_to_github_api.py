# -*- coding: utf-8 -*-
"""用 GitHub REST API 把本地文件推到 repo 的 main 分支（本机没有 git 二进制时用）。

用法：
    set GH_TOKEN=ghp_xxx        (或 GITHUB_TOKEN)
    python push_to_github_api.py            # 只推新增/变更文件，自动建一个 commit
    python push_to_github_api.py --dry      # 只打印会改哪些文件

流程：取 main 当前 commit sha → 建新 tree（base_tree=原树，只覆盖变更文件）→ 建 commit → 更新 ref。
token 只在内存里用，不落盘。
"""
import base64
import hashlib
import json
import os
import sys
import urllib.error
import urllib.request

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

REPO_DIR = os.path.dirname(os.path.abspath(__file__))
OWNER = "JFClimbing"
REPO = "buzhi-climbing-ops"
BRANCH = "main"


def api(path, token, method="GET", payload=None):
    url = "https://api.github.com" + path
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Authorization", "Bearer " + token)
    req.add_header("Accept", "application/vnd.github+json")
    req.add_header("User-Agent", "buzhi-climbing-ops-push-api")
    if data:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, json.loads(r.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")
        try:
            return e.code, json.loads(body)
        except Exception:
            return e.code, {"raw": body[:400]}


def iter_files():
    """要推送的文件：跳过 .git / .auth* / 缓存 / 临时文件。"""
    skip_dirs = {".git", "__pycache__", ".venv", "venv", ".claude", ".idea", ".vscode"}
    skip_names = {"config.json", ".github_token", "github_token.txt", "AGENTS.local.md"}
    for dp, dn, fn in os.walk(REPO_DIR):
        dn[:] = [d for d in dn if d not in skip_dirs and not d.startswith(".auth")]
        for f in fn:
            if f in skip_names or f.startswith(".auth") or f.endswith((".pyc", ".tmp", ".log")):
                continue
            p = os.path.join(dp, f)
            yield os.path.relpath(p, REPO_DIR).replace("\\", "/"), p


def blob_sha(path):
    data = open(path, "rb").read()
    h = hashlib.sha1()
    h.update(b"blob %d\0" % len(data))
    h.update(data)
    return h.hexdigest()


def main():
    dry = "--dry" in sys.argv
    force = "--all" in sys.argv
    token = (os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or "").strip()
    if not token:
        print("请先设置环境变量 GH_TOKEN（GitHub 个人访问令牌，classic，勾 repo）")
        return 2

    code, ref = api(f"/repos/{OWNER}/{REPO}/git/ref/heads/{BRANCH}", token)
    if code != 200:
        print(f"取分支失败 HTTP {code}: {ref}")
        return 3
    head_sha = ref["object"]["sha"]

    code, head = api(f"/repos/{OWNER}/{REPO}/git/commits/{head_sha}", token)
    if code != 200:
        print(f"取 commit 失败 HTTP {code}: {head}")
        return 4
    base_tree = head["tree"]["sha"]

    code, tree = api(f"/repos/{OWNER}/{REPO}/git/trees/{base_tree}?recursive=1", token)
    remote_files = {x["path"]: x.get("sha", "") for x in tree.get("tree", []) if x.get("type") == "blob"}

    new_files, changed = [], []
    for rel, p in iter_files():
        if rel not in remote_files:
            new_files.append(rel)
        elif force or blob_sha(p) != remote_files[rel]:
            changed.append(rel)
    todo = new_files + changed
    print(f"新增 {len(new_files)} 个 / 变更 {len(changed)} 个 / 合计 {len(todo)} 个：")
    for rel in new_files:
        print("   +", rel)
    for rel in changed:
        print("   ~", rel)
    if dry or not todo:
        return 0

    entries = []
    for rel in todo:
        p = os.path.join(REPO_DIR, rel)
        data = open(p, "rb").read()
        code, blob = api(f"/repos/{OWNER}/{REPO}/git/blobs", token, "POST",
                         {"content": base64.b64encode(data).decode("ascii"), "encoding": "base64"})
        if code not in (200, 201):
            print(f"上传 blob 失败 {rel}: {code} {blob}")
            return 5
        entries.append({"path": rel, "mode": "100644", "type": "blob", "sha": blob["sha"]})

    msg = os.environ.get("COMMIT_MSG") or "更新运营数据与报告（2026-12-17）：抖音 12 月抓数 + 30 天导出 + 12 月复盘/文案"
    code, new_tree = api(f"/repos/{OWNER}/{REPO}/git/trees", token, "POST",
                         {"base_tree": base_tree, "tree": entries})
    if code not in (200, 201):
        print(f"建 tree 失败: {code} {new_tree}")
        return 6
    code, commit = api(f"/repos/{OWNER}/{REPO}/git/commits", token, "POST",
                       {"message": msg, "tree": new_tree["sha"], "parents": [head_sha]})
    if code not in (200, 201):
        print(f"建 commit 失败: {code} {commit}")
        return 7
    code, upd = api(f"/repos/{OWNER}/{REPO}/git/refs/heads/{BRANCH}", token, "PATCH",
                    {"sha": commit["sha"], "force": False})
    if code != 200:
        print(f"更新 ref 失败: {code} {upd}")
        return 8
    print("ok，新 commit:", commit["sha"][:10])
    print("https://github.com/%s/%s/commit/%s" % (OWNER, REPO, commit["sha"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
