export function getBackendBaseUrl(): string {
  return (
    process.env.BACKEND_URL ||
    process.env.NEXT_PUBLIC_API_URL ||
    "http://127.0.0.1:8000"
  ).replace(/\/+$/, "");
}

export async function forwardBackendRequest(
  path: string,
  init: RequestInit = {},
  getAccessToken: () => Promise<string | null>
): Promise<Response> {
  const normalizedPath = path.startsWith("/") ? path : `/${path}`;
  const headers = new Headers(init.headers);
  const accessToken = await getAccessToken();

  if (accessToken && !headers.has("Authorization")) {
    headers.set("Authorization", `Bearer ${accessToken}`);
  }

  return fetch(`${getBackendBaseUrl()}${normalizedPath}`, {
    ...init,
    headers,
    cache: init.cache ?? "no-store",
  });
}
