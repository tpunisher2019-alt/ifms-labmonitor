import { createClient } from "npm:@supabase/supabase-js@2";

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), {
  status,
  headers: { "content-type": "application/json; charset=utf-8" },
});

async function sha256(value: string) {
  const bytes = new TextEncoder().encode(value);
  const digest = await crypto.subtle.digest("SHA-256", bytes);
  return [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

function randomSecret() {
  const bytes = crypto.getRandomValues(new Uint8Array(32));
  return [...bytes].map((b) => b.toString(16).padStart(2, "0")).join("");
}

function strings(value: unknown, limit = 16) {
  return Array.isArray(value)
    ? [...new Set(value.map((item) => String(item).trim()).filter(Boolean))].slice(0, limit)
    : [];
}

function requestIp(request: Request) {
  return (request.headers.get("x-forwarded-for")?.split(",")[0] ?? request.headers.get("cf-connecting-ip") ?? "").trim().slice(0, 128) || null;
}

function intersects(left: string[], right: unknown) {
  const values = new Set(strings(right).map((value) => value.toUpperCase()));
  return left.some((value) => values.has(value.toUpperCase()));
}

function platformFromOsType(value: unknown) {
  const os = String(value ?? "").trim().toLowerCase();
  if (os.startsWith("win")) return "windows";
  if (["linux", "debian", "ubuntu"].includes(os)) return "linux";
  return os;
}

async function findMatchingDevice(db: ReturnType<typeof createClient>, metadata: Record<string, unknown>) {
  const { data: devices } = await db.from("devices")
    .select("id,hostname,hardware_fingerprint,mac_addresses,local_ip_addresses,public_ip")
    .limit(5000);
  let best: { id: string; score: number; reasons: string[] } | null = null;
  for (const device of devices ?? []) {
    let score = 0;
    const reasons: string[] = [];
    const sameHardware = Boolean(metadata.hardware_fingerprint)
      && device.hardware_fingerprint === metadata.hardware_fingerprint;
    const sameMac = intersects(metadata.mac_addresses as string[], device.mac_addresses);
    if (sameHardware) {
      score += 100; reasons.push("mesmo hardware");
    }
    if (sameMac) {
      score += 70; reasons.push("mesmo MAC");
    }
    if (intersects(metadata.local_ip_addresses as string[], device.local_ip_addresses)) {
      score += 15; reasons.push("mesmo IP local");
    }
    if (metadata.request_ip && device.public_ip === metadata.request_ip) {
      score += 5; reasons.push("mesmo IP externo");
    }
    if (String(device.hostname).toUpperCase() === String(metadata.hostname).toUpperCase()) {
      score += 20; reasons.push("mesmo nome anterior");
    }
    // Nunca reutilize um cadastro somente por UUID/serial, nome ou IP. Alguns
    // firmwares e imagens clonadas repetem esses valores em maquinas distintas.
    if (sameHardware && sameMac && (!best || score > best.score)) {
      best = { id: device.id, score, reasons };
    }
  }
  return best;
}

Deno.serve(async (request) => {
  if (request.method !== "POST") return json({ error: "method_not_allowed" }, 405);
  const supabaseUrl = Deno.env.get("SUPABASE_URL");
  let secretKey = Deno.env.get("SUPABASE_SECRET_KEY") ?? Deno.env.get("SUPABASE_SERVICE_ROLE_KEY");
  if (!secretKey && Deno.env.get("SUPABASE_SECRET_KEYS")) {
    try { secretKey = Object.values(JSON.parse(Deno.env.get("SUPABASE_SECRET_KEYS")!))[0] as string; } catch { /* configuração inválida */ }
  }
  if (!supabaseUrl || !secretKey) return json({ error: "server_not_configured" }, 500);
  const db = createClient(supabaseUrl, secretKey, { auth: { persistSession: false } });

  try {
    const body = await request.json();
    if (body.agentRuntime !== "python" || body.agentChannel !== "ifms-v1" || body.action === "enroll") {
      return json({error:"python_v1_required"}, 403);
    }
    if (body.action === "request_enrollment") {
      const registrationSecret = request.headers.get("authorization")?.replace(/^Bearer\s+/i, "") ?? "";
      const installationId = String(body.installationId ?? "").trim();
      const hostname = String(body.hostname ?? "").trim().slice(0, 255);
      const machineUuidHash = String(body.machineUuidHash ?? "").trim().slice(0, 64);
      if (registrationSecret.length < 32 || !installationId || !hostname || !machineUuidHash) {
        return json({ error: "invalid_enrollment_request" }, 400);
      }

      const registrationHash = await sha256(registrationSecret);
      const metadata = {
        hostname,
        machine_uuid_hash: machineUuidHash,
        hardware_fingerprint: String(body.hardwareFingerprint ?? machineUuidHash).trim().slice(0, 64),
        mac_addresses: strings(body.macAddresses),
        local_ip_addresses: strings(body.localIpAddresses),
        request_ip: requestIp(request),
        os_type: String(body.osType ?? "Windows").slice(0, 64),
        os_version: String(body.osVersion ?? "").slice(0, 255) || null,
        agent_version: String(body.agentVersion ?? "unknown").slice(0, 64),
        agent_runtime: body.agentRuntime === "python" ? "python" : "powershell",
        last_requested_at: new Date().toISOString(),
      };
      let { data: enrollment } = await db.from("device_enrollment_requests").select("*")
        .eq("installation_id", installationId).eq("request_secret_hash", registrationHash)
        .order("last_requested_at", { ascending: false }).limit(1).maybeSingle();

      if (!enrollment) {
        const match = await findMatchingDevice(db, metadata);
        const created = await db.from("device_enrollment_requests").insert({
          installation_id: installationId,
          request_secret_hash: registrationHash,
          matched_device_id: match?.id ?? null,
          match_score: match?.score ?? 0,
          match_reasons: match?.reasons ?? [],
          ...metadata,
        }).select("*").single();
        if (created.error || !created.data) return json({ error: "enrollment_request_failed" }, 409);
        enrollment = created.data;
      } else {
        const match = await findMatchingDevice(db, metadata);
        const identityChanged = enrollment.hardware_fingerprint !== metadata.hardware_fingerprint
          || !intersects(metadata.mac_addresses, enrollment.mac_addresses);
        if (identityChanged && enrollment.status === "claimed") return json({ error: "enrollment_identity_changed" }, 409);
        const refreshed = await db.from("device_enrollment_requests").update({
          ...metadata, matched_device_id: match?.id ?? null,
          match_score: match?.score ?? 0, match_reasons: match?.reasons ?? [],
          ...(identityChanged && enrollment.status === "approved" ? { status: "pending" } : {}),
        })
          .eq("id", enrollment.id).eq("request_secret_hash", registrationHash).select("*").single();
        if (refreshed.error || !refreshed.data) return json({ error: "enrollment_request_failed" }, 409);
        enrollment = refreshed.data;
      }

      const { data: enrollmentSettings } = await db.from("system_settings")
        .select("auto_authorize_known_devices").eq("id", true).maybeSingle();
      const matchReasons = strings(enrollment.match_reasons);
      const recognizedByHardware = Boolean(enrollment.matched_device_id)
        && matchReasons.includes("mesmo hardware")
        && matchReasons.includes("mesmo MAC");
      if (enrollment.status === "pending"
        && enrollmentSettings?.auto_authorize_known_devices === true
        && recognizedByHardware) {
        const approved = await db.from("device_enrollment_requests").update({ status: "approved" })
          .eq("id", enrollment.id).eq("status", "pending").select("*").maybeSingle();
        if (approved.error) return json({ error: "automatic_reauthorization_failed" }, 409);
        if (approved.data) enrollment = approved.data;
      }

      if (enrollment.status === "pending") return json({ enrollmentStatus: "pending", requestId: enrollment.id }, 202);
      if (enrollment.status === "rejected") return json({ enrollmentStatus: "rejected", requestId: enrollment.id }, 403);
      if (enrollment.status === "claimed" && enrollment.device_id) {
        const { data: claimedDevice } = await db.from("devices").select("id,device_secret_hash,status")
          .eq("id", enrollment.device_id).maybeSingle();
        if (claimedDevice?.device_secret_hash === registrationHash && claimedDevice.status !== "disabled") {
          return json({ enrollmentStatus: "authorized", deviceId: claimedDevice.id });
        }
        return json({ error: "enrollment_claim_invalid" }, 409);
      }
      if (enrollment.status !== "approved") return json({ error: "invalid_enrollment_status" }, 409);

      let device = null;
      if (enrollment.matched_device_id) {
        const matched = await db.from("devices").select("id,device_secret_hash,status")
          .eq("id", enrollment.matched_device_id).maybeSingle();
        device = matched.data;
      }
      if (device) {
        const rotated = await db.from("devices").update({
          installation_id: installationId,
          hostname,
          device_secret_hash: registrationHash,
          agent_version: metadata.agent_version,
          agent_runtime: metadata.agent_runtime,
          os_type: metadata.os_type,
          os_version: metadata.os_version,
          hardware_fingerprint: metadata.hardware_fingerprint,
          primary_mac: metadata.mac_addresses[0] ?? null,
          mac_addresses: metadata.mac_addresses,
          local_ip_addresses: metadata.local_ip_addresses,
          public_ip: metadata.request_ip,
          status: "online",
          last_seen_at: new Date().toISOString(),
          updated_at: new Date().toISOString(),
        }).eq("id", device.id).select("id,device_secret_hash,status").single();
        if (rotated.error || !rotated.data) return json({ error: "device_reauthorization_failed" }, 409);
        device = rotated.data;
      }
      if (!device) {
        const createdDevice = await db.from("devices").insert({
          installation_id: installationId,
          hostname,
          device_secret_hash: registrationHash,
          agent_version: metadata.agent_version,
          agent_runtime: metadata.agent_runtime,
          os_type: metadata.os_type,
          os_version: metadata.os_version,
          hardware_fingerprint: metadata.hardware_fingerprint,
          primary_mac: metadata.mac_addresses[0] ?? null,
          mac_addresses: metadata.mac_addresses,
          local_ip_addresses: metadata.local_ip_addresses,
          public_ip: metadata.request_ip,
        }).select("id,device_secret_hash,status").single();
        if (createdDevice.error || !createdDevice.data) return json({ error: "device_registration_failed" }, 409);
        device = createdDevice.data;
      }
      await db.from("device_enrollment_requests").update({
        status: "claimed", claimed_at: new Date().toISOString(), device_id: device.id,
      }).eq("id", enrollment.id).eq("status", "approved");
      return json({ enrollmentStatus: "authorized", deviceId: device.id });
    }

    if (body.action === "enroll") {
      if (!body.enrollmentToken || !body.installationId || !body.hostname) return json({ error: "invalid_enrollment" }, 400);
      const tokenHash = await sha256(String(body.enrollmentToken));
      const { data: token } = await db.from("enrollment_tokens").select("id,expires_at,used_at")
        .eq("token_hash", tokenHash).maybeSingle();
      if (!token || token.used_at || (token.expires_at && new Date(token.expires_at) <= new Date())) {
        return json({ error: "enrollment_denied" }, 403);
      }
      const { data: claimed } = await db.from("enrollment_tokens").update({ used_at: new Date().toISOString() })
        .eq("id", token.id).is("used_at", null).select("id").maybeSingle();
      if (!claimed) return json({ error: "enrollment_already_used" }, 409);
      const deviceSecret = randomSecret();
      const { data: device, error } = await db.from("devices").insert({
        installation_id: String(body.installationId), hostname: String(body.hostname).slice(0, 255),
        device_secret_hash: await sha256(deviceSecret), agent_version: String(body.agentVersion ?? "unknown"),
      }).select("id").single();
      if (error || !device) return json({ error: "enrollment_failed" }, 409);
      await db.from("enrollment_tokens").update({ used_by: device.id }).eq("id", token.id);
      return json({ deviceId: device.id, deviceSecret });
    }

    if (body.action !== "sync") return json({ error: "invalid_action" }, 400);
    const deviceId = request.headers.get("x-device-id");
    const bearer = request.headers.get("authorization")?.replace(/^Bearer\s+/i, "");
    if (!deviceId || !bearer) return json({ error: "device_auth_required" }, 401);
    const { data: device } = await db.from("devices")
      .select("id,device_secret_hash,status,os_type,hardware_fingerprint,mac_addresses")
      .eq("id", deviceId).maybeSingle();
    if (!device || device.status === "disabled") {
      return json({ error: "device_auth_denied" }, 403);
    }
    if (device.device_secret_hash !== await sha256(bearer)) {
      return json({ accepted: false, reEnrollmentRequired: true, error: "device_auth_changed" });
    }

    const incomingFingerprint = String(body.hardwareFingerprint ?? "").trim().slice(0, 64);
    const incomingMacs = strings(body.macAddresses);
    const activeMac = String(body.activeMac ?? "").toUpperCase().replaceAll("-", ":");
    const validActiveMac = /^([0-9A-F]{2}:){5}[0-9A-F]{2}$/.test(activeMac) && intersects([activeMac], incomingMacs);
    const storedMacs = strings(device.mac_addresses);
    const fingerprintChanged = Boolean(device.hardware_fingerprint && incomingFingerprint)
      && device.hardware_fingerprint !== incomingFingerprint;
    const macChanged = storedMacs.length > 0 && incomingMacs.length > 0
      && !intersects(incomingMacs, storedMacs);
    if (fingerprintChanged || macChanged) {
      return json({ accepted: false, reEnrollmentRequired: true, error: "device_identity_mismatch" });
    }

    const deviceUpdate: Record<string, unknown> = {
      hostname: String(body.hostname ?? "unknown").slice(0, 255),
      agent_version: String(body.agentVersion ?? "unknown"),
      agent_runtime: body.agentRuntime === "python" ? "python" : "powershell", last_seen_at: new Date().toISOString(),
      os_type: String(body.osType ?? "Windows").slice(0, 64),
      os_version: String(body.osVersion ?? "").slice(0, 255) || null,
      primary_mac: strings(body.macAddresses)[0] ?? null,
      mac_addresses: strings(body.macAddresses), local_ip_addresses: strings(body.localIpAddresses),
      public_ip: requestIp(request), updated_at: new Date().toISOString(), status: "online",
    };
    if (validActiveMac) {
      deviceUpdate.active_mac = activeMac;
      deviceUpdate.active_adapter_name = String(body.activeAdapterName ?? "").slice(0, 128);
      deviceUpdate.primary_mac = activeMac;
    } else {
      deviceUpdate.active_mac = null;
      deviceUpdate.active_adapter_name = null;
    }
    if (body.hardwareFingerprint) deviceUpdate.hardware_fingerprint = String(body.hardwareFingerprint).slice(0, 64);
    if (body.installationId) deviceUpdate.installation_id = String(body.installationId).slice(0, 128);
    const { error: heartbeatError } = await db.from("devices").update(deviceUpdate).eq("id", deviceId);
    if (heartbeatError) return json({ error: "device_update_failed" }, 503);

    for (const item of Array.isArray(body.items) ? body.items : []) {
      if (item.kind === "event" && item.payload?.eventId) {
        const e = item.payload;
        const { error: eventError } = await db.from("device_events").upsert({
          event_id: e.eventId, device_id: deviceId, occurred_at: e.timestampUtc,
          event_type: e.type, session_key: e.sessionKey, session_id: e.sessionId,
          user_name: e.user, payload: e.data ?? {},
        }, { onConflict: "event_id", ignoreDuplicates: true });
        if (eventError) return json({ error: "event_store_failed" }, 503);
      } else if (item.kind === "name_result" && item.payload?.revision) {
        const { error: nameResultError } = await db.from("device_name_bindings").update({
          status: item.payload.status === "reboot_pending" ? "reboot_pending" : "failed",
          result_message: String(item.payload.message ?? "").slice(0, 1000),
        }).eq("device_id", deviceId).eq("mac", item.payload.mac).eq("revision", item.payload.revision);
        if (nameResultError) return json({ error: "name_result_store_failed" }, 503);
      } else if (item.kind === "job_result" && item.payload?.jobId) {
        const { error: jobResultError } = await db.from("device_jobs").update({
          status: item.payload.status === "succeeded" ? "succeeded" : "failed",
          completed_at: new Date().toISOString(), result: item.payload,
        }).eq("job_id", item.payload.jobId).eq("device_id", deviceId);
        if (jobResultError) return json({ error: "job_result_store_failed" }, 503);
      }
    }

    if (body.inventory?.software && body.inventory.inventoryHash) {
      const now = new Date().toISOString();
      const rows = body.inventory.software.map((s: Record<string, unknown>) => ({
        device_id: deviceId, inventory_key: s.inventoryKey, name: s.name, version: s.version,
        publisher: s.publisher, install_date: s.installDate, scope: s.scope,
        architecture: s.architecture, product_code: s.productCode,
        estimated_size_kb: s.estimatedSizeKb, last_seen_at: now,
      }));
      if (rows.length) {
        const { error: inventoryError } = await db.from("software_inventory").upsert(rows, { onConflict: "device_id,inventory_key" });
        if (inventoryError) return json({ error: "inventory_store_failed" }, 503);
      }
      const { data: existing, error: inventoryLookupError } = await db.from("software_inventory").select("inventory_key").eq("device_id", deviceId);
      if (inventoryLookupError) return json({ error: "inventory_lookup_failed" }, 503);
      const current = new Set(rows.map((r: { inventory_key: string }) => r.inventory_key));
      const removed = (existing ?? []).filter((r) => !current.has(r.inventory_key)).map((r) => r.inventory_key);
      if (removed.length) {
        const { error: inventoryDeleteError } = await db.from("software_inventory").delete().eq("device_id", deviceId).in("inventory_key", removed);
        if (inventoryDeleteError) return json({ error: "inventory_cleanup_failed" }, 503);
      }
      const { error: inventoryDeviceError } = await db.from("devices").update({
        inventory_collected_at: body.inventory.collectedAtUtc, inventory_hash: body.inventory.inventoryHash,
      }).eq("id", deviceId);
      if (inventoryDeviceError) return json({ error: "inventory_device_store_failed" }, 503);
    }

    const leaseCutoff = new Date(Date.now() - 15 * 60 * 1000).toISOString();
    await db.from("device_jobs").update({ status: "pending", leased_at: null })
      .eq("device_id", deviceId).eq("status", "leased").lt("leased_at", leaseCutoff);
    const { data: settings } = await db.from("system_settings")
      .select("remote_updates_enabled").eq("id", true).maybeSingle();
    const remoteUpdatesEnabled = settings?.remote_updates_enabled === true;
    const { data: targets } = await db.from("device_jobs")
      .select("job_id,jobs!inner(id,type,payload,expires_at,cancelled_at)")
      .eq("device_id", deviceId).eq("status", "pending").limit(10);
    const jobs = [];
    for (const target of targets ?? []) {
      const job = target.jobs as unknown as { id: string; type: string; payload: Record<string, unknown>; expires_at?: string; cancelled_at?: string };
      if (job.cancelled_at || (job.expires_at && new Date(job.expires_at) <= new Date())) continue;
      if (job.type === "agent_update" && !remoteUpdatesEnabled) continue;
      const payload = { ...(job.payload ?? {}) };
      if (job.type === "agent_update" && payload.releaseId) {
        const { data: release } = await db.from("agent_releases").select("version,storage_path,sha256,active,platform")
          .eq("id", payload.releaseId).eq("active", true).maybeSingle();
        if (!release) continue;
        // Python 3.x is a new agent family. Never send its files to PowerShell
        // (or legacy Linux 1.x); the initial migration uses the full installer.
        const releasePython = /^python\//.test(release.storage_path);
        const sourcePython = body.agentRuntime === "python";
        if (releasePython !== sourcePython) {
          await db.from("device_jobs").update({status:"failed",completed_at:new Date().toISOString(),result:{status:"failed",message:"Pacote de outra família de agente. A migração inicial para Python exige o instalador completo."}}).eq("job_id",job.id).eq("device_id",deviceId).eq("status","pending");
          continue;
        }
        const sourceVersion = String(body.agentVersion ?? "").replace(/^v/, "").split(".").map(Number);
        const legacySource = sourceVersion.length !== 3 || sourceVersion.some((part) => !Number.isInteger(part))
          || sourceVersion[0] < 2 || (sourceVersion[0] === 2 && (sourceVersion[1] < 3 || (sourceVersion[1] === 3 && sourceVersion[2] < 2)));
        if (release.platform === "windows" && ((release.version === "2.3.4" && legacySource) || (release.version === "2.3.3" && String(body.agentVersion) === "2.3.2"))) {
          await db.from("device_jobs").update({status:"failed",completed_at:new Date().toISOString(),result:{status:"failed",message:release.version === "2.3.3" ? "Use a versão 2.3.4: o pacote 2.3.3 não é compatível com o atualizador 2.3.2." : "Instale 2.3.4 manualmente: esta versão antiga não contém o monitor de papel de parede exigido pelo pacote de transição."}}).eq("job_id",job.id).eq("device_id",deviceId).eq("status","pending");
          continue;
        }
        if (platformFromOsType(device.os_type) !== release.platform) {
          await db.from("device_jobs").update({
            status: "failed",
            completed_at: new Date().toISOString(),
            result: { status: "failed", message: "Pacote incompatível com o sistema operacional da estação." },
          }).eq("job_id", job.id).eq("device_id", deviceId).eq("status", "pending");
          continue;
        }
        if (!/^\d+\.\d+\.\d+$/.test(release.version) || release.storage_path !== "python/"+release.platform+"/"+release.version+".zip") continue;
        const url = "https://github.com/tpunisher2019-alt/ifms-labmonitor/releases/download/python-v"+release.version+"/IFMS-LabMonitor-Python-"+release.platform+"-"+release.version+".zip";
        Object.assign(payload, {version:release.version,platform:release.platform,sha256:release.sha256,downloadUrl:url});
      }
      const {data:lease} = await db.from("device_jobs").update({ status: "leased", leased_at: new Date().toISOString() })
        .eq("job_id", job.id).eq("device_id", deviceId).eq("status", "pending").select("job_id").maybeSingle();
      if (!lease) continue;
      jobs.push({ id: job.id, type: job.type, payload });
      if (job.type === 'agent_update') break;
    }
    let nameAssignment = null;
    if (!jobs.some(job=>job.type==="agent_update") && validActiveMac && platformFromOsType(body.osType) === "windows") {
      const { data: binding, error: bindingError } = await db.from("device_name_bindings")
        .select("mac,desired_hostname,revision,status").eq("device_id", deviceId).eq("enabled", true).maybeSingle();
      if (bindingError) return json({ error: "name_lookup_failed" }, 503);
      // Switching Ethernet/Wi-Fi is safe only when the saved physical MAC is
      // still present on this authenticated machine; IP alone never matches.
      if (binding && intersects([binding.mac], incomingMacs)) {
        if (binding.desired_hostname === String(body.hostname).toUpperCase()) {
          if (binding.status !== "succeeded") await db.from("device_name_bindings").update({ status: "succeeded", result_message: "Nome confirmado pelo agente." }).eq("mac", binding.mac).eq("revision", binding.revision);
        } else { nameAssignment = { ...binding, bound_mac: binding.mac, mac: activeMac }; }
      }
    }
    return json({ accepted: true, reEnrollmentRequired: false, jobs, nameAssignment });
  } catch (error) {
    console.error(error);
    return json({ error: "internal_error" }, 500);
  }
});
