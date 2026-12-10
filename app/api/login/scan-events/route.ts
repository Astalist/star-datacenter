export const runtime = "nodejs";
export async function POST() {
  return Response.json({ ok: false, error: "扫码登录已停用" }, { status: 410 });
}
