import { getServerAccessToken } from "./auth";
import {
  forwardBackendRequest,
  getBackendBaseUrl,
} from "./backend-proxy-core";

export { getBackendBaseUrl };

export async function fetchBackend(
  path: string,
  init: RequestInit = {}
): Promise<Response> {
  return forwardBackendRequest(path, init, getServerAccessToken);
}
