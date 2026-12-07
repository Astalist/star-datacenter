"use client";

import { Fragment, useEffect, useId, useRef, useState, type ReactNode } from "react";
import { ChevronRight, RotateCcw, X } from "lucide-react";

export interface RevenueColumn<T> {
  id: string;
  label: string;
  width: number;
  align?: "left" | "right";
  render: (row: T) => ReactNode;
}

export function RevenueTable<T extends { id: string }>({ name, columns, rows, expanded, onExpand, detail }: {
  name: string; columns: RevenueColumn<T>[]; rows: T[];
  expanded: ReadonlySet<string>; onExpand: (id: string) => void;
  detail: (row: T) => ReactNode;
}) {
  const key = "star-column-widths-" + name;
  const [widths, setWidths] = useState<Record<string, number>>({});
  const [ready, setReady] = useState(false);
  const drag = useRef<{ id: string; x: number; width: number } | null>(null);
  const detailId = useId();
  useEffect(() => {
    try { const saved = JSON.parse(localStorage.getItem(key) ?? "{}"); setWidths(saved && typeof saved === "object" ? saved : {}); } catch { /* 使用默认宽度 */ }
    setReady(true);
  }, [key]);
  useEffect(() => { if (ready) { try { localStorage.setItem(key, JSON.stringify(widths)); } catch { /* 会话内可用 */ } } }, [key, widths, ready]);
  const width = (column: RevenueColumn<T>) => Number.isFinite(widths[column.id]) ? Math.max(80, Math.min(1600, widths[column.id])) : column.width;
  const resize = (id: string, value: number) => setWidths(current => ({ ...current, [id]: Math.max(80, Math.min(1600, value)) }));
  return <div>
    <div role="region" aria-label={name + "表格滚动区域"} tabIndex={0} className="revenue-scroll overflow-auto overscroll-contain focus-visible:outline-2 focus-visible:outline-zinc-300" style={{ height: "clamp(260px, calc(100dvh - 400px), 640px)", containerType: "inline-size" }}>
      <table aria-label={name} className="table-fixed border-separate border-spacing-0 text-xs" style={{ width: 48 + columns.reduce((sum, column) => sum + width(column), 0), minWidth: "100%" }}>
        <colgroup><col style={{ width: 48 }} />{columns.map(column => <col key={column.id} style={{ width: width(column) }} />)}</colgroup>
        <thead className="sticky top-0 z-10 bg-zinc-50/95 backdrop-blur-sm dark:bg-zinc-900/95"><tr>
          <th className="border-b border-zinc-100 dark:border-zinc-800"><button type="button" aria-label="重置列宽" title="重置列宽（拖动表头边缘可调整）" onClick={() => setWidths({})} className="rounded-md p-2 text-zinc-400 transition-colors hover:bg-zinc-200/50 hover:text-zinc-700 dark:hover:text-zinc-200"><RotateCcw className="h-3 w-3" /></button></th>
          {columns.map(column => <th key={column.id} scope="col" className="group relative border-b border-zinc-100 px-4 py-3.5 font-medium text-zinc-500 dark:border-zinc-800" style={{ textAlign: column.align ?? "left" }}>
            {column.label}
            <span role="separator" aria-label={"调整" + column.label + "列宽"} aria-orientation="vertical" aria-valuenow={Math.round(width(column))} aria-valuemin={80} aria-valuemax={1600} tabIndex={0}
              title="拖动调整列宽，双击恢复默认"
              className="absolute inset-y-0 -right-1 z-20 flex w-2 cursor-col-resize touch-none select-none items-center justify-center opacity-0 transition-opacity group-hover:opacity-100 hover:opacity-100 focus:opacity-100 focus:outline-none after:h-4 after:w-px after:rounded-full after:bg-zinc-300 hover:after:bg-zinc-600 dark:after:bg-zinc-600 dark:hover:after:bg-zinc-300"
              onPointerDown={event => { event.preventDefault(); event.currentTarget.setPointerCapture(event.pointerId); drag.current = { id: column.id, x: event.clientX, width: width(column) }; }}
              onPointerMove={event => { if (drag.current?.id === column.id) resize(column.id, drag.current.width + event.clientX - drag.current.x); }}
              onPointerUp={() => { drag.current = null; }} onPointerCancel={() => { drag.current = null; }} onLostPointerCapture={() => { drag.current = null; }}
              onDoubleClick={() => resize(column.id, column.width)}
              onKeyDown={event => { if (event.key === "ArrowLeft" || event.key === "ArrowRight") { event.preventDefault(); resize(column.id, width(column) + (event.key === "ArrowLeft" ? -20 : 20)); } }} />
          </th>)}
        </tr></thead>
        <tbody>{rows.map(row => <Fragment key={row.id}>
          <tr className={expanded.has(row.id) ? "bg-zinc-100/70 dark:bg-zinc-800/60" : "transition-colors hover:bg-zinc-50/80 dark:hover:bg-zinc-800/30"}>
            <td className="border-b border-zinc-100/70 px-2 py-4 text-center dark:border-zinc-800/60"><button type="button" aria-label={(expanded.has(row.id) ? "收起" : "展开") + name + "明细"} aria-expanded={expanded.has(row.id)} aria-controls={expanded.has(row.id) ? detailId + "-" + row.id : undefined} onClick={() => onExpand(row.id)} className="rounded-md p-1.5 text-zinc-400 transition-colors hover:bg-zinc-100 hover:text-zinc-800 dark:hover:bg-zinc-700 dark:hover:text-zinc-100"><ChevronRight className={"h-3.5 w-3.5 transition-transform motion-reduce:transition-none " + (expanded.has(row.id) ? "rotate-90" : "")} /></button></td>
            {columns.map(column => <td key={column.id} className="overflow-hidden border-b border-zinc-100/70 px-4 py-4 align-middle dark:border-zinc-800/60" style={{ textAlign: column.align ?? "left", overflowWrap: "anywhere" }}>{column.render(row)}</td>)}
          </tr>
          {expanded.has(row.id) && <tr>
            <td colSpan={columns.length + 1} className="border-b border-zinc-100 bg-zinc-50/40 p-0 dark:border-zinc-800 dark:bg-zinc-950/20">
              <div id={detailId + "-" + row.id} className="sticky left-0 w-[100cqw] max-w-full px-5 py-5 sm:px-8">
                <button type="button" aria-label="收起明细" onClick={() => onExpand(row.id)} className="absolute right-4 top-4 rounded-md p-2 text-zinc-400 transition-colors hover:bg-zinc-100 hover:text-zinc-900 dark:hover:bg-zinc-800 dark:hover:text-zinc-100"><X className="h-4 w-4" /></button>
                {detail(row)}
              </div>
            </td>
          </tr>}
        </Fragment>)}</tbody>
      </table>
    </div>
  </div>;
}
