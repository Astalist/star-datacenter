import { bodyObject, identifier, loginError, requireSameOrigin, startScan, syncScan } from "@/lib/account-login";
export const runtime = "nodejs";
export const dynamic = "force-dynamic";
export async function POST(request: Request) {
  try {
    requireSameOrigin(request);
    const body = await bodyObject(request);
    return Response.json({ ok: true, job: await startScan(identifier(body.account_id, "account_id")) }, { status: 202 });
  } catch (error) { return loginError(error); }
}

export async function GET(request: Request) {
  try {
    const job = await syncScan(identifier(new URL(request.url).searchParams.get("job_id"), "job_id"));
    return Response.json({ ok: true, job });
  } catch (error) { return loginError(error); }
}
