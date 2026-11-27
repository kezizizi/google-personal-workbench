#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Personal_Workbench 的 Google Drive 命令行工具（WorkBuddy 侧）。

凭据来源：复用本机 Antigravity gdrive 插件已授权的刷新令牌
  %USERPROFILE%\\.gemini\\antigravity\\plugin_data\\gdrive\\token.json
不修改、不回写该文件；每次运行现取 access token，缓存在同目录的 .drive_token 中。

用法：
  python drive_cli.py ls [folder_id]                列出目录内容（默认根）
  python drive_cli.py find <名称> [folder_id]        按名称查找
  python drive_cli.py put <本地文件> <folder_id>     上传（同名则覆盖内容）
  python drive_cli.py mkdir <名称> <父folder_id>     新建文件夹
  python drive_cli.py get <file_id> <本地输出路径>   下载

常用 folder_id（Personal_Workbench 1mHySCWQQks7zSQCG1NIcP9g0t3Pi11wl）：
  00_profile  1cO36M8jodvjgVytvN6GrfSRvSkxW9CWt
  01_state    16PTJJq70Kyf2xMcaumRhp8jMaVRXfGIJ
  02_inbox    1lkAUteWIGTeGQ6l8KIOARafJJANrgXKX
  03_daily_briefs 18JhztkWUH1AumgSzv9QTkvqskpKDXtJn
  04_handoff  1-myY95HYz-TOkHk2l3g3oiJWR65aV3yi
