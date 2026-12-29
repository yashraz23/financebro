import { Suspense } from "react";
import { DemoBanner } from "@/components/demo-banner";
import { Nav } from "@/components/nav";
import { ServiceWorker } from "@/components/service-worker";
import { brand } from "@/lib/brand";
import { getSignedIn } from "@/lib/supabase/server";

export default function AppLayout({ children }: LayoutProps<"/">) {
  return (
    <div className="flex min-h-full flex-1 flex-col md:flex-row">
      <Nav appName={brand.name} />
      <Suspense fallback={null}>
        <ServiceWorker />
      </Suspense>
      {/* bottom padding keeps content clear of the phone nav bar */}
      <div className="flex min-w-0 flex-1 flex-col pb-20 md:pb-0">
        <Suspense fallback={null}>
          <Demo />
        </Suspense>
        {children}
      </div>
    </div>
  );
}

async function Demo() {
  const session = await getSignedIn();
  return session?.demo ? <DemoBanner /> : null;
}
