import { bodyObject, loginError, LoginError, requireSameOrigin } from "@/lib/account-login";
import { readRuntimeSettings, saveRuntimeSettings, validateRuntimeSettings } from "@/lib/runtime-settings";
export const runtime = "nodejs";
export const dynamic = "force-dynamic";
export async function GET() {
  try { return Response.json({ ok: true, settings: await readRuntimeSettings() }); }
  catch (error) { return loginError(error); }
}
export async function POST(request: Request) {
  try {
    requireSameOrigin(request);
    const body = await bodyObject(request);
    let settings;
    try { settings = validateRuntimeSettings(body); } catch (error) { throw new LoginError(error instanceof Error ? error.message : "设置无效"); }
    await saveRuntimeSettings(settings);
    return Response.json({ ok: true, settings });
  } catch (error) { return loginError(error); }
}
