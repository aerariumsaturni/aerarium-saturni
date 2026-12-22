import { proxy } from "@/lib/control";

// Proxy to the settings service. All the rules (allow-list, headers, limits, failures) are in
// lib/control.ts. Never cached: it carries a session.
export const dynamic = "force-dynamic";

type Ctx = { params: Promise<{ path: string[] }> };
const handle = async (req: Request, ctx: Ctx) => proxy(req, (await ctx.params).path);

export async function GET(req: Request, ctx: Ctx) {
  return handle(req, ctx);
}
export async function POST(req: Request, ctx: Ctx) {
  return handle(req, ctx);
}
export async function PUT(req: Request, ctx: Ctx) {
  return handle(req, ctx);
}
