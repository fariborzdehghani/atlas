import { Suspense } from "react";
import StudioWorkspace from "@/components/studio-workspace";
import { Skeleton } from "@/components/ui";

export default function StudioPage() {
  return (
    <Suspense fallback={<Skeleton />}>
      <StudioWorkspace />
    </Suspense>
  );
}
