/**
 * On-demand ISR (PRD §8.4): the pipeline POSTs here after publishing a run.
 *
 * Auth: `x-revalidate-secret` header, compared in constant time against REVALIDATE_SECRET.
 * Wrong, missing, or unconfigured secret -> 401 (no detail). Success -> revalidateTag("bundle").
 */

import { revalidateTag } from "next/cache";

import { BUNDLE_TAG, SECRET_HEADER, secretsMatch } from "@/lib/revalidate";

export async function POST(request: Request): Promise<Response> {
  if (!secretsMatch(request.headers.get(SECRET_HEADER), process.env.REVALIDATE_SECRET)) {
    return Response.json({ revalidated: false }, { status: 401 });
  }
  revalidateTag(BUNDLE_TAG, "max");
  return Response.json({ revalidated: true, tag: BUNDLE_TAG });
}
