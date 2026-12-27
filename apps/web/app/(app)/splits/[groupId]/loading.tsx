export default function GroupLoading() {
  return (
    <main className="mx-auto flex w-full max-w-2xl flex-col gap-6 px-4 py-8">
      <div role="status" className="flex flex-col gap-3">
        <div className="h-9 w-48 animate-pulse rounded bg-card" />
        <div className="h-24 animate-pulse rounded-md bg-card" />
        <p>Loading the group...</p>
      </div>
    </main>
  );
}
