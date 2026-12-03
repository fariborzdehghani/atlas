"use client";

import { useEffect } from "react";
import { useRouter } from "next/navigation";
import { Skeleton } from "@/components/ui";

export default function ModulesPage() {
  const router = useRouter();
  useEffect(() => {
    router.replace("/admin/connections/#retrieval-settings");
  }, [router]);
  return <Skeleton />;
}
