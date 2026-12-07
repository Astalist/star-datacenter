"""Native Xingtu account, task-accept, direct-media, and publish operations."""
from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import os
import re
import subprocess
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

import requests


CREATOR = "https://creator.douyin.com"
POST_PAGE = CREATOR + "/creator-micro/content/post/video"
DETAIL_PAGE = CREATOR + "/creator-micro/revenue/redirect/order/submission/detail/"
PERFORMANCE_API = "/aweme/v1/commerce/star/mission_square/performance/list/"
PARTICIPATE_API = "/web/api/third_party/star/gw/api/challenge/participate_challenge"
PRE_PARTICIPATE_API = "/web/api/third_party/star/gw/api/challenge/pre_participate_challenge"
VOD_HOST = "vod.bytedanceapi.com"
IMAGE_SERVICE = "jm8ajry58r"
APP_ID = "2906"
TITLE_POOL = [
    "短剧推荐，剧情紧凑又上头",
    "好看的短剧，值得一口气追完",
    "高能短剧，越看越精彩",
]


def response_object(response: requests.Response, action: str) -> dict:
    try:
        payload = response.json()
    except ValueError as error:
        raise RuntimeError(f"{action} 返回非 JSON，HTTP {response.status_code}") from error
    if not isinstance(payload, dict):
        raise RuntimeError(f"{action} 返回了意外的数据格式")
    return payload


def sign_aws4(method: str, service: str, params: dict, body: bytes,
              access_key: str, secret_key: str, session_token: str) -> dict:
    region = "cn-north-1"
    now = datetime.now(timezone.utc)
    amz_date = now.strftime("%Y%m%dT%H%M%SZ")
    day = now.strftime("%Y%m%d")
    canonical_query = "&".join(
        f"{quote(str(key), safe='')}={quote(str(value), safe='')}"
        for key, value in sorted(params.items())
    )
    canonical_headers = f"host:{service}.bytedanceapi.com\nx-amz-date:{amz_date}\n"
    signed_headers = "host;x-amz-date"
    if session_token:
        canonical_headers += f"x-amz-security-token:{session_token}\n"
        signed_headers += ";x-amz-security-token"
    canonical = "\n".join((method, "/", canonical_query, canonical_headers,
                             signed_headers, hashlib.sha256(body).hexdigest()))
    scope = f"{day}/{region}/{service}/aws4_request"
    string_to_sign = "\n".join(("AWS4-HMAC-SHA256", amz_date, scope,
                                 hashlib.sha256(canonical.encode()).hexdigest()))

    def mac(key: bytes, message: str) -> bytes:
        return hmac.new(key, message.encode(), hashlib.sha256).digest()

    key = mac(mac(mac(mac(("AWS4" + secret_key).encode(), day), region), service), "aws4_request")
    signature = hmac.new(key, string_to_sign.encode(), hashlib.sha256).hexdigest()
    authorization = (f"AWS4-HMAC-SHA256 Credential={access_key}/{scope}, "
                    f"SignedHeaders={signed_headers}, Signature={signature}")
    headers = {"Host": f"{service}.bytedanceapi.com", "X-Amz-Date": amz_date,
               "Authorization": authorization, "Content-Type": "application/json"}
    if session_token:
        headers["x-amz-security-token"] = session_token
    return headers


def get_sts(cookies: dict[str, str]) -> tuple[str, str, str, str]:
    if not cookies.get("sessionid") and not cookies.get("sessionid_ss"):
        raise RuntimeError("STS 失败：未找到有效平台登录 Cookie")
    response = requests.get(
        CREATOR + "/web/api/media/upload/auth/v5/",
        params={"aid": "1128", "support_h265": "0", "cookie_enabled": "true",
                "screen_width": "1920", "screen_height": "1080",
                "browser_language": "zh-CN", "browser_platform": "Win32",
                "browser_name": "Mozilla", "browser_version": "5.0",
                "browser_online": "true", "timezone_name": "Etc/GMT-8"},
        cookies=cookies,
        headers={"Referer": POST_PAGE,
                 "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"},
        timeout=15,
    )
    return _credentials_from_sts_payload(response_object(response, "读取发布凭证"))


