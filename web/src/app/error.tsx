"use client";

export default function Error({ error, retry }: { error: unknown; retry: () => void }) {
  const message = error instanceof globalThis.Error ? error.message : "";
  return (
    <main className="mx-auto max-w-[1100px] p-6">
      <h1 className="text-xl font-semibold">The dashboard could not load its data</h1>
      <p className="mt-1 mb-4 text-muted">
        It reads from the decision-tracker API at NEXT_PUBLIC_API_URL. Check that the API is
        running (<code>dt serve</code>). {message}
      </p>
      <button
        onClick={retry}
        className="cursor-pointer rounded-md border border-line bg-card px-3.5 py-1.5 font-medium"
      >
        Try again
      </button>
    </main>
  );
}
