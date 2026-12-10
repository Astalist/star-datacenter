import { spawn } from 'node:child_process';
import { readFile, mkdir, open } from 'node:fs/promises';
import path from 'node:path';

const state=globalThis as typeof globalThis & { groupManagerStartedAt?:number };
export async function ensureGroupManager() {
  const now=Date.now();
  if(now-(state.groupManagerStartedAt??0)<10000)return;
  state.groupManagerStartedAt=now;
  const root=process.cwd(),folder=path.join(root,'.tools/group-control');
  try{const heartbeat=JSON.parse(await readFile(path.join(folder,'manager.json'),'utf8'));if(now-heartbeat.at<15000)return;}catch{}
  await mkdir(folder,{recursive:true});
  const log=await open(path.join(folder,'manager.log'),'a');
  try {
    const configuredPython=process.env.PYTHON_EXECUTABLE||'python';
    const python=process.platform==='win32'
      ? configuredPython.replace(/python(?:\.exe)?$/i,'pythonw.exe')
      : configuredPython;
    const child=spawn(python,['-u',path.join(root,'scripts/group_manager.py')],{cwd:root,windowsHide:true,detached:true,stdio:['ignore',log.fd,log.fd]});
    await new Promise<void>((resolve,reject)=>{child.once('spawn',resolve);child.once('error',reject);});
    child.unref();
  } finally {await log.close();}
}
