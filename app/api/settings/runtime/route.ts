import { loginError, requireToken } from "@/lib/account-login";
import { readRuntimeSettings } from "@/lib/runtime-settings";
export const runtime = "nodejs";
export const dynamic = "force-dynamic";
export async function GET(request: Request) {
  try {
    requireToken(request, "UPLOAD_STATUS_TOKEN");
    return Response.json({ ok: true, settings: await readRuntimeSettings() });
  } catch (error) { return loginError(error); }
}
