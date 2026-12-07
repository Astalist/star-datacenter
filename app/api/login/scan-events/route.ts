import { bodyObject, identifier, loginError, requireToken, syncScan } from "@/lib/account-login";
export const runtime = "nodejs";
export async function POST(request: Request) {
  try {
    requireToken(request, "SCAN_CALLBACK_TOKEN");
    const body = await bodyObject(request);
    // 回调只是唤醒信号，状态和身份仍向可信扫码服务查询。
    const job = await syncScan(identifier(body.id, "id"));
    return Response.json({ ok: true, job });
  } catch (error) { return loginError(error); }
}