def _credentials_from_sts_payload(payload: dict) -> tuple[str, str, str, str]:
    if str(payload.get("status_code", 0)) != "0":
        code = payload.get("status_code")
        if str(code) == "8":
            raise RuntimeError("STS 登录失效，平台返回用户未登录")
        raise RuntimeError(f"获取发布凭证失败，平台状态码 {code}")
    credentials = json.loads(payload["auth"])
    token = str(credentials["SessionToken"])
    encoded = token[4:]
    claims = json.loads(base64.b64decode(encoded + "=" * (-len(encoded) % 4)))
    policy = claims.get("PolicyString", {})
    if isinstance(policy, str):
        policy = json.loads(policy or "{}")
    statement = (policy.get("Statement") or [{}])[0]
    condition = statement.get("Condition") or {}
    if isinstance(condition, str):
        condition = json.loads(condition or "{}")
    user_id = str(condition.get("UserId") or "")
    if not user_id:
        raise RuntimeError("登录凭证中没有抖音账号 ID")
    return (str(credentials["AccessKeyID"]), str(credentials["SecretAccessKey"]), token, user_id)


def get_sts_from_browser(browser) -> tuple[str, str, str, str]:
    script = r"""(async()=>{
      const params=new URLSearchParams({aid:'1128',support_h265:'0',cookie_enabled:'true',
        screen_width:'1920',screen_height:'1080',browser_language:'zh-CN',browser_platform:'Win32',
        browser_name:'Mozilla',browser_version:'5.0',browser_online:'true',timezone_name:'Etc/GMT-8'});
      try{
        const response=await fetch('/web/api/media/upload/auth/v5/?'+params.toString(),
          {credentials:'include',cache:'no-store'});
        let payload;
        try{payload=await response.json();}
        catch(e){return JSON.stringify({http_status:response.status,invalid_json:true});}
        return JSON.stringify({http_status:response.status,payload});
      }catch(error){return JSON.stringify({error:String(error)});}
    })()"""
    raw = browser.evaluate(script, await_promise=True, timeout=20)
    try:
        outcome = json.loads(raw or "{}")
    except (TypeError, ValueError) as error:
        raise RuntimeError("读取发布凭证返回了意外的数据格式") from error
    if not isinstance(outcome, dict):
        raise RuntimeError("读取发布凭证返回了意外的数据格式")
    if outcome.get("error"):
        raise RuntimeError("浏览器内读取发布凭证失败：" + str(outcome["error"])[:180])
    payload = outcome.get("payload")
    if not isinstance(payload, dict):
        status = outcome.get("http_status")
        raise RuntimeError(f"读取发布凭证返回非 JSON，HTTP {status}")
    if int(outcome.get("http_status") or 0) >= 400 and str(payload.get("status_code")) == "0":
        raise RuntimeError(f"读取发布凭证失败，HTTP {outcome['http_status']}")
    return _credentials_from_sts_payload(payload)


class CreatorPageUnavailable(RuntimeError):
    def __init__(self):
        super().__init__("抖音创作者中心提示页面暂时无法打开，请刷新或重新登录后再启动上传")


class RiskControlBlocked(RuntimeError):
    def __init__(self, msg="触发平台安全拦截，请暂停该账号/组"):
        super().__init__(msg)


def require_creator_page(browser):
    """检查创作者中心页面是否正常，带 15 秒容错等待，并捕获风控提示。"""
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        text = browser.evaluate(r"""(()=>{
          return (document.body?.innerText||'').trim();
        })()""", timeout=5) or ""

        if "为保护账号安全" in text:
            raise RiskControlBlocked("触发平台安全风控：为保护账号安全，请刷新重试")
        
        # 如果是“页面暂时无法打开”，给它机会重试（修正了这里的 Python 语法错误）
        if text.startswith('页面暂时无法打开') and re.search(r"刷新重试|重新登录", text):
            time.sleep(1.5)
            continue
        
        # 如果拿到了有效文本（说明页面出来了），就返回
        if len(text) > 20:
            return
            
        time.sleep(1)
    raise CreatorPageUnavailable()


