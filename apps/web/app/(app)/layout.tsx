import { Nav } from "@/components/nav";
import { brand } from "@/lib/brand";

export default function AppLayout({ children }: LayoutProps<"/">) {
  return (
    <div className="flex min-h-full flex-1 flex-col md:flex-row">
      <Nav appName={brand.name} />
      {/* bottom padding keeps content clear of the phone nav bar */}
      <div className="flex min-w-0 flex-1 flex-col pb-20 md:pb-0">{children}</div>
    </div>
  );
}
