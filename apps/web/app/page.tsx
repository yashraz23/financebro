import { brand } from "@/lib/brand";

// Milestone 0 placeholder. The Runway home screen arrives in M2.
export default function Home() {
  return (
    <main className="mx-auto flex w-full max-w-xl flex-1 flex-col justify-center gap-4 px-4 py-12">
      <h1 className="text-3xl font-bold">{brand.name}</h1>
      <p>{brand.tagline}</p>
    </main>
  );
}