def accepted_tasks(browser, wanted_task_ids: list[str] | None = None) -> list[dict]:
    wanted = list(dict.fromkeys(str(value) for value in (wanted_task_ids or []) if value))
    script = r"""(async()=>{
      const wanted=__WANTED__;
      let rows=[], found=new Set(), page=1;
      while(page<=5){
        const r=await fetch('/aweme/v1/commerce/star/mission_square/performance/list/?aid=2906&page='+page+'&limit=50',{credentials:'include'});
        if(r.status===401)return JSON.stringify({auth_invalid:true,http_status:r.status});
        const d=await r.json();
        if(String(d.status_code)==='8')return JSON.stringify({auth_invalid:true,status_code:8});
        const items=d.performance_list||[];
        for(const item of items){const base=item.task_base_info||{}, upload=item.performance_item_upload_info||{};
          const taskId=String(base.task_id||'');
          if(taskId){rows.push({task_id:taskId,name:base.task_name||'',order_id:String(upload.order_id||'')});found.add(taskId);}}
        if(!d.has_more||!items.length||(wanted.length&&wanted.every(id=>found.has(id)))) break;
        page++;
      }
      return JSON.stringify(rows);
    })()""".replace("__WANTED__", json.dumps(wanted, ensure_ascii=False))
    raw = browser.evaluate(script, await_promise=True, timeout=120)
    result = json.loads(raw or "[]")
    if isinstance(result, dict) and result.get("auth_invalid"):
        raise RuntimeError("星图任务列表提示用户未登录")
    if not isinstance(result, list):
        raise RuntimeError("星图任务列表返回格式错误")
    unique = {}
    for item in result:
        task_id = str(item.get("task_id") or "")
        if task_id:
            unique[task_id] = {"task_id": task_id, "name": str(item.get("name") or ""),
                               "order_id": str(item.get("order_id") or "")}
    return list(unique.values())


def _page_accept_fallback(browser) -> bool:
    expression = r"""(()=>{
      const state=window.__vi, author=state&&state.detail&&state.detail.author;
      const status=String(author&&author.join_status||'');
      if(status==='2')return JSON.stringify({accepted:true,status});
      try{state&&state.handleTaskAcceptConfirm&&state.handleTaskAcceptConfirm()}catch(e){}
      try{state&&state.handleAnchorAuthorizeOk&&state.handleAnchorAuthorizeOk()}catch(e){}
      const visible=el=>{const r=el.getBoundingClientRect(),s=getComputedStyle(el);
        return r.width>0&&r.height>0&&s.display!=='none'&&s.visibility!=='hidden';};
      const deny=/取消任务|取消|关闭|返回|不同意|暂不|稍后/;
      const allow=/^(确定|确认|接收任务|预约投稿|参与投稿|我要投稿|接稿|同意|我知道了|继续|授权)$/;
      const dialogs=[...document.querySelectorAll('[role=dialog],.el-message-box__wrapper,.el-message-box,.el-dialog,.semi-modal,.semi-modal-content,.semi-dialog,.douyin-modal,.modal,.dialog,.byte-modal,.arco-modal')].filter(visible);
      const roots=dialogs.length?dialogs:[document.body], candidates=[];
      for(const root of roots)for(const el of root.querySelectorAll('button,[role=button],a,div,span')){
        if(!visible(el))continue;
        const text=(el.innerText||el.textContent||'').replace(/\s+/g,' ').trim();
        if(text.length>20||deny.test(text)||!allow.test(text))continue;
        if(!dialogs.length&&/^(确定|确认|同意|我知道了|继续|授权)$/.test(text))continue;
        if(dialogs.length&&/^(参与投稿|我要投稿|接稿)$/.test(text))continue;
        const tag=(el.tagName||'').toLowerCase(),role=el.getAttribute('role')||'',cls=String(el.className||'').toLowerCase();
        const score=(tag==='button'||tag==='a'||role==='button'?20:0)+(/primary|confirm|submit/.test(cls)?10:0);
        candidates.push({el,text,score});
      }
      candidates.sort((a,b)=>b.score-a.score);
      if(candidates.length){const picked=candidates[0];picked.el.scrollIntoView({block:'center'});picked.el.click();
        return JSON.stringify({clicked:true,text:picked.text,status});}
      return JSON.stringify({clicked:false,status});
    })()"""
    deadline = time.monotonic() + 18
    while time.monotonic() < deadline:
        try:
            result = json.loads(browser.evaluate(expression) or "{}")
        except Exception:
            result = {}
        if result.get("accepted"):
            return True
        if result.get("clicked"):
            time.sleep(1.5)
            continue
        time.sleep(0.75)
    return False


