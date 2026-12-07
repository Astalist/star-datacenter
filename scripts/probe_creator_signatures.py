#!/usr/bin/env python3
"""Compare creator.douyin.com request signatures without submitting POSTs.

Uses one paused account profile, owns its profile lease and Edge process, and
fails every POST at CDP Fetch's Request stage. No task is accepted or published.
Only sanitized metadata is printed; no cookies, request bodies, or signatures.
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import importlib.util
import io
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
import types
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

import psutil
import requests
import websocket

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import group_manager
from run_datacenter_upload import scan_module

TARGETS = {
    "accept_pre": "/web/api/third_party/star/gw/api/challenge/pre_participate_challenge",
    "accept_commit": "/web/api/third_party/star/gw/api/challenge/participate_challenge",
    "publish_poll": "/aweme/v1/post_assistant/fast_detect/poll",
    "publish_commit": "/web/api/media/aweme/create_v2/",
}
CANARY = "/__signature_probe_canary__"
CREATOR = "https://creator.douyin.com"
UPLOAD_PROJECT = Path("C:/Users/admin/Desktop/星图上传系统_换机包_20261010")
TRACE_INIT = r"""(()=>{
  window.__sigProbeTraces = [];
  window.__sigProbeInstalls = [];
  let serial = 0;
  function record(kind, id, url) {
    try {
      var u = new URL(String(url), location.href);
      if (!/pre_participate_challenge|participate_challenge|fast_detect\/poll|aweme\/create_v2/.test(u.pathname)) return;
      window.__sigProbeTraces.push({kind:kind, layer:id, path:u.pathname,
        query_keys:Array.from(u.searchParams.keys()), has_a_bogus:u.searchParams.has('a_bogus')});
    } catch(e) {}
  }
  function instrument(owner, key, kind, urlArg) {
    let initial = owner[key], current;
    let descriptor = Object.getOwnPropertyDescriptor(owner, key);
    if (descriptor && !descriptor.configurable) return;
    function wrap(fn) {
      if (typeof fn !== 'function') return fn;
      let id = ++serial;
      window.__sigProbeInstalls.push({kind:kind, layer:id, stack:String(new Error().stack||'')});
      return function() {
        let value = arguments[urlArg];
        if (kind === 'fetch' && value && value.url) value = value.url;
        record(kind, id, value);
        return fn.apply(this, arguments);
      };
    }
    current = wrap(initial);
    Object.defineProperty(owner, key, {configurable:true, enumerable:true,
      get:function(){return current}, set:function(fn){current=wrap(fn)}});
  }
  instrument(window, 'fetch', 'fetch', 0);
  instrument(XMLHttpRequest.prototype, 'open', 'xhr', 1);
})();"""


def account_config(account_id: str):
    group_manager.environment()
    db = group_manager.database()
    try:
        with db.cursor() as cursor:
            cursor.execute(
                "SELECT b.account_id,b.profile_path,b.expected_user_id,"
                "g.desired_running,g.run_state FROM account_login_binding b "
                "JOIN account_info a ON a.account_id=b.account_id "
                "JOIN account_upload_group g ON g.id=a.account_group "
                "WHERE b.account_id=%s AND g.deleted=0", (account_id,)
            )
            row = cursor.fetchone()
        if not row or not row["profile_path"]:
            raise RuntimeError("账号或登录态目录不存在")
        if row["desired_running"] or row["run_state"] not in ("stopped", "paused"):
            raise RuntimeError("账号分组仍在上传，停止探测")
        return row
    finally:
        db.close()


def edge_owners(profile: Path):
    wanted = str(profile).replace("/", "\\").casefold()
    result = []
    for process in psutil.process_iter(["pid", "name", "cmdline"]):
        try:
            if "msedge" not in (process.info["name"] or "").casefold():
                continue
            args = process.info["cmdline"] or []
            if any(wanted in arg.replace("/", "\\").casefold() for arg in args):
                result.append(process)
        except (psutil.AccessDenied, psutil.NoSuchProcess):
            pass
    return result


def unused_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class Cdp:
    def __init__(self, ws_url: str):
        self.ws_url = ws_url
        self.ws = websocket.create_connection(ws_url, timeout=8, suppress_origin=True)
        self.ws.settimeout(1)
        self.lock = threading.Lock()
        self.pending = {}
        self.next_id = 1
        self.running = True
        self.captures = []
        self.reads = []
        self.navigations = []
        self.main_frame_id = None
        self.acks = {}
        self.armed = False
        self.thread = threading.Thread(target=self.receive, daemon=True)
        self.thread.start()

    def command(self, method, params=None, timeout=15, wait=True, ack_tag=None):
        event = threading.Event()
        with self.lock:
            number = self.next_id
            self.next_id += 1
            self.pending[number] = [event, None, ack_tag]
            self.ws.send(json.dumps({"id": number, "method": method, "params": params or {}}))
        if not wait:
            return number
        if not event.wait(timeout):
            raise RuntimeError(f"CDP timeout: {method}")
        with self.lock:
            entry = self.pending.pop(number)
        reply = entry[1]
        if "error" in reply:
            raise RuntimeError(f"CDP error: {method}: {reply['error'].get('message')}")
        return reply.get("result") or {}

    def receive(self):
        while self.running:
            try:
                msg = json.loads(self.ws.recv())
            except websocket.WebSocketTimeoutException:
                continue
            except Exception:
                break
            if "id" in msg:
                with self.lock:
                    entry = self.pending.get(msg["id"])
                    if entry:
                        entry[1] = msg
                        if entry[2]:
                            self.acks[entry[2]] = "error" not in msg
                        entry[0].set()
                continue
            if msg.get("method") in ("Network.requestWillBeSent", "Network.responseReceived", "Page.frameNavigated", "Page.navigatedWithinDocument"):
                event = msg.get("params") or {}
                kind = msg["method"].split(".", 1)[1]
                frame_id = event.get("frameId") or (event.get("frame") or {}).get("id")
                if self.main_frame_id and frame_id != self.main_frame_id:
                    continue
                if kind in ("requestWillBeSent", "responseReceived") and event.get("type") != "Document":
                    continue
                url = ((event.get("request") or {}).get("url") or
                       (event.get("response") or {}).get("url") or
                       (event.get("frame") or {}).get("url") or event.get("url") or "")
                if url:
                    path = re.sub(r"\d{8,}", "[id]", urlsplit(url).path)
                    item = {"event": kind, "path": path}
                    if kind == "responseReceived":
                        item["status"] = (event.get("response") or {}).get("status")
                    if kind == "requestWillBeSent" and event.get("redirectResponse"):
                        item["redirect_status"] = event["redirectResponse"].get("status")
                    self.navigations.append(item)
                    self.navigations = self.navigations[-60:]
                continue
            if msg.get("method") != "Fetch.requestPaused":
                continue
            event = msg["params"]
            request = event["request"]
            method = request["method"].upper()
            tag = None
            if method == "POST":
                url = request["url"]
                path = urlsplit(url).path
                tag = next((key for key, value in TARGETS.items() if path == value), None)
                if path == CANARY:
                    tag = "canary"
                if tag:
                    self.captures.append({
                        "tag": tag, "url": url, "headers": request.get("headers") or {},
                        "post_data": request.get("postData") or "", "time": int(time.time()),
                    })
                # Fail ALL POSTs, including incidental page requests.
                self.command("Fetch.failRequest", {
                    "requestId": event["requestId"], "errorReason": "BlockedByClient",
                }, wait=False, ack_tag=tag)
            else:
                if method == "GET" and urlsplit(request["url"]).path == "/aweme/v1/creator/user/info/":
                    query = parse_qs(urlsplit(request["url"]).query)
                    self.reads.append({"query_keys": sorted(query), "has_a_bogus": "a_bogus" in query})
                self.command("Fetch.continueRequest", {"requestId": event["requestId"]}, wait=False)

    def evaluate(self, expression, timeout=18):
        result = self.command("Runtime.evaluate", {
            "expression": expression, "returnByValue": True, "awaitPromise": True,
        }, timeout=timeout)
        if result.get("exceptionDetails"):
            return "js_exception"
        return (result.get("result") or {}).get("value")

    def close(self):
        self.running = False
        try:
            self.ws.close()
        except Exception:
            pass


def load_signers():
    # Load only the third-party modules we need; its package initializer pulls
    # mobile dependencies unrelated to these creator web requests.
    folder = ROOT / ".tools/signature-research/douyin-sign-/sign"
    if not folder.is_dir():
        return None
    pkg = types.ModuleType("sign")
    pkg.__path__ = [str(folder)]
    sys.modules["sign"] = pkg
    from sign import bogus, websign, abogus
    return bogus, websign, abogus


def check_a_bogus(value, unsigned_query, ua, abogus):
    """Compare deterministic fields inside the randomized A-Bogus envelope."""
    if len(value) % 4 or "=" in value.rstrip("="):
        return {"decoded": False}
    params_hash = abogus._sm3_sum(abogus._sm3_sum_str(unsigned_query + "cus"))
    suffix_hash = abogus._sm3_sum(abogus._sm3_sum_str("cus"))
    ua_rc4 = abogus._rc4(bytes([0, 1, 14]), ua.encode("utf-8"))
    ua_hash = abogus._sm3_sum(abogus._raw_encode(ua_rc4, abogus.SHIFT_S3).encode("latin-1"))
    variants = []
    for alphabet_name in ("SHIFT_S4", "SHIFT_S3"):
        table = getattr(abogus, alphabet_name)
        if any(ch not in table for ch in value.rstrip("=")):
            continue
        raw = bytearray()
        for offset in range(0, len(value), 4):
            indexes = [table.index(ch) if ch != "=" else 0 for ch in value[offset:offset + 4]]
            n = (indexes[0] << 18) | (indexes[1] << 12) | (indexes[2] << 6) | indexes[3]
            raw.extend(((n >> 16) & 255, (n >> 8) & 255, n & 255))
        for prefix_size in (4, 8, 12, 16):
            payload = abogus._rc4(bytes([121]), bytes(raw[prefix_size:]))
            if len(payload) < 45:
                continue
            env_length = payload[40] | (payload[41] << 8)
            stamp_ms = (payload[39] << 40) | (payload[38] << 32) | (payload[1] << 24) | (payload[11] << 16) | (payload[21] << 8) | payload[26]
            candidate = {
                "alphabet": alphabet_name, "prefix_bytes": prefix_size,
                "payload_shape_match": len(payload) >= 45 + env_length,
                "query_hash_match": (payload[7], payload[18]) == (params_hash[21], params_hash[22]),
                "suffix_hash_match": (payload[8], payload[19]) == (suffix_hash[21], suffix_hash[22]),
                "ua_hash_match": (payload[10], payload[20]) == (ua_hash[21], ua_hash[22]),
                "timestamp_within_20_seconds": abs(stamp_ms / 1000 - time.time()) < 20,
            }
            variants.append(candidate)
    if not variants:
        return {"encoded_format_decoded": False}
    fields = ("payload_shape_match", "query_hash_match", "suffix_hash_match",
              "ua_hash_match", "timestamp_within_20_seconds")
    full = [variant for variant in variants if all(variant[field] for field in fields)]
    return {"encoded_format_decoded": True, "candidate_variants_tested": len(variants),
            "library_structure_match": any(v["payload_shape_match"] and v["timestamp_within_20_seconds"] for v in variants),
            "query_hash_match": any(v["query_hash_match"] for v in variants),
            "suffix_hash_match": any(v["suffix_hash_match"] for v in variants),
            "ua_hash_match": any(v["ua_hash_match"] for v in variants),
            "full_match": bool(full)}


def comparison(capture, ua, signers):
    parsed = urlsplit(capture["url"])
    fields = parse_qs(parsed.query, keep_blank_values=True)
    headers = {key.lower(): value for key, value in capture["headers"].items()}
    sign_keys = [key for key in fields if "bogus" in key.lower() or "sign" in key.lower()]
    sign_headers = [key for key in headers if "bogus" in key or "sign" in key or "secsdk" in key]
    result = {"query_keys": sorted(fields), "signature_query_keys": sorted(sign_keys),
              "signature_header_names": sorted(sign_headers), "candidate": {}}
    if not signers:
        result["candidate"]["library"] = "unavailable"
        return result
    bogus, websign, abogus = signers
    parts = [p for p in parsed.query.split("&") if p]
    if "X-Bogus" in fields:
        value = fields["X-Bogus"][0]
        unsigned = "&".join(p for p in parts if p.split("=", 1)[0] != "X-Bogus")
        matches = []
        for stamp in range(capture["time"] - 10, capture["time"] + 11):
            for body in ("", capture["post_data"]):
                if bogus.Signer._x_bogus(unsigned, ua, stamp, body) == value:
                    matches.append({"timestamp_offset": stamp - capture["time"], "body": bool(body)})
        result["candidate"]["X-Bogus"] = "match" if matches else "mismatch"
        if matches:
            result["candidate"]["X-Bogus_detail"] = matches[0]
    if "x-secsdk-web-signature" in fields:
        value = fields["x-secsdk-web-signature"][0]
        unsigned = "&".join(p for p in parts if p.split("=", 1)[0] != "x-secsdk-web-signature")
        uifid = (fields.get("uifid") or [headers.get("uifid")])[0]
        stamp = (fields.get("timestamp") or [None])[0]
        if uifid and stamp:
            digest = hashlib.md5(f"{uifid}_{stamp}_{websign.SALT}_{websign.canonical_query(unsigned)}".encode()).hexdigest()
            result["candidate"]["x-secsdk-web-signature"] = "match" if digest == value else "mismatch"
        else:
            result["candidate"]["x-secsdk-web-signature"] = "missing_uifid_or_timestamp"
    if "a_bogus" in fields:
        unsigned = "&".join(p for p in parts if p.split("=", 1)[0] != "a_bogus")
        raw_value = next(p.split("=", 1)[1] for p in parts if p.startswith("a_bogus="))
        value = unquote(raw_value)  # parse_qs would turn a literal '+' into a space.
        checked = check_a_bogus(value, unsigned, ua, abogus)
        if not checked["encoded_format_decoded"]:
            checked["format"] = {"length": len(value), "length_mod_4": len(value) % 4,
                                 "invalid_chars": sum(ch not in abogus.SHIFT_S4 for ch in value),
                                 "invalid_codepoints": sorted({ord(ch) for ch in value if ch not in abogus.SHIFT_S4})}
        result["candidate"]["a_bogus"] = checked
    if not result["candidate"]:
        result["candidate"]["library"] = "no_matching_signature_field"
    return result


def test_post(cdp, tag, expression, ua, signers):
    before = len(cdp.captures)
    js_result = cdp.evaluate(expression, timeout=25)
    for _ in range(40):
        captures = [c for c in cdp.captures[before:] if c["tag"] == tag]
        if captures and cdp.acks.get(tag):
            break
        time.sleep(0.1)
    else:
        captures = [c for c in cdp.captures[before:] if c["tag"] == tag]
    return {"captured": bool(captures), "blocked_before_send": cdp.acks.get(tag, False),
            "js_result": str(js_result)[:80] if not captures else "intercepted",
            "signature": comparison(captures[-1], ua, signers) if captures else None}


def page_signing_surface(cdp):
    return cdp.evaluate("""(()=>{
      let names=Object.getOwnPropertyNames(window).filter(k=>/acrawl|secsdk|ucall|sign|bdms|bogus|mstoken/i.test(k)).slice(0,60);
      let crawler=window.byted_acrawler || window._byted_acrawler;
      let methods=crawler ? Object.getOwnPropertyNames(crawler).filter(k=>typeof crawler[k]==='function').slice(0,30) : [];
      let sdk=window.secsdk;
      let sdkKeys=sdk && (typeof sdk==='object'||typeof sdk==='function') ? Object.getOwnPropertyNames(sdk).slice(0,60) : [];
      let bdms=window.bdms;
      let bdmsKeys=bdms && (typeof bdms==='object'||typeof bdms==='function') ? Object.getOwnPropertyNames(bdms).slice(0,60) : [];
      let runtime=window.SDKRuntime;
      let strategies=runtime && runtime.require ? runtime.require('strategy') : null;
      let strategyKeys=Object.keys((strategies&&strategies.strategy)||{}).slice(0,30);
      let strategyMeta=strategyKeys.map(k=>({key:k,
        body_keys:Object.keys(strategies.strategy[k].body||{}).slice(0,30),
        config_keys:Object.keys(strategies.strategy[k].config||{}).slice(0,30),
        extension_keys:Object.keys(strategies.strategy[k].extensionTools||{}).slice(0,30)}));
      let resources=performance.getEntriesByType('resource').map(e=>e.name).filter(x=>/security-secsdk|sdk-glue|bdms|security\\/web/i.test(x)).slice(0,30);
      let scripts=performance.getEntriesByType('resource').filter(e=>e.initiatorType==='script').map(e=>e.name).concat(Array.from(document.scripts).map(e=>e.src)).filter(Boolean);
      let api=window.$$UCALL_APIMAP || {};
      return {globals:names,crawler_methods:methods,
        secsdk_type:typeof sdk,secsdk_keys:sdkKeys,
        secsdk_methods:sdkKeys.filter(k=>typeof sdk[k]==='function'),
        bdms_type:typeof bdms,bdms_keys:bdmsKeys,
        bdms_methods:bdmsKeys.filter(k=>typeof bdms[k]==='function'),
        sdk_runtime_modules:runtime&&runtime.module?Object.keys(runtime.module).slice(0,40):[],
        strategy_meta:strategyMeta,security_resource_paths:resources.map(x=>{try{let u=new URL(x);return u.origin+u.pathname}catch(e){return ''}}),
        loaded_script_paths:Array.from(new Set(scripts.map(x=>{try{let u=new URL(x);return u.origin+u.pathname}catch(e){return ''}}))).slice(0,100),
        web_api_type:typeof window.useWebSecsdkApi,
        trace_injected:Array.isArray(window.__sigProbeTraces),
        fetch_wrapped:String(window.fetch).includes('__sigProbeTraces'),
        xhr_wrapped:String(XMLHttpRequest.prototype.open).includes('__sigProbeTraces'),
        request_methods:Object.keys(api).filter(k=>/fetch|sign/i.test(k)).slice(0,30)};
    })()""")


def trace_summary(cdp):
    traces = cdp.evaluate("({calls:(window.__sigProbeTraces||[]).slice(-100),installs:(window.__sigProbeInstalls||[]).slice(-40)})") or {}
    sources = {}
    for install in traces.get("installs", []):
        urls = re.findall(r"https?://[^\s)]+", str(install.get("stack") or ""))
        source = urlsplit(urls[0]).path.rsplit("/", 1)[-1] if urls else "probe"
        sources[install.get("layer")] = source
    groups = {}
    for call in traces.get("calls", []):
        path = call.get("path")
        if path not in groups:
            groups[path] = []
        groups[path].append({"layer": call.get("layer"), "source": sources.get(call.get("layer")),
                             "signed": bool(call.get("has_a_bogus"))})
    result = {}
    for path, chain in groups.items():
        transition = next((chain[i] for i in range(len(chain) - 1)
                           if not chain[i]["signed"] and chain[i + 1]["signed"]), None)
        result[path] = {"layers": chain, "signing_wrapper": transition}
    return result


def original_readonly_compat(cdp, port, expected_user_id, detail_task_id=None):
    """Exercise the current uploader's read-only browser/credential helpers."""
    if not UPLOAD_PROJECT.is_dir():
        return {"available": False}
    sys.path.insert(0, str(UPLOAD_PROJECT))
    from browser_boot import ensure_creator_tab, ensure_creator_tabs
    from pure_http_v2 import get_cookies, get_sts

    result = {"available": True}
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            ws_url = ensure_creator_tab(port)
        result["creator_tab_ready"] = bool(ws_url and ws_url.startswith("ws://"))
    except Exception as exc:
        result["creator_tab_ready"] = False
        result["creator_tab_error_type"] = type(exc).__name__
        return result
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            tabs = ensure_creator_tabs(port, 2)
        result["concurrent_creator_tabs"] = len(set(tabs))
    except Exception as exc:
        result["concurrent_creator_tabs"] = 0
        result["concurrent_tabs_error_type"] = type(exc).__name__
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            cookies, _ = get_cookies(cdp_port=port, lock_post_page=False)
            _ak, _sk, _st, user_id = get_sts(cookies)
        result["cookie_count"] = len(cookies)
        result["sts_user_id_matches_binding"] = str(user_id) == str(expected_user_id)
    except Exception as exc:
        result["sts_user_id_matches_binding"] = False
        result["credential_error_type"] = type(exc).__name__
    first_page = cdp.evaluate("(async()=>{try{let r=await fetch('/aweme/v1/commerce/star/mission_square/performance/list/?aid=2906&page=1&limit=50',{credentials:'include'});let j=await r.json();let list=Array.isArray(j.performance_list)?j.performance_list:[];let pick=list.find(x=>x?.performance_item_upload_info?.item_upload_check_result?.can_upload===true)||list[0];return {http:r.status,code:j.status_code,count:list.length,first_task_id:String(pick?.task_base_info?.task_id||''),selected_can_upload:pick?.performance_item_upload_info?.item_upload_check_result?.can_upload===true}}catch(e){return {error:'fetch_failed'}}})()")
    first_task_id = first_page.pop("first_task_id", "") if isinstance(first_page, dict) else ""
    selected_can_upload = first_page.pop("selected_can_upload", False) if isinstance(first_page, dict) else False
    if detail_task_id:
        first_task_id = detail_task_id
        selected_can_upload = None
    result["accepted_first_page"] = first_page
    if first_task_id and first_task_id.isdigit():
        try:
            from accept_task import CdpPage, DETAIL
            tabs = requests.get(f"http://127.0.0.1:{port}/json/list", timeout=5).json()
            tab = next(t for t in tabs if t.get("webSocketDebuggerUrl") == ws_url)
            page = CdpPage(tab, timeout=20)
            try:
                before_navigation = len(cdp.navigations)
                with contextlib.redirect_stdout(io.StringIO()):
                    page.open()
                    page.navigate(DETAIL.format(tid=first_task_id))
                    ready, _ = page.wait_ready(18)
                    author_id, author_source = page.get_author_id(port, max_wait=12)
                    detail_raw = page.js("JSON.stringify({path:location.pathname.replace(/[0-9]{8,}/g,'[id]'),ready:document.readyState,bodyLen:(document.body?.innerText||'').length,hasTaskText:/接稿|投稿|任务详情|已参与|上传视频/.test(document.body?.innerText||'')})", 8)
                result["accepted_task_detail"] = {
                    "page_ready": bool(ready), "author_id_found": bool(author_id),
                    "author_source": author_source, "selected_can_upload": selected_can_upload,
                    "task_source": "explicit" if detail_task_id else "accepted_list",
                    "page_diagnostics": json.loads(detail_raw or "{}"),
                    "navigation": cdp.navigations[before_navigation:][-12:],
                }
            finally:
                page.close()
        except Exception as exc:
            result["accepted_task_detail"] = {"page_ready": False, "error_type": type(exc).__name__}
    return result


