import type { Metadata } from "next";
import "./globals.css";
import { ToastProvider } from "@/components/ui/toast";

export const metadata: Metadata = {
  title: "新星图中台 · 账号总控",
  description: "账号收益、素材归属与掉线重传管理",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="zh-CN" suppressHydrationWarning>
      <body className="min-h-screen bg-white text-zinc-900 dark:bg-zinc-950 dark:text-zinc-100">
        {/* 通知容器需覆盖全部页面，因此放在根布局而非 AppShell 内部。 */}
        <ToastProvider>{children}</ToastProvider>
      </body>
    </html>
  );
}
