// This function sends only an instruction to process the secured queue.
import { createClient } from "https://esm.sh/@supabase/supabase-js@2";
const env = (name: string) => Deno.env.get(name) || "";
Deno.serve(async (req: Request) => {
  const origin = req.headers.get("Origin");
  const allowed = env("SPMS_ALLOWED_ORIGIN").split(",").map(x => x.trim()).filter(Boolean);
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    "Cache-Control": "no-store",
    "Vary": "Origin"
  };
  if (origin && allowed.includes(origin)) {
    headers["Access-Control-Allow-Origin"] = origin;
    headers["Access-Control-Allow-Headers"] = "authorization, x-client-info, apikey, content-type";
    headers["Access-Control-Allow-Methods"] = "POST, OPTIONS";
  }
  const reply = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers });
  if (!allowed.length || (origin && !allowed.includes(origin))) return reply({error:"SPMS origin not configured or refused."},403);
  if (req.method === "OPTIONS") return new Response(null, { status:204, headers });
  if (req.method !== "POST") return reply({error:"Method not allowed."},405);
  try {
    const auth = req.headers.get("Authorization") || "";
    if (!auth.startsWith("Bearer ")) return reply({error:"Sign in to SPMS."},401);
    const client = createClient(env("SUPABASE_URL"), env("SUPABASE_ANON_KEY"), {
      global: { headers: { Authorization: auth } },
      auth: { persistSession:false, autoRefreshToken:false }
    });
    const { data: { user }, error: userError } = await client.auth.getUser(auth.slice(7));
    if (userError || !user) return reply({error:"Invalid SPMS session."},401);
    const { data: isAdmin, error: adminError } = await client.rpc("spms_trm_has_access");
    if (adminError || isAdmin !== true) return reply({error:"Admin access required."},403);
    const { job_id } = await req.json();
    if (typeof job_id !== "string" || !/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(job_id))
      return reply({error:"Invalid queue job ID."},400);
    const { data: job, error: jobError } = await client.from("spms_trm_invoice_jobs").select("id,status").eq("id",job_id).maybeSingle();
    if (jobError || !job || !["queued","approved"].includes(job.status)) return reply({error:"Job is not eligible for dispatch."},409);
    const owner = env("GITHUB_REPO_OWNER"), repo = env("GITHUB_REPO_NAME"), token = env("GITHUB_DISPATCH_TOKEN"), branch = env("GITHUB_REPO_BRANCH") || "main";
    if (!owner || !repo || !token || !/^[A-Za-z0-9_.-]+$/.test(owner) || !/^[A-Za-z0-9_.-]+$/.test(repo)) {
      return reply({queued:true,dispatched:false,message:"Queued. Configure GitHub dispatch or manually run the process workflow."});
    }
    const gh = await fetch("https://api.github.com/repos/"+encodeURIComponent(owner)+"/"+encodeURIComponent(repo)+"/actions/workflows/main.yml/dispatches",{
      method:"POST",
      headers:{"Authorization":"Bearer "+token,"Accept":"application/vnd.github+json","Content-Type":"application/json","X-GitHub-Api-Version":"2022-11-28"},
      body:JSON.stringify({ref:branch,inputs:{mode:"process"}}),
      redirect:"error",
      signal:AbortSignal.timeout(15000)
    });
    if (!gh.ok) return reply({queued:true,dispatched:false,message:"GitHub dispatch failed; request saved. Retry dispatch or run process manually."});
    return reply({queued:true,dispatched:true,message:"GitHub worker requested; processing may be delayed."});
  } catch {
    return reply({queued:true,dispatched:false,message:"Dispatch unavailable. Check the queue and retry only dispatch."},500);
  }
});
