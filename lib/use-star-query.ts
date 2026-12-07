"use client";

import { useEffect, useState } from "react";
import { cachedStarApi, fetchStarApi, type StarApiPayload } from "./star-api";

/** 筛选条件变化后立即隐藏旧结果，取消旧请求，避免旧金额配上新日期。 */
export function useStarQuery<T extends StarApiPayload>(params: Record<string, string | number>, delay = 0) {
  const section = String(params.section ?? "directory");
  const [revision, setRevision] = useState(0);
  useEffect(() => {
    const refresh = (event: Event) => {
      const sections = (event as CustomEvent<{ sections?: string[] }>).detail?.sections;
      if (sections && !sections.includes(section)) return;
      setResult(null);
      setRevision((value) => value + 1);
    };
    window.addEventListener("star-data-refresh", refresh);
    return () => window.removeEventListener("star-data-refresh", refresh);
  }, [section]);
  const key = JSON.stringify(params);
  const [result, setResult] = useState<{ key: string; data: T | null; error: string | null } | null>(null);
  useEffect(() => {
    const controller = new AbortController();
    const cached = cachedStarApi<T>(JSON.parse(key));
    if (cached) {
      setResult({ key, data: cached, error: null });
      return () => controller.abort();
    }
    const timer = setTimeout(() => {
      fetchStarApi<T>(JSON.parse(key), controller.signal)
        .then((data) => { if (!controller.signal.aborted) setResult({ key, data, error: null }); })
        .catch((reason: unknown) => {
          if (!controller.signal.aborted) setResult({ key, data: null, error: reason instanceof Error ? reason.message : "数据查询失败" });
        });
    }, delay);
    return () => { clearTimeout(timer); controller.abort(); };
  }, [key, delay, revision]);
  const current = result?.key === key ? result : null;
  return { data: current?.data ?? null, error: current?.error ?? null, loading: !current };
}
