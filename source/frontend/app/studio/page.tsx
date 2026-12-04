"use client";

import { Suspense } from "react";
import Link from "next/link";
import { useApp } from "@/components/context";
import StudioWorkspace from "@/components/studio-workspace";
import { Skeleton } from "@/components/ui";

export default function StudioPage() {
  const { studioEnabled } = useApp();
  if (!studioEnabled) {
    return (
      <section className="page">
        <h1>استودیو موقتاً در دسترس نیست</h1>
        <Link href="/" className="button secondary">بازگشت به صفحه اصلی</Link>
      </section>
    );
  }
  return (
    <Suspense fallback={<Skeleton />}>
      <StudioWorkspace />
    </Suspense>
  );
}