def _find_author_id(value) -> str:
    if isinstance(value, dict):
        author_id = value.get("author_id")
        if author_id:
            return str(author_id)
        for nested in value.values():
            found = _find_author_id(nested)
            if found:
                return found
    elif isinstance(value, list):
        for nested in value:
            found = _find_author_id(nested)
            if found:
                return found
    return ""


def _capture_author_id_response(response, captured_author_ids: list[str]) -> None:
    url = response.url.lower()
    if not any(key in url for key in ("get_author", "questionnaire", "detail")):
        return
    try:
        author_id = _find_author_id(response.json())
    except Exception:
        return
    if author_id and author_id not in captured_author_ids:
        captured_author_ids.append(author_id)


def accept_task(browser, task_id: str, order_id: str = "", *, pre_first: bool = False) -> dict:
    """Open a task in the visible account tab and submit through its signed client."""
    url = DETAIL_PAGE + quote(str(task_id), safe="") + (
        "?from=cash_square&utm_source=creator_center&utm_medium=pc_creator_center&front_source=pc_creator_center"
    )
    captured_author_ids: list[str] = []
    page = browser.page
    on_response = lambda response: _capture_author_id_response(response, captured_author_ids)
    page.on("response", on_response)
    try:
        if url not in page.url:
            page.goto(url, wait_until="domcontentloaded", timeout=30000)

        deadline = time.monotonic() + 60
        identity = ""
        ready = False
        while time.monotonic() < deadline:
            require_creator_page(browser)
            identity = captured_author_ids[0] if captured_author_ids else ""
            if not identity:
                identity = page.evaluate(r"""(()=>{
                  const valid=v=>/^\d{6,}$/.test(String(v||''));
                  const direct=window.__vi&&window.__vi.detail&&window.__vi.detail.author;
                  if(direct){for(const k of ['author_id','id','user_id','userId'])if(valid(direct[k]))return String(direct[k]);}
                  return '';
                })()""") or ""

            ready = page.evaluate("(()=>{const a=window.$$UCALL_APIMAP||{};return !!(a['Request.fetchSec']||a['Request.fetch'])})()")
            if identity and ready:
                break
            page.wait_for_timeout(500)

        if not identity:
            raise RuntimeError("接稿页没有加载任务作者信息")
        if not ready:
            if _page_accept_fallback(page):
                return {"task_id": str(task_id), "order_id": order_id, "author_id": identity}
            raise RuntimeError("接稿页的签名请求客户端未就绪，页面也没有可确认的接稿按钮")

        body = json.dumps({"challenge_id": str(task_id), "author_id": identity}, ensure_ascii=False)
        endpoints = ([PRE_PARTICIPATE_API, PARTICIPATE_API] if pre_first else [PARTICIPATE_API])
        status = None
        for endpoint in endpoints:
            script = f"""Promise.race([(async()=>{{
              const api=window.$$UCALL_APIMAP||{{}}, send=api['Request.fetchSec']||api['Request.fetch'];
              if(!send)return JSON.stringify({{sent:false,error:'signed_client_unavailable'}});
              try{{const response=await send({{url:{json.dumps(endpoint)},method:'POST',data:JSON.parse({json.dumps(body)}),
                headers:{{'Content-Type':'application/json','x-login-source':1,'agw-js-conv':'str'}},withCredentials:true}});
                return JSON.stringify({{sent:true,result:response}});
              }}catch(error){{
                if(error&&error.data&&error.data.base_resp&&error.data.base_resp.status_code===0)
                  return JSON.stringify({{sent:true,result:error.data}});
                let errStr='';try{{errStr=JSON.stringify(error);}}catch(e){{errStr=String(error);}}
                return JSON.stringify({{sent:true,error:errStr,status:error&&error.status}});
              }}
              }})(),new Promise(resolve=>setTimeout(()=>resolve(JSON.stringify({{sent:false,error:'request_timeout'}})),55000))])"""
            raw = page.evaluate(script)
            outcome = json.loads(raw or "{}")
            if not outcome.get("sent"):
                raise RuntimeError("接稿请求没有发出，页面签名客户端尚未就绪")
            if outcome.get("error"):
                message = str(outcome["error"])
                if re.search(r"status.?code.?['\"]?\s*[:=]\s*8", message, re.I) or "未登录" in message:
                    raise RuntimeError("接稿接口提示用户未登录")
                raise RuntimeError("接稿请求失败：" + message[:180])
            result = outcome.get("result") or {}
            status = result.get("status_code") if isinstance(result, dict) else None
            status_msg = result.get("status_msg", "") if isinstance(result, dict) else ""
            order_id = result.get("order_id", order_id) if isinstance(result, dict) else order_id
            if status is None and isinstance(result, dict):
                nested = result.get("base_resp") or result.get("data") or result.get("result") or {}
                if isinstance(nested, dict):
                    status = nested.get("status_code")
                    status_msg = nested.get("status_message") or nested.get("status_msg") or status_msg
                    order_id = result.get("order_id") or nested.get("order_id") or order_id
            if status == 8:
                raise RuntimeError("接稿接口提示用户未登录")
            if status == 0:
                break
            if endpoint == endpoints[-1]:
                if not _page_accept_fallback(page):
                    raise RuntimeError(f"平台拒绝接稿，状态码 {status} {status_msg}".strip())
                break
        if status is None and not _page_accept_fallback(page):
            raise RuntimeError("接稿请求没有明确回执，页面上也没有可确认的接稿按钮")
        return {"task_id": str(task_id), "order_id": order_id, "author_id": identity}
    finally:
        page.remove_listener("response", on_response)


