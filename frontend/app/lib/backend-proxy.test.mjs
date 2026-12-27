import assert from "node:assert/strict";
import test from "node:test";
import { forwardBackendRequest } from "./backend-proxy-core.ts";

test("forwardBackendRequest forwards Supabase access token as Bearer Authorization header", async () => {
  const originalFetch = globalThis.fetch;
  const originalBackendUrl = process.env.BACKEND_URL;
  process.env.BACKEND_URL = "http://127.0.0.1:8000";

  let capturedUrl = "";
  let capturedInit;

  globalThis.fetch = async (input, init) => {
    capturedUrl = String(input);
    capturedInit = init;
    return new Response(JSON.stringify({ ok: true }), { status: 200 });
  };

  try {
    const response = await forwardBackendRequest(
      "/dataset?page=1",
      { method: "GET" },
      async () => "jwt-access-token-123"
    );

    assert.equal(response.status, 200);
    assert.equal(capturedUrl, "http://127.0.0.1:8000/dataset?page=1");
    const headers = new Headers(capturedInit?.headers);
    assert.equal(headers.get("Authorization"), "Bearer jwt-access-token-123");
  } finally {
    globalThis.fetch = originalFetch;
    if (originalBackendUrl === undefined) {
      delete process.env.BACKEND_URL;
    } else {
      process.env.BACKEND_URL = originalBackendUrl;
    }
  }
});

test("forwardBackendRequest omits Authorization header when no access token is present", async () => {
  const originalFetch = globalThis.fetch;
  let capturedHeaders;

  globalThis.fetch = async (_input, init) => {
    capturedHeaders = new Headers(init?.headers);
    return new Response(JSON.stringify({ detail: "Authentication required." }), {
      status: 401,
    });
  };

  try {
    const response = await forwardBackendRequest(
      "/dataset",
      { method: "GET" },
      async () => null
    );

    assert.equal(response.status, 401);
    assert.equal(capturedHeaders?.get("Authorization"), null);
  } finally {
    globalThis.fetch = originalFetch;
  }
});
