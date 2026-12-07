import { readFile } from "node:fs/promises";
import path from "node:path";

export interface UploadAuditDay {
  stat_date: string;
  account_id: string;
  uploaded_count: number;
  normal_count: number;
  reviewing_count: number;
  rejected_count: number;
  reduced_count: number;
  private_count: number;
  deleted_count: number;
  pending_count: number;
  pass_rate: number | null;
  checked_at: string;
  finalized_at: string | null;
  is_final: number;
  error_code: string | null;
}

const file = path.join(process.cwd(), ".tools", "upload-audit-runtime.json");
export async function readAuditSnapshot(): Promise<UploadAuditDay[]> {
  try {
    const value = JSON.parse(await readFile(file, "utf8"));
    return Array.isArray(value) ? value : [];
  } catch {
    return [];
  }
}
