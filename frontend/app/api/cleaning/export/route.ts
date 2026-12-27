import { NextRequest, NextResponse } from "next/server";
import { fetchBackend } from "../../../lib/backend-proxy";

export async function GET(request: NextRequest) {
  try {
    const response = await fetchBackend(
      `/dataset/cleaning/export${request.nextUrl.search}`
    );
    const headers = new Headers();
    const contentType = response.headers.get("content-type");
    const disposition = response.headers.get("content-disposition");
    if (contentType) headers.set("content-type", contentType);
    if (disposition) headers.set("content-disposition", disposition);
    return new Response(response.body, { status: response.status, headers });
  } catch (error) {
    console.error("[Cleaning Export Proxy] Error:", error);
    return NextResponse.json(
      { error: "Unable to download the cleaned dataset." },
      { status: 502 }
    );
  }
}
