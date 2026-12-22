import { cache } from "react";
import { headers } from "next/headers";
import { controlFetch, forwardHeaders, type ControlState } from "@/lib/control";
import { viewOf } from "@/lib/settingsAccess";

// What the settings service says about this request (GET /state), asked once: the root layout
// takes the language from it and the settings layout the screen to show, so that the two agree.
// null: it does not answer, or not as expected.
export const controlState = cache(async (): Promise<ControlState | null> => {
  const res = await controlFetch("/state", { headers: forwardHeaders(await headers()), timeoutMs: 4000 });
  const body: unknown = res.ok ? await res.json().catch(() => null) : null;
  return viewOf(body) === "unavailable" ? null : (body as ControlState);
});
