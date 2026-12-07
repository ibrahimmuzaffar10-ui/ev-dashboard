// Open a pricing pamphlet on the phone (signed-in user's own session, RLS), straight from the files table.
import { supabaseServer } from "@/lib/supabase/server";

export async function GET(_req: Request, ctx: RouteContext<"/pamphlets/[name]">) {
  const { name } = await ctx.params;
  const n = decodeURIComponent(name);
  if (!/^[A-Za-z0-9 ._()&-]{1,124}\.(pdf|jpe?g|png)$/i.test(n)) return new Response("not found", { status: 404 });
  const sb = await supabaseServer();
  const { data: { user } } = await sb.auth.getUser();
  if (!user) return new Response("sign in required", { status: 401 });
  const f = await sb.from("files").select("content_type, data").eq("file_key", "pamphlets/" + n).maybeSingle();
  if (!f.data?.data) return new Response("not found", { status: 404 });
  const hex = String(f.data.data);                                   // bytea arrives as "\\x…" hex
  const bytes = Buffer.from(hex.startsWith("\\x") ? hex.slice(2) : hex, "hex");
  return new Response(bytes, { headers: {
    "Content-Type": f.data.content_type || "application/octet-stream",
    "Content-Disposition": `inline; filename*=UTF-8''${encodeURIComponent(n)}`,
    "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff",
  } });
}
