import { accountStatusSnapshot, bodyObject, loginError, reportUpload, requireToken } from "@/lib/account-login";
export const runtime = "nodejs";
export async function GET(request: Request) {
  try {
    return Response.json(await accountStatusSnapshot(new URL(request.url).searchParams.get("since")), { headers: { "Cache-Control": "no-store" } });
  } catch (error) { return loginError(error); }
}
export async function POST(request: Request) {
  try {
    requireToken(request, "UPLOAD_STATUS_TOKEN");
    return Response.json(await reportUpload(await bodyObject(request)));
  } catch (error) { return loginError(error); }
}