def _signing_request(service: str, action: str, version: str, params: dict,
                     body: bytes, credentials: tuple[str, str, str, str], method: str = "GET") -> dict:
    access_key, secret_key, token, _ = credentials
    query = {"Action": action, "Version": version, **params}
    return sign_aws4(method, service, query, body, access_key, secret_key, token)


def _upload_payload(host: str, store_uri: str, authorization: str,
                    path: Path, content_type: str, timeout: int) -> None:
    checksum = 0
    with path.open("rb") as source:
        while chunk := source.read(1024 * 1024):
            checksum = binascii.crc32(chunk, checksum)
    headers = {"Authorization": authorization, "Content-Type": content_type,
               "Content-Crc32": f"{checksum & 0xffffffff:08x}",
               "Content-Length": str(path.stat().st_size)}
    for attempt in range(1, 4):
        try:
            with path.open("rb") as source:
                response = requests.post(f"https://{host}/upload/v1/{store_uri}",
                                         data=source, headers=headers, timeout=timeout)
            try:
                code = response.json().get("code")
            except ValueError:
                code = None
            if response.status_code in (200, 204) and code == 2000:
                return
            if attempt == 3:
                raise RuntimeError(f"素材直传失败，HTTP {response.status_code}，返回码 {code}")
        except requests.RequestException as error:
            if attempt == 3:
                raise RuntimeError(f"素材直传网络失败：{type(error).__name__}") from error
        time.sleep(attempt)


