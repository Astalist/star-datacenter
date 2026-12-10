export const runtime = "nodejs";
export const dynamic = "force-dynamic";
const disabled = () => Response.json({ ok: false, error: "扫码登录已停用，请通过登录态导入工具添加账号" }, { status: 410 });
export async function POST() { return disabled(); }
export async function GET() { return disabled(); }
