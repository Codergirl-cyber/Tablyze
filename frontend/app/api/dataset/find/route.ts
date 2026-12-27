import { NextRequest, NextResponse } from "next/server";
import { fetchBackend } from "../../../lib/backend-proxy";

export async function GET(request: NextRequest) {
  try {
    const upstreamResponse = await fetchBackend(
      `/dataset/find${request.nextUrl.search}`
    );
    const responseText = await upstreamResponse.text();

    try {
      return NextResponse.json(JSON.parse(responseText), {
        status: upstreamResponse.status,
      });
    } catch {
      console.error("[Dataset Find Proxy] Upstream response is not valid JSON.");
      return NextResponse.json(
        { error: "The dataset service returned an invalid response." },
        { status: 502 }
      );
    }
  } catch (error) {
    console.error("[Dataset Find Proxy] Error:", error);
    return NextResponse.json(
      { error: "Unable to reach the dataset service. Please try again." },
      { status: 502 }
    );
  }
}
