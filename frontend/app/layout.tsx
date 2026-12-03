import type { Metadata } from "next";
import "@fontsource-variable/vazirmatn";
import "./globals.css";
import { AppProvider } from "@/components/context";
import { Shell } from "@/components/shell";
export const metadata: Metadata = {
  title: "اطلس | دستیار دانش سازمانی",
  description: "دانش سازمان، در دسترس شما",
};
export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <html lang="fa" dir="rtl" suppressHydrationWarning>
      <body>
        <AppProvider>
          <Shell>{children}</Shell>
        </AppProvider>
      </body>
    </html>
  );
}