def upload_video(credentials: tuple[str, str, str, str], path: Path) -> str:
    user_id = credentials[3]
    params = {"SpaceName": "aweme", "FileType": "video", "FileSize": str(path.stat().st_size),
              "IsInner": "1", "app_id": APP_ID, "user_id": user_id,
              "s": os.urandom(4).hex()}
    headers = _signing_request("vod", "ApplyUploadInner", "2020-11-19", params, b"", credentials)
    response = requests.get(f"https://{VOD_HOST}/", params={"Action": "ApplyUploadInner",
                          "Version": "2020-11-19", **params}, headers=headers, timeout=20)
    applied = response_object(response, "申请视频上传")
    if applied.get("ResponseMetadata", {}).get("Error"):
        raise RuntimeError("平台未分配视频上传空间")
    node = applied["Result"]["InnerUploadAddress"]["UploadNodes"][0]
    store = node["StoreInfos"][0]
    _upload_payload(node["UploadHost"], store["StoreUri"], store["Auth"], path,
                    "application/octet-stream", 600)
    time.sleep(3)
    body = json.dumps({"SpaceName": "aweme", "SessionKey": node["SessionKey"],
                       "Functions": [{"Name": "GetMeta"},
                                     {"Name": "Snapshot", "Input": {"SnapshotTime": 0}}]},
                      separators=(",", ":")).encode()
    params = {"SpaceName": "aweme", "app_id": APP_ID}
    headers = _signing_request("vod", "CommitUploadInner", "2020-11-19", params, body,
                               credentials, "POST")
    response = requests.post(f"https://{VOD_HOST}/",
                             params={"Action": "CommitUploadInner", "Version": "2020-11-19", **params},
                             data=body, headers=headers, timeout=60)
    committed = response_object(response, "确认视频上传")
    if committed.get("ResponseMetadata", {}).get("Error"):
        raise RuntimeError("平台未能确认视频已完整上传")
    parts = [item for item in committed.get("Result", {}).get("Results", []) if isinstance(item, dict)]
    details = next((item.get("VideoMeta") for item in parts if item.get("VideoMeta")), {})
    duration = details.get("Duration") if isinstance(details, dict) else None
    if not duration:
        raise RuntimeError("平台返回视频时长为零，不能发布")
    return str(next((item.get("Vid") for item in parts if item.get("Vid")), None) or node["Vid"])


