"use client";

// Designed error state for every app screen (SPEC §8): plain words and a way to try again.
export default function AppError({ reset }: { error: Error & { digest?: string }; reset: () => void }) {
  return (
    <main className="mx-auto flex w-full max-w-xl flex-col gap-3 px-4 py-10">
      <h1 className="text-2xl font-bold">Something went wrong on this screen</h1>
      <p>Your money data is safe. Try again, or come back in a minute.</p>
      <button type="button" onClick={reset} className="self-start rounded-md bg-sign-yellow px-4 py-3 font-bold text-asphalt">
        Try this screen again
      </button>
    </main>
  );
}
