// Thin client for both services. Paths go through the nginx prefixes /api/control and /api/data.
const CONTROL = "/api/control";
const DATA = "/api/data";

async function call(base, path, { method = "GET", token, body, headers = {} } = {}) {
  const finalHeaders = { Accept: "application/json", ...headers };
  if (token) finalHeaders.Authorization = `Bearer ${token}`;
  if (body !== undefined) finalHeaders["Content-Type"] = "application/json";
  let response;
  try {
    response = await fetch(`${base}${path}`, {
      method,
      headers: finalHeaders,
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch (error) {
    return { ok: false, status: 0, data: { detail: `network error: ${error.message}` } };
  }
  const text = await response.text();
  let data = null;
  try { data = text ? JSON.parse(text) : null; } catch { data = text; }
  return { ok: response.ok, status: response.status, data, replayed: response.headers.get("Idempotent-Replayed") === "true" };
}

export const newKey = (prefix = "ui") => `${prefix}-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;

export const control = {
  login: (user_id) => call(CONTROL, "/v1/auth/login", { method: "POST", body: { user_id } }),
  policies: (token) => call(CONTROL, "/v1/policies", { token }),
  putPolicy: (token, dependency, body) => call(CONTROL, `/v1/policies/${dependency}`, { method: "PUT", token, body }),
  objectives: (token) => call(CONTROL, "/v1/objectives", { token }),
  evidence: (token, release) => call(CONTROL, `/v1/releases/${encodeURIComponent(release)}/evidence`, { token }),
  audit: (token) => call(CONTROL, "/v1/audit/events?limit=60", { token }),
  openapi: () => call(CONTROL, "/openapi.json"),
  health: () => call(CONTROL, "/health"),
};

export const data = {
  query: (token, question, top_k = 4) => call(DATA, "/v1/query", { method: "POST", token, body: { question, top_k } }),
  status: (token) => call(DATA, "/v1/status", { token }),
  snapshots: (token) => call(DATA, "/v1/snapshots", { token }),
  build: (token) => call(DATA, "/v1/snapshots/build", { method: "POST", token, headers: { "Idempotency-Key": newKey("build") } }),
  validate: (token, id) => call(DATA, `/v1/snapshots/${id}/validate`, { method: "POST", token }),
  promote: (token, id) => call(DATA, `/v1/snapshots/${id}/promote`, { method: "POST", token }),
  rollback: (token) => call(DATA, "/v1/snapshots/rollback", { method: "POST", token }),
  backup: (token) => call(DATA, "/v1/backups", { method: "POST", token }),
  backups: (token) => call(DATA, "/v1/backups", { token }),
  restore: (token, id) => call(DATA, `/v1/backups/${id}/restore`, { method: "POST", token }),
  enqueue: (token) => call(DATA, "/v1/ingest/jobs", { method: "POST", token, body: { job_type: "source_sync" }, headers: { "Idempotency-Key": newKey("job") } }),
  jobs: (token) => call(DATA, "/v1/ingest/jobs", { token }),
  drain: (token) => call(DATA, "/v1/ingest/drain?max_jobs=50", { method: "POST", token }),
  traces: (token) => call(DATA, "/v1/traces?limit=30", { token }),
  experiments: (token) => call(DATA, "/v1/chaos/experiments", { token }),
  runExperiment: (token, name, seed, release) => call(DATA, `/v1/chaos/experiments/${name}/run?seed=${seed}&release_id=${encodeURIComponent(release)}`, { method: "POST", token }),
  chaosRuns: (token) => call(DATA, "/v1/chaos/runs", { token }),
  injectFault: (token, body) => call(DATA, "/v1/chaos/faults", { method: "POST", token, body }),
  clearFaults: (token) => call(DATA, "/v1/chaos/faults", { method: "DELETE", token }),
  openapi: () => call(DATA, "/openapi.json"),
};
