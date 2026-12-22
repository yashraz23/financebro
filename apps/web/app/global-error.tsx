"use client";

// Last-resort error page (replaces the root layout, so it brings its own html/body).
export default function GlobalError({ reset }: { error: Error & { digest?: string }; reset: () => void }) {
  return (
    <html lang="en">
      <body style={{ fontFamily: "system-ui, sans-serif", background: "#E7EAEA", color: "#1E2326", padding: 24 }}>
        <h1>Something went wrong</h1>
        <p>Your money data is safe. Try again in a moment.</p>
        <button type="button" onClick={reset} style={{ background: "#FFC400", color: "#1E2326", padding: "12px 16px", border: 0, fontWeight: 700 }}>
          Try again
        </button>
      </body>
    </html>
  );
}
