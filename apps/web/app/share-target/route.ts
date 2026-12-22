// Android's share sheet POSTs the shared screenshot here (manifest share_target). The service
// worker (public/sw.js) normally catches that POST, keeps the image on the device and opens the
// Inbox. If the worker isn't running yet (first share after install, storage cleared), the POST
// reaches the server instead: the image is ignored, never read or stored, and the Inbox explains.
import { NextResponse } from "next/server";

export async function POST(request: Request) {
  return NextResponse.redirect(new URL("/inbox?share=retry", request.url), 303);
}