def _cover_file(video: Path, ffmpeg: str, ffprobe: str, horizontal: bool) -> Path:
    probe = subprocess.run([ffprobe, "-v", "quiet", "-print_format", "json", "-select_streams",
                           "v:0", "-show_streams", str(video)], capture_output=True,
                          timeout=15, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    streams = json.loads(probe.stdout or b"{}").get("streams", [])
    stream = next((row for row in streams if row.get("width") and row.get("height")), None)
    if not stream:
        raise RuntimeError("读取视频尺寸失败，不能制作封面")
    width, height = int(stream["width"]), int(stream["height"])
    aspect = 4 / 3 if horizontal else 3 / 4
    if width / height > aspect:
        crop_w, crop_h = round(height * aspect), height
    else:
        crop_w, crop_h = width, round(width / aspect)
    crop_x = max(0, (width - crop_w) // 2)
    crop_y = 0 if horizontal else max(0, (height - crop_h) // 2)
    out_w, out_h = (960, 720) if horizontal else (720, 960)
    fd, target_name = __import__("tempfile").mkstemp(prefix="star-cover-", suffix=".jpg")
    os.close(fd)
    target = Path(target_name)
    filter_expr = f"crop={crop_w}:{crop_h}:{crop_x}:{crop_y},scale={out_w}:{out_h}"
    result = subprocess.run([ffmpeg, "-y", "-ss", "0", "-i", str(video), "-frames:v", "1",
                             "-vf", filter_expr, "-f", "image2", str(target)],
                            capture_output=True, timeout=45,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if result.returncode or not target.is_file() or target.stat().st_size == 0:
        target.unlink(missing_ok=True)
        raise RuntimeError("视频封面提取失败")
    return target


def upload_cover(credentials: tuple[str, str, str, str], cover: Path) -> str:
    params = {"ServiceId": IMAGE_SERVICE, "app_id": APP_ID,
              "user_id": credentials[3], "s": os.urandom(4).hex()}
    headers = _signing_request("imagex", "ApplyImageUpload", "2018-08-01", params,
                               b"", credentials)
    response = requests.get("https://imagex.bytedanceapi.com/",
                            params={"Action": "ApplyImageUpload", "Version": "2018-08-01", **params},
                            headers=headers, timeout=20)
    applied = response_object(response, "申请封面上传")
    if not response.ok or applied.get("ResponseMetadata", {}).get("Error"):
        raise RuntimeError("平台未能创建封面上传任务")
    result = applied.get("Result", {})
    inner = result.get("InnerUploadAddress", {}).get("UploadNodes", [])
    address = result.get("UploadAddress", {})
    if inner:
        node = inner[0]
        host = node.get("UploadHost") or "tos-d-x-lq.bytedancevod.com"
        session = node.get("SessionKey") or address.get("SessionKey", "")
        stores = node.get("StoreInfos", [])
    else:
        hosts = address.get("UploadHosts", [])
        host = hosts[0] if hosts else "tos-d-x-lq.bytedancevod.com"
        session = address.get("SessionKey", "")
        stores = address.get("StoreInfos", [])
    if not stores:
        raise RuntimeError("封面上传任务没有返回存储地址")
    content_type = "image/jpeg"
    _upload_payload(host, stores[0]["StoreUri"], stores[0]["Auth"], cover,
                    content_type, 90)
    body = json.dumps({"SessionKey": session}, separators=(",", ":")).encode()
    commit_params = {"ServiceId": IMAGE_SERVICE}
    commit_headers = _signing_request("imagex", "CommitImageUpload", "2018-08-01",
                                      commit_params, body, credentials, "POST")
    response = requests.post("https://imagex.bytedanceapi.com/",
                             params={"Action": "CommitImageUpload", "Version": "2018-08-01",
                                     **commit_params}, data=body, headers=commit_headers, timeout=45)
    committed = response_object(response, "确认封面上传")
    try:
        return str(committed["Result"]["Results"][0]["Uri"])
    except (KeyError, IndexError, TypeError) as error:
        raise RuntimeError("平台未返回已保存封面的地址") from error


def _caption(title: str, tags: list[str]) -> tuple[str, list[dict]]:
    normalized = " ".join(title.split()).strip()
    text = normalized
    extras = []
    cursor = len(normalized) + 1
    for raw in tags:
        tag = str(raw).strip().lstrip("#")
        if not tag:
            continue
        chunk = "#" + tag
        text += " " + chunk
        extras.append({"hashtag_name": tag, "type": 1, "start": cursor, "end": cursor + len(chunk)})
        cursor += len(chunk) + 1
    return text, extras


def publish_video(browser, video_id: str, vertical_uri: str, horizontal_uri: str,
                  title: str, order_id: str, duration: int, *,
                  tags: list[str], declaration: str = "aigc") -> dict:
    title = " ".join(str(title).split()).strip()[:30].rstrip("-_ ，,。；;：:｜")
    caption, extras = _caption(title, tags)
    creation_id = uuid.uuid4().hex[:8] + str(int(time.time() * 1000))
    cover = {"cover_text_uri": None, "cover_text": None, "poster": vertical_uri,
             "poster_delay": 0, "cover_optimized_uri": "", "cover_tools_extend_info": "{}",
             "cover_tools_info": "{}"}
    if vertical_uri:
        cover.update(custom_cover_image_width=720, custom_cover_image_height=960)
    if horizontal_uri:
        cover.update(horizontal_custom_cover_image_uri=horizontal_uri,
                     horizontal_cover_tsp=0, horizontal_custom_cover_image_width=960,
                     horizontal_custom_cover_image_height=720)
    body = {"item": {"common": {"text": caption, "caption": "", "item_title": title,
                                  "activity": "[]", "text_extra": json.dumps(extras, ensure_ascii=False),
                                  "challenges": "[]", "mentions": "[]", "hashtag_source": "",
                                  "hot_sentence": "", "interaction_stickers": "[]", "visibility_type": 0,
                                  "download": 1, "timing": 0, "creation_id": creation_id,
                                  "media_type": 4, "video_id": video_id, "music_source": 0,
                                  "music_id": None},
                   "cover": cover, "mix": {}, "star": {"order_id": order_id} if order_id else {},
                   "declare": {"user_declare_info": json.dumps({"choose_value": declaration})} if declaration else {},
                   "selected_member": {"is_selected_member_video": False},
                   "chapter": {"chapter": '{"chapter_abstract":"","chapter_details":[],"chapter_type":0}'},
                   "anchor": {}, "sync": {"should_sync": False, "sync_to_toutiao": 0},
                   "open_platform": {}, "assistant": {"is_preview": 0, "is_post_assistant": 1}}}
    poll = {"resource_list": [{"type": 2, "video_id": video_id, "duration": int(duration), "cover_uri": ""}],
            "source": 1, "is_redetect": False}
    script = f"""(async()=>{{
      const timeout=async(url,body,ms)=>{{const ctrl=new AbortController(),id=setTimeout(()=>ctrl.abort(),ms);
        try{{const r=await fetch(url,{{method:'POST',credentials:'include',headers:{{'Content-Type':'application/json'}},body:JSON.stringify(body),signal:ctrl.signal}});
          const text=await r.text();let data=null;try{{data=JSON.parse(text)}}catch{{}}
          return {{http_status:r.status,http_ok:r.ok,request_sent:true,body_length:text.length,
            body_preview:text.slice(0,400).replace(/[\\r\\n\\t]+/g,' '),data}};
        }}catch(e){{return {{request_sent:true,error:String(e)}}}}finally{{clearTimeout(id)}}}};
      const detection=await timeout('/aweme/v1/post_assistant/fast_detect/poll',{json.dumps(poll,ensure_ascii=False)},18000);
      const create=await timeout('/web/api/media/aweme/create_v2/',{json.dumps(body,ensure_ascii=False)},30000);
      return JSON.stringify({{detection,create}});
    }})()"""
    raw = browser.evaluate(script, await_promise=True, timeout=65)
    try:
        result = json.loads(raw or "{}")
    except ValueError as error:
        raise RuntimeError("发布确认数据格式无效") from error
    response = result.get("create") or {}
    payload = response.get("data")
    if isinstance(payload, dict):
        payload.setdefault("_http", {key: value for key, value in response.items() if key != "data"})
        result["create"] = payload
        if payload.get("status_code") == 8:
            raise RuntimeError("发布接口提示用户未登录")
    else:
        result["create"] = {"error": response.get("error", "empty_response"),
                             "_http": {key: value for key, value in response.items() if key != "data"}}
    return result


def classify_publish(result: dict) -> str:
    create = result.get("create") or {}
    if create.get("status_code") == 0:
        return "success"
    if "status_code" in create:
        return "failure"
    metadata = create.get("_http") or {}
    if metadata.get("request_sent") is False:
        return "failure"
    return "uncertain"


def make_covers(video: Path, binaries: dict) -> tuple[Path, Path]:
    vertical = _cover_file(video, binaries["ffmpeg"], binaries["ffprobe"], False)
    try:
        horizontal = _cover_file(video, binaries["ffmpeg"], binaries["ffprobe"], True)
    except BaseException:
        vertical.unlink(missing_ok=True)
        raise
    return vertical, horizontal
