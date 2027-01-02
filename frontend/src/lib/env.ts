/**
 * Validated public runtime environment configuration.
 * All frontend configuration must come from process.env.NEXT_PUBLIC_*.
 */

export function getPublicApiUrl(): string {
  const raw = process.env.NEXT_PUBLIC_API_URL;
  if (!raw || !raw.trim()) {
    throw new Error(
      "NEXT_PUBLIC_API_URL is not configured. Set it in your environment (.env) before calling the API."
    );
  }
  return raw.replace(/\/+$/, "");
}

export function getPublicGoogleClientId(): string | null {
  const raw = process.env.NEXT_PUBLIC_GOOGLE_CLIENT_ID;
  if (!raw || !raw.trim()) {
    return null;
  }
  return raw.trim();
}
