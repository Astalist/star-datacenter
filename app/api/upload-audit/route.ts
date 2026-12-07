import { readAuditSnapshot } from "@/lib/upload-audit";
export const runtime = "nodejs";
export const dynamic = "force-dynamic";

export async function GET() {
  return Response.json({ ok: true, rows: await readAuditSnapshot() },
    { headers: { "Cache-Control": "no-store" } });
}
