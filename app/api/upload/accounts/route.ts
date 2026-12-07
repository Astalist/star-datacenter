import { loginError, requireToken, uploadAccounts } from "@/lib/account-login";
export const runtime = "nodejs";
export const dynamic = "force-dynamic";
export async function GET(request: Request) {
  try {
    requireToken(request, "UPLOAD_STATUS_TOKEN");
    return Response.json({ ok: true, ...await uploadAccounts() });
  } catch (error) { return loginError(error); }
}