def original_uploader_blocked_flow(cdp, port, expected_user_id):
    """Exercise original CDP callers while this probe blocks every POST."""
    if not UPLOAD_PROJECT.is_dir():
        return {"available": False}
    sys.path.insert(0, str(UPLOAD_PROJECT))
    from accept_task import CdpPage, PRE_PARTICIPATE, PARTICIPATE, _signed_challenge_post
    from pure_http_v2 import publish_via_cdp

    tabs = requests.get(f"http://127.0.0.1:{port}/json/list", timeout=5).json()
    tab = next(t for t in tabs if t.get("webSocketDebuggerUrl") == cdp.ws_url)
    result = {"available": True, "accept": {}, "publish": {}}
    page = CdpPage(tab, timeout=15)
    page.open()
    try:
        for tag, path in (("accept_pre", PRE_PARTICIPATE), ("accept_commit", PARTICIPATE)):
            before = len(cdp.captures)
            cdp.acks.pop(tag, None)
            with contextlib.redirect_stdout(io.StringIO()):
                _signed_challenge_post(page, path, {"challenge_id": "0", "author_id": str(expected_user_id)}, 15)
            for _ in range(40):
                if tag in cdp.acks:
                    break
                time.sleep(0.05)
            captures = [c for c in cdp.captures[before:] if c["tag"] == tag]
            signed = bool(captures and "a_bogus" in parse_qs(urlsplit(captures[-1]["url"]).query))
            result["accept"][tag] = {"captured": bool(captures), "signed": signed,
                                     "blocked_before_send": bool(captures and cdp.acks.get(tag))}
    finally:
        page.close()
    before = len(cdp.captures)
    cdp.acks.pop("publish_poll", None)
    cdp.acks.pop("publish_commit", None)
    with contextlib.redirect_stdout(io.StringIO()):
        publish_via_cdp(cdp.ws_url, "__probe__", "__probe__", "__probe__", "", 1, {})
    for tag in ("publish_poll", "publish_commit"):
        for _ in range(40):
            if tag in cdp.acks:
                break
            time.sleep(0.05)
        captures = [c for c in cdp.captures[before:] if c["tag"] == tag]
        signed = bool(captures and "a_bogus" in parse_qs(urlsplit(captures[-1]["url"]).query))
        result["publish"][tag] = {"captured": bool(captures), "signed": signed,
                                  "blocked_before_send": bool(captures and cdp.acks.get(tag))}
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--account-id", required=True)
    parser.add_argument("--trace", action="store_true", help="Collect sanitized call stacks from fetch/XHR")
    parser.add_argument("--surface-only", action="store_true", help="Inspect page SDK metadata without target POSTs")
    parser.add_argument("--surface-after", action="store_true", help="Inspect SDK metadata after blocked target POSTs")
    parser.add_argument("--headless", action="store_true", help="Test the same blocked requests in headless Edge")
    parser.add_argument("--compat", action="store_true", help="Test original uploader read-only helpers")
    parser.add_argument("--detail-task-id", help="Numeric task ID to diagnose read-only detail navigation")
    parser.add_argument("--uploader-flow", action="store_true", help="Exercise original accept/publish callers while blocking every POST")
    args = parser.parse_args()
    if args.detail_task_id and (not args.compat or not args.detail_task_id.isdigit()):
        parser.error('--detail-task-id requires --compat and a numeric task ID')
    row = account_config(args.account_id)
    profile = Path(row["profile_path"]).resolve()
    lease = scan_module().ProfileLease(profile).acquire()
    browser = None
    cdp = None
    port = None
    try:
        if edge_owners(profile):
            raise RuntimeError("该登录态目录已有 Edge 进程，停止探测")
        edge = Path("C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe")
        if not edge.is_file():
            raise RuntimeError("Edge 可执行文件不存在")
        port = unused_port()
        launch_flags = [
            str(edge), f"--user-data-dir={profile}", f"--remote-debugging-port={port}",
            "--remote-debugging-address=127.0.0.1", "--remote-allow-origins=*",
            "--new-window", "--no-first-run", "--no-default-browser-check",
            "--restore-last-session=false", "--disable-background-networking",
            "about:blank" if args.trace else CREATOR + "/creator-micro/content/post/video",
        ]
        if args.headless:
            launch_flags[1:1] = ["--headless=new", "--disable-gpu"]
        browser = subprocess.Popen(launch_flags, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        tabs = []
        for _ in range(45):
            try:
                tabs = requests.get(f"http://127.0.0.1:{port}/json", timeout=1).json()
                tabs = [t for t in tabs if t.get("type") == "page" and
                        ((t.get("url") == "about:blank") if args.trace else ("creator.douyin.com" in t.get("url", "")))]
                if tabs:
                    break
            except (requests.RequestException, ValueError):
                pass
            time.sleep(1)
        if not tabs:
            raise RuntimeError("隔离 Edge 未加载创作者页面")
        cdp = Cdp(tabs[0]["webSocketDebuggerUrl"])
        cdp.command("Runtime.enable")
        cdp.command("Page.enable")
        cdp.command("Network.enable")
        cdp.main_frame_id = ((cdp.command("Page.getFrameTree").get("frameTree") or {}).get("frame") or {}).get("id")
        if args.trace:
            cdp.command("Page.addScriptToEvaluateOnNewDocument", {"source": TRACE_INIT})
            cdp.command("Fetch.enable", {"patterns": [{"urlPattern": "*", "requestStage": "Request"}]})
            cdp.armed = True
            cdp.command("Page.navigate", {"url": CREATOR + "/creator-micro/content/post/video"})
        for _ in range(30):
            if cdp.evaluate("document.readyState==='complete' && location.host==='creator.douyin.com' && !!(window.$$UCALL_APIMAP||{})['Request.fetchSec']"):
                break
            time.sleep(1)
        identity = None
        actual_id = ""
        for _ in range(4):
            identity = cdp.evaluate("(async()=>{try{let r=await fetch('/aweme/v1/creator/user/info/',{credentials:'include'});let j=await r.json();return {http:r.status,code:j?.status_code,id:String(j?.user_profile?.unique_id||'')}}catch(e){return {error:'fetch_failed'}}})()")
            actual_id = identity.get("id") if isinstance(identity, dict) else ""
            if str(actual_id) == args.account_id:
                break
            time.sleep(2)
        if str(actual_id) != args.account_id:
            diagnostic = {"http": identity.get("http"), "code": identity.get("code"),
                          "identity": "missing" if not actual_id else "mismatch"} if isinstance(identity, dict) else {"identity": "request_failed"}
            raise RuntimeError("登录态身份校验未通过: " + json.dumps(diagnostic))
        if args.surface_only:
            print(json.dumps({"identity_verified": True, "page_signing_surface": page_signing_surface(cdp)}, ensure_ascii=False, indent=2))
            return
        ua = cdp.evaluate("navigator.userAgent")
        signers = load_signers()
        if signers:
            probe_value = signers[2].abogus_sign("msToken=probe", ua)
            self_check = check_a_bogus(probe_value, "msToken=probe", ua, signers[2])
            if not self_check.get("full_match"):
                raise RuntimeError("本地算法对照自检失败，停止探测")
        if not cdp.armed:
            cdp.command("Fetch.enable", {"patterns": [{"urlPattern": "*", "requestStage": "Request"}]})
            cdp.armed = True
        canary = test_post(cdp, "canary", "fetch('/__signature_probe_canary__',{method:'POST',body:'probe'}).catch(()=> 'blocked')", ua, signers)
        if not canary["captured"] or not canary["blocked_before_send"]:
            raise RuntimeError("POST 拦截哨兵未通过，停止所有目标探测")
        result = {"identity_verified": True, "post_interception_verified": True,
                  "headless": args.headless,
                  "candidate_decoder_self_test": bool(signers), "tests": {}}
        if args.compat:
            result["original_uploader_readonly"] = original_readonly_compat(cdp, port, row["expected_user_id"], args.detail_task_id)
        if args.uploader_flow:
            result["original_uploader_blocked_flow"] = original_uploader_blocked_flow(cdp, port, row["expected_user_id"])
        if cdp.reads:
            result["identity_get_request"] = cdp.reads[-1]
        if args.trace:
            surface = page_signing_surface(cdp)
            result["page_signing_surface"] = {
                "sdk_runtime_modules": surface.get("sdk_runtime_modules"),
                "strategy_keys": [row["key"] for row in surface.get("strategy_meta") or []],
                "relevant_scripts": [path for path in surface.get("loaded_script_paths") or []
                                     if any(name in path for name in ("runtime_bundler_40", "bdms.js", "sdk-glue.js", "signer.umd.production.js"))],
            }
        author = str(row["expected_user_id"] or "0")
        for tag in ("accept_pre", "accept_commit"):
            expr = """(async()=>{try{let f=(window.$$UCALL_APIMAP||{})['Request.fetchSec'];if(!f)return 'fetchSec_unavailable';await f({url:PATH,method:'POST',data:{challenge_id:'0',author_id:AUTHOR},headers:{'Content-Type':'application/json','x-login-source':1,'agw-js-conv':'str'},withCredentials:true});return 'unexpected_success'}catch(e){return 'blocked_or_rejected'}})()"""
            expr = expr.replace("PATH", json.dumps(TARGETS[tag])).replace("AUTHOR", json.dumps(author))
            result["tests"][tag] = test_post(cdp, tag, expr, ua, signers)
        poll = {"resource_list": [{"type": 2, "video_id": "__probe__", "duration": 1, "cover_uri": ""}], "source": 1, "is_redetect": False}
        create = {"item": {"common": {"text": "__probe__", "item_title": "__probe__", "video_id": "__probe__", "creation_id": "__probe__"}, "star": {}, "cover": {"poster": "__probe__"}}}
        for tag, body in (("publish_poll", poll), ("publish_commit", create)):
            expr = "fetch(PATH,{method:'POST',credentials:'include',headers:{'Content-Type':'application/json'},body:BODY}).catch(()=> 'blocked')"
            expr = expr.replace("PATH", json.dumps(TARGETS[tag])).replace("BODY", json.dumps(json.dumps(body, ensure_ascii=False)))
            result["tests"][tag] = test_post(cdp, tag, expr, ua, signers)
        if args.surface_after:
            result["page_signing_surface_after"] = page_signing_surface(cdp)
        if args.trace:
            result["call_traces"] = trace_summary(cdp)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    finally:
        if cdp:
            try:
                cdp.command("Browser.close", timeout=3)
            except Exception:
                pass
            cdp.close()
        if browser:
            try:
                browser.wait(timeout=8)
            except subprocess.TimeoutExpired:
                for process in edge_owners(profile):
                    try:
                        process.terminate()
                    except (psutil.NoSuchProcess, psutil.AccessDenied):
                        pass
        lease.release()
        print(json.dumps({"cleanup": {"profile_lease_released": True,
            "profile_edge_processes": len(edge_owners(profile)),
            "group_still_paused": account_config(args.account_id)["desired_running"] == 0}}, ensure_ascii=False))


if __name__ == "__main__":
    main()
