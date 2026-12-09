import Link from "next/link";
import { redirect } from "next/navigation";

import { Card } from "@/components/ui";
import { listRepos } from "@/lib/api";

export default async function Home() {
  const repos = await listRepos();
  if (repos.length === 1) redirect(`/${repos[0].full_name}`);
  return (
    <main className="mx-auto max-w-[1100px] p-6">
      <h1 className="mb-4 text-xl font-semibold">decision-tracker</h1>
      {repos.length === 0 ? (
        <Card>
          No repository has been scanned yet. Run <code>dt scan</code> on a checkout, or{" "}
          <code>python scripts/seed_dashboard.py</code> for the demo data.
        </Card>
      ) : (
        <Card className="p-0!">
          {repos.map((r) => (
            <Link
              key={r.full_name}
              href={`/${r.full_name}`}
              className="block border-t border-line px-4 py-2.5 font-medium first:border-t-0"
            >
              {r.full_name}
            </Link>
          ))}
        </Card>
      )}
    </main>
  );
}
