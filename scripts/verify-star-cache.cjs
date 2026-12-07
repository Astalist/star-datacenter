const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const ts = require("typescript");
const compiled = ts.transpileModule(fs.readFileSync("lib/star-api.ts","utf8"), { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText;
let now = 1000, calls = 0, fail = false, deferred = null;
const context = { exports: {}, Date: class extends Date { static now() { return now; } }, URLSearchParams, AbortSignal, DOMException, fetch: async () => {
  calls++;
  if (deferred) { const wait = deferred; deferred = null; await wait; }
  return { ok: !fail, status: fail ? 503 : 200, json: async () => fail ? { ok:false,error:"test failure" } : { ok:true,section:"overview",generatedAt:String(now) } };
}};
context.CustomEvent = class CustomEvent { constructor(type, init = {}) { this.type = type; this.detail = init.detail; } };
vm.runInNewContext(compiled, context);
const {fetchStarApi,cachedStarApi,clearStarCache}=context.exports;
(async()=>{
  await Promise.all([fetchStarApi({section:"overview",start:"2026-11-01"}),fetchStarApi({start:"2026-11-01",section:"overview"})]);
  assert.equal(calls,1,"Concurrent identical queries must share one request");
  await fetchStarApi({section:"overview",start:"2026-11-01"});assert.equal(calls,1,"Cached query must not fetch");
  now+=3600001;await fetchStarApi({section:"overview",start:"2026-11-01"});assert.equal(calls,2,"One-hour expiry must fetch");
  await fetchStarApi({section:"overview",start:"2026-11-02"});assert.equal(calls,3,"Different date must have a separate cache entry");
  await fetchStarApi({section:"materials",start:"2026-11-02"});assert.equal(calls,4,"Different sections must have separate cache entries");
  clearStarCache(["overview"]);
  assert.equal(cachedStarApi({section:"overview",start:"2026-11-01"}),null,"Targeted invalidation must clear the selected section");
  assert.ok(cachedStarApi({section:"materials",start:"2026-11-02"}),"Targeted invalidation must preserve unrelated sections");
  await fetchStarApi({section:"materials",start:"2026-11-02"});assert.equal(calls,4,"Unrelated section must remain cached");
  await fetchStarApi({section:"overview",start:"2026-11-01"});assert.equal(calls,5,"Invalidated section must be fetched again");
  clearStarCache();assert.equal(cachedStarApi({section:"overview",start:"2026-11-01"}),null);
  fail=true;await assert.rejects(fetchStarApi({section:"overview"}));fail=false;
  await fetchStarApi({section:"overview"});assert.equal(calls,7,"Errors must not be cached");
  clearStarCache();let resolve;deferred=new Promise(r=>{resolve=r;});
  const old=fetchStarApi({section:"overview"});clearStarCache();resolve();await old;
  assert.equal(cachedStarApi({section:"overview"}),null,"A stale in-flight request must not refill cleared cache");
  await fetchStarApi({section:"overview"});assert.equal(calls,9);
  clearStarCache();let finish;deferred=new Promise(r=>{finish=r;});
  const controller=new AbortController();
  const abandoned=fetchStarApi({section:"overview"},controller.signal);
  const subscriber=fetchStarApi({section:"overview"});
  controller.abort();finish();
  await assert.rejects(abandoned,{name:"AbortError"});await subscriber;
  assert.equal(calls,10,"Leaving a view must not cancel another subscriber's request");
  const saved = new Map();
  const window = { sessionStorage: {
    get length() { return saved.size; }, key: i => [...saved.keys()][i] ?? null,
    getItem: key => saved.get(key) ?? null, setItem: (key,value) => saved.set(key,value), removeItem: key => saved.delete(key),
  }, dispatchEvent() {} };
  context.window=window;context.Event=class Event {};
  clearStarCache();
  await fetchStarApi({section:"overview",start:"2026-11-03"});
  const beforeReload=calls;
  const reloaded={...context,exports:{}};
  vm.runInNewContext(compiled,reloaded);
  await reloaded.exports.fetchStarApi({section:"overview",start:"2026-11-03"});
  assert.equal(calls,beforeReload,"Reloading the tab must reuse its unexpired session cache");
  await reloaded.exports.fetchStarApi({section:"materials",start:"2026-11-03"});
  await reloaded.exports.clearStarCache(["overview"]);
  assert.ok([...saved.keys()].some(key => key.includes('"materials"')),"Targeted clear must preserve unrelated session entries");
  assert.ok(![...saved.keys()].some(key => key.includes('"overview"')),"Targeted clear must remove matching session entries");
  const beforeTargetedFetch=calls;
  await reloaded.exports.fetchStarApi({section:"materials",start:"2026-11-03"});
  assert.equal(calls,beforeTargetedFetch,"Unrelated session cache remains usable after targeted clear");
  await reloaded.exports.fetchStarApi({section:"overview",start:"2026-11-03"});
  assert.equal(calls,beforeTargetedFetch+1,"Selected session cache is fetched after targeted clear");
  await reloaded.exports.refreshStarCache();
  assert.equal(saved.size,0,"Manual refresh must clear the session cache");
  await reloaded.exports.fetchStarApi({section:"overview",start:"2026-11-03"});
  assert.equal(calls,beforeTargetedFetch+3,"Manual refresh must invalidate server and browser caches");
  console.log("PASS: cache reuse, expiry, key separation, manual reset, failure recovery, stale request isolation, shared requests, session persistence");
})().catch(error=>{console.error(error);process.exit(1);});
