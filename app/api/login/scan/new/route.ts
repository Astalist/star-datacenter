import { bodyObject, identifier, enrollmentSettings, loginError, requireSameOrigin, startNewScan } from "@/lib/account-login";
export const runtime = "nodejs";
export const dynamic = "force-dynamic";
export async function GET() {
  try { return Response.json({ ok: true, ...await enrollmentSettings() }); }
  catch (error) { return loginError(error); }
}
export async function POST(request: Request) {
  try {
    requireSameOrigin(request);
    const body = await bodyObject(request);
    const accountId = body.account_id === "" || body.account_id === undefined ? "" : identifier(body.account_id, "account_id");
    return Response.json({ ok: true, job: await startNewScan(accountId, identifier(body.idempotency_key, "idempotency_key")) }, { status: 202 });
  } catch (error) { return loginError(error); }
}