"""
import json, os, sys, tempfile, urllib.request, urllib.parse, datetime

CRED = os.path.expanduser(r"~\.gemini\antigravity\plugin_data\gdrive\token.json")
CACHE = os.path.join(tempfile.gettempdir(), "wb_drive_token.json")
ROOT = "1mHySCWQQks7zSQCG1NIcP9g0t3Pi11wl"
FOLDERS = {
    "00_profile": "1cO36M8jodvjgVytvN6GrfSRvSkxW9CWt",
    "01_state": "16PTJJq70Kyf2xMcaumRhp8jMaVRXfGIJ",
    "02_inbox": "1lkAUteWIGTeGQ6l8KIOARafJJANrgXKX",
    "03_daily_briefs": "18JhztkWUH1AumgSzv9QTkvqskpKDXtJn",
    "04_handoff": "1-myY95HYz-TOkHk2l3g3oiJWR65aV3yi",
}


def _access_token():
    if os.path.exists(CACHE):
        try:
            d = json.load(open(CACHE, encoding="utf-8"))
            exp = datetime.datetime.fromisoformat(d["expiry"])
            if exp > datetime.datetime.now(exp.tzinfo) + datetime.timedelta(minutes=5):
                return d["access_token"]
        except Exception:
            pass
    c = json.load(open(CRED, encoding="utf-8"))
    t = c["token"]
    body = urllib.parse.urlencode({
        "client_id": c["client_id"], "client_secret": c["client_secret"],
        "refresh_token": t["refresh_token"], "grant_type": "refresh_token"}).encode()
    req = urllib.request.Request("https://oauth2.googleapis.com/token", data=body,
                                 headers={"Content-Type": "application/x-www-form-urlencoded"})
    res = json.load(urllib.request.urlopen(req, timeout=60))
    exp = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(seconds=res.get("expires_in", 3600))
    json.dump({"access_token": res["access_token"], "expiry": exp.isoformat()},
              open(CACHE, "w", encoding="utf-8"))
    return res["access_token"]


def api(path, params=None, method="GET", body=None, upload=None):
    tok = _access_token()
    if upload:
        url = "https://www.googleapis.com/upload/drive/v3/" + path + ("?" + urllib.parse.urlencode(params) if params else "")
        data = upload
        ctype = "multipart/related; boundary=" + upload[1]
        data = upload[0]
    else:
        url = "https://www.googleapis.com/drive/v3/" + path + ("?" + urllib.parse.urlencode(params) if params else "")
        data = json.dumps(body).encode() if body is not None else None
        ctype = "application/json"
    req = urllib.request.Request(url, data=data, method=method,
                                 headers={"Authorization": "Bearer " + tok, "Content-Type": ctype})
    with urllib.request.urlopen(req, timeout=180) as r:
        raw = r.read()
    try:
        return json.loads(raw)
    except Exception:
        return raw


def _resolve(folder):
    return FOLDERS.get(folder, folder)


def cmd_ls(folder):
    fid = _resolve(folder or ROOT)
    r = api("files", {"q": f"'{fid}' in parents and trashed = false",
                      "fields": "files(id,name,mimeType,size,modifiedTime)", "pageSize": 200})
    for f in r.get("files", []):
        kind = "DIR " if f["mimeType"].endswith("folder") else "FILE"
        print(f'{kind} {f["name"]}  {f.get("size","-")}  {f.get("modifiedTime","")}  {f["id"]}')


def cmd_find(name, folder):
    fid = _resolve(folder or ROOT)
    q = f"name = '{name}' and trashed = false" + (f" and '{fid}' in parents" if fid else "")
    r = api("files", {"q": q, "fields": "files(id,name,mimeType,parents)", "pageSize": 50})
    for f in r.get("files", []):
        print(f['"{f["name"]}"'], f["id"], f["mimeType"], f.get("parents"))


def cmd_mkdir(name, parent):
    pid = _resolve(parent or ROOT)
    got = api("files", {"q": f"name = '{name}' and '{pid}' in parents and mimeType = 'application/vnd.google-apps.folder' and trashed = false",
                        "fields": "files(id)"}).get("files", [])
    if got:
        print("exists", got[0]["id"]); return
    f = api("files", {"fields": "id,name"}, method="POST",
            body={"name": name, "mimeType": "application/vnd.google-apps.folder", "parents": [pid]})
    print("created", f["id"], f["name"])


def cmd_put(path, folder):
    pid = _resolve(folder or ROOT)
    name = os.path.basename(path)
    got = api("files", {"q": f"name = '{name}' and '{pid}' in parents and trashed = false",
                        "fields": "files(id)"}).get("files", [])
    b = "wbcli" + str(int(datetime.datetime.now().timestamp()))[:10]
    meta = {"name": name, "parents": [pid]}
    raw = open(path, "rb").read()
    body = b""
    body += ("--%s\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n" % b).encode()
    body += json.dumps(meta, ensure_ascii=False).encode("utf-8")
    body += ("\r\n--%s\r\nContent-Type: application/octet-stream\r\n\r\n" % b).encode()
    body += raw
    body += ("\r\n--%s--\r\n" % b).encode()
    if got:
        res = api("files/" + got[0]["id"], {"uploadType": "multipart", "fields": "id,name,webViewLink"},
                  method="PATCH", upload=(body, b))
        print("updated", res["name"], res["id"])
    else:
        res = api("files", {"uploadType": "multipart", "fields": "id,name,webViewLink"},
                  method="POST", upload=(body, b))
        print("created", res["name"], res["id"])


def cmd_get(file_id, out):
    tok = _access_token()
    req = urllib.request.Request("https://www.googleapis.com/drive/v3/files/" + file_id + "?alt=media",
                                 headers={"Authorization": "Bearer " + tok})
    with urllib.request.urlopen(req, timeout=180) as r, open(out, "wb") as w:
        w.write(r.read())
    print("saved", out, os.path.getsize(out))


if __name__ == "__main__":
    a = sys.argv[1:]
    if not a:
        print(__doc__); sys.exit(0)
    c = a[0]
    if c == "ls":
        cmd_ls(a[1] if len(a) > 1 else None)
    elif c == "find":
        cmd_find(a[1], a[2] if len(a) > 2 else None)
    elif c == "mkdir":
        cmd_mkdir(a[1], a[2] if len(a) > 2 else None)
    elif c == "put":
        cmd_put(a[1], a[2] if len(a) > 2 else None)
    elif c == "get":
        cmd_get(a[1], a[2])
    else:
        print(__doc__)
