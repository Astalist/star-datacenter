import { ensureGroupManager } from "@/lib/group-manager";
import { bodyObject, loginError, requireSameOrigin } from '@/lib/account-login';
import { changeGroups, GroupError, readGroups } from '@/lib/account-groups';
export const runtime='nodejs';
export const dynamic='force-dynamic';
export async function GET() { try{await ensureGroupManager();return Response.json({ok:true,groups:await readGroups()});}catch(e){return loginError(e);} }
export async function POST(request:Request) {
 try{requireSameOrigin(request);await changeGroups(await bodyObject(request,131072));return Response.json({ok:true,groups:await readGroups()});}
 catch(e){return e instanceof GroupError?Response.json({ok:false,error:e.message},{status:e.status}):loginError(e);}
}
